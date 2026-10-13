# tests/test_runtime_adaptation.py
"""Testes do RuntimeAdaptationEngine — geração dinâmica de bindings (Camada 3)."""

import asyncio

import pytest

from mutacore_engine import (
    ActiveHarness,
    InterfaceContract,
    MutacoreEngine,
)
from runtime_adaptation import (
    AdaptationError,
    BindingGenerationError,
    BindingLanguage,
    BindingValidationError,
    GeneratedBinding,
    RuntimeAdaptationEngine,
)
from rea_interceptor import CHAOS_PROFILE, STABLE_PROFILE, feed_engine, SimulatedReaInterceptor, REAInterceptorConfig


def run(coro):
    return asyncio.run(coro)


def chaotic_contract() -> InterfaceContract:
    return InterfaceContract(
        protocol="Asynchronous_Stochastic_Relaxation",
        ui_mode="Minimalist_Terminal_Matrix",
        buffer_size=4096,
        component_type="chaos_bus",
        entropy_band="chaotic",
    )


def stable_contract() -> InterfaceContract:
    return InterfaceContract(
        protocol="Deterministic_Sync_Harness",
        ui_mode="Rich_Terminal_Glyphs",
        buffer_size=1024,
        component_type="gpu_legacy",
        entropy_band="stable",
    )


# ------------------------------------------------------------
# Testes: Geração
# ------------------------------------------------------------
class TestGeneration:
    def test_generate_python_binding(self):
        engine = RuntimeAdaptationEngine()
        binding = engine.generate(chaotic_contract())
        assert binding.language is BindingLanguage.PYTHON
        assert binding.entrypoint == "ChaosBusBinding"
        assert binding.methods == ("read", "pulse", "close")
        assert binding.buffer_size == 4096
        assert binding.is_async is True

    def test_generate_is_deterministic(self):
        engine = RuntimeAdaptationEngine()
        a = engine.generate(chaotic_contract())
        b = engine.generate(chaotic_contract())
        assert a.source == b.source
        assert a.fingerprint == b.fingerprint

    def test_fingerprint_differs_per_contract(self):
        engine = RuntimeAdaptationEngine()
        a = engine.fingerprint_of(chaotic_contract())
        b = engine.fingerprint_of(stable_contract())
        assert a != b

    def test_async_flag_follows_protocol(self):
        engine = RuntimeAdaptationEngine()
        assert engine.generate(chaotic_contract()).is_async is True
        assert engine.generate(stable_contract()).is_async is False

    def test_buffer_size_embedded_in_source(self):
        engine = RuntimeAdaptationEngine()
        src = engine.generate(chaotic_contract()).source
        assert "4096" in src
        assert "BUFFER_SIZE = 4096" in src

    def test_component_name_normalization(self):
        engine = RuntimeAdaptationEngine()
        contract = InterfaceContract(
            protocol="Deterministic_Sync_Harness",
            ui_mode="Rich_Terminal_Glyphs",
            buffer_size=1024,
            component_type="sensor-i2c.v2",
            entropy_band="stable",
        )
        binding = engine.generate(contract)
        binding.validate()
        assert binding.entrypoint == "SensorI2cV2Binding"

    def test_numeric_prefix_component_name(self):
        engine = RuntimeAdaptationEngine()
        contract = InterfaceContract(
            protocol="Deterministic_Sync_Harness",
            ui_mode="Rich_Terminal_Glyphs",
            buffer_size=1024,
            component_type="42sensor",
            entropy_band="stable",
        )
        binding = engine.generate(contract)
        binding.validate()
        assert binding.entrypoint.startswith("C42")

    def test_julia_binding(self):
        engine = RuntimeAdaptationEngine(languages=(BindingLanguage.JULIA,))
        binding = engine.generate(chaotic_contract())
        assert binding.language is BindingLanguage.JULIA
        assert "module ChaosBusBinding" in binding.source
        assert "mutable struct Transport" in binding.source
        binding.validate()

    def test_multiple_languages(self):
        engine = RuntimeAdaptationEngine(
            languages=(BindingLanguage.PYTHON, BindingLanguage.JULIA)
        )
        bindings = engine.generate_all(chaotic_contract())
        assert {b.language for b in bindings} == {
            BindingLanguage.PYTHON,
            BindingLanguage.JULIA,
        }
        for b in bindings:
            b.validate()

    def test_empty_languages_rejected(self):
        with pytest.raises(ValueError, match="languages"):
            RuntimeAdaptationEngine(languages=())


