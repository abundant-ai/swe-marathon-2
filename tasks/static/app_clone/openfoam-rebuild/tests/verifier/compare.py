"""Compares output with the expected output.

Text is compared exactly. Integers must be equal. Any other number may differ by max(tolerance
for its path, one unit in the last digit printed by OpenFOAM, at most one in the sixth
significant digit in exponent form); binary numbers by a relative 1e-12. Files the reader cannot interpret
must be identical byte for byte. With calibrating=True nothing is
judged: the largest difference per path is recorded instead.
"""

from __future__ import annotations

import itertools
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

import numpy as np

from . import foamfile as ff
from . import normalise as N

_NUM = re.compile(
    r"(?<![\w.])[-+]?(?:\d+\.\d+|\d+\.(?=[eE][+-]?\d+)|\.\d+|\d+)(?:[eE][+-]?\d+)?(?![\w]|\.(?:[\w.]))"
)
_PROC_MESH_LEVEL_REL = re.compile(
    r"^(?P<base>(?:.+/)?)"
    r"(?P<proc>processor\d+)/"
    r"(?P<subpath>(?:.+/)?polyMesh)/"
    r"(?P<kind>point|cell)Level(?P<gz>\.gz)?$"
)
_COLLAPSE_MIN_SIZE = 8
_COLLAPSE_MIN_SIG_COUNT = 4
_COLLAPSE_SIG_REL = 1e-6
_COLLAPSE_MIN_L1_RATIO = 0.5
_COLLAPSE_MAX_L1_RATIO = 2.0
_COLLAPSE_MIN_L2_RATIO = 0.5
_COLLAPSE_MAX_L2_RATIO = 2.0
_COLLAPSE_MIN_SIG_RATIO = 0.25
_COLLAPSE_MIN_GOLD_STD = 1e-9
_COLLAPSE_NOISE_UNIT_MULT = 2.0
_COLLAPSE_MIN_STD_RATIO = 0.05
_COLLAPSE_MIN_COMP_ROWS = 16
_COLLAPSE_MIN_COMP_STD_RATIO = 0.25
_COLLAPSE_MIN_GOLD_SMIN = 0.35
_COLLAPSE_MIN_SMIN_RATIO = 0.25
_COLLAPSE_MAX_STD_RATIO = 2.5
_COLLAPSE_MIN_CORR_SIZE = 32
_COLLAPSE_MIN_CORR = -0.75
_SPARSE_INDEX_SEP = "@"
_SPARSE_AXIS_PART = r"\d+(?:\.\.\d+)?"
_SPARSE_INDEX_RE = re.compile(
    rf"^(?P<base>.*)@(?P<idx>{_SPARSE_AXIS_PART}(?:,{_SPARSE_AXIS_PART})*)$"
)
_MAX_SPARSE_SPREADS = 4096
_BUCKET_ZERO = -(1 << 30)
_BUCKET_INF = 1 << 30
_BINARY_REL = 1e-12
MAX_REPORTED = 20
MAX_CANDIDATE_FOAM_BYTES = 512 << 20
MIN_CANDIDATE_CAP_BYTES = 16 << 20


def _candidate_cap(ref_size: int) -> int:
    """Upper bound on candidate file size relative to the trusted reference size."""
    if ref_size >= MAX_CANDIDATE_FOAM_BYTES:
        return max(ref_size * 2, MAX_CANDIDATE_FOAM_BYTES)
    return min(MAX_CANDIDATE_FOAM_BYTES, max(MIN_CANDIDATE_CAP_BYTES, 16 * ref_size))


def _count_nodes(node: Any) -> int:
    """Approximate token/element count of a trusted parsed FoamFile tree."""
    if isinstance(node, ff.Arr):
        return 1 + int(node.data.size)
    if isinstance(node, ff.Dict):
        return 1 + sum(
            1 + sum(_count_nodes(x) for x in vals) for _, vals in node.entries
        )
    if isinstance(node, ff.Seq):
        return 1 + sum(_count_nodes(x) for x in node.items)
    return 1


@dataclass
class Result:
    mismatches: list = field(default_factory=list)  # human-readable, first MAX_REPORTED
    n_mismatches: int = 0
    spreads: dict = field(default_factory=dict)  # path -> largest |expected - other|
    int_paths: set = field(
        default_factory=set
    )  # paths whose differing values are integers

    @property
    def ok(self) -> bool:
        return self.n_mismatches == 0

    def fail(self, path: str, msg: str):
        self.n_mismatches += 1
        if len(self.mismatches) < MAX_REPORTED:
            self.mismatches.append(f"{path}: {msg}")

    def spread(self, path: str, d: float):
        if d > 0:
            self.spreads[path] = max(self.spreads.get(path, 0.0), d)


SparseSpec = tuple[int | tuple[int, int], ...]
SparseTolMap = dict[str, list[tuple[SparseSpec, float]]]


def _parse_sparse_spec(spec: str) -> SparseSpec | None:
    """Parse an index or inclusive-range axis spec (`i`, `lo..hi`, `lo..hi,col`)."""
    if not spec:
        return None
    axes: list[int | tuple[int, int]] = []
    for part in spec.split(","):
        if ".." in part:
            lo_s, sep, hi_s = part.partition("..")
            if not sep or not lo_s.isdigit() or not hi_s.isdigit():
                return None
            lo, hi = int(lo_s), int(hi_s)
            if lo > hi:
                return None
            axes.append((lo, hi))
        elif part.isdigit():
            axes.append(int(part))
        else:
            return None
    return tuple(axes)


def _index_sparse_tols(tols: Mapping[str, float]) -> SparseTolMap:
    """Group per-index and contiguous-run overrides (`<path>@i`, `<path>@a..b[,j]`) by base path."""
    indexed: SparseTolMap = {}
    for key, val in tols.items():
        if _SPARSE_INDEX_SEP not in key:
            continue
        m = _SPARSE_INDEX_RE.match(key)
        if not m:
            continue
        parsed = _parse_sparse_spec(m.group("idx"))
        if parsed is not None:
            indexed.setdefault(m.group("base"), []).append((parsed, float(val)))
    return indexed


def _to_numpy_index(
    spec: SparseSpec, shape: tuple[int, ...]
) -> tuple[int | slice, ...] | None:
    """Convert a parsed sparse spec to a validated NumPy index tuple for `shape`."""
    if len(spec) != len(shape):
        return None
    out: list[int | slice] = []
    for ax, dim in zip(spec, shape):
        if isinstance(ax, tuple):
            lo, hi = ax
            if lo < 0 or hi >= dim:
                return None
            out.append(slice(lo, hi + 1))
        else:
            if ax < 0 or ax >= dim:
                return None
            out.append(ax)
    return tuple(out)


def _get_sparse_overrides(
    path: str,
    shape: tuple[int, ...],
    tols: Mapping[str, float],
    sparse_tols: Mapping[str, list[tuple[SparseSpec, float]]] | None,
) -> list[tuple[tuple[int | slice, ...], float]]:
    """Return valid in-bounds (numpy_index, tol) overrides for `path`."""
    if sparse_tols is not None:
        raw = sparse_tols.get(path)
    elif tols:
        prefix = f"{path}{_SPARSE_INDEX_SEP}"
        raw = []
        for key, val in tols.items():
            if not key.startswith(prefix):
                continue
            parsed = _parse_sparse_spec(key[len(prefix) :])
            if parsed is not None:
                raw.append((parsed, float(val)))
    else:
        return []
    if not raw:
        return []
    out: list[tuple[tuple[int | slice, ...], float]] = []
    for spec, val in raw:
        np_idx = _to_numpy_index(spec, shape)
        if np_idx is not None:
            out.append((np_idx, val))
    return out


