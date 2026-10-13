# tests/test_contracts.py
"""Testes de serialização e validação JSON Schema dos contratos MUTACORE."""

import json

import pytest

import contracts
from contracts import (
    ContractValidationError,
    deserialize_contract,
    deserialize_profile,
    deserialize_rea_stream,
    serialize_contract,
    serialize_profile,
    serialize_rea_stream,
)
from mutacore_engine import (
    EnvironmentProfile,
    InterfaceContract,
    MutacoreEngine,
    ReaStream,
)


# ------------------------------------------------------------
# Fixtures / helpers
# ------------------------------------------------------------
@pytest.fixture
def sample_stream() -> ReaStream:
    return ReaStream(
        detected_type="gpu_legacy",
        signals=[0, 1, 2, 3, 0, 1, 2, 3],
        syscalls=["read", "mmap", "ioctl"],
        memory_signature="deadbeef",
        entropy_estimate=2.0,
    )


@pytest.fixture
def sample_profile() -> EnvironmentProfile:
    return EnvironmentProfile(
        component_type="gpu_legacy",
        structural_entropy=2.0,
        syscall_footprint=("read", "mmap"),
        memory_signature="deadbeef",
        state_space_dimension=6,
    )


@pytest.fixture
def sample_contract() -> InterfaceContract:
    return InterfaceContract(
        protocol="Asynchronous_Stochastic_Relaxation",
        ui_mode="Minimalist_Terminal_Matrix",
        buffer_size=4096,
        component_type="gpu_legacy",
        entropy_band="chaotic",
    )


# ------------------------------------------------------------
# Testes: Schemas
# ------------------------------------------------------------
class TestSchemas:
    def test_all_schemas_present(self):
        schemas = contracts.list_schemas()
        assert "rea_stream.schema.json" in schemas
        assert "environment_profile.schema.json" in schemas
        assert "interface_contract.schema.json" in schemas

    @pytest.mark.parametrize("name", contracts.list_schemas())
    def test_schema_is_valid_draft_2020_12(self, name):
        # load_schema faz auto-verificação via check_schema
        schema = contracts.load_schema(name)
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"

    def test_schema_caching(self):
        s1 = contracts.load_schema("rea_stream.schema.json")
        s2 = contracts.load_schema("rea_stream.schema.json")
        assert s1 is s2  # cacheado

    def test_missing_schema_raises(self):
        with pytest.raises(ContractValidationError, match="não encontrado"):
            contracts.load_schema("nonexistent.schema.json")


# ------------------------------------------------------------
# Testes: ReaStream roundtrip
# ------------------------------------------------------------
class TestReaStreamSerialization:
    def test_roundtrip(self, sample_stream):
        payload = serialize_rea_stream(sample_stream)
        assert isinstance(payload, str)
        restored = deserialize_rea_stream(payload)
        assert restored == sample_stream

    def test_serialized_is_valid_json(self, sample_stream):
        payload = serialize_rea_stream(sample_stream)
        data = json.loads(payload)
        assert data["detected_type"] == "gpu_legacy"
        assert data["signals"] == [0, 1, 2, 3, 0, 1, 2, 3]

    def test_accepts_mapping(self, sample_stream):
        data = json.loads(serialize_rea_stream(sample_stream))
        restored = deserialize_rea_stream(data)
        assert restored == sample_stream

    def test_accepts_bytes(self, sample_stream):
        restored = deserialize_rea_stream(serialize_rea_stream(sample_stream).encode())
        assert restored == sample_stream

    def test_missing_required_field_rejected(self):
        with pytest.raises(ContractValidationError, match="required property"):
            deserialize_rea_stream({"detected_type": "x", "signals": [1]})

    def test_empty_signals_rejected(self):
        with pytest.raises(ContractValidationError, match="non-empty"):
            deserialize_rea_stream(
                {"detected_type": "x", "signals": [], "syscalls": []}
            )

    def test_wrong_type_rejected(self):
        with pytest.raises(ContractValidationError, match="integer"):
            deserialize_rea_stream(
                {"detected_type": "x", "signals": ["a", "b"], "syscalls": []}
            )

    def test_malformed_json_rejected(self):
        with pytest.raises(ContractValidationError, match="JSON inválido"):
            deserialize_rea_stream("{not valid json")

    def test_additional_properties_rejected(self):
        # additionalProperties: false — campos extras são rejeitados
        with pytest.raises(ContractValidationError):
            deserialize_rea_stream(
                {
                    "detected_type": "x",
                    "signals": [1],
                    "syscalls": [],
                    "unknown_field": 42,
                }
            )

    def test_negative_signals_allowed(self):
        # Schema permite inteiros negativos (np.unique os suporta)
        stream = deserialize_rea_stream(
            {"detected_type": "x", "signals": [-5, -5, 3], "syscalls": []}
        )
        assert stream.signals == [-5, -5, 3]

    def test_negative_signals_end_to_end(self):
        # Integração: schema → ReaStream → MutacoreEngine
        engine = MutacoreEngine()
        stream = deserialize_rea_stream(
            {"detected_type": "neg_dev", "signals": [-5, -5, 3, 3, 3], "syscalls": []}
        )
        profile = engine.read_environment_via_rea(stream)
        assert profile.component_type == "neg_dev"
        expected = -(0.4 * __import__("math").log2(0.4) + 0.6 * __import__("math").log2(0.6))
        assert profile.structural_entropy == pytest.approx(expected)


