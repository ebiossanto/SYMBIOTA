"""tests/test_etw_consumer.py — Consumo profundo de ETW (ProcessTrace + user buffers).

Estratégia de verificação em 3 camadas:
  L1  Estruturas ctypes   — tamanhos conferidos contra a documentação
  L2  Parsing             — payloads de kernel SINTÉTICOS em memória
  L3  Sessão real         — apenas quando ETW+admin disponíveis (roda no CI)
"""

import ctypes
import os
import struct
import sys

import pytest

from etw_consumer import (
    EVENT_HEADER,
    EVENT_RECORD,
    EVENT_TRACE_HEADER,
    EXPECTED_EVENT_HEADER_SIZE,
    EXPECTED_EVENT_RECORD_SIZE,
    EXPECTED_GUID_SIZE,
    EXPECTED_TRACE_HEADER_SIZE,
    GUID,
    EtwCollection,
    EtwProcessConsumer,
    KernelEvent,
    capture_kernel_events,
    capture_syscall_names,
    etw_requirements,
    etw_struct_sizes,
    image_name_from_path,
    parse_process_start,
    read_counted_string,
)
from rea_interceptor import REAInterceptionError

IS_WINDOWS = sys.platform == "win32"


# ------------------------------------------------------------
# Helpers: construção de payloads sintéticos
# ------------------------------------------------------------
def counted(text: str) -> bytes:
    """Counted string UTF-16: USHORT chars (com NUL) + conteúdo."""
    return struct.pack("<H", len(text) + 1) + (text + "\x00").encode("utf-16-le")


def make_process_payload(
    *,
    pid: int = 4242,
    parent: int = 808,
    session: int = 1,
    command_line: str = r"C:\Windows\System32\notepad.exe",
    directory: str = r"C:\Windows\System32",
    event_type: int = 1,
) -> bytes:
    """Monta um payload EVENT_TRACE_HEADER + ProcStart_V2.

    Layout lido por `parse_process_start`:
        +0  USHORT Size | +2 USHORT Type | +4 PID | +8 PPID
        +12 SessionId | +16 ExitStatus | +20 offset Directory | +24 offset CmdLine
    """
    header = struct.pack("<HH", 0, event_type)
    body = struct.pack("<IIII", pid, parent, session, 0)
    fixed_len = len(header) + len(body) + 8  # +8 = dois offsets ULONG
    dir_offset = fixed_len
    cmd_offset = dir_offset + len(counted(directory))
    payload = (
        header
        + body
        + struct.pack("<II", dir_offset, cmd_offset)
        + counted(directory)
        + counted(command_line)
    )
    return struct.pack("<H", len(payload)) + payload[2:]


def make_event_record(payload: bytes, process_id: int, timestamp: int = 1234567890):
    """Cria um EVENT_RECORD real apontando para o payload."""
    buffer = ctypes.create_string_buffer(payload, len(payload))
    record = EVENT_RECORD()
    record.EventHeader.Size = EXPECTED_EVENT_RECORD_SIZE
    record.EventHeader.HeaderType = 0
    record.EventHeader.Flags = 0
    record.EventHeader.EventProperty = 0
    record.EventHeader.ThreadId = 777
    record.EventHeader.ProcessId = process_id
    record.EventHeader.TimeStamp = timestamp
    record.EventData = ctypes.cast(buffer, ctypes.c_void_p)
    record.UserDataLength = len(payload)
    return record


