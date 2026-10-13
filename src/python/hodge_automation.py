# hodge_automation.py
import numpy as np
import numpy.typing as npt
import sys


class HodgeBlockTester:
    """Validador de decomposição ortogonal em blocos de Hodge.

    Uma matriz Hodge válida em bloco diagonal tem a forma:
        [[B11,   0 ],
         [0 ,   B22]]

    A verificação confirma que os blocos fora da diagonal estão dentro
    da tolerância numérica (atol), suportando resíduos de ponto flutuante.
    """

    def __init__(self, dimension: int):
        if not isinstance(dimension, int) or isinstance(dimension, bool):
            raise ValueError(f"dimension deve ser int, recebido: {type(dimension).__name__}")
        if dimension < 1:
            raise ValueError(f"dimension deve ser >= 1, recebido: {dimension}")
        self.dim = dimension

    def generate_block(self) -> npt.NDArray[np.float64]:
        return np.random.randn(self.dim, self.dim)

    def generate_hodge_matrix(self) -> npt.NDArray[np.float64]:
        return np.block([
            [self.generate_block(), np.zeros((self.dim, self.dim))],
            [np.zeros((self.dim, self.dim)), self.generate_block()]
        ])

    def verify_orthogonal_decomposition(self, matrix: npt.NDArray[np.float64]) -> bool:
        """Verifica ortogonalidade dos blocos fora da diagonal.

        Raises:
            ValueError: se a matriz não for quadrada de dimensão par.
        """
        if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
            raise ValueError(
                f"matriz deve ser quadrada 2D, recebido shape: {matrix.shape}"
            )
        size = matrix.shape[0]
        if size % 2 != 0:
            raise ValueError(
                f"matriz Hodge requer dimensão par, recebido: {size}"
            )
        half = size // 2
        b12 = matrix[0:half, half:size]
        b21 = matrix[half:size, 0:half]
        return np.allclose(b12, 0, atol=1e-7) and np.allclose(b21, 0, atol=1e-7)


if __name__ == "__main__":
    tester = HodgeBlockTester(dimension=4)
    hodge_mat = tester.generate_hodge_matrix()
    is_valid = tester.verify_orthogonal_decomposition(hodge_mat)
    if not is_valid:
        sys.exit(1)
    print("Sucesso")
