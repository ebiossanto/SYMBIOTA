"""tests/test_ebpf_consumer.py — eBPF para syscalls de baixo nível (Linux).

L1  Parsing de `bpftool map dump` + tabela de syscalls (plataforma-independente)
L2  Detecção de capacidades e degradação honesta
L3  Compilação/ carga/ leitura reais (Linux + root — CI)
"""

import platform
import struct
import sys

import pytest

from ebpf_consumer import (
    BPF_SOURCE,
    FALLBACK_SYSCALL_TABLE,
    EbpfSyscallCounter,
    SyscallCount,
    build_bpf_object,
    capture_syscall_counts,
    compile_bpf_object,
    ebpf_environment,
    load_syscall_table,
    parse_map_dump,
    probe_ebpf,
)
from rea_interceptor import REAInterceptionError

IS_LINUX = sys.platform.startswith("linux")
REQUIREMENTS = probe_ebpf()


def key_bytes(nr: int, pid: int) -> bytes:
    """key = __u64 (pid<<32)|nr → [0..4)=nr, [4..8)=pid."""
    return struct.pack("<II", nr, pid) + b"\x00" * 8


def value_bytes(count: int, nr: int) -> bytes:
    """value = __u64 count + __u32 nr."""
    return struct.pack("<Q", count) + struct.pack("<I", nr) + b"\x00" * 4


def dump_line(nr: int, pid: int, count: int) -> str:
    return (
        "key: " + key_bytes(nr, pid).hex(" ") + "\n"
        + "value: " + value_bytes(count, nr).hex(" ") + "\n"
    )


# ------------------------------------------------------------
# L1 — Parsing (independe de plataforma)
# ------------------------------------------------------------
class TestMapDumpParsing:
    def test_single_entry(self):
        counts = parse_map_dump(dump_line(9, 62, 5))
        assert len(counts) == 1
        entry = counts[0]
        assert entry.nr == 9
        assert entry.pid == 62
        assert entry.count == 5
        assert entry.name == "mmap"

    def test_multiple_entries(self):
        dump = dump_line(0, 100, 12) + dump_line(1, 100, 3) + dump_line(59, 100, 1)
        counts = parse_map_dump(dump)
        assert [c.name for c in counts] == ["read", "write", "execve"]
        assert [c.count for c in counts] == [12, 3, 1]

    def test_pid_layout_correct(self):
        """PID ocupa [4..8) — layout (pid<<32)|nr."""
        counts = parse_map_dump(dump_line(0, 4242, 1))
        assert counts[0].pid == 4242

    def test_unknown_syscall_gets_generated_name(self):
        counts = parse_map_dump(dump_line(99999, 1, 1))
        assert counts[0].name == "syscall_99999"

    def test_empty_output(self):
        assert parse_map_dump("") == []
        assert parse_map_dump("key: ff ff\n") == []

    def test_garbage_lines_ignored(self):
        dump = "random text\n" + dump_line(0, 5, 2) + "more noise\n"
        counts = parse_map_dump(dump)
        assert len(counts) == 1
        assert counts[0].name == "read"

    def test_real_bpftool_shape(self):
        """Formato real do bpftool (com zeros à direita e alinhamentos)."""
        dump = (
            "key: 09 00 00 00 3e 00 00 00 00 00 00 00 00 00 00 00\n"
            "value: 05 00 00 00 00 00 00 00 09 00 00 00 00 00 00 00\n"
        )
        counts = parse_map_dump(dump)
        assert counts[0].as_dict() == {
            "nr": 9,
            "name": "mmap",
            "pid": 62,
            "count": 5,
        }

    def test_large_count(self):
        counts = parse_map_dump(dump_line(0, 1, 1_000_000))
        assert counts[0].count == 1_000_000

    def test_custom_table(self):
        table = {0: "custom_read"}
        counts = parse_map_dump(dump_line(0, 1, 1), table=table)
        assert counts[0].name == "custom_read"


class TestSyscallTable:
    def test_table_loads(self):
        table = load_syscall_table()
        assert len(table) > 20, "tabela deve ter entradas mínimas"
        assert isinstance(next(iter(table)), int)

    def test_common_syscalls_present(self):
        table = load_syscall_table()
        for nr, name in ((0, "read"), (1, "write"), (59, "execve"), (257, "openat")):
            if nr in table:
                assert table[nr] == name

    def test_fallback_table_is_honest(self):
        assert FALLBACK_SYSCALL_TABLE[0] == "read"
        assert FALLBACK_SYSCALL_TABLE[59] == "execve"
        assert len(FALLBACK_SYSCALL_TABLE) > 50