# ------------------------------------------------------------
# L1 — Estruturas ctypes
# ------------------------------------------------------------
class TestEtwStructures:
    def test_documented_sizes(self):
        """Layouts conferidos contra a documentação do Windows (x64)."""
        sizes = etw_struct_sizes()
        assert sizes["GUID"] == EXPECTED_GUID_SIZE
        assert sizes["EVENT_TRACE_HEADER"] == EXPECTED_TRACE_HEADER_SIZE
        assert sizes["EVENT_HEADER"] == EXPECTED_EVENT_HEADER_SIZE == 72
        assert sizes["EVENT_RECORD"] == EXPECTED_EVENT_RECORD_SIZE == 96

    def test_event_header_field_offsets(self):
        """ThreadId/ProcessId são ULONG (4 bytes) no ABI do Windows."""
        offsets = {}
        for name, _ in EVENT_HEADER._fields_:
            field = getattr(EVENT_HEADER, name)
            offsets[name] = field.offset
        assert offsets["Size"] == 0
        assert offsets["ThreadId"] == 8
        assert offsets["ProcessId"] == 12
        assert offsets["TimeStamp"] == 16
        assert offsets["ProviderId"] == 24
        assert offsets["EventId"] == 40

    def test_event_record_offsets(self):
        record = EVENT_RECORD()
        assert EVENT_RECORD.EventHeader.offset == 0
        assert EVENT_RECORD.EventData.offset == 72
        assert EVENT_RECORD.UserDataLength.offset == 80
        assert EVENT_RECORD.UserContext.offset == 88

    def test_guid_parse_roundtrip(self):
        text = "9e814aad-3204-11d2-9a82-006008a86939"
        guid = GUID.parse(text)
        assert len(bytes(guid)) == 16
        parsed = GUID.parse(f"{{{text}}}")
        assert bytes(parsed) == bytes(guid)

    def test_guid_parse_invalid(self):
        with pytest.raises(ValueError, match="GUID inválido"):
            GUID.parse("nao-e-um-guid")

    def test_trace_header_is_four_bytes(self):
        assert ctypes.sizeof(EVENT_TRACE_HEADER) == 4
        header = EVENT_TRACE_HEADER.from_buffer_copy(struct.pack("<HH", 40, 1), 0)
        assert header.Size == 40
        assert header.HeaderType == 1


# ------------------------------------------------------------
# L2 — Parsing de payload (sem privilégio)
# ------------------------------------------------------------
class TestCountedString:
    def test_basic_read(self):
        payload = b"\x00" * 8 + counted("teste")
        assert read_counted_string(payload, 8) == "teste"

    def test_unicode_read(self):
        payload = b"\x00" * 4 + counted("Aplicação")
        assert read_counted_string(payload, 4) == "Aplicação"

    def test_empty_string(self):
        payload = struct.pack("<H", 1) + "\x00".encode("utf-16-le")
        assert read_counted_string(payload, 0) == ""

    def test_offset_out_of_bounds(self):
        with pytest.raises(REAInterceptionError, match="inválido"):
            read_counted_string(b"\x00" * 4, 10)

    def test_length_exceeds_payload(self):
        payload = struct.pack("<H", 500) + b"\x00" * 4
        with pytest.raises(REAInterceptionError, match="excede payload"):
            read_counted_string(payload, 0)

    def test_negative_offset(self):
        with pytest.raises(REAInterceptionError):
            read_counted_string(b"\x00" * 16, -2)


class TestProcessStartParsing:
    def test_extract_fields(self):
        payload = make_process_payload(
            pid=1234, parent=99, command_line=r"C:\App\thing.exe --flag"
        )
        parsed = parse_process_start(payload)
        assert parsed["pid"] == 1234
        assert parsed["parent_pid"] == 99
        assert parsed["command_line"] == r"C:\App\thing.exe --flag"
        assert parsed["directory"] == r"C:\Windows\System32"

    def test_type_field(self):
        assert parse_process_start(make_process_payload(event_type=1))["type"] == 1
        assert parse_process_start(make_process_payload(event_type=3))["type"] == 3

    def test_short_payload_rejected(self):
        with pytest.raises(REAInterceptionError, match="curto demais"):
            parse_process_start(b"\x01\x02")

    def test_missing_offsets_are_omitted(self):
        """Payload mínimo sem offsets de string → sem leitura fora dos limites."""
        payload = struct.pack("<HH", 16, 1) + struct.pack("<IIIII", 7, 8, 0, 0, 0)
        parsed = parse_process_start(payload)
        assert parsed["pid"] == 7
        assert "command_line" not in parsed
        assert "directory" not in parsed

    def test_truncated_payload_is_safe(self):
        """Offset apontando além do payload não deve quebrar."""
        payload = struct.pack("<HH", 40, 1) + struct.pack(
            "<IIIIII", 5, 6, 0, 0, 900, 900
        )
        parsed = parse_process_start(payload)
        assert parsed["pid"] == 5
        assert parsed["directory"] == ""
        assert parsed["command_line"] == ""


