"""etw_consumer.py — Consumo profundo de ETW (ProcessTrace + buffers de usuário).

Camada 1 (Sensor Layer): captura REAL de eventos de kernel do Windows via
API de consumidor ETW:

    StartTrace      → abre sessão (logger privado ou KERNEL_LOGGER)
    EnableTraceEx   → liga os eventos de kernel desejados
    OpenTrace       → abre o consumidor em tempo real
    ProcessTrace    → laço de eventos (callback por EVENT_RECORD)

Diferente do sensor T0 (agregados de processo via psapi/procfs), aqui
obtemos **nomes reais** — nome da imagem carregada, linha de comando,
PID/PPID — a partir dos eventos do kernel.

Limites honestos:
    - Nomes são de IMAGENS e APIs NT registradas como eventos de kernel.
      Syscalls brutos (número + tabela) exigem `Microsoft-Windows-Kernel-
      Audit-API-Calls` com política de auditoria habilitada — habilitada
      opcionalmente por `enable_api_audit_policy()` (requer admin).
    - Requer Windows ETW funcional + privilégio administrativo.
      Sem isso, `capture_kernel_events()` levanta `REAInterceptionError`
      com o WinError original — nunca devolve dados simulados.
    - eBPF (Linux) para nomes de syscall permanece como backend separado.
"""

from __future__ import annotations

import ctypes
import logging
import os
import platform
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from rea_interceptor import REAInterceptionError

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"


# ------------------------------------------------------------
# Constantes ETW
# ------------------------------------------------------------
WNODE_TRACE_GUID = 0xFFFE
EVENT_TRACE_USE_PAGED_MEMORY = 0x01000000
EVENT_TRACE_REAL_TIME_MODE = 0x00000100
EVENT_TRACE_SYSTEM_LOGGER_MODE = 0x02000000
EVENT_TRACE_CONTROL_STOP = 1
EVENT_TRACE_CONTROL_QUERY = 2

EVENT_TRACE_FLAG_PROCESS_THREAD = 0x00000001
EVENT_TRACE_FLAG_IMAGE_LOAD = 0x00000004
EVENT_TRACE_FLAG_PROC_IO_COUNTERS = 0x00000020

# Tipos de evento do logger de kernel
EVENT_TRACE_TYPE_START = 1
EVENT_TRACE_TYPE_END = 2
EVENT_TRACE_TYPE_DC_START = 3
EVENT_TRACE_TYPE_IMAGE_LOAD = 10

# SystemTraceControlGuid — habilita providers de kernel
SYSTEM_TRACE_CONTROL_GUID = "9e814aad-3204-11d2-9a82-006008a86939"
# Microsoft-Windows-Kernel-Audit-API-Calls (nomes de API NT)
KERNEL_AUDIT_API_CALLS_GUID = "3d2fa8e0-6284-4d29-a716-a7b6374845a8"

# Tamanhos documentados (x64) — verificados em runtime pelos testes
EXPECTED_GUID_SIZE = 16
EXPECTED_EVENT_HEADER_SIZE = 72
EXPECTED_EVENT_RECORD_SIZE = 96
EXPECTED_TRACE_HEADER_SIZE = 4


# ------------------------------------------------------------
# Estruturas ctypes
# ------------------------------------------------------------
class GUID(ctypes.Structure):
    """GUID do Windows (16 bytes)."""

    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, text: str) -> "GUID":
        """Converte 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx' em GUID."""
        parts = text.strip("{}").split("-")
        if len(parts) != 5:
            raise ValueError(f"GUID inválido: {text!r}")
        raw = bytes.fromhex("".join(parts))
        if len(raw) != 16:
            raise ValueError(f"GUID deve ter 16 bytes: {text!r}")
        # O segundo argumento de from_buffer_copy é OFFSET, não tamanho
        return cls.from_buffer_copy(raw)

    def __str__(self) -> str:
        raw = bytes(self)
        d1, d2, d3 = int.from_bytes(raw[0:4], "little"), int.from_bytes(
            raw[4:6], "little"
        ), int.from_bytes(raw[6:8], "little")
        return (
            f"{d1:08x}-{d2:04x}-{d3:04x}-"
            f"{raw[8:10].hex()}-{raw[10:16].hex()}"
        )


