# src/python/__init__.py
"""SYMBIOTA Python package — MUTACORE core, Hodge automation, numerical validation."""

__version__ = "0.1.0"
__author__ = "IA RESEARCH SYMBIOTA"

from .hodge_automation import HodgeBlockTester
from .mutacore_engine import (
    EnvironmentProfile,
    InterfaceContract,
    MutacoreEngine,
    ReaStream,
)

__all__ = [
    "HodgeBlockTester",
    "MutacoreEngine",
    "ReaStream",
    "EnvironmentProfile",
    "InterfaceContract",
]