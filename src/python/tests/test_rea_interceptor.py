# tests/test_rea_interceptor.py
"""Testes do REAInterceptor base (Camada 1 — Sensor Layer).

Padrão do projeto: testes síncronos usando asyncio.run() (ver
test_mutacore_engine.py) — sem dependência de plugin async.
"""

import asyncio
import math

import pytest

import contracts
from mutacore_engine import MutacoreEngine, ReaStream
from rea_interceptor import (
    CHAOS_PROFILE,
    PRESET_PROFILES,
    STABLE_PROFILE,
    ComponentProfile,
    InterceptorStateError,
    REAInterceptor,
    REAInterceptorConfig,
    SimulatedReaInterceptor,
    SyscallTracingReaInterceptor,
    UnsupportedPlatformError,
    feed_engine,
)


def run(coro):
    """Executa uma corrotina no loop de eventos padrão."""
    return asyncio.run(coro)


async def collect(interceptor, n):
    """Coleta N streams gerenciando o ciclo de vida do interceptor."""
    async with interceptor:
        return [s async for s in interceptor.stream(count=n)]


# ------------------------------------------------------------
# Helpers / fixtures
# ------------------------------------------------------------
@pytest.fixture
def interceptor():
    return SimulatedReaInterceptor(seed=42)


# ------------------------------------------------------------
# Testes: Configuração
# ------------------------------------------------------------
class TestConfig:
    def test_defaults(self):
        cfg = REAInterceptorConfig()
        assert cfg.sample_size == 64
        assert cfg.validate_output is True
        assert cfg.max_consecutive_failures == 3

    def test_invalid_sample_size(self):
        with pytest.raises(ValueError, match="sample_size"):
            REAInterceptorConfig(sample_size=0)

    def test_invalid_max_failures(self):
        with pytest.raises(ValueError, match="max_consecutive_failures"):
            REAInterceptorConfig(max_consecutive_failures=0)


# ------------------------------------------------------------
# Testes: Ciclo de vida
# ------------------------------------------------------------
class TestLifecycle:
    def test_start_stop(self, interceptor):
        assert not interceptor.is_running
        run(interceptor.start())
        assert interceptor.is_running
        run(interceptor.stop())
        assert not interceptor.is_running

    def test_double_start_raises(self, interceptor):
        run(interceptor.start())
        with pytest.raises(InterceptorStateError, match="já está em execução"):
            run(interceptor.start())

    def test_stop_without_start_raises(self, interceptor):
        with pytest.raises(InterceptorStateError, match="não está em execução"):
            run(interceptor.stop())

    def test_context_manager(self, interceptor):
        async def scenario():
            async with interceptor as itc:
                assert itc.is_running
            return not interceptor.is_running

        assert run(scenario())

    def test_intercept_once_requires_start(self, interceptor):
        with pytest.raises(InterceptorStateError, match="não iniciado"):
            run(interceptor.intercept_once())

    def test_stream_requires_start(self, interceptor):
        async def scenario():
            gen = interceptor.stream()
            with pytest.raises(InterceptorStateError):
                await gen.__anext__()

        run(scenario())