class EVENT_TRACE_HEADER(ctypes.Structure):
    """Cabeçalho clássico de evento de kernel (4 bytes)."""

    _fields_ = [
        ("Size", ctypes.c_ushort),
        ("HeaderType", ctypes.c_ushort),
    ]


class EVENT_HEADER(ctypes.Structure):
    """EVENT_HEADER do Windows (72 bytes em x64).

    ThreadId/ProcessId são `ULONG` (4 bytes) no ABI do Windows — usar
    `ULONG64` desalinharia a leitura dos registros entregues pelo kernel.
    """

    _fields_ = [
        ("Size", ctypes.c_ushort),
        ("HeaderType", ctypes.c_ushort),
        ("Flags", ctypes.c_ushort),
        ("EventProperty", ctypes.c_ushort),
        ("ThreadId", ctypes.c_ulong),
        ("ProcessId", ctypes.c_ulong),
        ("TimeStamp", ctypes.c_longlong),
        ("ProviderId", GUID),
        ("EventId", GUID),
        ("Version", ctypes.c_ushort),
        ("Channel", ctypes.c_ubyte),
        ("Level", ctypes.c_ubyte),
        ("Opcode", ctypes.c_ubyte),
        ("Task", ctypes.c_ubyte),
        ("Keyword", ctypes.c_ulonglong),
    ]


class EVENT_RECORD(ctypes.Structure):
    """EVENT_RECORD entregue ao callback de ProcessTrace (96 bytes em x64)."""

    _fields_ = [
        ("EventHeader", EVENT_HEADER),
        ("EventData", ctypes.c_void_p),
        ("UserDataLength", ctypes.c_ulong),
        ("UserContext", ctypes.c_void_p),
    ]


class _EventTraceProperties(ctypes.Structure):
    """EVENT_TRACE_PROPERTIES (112 bytes em x64)."""

    _fields_ = [
        ("Wnode", ctypes.c_byte * 40),  # WNODE_HEADER opaco
        ("BufferSize", ctypes.c_ulonglong),
        ("MinimumBuffers", ctypes.c_ulong),
        ("MaximumBuffers", ctypes.c_ulong),
        ("MaximumFileSize", ctypes.c_ulong),
        ("LogFileMode", ctypes.c_ulong),
        ("FlushTimer", ctypes.c_ulong),
        ("EnableFlags", ctypes.c_ulong),
        ("AgeLimit", ctypes.c_ulong),
        ("NumberOfBuffers", ctypes.c_ulong),
        ("FreeBuffers", ctypes.c_ulong),
        ("EventsLost", ctypes.c_ulong),
        ("BuffersWritten", ctypes.c_ulong),
        ("LogBuffersLost", ctypes.c_ulong),
        ("RealTimeBuffersLost", ctypes.c_ulong),
        ("LoggerThreadId", ctypes.c_ulong),
        ("LogFileNameOffset", ctypes.c_ulong),
        ("LoggerNameOffset", ctypes.c_ulong),
    ]


# ------------------------------------------------------------
# Parsing de payload (testável sem privilégio)
# ------------------------------------------------------------
def read_counted_string(buffer: bytes, offset: int) -> str:
    """Lê uma counted string UTF-16 do payload de kernel.

    Formato: USHORT com o número de caracteres (NUL incluso), seguido de
    N caracteres UTF-16LE.

    Raises:
        REAInterceptionError: se o offset/len ultrapassar o payload.
    """
    if offset < 0 or offset + 2 > len(buffer):
        raise REAInterceptionError(
            f"offset {offset} inválido para payload de {len(buffer)} bytes"
        )
    char_count = int.from_bytes(buffer[offset : offset + 2], "little")
    if char_count == 0:
        return ""
    end = offset + 2 + char_count * 2
    if end > len(buffer):
        raise REAInterceptionError(
            f"counted string em {offset} excede payload ({end} > {len(buffer)})"
        )
    raw = buffer[offset + 2 : end]
    return raw.decode("utf-16-le", errors="replace").rstrip("\x00")


