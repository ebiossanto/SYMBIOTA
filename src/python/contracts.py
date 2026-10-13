"""contracts.py — Serialização e validação JSON Schema dos contratos MUTACORE.

Define a fronteira formal de dados do ecossistema:
    REA (Sensor Layer) → ReaStream → EnvironmentProfile → InterfaceContract
                                     (Núcleo)          (Life-Harness)

Os schemas vivem em `schemas/*.schema.json` (Draft 2020-12) e são a fonte
da verdade para validação de entrada não-confiável (streams REA externos,
transporte via rede para o futuro MCPClient, persistência).

Uso:
    from contracts import (
        serialize_rea_stream, deserialize_rea_stream,
        serialize_profile, deserialize_profile,
        serialize_contract, deserialize_contract,
        ContractValidationError,
    )

    stream = deserialize_rea_stream('{"detected_type": "gpu", ...}')
    payload = serialize_contract(engine.adapt_interface(profile))
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Union

from jsonschema import Draft202012Validator

from mutacore_engine import (
    EnvironmentProfile,
    InterfaceContract,
    ReaStream,
)

SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"

# ------------------------------------------------------------
# Erro de domínio
# ------------------------------------------------------------


class ContractValidationError(ValueError):
    """Erro de validação de contrato (schema JSON)."""

    def __init__(self, schema_name: str, message: str) -> None:
        self.schema_name = schema_name
        self.message = message
        super().__init__(f"[{schema_name}] {message}")


# ------------------------------------------------------------
# Carregamento de schemas (lazy, cacheado)
# ------------------------------------------------------------
_SCHEMA_CACHE: dict[str, dict[str, Any]] = {}
_VALIDATOR_CACHE: dict[str, Draft202012Validator] = {}


def load_schema(name: str) -> dict[str, Any]:
    """Carrega um schema JSON do diretório `schemas/`.

    Args:
        name: nome do arquivo (ex.: 'rea_stream.schema.json').

    Raises:
        ContractValidationError: se o arquivo não existir ou for inválido.
    """
    if name in _SCHEMA_CACHE:
        return _SCHEMA_CACHE[name]

    path = SCHEMA_DIR / name
    if not path.is_file():
        raise ContractValidationError(
            name, f"schema não encontrado em {path}"
        )
    try:
        schema: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContractValidationError(name, f"JSON inválido: {exc}") from exc

    # Auto-verificação: o próprio schema deve ser um Draft 2020-12 válido
    try:
        Draft202012Validator.check_schema(schema)
    except Exception as exc:
        raise ContractValidationError(name, f"schema malformado: {exc}") from exc

    _SCHEMA_CACHE[name] = schema
    return schema


def _get_validator(name: str) -> Draft202012Validator:
    if name not in _VALIDATOR_CACHE:
        schema = load_schema(name)
        # Schemas são auto-contidos (sem $ref externo) — Registry desnecessário
        _VALIDATOR_CACHE[name] = Draft202012Validator(schema)
    return _VALIDATOR_CACHE[name]


def validate_against_schema(name: str, data: Any) -> None:
    """Valida `data` contra o schema `name`.

    Raises:
        ContractValidationError: com detalhes do primeiro erro encontrado.
    """
    validator = _get_validator(name)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    if errors:
        err = errors[0]
        location = "/".join(str(p) for p in err.path) or "(raiz)"
        raise ContractValidationError(
            name, f"campo '{location}': {err.message}"
        )


# ------------------------------------------------------------
# ReaStream
# ------------------------------------------------------------
REA_STREAM_SCHEMA = "rea_stream.schema.json"


def serialize_rea_stream(stream: ReaStream) -> str:
    """Serializa ReaStream para JSON validado pelo schema."""
    payload = {
        "detected_type": stream.detected_type,
        "signals": list(stream.signals),
        "syscalls": list(stream.syscalls),
        "memory_signature": stream.memory_signature,
        "entropy_estimate": stream.entropy_estimate,
    }
    validate_against_schema(REA_STREAM_SCHEMA, payload)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def deserialize_rea_stream(payload: Union[str, bytes, Mapping[str, Any]]) -> ReaStream:
    """Desserializa e valida JSON em ReaStream.

    Aceita str JSON ou Mapping já parseado. Levanta ContractValidationError
    para payloads que não conformam com o schema.
    """
    data = _as_dict(REA_STREAM_SCHEMA, payload)
    validate_against_schema(REA_STREAM_SCHEMA, data)
    return ReaStream.from_mapping(data)


# ------------------------------------------------------------
# EnvironmentProfile
# ------------------------------------------------------------
ENVIRONMENT_PROFILE_SCHEMA = "environment_profile.schema.json"


def serialize_profile(profile: EnvironmentProfile) -> str:
    """Serializa EnvironmentProfile para JSON validado pelo schema."""
    payload = profile.to_dict()
    validate_against_schema(ENVIRONMENT_PROFILE_SCHEMA, payload)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def deserialize_profile(payload: Union[str, bytes, Mapping[str, Any]]) -> EnvironmentProfile:
    """Desserializa e valida JSON em EnvironmentProfile."""
    data = _as_dict(ENVIRONMENT_PROFILE_SCHEMA, payload)
    validate_against_schema(ENVIRONMENT_PROFILE_SCHEMA, data)
    return EnvironmentProfile(
        component_type=str(data["component_type"]),
        structural_entropy=float(data["structural_entropy"]),
        syscall_footprint=tuple(data["syscall_footprint"]),
        memory_signature=str(data.get("memory_signature", "")),
        state_space_dimension=int(data.get("state_space_dimension", 6)),
    )


# ------------------------------------------------------------
# InterfaceContract
# ------------------------------------------------------------
INTERFACE_CONTRACT_SCHEMA = "interface_contract.schema.json"


def serialize_contract(contract: InterfaceContract) -> str:
    """Serializa InterfaceContract para JSON validado pelo schema.

    Útil para transporte do contrato a harnesses remotos (futuro MCPClient).
    """
    payload = contract.to_dict()
    validate_against_schema(INTERFACE_CONTRACT_SCHEMA, payload)
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def deserialize_contract(payload: Union[str, bytes, Mapping[str, Any]]) -> InterfaceContract:
    """Desserializa e valida JSON em InterfaceContract."""
    data = _as_dict(INTERFACE_CONTRACT_SCHEMA, payload)
    validate_against_schema(INTERFACE_CONTRACT_SCHEMA, data)
    return InterfaceContract(
        protocol=str(data["protocol"]),
        ui_mode=str(data["ui_mode"]),
        buffer_size=int(data["buffer_size"]),
        component_type=str(data["component_type"]),
        entropy_band=str(data["entropy_band"]),
    )


# ------------------------------------------------------------
# Utilidades
# ------------------------------------------------------------


def _as_dict(schema_name: str, payload: Union[str, bytes, Mapping[str, Any]]) -> dict[str, Any]:
    """Normaliza payload (str JSON, bytes ou Mapping) para dict validado."""
    if isinstance(payload, Mapping):
        return dict(payload)
    if isinstance(payload, (str, bytes)):
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ContractValidationError(schema_name, f"JSON inválido: {exc}") from exc
        if not isinstance(data, dict):
            raise ContractValidationError(
                schema_name, f"payload deve ser objeto JSON, recebido: {type(data).__name__}"
            )
        return data
    raise ContractValidationError(
        schema_name,
        f"payload deve ser str JSON ou Mapping, recebido: {type(payload).__name__}",
    )


def list_schemas() -> list[str]:
    """Lista os schemas disponíveis em `schemas/`."""
    return sorted(p.name for p in SCHEMA_DIR.glob("*.schema.json"))