def _contiguous_runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Return inclusive (start, end) index runs where 1D boolean `mask` is True."""
    if not mask.size or not mask.any():
        return []
    padded = np.empty(mask.size + 2, dtype=np.int8)
    padded[0] = 0
    padded[1:-1] = mask
    padded[-1] = 0
    diffs = np.diff(padded)
    starts = np.flatnonzero(diffs == 1)
    ends = np.flatnonzero(diffs == -1) - 1
    return [(int(s), int(e)) for s, e in zip(starts, ends)]


def _equal_runs(col_d: np.ndarray) -> list[tuple[int, int]]:
    """Return inclusive (start, end) contiguous runs where `col_d > 0` has an identical value."""
    if not col_d.size:
        return []
    pos = col_d > 0
    if not pos.any():
        return []
    neq = np.flatnonzero(col_d[1:] != col_d[:-1]) + 1
    bounds = np.concatenate(([0], neq, [col_d.size]))
    return [(int(s), int(e) - 1) for s, e in itertools.pairwise(bounds) if bool(pos[s])]


def _emit_run(
    path: str,
    tail_suffix: str,
    start: int,
    end: int,
    col_d: np.ndarray,
    col_int: np.ndarray | None,
    mark_all_int: bool,
    res: Result,
) -> None:
    if start == end:
        k = f"{path}{_SPARSE_INDEX_SEP}{start}{tail_suffix}"
        res.spread(k, float(col_d[start]))
        if mark_all_int or (col_int is not None and bool(col_int[start])):
            res.int_paths.add(k)
        return
    k = f"{path}{_SPARSE_INDEX_SEP}{start}..{end}{tail_suffix}"
    res.spread(k, float(col_d[start]))
    if mark_all_int or (col_int is not None and bool(col_int[start : end + 1].any())):
        res.int_paths.add(k)


def _record_array_spreads(
    path: str,
    d: np.ndarray,
    res: Result,
    *,
    mark_int: bool | np.ndarray = False,
) -> None:
    """Record lossless per-index or equal-spread contiguous-run spreads for differing positions."""
    if not d.size:
        return
    int_mask = mark_int if isinstance(mark_int, np.ndarray) else None
    mark_all_int = bool(mark_int) if int_mask is None else False
    if d.size == 1:
        val = float(d.flat[0])
        if val > 0:
            res.spread(path, val)
            if mark_all_int or (int_mask is not None and bool(int_mask.any())):
                res.int_paths.add(path)
        return
    nz_mask = d > 0
    if not nz_mask.any():
        return
    # Losslessly compress only contiguous runs with identical spread values (never merging
    # stable d == 0 positions or distinct spread magnitudes that would widen another position).
    tail_shape = d.shape[1:]
    tail_indices = [()] if not tail_shape else list(np.ndindex(tail_shape))
    for tail in tail_indices:
        col_d = d if not tail else d[(slice(None), *tail)]
        col_int = (
            None
            if int_mask is None
            else (int_mask if not tail else int_mask[(slice(None), *tail)])
        )
        tail_suffix = "" if not tail else "," + ",".join(str(i) for i in tail)
        for start, end in _equal_runs(col_d):
            _emit_run(path, tail_suffix, start, end, col_d, col_int, mark_all_int, res)


def _numbers(
    path: str,
    g: np.ndarray | list[float],
    c: np.ndarray | list[float],
    units: np.ndarray | float,
    tols: Mapping[str, float],
    res: Result,
    calibrating: bool,
    *,
    is_int: bool = False,
    sparse_tols: Mapping[str, list[tuple[SparseSpec, float]]] | None = None,
    int_diff_mask: np.ndarray | None = None,
) -> None:
    """Compare equally shaped numeric data and update the shared result.

    Called by `_walk` after checking array shapes and exact-integer paths.
    Converts both inputs to float arrays; if either side contains an integer
    too large to represent as a float (`OverflowError`), records a failure on
    `res` instead of raising.

    Args:
        path: Location within the expected output.
        g: Reference values.
        c: Candidate values.
        units: Rounding allowances derived solely from the reference.
        tols: Empirical absolute tolerances by path (field-wide or per-index `@i[,j]`).
        res: Accumulates the first mismatch or the measured spread.
        calibrating: Whether this compares two reference runs.
        is_int: Whether the expected array holds integer labels.
        sparse_tols: Optional pre-indexed per-index overrides from `tols`.
    """
    try:
        g = np.asarray(g, dtype=float)
        c = np.asarray(c, dtype=float)
    except OverflowError:
        res.fail(path, "non-finite or out-of-range numeric value")
        return
    both_nan = np.isnan(g) & np.isnan(c)
    same_inf = np.isinf(g) & (g == c)
    with np.errstate(invalid="ignore"):
        d = np.where(both_nan | same_inf, 0.0, np.abs(g - c))
    d = np.where(np.isnan(d), np.inf, d)
    if calibrating:
        _record_array_spreads(
            path, d, res, mark_int=int_diff_mask if int_diff_mask is not None else False
        )
        return
    base_tol = tols.get(path, 0.0)
    overrides = _get_sparse_overrides(path, g.shape, tols, sparse_tols)
    if overrides:
        tol_arr: np.ndarray | float = np.full(g.shape, base_tol, dtype=float)
        for idx, val in overrides:
            tol_arr[idx] = np.maximum(tol_arr[idx], val)
    else:
        tol_arr = base_tol
    finite = np.isfinite(g) & np.isfinite(c)
    nonfinite_bad = ~finite & ~(both_nan | same_inf)
    allowed = np.maximum(tol_arr, units)
    # plus the error of reading the two printed numbers into floats
    roundoff = np.where(finite & (allowed > 0), 4 * np.finfo(float).eps * np.abs(g), 0)
    bad = (finite & (d > allowed + roundoff)) | nonfinite_bad
    if bad.any():
        idx = np.argwhere(bad)
        i = tuple(idx[0])
        res.fail(
            path,
            f"{int(bad.sum())} of {g.size} numbers differ; first at {list(i)}: "
            f"expected {g[i]!r}, got {c[i]!r} (allowed {float(np.broadcast_to(allowed, g.shape)[i]):.3g})",
        )
        return
    has_finite_pos_tol = (
        bool(np.any((tol_arr > 0) & np.isfinite(tol_arr)))
        if overrides
        else (base_tol > 0 and math.isfinite(base_tol))
    )
    if not is_int and has_finite_pos_tol and g.size >= _COLLAPSE_MIN_SIZE:
        unit_roundoff = np.where(
            finite & (units > 0), 4 * np.finfo(float).eps * np.abs(g), 0
        )
        if not (finite & (d > units + unit_roundoff)).any():
            return
        g_fin = g[finite]
        c_fin = c[finite]
        if g_fin.size >= _COLLAPSE_MIN_SIZE:
            g_abs = np.abs(g_fin)
            g_max = float(g_abs.max())
            if g_max > 0.0:
                with np.errstate(over="ignore"):
                    g_scaled = g_fin / g_max
                    c_scaled = c_fin / g_max
                g_abs_s = np.abs(g_scaled)
                c_abs_s = np.abs(c_scaled)
                g_l1 = float(g_abs_s.sum())
                c_l1 = float(c_abs_s.sum())
                g_l2 = float(np.linalg.norm(g_scaled))
                c_l2 = float(np.linalg.norm(c_scaled))
                g_rms = g_l2 / math.sqrt(g_fin.size)
                sig_thresh = _COLLAPSE_SIG_REL * g_rms
                n_sig_g = int(np.count_nonzero(g_abs_s >= sig_thresh))
                if not np.any(c_fin != 0.0):
                    res.fail(
                        path,
                        f"collapsed to all zeros ({n_sig_g} of {g_fin.size} expected nonzero)",
                    )
                    return
                l1_ratio = c_l1 / g_l1
                l2_ratio = c_l2 / g_l2
                if (
                    not math.isfinite(l1_ratio)
                    or not math.isfinite(l2_ratio)
                    or l1_ratio < _COLLAPSE_MIN_L1_RATIO
                    or l2_ratio < _COLLAPSE_MIN_L2_RATIO
                ):
                    res.fail(
                        path,
                        f"field norm collapsed (L1 ratio {l1_ratio:.3g}, L2 ratio {l2_ratio:.3g})",
                    )
                    return
                if (
                    l1_ratio > _COLLAPSE_MAX_L1_RATIO
                    or l2_ratio > _COLLAPSE_MAX_L2_RATIO
                ):
                    res.fail(
                        path,
                        f"field norm inflated (L1 ratio {l1_ratio:.3g}, L2 ratio {l2_ratio:.3g})",
                    )
                    return
                if g_l2 > 0.0 and c_l2 > 0.0 and g_fin.size >= _COLLAPSE_MIN_CORR_SIZE:
                    raw_cos = float(np.dot(g_scaled, c_scaled)) / (g_l2 * c_l2)
                    if raw_cos <= _COLLAPSE_MIN_CORR:
                        res.fail(
                            path,
                            f"field spatially inverted (cosine {raw_cos:.3g})",
                        )
                        return
                if g.ndim > 1:
                    finite_rows = finite.all(axis=tuple(range(1, g.ndim)))
                    g_rows = g[finite_rows]
                    c_rows = c[finite_rows]
                else:
                    g_rows = g_fin
                    c_rows = c_fin
                if g_rows.shape[0] >= 2:
                    g_rows_max = float(np.abs(g_rows).max())
                    if g_rows_max > 0.0:
                        g_rows_s = g_rows / g_rows_max
                        g_centered = (
                            g_rows_s - g_rows_s.mean(axis=0, keepdims=True)
                        ).ravel()
                        g_norm = float(np.linalg.norm(g_centered))
                        g_std = g_norm / math.sqrt(g_rows_s.size)
                        u_arr = np.broadcast_to(np.asarray(units, dtype=float), g.shape)
                        u_rows = u_arr[finite_rows] if g.ndim > 1 else u_arr[finite]
                        u_pos = u_rows[np.isfinite(u_rows) & (u_rows > 0.0)]
                        u_base = float(u_pos.min()) if u_pos.size else 0.0
                        resolved_std_floor = max(
                            _COLLAPSE_MIN_GOLD_STD,
                            _COLLAPSE_NOISE_UNIT_MULT * (u_base / g_rows_max),
                        )
                        if g_std > resolved_std_floor:
                            c_centered: np.ndarray | None = None
                            c_norm = 0.0
                            if bool(np.all(c_rows == c_rows[0])):
                                res.fail(
                                    path,
                                    "field variation collapsed (constant value, std ratio 0)",
                                )
                                return
                            c_scale = float(np.abs(c_rows).max())
                            if c_scale == 0.0:
                                c_std = 0.0
                            else:
                                c_unit = c_rows / c_scale
                                c_centered = (
                                    c_unit - c_unit.mean(axis=0, keepdims=True)
                                ).ravel()
                                c_norm = float(np.linalg.norm(c_centered))
                                c_std_unit = c_norm / math.sqrt(c_unit.size)
                                if c_std_unit == 0.0:
                                    c_std = 0.0
                                else:
                                    with np.errstate(over="ignore"):
                                        c_std = c_std_unit * (c_scale / g_rows_max)
                            if (
                                c_centered is not None
                                and g_norm > 0.0
                                and c_norm > 0.0
                                and g_rows.size >= _COLLAPSE_MIN_CORR_SIZE
                            ):
                                corr = float(np.dot(g_centered, c_centered)) / (
                                    g_norm * c_norm
                                )
                                if corr <= _COLLAPSE_MIN_CORR:
                                    res.fail(
                                        path,
                                        f"field spatially inverted (correlation {corr:.3g})",
                                    )
                                    return
                            if (
                                n_sig_g >= _COLLAPSE_MIN_SIG_COUNT
                                and g_rows.shape[0] >= _COLLAPSE_MIN_SIG_COUNT
                            ):
                                std_ratio = c_std / g_std
                                if not math.isfinite(std_ratio) or (
                                    std_ratio < _COLLAPSE_MIN_STD_RATIO
                                ):
                                    res.fail(
                                        path,
                                        f"field variation collapsed (std ratio {std_ratio:.3g})",
                                    )
                                    return
                                if std_ratio > _COLLAPSE_MAX_STD_RATIO:
                                    res.fail(
                                        path,
                                        f"field variation inflated (std ratio {std_ratio:.3g})",
                                    )
                                    return
                                if (
                                    g_rows.ndim > 1
                                    and g_rows.shape[0] >= _COLLAPSE_MIN_COMP_ROWS
                                ):
                                    g_2d = g_rows_s.reshape(g_rows.shape[0], -1)
                                    if g_2d.shape[1] > 1:
                                        g_col_std = g_2d.std(axis=0)
                                        if c_scale == 0.0:
                                            c_2d_unit: np.ndarray | None = None
                                            c_col_std_unit = np.zeros_like(g_col_std)
                                            c_col_std = np.zeros_like(g_col_std)
                                        else:
                                            c_2d_unit = (c_rows / c_scale).reshape(
                                                c_rows.shape[0], -1
                                            )
                                            c_col_std_unit = c_2d_unit.std(axis=0)
                                            with np.errstate(over="ignore"):
                                                c_col_std = c_col_std_unit * (
                                                    c_scale / g_rows_max
                                                )
                                        col_floor = max(
                                            resolved_std_floor, 0.05 * g_std
                                        )
                                        active_cols: list[int] = []
                                        for comp_idx, (gs_c, cs_c) in enumerate(
                                            zip(g_col_std, c_col_std)
                                        ):
                                            if gs_c > col_floor:
                                                active_cols.append(comp_idx)
                                                col_ratio = float(cs_c / gs_c)
                                                if (
                                                    not math.isfinite(col_ratio)
                                                    or col_ratio
                                                    < _COLLAPSE_MIN_COMP_STD_RATIO
                                                ):
                                                    res.fail(
                                                        path,
                                                        f"field component {comp_idx} variation collapsed "
                                                        f"(std ratio {col_ratio:.3g})",
                                                    )
                                                    return
                                                if col_ratio > _COLLAPSE_MAX_STD_RATIO:
                                                    res.fail(
                                                        path,
                                                        f"field component {comp_idx} variation inflated "
                                                        f"(std ratio {col_ratio:.3g})",
                                                    )
                                                    return
                                        if (
                                            c_2d_unit is not None
                                            and len(active_cols) >= 2
                                            and g_2d.shape[0] >= 2 * len(active_cols)
                                        ):
                                            g_act = g_2d[:, active_cols]
                                            c_act = c_2d_unit[:, active_cols]
                                            z_g = (
                                                g_act
                                                - g_act.mean(axis=0, keepdims=True)
                                            ) / g_col_std[active_cols]
                                            z_c = (
                                                c_act
                                                - c_act.mean(axis=0, keepdims=True)
                                            ) / c_col_std_unit[active_cols]
                                            inv_sqrt_n = 1.0 / math.sqrt(g_2d.shape[0])
                                            s_min_g = float(
                                                np.linalg.svd(
                                                    z_g * inv_sqrt_n, compute_uv=False
                                                )[-1]
                                            )
                                            if s_min_g > _COLLAPSE_MIN_GOLD_SMIN:
                                                s_min_c = float(
                                                    np.linalg.svd(
                                                        z_c * inv_sqrt_n,
                                                        compute_uv=False,
                                                    )[-1]
                                                )
                                                if (
                                                    s_min_c
                                                    < _COLLAPSE_MIN_SMIN_RATIO * s_min_g
                                                ):
                                                    res.fail(
                                                        path,
                                                        f"field components collapsed to lower-rank subspace "
                                                        f"(min singular value {s_min_c:.3g} vs {s_min_g:.3g})",
                                                    )
                                                    return
                                if (
                                    g_rows.ndim > 1
                                    and g_rows.shape[1:] == (9,)
                                    and g_rows_max <= 1.0 + 1e-3
                                ):
                                    g_mat = g_rows.reshape(-1, 3, 3)
                                    eye3 = np.eye(3, dtype=float)
                                    g_orth_err = float(
                                        np.max(
                                            np.abs(
                                                g_mat @ np.swapaxes(g_mat, -1, -2)
                                                - eye3
                                            )
                                        )
                                    )
                                    g_det_err = float(
                                        np.max(np.abs(np.linalg.det(g_mat) - 1.0))
                                    )
                                    if g_orth_err < 1e-3 and g_det_err < 1e-3:
                                        c_mat = c_rows.reshape(-1, 3, 3)
                                        with np.errstate(
                                            over="ignore", invalid="ignore"
                                        ):
                                            c_orth_err = float(
                                                np.max(
                                                    np.abs(
                                                        c_mat
                                                        @ np.swapaxes(c_mat, -1, -2)
                                                        - eye3
                                                    )
                                                )
                                            )
                                            c_det_err = float(
                                                np.max(
                                                    np.abs(np.linalg.det(c_mat) - 1.0)
                                                )
                                            )
                                        if (
                                            not math.isfinite(c_orth_err)
                                            or not math.isfinite(c_det_err)
                                            or c_orth_err >= 1e-2
                                            or c_det_err >= 1e-2
                                        ):
                                            res.fail(
                                                path,
                                                "orientation tensor field violates SO(3) orthogonality "
                                                f"(max orth error {c_orth_err:.3g}, "
                                                f"max |det-1| {c_det_err:.3g})",
                                            )
                                            return
                if n_sig_g >= _COLLAPSE_MIN_SIG_COUNT:
                    n_sig_c = int(np.count_nonzero(c_abs_s >= sig_thresh))
                    if (
                        n_sig_g >= _COLLAPSE_MIN_SIZE
                        and n_sig_c / n_sig_g < _COLLAPSE_MIN_SIG_RATIO
                    ):
                        res.fail(
                            path,
                            f"too many nonzero entries collapsed ({n_sig_c} of {n_sig_g} remain)",
                        )
                        return


def _walk(
    path: str,
    g: Any,
    c: Any,
    tols: Mapping[str, float],
    res: Result,
    calibrating: bool,
    defined_masks: Mapping[str, np.ndarray] | None = None,
    sparse_tols: Mapping[str, list[tuple[SparseSpec, float]]] | None = None,
) -> None:
    """Compare two parsed subtrees and record differences at their source path.

    Args:
        path: Current output location.
        g: Expected node, which determines the numeric type and precision.
        c: Candidate node.
        tols: Absolute allowances measured across repeated reference runs.
        res: Result accumulator.
        calibrating: Whether to collect spread instead of scoring numeric differences.
    """
    tg, tc = type(g), type(c)
    if isinstance(g, ff.Num) and isinstance(c, ff.Num):
        unit = ff.unit(g.text, g.float_field)
        if g.is_int and not c.is_int and 0 < abs(g.value) < 1e6 and np.isnan(unit):
            unit = 10.0 ** (np.floor(np.log10(abs(g.value))) - 5)
        if np.isnan(unit) and (g.is_int or g.text.endswith(".")) and path not in tols:
            try:
                equal = Decimal(g.text) == Decimal(c.text)
            except (InvalidOperation, ValueError):
                res.fail(path, f"expected {g.text}, got {c.text}")
                return
            if not equal:
                if calibrating:
                    res.spread(path, abs(g.value - c.value))
                    res.int_paths.add(path)
                else:
                    res.fail(path, f"expected {g.text}, got {c.text}")
            return
        _numbers(
            path,
            [g.value],
            [c.value],
            float(np.nan_to_num(unit)),
            tols,
            res,
            calibrating,
            is_int=g.is_int,
        )
        return
    if isinstance(g, ff.Arr) and isinstance(c, ff.Arr):
        if g.data.shape != c.data.shape:
            res.fail(path, f"list of shape {g.data.shape} expected, got {c.data.shape}")
            return
        if (g.texts is None) != (c.texts is None):
            res.fail(
                path,
                "binary list expected, got ascii list"
                if g.texts is None
                else "ascii list expected, got binary list",
            )
            return
        overrides = (
            []
            if calibrating
            else _get_sparse_overrides(path, g.data.shape, tols, sparse_tols)
        )
        has_tol = path in tols or bool(overrides)
        if g.is_int and (c.is_int or g.texts is None) and not has_tol:
            if not np.array_equal(g.data.astype(object), c.data.astype(object)):
                if calibrating:
                    diff = np.abs(g.data.astype(object) - c.data.astype(object))
                    _record_array_spreads(path, diff.astype(float), res, mark_int=True)
                else:
                    res.fail(path, "integer list differs")
            return
        if g.texts is not None:
            units = np.nan_to_num(g.texts)
            if not g.is_int and g.data.size and bool(np.any(units == ff.FLOAT_ZERO)):
                try:
                    g_flt = np.asarray(g.data, dtype=float)
                except OverflowError:
                    g_flt = None
                if g_flt is not None:
                    g_abs_fin = np.abs(g_flt[np.isfinite(g_flt)])
                    g_max = float(g_abs_fin.max()) if g_abs_fin.size else 0.0
                    if g_max > 0.0:
                        zero_mask = (g_flt == 0.0) & (units == ff.FLOAT_ZERO)
                        if zero_mask.any():
                            units = np.where(
                                zero_mask,
                                min(ff.FLOAT_ZERO, _BINARY_REL * g_max),
                                units,
                            )
            g_num: np.ndarray = g.data
            c_num: np.ndarray = c.data
            if c.texts is not None:
                # An expected integer written by the candidate as a decimal has
                # a six-significant-digit allowance only below one million.
                decimal = np.isnan(g.texts) & ~np.isnan(c.texts)
                relaxed = np.zeros_like(decimal)
                if decimal.any():
                    for idx in np.argwhere(decimal):
                        ti = tuple(idx)
                        val = abs(g.data[ti])
                        if 0 < val < 1e6:
                            relaxed[ti] = True
                            units[ti] = 10.0 ** (np.floor(np.log10(float(val))) - 5)
                exact = np.isnan(g.texts) & ~relaxed
                if overrides and path not in tols and exact.any():
                    tolerated = np.zeros(g.data.shape, dtype=bool)
                    for idx, val in overrides:
                        if val > 0:
                            tolerated[idx] = True
                    exact = exact & ~tolerated
                int_diff_mask: np.ndarray | None = None
                if path not in tols and exact.any():
                    exact_ne = g.data[exact].astype(object) != c.data[exact].astype(
                        object
                    )
                    if exact_ne.any():
                        if calibrating:
                            int_diff_mask = np.zeros(g.data.shape, dtype=bool)
                            int_diff_mask[exact] = exact_ne
                        else:
                            res.fail(path, "integer list differs")
                            return
                    if not calibrating and (
                        g.data.dtype == object or c.data.dtype == object
                    ):
                        g_num = np.where(exact, 0.0, g.data)
                        c_num = np.where(exact, 0.0, c.data)
            else:
                int_diff_mask = None
            _numbers(
                path,
                g_num,
                c_num,
                units,
                tols,
                res,
                calibrating,
                is_int=g.is_int,
                sparse_tols=sparse_tols,
                int_diff_mask=int_diff_mask,
            )
            return
        elif g.is_int:
            if overrides and path not in tols:
                tolerated = np.zeros(g.data.shape, dtype=bool)
                for idx, val in overrides:
                    if val > 0:
                        tolerated[idx] = True
                untol = ~tolerated
                if untol.any() and not np.array_equal(g.data[untol], c.data[untol]):
                    res.fail(path, "integer list differs")
                    return
            units = 0.0
        else:
            finite = np.abs(g.data[np.isfinite(g.data)])
            units = _BINARY_REL * (finite.max() if finite.size else 0.0)
        _numbers(
            path,
            g.data,
            c.data,
            units,
            tols,
            res,
            calibrating,
            is_int=g.is_int,
            sparse_tols=sparse_tols,
        )
        return
    if (
        isinstance(g, ff.Arr)
        and isinstance(c, ff.Seq)
        and not c.items
        and g.data.size == 0
    ):
        return
    if tg is not tc:
        res.fail(path, f"{_describe(g)} expected, got {_describe(c)}")
        return
    if isinstance(g, (ff.Word, ff.Str)):
        if str(g) != str(c):
            res.fail(path, f"{g!r} expected, got {c!r}")
        return
    if isinstance(g, ff.Seq):
        if g.kind != c.kind or len(g.items) != len(c.items):
            res.fail(
                path,
                f"{g.kind}-list of {len(g.items)} items expected, got {c.kind}-list of {len(c.items)}",
            )
            return
        for i, (a, b) in enumerate(zip(g.items, c.items)):
            if _is_struct_list_count(g.items, i):
                ga = _parse_struct_int(a)
                gb = _parse_struct_int(b) if isinstance(b, ff.Num) else None
                if ga is None or gb is None or ga != gb:
                    got_desc = b.text if isinstance(b, ff.Num) else _describe(b)
                    res.fail(
                        f"{path}[{i}]",
                        f"exact list count {a.text} expected, got {got_desc}",
                    )
                    return
                continue
            _walk(
                f"{path}[{i}]", a, b, tols, res, calibrating, defined_masks, sparse_tols
            )
        return
    if isinstance(g, ff.Dict):
        if g.has_leading_header and not c.has_leading_header:
            res.fail(path or "/", "FoamFile header must be the first entry")
            return
        # entries in any order; a key written twice is matched in order
        kg = [_dict_key(k) for k, _ in g.entries]
        kc = [_dict_key(k) for k, _ in c.entries]
        if sorted(kg) != sorted(kc):
            kc_set = set(kc)
            kg_set = set(kg)
            missing = [
                _format_dict_key(k)
                for (k, _), nk in zip(g.entries, kg)
                if nk not in kc_set
            ]
            extra = [
                _format_dict_key(k)
                for (k, _), nk in zip(c.entries, kc)
                if nk not in kg_set
            ]
            res.fail(
                path or "/",
                f"keys differ (missing {missing[:5]}, unexpected {extra[:5]}"
                + (", repeated differently" if not missing and not extra else "")
                + ")",
            )
            return
        rest: dict[tuple[int, str], list] = {}
        for k, vc in c.entries:
            rest.setdefault(_dict_key(k), []).append(vc)
        for k, vg in g.entries:
            _value(
                f"{path}/{k if k is not None else '-'}",
                vg,
                rest[_dict_key(k)].pop(0),
                tols,
                res,
                calibrating,
                defined_masks,
                sparse_tols,
            )
        return
    res.fail(path, f"cannot compare {_describe(g)}")


def _dict_key(k: Any) -> tuple[int, str]:
    """Canonical sort/lookup key preserving bare-list sentinel None, Word, and quoted Str."""
    if k is None:
        return (0, "")
    if isinstance(k, ff.Str):
        return (2, str(k))
    return (1, str(k))


def _format_dict_key(k: Any) -> str:
    if k is None:
        return "-"
    if isinstance(k, ff.Str):
        return f'"{k}"'
    return str(k)


def _value(path, vg, vc, tols, res, calibrating, defined_masks=None, sparse_tols=None):
    if not calibrating and defined_masks and path in defined_masks:
        gold_arr, defined, gold_is_binary = defined_masks[path]
        cand_arr, cand_is_binary = _extract_label_list_from_items(vc)
        if cand_arr is None:
            res.fail(path, "integer list with finite 64-bit labels expected")
            return
        if gold_is_binary != cand_is_binary:
            res.fail(
                path,
                "binary list expected, got ascii list"
                if gold_is_binary
                else "ascii list expected, got binary list",
            )
            return
        if cand_arr.shape != gold_arr.shape:
            res.fail(
                path,
                f"list of shape {gold_arr.shape} expected, got {cand_arr.shape}",
            )
            return
        if defined.any():
            diff = defined & (gold_arr != cand_arr)
            if diff.any():
                idx = np.argwhere(diff)
                i = tuple(idx[0])
                res.fail(
                    path,
                    f"{int(diff.sum())} of {int(defined.sum())} defined mesh-level "
                    f"numbers differ; first at {list(i)}: "
                    f"expected {int(gold_arr[i])!r}, got {int(cand_arr[i])!r}",
                )
        return
    if len(vg) != len(vc):
        res.fail(path, f"{len(vg)} items expected, got {len(vc)}")
        return
    for j, (a, b) in enumerate(zip(vg, vc)):
        # Structural list count immediately preceding a list/array must be an exact integer.
        if _is_struct_list_count(vg, j):
            ga = _parse_struct_int(a)
            gb = _parse_struct_int(b) if isinstance(b, ff.Num) else None
            if ga is None or gb is None or ga != gb:
                got_desc = b.text if isinstance(b, ff.Num) else _describe(b)
                res.fail(
                    path if len(vg) == 1 else f"{path}#{j}",
                    f"exact list count {a.text} expected, got {got_desc}",
                )
                return
            continue
        _walk(
            path if len(vg) == 1 else f"{path}#{j}",
            a,
            b,
            tols,
            res,
            calibrating,
            defined_masks,
            sparse_tols,
        )


def _describe(x):
    if isinstance(x, ff.Num):
        return f"number {x.text}"
    if isinstance(x, (ff.Word, ff.Str)):
        return f"{type(x).__name__.lower()} {str(x)!r}"
    if isinstance(x, ff.Arr):
        return f"numeric list {x.data.shape}"
    if isinstance(x, ff.Seq):
        return f"{x.kind}-list of {len(x.items)}"
    return type(x).__name__


# ---- printed output and other text files ----


def skeleton(line: str) -> str:
    return _NUM.sub("#", line)


def _split_line(line: str) -> tuple[list[str], list[str]]:
    """Split a line into literal non-numeric slices and matched numeric tokens."""
    literals: list[str] = []
    nums: list[str] = []
    pos = 0
    for m in _NUM.finditer(line):
        literals.append(line[pos : m.start()])
        nums.append(m.group())
        pos = m.end()
    literals.append(line[pos:])
    return literals, nums


_OCC_MASKED_KEY = re.compile(r"#\d+#\d+$")
_LEGACY_TIMING_FILE_PREFIX = re.compile(
    r"^(?:(?:.+/)?optimisation/CPUcost:|(?:.+/)?TDAC/cpu_[^/:]+\.out:)$"
)
_LEGACY_XMOL_PREFIX = re.compile(r"^(?:.+/)?[^/:]+\.xmol:$")
_LEGACY_XMOL_ATOM_LINE = re.compile(r"^[A-Za-z][A-Za-z0-9]* # # #$")
_LEGACY_INDEX_BRACKET = re.compile(r"\[\d+\]$")
_LEGACY_STOCHASTIC_MD = re.compile(r"(?:^|/)lagrangian/moleculeCloud/")
_LEGACY_PROC_LEVEL = re.compile(
    r"(?:^|/)processor\d+/(?:.+/)?polyMesh/(?:point|cell)Level(?:\.gz)?/"
)
_LEGACY_REDIST_FLUX = frozenset(
    {
        "background/8.92992e-05/alphaPhi0.water/internalField#3",
        "background/8.92992e-05/phi/internalField#3",
    }
)
_LEGACY_VOLATILE_SKELETON = re.compile(
    r"(?:"
    r"\bin (?:= )?# s(?:econds)?\.?"
    r"|\btook # seconds\b"
    r"|\bTotalTime = # s\b"
    r"|\bExecution time for \S+ = # s\b"
    r"|\bMemory per-node = \(#\)"
    r"|\bInitial memory # kB\b"
    r"|# s, # kB\b"
    r"|\bspent:# total:#(?=$|\s)"
    r"|\bexecute: shell #"
    r"|^\s+(?:read fields|read mesh|renumber|write)\s*:\s*#$"
    r")"
)


def is_volatile_legacy_line_key(prefix: str, line_skeleton: str) -> bool:
    """True when an unindexed legacy mask key targets an inherently volatile timing,
    memory, CPU-cost, or stochastic xmol atom-coordinate template (d964394 compatibility)."""
    if _LEGACY_TIMING_FILE_PREFIX.match(prefix):
        return True
    if _LEGACY_XMOL_PREFIX.match(prefix):
        return bool(_LEGACY_XMOL_ATOM_LINE.match(line_skeleton))
    return bool(_LEGACY_VOLATILE_SKELETON.search(line_skeleton))


def is_valid_tolerance_key(key: str, tol: float) -> bool:
    """Validate a manifest `tolerances` entry against arbitrary field-wide legacy bounds."""
    if not isinstance(tol, (int, float)) or math.isnan(tol) or tol < 0:
        return False
    if _SPARSE_INDEX_RE.match(key) or _LEGACY_INDEX_BRACKET.search(key):
        return True
    if _OCC_MASKED_KEY.search(key):
        return True
    if tol <= 1e-12:
        return True
    if key in _LEGACY_REDIST_FLUX and tol <= 1e-3:
        return True
    if _LEGACY_STOCHASTIC_MD.search(key) or _LEGACY_PROC_LEVEL.search(key):
        return True
    return False


def _split_masked_prefix(base: str) -> tuple[str, str]:
    if base.startswith("stdout "):
        return "stdout ", base[len("stdout ") :]
    if base.startswith("stderr "):
        return "stderr ", base[len("stderr ") :]
    if ":" in base:
        p, sg = base.split(":", 1)
        return f"{p}:", sg
    return "", base


def is_valid_masked_key(key: str) -> bool:
    """Validate a manifest `masked` key: infinite masking applies only to printed streams
    (occurrence-indexed or verified volatile timing/memory templates), CPU timing logs,
    or stochastic `.xmol` atom-coordinate dumps (which are additionally bounded in compare_lines)."""
    occ_m = _OCC_MASKED_KEY.search(key)
    if occ_m:
        prefix, sg = _split_masked_prefix(key[: occ_m.start()])
        if prefix in ("stdout ", "stderr ", ""):
            return True
        if _LEGACY_TIMING_FILE_PREFIX.match(prefix):
            return True
        if _LEGACY_XMOL_PREFIX.match(prefix):
            return bool(_LEGACY_XMOL_ATOM_LINE.match(sg))
        return False
    base, sep, col = key.rpartition("#")
    if not sep or not col.isdigit():
        return False
    prefix, sg = _split_masked_prefix(base)
    return is_volatile_legacy_line_key(prefix, sg)


def _is_printed_list_count(lits: list[str], idx: int, num: ff.Num) -> bool:
    """True when printed numeric token `idx` is an OpenFOAM sized-list count like `1((...))` or `4{0}`."""
    if _parse_struct_int(num) is None:
        return False
    after = lits[idx + 1]
    if not after.startswith(("(", "{")):
        return False
    before = lits[idx]
    return not before or before[-1] in " \t(:[=,"


def compare_lines(
    expected: list[str],
    cand: list[str],
    tols=None,
    res=None,
    prefix="",
    calibrating=False,
) -> Result:
    """Line by line: text exact, numbers within tolerance. A number's path is the line with
    numbers replaced by '#', plus its skeleton occurrence index and column position in the line."""
    tols = tols or {}
    res = res or Result()
    if len(expected) != len(cand):
        res.fail(
            prefix or "output",
            f"{len(expected)} lines expected, got {len(cand)}"
            + _first_diff(expected, cand),
        )
        return res
    parsed_expected = [_split_line(lg) for lg in expected]
    occ_counts: dict[str, int] = {}
    for lg_lits, _ in parsed_expected:
        sg = "#".join(lg_lits)
        occ_counts[sg] = occ_counts.get(sg, 0) + 1
    seen: dict[str, int] = {}
    is_xmol = bool(_LEGACY_XMOL_PREFIX.match(prefix))
    xmol_gold: list[tuple[float, float, float]] = []
    xmol_cand: list[tuple[float, float, float]] = []
    for n, ((lg, (lg_lits, lg_nums)), lc) in enumerate(
        zip(zip(expected, parsed_expected), cand), 1
    ):
        lc_lits, lc_nums = _split_line(lc)
        sg = "#".join(lg_lits)
        occ = seen.get(sg, 0)
        seen[sg] = occ + 1
        if lg_lits != lc_lits or len(lg_nums) != len(lc_nums):
            res.fail(f"{prefix}line {n}", f"expected {lg!r}, got {lc!r}")
            continue
        xmol_masked_line = False
        for k, (tg, tc) in enumerate(zip(lg_nums, lc_nums, strict=True)):
            occ_key = f"{prefix}{sg}#{occ}#{k}"
            if calibrating or occ_key in tols:
                key = occ_key
            else:
                legacy_key = f"{prefix}{sg}#{k}"
                if legacy_key in tols and (
                    occ_counts[sg] == 1 or is_volatile_legacy_line_key(prefix, sg)
                ):
                    key = legacy_key
                else:
                    key = occ_key
            if (
                not calibrating
                and is_xmol
                and _LEGACY_XMOL_ATOM_LINE.match(sg)
                and math.isinf(tols.get(key, 0.0))
            ):
                xmol_masked_line = True
            g = ff.Num(float(tg), tg)
            c = ff.Num(float(tc), tc)
            if not calibrating and _is_printed_list_count(lg_lits, k, g):
                g_count = _parse_struct_int(g)
                c_count = _parse_struct_int(c)
                if c_count is None or c_count != g_count:
                    res.fail(f"{prefix}line {n}", f"expected {lg!r}, got {lc!r}")
                    break
                continue
            sub = Result()
            _walk(key, g, c, tols, sub, calibrating)
            for p, d in sub.spreads.items():
                res.spread(p, d)
            res.int_paths |= sub.int_paths
            if sub.n_mismatches:
                res.fail(f"{prefix}line {n}", f"expected {lg!r}, got {lc!r}")
                break
        if xmol_masked_line and len(lg_nums) == 3:
            xmol_gold.append((float(lg_nums[0]), float(lg_nums[1]), float(lg_nums[2])))
            xmol_cand.append((float(lc_nums[0]), float(lc_nums[1]), float(lc_nums[2])))
    if xmol_gold:
        g_arr = np.asarray(xmol_gold, dtype=float)
        c_arr = np.asarray(xmol_cand, dtype=float)
        if not np.all(np.isfinite(c_arr)):
            res.fail(prefix, "non-finite coordinates in stochastic .xmol file")
            return res
        lo = g_arr.min(axis=0)
        hi = g_arr.max(axis=0)
        raw_span = hi - lo
        max_abs = np.maximum(np.abs(lo), np.abs(hi))
        axis_eps = np.maximum(1e-15, 1e-6 * max_abs)
        pad = 0.05 * raw_span + axis_eps
        if np.any(c_arr < lo - pad) or np.any(c_arr > hi + pad):
            res.fail(
                prefix,
                "stochastic .xmol coordinates outside expected domain bounding box",
            )
            return res
        if len(xmol_gold) >= 4:
            g_axis_std = g_arr.std(axis=0)
            c_axis_std = c_arr.std(axis=0)
            for axis_name, gs, cs, span_i, eps_i in zip(
                ("x", "y", "z"), g_axis_std, c_axis_std, raw_span, axis_eps
            ):
                if span_i > eps_i and gs > 0.0 and (cs < 0.25 * gs or cs > 2.5 * gs):
                    res.fail(
                        prefix,
                        f"stochastic .xmol {axis_name}-coordinate spread out of range "
                        f"(std ratio {cs / gs:.3g})",
                    )
                    return res
    return res


def _first_diff(a, b):
    for i, (x, y) in enumerate(zip(a, b), 1):
        if _split_line(x)[0] != _split_line(y)[0]:
            return f"; first difference at line {i}: expected {x!r}, got {y!r}"
    i = min(len(a), len(b))
    return f"; first extra line {i + 1}: {(a if len(a) > len(b) else b)[i]!r}"


# ---- files and case folders ----


_GZIP = b"\x1f\x8b"


def _is_foam(data: bytes) -> bool:
    return b"FoamFile" in data[:4096]


def _compare_raw(
    gd: bytes,
    cd: bytes,
    tols: Mapping[str, float],
    res: Result,
    prefix: str,
    calibrating: bool,
) -> Result:
    if b"\x00" in gd or b"\x00" in cd:
        if gd != cd:
            res.fail(prefix, "binary file differs")
        return res
    try:
        gt, ct = gd.decode("utf-8"), cd.decode("utf-8")
    except UnicodeDecodeError:
        if gd != cd:
            res.fail(prefix, "binary file differs")
        return res
    gl = [N.strip_dates(x) for x in gt.split("\n")]
    cl = [N.strip_dates(x) for x in ct.split("\n")]
    return compare_lines(gl, cl, tols, res, prefix + ":", calibrating)


_MAX_UNIFORM_LABEL_LIST = 50_000_000
_MAX_STRUCT_INT_DIGITS = 18


def _parse_struct_int(num: Any, *, max_value: int | None = None) -> int | None:
    """Parse a bounded non-negative structural integer token without raising ValueError."""
    if not isinstance(num, ff.Num) or not num.is_int:
        return None
    t = num.text[1:] if num.text.startswith("+") else num.text
    if not t.isdigit() or len(t) > _MAX_STRUCT_INT_DIGITS:
        return None
    val = int(t)
    if max_value is not None and val > max_value:
        return None
    return val


def _parse_int64(num: Any) -> int | None:
    """Parse a bounded signed 64-bit integer token without raising ValueError."""
    if not isinstance(num, ff.Num) or not num.is_int:
        return None
    t = num.text
    digits = t[1:] if t[:1] in "+-" else t
    if not digits.isdigit() or len(digits) > 20:
        return None
    val = int(t)
    if -(1 << 63) <= val < (1 << 63):
        return val
    return None


def _is_struct_list_count(items: list, idx: int) -> bool:
    """True when `items[idx]` is a structural list count immediately preceding a list/array."""
    if idx + 1 >= len(items):
        return False
    a = items[idx]
    nxt = items[idx + 1]
    if not isinstance(a, ff.Num) or not a.is_int:
        return False
    ga = _parse_struct_int(a)
    if ga is None:
        return False
    if isinstance(nxt, ff.Arr):
        return len(nxt.data) == ga
    if isinstance(nxt, ff.Seq):
        if nxt.kind == "{":
            return True
        if nxt.kind == "(":
            return len(nxt.items) in (ga, 2 * ga)
    return False


def _extract_label_list_from_items(items: list) -> tuple[np.ndarray | None, bool]:
    """Extract (int64_array, is_binary) from a bare label list value (explicit, uniform, or empty)."""
    if len(items) == 2 and isinstance(items[0], ff.Num) and items[0].is_int:
        count = _parse_struct_int(items[0])
        if count is None:
            return None, False
        body = items[1]
        if (
            isinstance(body, ff.Arr)
            and body.is_int
            and body.data.ndim == 1
            and body.data.dtype.kind == "i"
            and len(body.data) == count
        ):
            return body.data.astype(np.int64, copy=False), body.texts is None
        if (
            isinstance(body, ff.Seq)
            and body.kind == "("
            and not body.items
            and count == 0
        ):
            return np.empty(0, dtype=np.int64), False
        if (
            isinstance(body, ff.Seq)
            and body.kind == "{"
            and len(body.items) == 1
            and isinstance(body.items[0], ff.Num)
            and body.items[0].is_int
            and 0 <= count <= _MAX_UNIFORM_LABEL_LIST
        ):
            val = _parse_int64(body.items[0])
            if val is not None:
                return np.full(count, val, dtype=np.int64), False
        return None, False
    if len(items) == 1:
        body = items[0]
        if (
            isinstance(body, ff.Arr)
            and body.is_int
            and body.data.ndim == 1
            and body.data.dtype.kind == "i"
        ):
            return body.data.astype(np.int64, copy=False), body.texts is None
        if isinstance(body, ff.Seq) and body.kind == "(" and not body.items:
            return np.empty(0, dtype=np.int64), False
    return None, False


def _extract_label_list(doc: ff.Dict) -> np.ndarray | None:
    """Extract a 1D signed-integer label list from a parsed labelIOList/labelList FoamFile."""
    bare = [vals for k, vals in doc.entries if k is None]
    if len(bare) != 1:
        return None
    arr, _ = _extract_label_list_from_items(bare[0])
    return arr


def _extract_gold_level_array(
    doc: ff.Dict, prefix: str
) -> tuple[str, np.ndarray, bool] | None:
    """Return (bare_path, int64_array, is_binary) for any canonical bare label list in `doc`."""
    bare = [vals for k, vals in doc.entries if k is None]
    if len(bare) != 1:
        return None
    arr, is_binary = _extract_label_list_from_items(bare[0])
    if arr is None:
        return None
    return f"{prefix}/-", arr, is_binary


def _resolve_ref_mesh_files(
    exp_path: str | os.PathLike[str],
    prefix: str,
    ref_files: Mapping[str, str | os.PathLike[str]] | None,
) -> tuple[str | os.PathLike[str], str | os.PathLike[str]] | None:
    """Locate trusted `{kind}ProcAddressing` and parent `{kind}Level` for a processor mesh level."""
    norm_exp = os.fspath(exp_path).replace(os.sep, "/")
    if prefix:
        m = _PROC_MESH_LEVEL_REL.match(prefix)
    else:
        m = _PROC_MESH_LEVEL_REL.match(norm_exp)
    if not m:
        return None
    base = m.group("base")
    proc = m.group("proc")
    subpath = m.group("subpath")
    kind = m.group("kind")
    gz = m.group("gz")
    suffixes = (".gz", "") if gz else ("", ".gz")
    addr_name = f"{kind}ProcAddressing"
    level_name = f"{kind}Level"

    subpaths = [subpath]
    if not subpath.startswith("constant/") and "/" in subpath:
        subpaths.append("constant/" + subpath.split("/", 1)[1])

    addr_rels = [
        f"{base}{proc}/{sp}/{addr_name}{s}" for sp in subpaths for s in suffixes
    ]
    parent_rels = [f"{base}{sp}/{level_name}{s}" for sp in subpaths for s in suffixes]

    if ref_files is not None:
        addr_path = next(
            (
                ref_files[r]
                for r in addr_rels
                if r in ref_files and os.path.isfile(ref_files[r])
            ),
            None,
        )
        parent_path = next(
            (
                ref_files[r]
                for r in parent_rels
                if r in ref_files and os.path.isfile(ref_files[r])
            ),
            None,
        )
        return (addr_path, parent_path) if addr_path and parent_path else None

    if prefix:
        if norm_exp == prefix:
            root_dir = "."
        elif norm_exp.endswith("/" + prefix):
            root_dir = norm_exp[: -(len(prefix) + 1)] or "/"
        else:
            return None
        addr_path = next(
            (p for r in addr_rels if os.path.isfile(p := os.path.join(root_dir, r))),
            None,
        )
        parent_path = next(
            (p for r in parent_rels if os.path.isfile(p := os.path.join(root_dir, r))),
            None,
        )
        return (addr_path, parent_path) if addr_path and parent_path else None

    addr_path = next((r for r in addr_rels if os.path.isfile(r)), None)
    parent_path = next((r for r in parent_rels if os.path.isfile(r)), None)
    return (addr_path, parent_path) if addr_path and parent_path else None


def _mesh_level_defined_mask(
    g: ff.Dict,
    exp_path: str | os.PathLike[str],
    prefix: str,
    ref_files: Mapping[str, str | os.PathLike[str]] | None,
) -> dict[str, tuple[np.ndarray, np.ndarray, bool]] | None:
    """Build an exact defined-index mask for decomposed `pointLevel`/`cellLevel` files.

    In OpenFOAM `decomposePar`, `pointProcAddressing`/`cellProcAddressing` can contain indices
    outside `[0, len(parent_level))`, where OpenFOAM leaves unmapped values in the processor
    level file. When trusted sibling addressing and parent level files are present, returns
    `{bare_path: (gold_arr, defined_bool_mask, is_binary)}` so comparison enforces exact equality
    against the processor reference on mapped positions (supporting both explicit and uniform
    representations) and requires valid 64-bit integer labels on unmapped ones.
    """
    extracted = _extract_gold_level_array(g, prefix)
    if extracted is None:
        return None
    bare_path, gold_arr, is_binary = extracted
    resolved = _resolve_ref_mesh_files(exp_path, prefix, ref_files)
    if resolved is None:
        return None
    addr_path, parent_path = resolved
    try:
        addr_doc = ff.read(addr_path)
        parent_doc = ff.read(parent_path)
    except (OSError, ff.ParseError, ValueError):
        return None
    addr = _extract_label_list(addr_doc)
    parent = _extract_label_list(parent_doc)
    if addr is None or parent is None or addr.shape != gold_arr.shape:
        return None
    defined = (addr >= 0) & (addr < len(parent))
    return {bare_path: (gold_arr, defined, is_binary)}


_ORIENTATION_SIBLINGS = ("orientation1", "orientation2", "orientation3")
_ORIENTATION_CHECK_NAMES = (*_ORIENTATION_SIBLINGS, "Q")
_FRAME_ROTATION_PAIRS = (("pi", "piGlobal"), ("tau", "tauGlobal"))
_FRAME_ROTATION_NAMES = frozenset(
    {"Q", *(name for pair in _FRAME_ROTATION_PAIRS for name in pair)}
)


def _extract_bare_float_array(doc: ff.Dict) -> np.ndarray | None:
    """Extract the top-level bare numeric `ff.Arr` from a parsed FoamFile as float64."""
    bare = next((v for k, v in doc.entries if k is None), None)
    if not bare:
        return None
    for item in bare:
        if isinstance(item, ff.Arr):
            try:
                return np.asarray(item.data, dtype=float)
            except (TypeError, ValueError, OverflowError):
                return None
    return None


def _resolve_orientation_gold_sibling(
    exp_path: str | os.PathLike[str],
    prefix: str,
    sib_name: str,
    ref_files: Mapping[str, str | os.PathLike[str]] | None,
) -> tuple[str | os.PathLike[str], bool] | None:
    """Locate a trusted gold sibling (`orientation1..3` or `Q`) via `ref_files` or `exp_path`."""
    if ref_files is not None and prefix:
        parent = prefix.rsplit("/", 1)[0] if "/" in prefix else ""
        for is_gz in (False, True):
            rel = f"{sib_name}.gz" if is_gz else sib_name
            key = f"{parent}/{rel}" if parent else rel
            if key in ref_files and os.path.isfile(ref_files[key]):
                return ref_files[key], is_gz
    exp_dir = os.path.dirname(os.fspath(exp_path))
    for is_gz in (False, True):
        cand = os.path.join(exp_dir, f"{sib_name}.gz" if is_gz else sib_name)
        if os.path.isfile(cand):
            return cand, is_gz
    return None


def _read_untrusted_foam_float_array(
    gold_path: str | os.PathLike[str],
    cand_path: str,
    is_gz: bool,
    gold_doc: ff.Dict,
) -> np.ndarray | None:
    """Safely read and parse an untrusted candidate sibling FoamFile with size/token bounds."""
    if os.path.islink(cand_path) or not os.path.isfile(cand_path):
        return None
    try:
        gold_size = os.path.getsize(gold_path)
        cand_size = os.path.getsize(cand_path)
        cap = _candidate_cap(gold_size)
        if is_gz:
            if cand_size > max(cap * 2, MIN_CANDIDATE_CAP_BYTES):
                return None
            with open(cand_path, "rb") as f:
                raw = ff._gunzip(f.read(), max_bytes=cap)
        else:
            if cand_size > cap:
                return None
            with open(cand_path, "rb") as f:
                raw = f.read()
        max_tokens = max(1_000_000, 8 * _count_nodes(gold_doc))
        doc = ff.parse(raw, decompress=False, max_tokens=max_tokens)
    except Exception:  # noqa: BLE001 - untrusted candidate bytes
        return None
    return _extract_bare_float_array(doc)


def _check_orientation_triad(
    exp_path: str | os.PathLike[str],
    cand_path: str | os.PathLike[str],
    prefix: str,
    res: Result,
    ref_files: Mapping[str, str | os.PathLike[str]] | None,
) -> None:
    """When comparing `orientation{1,2,3}` or `Q` in a cloud whose gold triad forms proper
    SO(3) rotations, verify the candidate triad also forms proper SO(3) and matches candidate `Q`."""
    name = (prefix or os.path.basename(os.fspath(exp_path))).rsplit("/", 1)[-1]
    stem = name[:-3] if name.endswith(".gz") else name
    if stem not in _ORIENTATION_CHECK_NAMES:
        return
    gold_sibs: list[tuple[str, str | os.PathLike[str], bool, ff.Dict, np.ndarray]] = []
    for sib in _ORIENTATION_SIBLINGS:
        found = _resolve_orientation_gold_sibling(exp_path, prefix, sib, ref_files)
        if found is None:
            return
        g_path, is_gz = found
        try:
            g_doc = ff.read(g_path)
        except (OSError, ff.ParseError, ValueError):
            return
        g_arr = _extract_bare_float_array(g_doc)
        if (
            g_arr is None
            or g_arr.ndim != 2
            or g_arr.shape[1] != 3
            or g_arr.shape[0] < 1
        ):
            return
        gold_sibs.append((sib, g_path, is_gz, g_doc, g_arr))
    n_rows = gold_sibs[0][4].shape[0]
    if any(
        arr.shape != (n_rows, 3) or not np.all(np.isfinite(arr))
        for *_, arr in gold_sibs
    ):
        return
    g_mat = np.stack([arr for *_, arr in gold_sibs], axis=2)
    eye3 = np.eye(3, dtype=float)
    g_orth_err = float(np.max(np.abs(g_mat @ np.swapaxes(g_mat, -1, -2) - eye3)))
    g_det_err = float(np.max(np.abs(np.linalg.det(g_mat) - 1.0)))
    if g_orth_err >= 1e-3 or g_det_err >= 1e-3:
        return

    cand_dir = os.path.dirname(os.fspath(cand_path))
    cand_arrs: list[np.ndarray] = []
    for sib, g_path, is_gz, g_doc, _ in gold_sibs:
        c_sib = os.path.join(cand_dir, f"{sib}.gz" if is_gz else sib)
        c_arr = _read_untrusted_foam_float_array(g_path, c_sib, is_gz, g_doc)
        if (
            c_arr is None
            or c_arr.shape != (n_rows, 3)
            or not np.all(np.isfinite(c_arr))
        ):
            res.fail(prefix, f"orientation triad sibling {sib} missing or invalid")
            return
        cand_arrs.append(c_arr)
    c_mat = np.stack(cand_arrs, axis=2)
    with np.errstate(over="ignore", invalid="ignore"):
        c_orth_err = float(np.max(np.abs(c_mat @ np.swapaxes(c_mat, -1, -2) - eye3)))
        c_det_err = float(np.max(np.abs(np.linalg.det(c_mat) - 1.0)))
    if (
        not math.isfinite(c_orth_err)
        or not math.isfinite(c_det_err)
        or c_orth_err >= 1e-2
        or c_det_err >= 1e-2
    ):
        res.fail(
            prefix,
            "orientation triad violates SO(3) orthogonality "
            f"(max orth error {c_orth_err:.3g}, max |det-1| {c_det_err:.3g})",
        )
        return

    q_found = _resolve_orientation_gold_sibling(exp_path, prefix, "Q", ref_files)
    if q_found is None:
        return
    q_gpath, q_gz = q_found
    try:
        q_gdoc = ff.read(q_gpath)
    except (OSError, ff.ParseError, ValueError):
        return
    q_garr = _extract_bare_float_array(q_gdoc)
    if q_garr is None or q_garr.shape != (n_rows, 9) or not np.all(np.isfinite(q_garr)):
        return
    q_gmat = q_garr.reshape(n_rows, 3, 3)
    match_cols = float(np.max(np.abs(q_gmat - g_mat))) < 1e-2
    match_rows = not match_cols and (
        float(np.max(np.abs(q_gmat - np.swapaxes(g_mat, 1, 2)))) < 1e-2
    )
    if not (match_cols or match_rows):
        return
    q_cpath = os.path.join(cand_dir, "Q.gz" if q_gz else "Q")
    q_carr = _read_untrusted_foam_float_array(q_gpath, q_cpath, q_gz, q_gdoc)
    if q_carr is None or q_carr.shape != (n_rows, 9) or not np.all(np.isfinite(q_carr)):
        res.fail(prefix, "sibling Q tensor missing or invalid for orientation triad")
        return
    q_cmat = q_carr.reshape(n_rows, 3, 3)
    expected_q = c_mat if match_cols else np.swapaxes(c_mat, 1, 2)
    q_diff = float(np.max(np.abs(q_cmat - expected_q)))
    if not math.isfinite(q_diff) or q_diff >= 1e-2:
        res.fail(
            prefix,
            f"orientation triad inconsistent with sibling Q tensor (max diff {q_diff:.3g})",
        )


def _check_frame_rotation_consistency(
    exp_path: str | os.PathLike[str],
    cand_path: str | os.PathLike[str],
    prefix: str,
    res: Result,
    ref_files: Mapping[str, str | os.PathLike[str]] | None,
) -> None:
    """When comparing `Q`, `pi`/`piGlobal`, or `tau`/`tauGlobal` in a cloud where gold satisfies
    `global == Q @ local`, require the candidate's own files to preserve `c_global ≈ c_Q @ c_local`."""
    name = (prefix or os.path.basename(os.fspath(exp_path))).rsplit("/", 1)[-1]
    stem = name[:-3] if name.endswith(".gz") else name
    if stem not in _FRAME_ROTATION_NAMES:
        return
    pairs = (
        _FRAME_ROTATION_PAIRS
        if stem == "Q"
        else tuple(p for p in _FRAME_ROTATION_PAIRS if stem in p)
    )
    q_found = _resolve_orientation_gold_sibling(exp_path, prefix, "Q", ref_files)
    if q_found is None:
        return
    q_gpath, q_gz = q_found
    try:
        q_gdoc = ff.read(q_gpath)
    except (OSError, ff.ParseError, ValueError):
        return
    q_garr = _extract_bare_float_array(q_gdoc)
    if (
        q_garr is None
        or q_garr.ndim != 2
        or q_garr.shape[1] != 9
        or q_garr.shape[0] < 1
        or not np.all(np.isfinite(q_garr))
    ):
        return
    n_rows = q_garr.shape[0]
    q_gmat = q_garr.reshape(n_rows, 3, 3)

    cand_dir = os.path.dirname(os.fspath(cand_path))
    q_cmat: np.ndarray | None = None
    for local_name, global_name in pairs:
        loc_found = _resolve_orientation_gold_sibling(
            exp_path, prefix, local_name, ref_files
        )
        glb_found = _resolve_orientation_gold_sibling(
            exp_path, prefix, global_name, ref_files
        )
        if loc_found is None or glb_found is None:
            continue
        loc_gpath, loc_gz = loc_found
        glb_gpath, glb_gz = glb_found
        try:
            loc_gdoc = ff.read(loc_gpath)
            glb_gdoc = ff.read(glb_gpath)
        except (OSError, ff.ParseError, ValueError):
            continue
        loc_garr = _extract_bare_float_array(loc_gdoc)
        glb_garr = _extract_bare_float_array(glb_gdoc)
        if (
            loc_garr is None
            or glb_garr is None
            or loc_garr.shape != (n_rows, 3)
            or glb_garr.shape != (n_rows, 3)
            or not np.all(np.isfinite(loc_garr))
            or not np.all(np.isfinite(glb_garr))
        ):
            continue
        with np.errstate(over="ignore", invalid="ignore"):
            g_expected = np.einsum("nij,nj->ni", q_gmat, loc_garr)
        gold_scale = max(
            float(np.max(np.abs(glb_garr))), float(np.max(np.abs(g_expected)))
        )
        if not math.isfinite(gold_scale) or gold_scale <= 0.0:
            continue
        if float(np.max(np.abs(glb_garr - g_expected))) > 1e-3 * gold_scale:
            continue

        if q_cmat is None:
            q_cpath = (
                os.fspath(cand_path)
                if stem == "Q"
                else os.path.join(cand_dir, "Q.gz" if q_gz else "Q")
            )
            q_carr = _read_untrusted_foam_float_array(q_gpath, q_cpath, q_gz, q_gdoc)
            if (
                q_carr is None
                or q_carr.shape != (n_rows, 9)
                or not np.all(np.isfinite(q_carr))
            ):
                res.fail(
                    prefix,
                    f"sibling Q tensor missing or invalid for {global_name} consistency",
                )
                return
            q_cmat = q_carr.reshape(n_rows, 3, 3)

        loc_cpath = (
            os.fspath(cand_path)
            if stem == local_name
            else os.path.join(cand_dir, f"{local_name}.gz" if loc_gz else local_name)
        )
        glb_cpath = (
            os.fspath(cand_path)
            if stem == global_name
            else os.path.join(cand_dir, f"{global_name}.gz" if glb_gz else global_name)
        )
        loc_carr = _read_untrusted_foam_float_array(
            loc_gpath, loc_cpath, loc_gz, loc_gdoc
        )
        glb_carr = _read_untrusted_foam_float_array(
            glb_gpath, glb_cpath, glb_gz, glb_gdoc
        )
        if (
            loc_carr is None
            or glb_carr is None
            or loc_carr.shape != (n_rows, 3)
            or glb_carr.shape != (n_rows, 3)
            or not np.all(np.isfinite(loc_carr))
            or not np.all(np.isfinite(glb_carr))
        ):
            res.fail(
                prefix,
                f"frame-rotation sibling {local_name}/{global_name} missing or invalid",
            )
            return
        with np.errstate(over="ignore", invalid="ignore"):
            c_expected = np.einsum("nij,nj->ni", q_cmat, loc_carr)
            c_scale = max(
                float(np.max(np.abs(glb_carr))), float(np.max(np.abs(c_expected)))
            )
            c_err = float(np.max(np.abs(glb_carr - c_expected)))
        if (
            not math.isfinite(c_scale)
            or c_scale <= 0.0
            or not math.isfinite(c_err)
            or c_err > 1e-2 * c_scale
        ):
            res.fail(
                prefix,
                f"{global_name} inconsistent with Q @ {local_name} "
                f"(max relative error {c_err / c_scale if c_scale > 0 else float('inf'):.3g})",
            )
            return