def parse_process_start(payload: bytes) -> dict[str, Any]:
    """Extrai dados de um evento de início de processo do kernel.

    Layout clássico (EVENT_TRACE_HEADER + ProcStart):
        +0  USHORT Size
        +2  USHORT Type (1 = start, 3 = rundown/DC)
        +4  ULONG  ProcessId
        +8  ULONG  ParentId
        +12 ULONG  SessionId
        +16 ULONG  ExitStatus
        +20 ULONG  Directory (offset da counted string)
        +24 ULONG  CommandLine (offset da counted string)

    Campos ausentes (versões antigas do layout) simplesmente não entram
    no resultado — nunca há leitura fora dos limites.
    """
    if len(payload) < EXPECTED_TRACE_HEADER_SIZE + 4:
        raise REAInterceptionError(
            f"payload de processo curto demais: {len(payload)} bytes"
        )

    header = EVENT_TRACE_HEADER.from_buffer_copy(payload, 0)
    result: dict[str, Any] = {
        "size": int(header.Size),
        "type": int(header.HeaderType),
    }

    def u32(at: int) -> Optional[int]:
        if at + 4 > len(payload):
            return None
        return int.from_bytes(payload[at : at + 4], "little")

    result["pid"] = u32(4)
    result["parent_pid"] = u32(8)
    result["session_id"] = u32(12)

    directory_offset = u32(20)
    cmdline_offset = u32(24)

    if directory_offset:
        try:
            result["directory"] = read_counted_string(payload, directory_offset)
        except REAInterceptionError:
            result["directory"] = ""
    if cmdline_offset:
        try:
            result["command_line"] = read_counted_string(payload, cmdline_offset)
        except REAInterceptionError:
            result["command_line"] = ""

    return result


IMAGE_EXTENSIONS = (".exe", ".dll", ".com", ".sys", ".bat", ".cmd", ".scr", ".msi")


def image_name_from_path(command_line: str) -> str:
    """Extrai o nome da imagem de uma linha de comando.

    Lida com os dois formatos usuais:
        "C:\\Program Files\\App\\app.exe" --flag   (aspas)
        C:\\Windows\\system32\\cmd.exe /c ...      (sem aspas, com espaços)
    """
    text = command_line.strip()
    if not text:
        return ""

    # 1) caminho entre aspas
    if text.startswith('"'):
        closing = text.find('"', 1)
        if closing > 1:
            return os.path.basename(text[1:closing].replace("\\", "/").rstrip("/"))
        text = text[1:]

    # 2) primeiro token que termina em extensão de executável
    for token in text.split():
        base = token.replace("\\", "/").rstrip("/")
        if base.lower().endswith(IMAGE_EXTENSIONS):
            return os.path.basename(base)

    # 3) fallback: primeiro token
    first = text.split()[0] if text.split() else ""
    return os.path.basename(first.replace("\\", "/").rstrip("/"))


# ------------------------------------------------------------
# Eventos coletados
# ------------------------------------------------------------
@dataclass
class KernelEvent:
    """Evento real extraído do kernel logger."""

    kind: str
    pid: int
    timestamp: int
    image: str = ""
    command_line: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "pid": self.pid,
            "image": self.image,
            "command_line": self.command_line,
            "timestamp": self.timestamp,
        }