# ------------------------------------------------------------
# Testes: Validação
# ------------------------------------------------------------
class TestValidation:
    def test_generated_python_is_valid_syntax(self):
        engine = RuntimeAdaptationEngine()
        for contract in (chaotic_contract(), stable_contract()):
            engine.generate(contract).validate()

    def test_invalid_python_detected(self):
        broken = GeneratedBinding(
            language=BindingLanguage.PYTHON,
            component_type="broken",
            protocol="Deterministic_Sync_Harness",
            buffer_size=1024,
            is_async=False,
            source="class Foo(:\n  def bad syntax here",
            entrypoint="Foo",
            methods=(),
            fingerprint="x",
        )
        with pytest.raises(BindingValidationError, match="inválido"):
            broken.validate()

    def test_incomplete_julia_detected(self):
        broken = GeneratedBinding(
            language=BindingLanguage.JULIA,
            component_type="broken",
            protocol="Deterministic_Sync_Harness",
            buffer_size=1024,
            is_async=False,
            source="x = 1\n",
            entrypoint="Foo",
            methods=(),
            fingerprint="x",
        )
        with pytest.raises(BindingValidationError, match="incompleto"):
            broken.validate()

    def test_validation_occurs_by_default(self):
        engine = RuntimeAdaptationEngine()
        engine.generate(chaotic_contract())
        assert engine.stats.validations == 1

    def test_validation_can_be_disabled(self):
        engine = RuntimeAdaptationEngine(validate_output=False)
        engine.generate(chaotic_contract())
        assert engine.stats.validations == 0


# ------------------------------------------------------------
# Testes: Código gerado realmente executa
# ------------------------------------------------------------
class TestGeneratedCodeExecutes:
    def test_python_binding_instantiates_and_operates(self):
        engine = RuntimeAdaptationEngine()
        binding = engine.generate(chaotic_contract())
        namespace: dict = {}
        exec(binding.source, namespace)  # noqa: S102 — teste de geração de código
        binding_class = namespace[binding.entrypoint]

        instance = binding_class()
        assert instance.alive is True
        assert instance.buffer_size == 4096
        assert instance.PROTOCOL == "Asynchronous_Stochastic_Relaxation"
        assert instance.COMPONENT_TYPE == "chaos_bus"

    def test_python_binding_transport_integration(self):
        engine = RuntimeAdaptationEngine()
        binding = engine.generate(chaotic_contract())
        namespace: dict = {}
        exec(binding.source, namespace)  # noqa: S102

        sent: list[bytes] = []

        class FakeTransport:
            async def write(self, data: bytes) -> None:
                sent.append(data)

        instance = namespace[binding.entrypoint](transport=FakeTransport())
        written = asyncio.run(instance.pulse(b"carga-util"))
        assert written == len(b"carga-util")
        assert sent == [b"carga-util"]

    def test_sync_binding_pulse_is_synchronous(self):
        engine = RuntimeAdaptationEngine()
        binding = engine.generate(stable_contract())
        namespace: dict = {}
        exec(binding.source, namespace)  # noqa: S102
        instance = namespace[binding.entrypoint]()
        # Método sync: não retorna corrotina
        result = instance.pulse(b"sync")
        assert result == 4
        assert asyncio.iscoroutine(result) is False

    def test_closed_binding_rejects_pulse(self):
        engine = RuntimeAdaptationEngine()
        binding = engine.generate(stable_contract())
        namespace: dict = {}
        exec(binding.source, namespace)  # noqa: S102
        instance = namespace[binding.entrypoint]()
        instance.close()
        assert instance.alive is False
        with pytest.raises(RuntimeError, match="encerrado"):
            instance.pulse(b"x")

    def test_binding_truncates_to_buffer(self):
        engine = RuntimeAdaptationEngine()
        contract = InterfaceContract(
            protocol="Deterministic_Sync_Harness",
            ui_mode="Rich_Terminal_Glyphs",
            buffer_size=8,
            component_type="tiny",
            entropy_band="stable",
        )
        binding = engine.generate(contract)
        namespace: dict = {}
        exec(binding.source, namespace)  # noqa: S102
        instance = namespace[binding.entrypoint]()
        assert instance.pulse(b"0123456789ABCDEF") == 8

    def test_read_respects_size_and_buffer(self):
        engine = RuntimeAdaptationEngine()
        binding = engine.generate(stable_contract())
        namespace: dict = {}
        exec(binding.source, namespace)  # noqa: S102
        instance = namespace[binding.entrypoint]()
        assert len(instance.read()) == 1024
        assert len(instance.read(10)) == 10
        assert len(instance.read(999999)) == 1024  # limitado ao buffer


