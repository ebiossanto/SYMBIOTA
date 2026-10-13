# tests/test_chaos.py
"""Testes da campanha de caos — garantias de isolamento sob falhas."""

import asyncio
import json

import pytest

from chaos import (
    ChaosConfig,
    ChaosInjector,
    ChaosReport,
    FaultType,
    run_chaos_suite,
)


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------
# Testes: Configuração e injetor
# ------------------------------------------------------------
class TestChaosConfig:
    def test_defaults(self):
        config = ChaosConfig()
        assert config.iterations == 200
        assert config.seed == 42
        assert 0 <= config.fault_probability <= 1

    def test_invalid_config_rejected(self):
        with pytest.raises(ValueError, match="iterations"):
            ChaosConfig(iterations=0)
        with pytest.raises(ValueError, match="fault_probability"):
            ChaosConfig(fault_probability=1.5)


class TestChaosInjector:
    def test_deterministic_with_seed(self):
        injector_a = ChaosInjector(ChaosConfig(seed=7))
        injector_b = ChaosInjector(ChaosConfig(seed=7))
        assert [injector_a.next_fault() for _ in range(20)] == [
            injector_b.next_fault() for _ in range(20)
        ]

    def test_different_seeds_diverge(self):
        a = ChaosInjector(ChaosConfig(seed=1))
        b = ChaosInjector(ChaosConfig(seed=2))
        assert [a.next_fault() for _ in range(20)] != [
            b.next_fault() for _ in range(20)
        ]

    def test_zero_probability_yields_no_faults(self):
        injector = ChaosInjector(ChaosConfig(fault_probability=0.0))
        assert all(injector.next_fault() is FaultType.NONE for _ in range(50))

    def test_one_probability_yields_all_faults(self):
        injector = ChaosInjector(ChaosConfig(fault_probability=1.0))
        faults = [injector.next_fault() for _ in range(50)]
        assert all(f is not FaultType.NONE for f in faults)

    def test_malformed_payloads_are_invalid(self):
        from contracts import ContractValidationError, validate_against_schema

        injector = ChaosInjector(ChaosConfig())
        for _ in range(30):
            payload = injector.malformed_rea_stream()
            with pytest.raises(ContractValidationError):
                validate_against_schema("rea_stream.schema.json", payload)

    def test_random_signals_non_empty(self):
        injector = ChaosInjector(ChaosConfig())
        for _ in range(30):
            signals = injector.random_signals()
            assert len(signals) >= 1
            assert all(isinstance(s, int) for s in signals)

    def test_inject_sync_exception(self):
        injector = ChaosInjector(ChaosConfig())
        with pytest.raises(RuntimeError, match="chaos"):
            injector.inject_sync(lambda: "nunca", FaultType.EXCEPTION)

    def test_inject_sync_passthrough(self):
        injector = ChaosInjector(ChaosConfig())
        assert injector.inject_sync(lambda: "ok", FaultType.NONE) == "ok"


# ------------------------------------------------------------
# Testes: Relatório
# ------------------------------------------------------------
class TestChaosReport:
    def test_report_starts_passing(self):
        report = ChaosReport()
        assert report.passed is True

    def test_violation_fails_report(self):
        report = ChaosReport()
        report.invariant_violations.append("violação")
        assert report.passed is False

    def test_core_crash_fails_report(self):
        report = ChaosReport()
        report.core_crashes.append("crash")
        assert report.passed is False

    def test_as_dict_and_summary(self):
        report = ChaosReport(iterations=10)
        report.record_fault(FaultType.EXCEPTION)
        data = report.as_dict()
        assert data["faults_injected"] == 1
        assert data["faults_by_type"]["exception"] == 1
        json.dumps(data)
        assert "RESULTADO: PASS" in report.summary()


