"""ebpf_consumer.py — eBPF no Linux para syscalls de baixo nível.

Contagem real de syscalls por número via tracepoint `sys_enter`, com saída
em **mapa BPF** (lido por `bpftool map dump`) — robusto e sem parsing de
ring buffer binário.

Fluxo:
    clang -O2 -target bpf -c syscall_counter.bpf.c -o .o   (compila)
    bpftool prog load ... /sys/fs/bpf/mutacore_syscalls    (carrega)
    bpftool prog attach ... tracepoint sys_enter           (anexa)
    bpftool map update ... target_pid <PID>                (define alvo)
    bpftool map dump   ... counts                         (lê contadores)
    → números resolvidos para nomes reais

Limites honestos:
    - Exige Linux + root + clang (com backend BPF) + bpftool + bpffs.
    - Sem qualquer pré-requisito, levanta `REAInterceptionError` com o que
      falta — nunca devolve contagens simuladas.
    - O ambiente de desenvolvimento deste projeto é Windows: o caminho real
      é exercitado no CI (ubuntu-latest com sudo); localmente validamos
      parsing, resolução de nomes e degradação honesta.
"""

from __future__ import annotations

import ctypes
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from rea_interceptor import REAInterceptionError

logger = logging.getLogger(__name__)

IS_LINUX = sys.platform.startswith("linux")
BPF_SOURCE = Path(__file__).resolve().parent / "ebpf" / "syscall_counter.bpf.c"
BPF_OBJECT = Path(__file__).resolve().parent / "ebpf" / "syscall_counter.bpf.o"
BPFFS_PIN = Path("/sys/fs/bpf/mutacore_syscalls")


# ------------------------------------------------------------
# Capacidades
# ------------------------------------------------------------
@dataclass(frozen=True)
class EbpfRequirements:
    """Pré-requisitos reais para eBPF nesta máquina."""

    is_linux: bool
    is_root: bool
    clang: Optional[str]
    bpftool: Optional[str]
    tracefs: bool
    bpffs: bool

    @property
    def missing(self) -> list[str]:
        gaps: list[str] = []
        if not self.is_linux:
            gaps.append("kernel Linux (eBPF é específico de Linux)")
        if not self.is_root:
            gaps.append("root (carregar programas BPF exige privilégio)")
        if self.clang is None:
            gaps.append("clang com backend BPF")
        if self.bpftool is None:
            gaps.append("bpftool")
        if self.is_linux and not self.tracefs:
            gaps.append("tracefs montado em /sys/kernel/tracing")
        if self.is_linux and not self.bpffs:
            gaps.append("bpffs montado em /sys/fs/bpf")
        return gaps

    @property
    def ok(self) -> bool:
        return not self.missing

    def as_dict(self) -> dict[str, Any]:
        return {
            "is_linux": self.is_linux,
            "is_root": self.is_root,
            "clang": self.clang,
            "bpftool": self.bpftool,
            "tracefs": self.tracefs,
            "bpffs": self.bpffs,
            "ok": self.ok,
            "missing": self.missing,
        }


def probe_ebpf() -> EbpfRequirements:
    """Sonda os pré-requisitos reais de eBPF."""
    clang = shutil.which("clang")
    if clang and not _clang_has_bpf_target(clang):
        clang = None
    return EbpfRequirements(
        is_linux=IS_LINUX,
        is_root=hasattr(os, "geteuid") and os.geteuid() == 0,
        clang=clang,
        bpftool=shutil.which("bpftool"),
        tracefs=IS_LINUX and Path("/sys/kernel/tracing").exists(),
        bpffs=Path("/sys/fs/bpf").exists(),
    )