# ------------------------------------------------------------
# Testes: EnvironmentProfile roundtrip
# ------------------------------------------------------------
class TestProfileSerialization:
    def test_roundtrip(self, sample_profile):
        restored = deserialize_profile(serialize_profile(sample_profile))
        assert restored == sample_profile

    def test_negative_entropy_rejected(self):
        with pytest.raises(ContractValidationError, match="minimum"):
            deserialize_profile(
                {
                    "component_type": "x",
                    "structural_entropy": -1.0,
                    "syscall_footprint": [],
                }
            )

    def test_state_space_dimension_minimum(self):
        with pytest.raises(ContractValidationError, match="minimum"):
            deserialize_profile(
                {
                    "component_type": "x",
                    "structural_entropy": 1.0,
                    "syscall_footprint": [],
                    "state_space_dimension": 0,
                }
            )

    def test_full_pipeline_roundtrip(self):
        # REA → engine → profile → serialize → deserialize
        engine = MutacoreEngine()
        stream = deserialize_rea_stream(
            {
                "detected_type": "pipeline_dev",
                "signals": [i % 16 for i in range(64)],
                "syscalls": ["read", "mmap"],
                "memory_signature": "cafe",
            }
        )
        profile = engine.read_environment_via_rea(stream)
        restored = deserialize_profile(serialize_profile(profile))
        assert restored == profile
        assert restored.structural_entropy == pytest.approx(4.0)


# ------------------------------------------------------------
# Testes: InterfaceContract roundtrip
# ------------------------------------------------------------
class TestContractSerialization:
    def test_roundtrip(self, sample_contract):
        restored = deserialize_contract(serialize_contract(sample_contract))
        assert restored == sample_contract

    def test_invalid_protocol_rejected(self):
        with pytest.raises(ContractValidationError, match="protocol"):
            deserialize_contract(
                {
                    "protocol": "Invalid_Protocol",
                    "ui_mode": "Rich_Terminal_Glyphs",
                    "buffer_size": 1024,
                    "component_type": "x",
                    "entropy_band": "stable",
                }
            )

    def test_invalid_entropy_band_rejected(self):
        with pytest.raises(ContractValidationError, match="entropy_band"):
            deserialize_contract(
                {
                    "protocol": "Deterministic_Sync_Harness",
                    "ui_mode": "Rich_Terminal_Glyphs",
                    "buffer_size": 1024,
                    "component_type": "x",
                    "entropy_band": "turbulent",  # não está no enum
                }
            )

    def test_invalid_buffer_size_rejected(self):
        with pytest.raises(ContractValidationError, match="buffer_size"):
            deserialize_contract(
                {
                    "protocol": "Deterministic_Sync_Harness",
                    "ui_mode": "Rich_Terminal_Glyphs",
                    "buffer_size": 2048,  # apenas 1024 ou 4096 permitidos
                    "component_type": "x",
                    "entropy_band": "stable",
                }
            )

    def test_engine_output_serializes(self):
        # Contratos gerados pelo motor sempre conformam com o schema
        engine = MutacoreEngine()
        contract = engine.adapt_interface(
            {"component_type": "gen_dev", "structural_entropy": 9.0}
        )
        restored = deserialize_contract(serialize_contract(contract))
        assert restored == contract

    def test_transport_scenario(self):
        # Simula transporte: serialize → JSON → deserialize em destino
        engine = MutacoreEngine()
        contract = engine.adapt_interface(
            {"component_type": "remote_dev", "structural_entropy": 0.0}
        )
        wire = serialize_contract(contract).encode("utf-8")
        received = json.loads(wire.decode("utf-8"))
        target = deserialize_contract(received)
        assert target.buffer_size == 1024
        assert target.entropy_band == "stable"


# ------------------------------------------------------------
# Testes: Erros e utilidades
# ------------------------------------------------------------
class TestValidationErrors:
    def test_error_contains_schema_name(self):
        with pytest.raises(ContractValidationError) as exc_info:
            deserialize_rea_stream({"signals": [1], "syscalls": []})
        assert exc_info.value.schema_name == "rea_stream.schema.json"

    def test_error_is_value_error(self):
        # ContractValidationError herda ValueError (except clauses genéricas funcionam)
        assert issubclass(ContractValidationError, ValueError)

    def test_non_mapping_payload_rejected(self):
        with pytest.raises(ContractValidationError, match="Mapping"):
            deserialize_rea_stream([1, 2, 3])

    def test_non_object_json_rejected(self):
        with pytest.raises(ContractValidationError, match="objeto JSON"):
            deserialize_rea_stream("[1, 2, 3]")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