# ------------------------------------------------------------
# Testes: Campanhas (o objetivo real — invariantes sob caos)
# ------------------------------------------------------------
class TestChaosInvariants:
    @pytest.mark.parametrize("seed", [1, 7, 42, 123])
    def test_suite_passes_across_seeds(self, seed):
        report = run(run_chaos_suite(ChaosConfig(seed=seed, iterations=25)))
        assert report.passed, report.as_dict()
        assert report.core_crashes == []
        assert report.invariant_violations == []

    def test_faults_actually_injected(self):
        """A campanha deve exercitar falhas de verdade (não ser vácua)."""
        report = run(run_chaos_suite(ChaosConfig(seed=42, iterations=40)))
        assert report.faults_injected > 0
        assert report.operations_contained > 0

    def test_core_survives_hostile_sensor(self):
        """I1: sensor que sempre falha não derruba o núcleo."""
        from mutacore_engine import MutacoreEngine
        from rea_interceptor import (
            REAInterceptorConfig,
            REAInterceptionError,
            SimulatedReaInterceptor,
        )

        class HostileSimulator(SimulatedReaInterceptor):
            async def _capture_raw(self):
                raise REAInterceptionError("caos: sensor sempre falha")

        simulator = HostileSimulator(
            config=REAInterceptorConfig(sample_size=16, max_consecutive_failures=2)
        )
        engine = MutacoreEngine()

        async def scenario():
            async with simulator:
                return await engine.run(simulator.stream(count=10))

        harnesses = run(scenario())
        assert harnesses == []
        # Núcleo preservado e funcional
        contract = engine.adapt_interface(
            {"component_type": "pos_caos", "structural_entropy": 0.0}
        )
        assert contract.entropy_band == "stable"

    def test_circuit_opens_under_sustained_failure(self):
        """I4: falhas sustentadas abrem o circuito (fail-fast)."""
        from sandbox import SandboxPolicy, SandboxRegistry

        registry = SandboxRegistry(
            SandboxPolicy(max_restarts=0, failure_threshold=3)
        )
        registry.wrap(object(), component_type="ruim")

        def boom(harness):
            raise RuntimeError("sempre falha")

        for _ in range(3):
            result = run(registry.execute("ruim", boom))
            assert result.ok is False

        sandbox = registry.get("ruim")
        assert sandbox.circuit_open is True

        # Após abrir, nem executa a operação
        calls = []
        result = run(registry.execute("ruim", lambda h: calls.append(1)))
        assert result.ok is False
        assert calls == []

    def test_malformed_payload_always_rejected(self):
        """I3: schema rejeita qualquer payload estruturalmente inválido."""
        from contracts import ContractValidationError, validate_against_schema

        malformed = [
            {},
            {"detected_type": "x"},
            {"signals": [1]},
            {"detected_type": "", "signals": [1], "syscalls": []},
            {"detected_type": "x", "signals": [], "syscalls": []},
            {"detected_type": "x", "signals": [1.5], "syscalls": []},
            {"detected_type": "x", "signals": [1], "syscalls": [1]},
        ]
        for payload in malformed:
            with pytest.raises(ContractValidationError):
                validate_against_schema("rea_stream.schema.json", payload)

    def test_entropy_bounds_always_hold(self):
        """I2: entropia dentro dos limites matemáticos para qualquer entrada."""
        from mutacore_engine import MutacoreEngine

        cases = [
            [0],
            [0, 0, 0],
            [0, 1],
            [0, 1, 0, 1],
            [-5, -5, 3, 3],
            list(range(1000)),
            [0] * 999 + [1],
        ]
        for signals in cases:
            entropy = MutacoreEngine.compute_structural_entropy(signals)
            assert 0 <= entropy <= 20
            if len(set(signals)) == 1:
                assert entropy == 0.0

    def test_pipeline_state_coherent_after_chaos(self):
        """I5: contrato ativo sempre válido após o caos."""
        from chaos import chaos_entropy_invariants

        report = ChaosReport()
        chaos_entropy_invariants(ChaosConfig(seed=99, iterations=50), report)
        assert report.invariant_violations == []