def _compare_foam(
    g: ff.Dict,
    cd: bytes,
    tols: Mapping[str, float],
    res: Result,
    prefix: str,
    calibrating: bool,
    *,
    decompress: bool = False,
    defined_masks: Mapping[str, np.ndarray] | None = None,
) -> Result:
    max_tokens = max(1_000_000, 8 * _count_nodes(g))
    try:
        c = ff.parse(cd, decompress=decompress, max_tokens=max_tokens)
    except ff.ParseError as e:
        res.fail(prefix, f"not a valid OpenFOAM file: {e}")
        return res
    except (
        Exception  # noqa: BLE001 - The submission wrote these bytes.
    ) as e:  # e.g. brackets nested too deep to read, a number of 5,000 digits
        res.fail(prefix, f"not a valid OpenFOAM file: {type(e).__name__}")
        return res
    sparse_tols = None if calibrating else _index_sparse_tols(tols)
    _walk(prefix, g, c, tols, res, calibrating, defined_masks, sparse_tols)
    return res


def compare_file(
    exp_path: str | os.PathLike[str],
    cand_path: str | os.PathLike[str],
    tols: Mapping[str, float] | None = None,
    res: Result | None = None,
    prefix: str = "",
    calibrating: bool = False,
    *,
    ref_files: Mapping[str, str | os.PathLike[str]] | None = None,
) -> Result:
    """Compare a reference file with the corresponding submitted output.

    Args:
        exp_path: Reference file from the dataset.
        cand_path: Output produced by the submission.
        tols: Calibrated tolerances by field path.
        res: Existing comparison result to extend.
        prefix: Path used to identify file-level mismatches.
        calibrating: Collect spreads across reference runs.

    Returns:
        The accumulated differences or calibration spreads.
    """
    tols = tols or {}
    res = res or Result()
    with open(exp_path, "rb") as f:
        gd = f.read()
    cand_size = os.path.getsize(cand_path)
    with open(cand_path, "rb") as f:
        cd_head = f.read(2)
    gd_gz = gd[:2] == _GZIP
    cd_gz = cd_head == _GZIP
    if gd_gz:
        if not cd_gz:
            res.fail(prefix, "expected compressed")
            return res
        try:
            gd_raw = ff._gunzip(gd)
        except ff.ParseError:
            if cand_size != len(gd):
                res.fail(prefix, "differs (compared byte for byte)")
                return res
            with open(cand_path, "rb") as f:
                cd = f.read()
            if gd != cd:
                res.fail(prefix, "differs (compared byte for byte)")
            return res
        is_foam = _is_foam(gd_raw)
        cap = _candidate_cap(len(gd_raw))
        compressed_cap = max(cap * 2, MIN_CANDIDATE_CAP_BYTES)
        if cand_size > compressed_cap:
            label = "not a valid OpenFOAM file" if is_foam else "invalid gzip file"
            res.fail(prefix, f"{label}: compressed content too large")
            return res
        with open(cand_path, "rb") as f:
            cd = f.read()
        try:
            cd_raw = ff._gunzip(cd, max_bytes=cap)
        except ff.ParseError as e:
            label = "not a valid OpenFOAM file" if is_foam else "invalid gzip file"
            res.fail(prefix, f"{label}: {e}")
            return res
        if is_foam:
            try:
                g = ff.parse(gd_raw, decompress=False)
            except ff.ParseError:
                return _compare_raw(gd_raw, cd_raw, tols, res, prefix, calibrating)
            defined_masks = (
                None
                if calibrating
                else _mesh_level_defined_mask(g, exp_path, prefix, ref_files)
            )
            _compare_foam(
                g,
                cd_raw,
                tols,
                res,
                prefix,
                calibrating,
                decompress=False,
                defined_masks=defined_masks,
            )
            if not calibrating and res.ok:
                _check_orientation_triad(exp_path, cand_path, prefix, res, ref_files)
                if res.ok:
                    _check_frame_rotation_consistency(
                        exp_path, cand_path, prefix, res, ref_files
                    )
            return res
        return _compare_raw(gd_raw, cd_raw, tols, res, prefix, calibrating)
    cap = _candidate_cap(len(gd))
    if _is_foam(gd):
        if cd_gz:
            res.fail(prefix, "expected uncompressed")
            return res
        try:
            g = ff.parse(gd, decompress=False)
        except ff.ParseError:
            if cand_size != len(gd):
                res.fail(prefix, "differs (compared byte for byte)")
                return res
            with open(cand_path, "rb") as f:
                cd = f.read()
            if gd != cd:
                res.fail(prefix, "differs (compared byte for byte)")
            return res
        if cand_size > cap:
            res.fail(
                prefix,
                f"not a valid OpenFOAM file: output file too large ({cand_size} bytes > {cap} byte limit)",
            )
            return res
        with open(cand_path, "rb") as f:
            cd = f.read()
        defined_masks = (
            None
            if calibrating
            else _mesh_level_defined_mask(g, exp_path, prefix, ref_files)
        )
        _compare_foam(
            g,
            cd,
            tols,
            res,
            prefix,
            calibrating,
            decompress=False,
            defined_masks=defined_masks,
        )
        if not calibrating and res.ok:
            _check_orientation_triad(exp_path, cand_path, prefix, res, ref_files)
            if res.ok:
                _check_frame_rotation_consistency(
                    exp_path, cand_path, prefix, res, ref_files
                )
        return res
    if cand_size > cap:
        if b"\x00" in gd:
            res.fail(prefix, "binary file differs")
            return res
        try:
            gd.decode("utf-8")
        except UnicodeDecodeError:
            res.fail(prefix, "binary file differs")
        else:
            res.fail(
                prefix,
                f"output file too large ({cand_size} bytes > {cap} byte limit)",
            )
        return res
    with open(cand_path, "rb") as f:
        cd = f.read()
    return _compare_raw(gd, cd, tols, res, prefix, calibrating)


