# tests/test_sandbox.py
"""Testes do Sandbox Lógico — isolamento e circuit breaker (Camada 3)."""

import asyncio

import pytest

from mutacore_engine import InterfaceContract, MutacoreEngine
from runtime_adaptation import RuntimeAdaptationEngine
from sandbox import (
    FailureKind,
    LogicalSandbox,
    SandboxPolicy,
    SandboxRegistry,
    SandboxResult,
)


def run(coro):
    return asyncio.run(coro)


class ExplodingHarness:
    """Harness que sempre falha — simula componente instável."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class StableHarness:
    """Harness funcional com contador de chamadas."""

    def __init__(self) -> None:
        self.calls = 0
        self.closed = False

    def pulse(self, payload: bytes = b"") -> int:
        self.calls += 1
        return len(payload)

    def close(self) -> None:
        self.closed = True


# ------------------------------------------------------------
# Testes: Política
# ------------------------------------------------------------
class TestPolicy:
    def test_defaults(self):
        policy = SandboxPolicy()
        assert policy.max_restarts == 3
        assert policy.operation_timeout > 0
        assert policy.failure_threshold == 5

    def test_invalid_policies_rejected(self):
        with pytest.raises(ValueError, match="max_restarts"):
            SandboxPolicy(max_restarts=-1)
        with pytest.raises(ValueError, match="operation_timeout"):
            SandboxPolicy(operation_timeout=0)
        with pytest.raises(ValueError, match="failure_threshold"):
            SandboxPolicy(failure_threshold=0)
        with pytest.raises(ValueError, match="max_payload_bytes"):
            SandboxPolicy(max_payload_bytes=0)


# ------------------------------------------------------------
# Testes: Contenção de falhas (invariante #4)
# ------------------------------------------------------------
class TestFailureContainment:
    def test_exception_is_contained(self):
        box = LogicalSandbox(StableHarness())

        def boom(harness):
            raise ValueError("falha interna")

        result = run(box.execute(boom))
        assert isinstance(result, SandboxResult)
        assert result.ok is False
        assert result.kind is FailureKind.EXCEPTION
        assert "ValueError" in result.error

    def test_exception_never_escapes_to_core(self):
        box = LogicalSandbox(StableHarness())

        async def scenario():
            # Contido: NÃO levanta ValueError para o núcleo
            result = await box.execute(lambda h: 1 / 0)
            assert result.ok is False
            # pipeline continua funcional
            return await box.execute(lambda h: "ok")

        assert run(scenario()).ok is True

    def test_timeout_is_contained(self):
        policy = SandboxPolicy(operation_timeout=0.02, max_restarts=0)
        box = LogicalSandbox(StableHarness(), policy=policy)

        async def slow(harness):
            await asyncio.sleep(1)

        result = run(box.execute(slow))
        assert result.ok is False
        assert result.kind is FailureKind.TIMEOUT

    def test_sync_execution_failure_contained(self):
        box = LogicalSandbox(StableHarness())

        def boom(harness):
            raise RuntimeError("sync boom")

        result = box.execute_sync(boom)
        assert result.ok is False
        assert result.kind is FailureKind.EXCEPTION

    def test_payload_limit_rejects_before_execution(self):
        box = LogicalSandbox(StableHarness(), policy=SandboxPolicy(max_payload_bytes=128))
        executed = []

        def operation(harness):
            executed.append(1)
            return "nunca"

        result = run(box.execute(operation, payload_size=999))
        assert result.ok is False
        assert result.kind is FailureKind.RESOURCE
        assert executed == []  # operação NÃO executada


# ------------------------------------------------------------
# Testes: Reinício e orçamento
# ------------------------------------------------------------
class TestRestart:
    def test_restart_budget_respected(self):
        policy = SandboxPolicy(max_restarts=2, failure_threshold=10)
        box = LogicalSandbox(ExplodingHarness(), policy=policy)

        result = run(box.execute(lambda h: 1 / 0))
        assert result.ok is False
        assert result.restarts_used == 3  # 1 tentativa + 2 reinícios
        assert box.state.restarts == 2

    def test_restart_with_factory_rebuilds_harness(self):
        built: list[StableHarness] = []

        def factory() -> StableHarness:
            harness = StableHarness()
            built.append(harness)
            return harness

        policy = SandboxPolicy(max_restarts=1, failure_threshold=10)
        box = LogicalSandbox(
            ExplodingHarness(), policy=policy, factory=factory
        )
        run(box.execute(lambda h: 1 / 0))
        assert len(built) == 1
        assert isinstance(box.harness, StableHarness)

    def test_restart_closes_harness_without_factory(self):
        harness = ExplodingHarness()
        policy = SandboxPolicy(max_restarts=1, failure_threshold=10)
        box = LogicalSandbox(harness, policy=policy)
        run(box.execute(lambda h: 1 / 0))
        assert harness.closed is True

    def test_no_restart_budget(self):
        policy = SandboxPolicy(max_restarts=0, failure_threshold=10)
        box = LogicalSandbox(ExplodingHarness(), policy=policy)
        result = run(box.execute(lambda h: 1 / 0))
        assert result.restarts_used == 1
        assert box.state.restarts == 0

    def test_recovery_after_restart(self):
        """Falha seguida de sucesso na MESMA execução → retry transparente."""
        state = {"fail": True}

        class Flaky:
            def operation(self) -> str:
                if state["fail"]:
                    state["fail"] = False
                    raise RuntimeError("instável")
                return "estável"

        box = LogicalSandbox(Flaky(), policy=SandboxPolicy(max_restarts=2))
        result = box.execute_sync(lambda h: h.operation())
        assert result.ok is True
        assert result.value == "estável"
        assert result.restarts_used == 1  # 1 falha contida + retry bem-sucedido
        assert box.state.restarts == 1


# ------------------------------------------------------------
# Testes: Circuit breaker
# ------------------------------------------------------------
class TestCircuitBreaker:
    def test_circuit_opens_after_threshold(self):
        policy = SandboxPolicy(max_restarts=0, failure_threshold=3)
        box = LogicalSandbox(ExplodingHarness(), policy=policy)
        for _ in range(3):
            run(box.execute(lambda h: 1 / 0))
        assert box.circuit_open is True
        assert "consecutivas" in box.state.last_error

    def test_open_circuit_fast_fails_without_executing(self):
        policy = SandboxPolicy(max_restarts=0, failure_threshold=1)
        box = LogicalSandbox(StableHarness(), policy=policy)
        run(box.execute(lambda h: 1 / 0))
        assert box.circuit_open is True

        executed = []
        result = run(box.execute(lambda h: executed.append(1)))
        assert result.ok is False
        assert result.kind is FailureKind.CIRCUIT_OPEN
        assert executed == []  # fast-fail: operação não toca o componente

    def test_success_resets_circuit(self):
        policy = SandboxPolicy(max_restarts=0, failure_threshold=3)
        box = LogicalSandbox(StableHarness(), policy=policy)
        run(box.execute(lambda h: 1 / 0))
        run(box.execute(lambda h: 1 / 0))
        assert box.circuit_open is False
        assert box.state.failures == 2

        ok = run(box.execute(lambda h: "ok"))
        assert ok.ok is True
        assert box.state.failures == 0  # contador resetado

        # falha de novo não abre o circuito imediatamente
        run(box.execute(lambda h: 1 / 0))
        assert box.circuit_open is False

    def test_manual_trip(self):
        box = LogicalSandbox(StableHarness())
        box.trip_circuit("motivo operacional")
        assert box.circuit_open is True
        result = run(box.execute(lambda h: "x"))
        assert result.kind is FailureKind.CIRCUIT_OPEN


# ------------------------------------------------------------
# Testes: Sucesso
# ------------------------------------------------------------
class TestSuccessPath:
    def test_successful_operation(self):
        box = LogicalSandbox(StableHarness())
        result = run(box.execute(lambda h: h.pulse(b"dados")))
        assert result.ok is True
        assert result.value == 5  # len(b"dados")
        assert result.duration_ms >= 0

    def test_async_operation_supported(self):
        box = LogicalSandbox(StableHarness())

        async def async_op(harness):
            await asyncio.sleep(0)
            return "async-ok"

        assert run(box.execute(async_op)).value == "async-ok"

    def test_success_counter(self):
        box = LogicalSandbox(StableHarness())
        run(box.execute(lambda h: 1))
        run(box.execute(lambda h: 2))
        assert box.state.successes == 2

    def test_component_type_resolution(self):
        contract = InterfaceContract(
            protocol="Deterministic_Sync_Harness",
            ui_mode="Rich_Terminal_Glyphs",
            buffer_size=1024,
            component_type="gpu_legacy",
            entropy_band="stable",
        )
        from mutacore_engine import ActiveHarness

        harness = ActiveHarness(harness_id="h1", contract=contract)
        box = LogicalSandbox(harness)
        assert box.state.component_type == "gpu_legacy"

    def test_state_as_dict(self):
        box = LogicalSandbox(StableHarness(), component_type="x")
        data = box.state.as_dict()
        assert data["component_type"] == "x"
        assert data["circuit_open"] is False


# ------------------------------------------------------------
# Testes: Registry
# ------------------------------------------------------------
class TestRegistry:
    def test_wrap_and_get(self):
        registry = SandboxRegistry()
        sandbox = registry.wrap(StableHarness(), component_type="dev_a")
        assert registry.get("dev_a") is sandbox

    def test_wrap_is_idempotent_per_component(self):
        registry = SandboxRegistry()
        first = registry.wrap(StableHarness(), component_type="dev_a")
        second = registry.wrap(StableHarness(), component_type="dev_a")
        assert first is second

    def test_execute_contained(self):
        registry = SandboxRegistry()
        registry.wrap(StableHarness(), component_type="dev_a")
        result = run(registry.execute("dev_a", lambda h: h.pulse(b"x")))
        assert result.ok is True
        assert registry.stats["executions"] == 1

    def test_unknown_component_rejected(self):
        registry = SandboxRegistry()
        result = run(registry.execute("inexistente", lambda h: 1))
        assert result.ok is False
        assert "não registrado" in result.error

    def test_contained_failures_counted(self):
        registry = SandboxRegistry(SandboxPolicy(max_restarts=0, failure_threshold=10))
        registry.wrap(ExplodingHarness(), component_type="dev_a")
        run(registry.execute("dev_a", lambda h: 1 / 0))
        assert registry.stats["contained_failures"] == 1

    def test_isolation_between_components(self):
        """Falha em um componente NÃO afeta o outro (isolamento de ecossistema)."""
        registry = SandboxRegistry(SandboxPolicy(max_restarts=0, failure_threshold=1))
        registry.wrap(ExplodingHarness(), component_type="ruim")
        registry.wrap(StableHarness(), component_type="bom")

        bad = run(registry.execute("ruim", lambda h: 1 / 0))
        good = run(registry.execute("bom", lambda h: h.pulse(b"ok")))

        assert bad.ok is False
        assert good.ok is True  # componente saudável continua operando
        assert registry.stats["open_circuits"] == 1

    def test_wrap_all(self):
        registry = SandboxRegistry()
        harnesses = [StableHarness(), StableHarness()]
        sandboxes = registry.wrap_all(harnesses)
        assert len(sandboxes) == 2
        assert registry.stats["sandboxes"] == 2

    def test_close_all(self):
        registry = SandboxRegistry()
        harness = StableHarness()
        registry.wrap(harness, component_type="dev")
        registry.close_all()
        assert harness.closed is True
        assert registry.stats["sandboxes"] == 0


# ------------------------------------------------------------
# Testes: Integração Fases 2+3 (bindings + sandbox)
# ------------------------------------------------------------
class TestPipelineIntegration:
    def test_generated_binding_inside_sandbox(self):
        """Binding real gerado executado sob isolamento do sandbox."""
        adaptation = RuntimeAdaptationEngine()
        mutacore = MutacoreEngine(harness_factory=adaptation.make_harness_factory())
        contract = mutacore.adapt_interface(
            {"component_type": "chaos_bus", "structural_entropy": 6.0}
        )
        harness = mutacore.spawn_harness(contract)

        # Instancia o binding gerado a partir do source
        namespace: dict = {}
        exec(harness.artifact.source, namespace)  # noqa: S102
        instance = namespace[harness.artifact.entrypoint]()
        harness.artifact = instance

        registry = SandboxRegistry(SandboxPolicy(operation_timeout=1.0))
        registry.wrap(harness)

        async def async_op(h):
            return await h.artifact.pulse(b"payload-real")

        result = run(registry.execute("chaos_bus", async_op))
        assert result.ok is True
        assert result.value == len(b"payload-real")

    def test_failing_binding_contained_by_sandbox(self):
        adaptation = RuntimeAdaptationEngine()
        mutacore = MutacoreEngine(harness_factory=adaptation.make_harness_factory())
        contract = mutacore.adapt_interface(
            {"component_type": "gpu", "structural_entropy": 0.0}
        )
        harness = mutacore.spawn_harness(contract)
        namespace: dict = {}
        exec(harness.artifact.source, namespace)  # noqa: S102
        instance = namespace[harness.artifact.entrypoint]()
        instance.close()  # binding encerrado → pulse falha

        box = LogicalSandbox(
            instance,
            component_type="gpu",
            policy=SandboxPolicy(max_restarts=0, failure_threshold=5),
        )
        result = run(box.execute(lambda h: h.pulse(b"x")))
        assert result.ok is False
        assert result.kind is FailureKind.EXCEPTION
        assert box.circuit_open is False  # 1 falha < threshold