# ------------------------------------------------------------
# Testes: Cache e métricas
# ------------------------------------------------------------
class TestCacheAndStats:
    def test_cache_hit_on_repeat(self):
        engine = RuntimeAdaptationEngine()
        engine.generate(chaotic_contract())
        engine.generate(chaotic_contract())
        assert engine.stats.generated == 1
        assert engine.stats.cache_hits == 1
        assert engine.cache_size == 1

    def test_cache_disabled(self):
        engine = RuntimeAdaptationEngine(use_cache=False)
        engine.generate(chaotic_contract())
        engine.generate(chaotic_contract())
        assert engine.stats.generated == 2
        assert engine.cache_size == 0

    def test_different_contracts_cached_separately(self):
        engine = RuntimeAdaptationEngine()
        engine.generate(chaotic_contract())
        engine.generate(stable_contract())
        assert engine.cache_size == 2

    def test_clear_cache(self):
        engine = RuntimeAdaptationEngine()
        engine.generate(chaotic_contract())
        engine.clear_cache()
        assert engine.cache_size == 0
        engine.generate(chaotic_contract())
        assert engine.stats.generated == 2

    def test_stats_as_dict(self):
        engine = RuntimeAdaptationEngine()
        engine.generate(chaotic_contract())
        engine.generate(chaotic_contract())
        stats = engine.stats.as_dict()
        assert stats["generated"] == 1
        assert stats["cache_hits"] == 1
        assert stats["cache_hit_rate"] == 0.5
        assert stats["avg_generation_ms"] >= 0

    def test_binding_to_dict(self):
        engine = RuntimeAdaptationEngine()
        data = engine.generate(chaotic_contract()).to_dict()
        assert data["language"] == "python"
        assert data["component_type"] == "chaos_bus"
        assert data["source_lines"] > 10


# ------------------------------------------------------------
# Testes: Integração com MutacoreEngine (harness_factory)
# ------------------------------------------------------------
class TestEngineIntegration:
    def test_factory_produces_harnesses_with_binding(self):
        engine = RuntimeAdaptationEngine()
        mutacore = MutacoreEngine(harness_factory=engine.make_harness_factory())
        mutacore.adapt_interface(
            {"component_type": "chaos_bus", "structural_entropy": 6.0}
        )
        harness = mutacore.spawn_harness(mutacore.get_active_contract())
        assert isinstance(harness.artifact, GeneratedBinding)
        assert harness.artifact.component_type == "chaos_bus"
        assert harness.status == "active"

    def test_factory_binds_protocol_correctly(self):
        engine = RuntimeAdaptationEngine()
        mutacore = MutacoreEngine(harness_factory=engine.make_harness_factory())
        contract = mutacore.adapt_interface(
            {"component_type": "gpu", "structural_entropy": 1.0}
        )
        harness = mutacore.spawn_harness(contract)
        assert harness.artifact.is_async is False
        assert harness.artifact.buffer_size == 1024

    def test_default_engine_has_no_binding(self):
        mutacore = MutacoreEngine()
        contract = mutacore.adapt_interface(
            {"component_type": "gpu", "structural_entropy": 0.0}
        )
        harness = mutacore.spawn_harness(contract)
        assert harness.artifact is None

    def test_factory_failure_does_not_break_core(self):
        def exploding_factory(contract):
            raise RuntimeError("factory boom")

        mutacore = MutacoreEngine(harness_factory=exploding_factory)
        mutacore.adapt_interface({"component_type": "x", "structural_entropy": 0.0})
        with pytest.raises(RuntimeError, match="factory boom"):
            mutacore.spawn_harness(mutacore.get_active_contract())
        # Núcleo preservado
        assert mutacore.get_active_contract() is not None

    def test_end_to_end_pipeline_with_bindings(self):
        """Sensor → núcleo → binding gerado, ponta a ponta."""
        interceptor = SimulatedReaInterceptor(
            (CHAOS_PROFILE,), seed=42, config=REAInterceptorConfig(sample_size=64)
        )
        engine = RuntimeAdaptationEngine()
        mutacore = MutacoreEngine(harness_factory=engine.make_harness_factory())

        harnesses = run(feed_engine(interceptor, mutacore, cycles=3))

        assert len(harnesses) == 3
        for h in harnesses:
            assert isinstance(h.artifact, GeneratedBinding)
            h.artifact.validate()
        assert mutacore.get_active_contract().protocol == "Asynchronous_Stochastic_Relaxation"
        assert engine.stats.generated >= 1  # cache reutilizado entre ciclos

    def test_harness_close_closes_binding(self):
        engine = RuntimeAdaptationEngine()
        mutacore = MutacoreEngine(harness_factory=engine.make_harness_factory())
        contract = mutacore.adapt_interface(
            {"component_type": "gpu", "structural_entropy": 0.0}
        )
        harness = mutacore.spawn_harness(contract)
        namespace: dict = {}
        exec(harness.artifact.source, namespace)  # noqa: S102
        instance = namespace[harness.artifact.entrypoint]()
        harness.artifact = instance  # artifact com close()
        harness.close()
        assert instance.alive is False
        assert harness.status == "closed"