# ------------------------------------------------------------
# L2 — Capacidades e degradação honesta
# ------------------------------------------------------------
class TestCapabilities:
    def test_probe_returns_requirements(self):
        req = probe_ebpf()
        assert req.is_linux == IS_LINUX
        assert isinstance(req.missing, list)
        assert req.ok == (not req.missing)

    def test_environment_dict(self):
        env = ebpf_environment()
        assert env["platform"] == platform.system()
        assert env["bpf_source_present"] is True
        assert "missing" in env

    def test_bpf_source_shipped(self):
        """O programa BPF faz parte do repositório."""
        assert BPF_SOURCE.is_file()
        source = BPF_SOURCE.read_text(encoding="utf-8")
        assert "SEC(\"tracepoint/syscalls/sys_enter\")" in source
        assert "BPF_MAP_TYPE_HASH" in source

    def test_missing_requirements_are_specific(self):
        req = probe_ebpf()
        if not req.ok:
            for gap in req.missing:
                assert len(gap) > 3, "cada lacuna deve ser descritiva"

    def test_capture_raises_instead_of_faking(self):
        """Sem pré-requisitos, levanta com a lista do que falta."""
        if REQUIREMENTS.ok:
            pytest.skip("ambiente eBPF completo — coberto pelo teste real")
        with pytest.raises(REAInterceptionError) as exc:
            capture_syscall_counts(duration_ms=10)
        assert "faltando" in str(exc.value)

    def test_compile_requires_clang(self):
        if REQUIREMENTS.clang is not None:
            pytest.skip("clang disponível — coberto pelo teste de compilação real")
        with pytest.raises(REAInterceptionError, match="clang"):
            compile_bpf_object()

    def test_attach_requires_load(self):
        counter = EbpfSyscallCounter(target_pid=1)
        if REQUIREMENTS.ok:
            pytest.skip("ambiente eBPF completo")
        with pytest.raises(REAInterceptionError):
            counter.attach()

    def test_read_requires_tooling(self):
        counter = EbpfSyscallCounter()
        if REQUIREMENTS.ok:
            pytest.skip("ambiente eBPF completo")
        with pytest.raises(REAInterceptionError):
            counter.read_counts()


# ------------------------------------------------------------
# L3 — Caminho real (Linux + root — CI)
# ------------------------------------------------------------
@pytest.mark.skipif(
    not REQUIREMENTS.ok,
    reason="requer Linux + root + clang(BPF) + bpftool + bpffs (CI: ubuntu-latest com sudo)",
)
class TestRealEbpf:
    def test_program_compiles(self, tmp_path):
        output = build_bpf_object(output=tmp_path / "syscall.bpf.o", force=True)
        assert output.is_file()
        assert output.stat().st_size > 0

    def test_compile_cache_is_used(self, tmp_path):
        output = tmp_path / "cached.bpf.o"
        first = compile_bpf_object(output=output)
        mtime = first.stat().st_mtime
        second = compile_bpf_object(output=output)
        assert second == first
        assert second.stat().st_mtime == mtime  # reaproveitou o objeto

    def test_load_and_attach(self):
        counter = EbpfSyscallCounter(target_pid=None)
        counter.load()
        try:
            assert counter._prog_id is not None
            counter.attach()
            assert counter._attached is True
        finally:
            counter.detach()

    def test_real_syscall_counting(self):
        """Dispara atividade real e lê contagens reais do mapa."""
        import subprocess
        import threading

        counter = EbpfSyscallCounter(target_pid=None)
        counter.load()
        counter.attach()
        try:
            def churn() -> None:
                for _ in range(20):
                    subprocess.run(
                        ["ls", "/usr/bin"], capture_output=True, timeout=10, check=False
                    )

            thread = threading.Thread(target=churn, daemon=True)
            thread.start()
            counts = counter.sample(duration_ms=800)
            thread.join(timeout=10)
        finally:
            counter.detach()

        assert counts, "nenhum syscall capturado — tracepoint não anexado?"
        assert all(c.count > 0 for c in counts)
        assert any(c.name in {"execve", "read", "write", "openat"} for c in counts), [
            c.as_dict() for c in counts[:10]
        ]

    def test_capture_api_returns_counts(self):
        counts = capture_syscall_counts(duration_ms=500)
        assert counts
        assert all(isinstance(c, SyscallCount) for c in counts)
        assert any(c.count > 0 for c in counts)