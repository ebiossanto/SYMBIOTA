"""benchmarks.py — Fase 4: Benchmarks de latência do MUTACORE.

Mede a latência das operações críticas do pipeline e verifica o orçamento
de **p95 < 10 ms** (spec: docs/CONTINUITY.md, Fase 4).

Execução standalone:
    python benchmarks.py            # suíte completa
    python benchmarks.py --json     # saída JSON
    python benchmarks.py --iterations 500
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from mutacore_engine import MutacoreEngine
from rea_interceptor import (
    CHAOS_PROFILE,
    STABLE_PROFILE,
    REAInterceptorConfig,
    SimulatedReaInterceptor,
)
from runtime_adaptation import RuntimeAdaptationEngine
from sandbox import SandboxPolicy, SandboxRegistry
from volo_ui import TerminalCapabilities, VoloUIRenderer

# Orçamento de latência (spec — Fase 4)
LATENCY_BUDGET_MS: float = 10.0


@dataclass
class BenchmarkResult:
    """Resultado estatístico de um benchmark."""

    name: str
    iterations: int
    samples_ms: list[float] = field(default_factory=list)

    def _percentile(self, pct: float) -> float:
        if not self.samples_ms:
            return 0.0
        ordered = sorted(self.samples_ms)
        index = min(len(ordered) - 1, int(round((pct / 100) * (len(ordered) - 1))))
        return ordered[index]

    @property
    def mean_ms(self) -> float:
        return statistics.fmean(self.samples_ms) if self.samples_ms else 0.0

    @property
    def p50_ms(self) -> float:
        return self._percentile(50)

    @property
    def p95_ms(self) -> float:
        return self._percentile(95)

    @property
    def p99_ms(self) -> float:
        return self._percentile(99)

    @property
    def max_ms(self) -> float:
        return max(self.samples_ms) if self.samples_ms else 0.0

    def within_budget(self, budget_ms: float = LATENCY_BUDGET_MS) -> bool:
        return self.p95_ms < budget_ms

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "iterations": self.iterations,
            "mean_ms": round(self.mean_ms, 4),
            "p50_ms": round(self.p50_ms, 4),
            "p95_ms": round(self.p95_ms, 4),
            "p99_ms": round(self.p99_ms, 4),
            "max_ms": round(self.max_ms, 4),
            "within_budget": self.within_budget(),
        }


class BenchmarkSuite:
    """Executor de benchmarks com aquecimento e medição de percentis."""

    def __init__(
        self,
        iterations: int = 200,
        warmup: int = 20,
        budget_ms: float = LATENCY_BUDGET_MS,
    ) -> None:
        self.iterations = iterations
        self.warmup = warmup
        self.budget_ms = budget_ms
        self.results: list[BenchmarkResult] = []

    def measure(
        self, name: str, operation: Callable[[], Any]
    ) -> BenchmarkResult:
        """Mede uma operação síncrona."""
        for _ in range(self.warmup):
            operation()
        samples: list[float] = []
        for _ in range(self.iterations):
            started = time.perf_counter()
            operation()
            samples.append((time.perf_counter() - started) * 1000)
        result = BenchmarkResult(name=name, iterations=self.iterations, samples_ms=samples)
        self.results.append(result)
        return result

    def measure_async(
        self, name: str, operation: Callable[[], Any]
    ) -> BenchmarkResult:
        """Mede uma operação assíncrona (corrotina)."""

        async def runner() -> None:
            for _ in range(self.warmup):
                await operation()
            samples: list[float] = []
            for _ in range(self.iterations):
                started = time.perf_counter()
                await operation()
                samples.append((time.perf_counter() - started) * 1000)
            result = BenchmarkResult(
                name=name, iterations=self.iterations, samples_ms=samples
            )
            self.results.append(result)

        asyncio.run(runner())
        return self.results[-1]

    # --------------------------------------------------------
    # Relatórios
    # --------------------------------------------------------
    @property
    def all_within_budget(self) -> bool:
        return all(r.within_budget(self.budget_ms) for r in self.results)

    @property
    def violations(self) -> list[BenchmarkResult]:
        return [r for r in self.results if not r.within_budget(self.budget_ms)]

    def report(self) -> str:
        header = f"{'benchmark':<28} {'iters':>6} {'mean':>9} {'p50':>9} {'p95':>9} {'max':>9}  status"
        lines = [header, "-" * len(header)]
        for r in self.results:
            status = "OK" if r.within_budget(self.budget_ms) else "VIOLATION"
            lines.append(
                f"{r.name:<28} {r.iterations:>6} {r.mean_ms:>8.3f}ms "
                f"{r.p50_ms:>8.3f}ms {r.p95_ms:>8.3f}ms {r.max_ms:>8.3f}ms  {status}"
            )
        lines.append("-" * len(header))
        lines.append(
            f"orçamento: p95 < {self.budget_ms}ms | "
            f"{len(self.results) - len(self.violations)}/{len(self.results)} dentro"
        )
        return "\n".join(lines)

    def as_dict(self) -> dict[str, Any]:
        return {
            "iterations": self.iterations,
            "warmup": self.warmup,
            "budget_ms": self.budget_ms,
            "all_within_budget": self.all_within_budget,
            "results": [r.as_dict() for r in self.results],
        }


# ------------------------------------------------------------
# Definição dos benchmarks
# ------------------------------------------------------------
def build_suite(iterations: int = 200) -> BenchmarkSuite:
    """Monta a suíte de benchmarks do pipeline MUTACORE."""
    suite = BenchmarkSuite(iterations=iterations)
    engine = MutacoreEngine()
    adaptation = RuntimeAdaptationEngine()
    registry = SandboxRegistry(SandboxPolicy(operation_timeout=1.0))
    renderer = VoloUIRenderer(TerminalCapabilities(width=100, height=30))

    stable_profile = engine.read_environment_via_rea(
        {
            "detected_type": STABLE_PROFILE.name,
            "signals": [0] * 64,
            "syscalls": list(STABLE_PROFILE.syscalls),
        }
    )
    chaos_profile = engine.read_environment_via_rea(
        {
            "detected_type": CHAOS_PROFILE.name,
            "signals": [i % 32 for i in range(64)],
            "syscalls": list(CHAOS_PROFILE.syscalls),
        }
    )
    stable_contract = engine.adapt_interface(stable_profile)
    chaos_contract = engine.adapt_interface(chaos_profile)

    # 1. Núcleo: entropia estrutural
    suite.measure(
        "core.entropy",
        lambda: MutacoreEngine.compute_structural_entropy(
            [i % 32 for i in range(64)]
        ),
    )

    # 2. Núcleo: leitura de ambiente + adaptação
    def adapt_cycle() -> None:
        engine.adapt_interface(chaos_profile)

    suite.measure("core.adapt_interface", adapt_cycle)

    # 3. Camada 3: geração de binding (frio — sem cache)
    cold = RuntimeAdaptationEngine(use_cache=False)
    suite.measure("adaptation.binding_cold", lambda: cold.generate(chaos_contract))

    # 4. Camada 3: geração de binding (quente — cache)
    warm = RuntimeAdaptationEngine(use_cache=True)
    warm.generate(chaos_contract)  # aquece o cache
    suite.measure("adaptation.binding_cached", lambda: warm.generate(chaos_contract))

    # 5. Camada 3: spawn de harness com factory de bindings
    spawner = MutacoreEngine(harness_factory=adaptation.make_harness_factory())
    suite.measure(
        "adaptation.harness_spawn", lambda: spawner.spawn_harness(stable_contract)
    )

    # 6. Sandbox: execução contida
    sandbox = registry.wrap(object(), component_type="bench")
    suite.measure_async(
        "sandbox.execute", lambda: sandbox.execute(lambda h: "ok")
    )

    # 7. Camada 4: renderização do Volo-UI
    suite.measure(
        "ui.render_panel",
        lambda: renderer.render(
            component_type="chaos_bus",
            protocol=chaos_contract.protocol,
            entropy=5.0,
            entropy_band="chaotic",
            buffer_size=4096,
            ui_mode="Rich_Terminal_Glyphs",
        ),
    )

    # 8. Pipeline completo (sensor → núcleo → binding), assíncrono
    interceptor = SimulatedReaInterceptor(
        (CHAOS_PROFILE,), seed=42, config=REAInterceptorConfig(sample_size=64)
    )
    pipeline_engine = MutacoreEngine(harness_factory=adaptation.make_harness_factory())

    async def full_cycle() -> None:
        async with interceptor:
            await pipeline_engine.run(interceptor.stream(count=1))

    suite.measure_async("pipeline.full_cycle", full_cycle)

    return suite


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmarks MUTACORE")
    parser.add_argument("--iterations", type=int, default=200)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--budget", type=float, default=LATENCY_BUDGET_MS)
    parser.add_argument("--json", action="store_true", help="saída em JSON")
    args = parser.parse_args(argv)

    suite = BenchmarkSuite(
        iterations=args.iterations, warmup=args.warmup, budget_ms=args.budget
    )
    # Reexecuta a construção usando a suíte configurada
    default = build_suite(iterations=args.iterations)
    suite.results = default.results

    if args.json:
        print(json.dumps(suite.as_dict(), indent=2))
    else:
        print(suite.report())

    return 0 if suite.all_within_budget else 1


if __name__ == "__main__":
    sys.exit(main())