# tests/test_properties.py
"""Property-based testing (Hypothesis) — invariantes para entradas arbitrárias.

Estratégia: em vez de casos fixos, geramos entradas variadas e verificamos
propriedades que devem valer SEMPRE (dívida técnica #5 do roadmap).
"""

import asyncio
import math
import string

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from contracts import (
    ContractValidationError,
    deserialize_rea_stream,
    serialize_rea_stream,
    validate_against_schema,
)
from hodge_automation import HodgeBlockTester
from mutacore_engine import EnvironmentProfile, MutacoreEngine, ReaStream
from runtime_adaptation import BindingLanguage, RuntimeAdaptationEngine
from sandbox import FailureKind, SandboxPolicy, SandboxRegistry
from volo_ui import ColorLevel, TerminalCapabilities, VoloUIRenderer, visible_width

# ------------------------------------------------------------
# Estratégias
# ------------------------------------------------------------
component_types = st.text(
    alphabet=string.ascii_letters + string.digits + "-_.",
    min_size=1,
    max_size=24,
)

signal_lists = st.lists(st.integers(min_value=-(2**20), max_value=2**20), min_size=1, max_size=256)

entropies = st.floats(min_value=0.0, max_value=16.0, allow_nan=False, allow_infinity=False)

syscall_lists = st.lists(
    st.text(alphabet=string.ascii_lowercase + "_", min_size=1, max_size=12),
    max_size=8,
)


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------
# Núcleo: entropia estrutural
# ------------------------------------------------------------
class TestEntropyProperties:
    @given(signals=signal_lists)
    def test_entropy_non_negative(self, signals):
        entropy = MutacoreEngine.compute_structural_entropy(signals)
        assert entropy >= 0.0

    @given(signals=signal_lists)
    def test_entropy_bounded_by_log2_distinct(self, signals):
        entropy = MutacoreEngine.compute_structural_entropy(signals)
        distinct = len(set(signals))
        max_entropy = math.log2(distinct) if distinct > 1 else 0.0
        assert entropy <= max_entropy + 1e-9

    @given(signals=signal_lists)
    def test_entropy_permutation_invariant(self, signals):
        """Reordenar os sinais não altera a entropia (reversão + rotação)."""
        base = MutacoreEngine.compute_structural_entropy(signals)
        reversed_entropy = MutacoreEngine.compute_structural_entropy(list(reversed(signals)))
        assert base == pytest.approx(reversed_entropy)

        if len(signals) > 1:
            half = len(signals) // 2
            rotated = signals[half:] + signals[:half]
            assert base == pytest.approx(
                MutacoreEngine.compute_structural_entropy(rotated)
            )

    @given(value=st.integers(min_value=-(2**20), max_value=2**20), count=st.integers(1, 100))
    def test_homogeneous_signals_zero_entropy(self, value, count):
        entropy = MutacoreEngine.compute_structural_entropy([value] * count)
        assert entropy == 0.0

    @given(signals=signal_lists)
    def test_entropy_deterministic(self, signals):
        first = MutacoreEngine.compute_structural_entropy(signals)
        second = MutacoreEngine.compute_structural_entropy(signals)
        assert first == second


# ------------------------------------------------------------
# Núcleo: adaptação de interface
# ------------------------------------------------------------
class TestAdaptationProperties:
    @given(
        entropy=entropies,
        component=component_types,
        threshold=st.floats(min_value=0.1, max_value=12.0, allow_nan=False),
    )
    def test_band_matches_threshold(self, entropy, component, threshold):
        engine = MutacoreEngine(entropy_threshold=threshold)
        profile = EnvironmentProfile(
            component_type=component or "c",
            structural_entropy=entropy,
            syscall_footprint=(),
        )
        contract = engine.adapt_interface(profile)
        expected = "chaotic" if entropy > threshold else "stable"
        assert contract.entropy_band == expected

    @given(entropy=entropies, component=component_types)
    def test_contract_always_internally_consistent(self, entropy, component):
        engine = MutacoreEngine()
        contract = engine.adapt_interface(
            EnvironmentProfile(
                component_type=component or "c",
                structural_entropy=entropy,
                syscall_footprint=(),
            )
        )
        if contract.entropy_band == "chaotic":
            assert contract.protocol == "Asynchronous_Stochastic_Relaxation"
            assert contract.buffer_size == 4096
            assert contract.ui_mode == "Minimalist_Terminal_Matrix"
        else:
            assert contract.protocol == "Deterministic_Sync_Harness"
            assert contract.buffer_size == 1024
            assert contract.ui_mode == "Rich_Terminal_Glyphs"

    @given(entropy=entropies)
    def test_adaptation_is_pure_and_repeatable(self, entropy):
        engine = MutacoreEngine()
        profile = EnvironmentProfile(
            component_type="x", structural_entropy=entropy, syscall_footprint=()
        )
        first = engine.adapt_interface(profile)
        second = engine.adapt_interface(profile)
        assert first == second


