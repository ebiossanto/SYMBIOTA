"""tests/test_hardware_sensor.py — Sensor de hardware REAL (T0 + ETW/eBPF/strace).

Os testes exercitam leitura real do sistema operacional (self-monitoring),
verificando que os sinais refletem comportamento real — não simulação.
"""

import asyncio
import os
import platform
import sys

import pytest

from contracts import validate_against_schema
from hardware_sensor import (
    Capability,
    HardwareReaInterceptor,
    ProbeResult,
    ProcessSampler,
    capture_syscalls_with_ebpf,
    capture_syscalls_with_etw,
    capture_syscalls_with_strace,
    describe_environment,
    probe_capabilities,
)
from mutacore_engine import MutacoreEngine
from rea_interceptor import (
    REAInterceptionError,
    REAInterceptorConfig,
    feed_engine,
)
from runtime_adaptation import RuntimeAdaptationEngine

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")


def run(coro):
    return asyncio.run(coro)


def self_sampler() -> ProcessSampler:
    return ProcessSampler(os.getpid())


# ------------------------------------------------------------
# Testes: Sondagem de capacidades
# ------------------------------------------------------------
class TestCapabilityProbing:
    def test_process_metrics_always_available(self):
        probes = probe_capabilities()
        metrics = next(p for p in probes if p.capability is Capability.PROCESS_METRICS)
        assert metrics.available is True
        assert metrics.tier == 0
        assert metrics.reason

    def test_every_probe_has_reason(self):
        for probe in probe_capabilities():
            assert isinstance(probe.reason, str) and len(probe.reason) > 10

    def test_platform_specific_probes(self):
        caps = {p.capability for p in probe_capabilities()}
        if IS_WINDOWS:
            assert Capability.ETW in caps
            assert Capability.EBPF not in caps
        elif IS_LINUX:
            assert Capability.EBPF in caps
            assert Capability.STRACE in caps
        else:
            assert caps == {Capability.PROCESS_METRICS}

    def test_describe_environment(self):
        env = describe_environment()
        assert env["platform"] == platform.system()
        assert isinstance(env["admin"], bool)
        assert isinstance(env["probes"], list)
        assert env["probes"], "deve haver ao menos uma sonda"

    def test_etw_probe_is_honest(self):
        """A sonda ETW reflete a realidade — nunca 'available' por otimismo."""
        if not IS_WINDOWS:
            pytest.skip("ETW é específico de Windows")
        probe = next(p for p in probe_capabilities() if p.capability is Capability.ETW)
        assert isinstance(probe.available, bool)
        if not probe.available:
            assert probe.reason, "indisponibilidade sempre com motivo real"
            assert any(
                token in probe.reason.lower()
                for token in ("requer", "falhou", "indisponível", "starttracew")
            ), probe.reason
        else:
            assert "sucesso" in probe.reason.lower()

    @pytest.mark.skipif(not IS_LINUX, reason="eBPF é específico de Linux")
    def test_ebpf_probe_requires_root(self):
        probe = next(p for p in probe_capabilities() if p.capability is Capability.EBPF)
        if os.geteuid() != 0:
            assert probe.available is False
            assert "root" in probe.reason.lower()


# ------------------------------------------------------------
# Testes: Amostragem real de processo
# ------------------------------------------------------------
class TestProcessSampler:
    def test_samples_self(self):
        sampler = self_sampler()
        try:
            sample = sampler.sample()
            assert sample.working_set_pages > 0, "processo vivo tem memória residente"
            assert sample.user_time_ticks >= 0
            assert sample.io_read_ops >= 0
        finally:
            sampler.close()

    def test_samples_are_real_and_differ_over_time(self):
        sampler = self_sampler()
        try:
            first = sampler.sample()
            # trabalho real
            junk = [bytearray(4096) for _ in range(200)]
            second = sampler.sample()
            assert len(junk) == 200
            assert first != second, "métricas devem evoluir com a atividade real"
            assert second.working_set_pages >= first.working_set_pages - 5
        finally:
            sampler.close()

    def test_process_name_resolved(self):
        sampler = self_sampler()
        try:
            name = sampler.process_name()
            assert name and len(name) > 1
            if IS_WINDOWS:
                assert name.lower().endswith(".exe")
        finally:
            sampler.close()

    def test_name_survives_handle_close(self):
        """Bug corrigido: o nome é cacheado antes de fechar o handle."""
        sampler = self_sampler()
        before = sampler.process_name()
        sampler.close()
        assert sampler.process_name() == before

    def test_memory_regions_real(self):
        sampler = self_sampler()
        try:
            regions = sampler.memory_regions()
            assert len(regions) > 0, "processo deve ter regiões mapeadas"
            total = sum(size for _, _, size in regions)
            assert total > 0
        finally:
            sampler.close()

    def test_memory_signature_is_hex(self):
        sampler = self_sampler()
        try:
            signature = sampler.memory_signature()
            assert len(signature) == 16
            assert all(ch in "0123456789abcdef" for ch in signature)
        finally:
            sampler.close()

    def test_memory_signature_reflects_layout(self):
        """Alocar muita memória altera o mapa → assinatura deve mudar."""
        sampler = self_sampler()
        try:
            before = sampler.memory_signature()
            junk = [bytearray(1 << 20) for _ in range(24)]  # 24 MB
            after = sampler.memory_signature()
            assert len(junk) == 24
            assert before != after, "assinatura deve refletir o layout real"
        finally:
            sampler.close()

    def test_invalid_pid_raises(self):
        with pytest.raises(REAInterceptionError, match="inválido"):
            ProcessSampler(0)

    @pytest.mark.skipif(IS_LINUX, reason="no Linux, PID 99999 não existe em /proc")
    def test_nonexistent_pid_raises(self):
        with pytest.raises(REAInterceptionError):
            ProcessSampler(999999)


