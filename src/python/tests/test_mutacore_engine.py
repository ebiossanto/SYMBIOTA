# tests/test_mutacore_engine.py
"""Testes do MutacoreEngine — loop homeostático, REA, adaptação de interface."""

import asyncio

import numpy as np
import pytest

from mutacore_engine import (
    BUFFER_SIZE_ASYNC,
    BUFFER_SIZE_SYNC,
    ENTROPY_COMPLEXITY_THRESHOLD,
    PROTOCOL_ASYNC_STOCHASTIC,
    PROTOCOL_DETERMINISTIC_SYNC,
    EnvironmentProfile,
    InterfaceContract,
    MutacoreEngine,
    ReaStream,
)


# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------
def make_stream(signals, detected_type="unknown_component", syscalls=None, **extra):
    data = {
        "detected_type": detected_type,
        "signals": list(signals),
        "syscalls": list(syscalls) if syscalls is not None else [],
        **extra,
    }
    return data


def high_entropy_signals(n=64, k=32):
    """Sinais com entropia alta: n/k símbolos equiprováveis → log2(k)."""
    return [i % k for i in range(n)]


def low_entropy_signals(n=64):
    """Sinais com entropia zero: um único símbolo."""
    return [7] * n


# ------------------------------------------------------------
# Testes: Entropia Estrutural
# ------------------------------------------------------------
class TestStructuralEntropy:
    def test_uniform_distribution_max_entropy(self):
        # 32 símbolos equiprováveis → log2(32) = 5.0 bits
        e = MutacoreEngine.compute_structural_entropy(high_entropy_signals())
        assert e == pytest.approx(5.0)

    def test_single_symbol_zero_entropy(self):
        e = MutacoreEngine.compute_structural_entropy(low_entropy_signals())
        assert e == 0.0

    def test_two_symbols_entropy_one_bit(self):
        e = MutacoreEngine.compute_structural_entropy([0, 1])
        assert e == pytest.approx(1.0)

    def test_negative_signals_supported(self):
        # Robustez: np.bincount falharia aqui; unique-based passa
        e = MutacoreEngine.compute_structural_entropy([-5, -5, 3, 3, 3])
        # -5: p=0.4, 3: p=0.6 → H = -(0.4*log2 0.4 + 0.6*log2 0.6)
        expected = -(0.4 * np.log2(0.4) + 0.6 * np.log2(0.6))
        assert e == pytest.approx(expected)

    def test_empty_signals_raises(self):
        with pytest.raises(ValueError, match="vazio"):
            MutacoreEngine.compute_structural_entropy([])

    def test_entropy_monotonic_in_distinct_symbols(self):
        e2 = MutacoreEngine.compute_structural_entropy([0, 1, 0, 1])
        e4 = MutacoreEngine.compute_structural_entropy([0, 1, 2, 3])
        assert e4 > e2

    def test_non_contiguous_indices(self):
        # Índices grandes/esparsos não devem estourar memória
        e = MutacoreEngine.compute_structural_entropy([10_000, 999_999, 10_000])
        assert e > 0


# ------------------------------------------------------------
# Testes: read_environment_via_rea
# ------------------------------------------------------------
class TestReadEnvironment:
    def test_reads_profile_from_mapping(self):
        engine = MutacoreEngine()
        profile = engine.read_environment_via_rea(
            make_stream(high_entropy_signals(), syscalls=["read", "mmap"])
        )
        assert profile.component_type == "unknown_component"
        assert profile.structural_entropy == pytest.approx(5.0)
        assert list(profile.syscall_footprint) == ["read", "mmap"]
        assert profile.state_space_dimension == 6

    def test_reads_profile_from_dataclass(self):
        engine = MutacoreEngine()
        stream = ReaStream(
            detected_type="gpu_legacy",
            signals=[0, 1, 0, 1],
            syscalls=["ioctl", "mmap"],
            memory_signature="deadbeef",
        )
        profile = engine.read_environment_via_rea(stream)
        assert profile.component_type == "gpu_legacy"
        assert profile.structural_entropy == pytest.approx(1.0)
        assert profile.memory_signature == "deadbeef"

    def test_default_state_space_dimension(self):
        engine = MutacoreEngine()
        assert engine.state_space_dimension == 6

    def test_custom_state_space_dimension(self):
        engine = MutacoreEngine(state_space_dimension=12)
        assert engine.state_space_dimension == 12
        profile = engine.read_environment_via_rea(make_stream([0, 1]))
        assert profile.state_space_dimension == 12

    def test_invalid_dimension_raises(self):
        with pytest.raises(ValueError):
            MutacoreEngine(state_space_dimension=0)

    def test_missing_required_fields_raises(self):
        engine = MutacoreEngine()
        with pytest.raises(ValueError, match="obrigatórios"):
            engine.read_environment_via_rea({"detected_type": "x"})

    def test_empty_signals_mapping_raises(self):
        engine = MutacoreEngine()
        with pytest.raises(ValueError, match="vazio"):
            engine.read_environment_via_rea(make_stream([]))

    def test_wrong_type_raises(self):
        engine = MutacoreEngine()
        with pytest.raises(TypeError):
            engine.read_environment_via_rea([1, 2, 3])

    def test_entropy_estimate_ignored_computed_from_signals(self):
        # entropy_estimate é advisory; signals é fonte da verdade
        engine = MutacoreEngine()
        profile = engine.read_environment_via_rea(
            make_stream([0, 1], entropy_estimate=99.9)
        )
        assert profile.structural_entropy == pytest.approx(1.0)

    def test_profile_to_dict_roundtrip(self):
        engine = MutacoreEngine()
        profile = engine.read_environment_via_rea(make_stream([0, 1]))
        d = profile.to_dict()
        assert d["component_type"] == profile.component_type
        assert d["structural_entropy"] == profile.structural_entropy