# ------------------------------------------------------------
# Testes: Captura simulada
# ------------------------------------------------------------
class TestSimulatedCapture:
    def test_capture_produces_valid_stream(self, interceptor):
        async def scenario():
            async with interceptor:
                return await interceptor.intercept_once()

        stream = run(scenario())
        assert isinstance(stream, ReaStream)
        assert stream.detected_type in PRESET_PROFILES
        assert len(stream.signals) == 64
        assert stream.memory_signature  # hex não-vazio

    def test_capture_conforms_to_schema(self, interceptor):
        async def scenario():
            async with interceptor:
                raws = []
                for _ in range(10):
                    raw = await interceptor._capture_raw()
                    raws.append(raw)
                return raws

        for raw in run(scenario()):
            contracts.validate_against_schema("rea_stream.schema.json", raw)

    def test_deterministic_with_seed(self):
        itc1 = SimulatedReaInterceptor(seed=7, config=REAInterceptorConfig(sample_size=16))
        itc2 = SimulatedReaInterceptor(seed=7, config=REAInterceptorConfig(sample_size=16))

        async def scenario():
            streams = []
            async with itc1, itc2:
                streams.append(await itc1.intercept_once())
                streams.append(await itc2.intercept_once())
            return streams

        s1, s2 = run(scenario())
        assert s1 == s2

    def test_different_seeds_differ(self):
        # Perfis com alfabeto > 1: o shuffle semeado diferencia as ordens
        profile = (PRESET_PROFILES["gpu_legacy"],)
        itc1 = SimulatedReaInterceptor(profile, seed=1, config=REAInterceptorConfig(sample_size=16))
        itc2 = SimulatedReaInterceptor(profile, seed=2, config=REAInterceptorConfig(sample_size=16))

        async def scenario():
            async with itc1, itc2:
                return await itc1.intercept_once(), await itc2.intercept_once()

        s1, s2 = run(scenario())
        assert s1.signals != s2.signals

    def test_round_robin_profiles(self):
        profiles = (
            ComponentProfile("a", 2),
            ComponentProfile("b", 4),
            ComponentProfile("c", 8),
        )
        itc = SimulatedReaInterceptor(profiles, seed=1, config=REAInterceptorConfig(sample_size=8))

        async def scenario():
            async with itc:
                return [
                    await itc.intercept_once(),
                    await itc.intercept_once(),
                    await itc.intercept_once(),
                ]

        s1, s2, s3 = run(scenario())
        assert [s.detected_type for s in (s1, s2, s3)] == ["a", "b", "c"]

    def test_stable_profile_zero_entropy(self):
        itc = SimulatedReaInterceptor(
            (STABLE_PROFILE,), seed=1, config=REAInterceptorConfig(sample_size=32)
        )

        async def scenario():
            async with itc:
                return await itc.intercept_once()

        stream = run(scenario())
        assert set(stream.signals) == {0}  # alphabet_size=1

    def test_chaos_profile_high_entropy(self):
        itc = SimulatedReaInterceptor(
            (CHAOS_PROFILE,), seed=1, config=REAInterceptorConfig(sample_size=64)
        )

        async def scenario():
            async with itc:
                return await itc.intercept_once()

        stream = run(scenario())
        assert MutacoreEngine.compute_structural_entropy(stream.signals) == pytest.approx(5.0)

    def test_memory_signature_deterministic(self):
        itc = SimulatedReaInterceptor(
            (STABLE_PROFILE,), seed=1, config=REAInterceptorConfig(sample_size=8)
        )

        async def scenario():
            async with itc:
                return await itc.intercept_once(), await itc.intercept_once()

        s1, s2 = run(scenario())
        assert s1.memory_signature == s2.memory_signature  # mesma componente

    def test_entropy_estimate_is_advisory(self):
        # invariant #6: o sensor pode ESTIMAR, mas o núcleo RECOMPUTA de signals
        itc = SimulatedReaInterceptor(
            (CHAOS_PROFILE,), seed=1, config=REAInterceptorConfig(sample_size=64)
        )

        async def scenario():
            async with itc:
                return await itc.intercept_once()

        stream = run(scenario())
        assert stream.entropy_estimate == pytest.approx(5.0)
        engine = MutacoreEngine()
        profile = engine.read_environment_via_rea(stream)
        assert profile.structural_entropy == pytest.approx(5.0)

    def test_empty_profiles_rejected(self):
        with pytest.raises(ValueError, match="vazio"):
            SimulatedReaInterceptor(())

    def test_custom_sample_size(self, interceptor):
        itc = SimulatedReaInterceptor(config=REAInterceptorConfig(sample_size=5))

        async def scenario():
            async with itc:
                return await itc.intercept_once()

        assert len(run(scenario()).signals) == 5


