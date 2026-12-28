"""Generation-wide packet arithmetic over GF(256)."""

import galois
import numpy as np

gf = galois.GF(2**8)


def get_random_GF_matrix(n, m):
    """Make m combinations of n packets, decodable in the absence of loss."""
    if not 1 <= n <= m:
        raise ValueError("expected 1 <= generation size <= coded packet count")
    while True:
        matrix = gf.Random((m, n))
        if np.all(np.any(matrix, axis=1)) and np.linalg.matrix_rank(matrix[:n]) == n:
            return matrix


def get_GF_array(a):
    # bytes objects are opaque scalars to NumPy. Expose one field element per byte.
    if isinstance(a, (tuple, list)) and a and isinstance(a[0], bytes):
        a = [np.frombuffer(row, dtype=np.uint8) for row in a]
    return gf(a)


def get_GF_matrix(m):
    return get_GF_array(m)


def mul_GF_matrix_and_vector(m, P):
    return get_GF_matrix(m) @ get_GF_array(P)


def find_inverse_matrix(m):
    return np.linalg.inv(get_GF_matrix(m))


def _matrix(rows, height, width):
    matrix = get_GF_array(rows)
    if matrix.shape != (height, width):
        raise ValueError(f"expected shape {(height, width)}, got {matrix.shape}")
    return matrix


def code_packets(matrix, packets, gen_size, coded_packets_size, packet_size):
    coefficients = _matrix(matrix, coded_packets_size, gen_size)
    source = _matrix(packets, gen_size, packet_size)
    return coefficients @ source


def decode_packets(matrix, packets, gen_size, packet_size):
    coefficients = _matrix(matrix, gen_size, gen_size)
    symbols = _matrix(packets, gen_size, packet_size)
    return np.linalg.solve(coefficients, symbols)


def independent_rows(matrix):
    """Pivot columns of the transpose identify independent input rows."""
    reduced = get_GF_matrix(matrix).T.row_reduce()
    return [np.flatnonzero(row)[0] for row in reduced if np.any(row)]
