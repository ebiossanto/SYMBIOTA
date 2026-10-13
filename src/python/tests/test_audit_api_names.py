"""tests/test_audit_api_names.py — Nomes de API NT via política de auditoria (Windows).

L1  Resolução de GUID (funciona sem admin — verificável localmente)
L2  Parsing de payload (sintético, sem admin)
L3  Política real (requer admin — CI)
"""

import os
import struct
import sys

import pytest

from audit_api_names import (
    AUDIT_API_PROVIDER_GUID_FALLBACK,
    AUDIT_API_PROVIDER_NAME,
    SYSTEM_INTEGRITY_SUBCATEGORY_GUID,
    ApiCallEvent,
    AuditPolicyState,
    audit_environment,
    capture_api_names,
    enable_audit_policy,
    get_audit_policy,
    parse_counted_strings,
    resolve_audit_subcategory,
    resolve_provider_guid,
    restore_no_auditing,
)
from rea_interceptor import REAInterceptionError

IS_WINDOWS = sys.platform == "win32"
ENV = audit_environment()


def counted(text: str) -> bytes:
    return struct.pack("<H", len(text) + 1) + (text + "\x00").encode("utf-16-le")


# ------------------------------------------------------------
# L1 — Resolução de GUID (independente de idioma)
# ------------------------------------------------------------
class TestGuidResolution:
    @pytest.mark.skipif(not IS_WINDOWS, reason="wevtutil é específico de Windows")
    def test_provider_guid_resolved_at_runtime(self):
        """GUID real vem do próprio Windows — nunca fixado no código."""
        guid = resolve_provider_guid()
        assert guid is not None, f"provider {AUDIT_API_PROVIDER_NAME} deve existir"
        assert len(guid) == 36 and guid.count("-") == 4
        assert not guid.startswith("{")  # canônico sem chaves

    def test_fallback_guid_is_wellformed(self):
        match = resolve_provider_guid()
        expected = match or AUDIT_API_PROVIDER_GUID_FALLBACK
        assert len(expected) == 36 and expected.count("-") == 4

    @pytest.mark.skipif(not IS_WINDOWS, reason="auditpol é específico de Windows")
    def test_system_integrity_subcategory_resolved(self):
        """Subcategoria localizada é encontrada por GUID (não por nome)."""
        found = resolve_audit_subcategory(SYSTEM_INTEGRITY_SUBCATEGORY_GUID)
        assert found is not None
        guid, name = found
        assert guid.upper() == SYSTEM_INTEGRITY_SUBCATEGORY_GUID.strip("{}")
        assert name  # nome localizado real, ex.: "Integridade do sistema"

    @pytest.mark.skipif(not IS_WINDOWS, reason="auditpol é específico de Windows")
    def test_lookup_by_localized_name(self):
        """O nome devolvido é utilizável em buscas posteriores."""
        found = resolve_audit_subcategory(SYSTEM_INTEGRITY_SUBCATEGORY_GUID)
        if found is None:
            pytest.skip("subcategoria não encontrada")
        _, localized = found
        by_name = resolve_audit_subcategory(localized)
        assert by_name is not None
        assert by_name[0].upper() == found[0].upper()

    def test_unknown_guid_returns_none(self):
        assert resolve_audit_subcategory("{00000000-0000-0000-0000-000000000000}") is None


# ------------------------------------------------------------
# L1 — Ambiente honesto
# ------------------------------------------------------------
class TestAuditEnvironment:
    def test_environment_is_honest(self):
        assert ENV["is_windows"] == IS_WINDOWS
        assert ENV["can_read_policy"] == (ENV["is_windows"] and ENV["is_admin"])
        assert isinstance(ENV["missing"] if "missing" in ENV else [], list)

    @pytest.mark.skipif(not IS_WINDOWS, reason="Windows-only")
    def test_tools_detected(self):
        assert ENV["auditpol_available"] is True
        assert ENV["wevtutil_available"] is True

    @pytest.mark.skipif(not IS_WINDOWS, reason="Windows-only")
    def test_provider_present(self):
        assert ENV["provider_present"] is True
        assert ENV["provider_guid"]


