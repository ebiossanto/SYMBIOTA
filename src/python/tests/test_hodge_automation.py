# Testes adicionais para hodge_automation
# src/python/tests/test_hodge_automation.py

import pytest
import numpy as np
import sys
import os

# Adiciona src/python ao path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from hodge_automation import HodgeBlockTester


class TestHodgeBlockTester:
    """Testes para a classe HodgeBlockTester."""

    def test_valid_matrix_passes(self):
        """Matriz Hodge válida deve passar na verificação."""
        tester = HodgeBlockTester(dimension=4)
        mat = tester.generate_hodge_matrix()
        assert tester.verify_orthogonal_decomposition(mat)

    def test_invalid_matrix_fails(self):
        """Matriz com blocos fora da diagonal não-nulos deve falhar."""
        tester = HodgeBlockTester(dimension=4)
        mat = tester.generate_hodge_matrix()
        # Quebra ortogonalidade no bloco superior-direito
        mat[0, 4] = 1.0
        mat[1, 5] = 0.5
        assert not tester.verify_orthogonal_decomposition(mat)

    def test_invalid_matrix_lower_block_fails(self):
        """Matriz com bloco inferior-esquerdo não-nulo deve falhar."""
        tester = HodgeBlockTester(dimension=4)
        mat = tester.generate_hodge_matrix()
        mat[4, 0] = 1.0
        mat[5, 1] = -0.3
        assert not tester.verify_orthogonal_decomposition(mat)

    @pytest.mark.parametrize("dim", [1, 2, 3, 4, 5, 8, 16, 32])
    def test_various_dimensions(self, dim):
        """Testa várias dimensões de matriz."""
        tester = HodgeBlockTester(dimension=dim)
        mat = tester.generate_hodge_matrix()
        assert tester.verify_orthogonal_decomposition(mat)
        # Verifica shape correto
        assert mat.shape == (2 * dim, 2 * dim)

    def test_deterministic_with_seed(self):
        """Com seed fixa, matriz deve ser determinística."""
        tester1 = HodgeBlockTester(dimension=4)
        tester2 = HodgeBlockTester(dimension=4)
        
        # Sem seed, são diferentes (random)
        mat1 = tester1.generate_hodge_matrix()
        mat2 = tester2.generate_hodge_matrix()
        # Podem ser iguais por acaso, mas muito improvável
        
        # Com seed fixa
        np.random.seed(42)
        mat_a = tester1.generate_hodge_matrix()
        np.random.seed(42)
        mat_b = tester2.generate_hodge_matrix()
        assert np.array_equal(mat_a, mat_b)

    def test_block_structure(self):
        """Verifica estrutura de blocos da matriz gerada."""
        tester = HodgeBlockTester(dimension=3)
        mat = tester.generate_hodge_matrix()
        
        half = 3
        # Blocos diagonais: não-nulos (aleatórios)
        b11 = mat[0:half, 0:half]
        b22 = mat[half:2*half, half:2*half]
        assert not np.allclose(b11, 0)
        assert not np.allclose(b22, 0)
        
        # Blocos fora da diagonal: zeros
        b12 = mat[0:half, half:2*half]
        b21 = mat[half:2*half, 0:half]
        assert np.allclose(b12, 0, atol=1e-10)
        assert np.allclose(b21, 0, atol=1e-10)

    def test_tolerance_boundary(self):
        """Testa comportamento no limite da tolerância."""
        tester = HodgeBlockTester(dimension=2)
        mat = tester.generate_hodge_matrix()
        
        # Exatamente no limite atol=1e-7 deve passar
        mat[0, 2] = 1e-7
        assert tester.verify_orthogonal_decomposition(mat)
        
        # Ligeiramente acima deve falhar
        mat[0, 2] = 1.1e-7
        assert not tester.verify_orthogonal_decomposition(mat)

    def test_main_function_success(self, capsys):
        """Testa função main (script completo) retorna sucesso."""
        # Simula execução do script
        tester = HodgeBlockTester(dimension=4)
        hodge_mat = tester.generate_hodge_matrix()
        is_valid = tester.verify_orthogonal_decomposition(hodge_mat)
        assert is_valid is True

    def test_symmetric_properties(self):
        """Testa propriedades de simetria esperadas."""
        tester = HodgeBlockTester(dimension=4)
        mat = tester.generate_hodge_matrix()
        
        # A matriz Hodge em bloco diagonal não é simétrica em geral
        # (blocos são aleatórios independentes)
        # Mas a estrutura de zeros é simétrica
        half = 4
        assert np.array_equal(mat[0:half, half:8], mat[half:8, 0:half].T * 0)  # ambos zeros


class TestHodgeNumericalStability:
    """Testes de estabilidade numérica."""

    def test_small_dimension_stability(self):
        """Dimensões pequenas devem ser numericamente estáveis."""
        for dim in [1, 2, 3]:
            tester = HodgeBlockTester(dimension=dim)
            for _ in range(100):
                mat = tester.generate_hodge_matrix()
                assert tester.verify_orthogonal_decomposition(mat)

    def test_large_dimension_no_overflow(self):
        """Dimensões maiores não devem causar overflow."""
        tester = HodgeBlockTester(dimension=64)
        mat = tester.generate_hodge_matrix()
        assert tester.verify_orthogonal_decomposition(mat)
        assert not np.any(np.isnan(mat))
        assert not np.any(np.isinf(mat))

    def test_repeated_generation_consistency(self):
        """Gerações repetidas devem ser consistentes na estrutura."""
        tester = HodgeBlockTester(dimension=8)
        for _ in range(50):
            mat = tester.generate_hodge_matrix()
            assert tester.verify_orthogonal_decomposition(mat)
            assert mat.shape == (16, 16)


class TestEdgeCases:
    """Casos de borda."""

    def test_dimension_zero_raises(self):
        """Dimensão zero deve falhar apropriadamente."""
        with pytest.raises(Exception):
            tester = HodgeBlockTester(dimension=0)
            tester.generate_hodge_matrix()

    def test_negative_dimension_raises(self):
        """Dimensão negativa deve falhar."""
        with pytest.raises(Exception):
            tester = HodgeBlockTester(dimension=-1)
            tester.generate_hodge_matrix()

    def test_verify_with_wrong_shape(self):
        """Verificação com matriz formato errado."""
        tester = HodgeBlockTester(dimension=4)
        # Matriz não quadrada
        wrong_mat = np.random.randn(8, 10)
        with pytest.raises(Exception):
            tester.verify_orthogonal_decomposition(wrong_mat)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])