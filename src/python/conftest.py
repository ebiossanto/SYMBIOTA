# src/python/conftest.py
"""Configuração global do pytest para SYMBIOTA."""

import numpy as np
import pytest

# Seed global para reprodutibilidade
@pytest.fixture(autouse=True)
def set_random_seed():
    """Define seed fixa para cada teste."""
    np.random.seed(42)
    yield
    # Reset após cada teste
    np.random.seed(None)

# Configurações de tolerância numérica
NUMERICAL_TOLERANCE = 1e-7
FLOAT_TOLERANCE = 1e-10