# ------------------------------------------------------------
# Contratos: roundtrip de payload válido
# ------------------------------------------------------------
class TestContractRoundtripProperties:
    @given(
        component=component_types,
        signals=signal_lists,
        syscalls=syscall_lists,
        signature=st.text(alphabet=string.hexdigits, min_size=0, max_size=64),
    )
    def test_rea_stream_roundtrip(self, component, signals, syscalls, signature):
        assume(component.strip() != "")
        payload = {
            "detected_type": component,
            "signals": signals,
            "syscalls": syscalls,
            "memory_signature": signature,
            "entropy_estimate": None,
        }
        validate_against_schema("rea_stream.schema.json", payload)
        restored = deserialize_rea_stream(serialize_rea_stream(ReaStream.from_mapping(payload)))
        assert restored.detected_type == component
        assert list(restored.signals) == signals
        assert list(restored.syscalls) == syscalls

    @given(entropy=entropies, component=component_types)
    def test_profile_roundtrip(self, entropy, component):
        assume(component.strip() != "")
        profile = EnvironmentProfile(
            component_type=component,
            structural_entropy=entropy,
            syscall_footprint=("read", "mmap"),
        )
        from contracts import deserialize_profile, serialize_profile

        restored = deserialize_profile(serialize_profile(profile))
        assert restored == profile

    @given(entropy=entropies, component=component_types)
    def test_contract_roundtrip(self, entropy, component):
        assume(component.strip() != "")
        engine = MutacoreEngine()
        contract = engine.adapt_interface(
            EnvironmentProfile(
                component_type=component, structural_entropy=entropy, syscall_footprint=()
            )
        )
        from contracts import deserialize_contract, serialize_contract

        restored = deserialize_contract(serialize_contract(contract))
        assert restored == contract


# ------------------------------------------------------------
# Camada 3: geração de bindings
# ------------------------------------------------------------
class TestBindingGenerationProperties:
    @given(component=component_types)
    def test_generated_python_always_parses(self, component):
        assume(component.strip() != "")
        from mutacore_engine import InterfaceContract

        engine = RuntimeAdaptationEngine()
        binding = engine.generate(
            InterfaceContract(
                protocol="Deterministic_Sync_Harness",
                ui_mode="Rich_Terminal_Glyphs",
                buffer_size=1024,
                component_type=component,
                entropy_band="stable",
            )
        )
        binding.validate()  # levanta se a sintaxe for inválida

    @given(
        component=component_types,
        entropy=entropies,
    )
    def test_generated_binding_is_executable(self, component, entropy):
        assume(component.strip() != "")
        engine = MutacoreEngine()
        contract = engine.adapt_interface(
            EnvironmentProfile(
                component_type=component, structural_entropy=entropy, syscall_footprint=()
            )
        )
        adaptation = RuntimeAdaptationEngine()
        binding = adaptation.generate(contract)
        namespace: dict = {}
        exec(binding.source, namespace)  # noqa: S102 — propriedade sob teste
        instance = namespace[binding.entrypoint]()
        payload = b"prop-test"
        expected = min(len(payload), binding.buffer_size)

        if binding.is_async:
            written = asyncio.run(instance.pulse(payload))
        else:
            written = instance.pulse(payload)
        assert written == expected
        instance.close()

    @given(entropy=entropies)
    def test_async_flag_matches_protocol(self, entropy):
        from mutacore_engine import InterfaceContract

        engine = MutacoreEngine()
        contract = engine.adapt_interface(
            EnvironmentProfile(
                component_type="x", structural_entropy=entropy, syscall_footprint=()
            )
        )
        binding = RuntimeAdaptationEngine().generate(contract)
        assert binding.is_async == contract.protocol.startswith("Asynchronous")

    @given(component=component_types, entropy=entropies)
    def test_julia_binding_structure(self, component, entropy):
        assume(component.strip() != "")
        from mutacore_engine import InterfaceContract

        adaptation = RuntimeAdaptationEngine(languages=(BindingLanguage.JULIA,))
        binding = adaptation.generate(
            InterfaceContract(
                protocol="Deterministic_Sync_Harness",
                ui_mode="Rich_Terminal_Glyphs",
                buffer_size=1024,
                component_type=component,
                entropy_band="stable",
            )
        )
        assert binding.source.count("function") >= 3
        assert "module" in binding.source