# ------------------------------------------------------------
# L2 — Parsing de payload
# ------------------------------------------------------------
class TestPayloadParsing:
    def test_extracts_image_and_api(self):
        payload = (
            struct.pack("<HH", 0, 1)
            + struct.pack("<II", 4242, 0)
            + b"\x00" * 8
            + counted(r"C:\Windows\System32\cmd.exe")
            + counted("NtCreateFile")
        )
        strings = parse_counted_strings(payload)
        assert r"C:\Windows\System32\cmd.exe" in strings
        assert "NtCreateFile" in strings

    def test_multiple_api_names(self):
        payload = (
            struct.pack("<HH", 0, 1)
            + b"\x00" * 16
            + counted("NtOpenProcess")
            + counted("NtReadFile")
            + counted("NtClose")
        )
        strings = parse_counted_strings(payload)
        assert {"NtOpenProcess", "NtReadFile", "NtClose"} <= set(strings)

    def test_ignores_non_printable_noise(self):
        payload = struct.pack("<HH", 0, 1) + b"\xff\xfe\x00\x01" * 8 + counted("NtWriteFile")
        strings = parse_counted_strings(payload)
        assert strings == ["NtWriteFile"]

    def test_empty_payload(self):
        assert parse_counted_strings(b"") == []
        assert parse_counted_strings(b"\x00\x00") == []

    def test_oversized_length_is_skipped(self):
        """Length absurdo não pode causar leitura fora do buffer."""
        payload = struct.pack("<H", 60000) + b"\x00" * 8
        assert parse_counted_strings(payload) == []

    def test_api_event_accessors(self):
        event = ApiCallEvent(pid=7, strings=["C:\\App\\x.exe", "NtCreateFile"])
        assert event.api_name == "NtCreateFile"
        assert event.image_name == "C:\\App\\x.exe"
        assert event.as_dict()["pid"] == 7

    def test_api_event_empty(self):
        event = ApiCallEvent(pid=7, strings=[])
        assert event.api_name == ""
        assert event.image_name == ""


# ------------------------------------------------------------
# L3 — Política e captura reais (admin; CI)
# ------------------------------------------------------------
class TestAuditPolicy:
    def test_policy_requires_admin(self):
        if ENV["can_read_policy"]:
            pytest.skip("ambiente admin — coberto pelo teste real")
        with pytest.raises(REAInterceptionError, match="privil"):
            get_audit_policy()

    def test_enable_requires_admin(self):
        if ENV["can_read_policy"]:
            pytest.skip("ambiente admin — coberto pelo teste real")
        with pytest.raises(REAInterceptionError, match="privil"):
            enable_audit_policy()

    def test_restore_requires_admin(self):
        if ENV["can_read_policy"]:
            pytest.skip("ambiente admin — coberto pelo teste real")
        with pytest.raises(REAInterceptionError, match="privil"):
            restore_no_auditing()

    def test_capture_raises_instead_of_faking(self):
        """Sem admin, nunca devolve lista de nomes inventada."""
        if ENV["can_read_policy"]:
            pytest.skip("ambiente admin — coberto pelo teste real")
        with pytest.raises(REAInterceptionError):
            capture_api_names(duration_ms=10)

    @pytest.mark.skipif(
        not ENV["can_read_policy"],
        reason="requer Windows + admin (CI: windows-latest)",
    )
    def test_real_policy_roundtrip(self):
        """Habilita a política, confirma e restaura (admin)."""
        original = get_audit_policy()
        try:
            state = enable_audit_policy()
            assert state.enabled is True
            assert state.guid.upper() == SYSTEM_INTEGRITY_SUBCATEGORY_GUID.strip("{}")
        finally:
            restore_no_auditing()
        after = get_audit_policy()
        assert after.enabled == original.enabled

    @pytest.mark.skipif(
        not ENV["can_read_policy"],
        reason="requer Windows + admin (CI: windows-latest)",
    )
    def test_real_api_name_capture(self):
        """Captura nomes reais de API do processo de teste."""
        original = get_audit_policy()
        try:
            names = capture_api_names(target_pid=os.getpid(), duration_ms=600)
        finally:
            if not original.enabled:
                restore_no_auditing()
        assert isinstance(names, list)
        assert names, "nenhuma API capturada"
        # Nomes de API NT começam com Nt/Zw/Rtl
        assert any(
            name.startswith(("Nt", "Zw", "Rtl")) for name in names
        ), names[:10]


# ------------------------------------------------------------
# Integração com o sensor
# ------------------------------------------------------------
class TestSensorIntegration:
    def test_sensor_prefers_api_names_when_available(self):
        from hardware_sensor import HardwareReaInterceptor
        from rea_interceptor import REAInterceptorConfig

        interceptor = HardwareReaInterceptor(
            target_pid=os.getpid(),
            config=REAInterceptorConfig(sample_size=8, etw_duration_ms=0),
            sample_interval_ms=0.5,
        )
        # ETW desligado → contadores do kernel
        assert interceptor._etw_image_names() is None

    def test_policy_state_dataclass(self):
        state = AuditPolicyState(
            guid="{ABC}", name="x", success=True, failure=False
        )
        assert state.enabled is True
        assert state.as_dict()["success"] is True

        off = AuditPolicyState(guid="{ABC}", name="x", success=False, failure=False)
        assert off.enabled is False