@dataclass
class EtwCollection:
    """Resultado de uma coleta ETW."""

    events: list[KernelEvent] = field(default_factory=list)
    events_lost: int = 0
    duration_ms: float = 0.0

    @property
    def image_names(self) -> list[str]:
        return [e.image for e in self.events if e.image]

    @property
    def api_names(self) -> list[str]:
        return [e.image for e in self.events if e.kind == "api"]

    def pids(self) -> list[int]:
        return [e.pid for e in self.events if e.pid]

    def as_dict(self) -> dict[str, Any]:
        return {
            "events": len(self.events),
            "events_lost": self.events_lost,
            "images": sorted(set(self.image_names)),
            "pids": sorted(set(self.pids()))[:16],
            "duration_ms": round(self.duration_ms, 2),
        }


# ------------------------------------------------------------
# Consumidor ETW
# ------------------------------------------------------------
def _is_admin() -> bool:
    if IS_WINDOWS:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def etw_requirements() -> dict[str, Any]:
    """Pré-requisitos para consumo ETW, com o estado real de cada um."""
    return {
        "platform_is_windows": IS_WINDOWS,
        "platform": platform.system(),
        "is_admin": _is_admin(),
        "ok": IS_WINDOWS and _is_admin(),
    }


class EtwProcessConsumer:
    """Consumidor ETW em tempo real (kernel logger).

    Uso típico:
        consumer = EtwProcessConsumer(target_pid=os.getpid())
        result = consumer.collect(duration_ms=200)
    """

    def __init__(
        self,
        *,
        target_pid: Optional[int] = None,
        session_name: str = "MUTACORE_ETW_CONSUMER",
        enable_image_load: bool = True,
        enable_api_audit: bool = False,
    ) -> None:
        self.target_pid = target_pid
        self.session_name = session_name
        self.enable_image_load = enable_image_load
        self.enable_api_audit = enable_api_audit
        self._trace_id = 0
        self._opened = False
        self._advapi: Any = None

    # --------------------------------------------------------
    # Ciclo de vida da sessão
    # --------------------------------------------------------
    def open_session(self) -> int:
        """Abre sessão ETW + consumidor. Retorna o trace_id."""
        self._require_environment()
        self._advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self._bind_apis()

        trace_id = self._start_trace()
        try:
            self._enable_trace(trace_id)
            self._trace_id = trace_id
            self._opened = True
        except Exception:
            self.close_session()
            raise
        return trace_id

    def close_session(self) -> None:
        """Encerra a sessão ETW e libera os handles."""
        if self._advapi is not None and self._trace_id:
            try:
                self._advapi.ControlTraceW(
                    self._trace_id, None, None, EVENT_TRACE_CONTROL_STOP
                )
            except Exception:  # pragma: no cover — melhor esforço
                logger.debug("falha ao parar sessão ETW", exc_info=True)
        self._trace_id = 0
        self._opened = False

    def __enter__(self) -> "EtwProcessConsumer":
        self.open_session()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close_session()

    # --------------------------------------------------------
    # API bindings
    # --------------------------------------------------------
    def _bind_apis(self) -> None:
        advapi = self._advapi
        advapi.StartTraceW.restype = ctypes.c_long
        advapi.StartTraceW.argtypes = [
            ctypes.POINTER(ctypes.c_ulonglong),
            ctypes.c_wchar_p,
            ctypes.POINTER(_EventTraceProperties),
        ]
        advapi.EnableTraceEx2.restype = ctypes.c_long
        advapi.EnableTraceEx2.argtypes = [
            ctypes.c_ulonglong,   # TraceId
            ctypes.c_ulonglong,   # IsEnabled
            ctypes.c_ulong,      # Level
            ctypes.c_ulong,      # MatchAnyKeyword
            ctypes.c_ulong,      # MatchAllKeyword
            ctypes.c_ulong,      # EnableProperty
            ctypes.POINTER(GUID),  # EnableFilterDesc
            ctypes.c_ulong,      # FilterDescCount
        ]
        advapi.OpenTraceW.restype = ctypes.c_ulonglong
        advapi.OpenTraceW.argtypes = [
            ctypes.c_ulonglong,   # TraceId
            ctypes.c_ulong,       # EventCallback
            ctypes.c_void_p,      # Context
            ctypes.c_ulong,       # ControlCallback
            ctypes.c_void_p,      # ControlContext
            ctypes.c_ulong,       # EventBufferSize
            ctypes.c_ulong,       # MinBuffers
            ctypes.c_ulong,       # MaxBuffers
        ]
        advapi.ProcessTrace.restype = ctypes.c_ulong
        advapi.ProcessTrace.argtypes = [
            ctypes.POINTER(ctypes.c_ulonglong),  # HandleArray
            ctypes.c_ulong,                      # HandleCount
            ctypes.c_void_p,                     # StartTime
            ctypes.c_void_p,                     # EndTime
        ]
        advapi.CloseTrace.restype = ctypes.c_ulong
        advapi.CloseTrace.argtypes = [ctypes.c_ulonglong]
        advapi.ControlTraceW.restype = ctypes.c_long
        advapi.ControlTraceW.argtypes = [
            ctypes.c_ulonglong,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_ulong,
        ]

    def _start_trace(self) -> int:
        struct_size = ctypes.sizeof(_EventTraceProperties)
        name_bytes = (self.session_name + "\0").encode("utf-16-le")
        buffer = ctypes.create_string_buffer(struct_size + len(name_bytes) + 2)
        props = ctypes.cast(buffer, ctypes.POINTER(_EventTraceProperties)).contents
        props.Wnode[0:4] = struct_size.to_bytes(4, "little")
        props.Wnode[4:8] = WNODE_TRACE_GUID.to_bytes(4, "little")
        props.Wnode[32:36] = EVENT_TRACE_USE_PAGED_MEMORY.to_bytes(4, "little")
        props.LogFileMode = EVENT_TRACE_REAL_TIME_MODE
        props.EnableFlags = EVENT_TRACE_FLAG_PROCESS_THREAD | EVENT_TRACE_FLAG_PROC_IO_COUNTERS
        if self.enable_image_load:
            props.EnableFlags |= EVENT_TRACE_FLAG_IMAGE_LOAD
        props.LoggerNameOffset = struct_size
        ctypes.memmove(
            ctypes.addressof(buffer) + struct_size, name_bytes, len(name_bytes)
        )

        trace_id = ctypes.c_ulonglong()
        ctypes.set_last_error(0)
        rc = self._advapi.StartTraceW(
            ctypes.byref(trace_id), self.session_name, ctypes.byref(props)
        )
        if rc != 0:
            err = ctypes.get_last_error()
            raise REAInterceptionError(
                f"StartTraceW falhou (WinError {err}: "
                f"{ctypes.FormatError(err).strip() or 'sem descrição'})"
            )
        return int(trace_id.value)

    def _enable_trace(self, trace_id: int) -> None:
        """Liga os providers de kernel e (opcionalmente) a auditoria de API."""
        guid = GUID.parse(SYSTEM_TRACE_CONTROL_GUID)
        ctypes.set_last_error(0)
        rc = self._advapi.EnableTraceEx2(
            trace_id, 0, 0, 0, 0, 0, ctypes.byref(guid), 0
        )
        if rc != 0:
            err = ctypes.get_last_error()
            raise REAInterceptionError(
                f"EnableTraceEx2 falhou (WinError {err}: "
                f"{ctypes.FormatError(err).strip() or 'sem descrição'})"
            )

        if self.enable_api_audit:
            audit_guid = GUID.parse(KERNEL_AUDIT_API_CALLS_GUID)
            ctypes.set_last_error(0)
            rc = self._advapi.EnableTraceEx2(
                trace_id, 0, 0, 0, 0, 0, ctypes.byref(audit_guid), 0
            )
            if rc != 0:
                err = ctypes.get_last_error()
                raise REAInterceptionError(
                    f"EnableTraceEx2 (Kernel-Audit-API-Calls) falhou "
                    f"(WinError {err}) — habilite a política de auditoria"
                )

    def _require_environment(self) -> None:
        req = etw_requirements()
        if not req["platform_is_windows"]:
            raise REAInterceptionError(
                f"ETW requer Windows (plataforma: {req['platform']})"
            )
        if not req["is_admin"]:
            raise REAInterceptionError(
                "ETW requer privilégio administrativo (SeSystemProfilePrivilege)"
            )

    # --------------------------------------------------------
    # Coleta via ProcessTrace
    # --------------------------------------------------------
    def collect(self, duration_ms: int = 200) -> EtwCollection:
        """Coleta eventos reais do kernel por `duration_ms`.

        O laço ProcessTrace roda em thread dedicada; a sessão é encerrada
        por ControlTrace ao fim do tempo — eventos em buffer são drenados.
        """
        if not self._opened:
            raise REAInterceptionError("sessão ETW não aberta — use open_session()")

        collection = EtwCollection()
        callback = self._make_callback(collection)
        started = time.perf_counter()

        trace_handle = self._advapi.OpenTraceW(
            self._trace_id,
            callback,
            None,
            None,
            None,
            1024,   # EventBufferSize
            1,      # MinBuffers
            8,      # MaxBuffers
        )
        if not trace_handle:
            raise REAInterceptionError("OpenTraceW não retornou handle")

        stop_flag = threading.Event()
        handle_array = (ctypes.c_ulonglong * 1)(trace_handle)

        def worker() -> None:
            # blocks até ControlTrace encerrar a sessão
            self._advapi.ProcessTrace(
                handle_array, 1, None, None
            )

        thread = threading.Thread(target=worker, name="etw-process-trace", daemon=True)
        thread.start()

        deadline = started + duration_ms / 1000.0
        while time.perf_counter() < deadline:
            time.sleep(0.01)

        stop_flag.set()
        try:
            self._advapi.ControlTraceW(
                self._trace_id, None, None, EVENT_TRACE_CONTROL_STOP
            )
        except Exception:  # pragma: no cover
            logger.debug("ControlTrace falhou ao drenar", exc_info=True)
        thread.join(timeout=2.0)
        try:
            self._advapi.CloseTrace(trace_handle)
        except Exception:  # pragma: no cover
            pass

        collection.duration_ms = (time.perf_counter() - started) * 1000
        return collection

    def _make_callback(self, collection: EtwCollection) -> Any:
        """Cria o callback EVENT_RECORD → KernelEvent."""

        @ctypes.WINFUNCTYPE(
            ctypes.c_ulong, ctypes.POINTER(EVENT_RECORD)
        )
        def on_event(record_ptr: Any) -> int:
            try:
                record = record_ptr.contents
                data = record.EventData
                length = int(record.UserDataLength)
                if not data or length <= 0:
                    return 0
                payload = ctypes.string_at(data, length)
                if len(payload) < EXPECTED_TRACE_HEADER_SIZE:
                    return 0

                header_type = int.from_bytes(payload[2:4], "little")
                event = KernelEvent(
                    kind=self._classify(header_type),
                    pid=int(record.EventHeader.ProcessId),
                    timestamp=int(record.EventHeader.TimeStamp),
                )
                if header_type in (EVENT_TRACE_TYPE_START, EVENT_TRACE_TYPE_DC_START):
                    parsed = parse_process_start(payload)
                    event.pid = int(parsed.get("pid") or event.pid)
                    event.command_line = str(parsed.get("command_line", ""))
                    directory = str(parsed.get("directory", ""))
                    event.image = (
                        image_name_from_path(event.command_line)
                        if event.command_line
                        else image_name_from_path(directory)
                    )
                if self.target_pid is not None and event.pid != self.target_pid:
                    return 0
                collection.events.append(event)
            except REAInterceptionError:
                pass
            except Exception:  # pragma: no cover — callback nunca deve levantar
                logger.debug("erro no callback ETW", exc_info=True)
            return 0

        # Mantém referência viva enquanto ProcessTrace roda
        self._callback_ref: Any = on_event
        return on_event

    @staticmethod
    def _classify(header_type: int) -> str:
        if header_type in (EVENT_TRACE_TYPE_START, EVENT_TRACE_TYPE_DC_START):
            return "process_start"
        if header_type == EVENT_TRACE_TYPE_END:
            return "process_end"
        if header_type == EVENT_TRACE_TYPE_IMAGE_LOAD:
            return "image_load"
        return f"type_{header_type}"