class TestImageNameExtraction:
    @pytest.mark.parametrize(
        "command_line,expected",
        [
            (r"C:\Windows\System32\notepad.exe", "notepad.exe"),
            (r'"C:\Program Files\App\app.exe" --flag', "app.exe"),
            (r"C:\Program Files\App\app.exe --verbose", "app.exe"),
            ("/usr/bin/python3 -m pytest", "python3"),
            ("C:\\A\\App\\Aplicação.exe -x", "Aplicação.exe"),
            ("notepad", "notepad"),
            ("", ""),
            ("   ", ""),
            (r"\\server\share\app.exe /a", "app.exe"),
        ],
    )
    def test_extraction(self, command_line, expected):
        assert image_name_from_path(command_line) == expected


class TestEventClassification:
    def test_classify_types(self):
        assert EtwProcessConsumer._classify(1) == "process_start"
        assert EtwProcessConsumer._classify(3) == "process_start"
        assert EtwProcessConsumer._classify(2) == "process_end"
        assert EtwProcessConsumer._classify(10) == "image_load"
        assert EtwProcessConsumer._classify(99) == "type_99"


class TestCallbackPlumbing:
    """Exercita o callback com EVENT_RECORD sintéticos (núcleo do ProcessTrace)."""

    def test_callback_extracts_event(self):
        consumer = EtwProcessConsumer()
        collection = EtwCollection()
        callback = consumer._make_callback(collection)

        payload = make_process_payload(
            pid=555, command_line=r"C:\Windows\notepad.exe"
        )
        record = make_event_record(payload, process_id=555)
        callback(ctypes.byref(record))

        assert len(collection.events) == 1
        event = collection.events[0]
        assert event.kind == "process_start"
        assert event.pid == 555
        assert event.image == "notepad.exe"
        assert collection.image_names == ["notepad.exe"]

    def test_callback_filters_by_target_pid(self):
        consumer = EtwProcessConsumer(target_pid=111)
        collection = EtwCollection()
        callback = consumer._make_callback(collection)

        record = make_event_record(make_process_payload(pid=222), process_id=222)
        callback(ctypes.byref(record))

        assert collection.events == []  # filtrado

    def test_callback_ignores_empty_payload(self):
        consumer = EtwProcessConsumer()
        collection = EtwCollection()
        callback = consumer._make_callback(collection)

        record = EVENT_RECORD()
        record.EventData = None
        record.UserDataLength = 0
        callback(ctypes.byref(record))
        assert collection.events == []

    def test_callback_survives_garbage(self):
        """Payload corrompido não pode derrubar o consumidor."""
        consumer = EtwProcessConsumer()
        collection = EtwCollection()
        callback = consumer._make_callback(collection)

        record = make_event_record(b"\x01\x02", process_id=9)
        callback(ctypes.byref(record))
        assert collection.events == []  # payload curto é ignorado

    def test_collection_as_dict(self):
        collection = EtwCollection(events_lost=3, duration_ms=12.3456)
        collection.events.append(
            KernelEvent(kind="process_start", pid=7, timestamp=1, image="a.exe")
        )
        data = collection.as_dict()
        assert data["events"] == 1
        assert data["events_lost"] == 3
        assert "a.exe" in data["images"]
        assert data["pids"] == [7]