# ------------------------------------------------------------
# Testes: Stream contínuo e isolamento
# ------------------------------------------------------------
class TestStream:
    def test_stream_yields_count(self, interceptor):
        assert len(run(collect(interceptor, 5))) == 5

    def test_stream_unbounded_with_break(self, interceptor):
        async def scenario():
            collected = []
            async with interceptor:
                async for s in interceptor.stream():
                    collected.append(s)
                    if len(collected) >= 7:
                        break
            return collected

        assert len(run(scenario())) == 7

    def test_stats_tracking(self, interceptor):
        run(collect(interceptor, 4))
        stats = interceptor.get_stats()
        assert stats.streams_produced == 4
        assert stats.signals_captured == 4 * 64
        assert stats.streams_failed == 0
        assert stats.streams_rejected == 0

    def test_stats_as_dict(self, interceptor):
        run(collect(interceptor, 2))
        d = interceptor.get_stats().as_dict()
        assert d["streams_produced"] == 2
        assert "uptime_seconds" in d

    def test_stream_survives_capture_failure(self):
        """Isolamento (invariante #4): falha de captura não encerra o stream."""
        flaky = FlakyInterceptor(fail_times=2)
        streams = run(collect(flaky, 3))
        assert len(streams) == 3
        assert flaky.get_stats().streams_failed == 2

    def test_stream_stops_on_degenerate_sensor(self):
        """Sensor degenerado: falhas consecutivas além do limite encerram o stream."""
        always_fail = AlwaysFailInterceptor()
        streams = run(collect(always_fail, 10))
        assert streams == []
        assert always_fail.get_stats().streams_failed == 3  # default max_consecutive_failures

    def test_validation_rejects_malformed_output(self):
        """Output fora do schema é rejeitado e contabilizado."""
        bad = MalformedOutputInterceptor()

        async def scenario():
            async with bad:
                with pytest.raises(ValueError):
                    await bad.intercept_once()

        run(scenario())
        assert bad.get_stats().streams_rejected == 1

    def test_validation_can_be_disabled(self):
        """Sem validação, ReaStream.from_mapping ainda valida campos obrigatórios."""
        bad = MalformedOutputInterceptor(config=REAInterceptorConfig(validate_output=False))

        async def scenario():
            async with bad:
                with pytest.raises(ValueError):
                    await bad.intercept_once()

        run(scenario())


# Interceptores auxiliares para testes de falha
class REAInterceptionErrorStub(Exception):
    pass


class FlakyInterceptor(SimulatedReaInterceptor):
    def __init__(self, fail_times, **kwargs):
        super().__init__(config=REAInterceptorConfig(sample_size=8), **kwargs)
        self.fail_times = fail_times
        self._failures = 0

    async def _capture_raw(self):
        if self._failures < self.fail_times:
            self._failures += 1
            raise REAInterceptionErrorStub("falha simulada de barramento")
        return await super()._capture_raw()


class AlwaysFailInterceptor(SimulatedReaInterceptor):
    async def _capture_raw(self):
        raise REAInterceptionErrorStub("sensor sempre falha")


class MalformedOutputInterceptor(SimulatedReaInterceptor):
    async def _capture_raw(self):
        return {"detected_type": "broken", "signals": "não é lista"}


# ------------------------------------------------------------
# Testes: Backend de tracing (plataforma)
# ------------------------------------------------------------
class TestSyscallTracing:
    def test_describe_backend(self):
        itc = SyscallTracingReaInterceptor(target_pid=1234)
        desc = itc.describe_backend()
        assert "platform" in desc
        assert "backend" in desc
        assert desc["target_pid"] == 1234

    def test_capture_raises_unsupported(self):
        # Sem backend real disponível em laboratório — contrato honesto
        itc = SyscallTracingReaInterceptor()

        async def scenario():
            async with itc:
                with pytest.raises(UnsupportedPlatformError):
                    await itc.intercept_once()

        run(scenario())

    def test_stream_is_contained(self):
        """Falhas do backend de tracing são contidas no stream."""
        itc = SyscallTracingReaInterceptor()
        streams = run(collect(itc, 5))
        assert streams == []
        assert itc.get_stats().streams_failed >= 1