# ------------------------------------------------------------
# API de alto nível
# ------------------------------------------------------------
def capture_kernel_events(
    target_pid: Optional[int] = None,
    duration_ms: int = 200,
    enable_api_audit: bool = False,
) -> EtwCollection:
    """Captura eventos reais de kernel do Windows via ETW.

    Raises:
        REAInterceptionError: sem Windows, sem admin ou sem ETW funcional —
            sempre com o WinError/motivo real.
    """
    consumer = EtwProcessConsumer(
        target_pid=target_pid, enable_api_audit=enable_api_audit
    )
    consumer.open_session()
    try:
        return consumer.collect(duration_ms=duration_ms)
    finally:
        consumer.close_session()


def capture_syscall_names(
    target_pid: Optional[int] = None, duration_ms: int = 200
) -> list[str]:
    """Nomes REAIS de imagens/APIs observados no período (via ETW).

    Quando indisponível, levanta `REAInterceptionError` — a camada
    chamadora (hardware_sensor) decide o fallback para contadores.
    """
    collection = capture_kernel_events(target_pid, duration_ms)
    names = sorted(set(collection.image_names))
    if not names:
        raise REAInterceptionError(
            "ETW ativo mas nenhum evento capturado — "
            "verifique EnableTraceEx2/política de auditoria"
        )
    return names