def list_files(root, ignore=(), onerror=None) -> list[str]:
    out = []
    for d, dirs, files in os.walk(root, onerror=onerror):
        dirs.sort()
        entries = list(files)
        for name in dirs:
            if os.path.islink(os.path.join(d, name)):
                entries.append(name)
        for f in sorted(entries):
            full = os.path.join(d, f)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if os.path.islink(full) or not any(re.fullmatch(p, rel) for p in ignore):
                out.append(rel)
    return out


def compare_tree(
    exp_dir, cand_dir, files=None, tols=None, ignore=(), calibrating=False
) -> Result:
    """Same set of files (or just `files`), each compared."""
    tols = tols or {}
    res = Result()
    gf = files if files is not None else list_files(exp_dir, ignore)
    if files is None:
        cf = list_files(cand_dir, ignore)
        missing = sorted(set(gf) - set(cf))
        extra = sorted(set(cf) - set(gf))
        for m in missing[:MAX_REPORTED]:
            res.fail(m, "missing")
        res.n_mismatches += max(0, len(missing) - MAX_REPORTED)
        for e in extra[:MAX_REPORTED]:
            res.fail(e, "not expected")
        res.n_mismatches += max(0, len(extra) - MAX_REPORTED)
    for rel in gf:
        cp = os.path.join(cand_dir, rel)
        if not os.path.isfile(cp):
            if files is not None:
                res.fail(rel, "missing")
            continue
        compare_file(os.path.join(exp_dir, rel), cp, tols, res, rel, calibrating)
    return res


def spreads_tree(a, b, files=None, ignore=()) -> Result:
    return compare_tree(a, b, files, ignore=ignore, calibrating=True)