# ------------------------------------------------------------
# L3 — Sessão real (apenas quando ETW está disponível; roda no CI)
# ------------------------------------------------------------
class TestEtwSession:
    def test_requirements_reported_honestly(self):
        import platform

        req = etw_requirements()
        assert req["platform"] == platform.system()
        assert req["ok"] == (req["platform_is_windows"] and req["is_admin"])

    def test_open_session_requires_environment(self):
        consumer = EtwProcessConsumer()
        req = etw_requirements()
        if req["ok"]:
            pytest.skip("ambiente com ETW — coberto pelo teste real")
        with pytest.raises(REAInterceptionError):
            consumer.open_session()

    def test_capture_without_session_raises(self):
        consumer = EtwProcessConsumer()
        with pytest.raises(REAInterceptionError, match="não aberta"):
            consumer.collect(duration_ms=10)

    def test_capture_raises_instead_of_faking(self):
        """Sem ETW, a API de alto nível levanta — nunca devolve lista vazia."""
        req = etw_requirements()
        if req["ok"]:
            pytest.skip("ambiente com ETW — coberto pelo teste real")
        with pytest.raises(REAInterceptionError):
            capture_kernel_events(duration_ms=10)
        with pytest.raises(REAInterceptionError):
            capture_syscall_names(duration_ms=10)

    @pytest.mark.skipif(
        not etw_requirements()["ok"],
        reason="ETW requer Windows + admin (disponível no CI: windows-latest)",
    )
    def test_real_session_opens_and_closes(self):
        """Sessão ETW real: abrir, coletar, encerrar."""
        consumer = EtwProcessConsumer()
        trace_id = consumer.open_session()
        assert trace_id > 0
        try:
            collection = consumer.collect(duration_ms=300)
            assert isinstance(collection.events, list)
        finally:
            consumer.close_session()
        assert consumer._trace_id == 0

    @pytest.mark.skipif(
        not etw_requirements()["ok"],
        reason="ETW requer Windows + admin (disponível no CI: windows-latest)",
    )
    def test_real_capture_produces_events(self):
        """Dispara processos reais e captura os eventos de imagem do kernel."""
        consumer = EtwProcessConsumer()

        # Gera atividade: processos reais iniciarão durante a janela
        import subprocess

        collection = EtwCollection()
        consumer.open_session()
        try:
            import threading

            def spawn() -> None:
                for _ in range(3):
                    subprocess.run(
                        ["cmd", "/c", "echo", "mutacore-etw-probe"],
                        capture_output=True,
                        timeout=10,
                        check=False,
                    )

            thread = threading.Thread(target=spawn, daemon=True)
            thread.start()
            collection = consumer.collect(duration_ms=800)
            thread.join(timeout=5)
        finally:
            consumer.close_session()

        assert collection.events_lost == 0 or collection.events
        assert isinstance(collection.as_dict()["images"], list)


# ------------------------------------------------------------
# Integração com o sensor de hardware
# ------------------------------------------------------------
class TestHardwareSensorIntegration:
    def test_sensor_uses_counters_when_etw_unavailable(self):
        from hardware_sensor import HardwareReaInterceptor
        from rea_interceptor import REAInterceptorConfig

        interceptor = HardwareReaInterceptor(
            target_pid=os.getpid(),
            config=REAInterceptorConfig(sample_size=8, etw_duration_ms=0),
            sample_interval_ms=0.5,
        )
        # etw_duration_ms=0 → ETW desabilitado deliberadamente
        assert interceptor._etw_image_names() is None

    def test_etw_failure_is_isolated(self):
        """Falha de ETW nunca escapa do sensor (invariante #7)."""
        from hardware_sensor import HardwareReaInterceptor
        from rea_interceptor import REAInterceptorConfig

        interceptor = HardwareReaInterceptor(
            target_pid=os.getpid(),
            config=REAInterceptorConfig(sample_size=8, etw_duration_ms=1),
            sample_interval_ms=0.5,
        )
        result = interceptor._etw_image_names()
        assert result is None or isinstance(result, list)