def _clang_has_bpf_target(clang: str) -> bool:
    """Verifica se o clang consegue compilar para BPF."""
    try:
        result = subprocess.run(  # noqa: S603 — caminho resolvido por shutil.which
            [clang, "-print-targets"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "bpf" in result.stdout.lower()


def _require_ebpf(action: str) -> None:
    requirements = probe_ebpf()
    if not requirements.ok:
        raise REAInterceptionError(
            f"eBPF indisponível para {action} — faltando: "
            f"{'; '.join(requirements.missing)}"
        )


# ------------------------------------------------------------
# Compilação
# ------------------------------------------------------------
def compile_bpf_object(
    source: Path = BPF_SOURCE,
    output: Path = BPF_OBJECT,
    force: bool = False,
) -> Path:
    """Compila o programa BPF com clang (retorna o caminho do objeto).

    Raises:
        REAInterceptionError: sem clang/BPF target ou erro de compilação.
    """
    requirements = probe_ebpf()
    if requirements.clang is None:
        raise REAInterceptionError("clang com backend BPF não disponível")

    if not source.is_file():
        raise REAInterceptionError(f"fonte BPF ausente: {source}")

    if output.exists() and not force and output.stat().st_mtime > source.stat().st_mtime:
        return output  # cache válido

    command = [
        requirements.clang,
        "-O2",
        "-target",
        "bpf",
        "-c",
        str(source),
        "-o",
        str(output),
    ]
    try:
        result = subprocess.run(  # noqa: S603 — clang resolvido por shutil.which
            command, capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise REAInterceptionError(f"clang falhou: {exc}") from exc

    if result.returncode != 0 or not output.is_file():
        raise REAInterceptionError(
            f"compilação BPF falhou: {(result.stderr or result.stdout).strip()[:300]}"
        )
    return output


# ------------------------------------------------------------
# Nomes de syscall (x86_64)
# ------------------------------------------------------------
def load_syscall_table() -> dict[int, str]:
    """Resolve a tabela syscall do x86_64.

    Preferência: `/usr/include/x86_64-linux-gnu/asm/unistd_64.h` (fonte real
    do sistema). Fallback: tabela embutida com os syscalls mais comuns —
    rotulada como parcial, nunca como completa.
    """
    for candidate in (
        Path("/usr/include/x86_64-linux-gnu/asm/unistd_64.h"),
        Path("/usr/include/asm/unistd_64.h"),
        Path("/usr/include/x86_64-linux-gnu/asm/unistd.h"),
    ):
        if candidate.is_file():
            table = _parse_unistd_header(candidate)
            if table:
                return table
    return dict(FALLBACK_SYSCALL_TABLE)


def _parse_unistd_header(path: Path) -> dict[int, str]:
    """Extrai '#define __NR_<name> <n>' do header do kernel."""
    pattern = re.compile(r"#define\s+__NR_(\w+)\s+(\d+)")
    table: dict[int, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    for name, number in pattern.findall(text):
        table[int(number)] = name
    return table


def _is_admin() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def build_bpf_object(
    source: Path = BPF_SOURCE,
    output: Path = BPF_OBJECT,
    force: bool = False,
) -> Path:
    """Compila e valida o objeto BPF (alias explícito de `compile_bpf_object`)."""
    return compile_bpf_object(source=source, output=output, force=force)


# Fallback parcial (x86_64) — usado apenas se o header do kernel não existir.
FALLBACK_SYSCALL_TABLE: dict[int, str] = {
    0: "read", 1: "write", 2: "open", 3: "close", 4: "stat", 5: "fstat",
    6: "lstat", 7: "poll", 8: "lseek", 9: "mmap", 10: "mprotect",
    11: "munmap", 12: "brk", 13: "rt_sigaction", 14: "rt_sigprocmask",
    16: "ioctl", 17: "pread64", 18: "pwrite64", 19: "readv", 20: "writev",
    21: "access", 22: "pipe", 23: "select", 24: "sched_yield", 25: "mremap",
    26: "msync", 27: "mincore", 28: "madvise", 32: "dup", 33: "dup2",
    39: "getpid", 41: "socket", 42: "connect", 43: "accept", 44: "sendto",
    45: "recvfrom", 46: "sendmsg", 47: "recvmsg", 48: "shutdown",
    49: "bind", 50: "listen", 51: "getsockname", 52: "getpeername",
    56: "clone", 57: "fork", 58: "vfork", 59: "execve", 60: "exit",
    61: "wait4", 62: "kill", 63: "uname", 72: "fcntl", 78: "getdents",
    79: "getcwd", 80: "chdir", 83: "mkdir", 84: "rmdir", 87: "unlink",
    89: "readlink", 96: "gettimeofday", 97: "getrlimit", 102: "getuid",
    104: "getgid", 107: "geteuid", 108: "getegid", 110: "getppid",
    158: "arch_prctl", 186: "gettid", 202: "futex", 218: "set_tid_address",
    228: "clock_gettime", 231: "exit_group", 257: "openat", 262: "newfstatat",
    263: "unlinkat", 267: "readlinkat", 269: "faccessat", 273: "set_robust_list",
    281: "epoll_create1", 282: "epoll_ctl", 283: "epoll_pwait", 285: "fallocate",
    288: "accept4", 290: "eventfd2", 291: "epoll_create", 292: "dup3",
    293: "pipe2", 302: "prlimit64", 318: "getrandom", 332: "statx",
    425: "io_uring_setup", 426: "io_uring_enter",
}


# ------------------------------------------------------------
# Parsing de `bpftool map dump`
# ------------------------------------------------------------
@dataclass
class SyscallCount:
    """Contagem real de um syscall para um PID."""

    nr: int
    name: str
    pid: int
    count: int

    def as_dict(self) -> dict[str, Any]:
        return {"nr": self.nr, "name": self.name, "pid": self.pid, "count": self.count}


# Chave composta no formato do bpftool:
# key: 12 00 00 00 00 00 00 00  <pid> 00 00 00 00 00 00 00 00  <nr> ...
_KEY_PATTERN = re.compile(r"key:\s+([0-9a-fA-F ]+)")
_VALUE_COUNT_PATTERN = re.compile(r"value:\s+([0-9a-fA-F ]+)")


def parse_map_dump(output: str, table: Optional[dict[int, str]] = None) -> list[SyscallCount]:
    """Converte a saída de `bpftool map dump counts` em contagens nomeadas.

    Formato típico do bpftool (x86_64 little-endian):
        key: 09 00 00 00 00 00 00 00 3E 00 00 00 00 00 00 00 09 00 00 00
             └─ nr (4B) ─┘└──────── pid (8B) ─────────┘
        value: 05 00 00 00 00 00 00 00 09 00 00 00 00 00 00 00
               └──── count (8B) ────┘└──────── nr (8B) ─────────┘
    """
    names = table if table is not None else load_syscall_table()
    counts: list[SyscallCount] = []

    current_key: Optional[bytes] = None
    for line in output.splitlines():
        key_match = _KEY_PATTERN.search(line)
        if key_match:
            current_key = _hex_bytes(key_match.group(1))
            continue
        value_match = _VALUE_COUNT_PATTERN.search(line)
        if value_match and current_key:
            raw = _hex_bytes(value_match.group(1))
            if len(raw) >= 12:
                count = int.from_bytes(raw[0:8], "little")
                nr = int.from_bytes(raw[8:12], "little")
                # key = (pid << 32) | nr → pid ocupa os bytes [4..8)
                pid = 0
                if len(current_key) >= 8:
                    pid = int.from_bytes(current_key[4:8], "little")
                counts.append(
                    SyscallCount(
                        nr=nr,
                        name=names.get(nr, f"syscall_{nr}"),
                        pid=pid,
                        count=count,
                    )
                )
            current_key = None
    return counts


def _hex_bytes(text: str) -> bytes:
    """Converte '0a 1b 2c' (com separadores) em bytes."""
    cleaned = re.sub(r"[^0-9a-fA-F]", "", text)
    if len(cleaned) % 2:
        cleaned = cleaned[:-1]
    return bytes.fromhex(cleaned)


# ------------------------------------------------------------
# Ciclo de vida do programa
# ------------------------------------------------------------
class EbpfSyscallCounter:
    """Carrega, anexa e lê contadores de syscall via eBPF."""

    def __init__(
        self,
        *,
        target_pid: Optional[int] = None,
        pin: Path = BPFFS_PIN,
    ) -> None:
        self.target_pid = target_pid
        self.pin = Path(pin)
        self._prog_id: Optional[str] = None
        self._attached = False

    # --------------------------------------------------------
    # Compilar / carregar / anexar
    # --------------------------------------------------------
    def build(self, force: bool = False) -> Path:
        """Compila o objeto BPF."""
        return compile_bpf_object(force=force)

    def load(self, object_path: Optional[Path] = None) -> str:
        """Carrega o programa no bpffs e devolve o id."""
        _require_ebpf("carregar o programa BPF")
        obj = object_path or compile_bpf_object()
        if not obj.is_file():
            raise REAInterceptionError(f"objeto BPF ausente: {obj}")

        self.pin.parent.mkdir(parents=True, exist_ok=True)
        self._cleanup_pin()

        bpftool = shutil.which("bpftool")
        assert bpftool is not None  # garantido por _require_ebpf
        try:
            result = subprocess.run(  # noqa: S603 — bpftool resolvido por which
                [bpftool, "prog", "load", str(obj), str(self.pin)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise REAInterceptionError(f"bpftool prog load falhou: {exc}") from exc

        if result.returncode != 0:
            raise REAInterceptionError(
                f"bpftool prog load falhou (rc={result.returncode}): "
                f"{(result.stderr or result.stdout).strip()[:300]}"
            )
        self._prog_id = self._read_prog_id()
        return self._prog_id or ""

    def attach(self) -> None:
        """Anexa ao tracepoint sys_enter."""
        _require_ebpf("anexar o tracepoint")
        if self._prog_id is None:
            raise REAInterceptionError("programa não carregado — use load()")

        bpftool = shutil.which("bpftool")
        assert bpftool is not None
        try:
            result = subprocess.run(  # noqa: S603 — bpftool resolvido por which
                [
                    bpftool,
                    "prog",
                    "attach",
                    str(self.pin),
                    str(self._prog_id),
                    "tracepoint",
                    "sys_enter",
                    "sys_enter_format",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise REAInterceptionError(f"bpftool prog attach falhou: {exc}") from exc

        if result.returncode != 0:
            raise REAInterceptionError(
                f"bpftool prog attach falhou (rc={result.returncode}): "
                f"{(result.stderr or result.stdout).strip()[:300]}"
            )
        self._attached = True
        self._set_target_pid()

    def detach(self) -> None:
        """Desanexa o programa."""
        if self._prog_id:
            bpftool = shutil.which("bpftool")
            if bpftool:
                try:
                    subprocess.run(  # noqa: S603
                        [bpftool, "prog", "detach", str(self.pin), "tracepoint", "sys_enter"],
                        capture_output=True,
                        timeout=15,
                        check=False,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
        self._attached = False
        self._cleanup_pin()

    # --------------------------------------------------------
    # Leitura
    # --------------------------------------------------------
    def _read_prog_id(self) -> Optional[str]:
        bpftool = shutil.which("bpftool")
        if not bpftool:
            return None
        try:
            result = subprocess.run(  # noqa: S603
                [bpftool, "prog", "show", str(self.pin)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        match = re.search(r"^(\d+):", result.stdout, re.MULTILINE)
        return match.group(1) if match else None

    def _set_target_pid(self) -> None:
        """Define o PID alvo no mapa (0 = observar todos)."""
        bpftool = shutil.which("bpftool")
        if not bpftool:
            return
        map_path = self.pin / "maps" / "target_pid"
        value = (ctypes.c_uint64(self.target_pid or 0)).value.to_bytes(8, "little")
        try:
            subprocess.run(  # noqa: S603
                [
                    bpftool,
                    "map",
                    "update",
                    str(map_path),
                    "key",
                    "00 00 00 00 00 00 00 00",
                    "value",
                    value.hex(" "),
                    "64",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.debug("falha ao definir target_pid: %s", exc)

    def read_counts(self) -> list[SyscallCount]:
        """Lê as contagens reais do mapa `counts`."""
        bpftool = shutil.which("bpftool")
        if not bpftool:
            raise REAInterceptionError("bpftool indisponível")
        map_path = self.pin / "maps" / "counts"
        try:
            result = subprocess.run(  # noqa: S603
                [bpftool, "map", "dump", str(map_path)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise REAInterceptionError(f"leitura do mapa falhou: {exc}") from exc

        if result.returncode != 0:
            raise REAInterceptionError(
                f"bpftool map dump falhou (rc={result.returncode}): "
                f"{(result.stderr or result.stdout).strip()[:300]}"
            )
        return parse_map_dump(result.stdout)

    def sample(self, duration_ms: int = 300) -> list[SyscallCount]:
        """Espera a janela e lê as contagens acumuladas."""
        time.sleep(max(0, duration_ms) / 1000.0)
        return self.read_counts()

    # --------------------------------------------------------
    # Limpeza
    # --------------------------------------------------------
    def _cleanup_pin(self) -> None:
        try:
            if self.pin.is_dir():
                for child in sorted(self.pin.rglob("*"), reverse=True):
                    child.rmdir() if child.is_dir() else child.unlink(missing_ok=True)
                self.pin.rmdir()
        except OSError:
            pass

    def __enter__(self) -> "EbpfSyscallCounter":
        self.load()
        self.attach()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.detach()


# ------------------------------------------------------------
# API de alto nível
# ------------------------------------------------------------
def capture_syscall_counts(
    target_pid: Optional[int] = None,
    duration_ms: int = 300,
) -> list[SyscallCount]:
    """Contagem real de syscalls de um processo via eBPF (Linux + root).

    Quando `target_pid` é None, o próprio processo do interpretador é usado
    como alvo — garantindo eventos mesmo em um sistema ocioso.

    Raises:
        REAInterceptionError: sem Linux/root/clang/bpftool/bpffs — com a
            lista exata do que falta.
    """
    _require_ebpf("capturar syscalls")
    pid = target_pid or os.getpid()
    counter = EbpfSyscallCounter(target_pid=pid)
    try:
        counter.load()
        counter.attach()
        counts = counter.sample(duration_ms=duration_ms)
    finally:
        counter.detach()
    return counts


def ebpf_environment() -> dict[str, Any]:
    """Relatório honesto do suporte a eBPF nesta máquina."""
    requirements = probe_ebpf()
    data = requirements.as_dict()
    data["platform"] = platform.system()
    data["bpf_source_present"] = BPF_SOURCE.is_file()
    return data


__all__ = [
    "EbpfSyscallCounter",
    "EbpfRequirements",
    "SyscallCount",
    "probe_ebpf",
    "compile_bpf_object",
    "build_bpf_object",
    "capture_syscall_counts",
    "parse_map_dump",
    "load_syscall_table",
    "ebpf_environment",
    "FALLBACK_SYSCALL_TABLE",
]