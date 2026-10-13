"""sandbox.py — Camada 3 (Interface Harness): Sandbox Lógico.

Sandboxing lógico por componente para evitar falhas em cascata
(*tail latency collapse* — spec: docs/SYMBIOTA.md, seção 1).

Responsabilidades:
    - Contenção de falhas: exceções e timeouts NUNCA escapam ao MUTACORE
      (invariante #4 — estendida aos harnesses adaptados da Camada 3)
    - Reinício com orçamento: cada harness tem teto de restarts
    - Circuit breaker: falhas consecutivas abrem o circuito e o componente
      é posto em fast-fail (não executa mais, não atrasa o pipeline)
    - Guarda de recursos: payload acima do limite é rejeitado antes de
      tocar o barramento real

O sandbox é cooperativo e sem dependências externas — funciona com
harnesses reais, bindings gerados e dublês de teste.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional, Sequence

logger = logging.getLogger(__name__)


# ------------------------------------------------------------
# Tipos
# ------------------------------------------------------------
class FailureKind(str, Enum):
    """Classificação das falhas contidas."""

    EXCEPTION = "exception"
    TIMEOUT = "timeout"
    RESOURCE = "resource"
    CIRCUIT_OPEN = "circuit_open"


@dataclass(frozen=True)
class SandboxPolicy:
    """Política de isolamento de um harness."""

    max_restarts: int = 3
    operation_timeout: float = 0.1
    failure_threshold: int = 5
    max_payload_bytes: int = 1 << 20

    def __post_init__(self) -> None:
        if self.max_restarts < 0:
            raise ValueError(f"max_restarts deve ser >= 0, recebido: {self.max_restarts}")
        if self.operation_timeout <= 0:
            raise ValueError(
                f"operation_timeout deve ser > 0, recebido: {self.operation_timeout}"
            )
        if self.failure_threshold < 1:
            raise ValueError(
                f"failure_threshold deve ser >= 1, recebido: {self.failure_threshold}"
            )
        if self.max_payload_bytes < 1:
            raise ValueError(
                f"max_payload_bytes deve ser >= 1, recebido: {self.max_payload_bytes}"
            )


@dataclass(frozen=True)
class SandboxResult:
    """Resultado de uma operação isolada."""

    ok: bool
    value: Any = None
    error: Optional[str] = None
    kind: Optional[FailureKind] = None
    restarts_used: int = 0
    duration_ms: float = 0.0


@dataclass
class SandboxState:
    """Estado observável do sandbox."""

    component_type: str
    restarts: int = 0
    failures: int = 0
    successes: int = 0
    circuit_open: bool = False
    last_error: Optional[str] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "component_type": self.component_type,
            "restarts": self.restarts,
            "failures": self.failures,
            "successes": self.successes,
            "circuit_open": self.circuit_open,
            "last_error": self.last_error,
        }


# ------------------------------------------------------------
# Sandbox
# ------------------------------------------------------------
class LogicalSandbox:
    """Isolamento lógico de um harness (ou binding) individual."""

    def __init__(
        self,
        harness: Any,
        *,
        component_type: Optional[str] = None,
        policy: Optional[SandboxPolicy] = None,
        factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.policy = policy or SandboxPolicy()
        self.harness = harness
        self.factory = factory
        resolved = component_type or getattr(harness, "component_type", None)
        if resolved is None:
            contract = getattr(harness, "contract", None)
            resolved = getattr(contract, "component_type", "desconhecido")
        self.state = SandboxState(component_type=str(resolved))

    # --------------------------------------------------------
    # Execução isolada
    # --------------------------------------------------------
    async def execute(
        self,
        operation: Callable[[Any], Any],
        *,
        timeout: Optional[float] = None,
        payload_size: Optional[int] = None,
    ) -> SandboxResult:
        """Executa operação sob isolamento total (nunca levanta exceção)."""
        if self.state.circuit_open:
            return self._fast_fail(FailureKind.CIRCUIT_OPEN, "circuito aberto")

        if payload_size is not None and payload_size > self.policy.max_payload_bytes:
            return self._record_failure(
                FailureKind.RESOURCE,
                f"payload {payload_size} B excede limite {self.policy.max_payload_bytes} B",
            )

        restarts_used = 0
        effective_timeout = timeout if timeout is not None else self.policy.operation_timeout

        while True:
            started = time.perf_counter()
            try:
                result = operation(self.harness)
                if asyncio.iscoroutine(result):
                    result = await asyncio.wait_for(result, effective_timeout)
                value = result
                if asyncio.iscoroutine(value):  # pragma: no cover — defensivo
                    value = await value
            except asyncio.TimeoutError:
                restarts_used += 1
                outcome = self._record_failure(
                    FailureKind.TIMEOUT,
                    f"timeout após {effective_timeout}s",
                    restarts_used,
                )
                if not self._restart_or_give_up(restarts_used):
                    return outcome
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                restarts_used += 1
                outcome = self._record_failure(
                    FailureKind.EXCEPTION, f"{type(exc).__name__}: {exc}", restarts_used
                )
                if not self._restart_or_give_up(restarts_used):
                    return outcome
            else:
                duration = (time.perf_counter() - started) * 1000
                self.state.successes += 1
                self.state.failures = 0  # sucesso fecha o circuito
                self.state.circuit_open = False
                return SandboxResult(
                    ok=True,
                    value=value,
                    restarts_used=restarts_used,
                    duration_ms=duration,
                )

    def execute_sync(
        self,
        operation: Callable[[Any], Any],
        *,
        payload_size: Optional[int] = None,
    ) -> SandboxResult:
        """Versão síncrona (sem suporte a corrotinas)."""
        if self.state.circuit_open:
            return self._fast_fail(FailureKind.CIRCUIT_OPEN, "circuito aberto")

        if payload_size is not None and payload_size > self.policy.max_payload_bytes:
            return self._record_failure(
                FailureKind.RESOURCE,
                f"payload {payload_size} B excede limite {self.policy.max_payload_bytes} B",
            )

        restarts_used = 0
        while True:
            try:
                value = operation(self.harness)
            except Exception as exc:
                restarts_used += 1
                outcome = self._record_failure(
                    FailureKind.EXCEPTION, f"{type(exc).__name__}: {exc}", restarts_used
                )
                if not self._restart_or_give_up(restarts_used):
                    return outcome
            else:
                self.state.successes += 1
                self.state.failures = 0
                self.state.circuit_open = False
                return SandboxResult(ok=True, value=value, restarts_used=restarts_used)

    # --------------------------------------------------------
    # Reinício / circuito
    # --------------------------------------------------------
    def _restart_or_give_up(self, restarts_used: int) -> bool:
        """Retorna True se deve tentar novamente, False se deve desistir."""
        if restarts_used > self.policy.max_restarts:
            return False
        return self.restart()

    def restart(self) -> bool:
        """Reinicia o harness se possível. Retorna False se esgotado."""
        if self.state.restarts >= self.policy.max_restarts:
            return False
        self.state.restarts += 1
        if self.factory is not None:
            try:
                self.harness = self.factory()
                return True
            except Exception:
                logger.exception(
                    "[SANDBOX] factory falhou ao reiniciar %s", self.state.component_type
                )
                return False
        # Sem factory: encerra o harness atual (não há como reconstruí-lo)
        try:
            if hasattr(self.harness, "close"):
                self.harness.close()
        except Exception:
            logger.warning("[SANDBOX] falha ao fechar harness em restart")
        return True

    def trip_circuit(self, reason: str) -> None:
        """Abre o circuito manualmente (fast-fail subsequente)."""
        self.state.circuit_open = True
        self.state.last_error = reason
        logger.warning("[SANDBOX] circuito aberto para %s: %s", self.state.component_type, reason)

    def close(self) -> None:
        try:
            if hasattr(self.harness, "close"):
                self.harness.close()
        except Exception:
            logger.warning("[SANDBOX] falha ao fechar harness")

    # --------------------------------------------------------
    # Internos
    # --------------------------------------------------------
    def _fast_fail(self, kind: FailureKind, message: str) -> SandboxResult:
        return SandboxResult(ok=False, error=message, kind=kind)

    def _record_failure(
        self, kind: FailureKind, message: str, restarts_used: int = 0
    ) -> SandboxResult:
        self.state.failures += 1
        self.state.last_error = message
        logger.warning(
            "[SANDBOX] %s falhou (%s): %s", self.state.component_type, kind.value, message
        )
        if self.state.failures >= self.policy.failure_threshold:
            self.trip_circuit(f"{self.state.failures} falhas consecutivas ({kind.value})")
        return SandboxResult(
            ok=False, error=message, kind=kind, restarts_used=restarts_used
        )

    @property
    def circuit_open(self) -> bool:
        return self.state.circuit_open


# ------------------------------------------------------------
# Registry
# ------------------------------------------------------------
class SandboxRegistry:
    """Gerencia sandboxes por componente (isolamento do ecossistema)."""

    def __init__(self, policy: Optional[SandboxPolicy] = None) -> None:
        self.policy = policy or SandboxPolicy()
        self._sandboxes: dict[str, LogicalSandbox] = {}
        self._executions = 0
        self._contained_failures = 0

    def wrap(
        self,
        harness: Any,
        *,
        component_type: Optional[str] = None,
        factory: Optional[Callable[[], Any]] = None,
    ) -> LogicalSandbox:
        """Cria (ou recupera) o sandbox de um harness."""
        resolved = component_type or getattr(harness, "component_type", None)
        if resolved is None:
            contract = getattr(harness, "contract", None)
            resolved = getattr(contract, "component_type", None)
        key = str(resolved or f"harness-{id(harness)}")
        if key not in self._sandboxes:
            self._sandboxes[key] = LogicalSandbox(
                harness, component_type=key, policy=self.policy, factory=factory
            )
        return self._sandboxes[key]

    def wrap_all(self, harnesses: Sequence[Any]) -> list[LogicalSandbox]:
        return [self.wrap(h) for h in harnesses]

    def get(self, component_type: str) -> Optional[LogicalSandbox]:
        return self._sandboxes.get(component_type)

    async def execute(
        self, component_type: str, operation: Callable[[Any], Any], **kwargs: Any
    ) -> SandboxResult:
        """Executa operação no sandbox do componente (contida)."""
        sandbox = self._sandboxes.get(component_type)
        if sandbox is None:
            return SandboxResult(
                ok=False, error=f"componente '{component_type}' não registrado",
                kind=FailureKind.CIRCUIT_OPEN,
            )
        self._executions += 1
        result = await sandbox.execute(operation, **kwargs)
        if not result.ok:
            self._contained_failures += 1
        return result

    def close_all(self) -> None:
        for sandbox in self._sandboxes.values():
            sandbox.close()
        self._sandboxes.clear()

    @property
    def stats(self) -> dict[str, Any]:
        return {
            "sandboxes": len(self._sandboxes),
            "executions": self._executions,
            "contained_failures": self._contained_failures,
            "open_circuits": sum(1 for s in self._sandboxes.values() if s.circuit_open),
        }


__all__ = [
    "LogicalSandbox",
    "SandboxRegistry",
    "SandboxPolicy",
    "SandboxResult",
    "SandboxState",
    "FailureKind",
]