# ------------------------------------------------------------
# Testes: Backends privilegiados — honestidade
# ------------------------------------------------------------
class TestPrivilegedBackendsAreHonest:
    def test_etw_raises_instead_of_faking(self):
        """Nunca devolver dados simulados: ou captura real ou erro explícito."""
        if not IS_WINDOWS:
            with pytest.raises(REAInterceptionError, match="Windows"):
                capture_syscalls_with_etw(os.getpid())
        else:
            with pytest.raises(REAInterceptionError):
                capture_syscalls_with_etw(os.getpid())

    def test_ebpf_raises_instead_of_faking(self):
        with pytest.raises(REAInterceptionError):
            capture_syscalls_with_ebpf(os.getpid())

    def test_strace_raises_instead_of_faking(self):
        if not IS_LINUX:
            with pytest.raises(REAInterceptionError, match="Linux"):
                capture_syscalls_with_strace(os.getpid())
        else:
            try:
                names = capture_syscalls_with_strace(os.getpid())
            except REAInterceptionError as exc:
                assert str(exc)  # motivo real
            else:
                assert isinstance(names, list)  # nomes reais quando possível

    @pytest.mark.skipif(not IS_WINDOWS, reason="API ETW é específica de Windows")
    def test_etw_error_message_is_specific(self):
        from hardware_sensor import _etw_runtime_available

        _, reason = _etw_runtime_available()
        with pytest.raises(REAInterceptionError) as exc:
            capture_syscalls_with_etw(os.getpid())
        message = str(exc).lower()
        assert reason.lower() in message, "o erro deve propagar o diagnóstico real"
        assert any(
            token in message
            for token in ("privilégio", "starttracew", "kernel", "processtrace")
        ), message


