"""chaos.py — Fase 4: Testes de caos (injeção de falhas) do MUTACORE.

Injeta falhas aleatórias e reproduzíveis no pipeline e verifica que os
INVARIANTES DO NÚCLEO se mantêm sob estresse:

    I1. O núcleo MUTACORE nunca levanta exceção (isolamento — inv. #4)
    I2. Contratos adapters são sempre válidos para perfis válidos
    I3. Payloads malformados são sempre rejeitados pelo schema
    I4. Falhas repetidas abrem o circuit breaker (fail-fast, sem cascata)
    I5. O loop homeostático sempre termina com estado coerente

Execução standalone:
    python chaos.py --iterations 500 --seed 42
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from contracts import ContractValidationError, validate_against_schema
from mutacore_engine import EnvironmentProfile, MutacoreEngine, ReaStream
from rea_interceptor import (
    REAInterceptorConfig,
    REAInterceptionError,
    SimulatedReaInterceptor,
)
from runtime_adaptation import RuntimeAdaptationEngine
from sandbox import FailureKind, SandboxPolicy, SandboxRegistry


class FaultType(str, Enum):
    """Tipos de falha injetados."""

    NONE = "none"
    EXCEPTION = "exception"
    TIMEOUT = "timeout"
    MALFORMED_PAYLOAD = "malformed_payload"
    LATENCY_SPIKE = "latency_spike"
    RESOURCE_OVERFLOW = "resource_overflow"


@dataclass(frozen=True)
class ChaosConfig:
    """Configuração da campanha de caos."""

    seed: int = 42
    iterations: int = 200
    fault_probability: float = 0.3
    latency_ms: float = 5.0
    payload_overflow: int = 1 << 22  # 4 MiB

    def __post_init__(self) -> None:
        if self.iterations < 1:
            raise ValueError(f"iterations deve ser >= 1, recebido: {self.iterations}")
        if not 0.0 <= self.fault_probability <= 1.0:
            raise ValueError(
                f"fault_probability deve estar em [0,1], recebido: {self.fault_probability}"
            )


@dataclass
class ChaosReport:
    """Relatório de uma campanha de caos."""

    iterations: int = 0
    faults_injected: int = 0
    faults_by_type: dict[str, int] = field(default_factory=dict)
    invariant_violations: list[str] = field(default_factory=list)
    core_crashes: list[str] = field(default_factory=list)
    operations_contained: int = 0

    @property
    def passed(self) -> bool:
        return not self.invariant_violations and not self.core_crashes

    def record_fault(self, fault: FaultType) -> None:
        self.faults_injected += 1
        self.faults_by_type[fault.value] = self.faults_by_type.get(fault.value, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "iterations": self.iterations,
            "faults_injected": self.faults_injected,
            "faults_by_type": dict(self.faults_by_type),
            "operations_contained": self.operations_contained,
            "invariant_violations": list(self.invariant_violations),
            "core_crashes": list(self.core_crashes),
            "passed": self.passed,
        }

    def summary(self) -> str:
        lines = [
            "=== RELATÓRIO DE CAOS — MUTACORE ===",
            f"iterações:            {self.iterations}",
            f"falhas injetadas:     {self.faults_injected}",
            f"operações contidas:   {self.operations_contained}",
            f"violações invariante: {len(self.invariant_violations)}",
            f"crashes do núcleo:    {len(self.core_crashes)}",
        ]
        if self.faults_by_type:
            lines.append("distribuição:")
            for fault_type, count in sorted(self.faults_by_type.items()):
                lines.append(f"  - {fault_type:<20} {count}")
        lines.append(f"RESULTADO: {'PASS' if self.passed else 'FAIL'}")
        return "\n".join(lines)


class ChaosInjector:
    """Injeta falhas aleatórias reproduzíveis em operações."""

    def __init__(self, config: ChaosConfig) -> None:
        self.config = config
        self._rng = random.Random(config.seed)

    def next_fault(self) -> FaultType:
        """Sorteia o tipo de falha da próxima iteração."""
        if self._rng.random() > self.config.fault_probability:
            return FaultType.NONE
        return self._rng.choice(
            [
                FaultType.EXCEPTION,
                FaultType.TIMEOUT,
                FaultType.MALFORMED_PAYLOAD,
                FaultType.LATENCY_SPIKE,
                FaultType.RESOURCE_OVERFLOW,
            ]
        )

    def inject_sync(self, operation: Callable[[], Any], fault: FaultType) -> Any:
        """Executa aplicando a falha sorteada (operação síncrona)."""
        if fault is FaultType.EXCEPTION:
            raise RuntimeError(f"chaos: exceção injetada ({self.config.seed})")
        if fault is FaultType.TIMEOUT:
            import time

            time.sleep(self.config.latency_ms / 1000)
            raise TimeoutError("chaos: timeout injetado")
        if fault is FaultType.MALFORMED_PAYLOAD:
            return {"detected_type": "x", "signals": "MALFORMADO", "syscalls": []}
        if fault is FaultType.RESOURCE_OVERFLOW:
            return {"payload_bytes": self.config.payload_overflow}
        if fault is FaultType.LATENCY_SPIKE:
            import time

            time.sleep(self.config.latency_ms / 1000)
        return operation()

    def malformed_rea_stream(self) -> dict[str, Any]:
        """Payload de stream REA estruturalmente inválido."""
        choice: dict[str, Any] = self._rng.choice(
            [
                {"detected_type": "", "signals": [], "syscalls": []},
                {"detected_type": "x"},
                {"detected_type": "x", "signals": ["a"], "syscalls": []},
                {"detected_type": "x", "signals": [1], "syscalls": [], "extra": 1},
                {"signals": [1], "syscalls": []},
            ]
        )
        return choice

    def random_signals(self) -> list[int]:
        """Sinais aleatórios (inclui negativos e esparsos)."""
        size = self._rng.randint(1, 128)
        span = self._rng.randint(1, 64)
        return [self._rng.randrange(-span, span) for _ in range(size)]


# ------------------------------------------------------------
# Campanhas de caos
# ------------------------------------------------------------
async def chaos_sensor_pipeline(config: ChaosConfig, report: ChaosReport) -> None:
    """I1: sensor com falhas injetadas nunca derruba o loop homeostático."""
    injector = ChaosInjector(config)
    engine = MutacoreEngine()
    adaptation = RuntimeAdaptationEngine()

    for iteration in range(config.iterations):
        report.iterations += 1
        fault = injector.next_fault()
        if fault is not FaultType.NONE:
            report.record_fault(fault)

        class _ChaoticSimulator(SimulatedReaInterceptor):
            async def _capture_raw(self) -> dict[str, Any]:
                if fault is FaultType.MALFORMED_PAYLOAD:
                    return injector.malformed_rea_stream()
                if fault is FaultType.RESOURCE_OVERFLOW:
                    return {
                        "detected_type": "overflow",
                        "signals": [0] * (1 << 16),
                        "syscalls": ["read"],
                    }
                if fault is FaultType.EXCEPTION:
                    raise REAInterceptionError("chaos: sensor em falha")
                if fault is FaultType.LATENCY_SPIKE:
                    await asyncio.sleep(config.latency_ms / 1000)
                return await super()._capture_raw()

        simulator = _ChaoticSimulator(
            config=REAInterceptorConfig(sample_size=32, max_consecutive_failures=2)
        )
        harness_engine = MutacoreEngine(harness_factory=adaptation.make_harness_factory())

        try:
            async with simulator:
                await harness_engine.run(simulator.stream(count=2))
        except REAInterceptionError as exc:
            # Falha de sensor no start é contida; erro de núcleo não é
            if "não pode ser vazio" in str(exc) or "malformed" in str(exc).lower():
                report.operations_contained += 1
            else:
                report.invariant_violations.append(
                    f"iter {iteration}: falha de sensor vazou ao núcleo: {exc}"
                )
        except Exception as exc:  # noqa: BLE001 — o ponto é justamente capturar
            report.core_crashes.append(f"iter {iteration}: {type(exc).__name__}: {exc}")

        # I5: estado coerente após cada iteração
        contract = harness_engine.get_active_contract()
        if contract is not None and contract.buffer_size not in (1024, 4096):
            report.invariant_violations.append(
                f"iter {iteration}: buffer_size inválido: {contract.buffer_size}"
            )


async def chaos_sandbox_containment(config: ChaosConfig, report: ChaosReport) -> None:
    """I4: falhas repetidas abrem o circuito e não vazam ao chamador."""
    injector = ChaosInjector(config)
    registry = SandboxRegistry(
        SandboxPolicy(max_restarts=1, failure_threshold=3, operation_timeout=0.01)
    )
    registry.wrap(object(), component_type="chaos_component")

    for iteration in range(config.iterations):
        report.iterations += 1
        fault = injector.next_fault()
        if fault is not FaultType.NONE:
            report.record_fault(fault)

        def operation(harness: Any) -> Any:
            if fault is FaultType.EXCEPTION:
                raise RuntimeError("chaos: harness em falha")
            if fault is FaultType.LATENCY_SPIKE:
                import time

                time.sleep(config.latency_ms / 1000)
            return "ok"

        result = await registry.execute("chaos_component", operation)
        if not result.ok:
            report.operations_contained += 1

    # I4: circuito deve estar aberto após tantas falhas
    sandbox = registry.get("chaos_component")
    if sandbox is not None and sandbox.state.failures > 0 and not sandbox.circuit_open:
        report.invariant_violations.append(
            "circuit breaker não abriu apesar de falhas consecutivas"
        )


def chaos_schema_rejection(config: ChaosConfig, report: ChaosReport) -> None:
    """I3: todo payload malformado é rejeitado pelo schema."""
    injector = ChaosInjector(config)
    for _ in range(config.iterations):
        report.iterations += 1
        payload = injector.malformed_rea_stream()
        report.record_fault(FaultType.MALFORMED_PAYLOAD)
        try:
            validate_against_schema("rea_stream.schema.json", payload)
        except ContractValidationError:
            report.operations_contained += 1
        except Exception as exc:  # noqa: BLE001
            report.invariant_violations.append(
                f"erro inesperado ao rejeitar payload: {type(exc).__name__}"
            )


def chaos_entropy_invariants(config: ChaosConfig, report: ChaosReport) -> None:
    """I2: entropia sempre dentro dos limites matemáticos e a banda é coerente."""
    injector = ChaosInjector(config)
    engine = MutacoreEngine()
    for _ in range(config.iterations):
        report.iterations += 1
        signals = injector.random_signals()
        fault = injector.next_fault()
        if fault is FaultType.NONE:
            pass
        else:
            report.record_fault(fault)
            continue

        entropy = MutacoreEngine.compute_structural_entropy(signals)
        upper = len(set(signals)).bit_length() if len(set(signals)) > 1 else 0
        if entropy < 0:
            report.invariant_violations.append(f"entropia negativa: {entropy}")
        if len(set(signals)) > 1 and entropy > upper + 1e-9:
            report.invariant_violations.append(
                f"entropia {entropy} excede máximo teórico {upper}"
            )
        if len(set(signals)) == 1 and entropy != 0:
            report.invariant_violations.append(
                f"sinal homogêneo com entropia {entropy} (esperado 0)"
            )

        profile = EnvironmentProfile(
            component_type="chaos",
            structural_entropy=entropy,
            syscall_footprint=(),
        )
        contract = engine.adapt_interface(profile)
        expected_band = "chaotic" if entropy > engine.entropy_threshold else "stable"
        if contract.entropy_band != expected_band:
            report.invariant_violations.append(
                f"banda incorreta: entropia={entropy} banda={contract.entropy_band}"
            )


# ------------------------------------------------------------
# Execução
# ------------------------------------------------------------
async def run_chaos_suite(config: ChaosConfig) -> ChaosReport:
    """Executa todas as campanhas de caos."""
    report = ChaosReport()
    await chaos_sensor_pipeline(config, report)
    await chaos_sandbox_containment(config, report)
    chaos_schema_rejection(config, report)
    chaos_entropy_invariants(config, report)
    return report


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Campanha de caos MUTACORE")
    parser.add_argument("--iterations", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--probability", type=float, default=0.3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    config = ChaosConfig(
        seed=args.seed,
        iterations=args.iterations,
        fault_probability=args.probability,
    )
    report = asyncio.run(run_chaos_suite(config))

    print(json.dumps(report.as_dict(), indent=2) if args.json else report.summary())
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())