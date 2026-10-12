# hodge_automation.py
import numpy as np
import sys

class HodgeBlockTester:
    def __init__(self, dimension: int):
        self.dim = dimension
        
    def generate_block(self):
        return np.random.randn(self.dim, self.dim)

    def generate_hodge_matrix(self):
        return np.block([
            [self.generate_block(), np.zeros((self.dim, self.dim))],
            [np.zeros((self.dim, self.dim)), self.generate_block()]
        ])

    def verify_orthogonal_decomposition(self, matrix: np.ndarray) -> bool:
        size = matrix.shape[0]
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