# ------------------------------------------------------------
# Testes: Interceptor de hardware
# ------------------------------------------------------------
class TestHardwareReaInterceptor:
    def test_capture_produces_schema_valid_payload(self):
        interceptor = HardwareReaInterceptor(
            target_pid=os.getpid(),
            config=REAInterceptorConfig(sample_size=8),
            sample_interval_ms=0.5,
        )

        async def scenario():
            async with interceptor:
                return await interceptor._capture_raw()

        raw = run(scenario())
        validate_against_schema("rea_stream.schema.json", raw)
        assert raw["detected_type"]
        assert raw["signals"]
        assert raw["memory_signature"]

    def test_signals_are_integers(self):
        interceptor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )

        async def scenario():
            async with interceptor:
                return await interceptor._capture_raw()

        raw = run(scenario())
        assert all(isinstance(s, int) for s in raw["signals"])

    def test_syscall_footprint_honest_labels(self):
        """Contadores do kernel são rotulados como contadores, não syscalls."""
        interceptor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )

        async def scenario():
            async with interceptor:
                return await interceptor._capture_raw()

        raw = run(scenario())
        for entry in raw["syscalls"]:
            assert ":" in entry, f"'{entry}' deve incluir contador"
            name, _, value = entry.partition(":")
            assert name.endswith(("_ops", "_syscalls")) or name in ("read_ops",)
            assert value.isdigit()

    def test_entropy_estimate_is_none(self):
        """Sensor não 'adivinha' entropia — o núcleo recalcula (invariante #6)."""
        interceptor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )

        async def scenario():
            async with interceptor:
                return await interceptor._capture_raw()

        assert run(scenario())["entropy_estimate"] is None

    def test_quantizer_levels(self):
        quantize = HardwareReaInterceptor._quantize
        assert quantize(0) == 0
        assert quantize(-5) == 0
        assert quantize(1) == 1
        assert quantize(2) == 2
        assert quantize(3) == 2
        assert quantize(1 << 20) == 7  # satura no nível máximo

    def test_describe_backend_reports_truth(self):
        interceptor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )
        info = interceptor.describe_backend()
        assert info["active"] == "process_metrics"
        assert info["target_pid"] == os.getpid()
        assert info["process_name"]
        assert "syscall_source" in info
        assert isinstance(info["privileged_backends"], list)

    def test_enrich_can_be_disabled(self):
        interceptor = HardwareReaInterceptor(
            enrich_with_syscalls=False,
            config=REAInterceptorConfig(sample_size=8),
            sample_interval_ms=0.5,
        )
        assert "disabled" in interceptor.describe_backend()["syscall_source"]

        async def scenario():
            async with interceptor:
                return await interceptor._capture_raw()

        assert run(scenario())["syscalls"] == []

    def test_busy_process_produces_more_activity(self):
        """O sinal é REAL: carga concorrente eleva a atividade observada."""
        idle = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=32), sample_interval_ms=1.0
        )
        busy = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=32), sample_interval_ms=1.0
        )

        def energy(signals: list[int]) -> int:
            """Atividade total observada no stream."""
            return sum(signals)

        async def scenario() -> tuple[list[int], list[int]]:
            loop = asyncio.get_event_loop()
            stop = False

            def churn() -> None:
                # carga contínua enquanto a janela de amostragem corre
                while not stop:
                    total = 0
                    for i in range(20000):
                        total += i * i
                    _ = len([bytearray(4096) for _ in range(30)])

            async with busy:
                task = loop.run_in_executor(None, churn)
                busy_raw = await busy._capture_raw()
                stop = True
                await task
            async with idle:
                idle_raw = await idle._capture_raw()
            return idle_raw["signals"], busy_raw["signals"]

        idle_signals, busy_signals = run(scenario())
        assert busy_signals != idle_signals, (
            "sinais sob carga devem diferir dos ociosos — prova de leitura real"
        )
        assert energy(busy_signals) > energy(idle_signals), (
            f"atividade sob carga ({energy(busy_signals)}) deve superar "
            f"ocioso ({energy(idle_signals)})"
        )

    def test_memory_signature_is_stable_for_same_process(self):
        """Mesmo processo/layout → mesma assinatura (determinismo real)."""
        first = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )
        second = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )

        async def scenario():
            async with first:
                sig_a = (await first._capture_raw())["memory_signature"]
            async with second:
                sig_b = (await second._capture_raw())["memory_signature"]
            return sig_a, sig_b

        sig_a, sig_b = run(scenario())
        assert sig_a == sig_b, "o mesmo processo deve gerar a mesma assinatura de mapa"

    def test_interceptor_closed_after_stop(self):
        interceptor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )

        async def scenario():
            await interceptor.start()
            await interceptor.stop()

        run(scenario())
        assert interceptor.is_running is False


# ------------------------------------------------------------
# Testes: Pipeline completo com hardware real
# ------------------------------------------------------------
class TestHardwarePipelineIntegration:
    def test_sensor_feeds_engine_with_real_signals(self):
        """Pipeline real: sensor de hardware → núcleo → binding."""
        sensor = HardwareReaInterceptor(
            target_pid=os.getpid(),
            config=REAInterceptorConfig(sample_size=16),
            sample_interval_ms=0.5,
        )
        adaptation = RuntimeAdaptationEngine()
        engine = MutacoreEngine(harness_factory=adaptation.make_harness_factory())

        harnesses = run(feed_engine(sensor, engine, cycles=2))

        assert len(harnesses) == 2
        contract = engine.get_active_contract()
        assert contract.buffer_size in (1024, 4096)
        for harness in harnesses:
            binding = harness.artifact
            assert binding is not None
            binding.validate()
            # o binding nomeia o processo REAL capturado
            assert binding.component_type

    def test_engine_computes_entropy_from_real_signals(self):
        sensor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=16), sample_interval_ms=0.5
        )
        engine = MutacoreEngine()

        async def scenario():
            async with sensor:
                raw = await sensor._capture_raw()
            profile = engine.read_environment_via_rea(raw)
            return profile

        profile = run(scenario())
        assert 0.0 <= profile.structural_entropy <= 8.0
        assert profile.component_type

    def test_real_sensor_is_isolated_like_simulated(self):
        """Invariante #7 vale para o sensor real: falha não derruba o núcleo."""
        sensor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )

        def exploding_capture():
            raise REAInterceptionError("falha de hardware")

        sensor._capture_raw = exploding_capture  # type: ignore[assignment]
        engine = MutacoreEngine()

        harnesses = run(feed_engine(sensor, engine, cycles=5))
        assert harnesses == []  # contido
        # núcleo preservado
        contract = engine.adapt_interface(
            {"component_type": "pos_falha", "structural_entropy": 0.0}
        )
        assert contract.entropy_band == "stable"

    def test_stats_reflect_real_capture(self):
        sensor = HardwareReaInterceptor(
            config=REAInterceptorConfig(sample_size=8), sample_interval_ms=0.5
        )
        engine = MutacoreEngine()

        async def scenario():
            async with sensor:
                async for _ in sensor.stream(count=3):
                    pass
            return sensor.get_stats()

        stats = run(scenario())
        assert stats.streams_produced == 3
        assert stats.signals_captured > 0
        assert stats.streams_failed == 0