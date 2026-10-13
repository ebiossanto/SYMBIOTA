"""mutacore_engine.py — Núcleo Vôlo-Adaptativo do MUTACORE.

Implementa o loop de controle homeostático e metabólico que lê assinaturas
ambientais via REA (Engenharia Reversa) e adapta o contrato de interface
em tempo de execução, sem reinicialização.

Invariantes (ver docs/CONTINUITY.md):
    - entropia > ENTROPY_COMPLEXITY_THRESHOLD → protocolo assíncrono estocástico
    - entropia <= ENTROPY_COMPLEXITY_THRESHOLD → protocolo determinístico síncrono
    - falha em um harness NÃO propaga para o núcleo (isolamento)
    - state_space_dimension = 6 (dimensão padrão base laboratorial)
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable, Mapping, Optional, Sequence, Union

import numpy as np
from numpy.typing import NDArray

logger = logging.getLogger(__name__)

# ------------------------------------------------------------
# Constantes do modelo laboratorial (docs/SYMBIOTA.md)
# ------------------------------------------------------------
DEFAULT_STATE_SPACE_DIMENSION: int = 6
ENTROPY_COMPLEXITY_THRESHOLD: float = 4.5

PROTOCOL_ASYNC_STOCHASTIC: str = "Asynchronous_Stochastic_Relaxation"
PROTOCOL_DETERMINISTIC_SYNC: str = "Deterministic_Sync_Harness"

UI_MODE_MINIMALIST: str = "Minimalist_Terminal_Matrix"
UI_MODE_RICH: str = "Rich_Terminal_Glyphs"

BUFFER_SIZE_ASYNC: int = 4096
BUFFER_SIZE_SYNC: int = 1024


# ------------------------------------------------------------
# Estruturas de dados (contratos)
# ------------------------------------------------------------
@dataclass(frozen=True)
class ReaStream:
    """Contrato de dados do stream REA (entrada do Sensor Layer).

    Campos obrigatórios: detected_type, signals, syscalls.
    Campos opcionais: memory_signature, entropy_estimate.
    """

    detected_type: str
    signals: Sequence[int]
    syscalls: Sequence[str] = ()
    memory_signature: str = ""
    entropy_estimate: Optional[float] = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "ReaStream":
        """Valida e constrói um ReaStream a partir de um Mapping (JSON-like)."""
        if not isinstance(data, Mapping):
            raise TypeError(f"REA stream deve ser Mapping, recebido: {type(data).__name__}")
        required = ("detected_type", "signals", "syscalls")
        missing = [k for k in required if k not in data]
        if missing:
            raise ValueError(f"REA stream ausente campos obrigatórios: {missing}")
        signals = list(data["signals"])
        if not signals:
            raise ValueError("REA stream 'signals' não pode ser vazio")
        return cls(
            detected_type=str(data["detected_type"]),
            signals=[int(s) for s in signals],
            syscalls=[str(s) for s in data["syscalls"]],
            memory_signature=str(data.get("memory_signature", "")),
            entropy_estimate=data.get("entropy_estimate"),
        )


@dataclass(frozen=True)
class EnvironmentProfile:
    """Perfil ambiental extraído do stream REA pelo Núcleo Abstrato."""

    component_type: str
    structural_entropy: float
    syscall_footprint: Sequence[str]
    memory_signature: str = ""
    state_space_dimension: int = DEFAULT_STATE_SPACE_DIMENSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "component_type": self.component_type,
            "structural_entropy": self.structural_entropy,
            "syscall_footprint": list(self.syscall_footprint),
            "memory_signature": self.memory_signature,
            "state_space_dimension": self.state_space_dimension,
        }


@dataclass(frozen=True)
class InterfaceContract:
    """Contrato de interface ativo (Life-Harness de execução)."""

    protocol: str
    ui_mode: str
    buffer_size: int
    component_type: str
    entropy_band: str  # "chaotic" | "stable"

    def to_dict(self) -> dict[str, Any]:
        return {
            "protocol": self.protocol,
            "ui_mode": self.ui_mode,
            "buffer_size": self.buffer_size,
            "component_type": self.component_type,
            "entropy_band": self.entropy_band,
        }


@dataclass
class ActiveHarness:
    """Harness instanciado para um componente.

    `artifact` carrega o binding dinâmico gerado pelo
    RuntimeAdaptationEngine (Camada 3). Tipado como `Any` para evitar
    dependência circular entre mutacore_engine e runtime_adaptation —
    o contrato é duck-typing: qualquer binding com `source`/`methods`.
    """

    harness_id: str
    contract: InterfaceContract
    status: str = "spawning"
    artifact: Optional[Any] = None

    def close(self) -> None:
        self.status = "closed"
        if self.artifact is not None and hasattr(self.artifact, "close"):
            try:
                self.artifact.close()
            except Exception:
                logger.warning("[MUTACORE] falha ao fechar artifact do harness %s", self.harness_id)
        logger.debug("harness %s fechado", self.harness_id)


# ------------------------------------------------------------
# Núcleo
# ------------------------------------------------------------
class MutacoreEngine:
    """Motor de acoplamento universal vôlo-adaptativo.

    Opera em um loop homeostático: lê assinaturas ambientais (REA),
    adapta o contrato de interface e instancia harnesses isolados —
    tudo sem reinicialização do núcleo.
    """

    def __init__(
        self,
        state_space_dimension: int = DEFAULT_STATE_SPACE_DIMENSION,
        entropy_threshold: float = ENTROPY_COMPLEXITY_THRESHOLD,
        harness_factory: Optional[Callable[[InterfaceContract], ActiveHarness]] = None,
    ) -> None:
        if state_space_dimension < 1:
            raise ValueError(
                f"state_space_dimension deve ser >= 1, recebido: {state_space_dimension}"
            )
        self.state_space_dimension: int = state_space_dimension
        self.entropy_threshold: float = entropy_threshold
        self.active_interface_contract: Optional[InterfaceContract] = None
        self._harness_factory = harness_factory
        self._harness_counter: int = 0
        self._lock = asyncio.Lock()

    # --------------------------------------------------------
    # Camada 2: Núcleo Abstrato — leitura do ambiente via REA
    # --------------------------------------------------------
    @staticmethod
    def compute_structural_entropy(signals: Sequence[int]) -> float:
        """Entropia de Shannon (base 2) da distribuição dos sinais.

        Robusto a sinais negativos e não-contíguos (usa np.unique
        em vez de np.bincount). Retorna 0.0 para sinais homogêneos.
        """
        arr = np.asarray(list(signals), dtype=np.int64)
        if arr.size == 0:
            raise ValueError("signals não pode ser vazio")
        _, counts = np.unique(arr, return_counts=True)
        probabilities: NDArray[np.float64] = counts / arr.size
        nonzero = probabilities[probabilities > 0]
        entropy = -np.sum(nonzero * np.log2(nonzero))
        return float(entropy)

    def read_environment_via_rea(
        self,
        rea_stream: Union[ReaStream, Mapping[str, Any]],
    ) -> EnvironmentProfile:
        """Consome metadados do REA e determina o perfil do componente.

        Aceita ReaStream ou Mapping (JSON-like). Para Mapping, o campo
        opcional `entropy_estimate` é ignorado se presente — a entropia
        é sempre computada a partir de `signals` (fonte da verdade).
        """
        if isinstance(rea_stream, Mapping):
            stream = ReaStream.from_mapping(rea_stream)
        elif isinstance(rea_stream, ReaStream):
            stream = rea_stream
            if not stream.signals:
                raise ValueError("ReaStream.signals não pode ser vazio")
        else:
            raise TypeError(
                f"rea_stream deve ser ReaStream ou Mapping, recebido: {type(rea_stream).__name__}"
            )

        entropy = self.compute_structural_entropy(stream.signals)

        profile = EnvironmentProfile(
            component_type=stream.detected_type,
            structural_entropy=entropy,
            syscall_footprint=tuple(stream.syscalls),
            memory_signature=stream.memory_signature,
            state_space_dimension=self.state_space_dimension,
        )
        logger.info(
            "[MUTACORE] Perfil REA: tipo=%s entropia=%.4f syscalls=%d",
            profile.component_type,
            profile.structural_entropy,
            len(profile.syscall_footprint),
        )
        return profile

    # --------------------------------------------------------
    # Camada 3: Interface Harness — adaptação sem recompilar
    # --------------------------------------------------------
    def adapt_interface(
        self,
        environment_profile: Union[EnvironmentProfile, Mapping[str, Any]],
    ) -> InterfaceContract:
        """Modifica o Harness de execução sem recompilar o núcleo.

        Seleção de protocolo por banda de entropia estrutural:
            entropia > threshold → ambiente caótico → assíncrono estocástico
            entropia <= threshold → ambiente estável → determinístico síncrono
        """
        profile = self._coerce_profile(environment_profile)
        entropy = profile.structural_entropy

        if entropy > self.entropy_threshold:
            contract = InterfaceContract(
                protocol=PROTOCOL_ASYNC_STOCHASTIC,
                ui_mode=UI_MODE_MINIMALIST,
                buffer_size=BUFFER_SIZE_ASYNC,
                component_type=profile.component_type,
                entropy_band="chaotic",
            )
        else:
            contract = InterfaceContract(
                protocol=PROTOCOL_DETERMINISTIC_SYNC,
                ui_mode=UI_MODE_RICH,
                buffer_size=BUFFER_SIZE_SYNC,
                component_type=profile.component_type,
                entropy_band="stable",
            )

        self.active_interface_contract = contract
        logger.info(
            "[MUTACORE] Interface adaptada para protocolo: %s (banda=%s, buffer=%d)",
            contract.protocol,
            contract.entropy_band,
            contract.buffer_size,
        )
        return contract

    # --------------------------------------------------------
    # Camada 3 (stub): Life-Harness — isolamento por componente
    # --------------------------------------------------------
    def spawn_harness(self, contract: InterfaceContract) -> ActiveHarness:
        """Instancia um harness isolado para o contrato ativo.

        Se `harness_factory` foi injetado (ex.: RuntimeAdaptationEngine),
        o harness carrega o binding dinâmico gerado (Camada 3).

        O harness é logicamente isolado: falhas aqui NÃO devem
        propagar para o núcleo MUTACORE (tratado no loop).
        """
        if self._harness_factory is not None:
            try:
                produced = self._harness_factory(contract)
            except Exception:
                logger.exception("[MUTACORE] factory de harness falhou")
                raise
            self._harness_counter += 1
            harness = self._finalize_harness(produced, contract)
            logger.info(
                "[MUTACORE] Harness %s ativo (protocolo=%s, artifact=%s)",
                harness.harness_id,
                contract.protocol,
                type(harness.artifact).__name__ if harness.artifact else "nenhum",
            )
            return harness

        self._harness_counter += 1
        harness = self._finalize_harness(ActiveHarness(harness_id="", contract=contract), contract)
        logger.info(
            "[MUTACORE] Harness %s ativo (protocolo=%s)",
            harness.harness_id,
            contract.protocol,
        )
        return harness

    def _finalize_harness(
        self, harness: ActiveHarness, contract: InterfaceContract
    ) -> ActiveHarness:
        """Normaliza harness produzido (interno ou por factory)."""
        harness.harness_id = f"harness-{self._harness_counter:04d}"
        harness.contract = contract
        harness.status = "active"
        return harness

    # --------------------------------------------------------
    # Loop homeostático
    # --------------------------------------------------------
    async def run(
        self,
        rea_stream_iter: Union[
            AsyncIterator[Union[ReaStream, Mapping[str, Any]]],
            Any,
        ],
        *,
        max_cycles: Optional[int] = None,
        cycle_delay: float = 0.0,
    ) -> list[ActiveHarness]:
        """Loop de controle homeostático e metabólico.

        Para cada sinal de componente:
            1. lê o perfil ambiental via REA
            2. adapta o contrato de interface (sem reiniciar)
            3. instancia um harness isolado

        Falhas de harness são contidas (isolamento) e o loop continua.
        Retorna a lista de harnesses instanciados no ciclo.
        """
        harnesses: list[ActiveHarness] = []
        cycles = 0

        async for rea_stream in _aiter(rea_stream_iter):
            if max_cycles is not None and cycles >= max_cycles:
                break
            cycles += 1

            # 1. Ler ambiente (falha aqui É do núcleo — propaga)
            profile = self.read_environment_via_rea(rea_stream)

            # 2. Adaptar interface (falha aqui É do núcleo — propaga)
            async with self._lock:
                contract = self.adapt_interface(profile)

            # 3. Instanciar harness isolado (falha aquí NÃO propaga)
            try:
                harness = self.spawn_harness(contract)
                harnesses.append(harness)
            except Exception:
                logger.exception(
                    "[MUTACORE] Falha contida no harness — núcleo preservado"
                )

            if cycle_delay > 0:
                await asyncio.sleep(cycle_delay)

        logger.info("[MUTACORE] Loop encerrado após %d ciclo(s)", cycles)
        return harnesses

    # --------------------------------------------------------
    # Acessores / utilidades
    # --------------------------------------------------------
    def get_active_contract(self) -> Optional[InterfaceContract]:
        """Contrato de interface ativo (None antes do primeiro ciclo)."""
        return self.active_interface_contract

    def get_active_contract_dict(self) -> dict[str, Any]:
        """Contrato ativo como dicionário ({} se nenhum ciclo ocorreu)."""
        if self.active_interface_contract is None:
            return {}
        return self.active_interface_contract.to_dict()

    def reset(self) -> None:
        """Reseta o estado do núcleo (novo ecossistema)."""
        self.active_interface_contract = None
        self._harness_counter = 0

    # --------------------------------------------------------
    # Internos
    # --------------------------------------------------------
    def _coerce_profile(
        self,
        environment_profile: Union[EnvironmentProfile, Mapping[str, Any]],
    ) -> EnvironmentProfile:
        if isinstance(environment_profile, EnvironmentProfile):
            return environment_profile
        if isinstance(environment_profile, Mapping):
            missing = [
                k
                for k in ("component_type", "structural_entropy")
                if k not in environment_profile
            ]
            if missing:
                raise ValueError(f"Profile Mapping ausente campos: {missing}")
            return EnvironmentProfile(
                component_type=str(environment_profile["component_type"]),
                structural_entropy=float(environment_profile["structural_entropy"]),
                syscall_footprint=tuple(environment_profile.get("syscall_footprint", [])),
                memory_signature=str(environment_profile.get("memory_signature", "")),
                state_space_dimension=int(
                    environment_profile.get(
                        "state_space_dimension", self.state_space_dimension
                    )
                ),
            )
        raise TypeError(
            "environment_profile deve ser EnvironmentProfile ou Mapping, "
            f"recebido: {type(environment_profile).__name__}"
        )


async def _aiter(source: Any) -> AsyncIterator[Any]:
    """Normaliza iteráveis síncronos e assíncronos para async iteration."""
    if hasattr(source, "__aiter__"):
        async for item in source:
            yield item
    else:
        for item in source:
            yield item