# ------------------------------------------------------------
# Camada 3: sandbox
# ------------------------------------------------------------
class TestSandboxProperties:
    @given(
        exception_type=st.sampled_from(
            [ValueError, RuntimeError, TypeError, KeyError, ZeroDivisionError, OSError]
        ),
        message=st.text(max_size=40),
    )
    def test_sandbox_contains_any_exception(self, exception_type, message):
        sandbox_box = __import__("sandbox").LogicalSandbox(
            object(), policy=SandboxPolicy(max_restarts=0, failure_threshold=10)
        )

        def boom(harness):
            raise exception_type(message)

        result = asyncio.run(sandbox_box.execute(boom))
        assert result.ok is False
        assert result.kind is FailureKind.EXCEPTION

    @given(value=st.integers(min_value=-(2**31), max_value=2**31))
    def test_sandbox_passes_values_through(self, value):
        sandbox_box = __import__("sandbox").LogicalSandbox(object())
        result = asyncio.run(sandbox_box.execute(lambda h: value))
        assert result.ok is True
        assert result.value == value

    @given(threshold=st.integers(min_value=1, max_value=20))
    def test_circuit_opens_exactly_at_threshold(self, threshold):
        policy = SandboxPolicy(max_restarts=0, failure_threshold=threshold)
        registry = SandboxRegistry(policy)
        registry.wrap(object(), component_type="c")

        for i in range(threshold - 1):
            asyncio.run(registry.execute("c", lambda h: 1 / 0))
            assert registry.get("c").circuit_open is False, f"abriu cedo em {i}"
        asyncio.run(registry.execute("c", lambda h: 1 / 0))
        assert registry.get("c").circuit_open is True

    @given(size=st.integers(min_value=0, max_value=4096))
    def test_payload_limit_never_leaks(self, size):
        policy = SandboxPolicy(max_restarts=0, max_payload_bytes=100, failure_threshold=10)
        sandbox_box = __import__("sandbox").LogicalSandbox(object(), policy=policy)
        executed = []

        def op(harness):
            executed.append(1)
            return "nunca"

        result = asyncio.run(sandbox_box.execute(op, payload_size=size))
        if size > 100:
            assert result.ok is False and executed == []
        else:
            assert result.ok is True and executed == [1]


# ------------------------------------------------------------
# Camada 4: Volo-UI
# ------------------------------------------------------------
class TestUiProperties:
    @given(
        width=st.integers(min_value=20, max_value=200),
        entropy=entropies,
        component=component_types,
        unicode_ok=st.booleans(),
    )
    def test_width_invariant_always_holds(self, width, entropy, component, unicode_ok):
        ui = VoloUIRenderer(
            TerminalCapabilities(
                width=width,
                height=24,
                color_level=ColorLevel.ANSI256 if unicode_ok else ColorLevel.NONE,
                unicode_support=unicode_ok,
                is_tty=True,
            )
        )
        frame = ui.render(
            component_type=component or "c",
            protocol="Asynchronous_Stochastic_Relaxation",
            entropy=entropy,
            entropy_band="chaotic",
            buffer_size=4096,
            ui_mode="Rich_Terminal_Glyphs",
        )
        for line in frame.splitlines():
            assert visible_width(line) <= width

    @given(width=st.integers(min_value=20, max_value=200), entropy=entropies)
    def test_render_never_raises(self, width, entropy):
        ui = VoloUIRenderer(TerminalCapabilities(width=width, height=24))
        frame = ui.render(
            component_type="x" * 100,
            protocol="Deterministic_Sync_Harness",
            entropy=entropy,
            entropy_band="stable",
            buffer_size=1024,
            ui_mode="Minimalist_Terminal_Matrix",
        )
        assert isinstance(frame, str)
        assert frame.strip() != "" or width <= 20


