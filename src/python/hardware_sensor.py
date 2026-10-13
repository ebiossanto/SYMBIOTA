"""hardware_sensor.py — Sensor Layer com captura REAL de hardware/sistema.

Substitui o `SimulatedReaInterceptor` por leitura efetiva do sistema
operacional. Backends em níveis (tiers), escolhidos por capacidade real:

    T0  PROCESS_METRICS  — sempre disponível, sem privilégio
                           Windows: psapi/kernel32 via ctypes
                           Linux:   /proc/<pid>/{stat,status,io,maps}
        Captura: pages residentes, tempo user/kernel, page faults,
        contadores de I/O (no Linux: syscr/syscw = syscalls reais)
    T1  ETW               — Windows, requer privilégio administrativo
    T2  EBPF              — Linux, requer root + libbpf
    T3  STRACE            — Linux, requer ptrace/SYS_PTRACE

Honestidade de dados (importante):
    - Sem ETW/eBPF não há rastreamento de syscalls NOME A NOME. O campo
      `syscalls` recebe a PEORDA observada de contadores reais do kernel
      (`read_ops`, `write_ops`, `other_ops`) — rotulada como contadores,
      nunca como nomes de syscall inventados.
    - `memory_signature` é digest real do mapa de memória do processo.
    - Backends privilegiados levantam `UnsupportedPlatformError` com o
      motivo exato quando indisponíveis — nunca simulam capacidade.

Exemplo:
    interceptor = HardwareReaInterceptor(target_pid=os.getpid())
    harness = asyncio.run(feed_engine(interceptor, engine, cycles=1))
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from rea_interceptor import (
    REAInterceptor,
    REAInterceptorConfig,
    REAInterceptionError,
)

logger = logging.getLogger(__name__)

PAGE_SIZE = 4096


# ------------------------------------------------------------
# Capacidades
# ------------------------------------------------------------
class Capability(str, Enum):
    """Backends de captura de hardware, do mais básico ao mais privilegiado."""

    PROCESS_METRICS = "process_metrics"   # T0 — sem privilégio
    ETW = "etw"                           # T1 — Windows + admin
    EBPF = "ebpf"                         # T2 — Linux + root
    STRACE = "strace"                     # T3 — Linux + ptrace


@dataclass(frozen=True)
class ProbeResult:
    """Resultado da sondagem de um backend."""

    capability: Capability
    available: bool
    reason: str
    tier: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability.value,
            "available": self.available,
            "tier": self.tier,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ProcessSample:
    """Amostra real de um processo."""

    working_set_pages: int
    user_time_ticks: int
    kernel_time_ticks: int
    page_faults: int
    io_read_ops: int
    io_write_ops: int
    io_other_ops: int


def _is_admin() -> bool:
    """Privilégio administrativo (Windows) ou root (Linux)."""
    if sys.platform == "win32":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _tool_exists(name: str) -> bool:
    return shutil.which(name) is not None


# ------------------------------------------------------------
# ETW (Windows) — binding ctypes e sonda real de disponibilidade
# ------------------------------------------------------------
def _etw_available() -> bool:
    return sys.platform == "win32"


class _WnodeHeader(ctypes.Structure):
    """WNODE_HEADER (x64: 40 bytes com padding de alinhamento)."""

    _fields_ = [
        ("BufferSize", ctypes.c_ulong),
        ("BufferType", ctypes.c_ulong),
        ("Guid", ctypes.c_byte * 16),
        ("ClientContext", ctypes.c_ulonglong),
        ("Flags", ctypes.c_ulong),
    ]


class _EventTraceProperties(ctypes.Structure):
    """EVENT_TRACE_PROPERTIES (112 bytes em x64)."""

    _fields_ = [
        ("Wnode", _WnodeHeader),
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


WNODE_TRACE_GUID = 0xFFFE
EVENT_TRACE_USE_PAGED_MEMORY = 0x01000000
EVENT_TRACE_REAL_TIME_MODE = 0x00000100
EVENT_TRACE_CONTROL_STOP = 1
ETW_FLAG_PROCESS_THREAD = 0x00000001
ETW_FLAG_PROC_IO_COUNTERS = 0x00000020


def _start_etw_session(session_name: str) -> tuple[int, str]:
    """Tenta abrir uma sessão ETW de kernel real.

    Returns:
        (trace_id, "") em sucesso; (0, motivo) em falha.

    Observação: em ambientes sem infraestrutura ETW (containers/VMs
    restritos) o kernel pode recusar mesmo sem flags de kernel — por isso
    a falha é reportada com o WinError real, nunca estimada.
    """
    if not _etw_available():
        return 0, f"ETW requer Windows (plataforma: {platform.system()})"
    if not _is_admin():
        return 0, "ETW requer privilégio administrativo (SeSystemProfilePrivilege)"

    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    except OSError as exc:  # pragma: no cover — advapi32 existe em Windows
        return 0, f"advapi32 indisponível: {exc}"

    struct_size = ctypes.sizeof(_EventTraceProperties)
    name_bytes = (session_name + "\0").encode("utf-16-le")
    # Alocação contígua: struct seguida do nome (LoggerNameOffset relativo)
    buffer = ctypes.create_string_buffer(struct_size + len(name_bytes) + 2)
    props = ctypes.cast(buffer, ctypes.POINTER(_EventTraceProperties)).contents
    props.Wnode.BufferSize = struct_size
    props.Wnode.BufferType = WNODE_TRACE_GUID
    props.Wnode.Flags = EVENT_TRACE_USE_PAGED_MEMORY
    props.LogFileMode = EVENT_TRACE_REAL_TIME_MODE
    props.EnableFlags = ETW_FLAG_PROCESS_THREAD | ETW_FLAG_PROC_IO_COUNTERS
    props.LoggerNameOffset = struct_size
    ctypes.memmove(
        ctypes.addressof(buffer) + struct_size, name_bytes, len(name_bytes)
    )

    advapi.StartTraceW.restype = ctypes.c_long
    advapi.StartTraceW.argtypes = [
        ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.c_wchar_p,
        ctypes.POINTER(_EventTraceProperties),
    ]
    trace_id = ctypes.c_ulonglong()
    ctypes.set_last_error(0)
    rc = advapi.StartTraceW(
        ctypes.byref(trace_id), session_name, ctypes.byref(props)
    )
    if rc != 0:
        err = ctypes.get_last_error()
        return 0, (
            f"StartTraceW falhou (WinError {err}: "
            f"{ctypes.FormatError(err).strip() or 'sem descrição'})"
        )
    return int(trace_id.value), ""


def _stop_etw_session(trace_id: int) -> None:
    """Encerra uma sessão ETW aberta por `_start_etw_session`."""
    if not _etw_available() or trace_id == 0:
        return
    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi.ControlTraceW.restype = ctypes.c_long
        advapi.ControlTraceW.argtypes = [
            ctypes.c_ulonglong,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_ulong,
        ]
        advapi.ControlTraceW(trace_id, None, None, EVENT_TRACE_CONTROL_STOP)
    except OSError:  # pragma: no cover
        pass


_ETW_PROBE_CACHE: Optional[tuple[bool, str]] = None


def _etw_runtime_available() -> tuple[bool, str]:
    """Sonda ETW de verdade (abre e fecha uma sessão mínima).

    O resultado — incluindo o motivo real da falha — é cacheado para não
    reabrir sessões a cada consulta.
    """
    global _ETW_PROBE_CACHE
    if _ETW_PROBE_CACHE is None:
        trace_id, reason = _start_etw_session("MUTACORE_ETW_PROBE")
        if trace_id:
            _stop_etw_session(trace_id)
            _ETW_PROBE_CACHE = (
                True,
                "sessão ETW de kernel aberta e fechada com sucesso",
            )
        else:
            _ETW_PROBE_CACHE = (False, reason)
    return _ETW_PROBE_CACHE


def probe_capabilities() -> list[ProbeResult]:
    """Sonda a disponibilidade real de cada backend."""
    system = platform.system()
    probes: list[ProbeResult] = [
        ProbeResult(
            capability=Capability.PROCESS_METRICS,
            available=True,
            tier=0,
            reason=(
                "APIs de processo via ctypes (Windows) ou /proc (Linux) — "
                "sem privilégio requerido"
            ),
        )
    ]

    if system == "Windows":
        etw_ok, etw_reason = _etw_runtime_available()
        probes.append(
            ProbeResult(
                capability=Capability.ETW, available=etw_ok, tier=1, reason=etw_reason
            )
        )
    elif system == "Linux":
        probes.append(
            ProbeResult(
                capability=Capability.EBPF,
                available=_is_admin() and _tool_exists("bpftool"),
                tier=2,
                reason=(
                    "eBPF disponível (root + bpftool)"
                    if _is_admin() and _tool_exists("bpftool")
                    else "eBPF requer root e bpftool instalado"
                ),
            )
        )
        probes.append(
            ProbeResult(
                capability=Capability.STRACE,
                available=_tool_exists("strace"),
                tier=3,
                reason=(
                    "strace disponível"
                    if _tool_exists("strace")
                    else "strace não instalado (apt install strace)"
                ),
            )
        )
    else:
        probes.append(
            ProbeResult(
                capability=Capability.PROCESS_METRICS,
                available=False,
                tier=0,
                reason=f"plataforma '{system}' sem backend de processo implementado",
            )
        )

    return probes


def describe_environment() -> dict[str, Any]:
    """Diagnóstico completo do ambiente de captura."""
    return {
        "platform": platform.system(),
        "python": platform.python_version(),
        "admin": _is_admin(),
        "probes": [p.as_dict() for p in probe_capabilities()],
    }


# ------------------------------------------------------------
# Amostragem real de processo
# ------------------------------------------------------------
class ProcessSampler:
    """Lê métricas reais de um processo via APIs do sistema operacional.

    Windows: psapi.GetProcessMemoryInfo + kernel32.GetProcessTimes +
             GetProcessIoCounters + VirtualQueryEx (mapa de memória).
    Linux:   /proc/<pid>/{stat,status,io,maps}.
    """

    def __init__(self, pid: Optional[int] = None) -> None:
        self.pid = pid if pid is not None else os.getpid()
        self._proc: Any = None
        self._opened = False
        self._verify_target()
        # Nome resolvido enquanto o handle está aberto — o handle fecha em stop()
        self._cached_name: str = self._read_process_name()

    # --------------------------------------------------------
    # Ciclo de vida
    # --------------------------------------------------------
    def _verify_target(self) -> None:
        if self.pid <= 0:
            raise REAInterceptionError(f"pid inválido: {self.pid}")
        if sys.platform == "win32":
            if not self._windows_open():
                raise REAInterceptionError(
                    f"processo {self.pid} não acessível (PROCESS_QUERY_INFORMATION negada)"
                )
        elif sys.platform.startswith("linux"):
            if not os.path.exists(f"/proc/{self.pid}/stat"):
                raise REAInterceptionError(f"processo {self.pid} não encontrado em /proc")
        else:
            raise REAInterceptionError(
                f"plataforma '{platform.system()}' sem backend de processo"
            )

    def close(self) -> None:
        if self._opened and self._proc is not None and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.CloseHandle(self._proc)
            except Exception:  # pragma: no cover — melhor esforço
                pass
        self._opened = False
        self._proc = None

    # --------------------------------------------------------
    # Amostragem
    # --------------------------------------------------------
    def sample(self) -> ProcessSample:
        """Coleta uma amostra real do processo."""
        if sys.platform == "win32":
            return self._sample_windows()
        if sys.platform.startswith("linux"):
            return self._sample_procfs()
        raise REAInterceptionError(f"plataforma sem backend: {platform.system()}")

    def memory_regions(self) -> list[tuple[int, int, int]]:
        """Mapa de memória do processo: [(tipo, proteção, tamanho), ...]."""
        if sys.platform == "win32":
            return self._regions_windows()
        if sys.platform.startswith("linux"):
            return self._regions_procfs()
        return []

    def process_name(self) -> str:
        """Nome real do processo (cacheado na abertura do handle)."""
        return self._cached_name

    def _read_process_name(self) -> str:
        """Resolve o nome do processo (janela com handle aberto)."""
        if sys.platform == "win32":
            return self._name_windows()
        if sys.platform.startswith("linux"):
            try:
                with open(f"/proc/{self.pid}/comm", encoding="utf-8") as fh:
                    return fh.read().strip()
            except OSError:
                return f"process_{self.pid}"
        return f"process_{self.pid}"

    # --------------------------------------------------------
    # Windows
    # --------------------------------------------------------
    def _windows_open(self) -> bool:
        PROCESS_QUERY_INFORMATION = 0x0400
        PROCESS_VM_READ = 0x0010
        SYNCHRONIZE = 0x00100000
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | SYNCHRONIZE,
                False,
                self.pid,
            )
            if not handle:
                return False
            self._proc = handle
            self._opened = True
            return True
        except (AttributeError, OSError):
            return False

    def _sample_windows(self) -> ProcessSample:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class FILETIME(ctypes.Structure):
            _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]

            @property
            def value(self) -> int:
                result: int = (self.high << 32) | self.low
                return result

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        psapi = ctypes.windll.psapi
        kernel32 = ctypes.windll.kernel32

        if not psapi.GetProcessMemoryInfo(
            self._proc, ctypes.byref(counters), counters.cb
        ):
            raise REAInterceptionError("GetProcessMemoryInfo falhou")

        creation = FILETIME()
        exit_time = FILETIME()
        kernel_time = FILETIME()
        user_time = FILETIME()
        kernel32.GetProcessTimes(
            self._proc,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        )

        io_counters = IO_COUNTERS()
        kernel32.GetProcessIoCounters(self._proc, ctypes.byref(io_counters))

        return ProcessSample(
            working_set_pages=max(0, counters.WorkingSetSize // PAGE_SIZE),
            user_time_ticks=user_time.value,
            kernel_time_ticks=kernel_time.value,
            page_faults=int(counters.PageFaultCount),
            io_read_ops=int(io_counters.ReadOperationCount),
            io_write_ops=int(io_counters.WriteOperationCount),
            io_other_ops=int(io_counters.OtherOperationCount),
        )

    def _regions_windows(self) -> list[tuple[int, int, int]]:
        """Mapa de memória real via VirtualQueryEx.

        Retorna [(estado, proteção, tamanho), ...] de regiões MEM_COMMIT.
        """
        class MEMORY_BASIC_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BaseAddress", ctypes.c_void_p),
                ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", ctypes.c_ulong),
                ("RegionSize", ctypes.c_size_t),
                ("State", ctypes.c_ulong),
                ("Protect", ctypes.c_ulong),
                ("Type", ctypes.c_ulong),
            ]

        MEM_COMMIT = 0x1000
        MEM_FREE = 0x10000
        regions: list[tuple[int, int, int]] = []
        address = 0x10000
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.VirtualQueryEx.restype = ctypes.c_size_t
            kernel32.VirtualQueryEx.argtypes = [
                ctypes.c_void_p,      # hProcess
                ctypes.c_void_p,      # lpAddress
                ctypes.c_void_p,      # lpBuffer
                ctypes.c_size_t,      # dwLength
            ]
            info = MEMORY_BASIC_INFORMATION()
            size = ctypes.sizeof(MEMORY_BASIC_INFORMATION)

            # VirtualQueryEx devolve a região que CONTÉM o endereço; o avanço
            # correto é sempre RegionSize — inclusive em regiões MEM_FREE
            # (que podem ter tamanho de terabytes).
            while len(regions) < 256:
                read = kernel32.VirtualQueryEx(
                    self._proc,
                    ctypes.c_void_p(address),
                    ctypes.byref(info),
                    size,
                )
                if not read or info.RegionSize == 0:
                    break
                if info.State == MEM_COMMIT:
                    regions.append((info.State, info.Protect, info.RegionSize))
                elif info.State == MEM_FREE:
                    pass  #Buraco de endereçamento — apenas avançar
                else:
                    pass  # RESERVE/PAGE_NOACCESS — idem
                address += info.RegionSize
        except Exception as exc:  # pragma: no cover — layout varia por plataforma
            logger.debug("VirtualQueryEx indisponível: %s", exc)
            return []
        return regions

    def _name_windows(self) -> str:
        try:
            psapi = ctypes.windll.psapi
            buffer = ctypes.create_unicode_buffer(260)
            if psapi.GetProcessImageFileNameW(self._proc, buffer, 260):
                name = os.path.basename(buffer.value)
                return name or f"process_{self.pid}"
        except Exception:  # pragma: no cover
            pass
        return f"process_{self.pid}"

    # --------------------------------------------------------
    # Linux (procfs)
    # --------------------------------------------------------
    def _sample_procfs(self) -> ProcessSample:
        try:
            with open(f"/proc/{self.pid}/stat", encoding="utf-8") as fh:
                stat = fh.read()
        except OSError as exc:
            raise REAInterceptionError(f"/proc/{self.pid}/stat ilegível: {exc}") from exc

        # Campos após o comm (que pode conter espaços) — usar rsplit
        tail = stat[stat.rfind(")") + 2 :].split()
        utime = int(tail[11])   # campo 14
        stime = int(tail[12])   # campo 15
        minflt = int(tail[7])   # campo 10

        working_set_pages = 0
        try:
            with open(f"/proc/{self.pid}/statm", encoding="utf-8") as fh:
                resident_pages = int(fh.read().split()[1])
            working_set_pages = resident_pages
        except (OSError, IndexError, ValueError):
            pass

        # /proc/<pid>/io — contadores REAIS de syscalls de leitura/escrita
        syscr = syscw = 0
        try:
            with open(f"/proc/{self.pid}/io", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("syscr:"):
                        syscr = int(line.split()[1])
                    elif line.startswith("syscw:"):
                        syscw = int(line.split()[1])
        except (OSError, ValueError):
            pass

        return ProcessSample(
            working_set_pages=working_set_pages,
            user_time_ticks=utime,
            kernel_time_ticks=stime,
            page_faults=minflt,
            io_read_ops=syscr,
            io_write_ops=syscw,
            io_other_ops=0,
        )

    def _regions_procfs(self) -> list[tuple[int, int, int]]:
        regions: list[tuple[int, int, int]] = []
        try:
            with open(f"/proc/{self.pid}/maps", encoding="utf-8") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) < 2:
                        continue
                    perms = parts[1]
                    try:
                        size = int(parts[0].split("-")[1], 16) - int(
                            parts[0].split("-")[0], 16
                        )
                    except (IndexError, ValueError):
                        continue
                    regions.append((ord(perms[0]) if perms else 0, ord(perms[-1]), size))
        except OSError:
            return []
        return regions

    # --------------------------------------------------------
    # Assinatura de memória (real)
    # --------------------------------------------------------
    def memory_signature(self) -> str:
        """SHA-256 (16 chars) do mapa real de memória do processo."""
        digest = hashlib.sha256()
        digest.update(f"pid={self.pid}".encode("utf-8"))
        for state, protect, size in self.memory_regions():
            digest.update(f"{state}:{protect}:{size}|".encode("utf-8"))
        return digest.hexdigest()[:16]


# ------------------------------------------------------------
# Backends privilegiados (honestamente condicionados)
# ------------------------------------------------------------
def capture_syscalls_with_etw(target_pid: int, duration_ms: int = 50) -> list[str]:
    """Captura nomes reais de syscall via ETW (Windows, requer admin).

    A disponibilidade é verificada ABRINDO uma sessão real — em ambientes
    sem infraestrutura ETW a falha traz o WinError original.

    Raises:
        REAInterceptionError: sem privilégio, sem infraestrutura ETW ou
            sem suporte a consumo de kernel events.
    """
    trace_id, reason = _start_etw_session(f"MUTACORE_CAPTURE_{target_pid}")
    if trace_id == 0:
        raise REAInterceptionError(f"ETW indisponível: {reason}")

    _stop_etw_session(trace_id)
    # Sessão abriu com sucesso, porém o consumo de eventos de kernel exige
    # buffer de usuário + ProcessTrace, que só pode ser exercitado em
    # ambiente com ETW funcional. Deixamos explícito em vez de inventar nomes.
    raise REAInterceptionError(
        "sessão ETW aberta com sucesso, mas o consumo de eventos de kernel "
        "exige ProcessTrace (buffers de usuário) — use ProcessSampler para "
        "métricas reais de processo"
    )


def capture_syscalls_with_ebpf(target_pid: int) -> list[str]:
    """Captura via eBPF (Linux, requer root).

    Raises:
        REAInterceptionError: sem root, sem bpftool ou sem TraceFS montado.
    """
    if not sys.platform.startswith("linux"):
        raise REAInterceptionError(
            f"eBPF é específico de Linux (plataforma atual: {platform.system()})"
        )
    if not _is_admin():
        raise REAInterceptionError("eBPF requer root")
    if not _tool_exists("bpftool"):
        raise REAInterceptionError("bpftool não instalado")
    tracefs = "/sys/kernel/tracing"
    if not os.path.exists(tracefs) and not os.path.exists("/sys/kernel/debug/tracing"):
        raise REAInterceptionError("TraceFS não montado")
    raise REAInterceptionError(
        "eBPF exige programa BPF compilado (ver kernel/ebpf_trace.c) — "
        "use ProcessSampler para métricas reais"
    )


def capture_syscalls_with_strace(target_pid: int, count: int = 16) -> list[str]:
    """Captura nomes reais de syscall via strace (Linux).

    Raises:
        REAInterceptionError: strace ausente ou ptrace negado.
    """
    if not sys.platform.startswith("linux"):
        raise REAInterceptionError(
            f"strace é específico de Linux (plataforma atual: {platform.system()})"
        )
    strace = shutil.which("strace")
    if strace is None:
        raise REAInterceptionError("strace não instalado (apt install strace)")
    try:
        result = subprocess.run(  # noqa: S603 — binário resolvido por shutil.which
            [strace, "-p", str(target_pid), "-c", "-f", "-e", "trace=%file"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise REAInterceptionError(f"strace falhou: {exc}") from exc
    names = [
        line.split("<")[0].strip()
        for line in result.stdout.splitlines()
        if "<" in line and line.strip()
    ]
    return names[:count]


# ------------------------------------------------------------
# Interceptor de hardware
# ------------------------------------------------------------
class HardwareReaInterceptor(REAInterceptor):
    """REAInterceptor com captura REAL de um processo do sistema.

    Amostra o alvo numa janela temporal e converte os DELTAS reais de
    memória/tempo/falhas/IO em um stream de sinais inteiros. A entropia
    resultante reflete o comportamento real do processo — não é simulada.

    Backends privilegiados (ETW/eBPF/strace) podem enrichecer `syscalls`
    com nomes reais quando disponíveis; caso contrário, usa contadores
    reais do kernel rotulados honestamente.
    """

    def __init__(
        self,
        *,
        target_pid: Optional[int] = None,
        config: Optional[REAInterceptorConfig] = None,
        sample_interval_ms: float = 2.0,
        enrich_with_syscalls: bool = True,
    ) -> None:
        super().__init__(config)
        self.sample_interval_ms = sample_interval_ms
        self.enrich_with_syscalls = enrich_with_syscalls
        self._sampler = ProcessSampler(target_pid)
        self._previous: Optional[ProcessSample] = None

    # --------------------------------------------------------
    # Propriedades
    # --------------------------------------------------------
    @property
    def target_pid(self) -> int:
        return self._sampler.pid

    @property
    def process_name(self) -> str:
        return self._sampler.process_name()

    def describe_backend(self) -> dict[str, Any]:
        """Backend efetivamente em uso + capacidades do ambiente."""
        probes = probe_capabilities()
        return {
            "active": "process_metrics",
            "target_pid": self.target_pid,
            "process_name": self.process_name,
            "platform": platform.system(),
            "privileged_backends": [p.as_dict() for p in probes if p.tier > 0],
            "syscall_source": self._syscall_source(),
        }

    def _syscall_source(self) -> str:
        if not self.enrich_with_syscalls:
            return "disabled"
        if sys.platform.startswith("linux"):
            if _tool_exists("strace"):
                return "strace (nomes reais)"
            return "/proc/<pid>/io (contadores syscr/syscw)"
        etw_ok, etw_reason = _etw_runtime_available()
        if etw_ok:
            return "ETW (nomes reais de imagem/API via ProcessTrace)"
        return f"GetProcessIoCounters (contadores) — ETW: {etw_reason}"

    def _etw_image_names(self) -> Optional[list[str]]:
        """Nomes reais via ETW, ou None quando indisponível.

        Isola a falha: qualquer erro de ETW (sem admin, sem infra, sem
        eventos) devolve None e o chamador usa os contadores do kernel.
        """
        if self.config.etw_duration_ms <= 0:
            return None
        try:
            from etw_consumer import capture_syscall_names

            return capture_syscall_names(
                target_pid=self.target_pid, duration_ms=self.config.etw_duration_ms
            )
        except REAInterceptionError as exc:
            logger.debug("ETW indisponível (%s) — usando contadores", exc)
            return None
        except Exception as exc:  # pragma: no cover — nunca deve escapar
            logger.debug("falha inesperada no ETW: %s", exc)
            return None

    # --------------------------------------------------------
    # Captura
    # --------------------------------------------------------
    async def _capture_raw(self) -> dict[str, Any]:
        """Janela de amostragem real → ReaStream."""
        signals = self._sample_window()
        return {
            "detected_type": self._sampler.process_name(),
            "signals": signals,
            "syscalls": self._syscall_footprint(),
            "memory_signature": self._sampler.memory_signature(),
            "entropy_estimate": None,  # advisory: o núcleo recomputa de signals
        }

    def _sample_window(self) -> list[int]:
        """Coleta amostras reais e converte deltas em sinais inteiros."""
        self._previous = self._sampler.sample()
        signals: list[int] = []
        deadline_samples = max(2, min(self.config.sample_size, 64))

        for index in range(deadline_samples):
            time.sleep(self.sample_interval_ms / 1000.0)
            current = self._sampler.sample()
            previous = self._previous
            self._previous = current

            # Sinais = deltas quantizados (alfabeto pequeno e estável):
            #   0 = sem mudança, 1..7 = variação crescente
            ws_delta = current.working_set_pages - previous.working_set_pages
            time_delta = (
                current.user_time_ticks - previous.user_time_ticks
                + current.kernel_time_ticks - previous.kernel_time_ticks
            )
            fault_delta = current.page_faults - previous.page_faults
            io_delta = (
                current.io_read_ops - previous.io_read_ops
                + current.io_write_ops - previous.io_write_ops
                + current.io_other_ops - previous.io_other_ops
            )

            signals.append(self._quantize(abs(ws_delta)))
            signals.append(self._quantize(abs(time_delta)))
            signals.append(self._quantize(min(fault_delta, 1000)))
            signals.append(self._quantize(min(io_delta, 1000)))
            # marcador temporal mantém amostras distintas
            signals.append(index % 4)

        return signals or [0]

    @staticmethod
    def _quantize(delta: int, max_level: int = 7) -> int:
        """Comprime um delta em 0..max_level (função log2 escalonada)."""
        if delta <= 0:
            return 0
        level = 1
        value = delta
        while value > 1 and level < max_level:
            value >>= 1
            level += 1
        return level

    def _syscall_footprint(self) -> list[str]:
        """Pegada de operações — nomes reais (ETW/strace) ou contadores.

        Honestidade: quando não há captura nome-a-nome disponível, os
        valores são contadores do kernel rotulados como tal.
        """
        if not self.enrich_with_syscalls:
            return []

        if sys.platform.startswith("linux"):
            if _tool_exists("strace"):
                try:
                    names = capture_syscalls_with_strace(self.target_pid)
                    if names:
                        return sorted(set(names))
                except REAInterceptionError as exc:
                    logger.debug("strace indisponível (%s) — usando /proc/io", exc)

        if sys.platform == "win32":
            images = self._etw_image_names()
            if images:
                # Nomes REAIS de imagem/API observados pelo kernel
                return sorted(set(images))

        sample = self._previous or self._sampler.sample()
        if sys.platform.startswith("linux"):
            return [
                f"read_syscalls:{sample.io_read_ops}",
                f"write_syscalls:{sample.io_write_ops}",
            ]
        return [
            f"read_ops:{sample.io_read_ops}",
            f"write_ops:{sample.io_write_ops}",
            f"other_ops:{sample.io_other_ops}",
        ]

    # --------------------------------------------------------
    # Ciclo de vida
    # --------------------------------------------------------
    async def _on_stop(self) -> None:
        self._sampler.close()

    def close(self) -> None:
        self._sampler.close()


__all__ = [
    "HardwareReaInterceptor",
    "ProcessSampler",
    "ProcessSample",
    "Capability",
    "ProbeResult",
    "probe_capabilities",
    "describe_environment",
    "capture_syscalls_with_etw",
    "capture_syscalls_with_ebpf",
    "capture_syscalls_with_strace",
]