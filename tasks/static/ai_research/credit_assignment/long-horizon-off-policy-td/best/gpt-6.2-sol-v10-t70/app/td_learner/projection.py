"""Occupancy-weighted sparse linear regression on the model's action values."""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import lsqr, spsolve


def fit(features: sparse.csr_matrix, scale: np.ndarray, index: np.ndarray,
        value: np.ndarray, count: np.ndarray, target: np.ndarray, prior: np.ndarray) -> np.ndarray:
    """Diagonal solve, small ridge solve, or a warm residual least-squares solve."""
    scale = np.where(scale > 0, scale, 1.0)
    if index.shape[-1] == 1:
        index = index.ravel()
        normalized = value.ravel() / scale[index]
        weighted = count * normalized
        numerator = np.bincount(index, weights=weighted * target, minlength=prior.size)
        denom = np.bincount(index, weights=weighted * normalized, minlength=prior.size)
        return np.divide(numerator, denom, out=np.zeros_like(prior), where=denom > 0) / scale

    visited = count > 0
    observations = count.sum()
    row_scale = np.sqrt(count[visited] / observations)
    design = features[visited]
    design.data *= np.repeat(row_scale, np.diff(design.indptr)) / scale[design.indices]
    rhs = row_scale * target[visited]
    ridge = 0.001 / observations
    if prior.size <= 512:
        gram = (design.T @ design).tocsc()
        gram.setdiag(gram.diagonal() + ridge)
        coordinate = spsolve(gram, design.T @ rhs, use_umfpack=False)
    else:
        coordinate = scale * prior
        change = lsqr(design, rhs - design @ coordinate, damp=np.sqrt(ridge),
                      atol=0.0, btol=0.0, conlim=0.0, iter_lim=24)[0]
        coordinate = coordinate + change
    return coordinate / scale
