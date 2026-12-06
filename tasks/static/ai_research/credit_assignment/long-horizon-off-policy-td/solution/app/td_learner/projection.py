"""Behavior-weighted linear readout, with no projection inside planning."""

from __future__ import annotations

import numpy as np
from scipy import linalg, sparse


def fit(index: np.ndarray, features: np.ndarray, weights: np.ndarray, labels: np.ndarray,
        previous: np.ndarray) -> np.ndarray:
    dim = previous.size
    if index.shape[1] == 1:
        cols = index[:, 0]
        vals = features[:, 0]
        diagonal = np.bincount(cols, weights=weights * vals**2, minlength=dim)
        rhs = np.bincount(cols, weights=weights * vals * labels, minlength=dim)
        return np.divide(rhs, diagonal, out=np.zeros(dim), where=diagonal > 0.0)

    weights = weights / weights.sum()
    nrows, slots = index.shape
    matrix = sparse.csr_matrix((features.ravel(), index.ravel(),
                                np.arange(0, (nrows + 1) * slots, slots)), shape=(nrows, dim), copy=True)
    matrix.sum_duplicates()
    matrix.eliminate_zeros()
    transpose = matrix.T.tocsr()
    diagonal = np.asarray(matrix.power(2).T @ weights)
    ridge = 1e-8 * float(diagonal.mean())
    if ridge == 0.0:
        return np.zeros(dim, dtype=np.float64)
    rhs = transpose @ (weights * labels)
    if dim <= 768:
        gram = (transpose @ matrix.multiply(weights[:, None]).tocsr()).toarray()
        gram.flat[::dim + 1] += ridge
        return linalg.solve(gram, rhs, assume_a="pos", check_finite=False)

    def multiply(vector: np.ndarray) -> np.ndarray:
        return transpose @ (weights * (matrix @ vector)) + ridge * vector

    theta = previous.copy()
    residual = rhs - multiply(theta)
    preconditioned = residual / (diagonal + ridge)
    direction = preconditioned.copy()
    energy = float(np.dot(residual, preconditioned))
    tolerance = 5e-13 * np.linalg.norm(rhs)
    iterations = min(64, max(4, 12_000_000 // max(1, matrix.nnz)))
    for iteration in range(iterations):
        if energy <= 0.0 or (iteration and np.linalg.norm(residual) <= tolerance):
            break
        image = multiply(direction)
        curvature = float(np.dot(direction, image))
        if curvature <= 0.0:
            break
        step = energy / curvature
        theta += step * direction
        residual -= step * image
        preconditioned = residual / (diagonal + ridge)
        updated = float(np.dot(residual, preconditioned))
        direction = preconditioned + (updated / energy) * direction
        energy = updated
    return theta
