"""rea_interceptor.py — Camada 1 (Sensor Layer): REA Interceptor Base.

Executa engenharia reversa passiva imediata em qualquer barramento,
registrando chamadas de sistema, assinaturas de memória e sinais brutos
(spec: docs/SYMBIOTA.md, seção 1).

Separação de responsabilidades (invariante arquitetural):
    - O interceptor produz dados BRUTOS (ReaStream validado pelo schema).
    - O Núcleo Abstrato (MutacoreEngine) interpreta (entropia, contrato).
    - O campo `entropy_estimate` do stream é ADVISORY — o núcleo sempre
      recomputa a entropia a partir de `signals` (invariante #6).

Isolamento (invariante #4 estendida ao sensor):
    Falhas de captura são contidas no interceptor — não derrubam o
    loop homeostático do núcleo (evita *tail latency collapse*).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import platform
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional, Sequence

from contracts import REA_STREAM_SCHEMA, validate_against_schema
from mutacore_engine import ActiveHarness, MutacoreEngine, ReaStream

logger = logging.getLogger(__name__)


# ------------------------------------------------------------
# Erros de domínio
# ------------------------------------------------------------
class REAInterceptionError(RuntimeError):
    """Erro base da camada de interceptação REA."""


class InterceptorStateError(REAInterceptionError):
    """Operação inválida para o estado atual do interceptor."""


class UnsupportedPlatformError(REAInterceptionError):
    """Backend de captura indisponível na plataforma atual."""


# ------------------------------------------------------------
# Configuração e estatísticas
# ------------------------------------------------------------
@dataclass(frozen=True)
class REAInterceptorConfig:
    """Configuração do interceptor base."""

    sample_size: int = 64
    """Número de sinais brutos amostrados por captura (>= 1)."""
    validate_output: bool = True
    """Validar cada stream produzido contra rea_stream.schema.json."""
    max_consecutive_failures: int = 3
    """Falhas consecutivas toleradas antes de encerrar o stream."""
    etw_duration_ms: int = 150
    """Janela de captura ETW (0 desabilita o enriquecimento por ETW)."""

    def __post_init__(self) -> None:
        if self.sample_size < 1:
            raise ValueError(f"sample_size deve ser >= 1, recebido: {self.sample_size}")
        if self.max_consecutive_failures < 1:
            raise ValueError(
                f"max_consecutive_failures deve ser >= 1, recebido: {self.max_consecutive_failures}"
            )
        if self.etw_duration_ms < 0:
            raise ValueError(
                f"etw_duration_ms deve ser >= 0, recebido: {self.etw_duration_ms}"
            )


@dataclass(frozen=True)
class InterceptorStats:
    """Estatísticas de operação do interceptor."""

    streams_produced: int = 0
    streams_rejected: int = 0
    streams_failed: int = 0
    signals_captured: int = 0
    uptime_seconds: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "streams_produced": self.streams_produced,
            "streams_rejected": self.streams_rejected,
            "streams_failed": self.streams_failed,
            "signals_captured": self.signals_captured,
            "uptime_seconds": round(self.uptime_seconds, 3),
        }


@dataclass
class _MutableStats:
    streams_produced: int = 0
    streams_rejected: int = 0
    streams_failed: int = 0
    signals_captured: int = 0


# ------------------------------------------------------------
# Base abstrata
# ------------------------------------------------------------
class REAInterceptor(ABC):
    """Base passivo de interceptação REA (Camada 1 — Sensor Layer).

    Subclasses implementam `_capture_raw()` retornando um dict cru
    conforme `rea_stream.schema.json`. A base cuida de:
      - ciclo de vida (start/stop/context manager)
      - validação do output contra o schema formal
      - isolamento de falhas no stream contínuo
      - estatísticas de operação
    """

    def __init__(self, config: Optional[REAInterceptorConfig] = None) -> None:
        self.config = config or REAInterceptorConfig()
        self._running = False
        self._stats = _MutableStats()
        self._started_at: Optional[float] = None

    # --------------------------------------------------------
    # Ciclo de vida
    # --------------------------------------------------------
    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        """Inicia a interceptação (erro se já ativo)."""
        if self._running:
            raise InterceptorStateError("interceptor já está em execução")
        self._running = True
        self._started_at = asyncio.get_event_loop().time()
        await self._on_start()
        logger.info("[REA] %s iniciado (sample_size=%d)", self.name, self.config.sample_size)

    async def stop(self) -> None:
        """Encerra a interceptação."""
        if not self._running:
            raise InterceptorStateError("interceptor não está em execução")
        self._running = False
        await self._on_stop()
        logger.info("[REA] %s encerrado — %s", self.name, self.get_stats().as_dict())

    async def __aenter__(self) -> "REAInterceptor":
        await self.start()
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.stop()

    # --------------------------------------------------------
    # Captura
    # --------------------------------------------------------
    @abstractmethod
    async def _capture_raw(self) -> dict[str, Any]:
        """Captura um conjunto bruto de dados do barramento.

        Deve retornar dict conforme `rea_stream.schema.json`:
        {"detected_type": str, "signals": [int], "syscalls": [str],
         "memory_signature"?: str, "entropy_estimate"?: float}
        """

    async def intercept_once(self) -> ReaStream:
        """Captura única validada de um ReaStream."""
        if not self._running:
            raise InterceptorStateError("interceptor não iniciado — use start()")
        raw = await self._capture_raw()
        return self._validate_and_build(raw)

    async def stream(
        self,
        *,
        count: Optional[int] = None,
        interval: float = 0.0,
    ) -> AsyncIterator[ReaStream]:
        """Stream contínuo de ReaStreams para o loop homeostático.

        Isolamento: falhas consecutivas de captura são contidas (log +
        contagem). Após `max_consecutive_failures`, o stream encerra —
        protegendo o núcleo de sensor degenerado.
        """
        if not self._running:
            raise InterceptorStateError("interceptor não iniciado — use start()")

        produced = 0
        consecutive_failures = 0

        while count is None or produced < count:
            try:
                raw = await self._capture_raw()
                stream = self._validate_and_build(raw)
            except Exception:
                consecutive_failures += 1
                self._stats.streams_failed += 1
                logger.exception(
                    "[REA] %s: falha de captura contida (%d/%d)",
                    self.name,
                    consecutive_failures,
                    self.config.max_consecutive_failures,
                )
                if consecutive_failures >= self.config.max_consecutive_failures:
                    logger.error("[REA] %s: sensor degenerado — encerrando stream", self.name)
                    return
                if interval > 0:
                    await asyncio.sleep(interval)
                continue

            consecutive_failures = 0
            produced += 1
            self._stats.streams_produced += 1
            self._stats.signals_captured += len(stream.signals)
            yield stream

            if interval > 0:
                await asyncio.sleep(interval)

    # --------------------------------------------------------
    # Estatísticas
    # --------------------------------------------------------
    def get_stats(self) -> InterceptorStats:
        uptime = 0.0
        if self._started_at is not None and self._running:
            uptime = asyncio.get_event_loop().time() - self._started_at
        return InterceptorStats(
            streams_produced=self._stats.streams_produced,
            streams_rejected=self._stats.streams_rejected,
            streams_failed=self._stats.streams_failed,
            signals_captured=self._stats.signals_captured,
            uptime_seconds=uptime,
        )

    # --------------------------------------------------------
    # Hooks e utilidades
    # --------------------------------------------------------
    @property
    def name(self) -> str:
        return self.__class__.__name__

    async def _on_start(self) -> None:
        """Hook de inicialização (subclasses)."""

    async def _on_stop(self) -> None:
        """Hook de encerramento (subclasses)."""

    def _validate_and_build(self, raw: dict[str, Any]) -> ReaStream:
        """Valida o output contra o schema formal e constrói ReaStream."""
        if self.config.validate_output:
            try:
                validate_against_schema(REA_STREAM_SCHEMA, raw)
            except Exception:
                self._stats.streams_rejected += 1
                raise
        return ReaStream.from_mapping(raw)


# ------------------------------------------------------------
# Backend simulado (laboratório + testes)
# ------------------------------------------------------------
@dataclass(frozen=True)
class ComponentProfile:
    """Perfil sintético de componente para o interceptador simulado.

    `alphabet_size` define a entropia teórica dos sinais:
    `H = log2(alphabet_size)` (distribuição uniforme).
        alphabet_size=1  → H=0.0 (componente estável)
        alphabet_size=4  → H=2.0
        alphabet_size=32 → H=5.0 (componente caótico, acima do threshold 4.5)
    """

    name: str
    alphabet_size: int
    syscalls: tuple[str, ...] = ()


# Presets laboratoriais (spec: "Dimensão padrão base laboratorial")
PRESET_PROFILES: dict[str, ComponentProfile] = {
    "stable_sensor": ComponentProfile("stable_sensor", 1, ("read", "ioctl")),
    "linear_relay": ComponentProfile("linear_relay", 2, ("read", "write")),
    "gpu_legacy": ComponentProfile("gpu_legacy", 4, ("read", "mmap", "ioctl")),
    "chaos_bus": ComponentProfile("chaos_bus", 32, ("read", "write", "mmap", "ioctl", "futex")),
    "quantum_jitter": ComponentProfile("quantum_jitter", 64, ("read", "mmap", "nanosleep", "futex")),
}

# Aliases de conveniência
STABLE_PROFILE = PRESET_PROFILES["stable_sensor"]
CHAOS_PROFILE = PRESET_PROFILES["chaos_bus"]


class SimulatedReaInterceptor(REAInterceptor):
    """Interceptor simulado determinístico (backend de laboratório).

    Gera sinais sintéticos a partir de perfis de componente com RNG
    semeado — reproduzível, ideal para testes e para alimentar o
    MutacoreEngine sem hardware real.
    """

    def __init__(
        self,
        profiles: Optional[Sequence[ComponentProfile]] = None,
        *,
        seed: int = 42,
        config: Optional[REAInterceptorConfig] = None,
    ) -> None:
        super().__init__(config)
        self.profiles: tuple[ComponentProfile, ...] = tuple(
            profiles if profiles is not None else PRESET_PROFILES.values()
        )
        if not self.profiles:
            raise ValueError("profiles não pode ser vazio")
        self._rng = random.Random(seed)
        self._profile_index = 0

    async def _on_start(self) -> None:
        self._profile_index = 0

    async def _capture_raw(self) -> dict[str, Any]:
        return self.capture_raw_sync()

    def capture_raw_sync(self) -> dict[str, Any]:
        """Captura síncrona (usada pelo FakeREAServer e demais backends)."""
        profile = self.profiles[self._profile_index % len(self.profiles)]
        self._profile_index += 1

        signals = self._balanced_signals(profile)
        # Estimativa advisory — o núcleo a ignora e recomputa de signals
        entropy_estimate = (
            math.log2(profile.alphabet_size) if profile.alphabet_size > 1 else 0.0
        )
        return {
            "detected_type": profile.name,
            "signals": signals,
            "syscalls": list(profile.syscalls),
            "memory_signature": self._memory_signature(profile.name),
            "entropy_estimate": entropy_estimate,
        }

    def _balanced_signals(self, profile: ComponentProfile) -> list[int]:
        """Sinais com distribuição uniforme determinística.

        Quando `sample_size` é múltiplo de `alphabet_size`, cada símbolo
        aparece exatamente o mesmo número de vezes e a entropia empírica
        é EXATAMENTE `log2(alphabet_size)` — sem ruído de amostragem.
        Caso contrário, a distribuição é quase uniforme (subestimativa
        determinística e reproduzível).
        """
        k = profile.alphabet_size
        size = self.config.sample_size
        if size >= k:
            full_cycles = size // k
            signals = [s for s in range(k) for _ in range(full_cycles)]
            remainder = size - len(signals)
            signals.extend(s % k for s in range(remainder))
        else:
            signals = [s % k for s in range(size)]
        self._rng.shuffle(signals)
        return signals

    @staticmethod
    def _memory_signature(component_type: str) -> str:
        """Assinatura hexadecimal determinística (16 hex chars) do componente."""
        return hashlib.sha256(component_type.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------
# Backend de tracing de syscalls (interface de plataforma)
# ------------------------------------------------------------
class SyscallTracingReaInterceptor(REAInterceptor):
    """Base para interceptação real via tracing do sistema operacional.

    Define a interface de captura real (syscalls, sinais, memória) e
    detecta o backend disponível na plataforma:
        - Linux:  strace / eBPF (perf_event_open)
        - Windows: ETW (Event Tracing for Windows)
        - macOS:   dtrace

    A captura efetiva requer privilégios elevados e driver/kernel hooks —
    fora do escopo da base laboratorial. `_capture_raw` levanta
    `UnsupportedPlatformError` quando nenhum backend está disponível,
    mantendo o contrato honesto (spec: "hardware desconhecido").
    """

    SUPPORTED_BACKENDS: dict[str, str] = {
        "Linux": "strace/eBPF (perf_event_open)",
        "Windows": "ETW (Event Tracing for Windows)",
        "Darwin": "dtrace",
    }

    def __init__(
        self,
        *,
        target_pid: Optional[int] = None,
        config: Optional[REAInterceptorConfig] = None,
    ) -> None:
        super().__init__(config)
        self.target_pid = target_pid

    @property
    def platform(self) -> str:
        return platform.system()

    def describe_backend(self) -> dict[str, Any]:
        """Descreve o backend de tracing detectado (diagnóstico)."""
        backend = self.SUPPORTED_BACKENDS.get(self.platform)
        return {
            "platform": self.platform,
            "backend": backend or "indisponível",
            "supported": backend is not None,
            "target_pid": self.target_pid,
        }

    async def _capture_raw(self) -> dict[str, Any]:
        if self.platform not in self.SUPPORTED_BACKENDS:
            raise UnsupportedPlatformError(
                f"plataforma '{self.platform}' sem backend de tracing suportado"
            )
        # Backend detectado, mas captura real requer privilégios elevados
        # e hooks de kernel — implementação de campo fora do escopo base.
        raise UnsupportedPlatformError(
            f"backend '{self.SUPPORTED_BACKENDS[self.platform]}' detectado, mas "
            "captura real requer privilégios elevados — use SimulatedReaInterceptor "
            "em laboratório"
        )


# ------------------------------------------------------------
# Integração: sensor → núcleo homeostático
# ------------------------------------------------------------
async def feed_engine(
    interceptor: REAInterceptor,
    engine: MutacoreEngine,
    *,
    cycles: Optional[int] = None,
    interval: float = 0.0,
    strict: bool = False,
) -> list[ActiveHarness]:
    """Conecta um REAInterceptor ao loop homeostático do MutacoreEngine.

    Gerencia o ciclo de vida do interceptor e alimenta o núcleo com o
    stream de ReaStreams validados. Retorna os harnesses instanciados.

    Resiliência (invariante #7): se o sensor não puder iniciar (ex.:
    servidor REA fora do ar), registra o erro e retorna lista vazia —
    o núcleo permanece operacional. Use `strict=True` para propagar.
    """
    try:
        await interceptor.start()
    except REAInterceptionError:
        if strict:
            raise
        logger.exception(
            "[REA] sensor %s indisponível — núcleo preservado", interceptor.name
        )
        return []

    try:
        harnesses = await engine.run(
            interceptor.stream(count=cycles, interval=interval)
        )
    finally:
        try:
            await interceptor.stop()
        except REAInterceptionError:
            if strict:
                raise
            logger.warning("[REA] falha ao encerrar sensor (ignorada)")
    return harnesses


__all__ = [
    "REAInterceptor",
    "REAInterceptorConfig",
    "InterceptorStats",
    "ComponentProfile",
    "SimulatedReaInterceptor",
    "SyscallTracingReaInterceptor",
    "feed_engine",
    "REAInterceptionError",
    "InterceptorStateError",
    "UnsupportedPlatformError",
    "PRESET_PROFILES",
    "STABLE_PROFILE",
    "CHAOS_PROFILE",
]