# ------------------------------------------------------------
# Testes: adapt_interface — seleção de protocolo
# ------------------------------------------------------------
class TestAdaptInterface:
    def test_high_entropy_selects_async_stochastic(self):
        engine = MutacoreEngine()
        profile = EnvironmentProfile(
            component_type="chaos_device",
            structural_entropy=ENTROPY_COMPLEXITY_THRESHOLD + 0.1,
            syscall_footprint=(),
        )
        contract = engine.adapt_interface(profile)
        assert contract.protocol == PROTOCOL_ASYNC_STOCHASTIC
        assert contract.ui_mode == "Minimalist_Terminal_Matrix"
        assert contract.buffer_size == BUFFER_SIZE_ASYNC
        assert contract.entropy_band == "chaotic"
        assert contract.component_type == "chaos_device"

    def test_low_entropy_selects_deterministic_sync(self):
        engine = MutacoreEngine()
        profile = EnvironmentProfile(
            component_type="stable_device",
            structural_entropy=0.0,
            syscall_footprint=(),
        )
        contract = engine.adapt_interface(profile)
        assert contract.protocol == PROTOCOL_DETERMINISTIC_SYNC
        assert contract.ui_mode == "Rich_Terminal_Glyphs"
        assert contract.buffer_size == BUFFER_SIZE_SYNC
        assert contract.entropy_band == "stable"

    def test_threshold_boundary_exact_is_stable(self):
        # Invariante: entropia == threshold → estável (não caótico)
        engine = MutacoreEngine()
        profile = EnvironmentProfile(
            component_type="boundary",
            structural_entropy=ENTROPY_COMPLEXITY_THRESHOLD,
            syscall_footprint=(),
        )
        contract = engine.adapt_interface(profile)
        assert contract.entropy_band == "stable"
        assert contract.protocol == PROTOCOL_DETERMINISTIC_SYNC

    def test_adapt_accepts_mapping(self):
        engine = MutacoreEngine()
        contract = engine.adapt_interface(
            {"component_type": "mapping_dev", "structural_entropy": 6.0}
        )
        assert contract.protocol == PROTOCOL_ASYNC_STOCHASTIC
        assert contract.component_type == "mapping_dev"

    def test_contract_updates_active_state(self):
        engine = MutacoreEngine()
        assert engine.get_active_contract() is None
        assert engine.get_active_contract_dict() == {}

        contract = engine.adapt_interface(
            {"component_type": "x", "structural_entropy": 0.0}
        )
        assert engine.get_active_contract() == contract
        assert engine.get_active_contract_dict()["protocol"] == contract.protocol

    def test_invalid_profile_type_raises(self):
        engine = MutacoreEngine()
        with pytest.raises(TypeError):
            engine.adapt_interface("not a profile")

    def test_custom_threshold_respected(self):
        engine = MutacoreEngine(entropy_threshold=1.0)
        contract = engine.adapt_interface(
            {"component_type": "x", "structural_entropy": 2.0}
        )
        assert contract.entropy_band == "chaotic"

    def test_reset_clears_state(self):
        engine = MutacoreEngine()
        engine.adapt_interface({"component_type": "x", "structural_entropy": 9.0})
        engine.reset()
        assert engine.get_active_contract() is None


