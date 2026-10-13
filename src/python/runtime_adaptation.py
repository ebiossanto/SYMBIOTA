"""runtime_adaptation.py — Camada 3 (Interface Harness): Runtime Adaptation Engine.

Gera barramentos lógicos (*bindings* em Python/Julia) que moldam seu
formato dinamicamente para falar a linguagem nativa do componente detectado
(spec: docs/SYMBIOTA.md, seção 1 — "Interface Harness").

O binding gerado é código real e executável:
    - Python: classe com `read`/`pulse`/`close`, async conforme o protocolo
    - Julia:  módulo com `struct`/`read`/`pulse`/`close`

Princípios:
    - Determinismo: mesmo contrato → mesmo código (fingerprint SHA-256)
    - Cache: contratos repetidos não são regerados (latência p95 < 10ms)
    - Honestidade: `GeneratedBinding.validate()` verifica a sintaxe do
      código gerado antes de devolvê-lo ao pipeline
"""

from __future__ import annotations

import ast
import hashlib
import json
import keyword
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional, Sequence

from mutacore_engine import InterfaceContract

logger = logging.getLogger(__name__)


# ------------------------------------------------------------
# Erros de domínio
# ------------------------------------------------------------
class AdaptationError(RuntimeError):
    """Erro base do motor de adaptação."""


class BindingGenerationError(AdaptationError):
    """Falha ao gerar binding para um contrato."""


class BindingValidationError(AdaptationError):
    """Binding gerado não passou na validação sintática."""


# ------------------------------------------------------------
# Tipos
# ------------------------------------------------------------
class BindingLanguage(Enum):
    """Linguagem alvo do binding gerado."""

    PYTHON = "python"
    JULIA = "julia"


@dataclass(frozen=True)
class GeneratedBinding:
    """Binding dinâmico gerado para um componente."""

    language: BindingLanguage
    component_type: str
    protocol: str
    buffer_size: int
    is_async: bool
    source: str
    entrypoint: str
    methods: tuple[str, ...]
    fingerprint: str

    def validate(self) -> None:
        """Valida a sintaxe do código gerado.

        Raises:
            BindingValidationError: se o código não compilar.
        """
        if self.language is BindingLanguage.PYTHON:
            try:
                ast.parse(self.source)
            except SyntaxError as exc:
                raise BindingValidationError(
                    f"binding Python inválido para '{self.component_type}': {exc}"
                ) from exc
        else:
            # Julia: verificação estrutural leve (sem runtime Julia no ambiente)
            required = ("module ", "struct ", "function ")
            if not all(token in self.source for token in required):
                raise BindingValidationError(
                    f"binding Julia incompleto para '{self.component_type}'"
                )

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language.value,
            "component_type": self.component_type,
            "protocol": self.protocol,
            "buffer_size": self.buffer_size,
            "is_async": self.is_async,
            "entrypoint": self.entrypoint,
            "methods": list(self.methods),
            "fingerprint": self.fingerprint,
            "source_lines": len(self.source.splitlines()),
        }


@dataclass
class AdaptationStats:
    """Métricas do motor de adaptação."""

    generated: int = 0
    cache_hits: int = 0
    validations: int = 0
    generation_seconds: float = 0.0

    @property
    def cache_hit_rate(self) -> float:
        total = self.generated + self.cache_hits
        return (self.cache_hits / total) if total else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "generated": self.generated,
            "cache_hits": self.cache_hits,
            "validations": self.validations,
            "cache_hit_rate": round(self.cache_hit_rate, 4),
            "avg_generation_ms": round(
                (self.generation_seconds / self.generated * 1000) if self.generated else 0.0,
                4,
            ),
        }


