"""audit_api_names.py — Nomes reais de API NT via política de auditoria (Windows).

O provider `Microsoft-Windows-Kernel-Audit-API-Calls` emite o nome da API
NT chamada por cada processo — é o caminho autoritativo para "quais
chamadas de sistema este componente realmente faz".

    Habilitar subcategoria de auditoria (admin):
        auditpol /set /subcategory:{0CCE9212-69AE-11D9-BED3-505054503030}:SUCCESS

    Capturar (admin + ETW funcional):
        from audit_api_names import capture_api_names
        nomes = capture_api_names(target_pid=os.getpid(), duration_ms=300)

Robustez deLocalization (achado em campo):
    `auditpol` é **localizado** — nomes em inglês como "System Integrity"
    são REJEITADOS em Windows em português (rc=87). Toda manipulação de
    política usa **GUIDs**, que são invariantes de idioma. Os GUIDs são
    resolvidos em runtime (auditpol /list /v, wevtutil gp), não fixados.

Limites honestos:
    - Exige privilégio administrativo para LEITURA e ESCRITA da política
      (leitura sem admin devolve 0x522 / 1314 — tratado como erro claro).
    - Não é instrumentação de baixo nível: é o log de auditoria do kernel,
      logo sujeito ao volume de eventos e às opções de granularidade da
      política. Para syscall por número (e não nome), use eBPF no Linux.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Optional

from etw_consumer import (
    EVENT_RECORD,
    EVENT_TRACE_HEADER,
    EtwCollection,
    EtwProcessConsumer,
    GUID,
    KernelEvent,
)
from rea_interceptor import REAInterceptionError

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

# Provider que emite nomes de API NT (GUID confirmado em runtime)
AUDIT_API_PROVIDER_NAME = "Microsoft-Windows-Kernel-Audit-API-Calls"
# Fallback documentado — confirmado por `wevtutil gp` em Windows 10/11
AUDIT_API_PROVIDER_GUID_FALLBACK = "e02a841c-75a3-4fa7-afc8-ae09cf9b7f23"

# Subcategoria que dispara esse provider
SYSTEM_INTEGRITY_SUBCATEGORY_GUID = "{0CCE9212-69AE-11D9-BED3-505054503030}"
SYSTEM_CATEGORY_GUID = "{69979848-797A-11D9-BED3-505054503030}"

GUID_PATTERN = re.compile(
    r"\{?([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\}?"
)


# ------------------------------------------------------------
# Execução de utilitários do Windows
# ------------------------------------------------------------
def _run(command: list[str], timeout: int = 15) -> subprocess.CompletedProcess[str]:
    """Executa um utilitário do Windows capturando saída com erros tolerados."""
    try:
        return subprocess.run(  # noqa: S603 — argumentos construídos internamente
            command,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise REAInterceptionError(f"executável ausente: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise REAInterceptionError(f"timeout executando {command[0]}") from exc


def _is_admin() -> bool:
    if IS_WINDOWS:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


# ------------------------------------------------------------
# Resolução de GUIDs (independente de idioma)
# ------------------------------------------------------------
def resolve_provider_guid(
    provider_name: str = AUDIT_API_PROVIDER_NAME,
) -> Optional[str]:
    """Resolve o GUID real do provider via `wevtutil gp` (não requer admin).

    Returns:
        GUID em formato canônico com chaves, ou None se o provider não existir.
    """
    if not IS_WINDOWS:
        return None
    if shutil.which("wevtutil") is None:
        return None
    try:
        result = _run(["wevtutil", "gp", provider_name, "/ge:true"])
    except REAInterceptionError:
        return None
    for line in result.stdout.splitlines():
        if line.strip().lower().startswith("guid:"):
            match = GUID_PATTERN.search(line)
            if match:
                return match.group(1).lower()
    return None


def resolve_audit_subcategory(needle: str) -> Optional[tuple[str, str]]:
    """Localiza uma subcategoria de auditoria por nome OU GUID.

    Returns:
        (guid, nome_localizado) ou None.
    """
    if not IS_WINDOWS or shutil.which("auditpol") is None:
        return None
    result = _run(["auditpol", "/list", "/v", "/subcategory:*"])
    for line in result.stdout.splitlines():
        if "{" not in line:
            continue
        guid_match = GUID_PATTERN.search(line)
        if not guid_match:
            continue
        guid = guid_match.group(1).upper()
        name = line[: guid_match.start()].strip()
        if needle.lower() in name.lower() or needle.strip("{}").upper() == guid:
            return guid, name
    return None


# ------------------------------------------------------------
# Política de auditoria
# ------------------------------------------------------------
@dataclass(frozen=True)
class AuditPolicyState:
    """Estado da política de auditoria de uma subcategoria."""

    guid: str
    name: str
    success: bool
    failure: bool
    raw: str = ""

    @property
    def enabled(self) -> bool:
        return self.success or self.failure

    def as_dict(self) -> dict[str, Any]:
        return {
            "guid": self.guid,
            "name": self.name,
            "success": self.success,
            "failure": self.failure,
            "enabled": self.enabled,
        }


def get_audit_policy(subcategory_guid: str = SYSTEM_INTEGRITY_SUBCATEGORY_GUID) -> AuditPolicyState:
    """Lê a política de auditoria de uma subcategoria (requer admin).

    Usa GUID — nomes localizados quebrariam em Windows não-inglês.
    """
    _require_windows_admin("consultar a política de auditoria")
    guid = _normalize_guid(subcategory_guid)
    result = _run(["auditpol", "/get", f"/subcategory:{guid}"])
    if result.returncode != 0:
        raise REAInterceptionError(
            f"auditpol /get falhou (rc={result.returncode}): "
            f"{(result.stderr or result.stdout).strip()[:200]}"
        )
    output = result.stdout
    success = bool(re.search(r"Sucesso\s*:\s*(Sim|Yes)", output, re.IGNORECASE))
    failure = bool(re.search(r"Falha\s*:\s*(Sim|Yes)", output, re.IGNORECASE))
    return AuditPolicyState(
        guid=guid,
        name="",
        success=success,
        failure=failure,
        raw=output.strip(),
    )


def enable_audit_policy(
    subcategory_guid: str = SYSTEM_INTEGRITY_SUBCATEGORY_GUID,
    policy: str = "SUCCESS",
) -> AuditPolicyState:
    """Habilita auditoria para a subcategoria (requer admin).

    Raises:
        REAInterceptionError: sem admin ou recusa da política.
    """
    _require_windows_admin("alterar a política de auditoria")
    guid = _normalize_guid(subcategory_guid)
    result = _run(["auditpol", "/set", f"/subcategory:{guid}:{policy}"])
    if result.returncode != 0:
        raise REAInterceptionError(
            f"auditpol /set falhou (rc={result.returncode}): "
            f"{(result.stderr or result.stdout).strip()[:200]}"
        )
    return get_audit_policy(guid)


def restore_no_auditing(
    subcategory_guid: str = SYSTEM_INTEGRITY_SUBCATEGORY_GUID,
) -> AuditPolicyState:
    """Restaura 'No Auditing' para a subcategoria (requer admin)."""
    _require_windows_admin("alterar a política de auditoria")
    guid = _normalize_guid(subcategory_guid)
    result = _run(["auditpol", "/set", f"/subcategory:{guid}:NOAUDIT"])
    if result.returncode != 0:
        raise REAInterceptionError(
            f"auditpol /set falhou (rc={result.returncode}): "
            f"{(result.stderr or result.stdout).strip()[:200]}"
        )
    return get_audit_policy(guid)


# ------------------------------------------------------------
# Parsing de eventos de API
# ------------------------------------------------------------
def parse_counted_strings(payload: bytes) -> list[str]:
    """Extrai todas as counted strings UTF-16 plausíveis de um payload.

    O provider de auditoria é clássico (não-manifesto): o layout exato dos
    campos varia entre versões do Windows. Em vez de assumir posições, lemos
    todas as strings válidas — o consumidor decide o que fazer com elas.
    """
    strings: list[str] = []
    index = 0
    length = len(payload)
    while index + 2 <= length:
        char_count = int.from_bytes(payload[index : index + 2], "little")
        if 2 <= char_count <= 512:
            end = index + 2 + char_count * 2
            if end <= length:
                raw = payload[index + 2 : end]
                candidate = raw.decode("utf-16-le", errors="replace").rstrip("\x00")
                if candidate and all(ch.isprintable() for ch in candidate):
                    strings.append(candidate)
                    index = end
                    continue
        index += 2
    return strings


@dataclass
class ApiCallEvent:
    """Chamada de API observada pela auditoria do kernel."""

    pid: int
    strings: list[str] = field(default_factory=list)

    @property
    def api_name(self) -> str:
        """Nome mais provável da API (última string do payload)."""
        return self.strings[-1] if self.strings else ""

    @property
    def image_name(self) -> str:
        """Nome provável da imagem (primeira string)."""
        return self.strings[0] if self.strings else ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "api_name": self.api_name,
            "image_name": self.image_name,
            "strings": list(self.strings),
        }


# ------------------------------------------------------------
# Consumidor de auditoria
# ------------------------------------------------------------
class AuditApiNameConsumer(EtwProcessConsumer):
    """Consumidor ETW que habilita o provider de auditoria de API.

    Reutiliza a sessão da classe base e substitui apenas o provider ligado.
    """

    def __init__(
        self,
        *,
        target_pid: Optional[int] = None,
        session_name: str = "MUTACORE_AUDIT_CONSUMER",
        policy: str = "SUCCESS",
    ) -> None:
        super().__init__(
            target_pid=target_pid,
            session_name=session_name,
            enable_image_load=False,
        )
        self.policy = policy
        self.api_events: list[ApiCallEvent] = []

    def _enable_trace(self, trace_id: int) -> None:
        """Habilita o provider de auditoria de API NT."""
        guid_text = resolve_provider_guid() or AUDIT_API_PROVIDER_GUID_FALLBACK
        self._bind_apis()
        guid = GUID.parse(guid_text)
        ctypes.set_last_error(0)
        rc = self._advapi.EnableTraceEx2(
            trace_id, 0, 0, 0, 0, 0, ctypes.byref(guid), 0
        )
        if rc != 0:
            err = ctypes.get_last_error()
            raise REAInterceptionError(
                f"EnableTraceEx2 (audit API calls) falhou (WinError {err}) — "
                f"provider {guid_text} requer política de auditoria habilitada"
            )
        self._enabled_provider_guid = guid_text

    def _make_callback(self, collection: EtwCollection) -> Any:
        """Callback que captura nomes de API em vez de eventos de processo."""

        @ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.POINTER(EVENT_RECORD))
        def on_event(record_ptr: Any) -> int:
            try:
                record = record_ptr.contents
                data = record.EventData
                length = int(record.UserDataLength)
                if not data or length <= 0:
                    return 0
                payload = ctypes.string_at(data, length)
                if len(payload) < ctypes.sizeof(EVENT_TRACE_HEADER) + 4:
                    return 0

                strings = parse_counted_strings(payload)
                if not strings:
                    return 0
                pid = int.from_bytes(payload[4:8], "little") or int(
                    record.EventHeader.ProcessId
                )
                if self.target_pid is not None and pid != self.target_pid:
                    return 0
                self.api_events.append(ApiCallEvent(pid=pid, strings=strings))
                collection.events.append(
                    KernelEvent(
                        kind="api_call",
                        pid=pid,
                        timestamp=int(record.EventHeader.TimeStamp),
                        image=strings[0],
                        command_line=strings[-1],
                    )
                )
            except Exception:  # pragma: no cover — callback nunca levanta
                logger.debug("erro no callback de auditoria", exc_info=True)
            return 0

        self._callback_ref = on_event
        return on_event

    def api_names(self) -> list[str]:
        """Nomes reais de API capturados."""
        return sorted({e.api_name for e in self.api_events if e.api_name})


def capture_api_names(
    target_pid: Optional[int] = None,
    duration_ms: int = 300,
    policy: str = "SUCCESS",
) -> list[str]:
    """Captura nomes reais de API NT chamadas (requer admin + ETW + política).

    A subcategoria de auditoria é habilitada automaticamente e restaurada
    ao estado anterior ao final.

    Raises:
        REAInterceptionError: sem admin, sem ETW, ou sem eventos capturados —
            sempre com o motivo real.
    """
    if not IS_WINDOWS:
        raise REAInterceptionError(
            f"auditoria de API NT é específica de Windows (plataforma: {sys.platform})"
        )
    _require_windows_admin("capturar nomes de API NT")

    previous: Optional[AuditPolicyState] = None
    try:
        previous = get_audit_policy()
    except REAInterceptionError as exc:
        logger.debug("não foi possível ler a política atual: %s", exc)

    changed = False
    try:
        current = get_audit_policy() if previous is None else previous
        if not current.enabled:
            enable_audit_policy(policy=policy)
            changed = True

        consumer = AuditApiNameConsumer(target_pid=target_pid, policy=policy)
        consumer.open_session()
        try:
            consumer.collect(duration_ms=duration_ms)
        finally:
            consumer.close_session()

        names = consumer.api_names()
        if not names:
            raise REAInterceptionError(
                "sessão de auditoria ativa mas nenhum evento capturado — "
                "verifique a política da subcategoria e a granularidade"
            )
        return names
    finally:
        if changed and previous is not None and not previous.enabled:
            try:
                restore_no_auditing()
                logger.info("política de auditoria restaurada ao estado anterior")
            except REAInterceptionError as exc:  # pragma: no cover
                logger.warning("não foi possível restaurar a política: %s", exc)


# ------------------------------------------------------------
# Diagnóstico
# ------------------------------------------------------------
def audit_environment() -> dict[str, Any]:
    """Relatório honesto do suporte à auditoria de API nesta máquina."""
    provider_guid = resolve_provider_guid()
    subcategory = resolve_audit_subcategory(SYSTEM_INTEGRITY_SUBCATEGORY_GUID)
    return {
        "platform": sys.platform,
        "is_windows": IS_WINDOWS,
        "is_admin": _is_admin(),
        "auditpol_available": shutil.which("auditpol") is not None,
        "wevtutil_available": shutil.which("wevtutil") is not None,
        "provider_name": AUDIT_API_PROVIDER_NAME,
        "provider_guid": provider_guid,
        "provider_present": provider_guid is not None,
        "system_integrity_subcategory": subcategory[0] if subcategory else None,
        "system_integrity_name": subcategory[1] if subcategory else None,
        "can_read_policy": IS_WINDOWS and _is_admin(),
    }


# ------------------------------------------------------------
# Internos
# ------------------------------------------------------------
def _normalize_guid(value: str) -> str:
    """Normaliza um GUID para o formato com chaves usado pelo auditpol."""
    match = GUID_PATTERN.search(value)
    if not match:
        raise ValueError(f"GUID inválido: {value!r}")
    return "{" + match.group(1).upper() + "}"


def _require_windows_admin(action: str) -> None:
    if not IS_WINDOWS:
        raise REAInterceptionError(
            f"auditoria de API exige Windows (plataforma: {sys.platform})"
        )
    if not _is_admin():
        raise REAInterceptionError(
            f"auditoria de API exige privilégio administrativo para {action} "
            "(Erro 0x522 sem elevação)"
        )


__all__ = [
    "AuditApiNameConsumer",
    "AuditPolicyState",
    "ApiCallEvent",
    "capture_api_names",
    "enable_audit_policy",
    "restore_no_auditing",
    "get_audit_policy",
    "audit_environment",
    "resolve_provider_guid",
    "resolve_audit_subcategory",
    "parse_counted_strings",
    "AUDIT_API_PROVIDER_NAME",
    "AUDIT_API_PROVIDER_GUID_FALLBACK",
    "SYSTEM_INTEGRITY_SUBCATEGORY_GUID",
]