# ------------------------------------------------------------
# Testes: Loop homeostático
# ------------------------------------------------------------
class TestHomeostaticLoop:
    def test_runs_fixed_cycles(self):
        engine = MutacoreEngine()
        streams = [
            make_stream([0, 1, 2, 3], detected_type="dev_a"),
            make_stream([5, 5, 5, 5], detected_type="dev_b"),
        ]
        harnesses = asyncio.run(engine.run(iter(streams)))
        assert len(harnesses) == 2
        # Contrato final reflete o último componente
        assert engine.get_active_contract().component_type == "dev_b"

    def test_max_cycles_limit(self):
        engine = MutacoreEngine()
        streams = [make_stream([i, i + 1]) for i in range(10)]
        harnesses = asyncio.run(engine.run(iter(streams), max_cycles=3))
        assert len(harnesses) == 3

    def test_async_iterator_source(self):
        engine = MutacoreEngine()

        async def agen():
            yield make_stream([0, 1], detected_type="async_dev")
            yield make_stream([1, 1], detected_type="async_dev2")

        harnesses = asyncio.run(engine.run(agen()))
        assert len(harnesses) == 2

    def test_harness_isolation_on_spawn_failure(self):
        # Falha no harness NÃO propaga para o núcleo
        engine = MutacoreEngine()

        def exploding_spawn(contract):
            raise RuntimeError("harness boom")

        engine.spawn_harness = exploding_spawn  # type: ignore[assignment]

        streams = [make_stream([0, 1])]
        harnesses = asyncio.run(engine.run(iter(streams)))
        assert harnesses == []  # falha contida
        # Núcleo continua operacional
        assert engine.get_active_contract() is not None

    def test_core_failure_propagates(self):
        # Falha na leitura REA é do núcleo — deve propagar
        engine = MutacoreEngine()
        bad_streams = [make_stream([0, 1]), {"missing": "fields"}]
        with pytest.raises(ValueError, match="obrigatórios"):
            asyncio.run(engine.run(iter(bad_streams)))

    def test_harness_lifecycle_ids(self):
        engine = MutacoreEngine()
        streams = [make_stream([0, 1]) for _ in range(3)]
        harnesses = asyncio.run(engine.run(iter(streams)))
        ids = [h.harness_id for h in harnesses]
        assert ids == ["harness-0001", "harness-0002", "harness-0003"]
        harnesses[0].close()
        assert harnesses[0].status == "closed"

    def test_empty_stream_no_cycles(self):
        engine = MutacoreEngine()
        harnesses = asyncio.run(engine.run(iter([])))
        assert harnesses == []
        assert engine.get_active_contract() is None

    def test_contract_transitions_between_cycles(self):
        # Componente caótico seguido de estável muda o contrato ativo
        engine = MutacoreEngine()
        streams = [
            make_stream(high_entropy_signals(), detected_type="chaos"),
            make_stream(low_entropy_signals(), detected_type="calm"),
        ]
        asyncio.run(engine.run(iter(streams)))
        assert engine.get_active_contract().entropy_band == "stable"

        engine.reset()
        streams_rev = [
            make_stream(low_entropy_signals(), detected_type="calm"),
            make_stream(high_entropy_signals(), detected_type="chaos"),
        ]
        asyncio.run(engine.run(iter(streams_rev)))
        assert engine.get_active_contract().entropy_band == "chaotic"


# ------------------------------------------------------------
# Testes: Contratos (dataclasses)
# ------------------------------------------------------------
class TestContracts:
    def test_rea_stream_from_mapping_defaults(self):
        s = ReaStream.from_mapping(
            {"detected_type": "d", "signals": [1], "syscalls": []}
        )
        assert s.memory_signature == ""
        assert s.entropy_estimate is None

    def test_interface_contract_is_frozen(self):
        c = InterfaceContract(
            protocol=PROTOCOL_DETERMINISTIC_SYNC,
            ui_mode="Rich_Terminal_Glyphs",
            buffer_size=BUFFER_SIZE_SYNC,
            component_type="d",
            entropy_band="stable",
        )
        with pytest.raises(Exception):
            c.protocol = "hacked"  # type: ignore[misc]

    def test_contract_dict_keys(self):
        c = InterfaceContract(
            protocol="P",
            ui_mode="U",
            buffer_size=1024,
            component_type="d",
            entropy_band="stable",
        )
        assert set(c.to_dict()) == {
            "protocol",
            "ui_mode",
            "buffer_size",
            "component_type",
            "entropy_band",
        }

    def test_rea_stream_rejects_empty_signals(self):
        with pytest.raises(ValueError, match="vazio"):
            ReaStream.from_mapping(
                {"detected_type": "d", "signals": [], "syscalls": []}
            )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