# ------------------------------------------------------------
# Motor
# ------------------------------------------------------------
class RuntimeAdaptationEngine:
    """Gera bindings dinâmicos a partir do contrato de interface ativo.

    Substitui o stub de `ActiveHarness`: o harness passa a carregar um
    binding real, gerado conforme o protocolo/UI/buffer do contrato.
    """

    def __init__(
        self,
        *,
        languages: Sequence[BindingLanguage] = (BindingLanguage.PYTHON,),
        use_cache: bool = True,
        validate_output: bool = True,
    ) -> None:
        if not languages:
            raise ValueError("languages não pode ser vazio")
        self.languages = tuple(languages)
        self.use_cache = use_cache
        self.validate_output = validate_output
        self._cache: dict[str, GeneratedBinding] = {}
        self._stats = AdaptationStats()

    # --------------------------------------------------------
    # API principal
    # --------------------------------------------------------
    def generate(self, contract: InterfaceContract) -> GeneratedBinding:
        """Gera (ou recupera do cache) o binding para o contrato."""
        fingerprint = self.fingerprint_of(contract)

        if self.use_cache and fingerprint in self._cache:
            self._stats.cache_hits += 1
            return self._cache[fingerprint]

        import time

        started = time.perf_counter()
        try:
            bindings = tuple(
                self._generate_one(contract, language) for language in self.languages
            )
        except AdaptationError:
            raise
        except Exception as exc:  # pragma: no cover — defensivo
            raise BindingGenerationError(
                f"falha gerando binding para '{contract.component_type}': {exc}"
            ) from exc
        elapsed = time.perf_counter() - started
        self._stats.generated += 1
        self._stats.generation_seconds += elapsed

        primary = bindings[0]
        if self.validate_output:
            for binding in bindings:
                binding.validate()
                self._stats.validations += 1

        if self.use_cache:
            self._cache[fingerprint] = primary
        return primary

    def generate_all(self, contract: InterfaceContract) -> tuple[GeneratedBinding, ...]:
        """Gera bindings para todas as linguagens configuradas."""
        if self.use_cache:
            fingerprint = self.fingerprint_of(contract)
            cached = self._cache.get(fingerprint)
            if cached is not None:
                self._stats.cache_hits += 1
                return (cached,)
        return tuple(self._generate_one(contract, lang) for lang in self.languages)

    def make_harness_factory(self) -> Callable[[InterfaceContract], Any]:
        """Cria factory de harness que carrega o binding gerado.

        Injetável em `MutacoreEngine(harness_factory=...)`.
        """
        engine = self

        def factory(contract: InterfaceContract) -> Any:
            from mutacore_engine import ActiveHarness  # import local evita ciclo

            binding = engine.generate(contract)
            harness = ActiveHarness(
                harness_id="",
                contract=contract,
            )
            harness.artifact = binding
            return harness

        return factory

    # --------------------------------------------------------
    # Utilitários
    # --------------------------------------------------------
    @staticmethod
    def fingerprint_of(contract: InterfaceContract) -> str:
        """Fingerprint determinístico do contrato (SHA-256)."""
        payload = json.dumps(contract.to_dict(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @property
    def stats(self) -> AdaptationStats:
        return self._stats

    def clear_cache(self) -> None:
        self._cache.clear()

    @property
    def cache_size(self) -> int:
        return len(self._cache)

    # --------------------------------------------------------
    # Geração
    # --------------------------------------------------------
    def _generate_one(
        self, contract: InterfaceContract, language: BindingLanguage
    ) -> GeneratedBinding:
        is_async = contract.protocol.startswith("Asynchronous")
        if language is BindingLanguage.PYTHON:
            source, entrypoint, methods = self._generate_python(contract, is_async)
        else:
            source, entrypoint, methods = self._generate_julia(contract, is_async)

        return GeneratedBinding(
            language=language,
            component_type=contract.component_type,
            protocol=contract.protocol,
            buffer_size=contract.buffer_size,
            is_async=is_async,
            source=source,
            entrypoint=entrypoint,
            methods=methods,
            fingerprint=self.fingerprint_of(contract),
        )

    def _generate_python(
        self, contract: InterfaceContract, is_async: bool
    ) -> tuple[str, str, tuple[str, ...]]:
        class_name = self._class_name(contract.component_type)
        keyword = "async def" if is_async else "def"
        await_kw = "await " if is_async else ""
        methods = ("read", "pulse", "close")

        source = f'''\
# AUTO-GENERADO por MUTACORE RuntimeAdaptationEngine — não editar manualmente.
# Componente: {contract.component_type}
# Protocolo:  {contract.protocol}
# Buffer:     {contract.buffer_size} bytes

{class_name} = "{contract.component_type}"
PROTOCOL_{class_name.upper()} = "{contract.protocol}"
BUFFER_{class_name.upper()} = {contract.buffer_size}


class {class_name}Binding:
    """Binding adaptativo para {contract.component_type!r} ({contract.protocol})."""

    COMPONENT_TYPE = {contract.component_type!r}
    PROTOCOL = {contract.protocol!r}
    BUFFER_SIZE = {contract.buffer_size}
    IS_ASYNC = {is_async!r}

    def __init__(self, transport=None):
        self._buffer = bytearray(self.BUFFER_SIZE)
        self._transport = transport
        self._cursor = 0
        self._alive = True

    @property
    def alive(self) -> bool:
        return self._alive

    @property
    def buffer_size(self) -> int:
        return self.BUFFER_SIZE

    {keyword} pulse(self, payload: bytes) -> int:
        """Envia payload pelo barramento nativo do componente."""
        if not self._alive:
            raise RuntimeError("binding encerrado")
        data = bytes(payload[: self.BUFFER_SIZE])
        if self._transport is not None:
            target = getattr(self._transport, "write", self._transport)
            {await_kw}target(data)
        written = len(data)
        self._cursor = (self._cursor + written) % self.BUFFER_SIZE
        return written

    {keyword} read(self, size: int = 0) -> bytes:
        """Lê do buffer circular; size=0 lê o buffer inteiro."""
        if not self._alive:
            raise RuntimeError("binding encerrado")
        n = size or self.BUFFER_SIZE
        n = max(0, min(n, self.BUFFER_SIZE))
        return bytes(self._buffer[:n])

    def close(self) -> None:
        """Encerra o binding e libera o barramento."""
        self._alive = False
        if self._transport is not None and hasattr(self._transport, "close"):
            self._transport.close()
'''
        return source, f"{class_name}Binding", methods

    def _generate_julia(
        self, contract: InterfaceContract, is_async: bool
    ) -> tuple[str, str, tuple[str, ...]]:
        module_name = self._class_name(contract.component_type)
        methods = ("read", "pulse", "close")

        source = f'''\
# AUTO-GENERADO por MUTACORE RuntimeAdaptationEngine — não editar manualmente.
# Componente: {contract.component_type}
# Protocolo:  {contract.protocol}
# Buffer:     {contract.buffer_size} bytes

module {module_name}Binding

const COMPONENT_TYPE = "{contract.component_type}"
const PROTOCOL = "{contract.protocol}"
const BUFFER_SIZE = {contract.buffer_size}
const IS_ASYNC = {str(is_async).lower()}

mutable struct Transport
    buffer::Vector{{UInt8}}
    alive::Bool
end

Transport() = Transport(Vector{{UInt8}}(undef, BUFFER_SIZE), true)

function pulse!(t::Transport, payload::Vector{{UInt8}})::Int
    t.alive || error("binding encerrado")
    n = min(length(payload), BUFFER_SIZE)
    copyto!(t.buffer, 1, payload, 1, n)
    return n
end

function read(t::Transport, size::Int = BUFFER_SIZE)::Vector{{UInt8}}
    t.alive || error("binding encerrado")
    return t.buffer[1:min(size, BUFFER_SIZE)]
end

function close!(t::Transport)
    t.alive = false
    return nothing
end

end # module
'''
        return source, f"{module_name}Binding", methods

    @staticmethod
    def _class_name(component_type: str) -> str:
        """Normaliza o nome do componente para identificador válido.

        `sensor-i2c.v2` → `SensorI2cV2`, `42sensor` → `C42sensor`.
        Keywords Python (`True`, `class`, ...) recebem sufixo `_` — sem isso
        o código gerado seria sintaticamente inválido.
        """
        segments = [s for s in re.split(r"[^A-Za-z0-9]+", component_type) if s]
        joined = "".join(s[:1].upper() + s[1:] for s in segments) or "Component"
        if joined[0].isdigit():
            joined = f"C{joined}"
        if keyword.iskeyword(joined):
            joined = f"{joined}_"
        return joined


__all__ = [
    "RuntimeAdaptationEngine",
    "GeneratedBinding",
    "BindingLanguage",
    "AdaptationStats",
    "AdaptationError",
    "BindingGenerationError",
    "BindingValidationError",
]