# ------------------------------------------------------------
# Testes: Integração sensor → núcleo
# ------------------------------------------------------------
class TestEngineIntegration:
    def test_feed_engine_stable_components(self):
        interceptor = SimulatedReaInterceptor(
            (STABLE_PROFILE,), seed=42, config=REAInterceptorConfig(sample_size=64)
        )
        engine = MutacoreEngine()
        harnesses = run(feed_engine(interceptor, engine, cycles=4))
        assert len(harnesses) == 4
        contract = engine.get_active_contract()
        assert contract.entropy_band == "stable"
        assert contract.protocol == "Deterministic_Sync_Harness"

    def test_feed_engine_chaos_components(self):
        interceptor = SimulatedReaInterceptor(
            (CHAOS_PROFILE,), seed=42, config=REAInterceptorConfig(sample_size=64)
        )
        engine = MutacoreEngine()
        harnesses = run(feed_engine(interceptor, engine, cycles=3))
        assert len(harnesses) == 3
        contract = engine.get_active_contract()
        assert contract.entropy_band == "chaotic"
        assert contract.protocol == "Asynchronous_Stochastic_Relaxation"
        assert contract.buffer_size == 4096

    def test_feed_engine_mixed_profiles_transition(self):
        """Transição de contrato quando o perfil do componente muda."""
        interceptor = SimulatedReaInterceptor(
            (STABLE_PROFILE, CHAOS_PROFILE),
            seed=42,
            config=REAInterceptorConfig(sample_size=64),
        )
        engine = MutacoreEngine()
        harnesses = run(feed_engine(interceptor, engine, cycles=2))
        assert [h.contract.entropy_band for h in harnesses] == ["stable", "chaotic"]

    def test_feed_engine_full_pipeline_entropy(self):
        """Pipeline completo: sensor → núcleo → contrato, verificando entropia."""
        interceptor = SimulatedReaInterceptor(
            (PRESET_PROFILES["gpu_legacy"],),
            seed=1,
            config=REAInterceptorConfig(sample_size=64),
        )
        engine = MutacoreEngine()
        run(feed_engine(interceptor, engine, cycles=1))
        contract = engine.get_active_contract()
        assert contract.component_type == "gpu_legacy"
        # entropia 2.0 <= 4.5 → estável
        assert contract.entropy_band == "stable"

    def test_feed_engine_interceptor_stopped_after(self):
        """feed_engine gerencia ciclo de vida — interceptor encerrado ao fim."""
        interceptor = SimulatedReaInterceptor(config=REAInterceptorConfig(sample_size=8))
        engine = MutacoreEngine()
        run(feed_engine(interceptor, engine, cycles=2))
        assert interceptor.is_running is False

    def test_feed_engine_e2e_with_validation(self):
        """End-to-end com validação de schema em todos os streams."""
        interceptor = SimulatedReaInterceptor(
            tuple(PRESET_PROFILES.values()),
            seed=9,
            config=REAInterceptorConfig(sample_size=32),
        )
        engine = MutacoreEngine()
        harnesses = run(feed_engine(interceptor, engine, cycles=5))
        assert len(harnesses) == 5
        assert interceptor.get_stats().streams_rejected == 0
        assert interceptor.get_stats().streams_produced == 5

    def test_entropy_bands_match_math(self):
        """Verifica a teoria: H = log2(alphabet_size) determina a banda."""
        for name, profile in PRESET_PROFILES.items():
            expected_entropy = math.log2(profile.alphabet_size) if profile.alphabet_size > 1 else 0.0
            expected_band = "chaotic" if expected_entropy > 4.5 else "stable"

            itc = SimulatedReaInterceptor(
                (profile,), seed=1, config=REAInterceptorConfig(sample_size=64)
            )
            engine = MutacoreEngine()
            harnesses = run(feed_engine(itc, engine, cycles=1))
            assert harnesses[0].contract.entropy_band == expected_band, name


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