def enable_api_audit_policy(category: str = "System") -> bool:
    """Habilita a política de auditoria para nomes reais de API NT.

    Windows-only, requer admin. Retorna o código de saída do auditpol.
    """
    if not IS_WINDOWS:
        return False
    auditpol = shutil_which("auditpol")
    if auditpol is None:
        logger.warning("auditpol.exe não encontrado")
        return False
    try:
        result = subprocess.run(  # noqa: S603 — resolvido via shutil.which
            [auditpol, "/set", "/category", f":{category}:SUCCESS"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("auditpol falhou: %s", exc)
        return False
    return result.returncode == 0


def shutil_which(name: str) -> Optional[str]:
    """Wrapper de shutil.which (mantém o módulo testável)."""
    import shutil

    return shutil.which(name)


def etw_struct_sizes() -> dict[str, int]:
    """Tamanhos reais das estruturas (verificados contra a documentação)."""
    return {
        "GUID": ctypes.sizeof(GUID),
        "EVENT_TRACE_HEADER": ctypes.sizeof(EVENT_TRACE_HEADER),
        "EVENT_HEADER": ctypes.sizeof(EVENT_HEADER),
        "EVENT_RECORD": ctypes.sizeof(EVENT_RECORD),
    }


__all__ = [
    "EtwProcessConsumer",
    "EtwCollection",
    "KernelEvent",
    "capture_kernel_events",
    "capture_syscall_names",
    "enable_api_audit_policy",
    "etw_requirements",
    "etw_struct_sizes",
    "parse_process_start",
    "read_counted_string",
    "image_name_from_path",
    "GUID",
    "EVENT_RECORD",
    "EVENT_HEADER",
    "EVENT_TRACE_HEADER",
]