# ------------------------------------------------------------
# Hodge: matrizes geradas sempre válidas
# ------------------------------------------------------------
class TestHodgeProperties:
    @given(dimension=st.integers(min_value=1, max_value=24))
    def test_generated_matrix_always_orthogonal(self, dimension):
        tester = HodgeBlockTester(dimension=dimension)
        matrix = tester.generate_hodge_matrix()
        assert tester.verify_orthogonal_decomposition(matrix)
        assert matrix.shape == (2 * dimension, 2 * dimension)

    @given(dimension=st.integers(min_value=1, max_value=12))
    def test_perturbation_breaks_orthogonality(self, dimension):
        tester = HodgeBlockTester(dimension=dimension)
        matrix = tester.generate_hodge_matrix()
        matrix[0, dimension] = 1.0
        assert not tester.verify_orthogonal_decomposition(matrix)


# ------------------------------------------------------------
# Schema: rejeição é total
# ------------------------------------------------------------
class TestSchemaRejectionProperties:
    @given(
        signals=st.lists(
            # Floats sem parte fracionária SÃO inteiros válidos no JSON Schema
            st.one_of(
                st.text(min_size=1, max_size=6),
                st.floats(min_value=1e6, max_value=1e7).filter(lambda f: not f.is_integer()),
            ),
            min_size=1,
        )
    )
    def test_non_integer_signals_rejected(self, signals):
        payload = {"detected_type": "x", "signals": signals, "syscalls": []}
        with pytest.raises(ContractValidationError):
            validate_against_schema("rea_stream.schema.json", payload)

    @given(entropy=st.floats(max_value=-0.1, allow_nan=False, allow_infinity=False))
    def test_negative_entropy_rejected(self, entropy):
        payload = {
            "component_type": "x",
            "structural_entropy": entropy,
            "syscall_footprint": [],
        }
        with pytest.raises(ContractValidationError):
            validate_against_schema("environment_profile.schema.json", payload)

    @given(protocol=st.text(min_size=1, max_size=30))
    def test_unknown_protocol_rejected(self, protocol):
        payload = {
            "protocol": protocol,
            "ui_mode": "Rich_Terminal_Glyphs",
            "buffer_size": 1024,
            "component_type": "x",
            "entropy_band": "stable",
        }
        try:
            validate_against_schema("interface_contract.schema.json", payload)
        except ContractValidationError:
            pass
        else:
            assume(False)  # protocolo precisa ser um dos enums


# ------------------------------------------------------------
# Sensor: determinismo sob sementes
# ------------------------------------------------------------
class TestSensorProperties:
    @given(seed=st.integers(min_value=0, max_value=10_000))
    def test_simulated_interceptor_deterministic(self, seed):
        from rea_interceptor import REAInterceptorConfig, SimulatedReaInterceptor

        config = REAInterceptorConfig(sample_size=32)

        async def capture(interceptor):
            async with interceptor:
                return await interceptor.intercept_once()

        a = run(capture(SimulatedReaInterceptor(seed=seed, config=config)))
        b = run(capture(SimulatedReaInterceptor(seed=seed, config=config)))
        assert a == b

    @given(size=st.integers(min_value=1, max_value=64), alphabet=st.integers(min_value=1, max_value=8))
    def test_balanced_signals_give_exact_entropy(self, size, alphabet):
        """Amostragem balanceada: H = log2(alphabet) quando size % alphabet == 0."""
        from rea_interceptor import (
            ComponentProfile,
            REAInterceptorConfig,
            SimulatedReaInterceptor,
        )

        if size % alphabet != 0:
            return
        profile = ComponentProfile("prop", alphabet)
        interceptor = SimulatedReaInterceptor(
            (profile,), seed=1, config=REAInterceptorConfig(sample_size=size)
        )

        async def capture():
            async with interceptor:
                return await interceptor.intercept_once()

        stream = run(capture())
        expected = math.log2(alphabet) if alphabet > 1 else 0.0
        assert MutacoreEngine.compute_structural_entropy(
            stream.signals
        ) == pytest.approx(expected)