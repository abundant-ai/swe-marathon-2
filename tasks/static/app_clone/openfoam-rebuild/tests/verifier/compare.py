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
_COLLAPSE_MIN_L2_RATIO = 0.5
_COLLAPSE_MIN_SIG_RATIO = 0.25
_COLLAPSE_MIN_GOLD_STD = 1e-3
_COLLAPSE_MIN_STD_RATIO = 0.05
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


def _magnitude_runs(col_d: np.ndarray) -> list[tuple[int, int]]:
    """Return inclusive (start, end) contiguous runs of `col_d > 0` within one decade."""
    if not col_d.size:
        return []
    pos = col_d > 0
    if not pos.any():
        return []
    buckets = np.full(col_d.size, _BUCKET_ZERO, dtype=np.int64)
    inf_mask = pos & np.isinf(col_d)
    fin_mask = pos & ~inf_mask
    if fin_mask.any():
        buckets[fin_mask] = np.floor(
            np.log10(np.maximum(col_d[fin_mask], 1e-300)) + 0.5
        ).astype(np.int64)
    if inf_mask.any():
        buckets[inf_mask] = _BUCKET_INF
    changes = np.flatnonzero(buckets[1:] != buckets[:-1]) + 1
    bounds = np.concatenate(([0], changes, [col_d.size]))
    raw = [
        (int(s), int(e) - 1)
        for s, e in itertools.pairwise(bounds)
        if buckets[s] != _BUCKET_ZERO
    ]
    if len(raw) <= 1:
        return raw
    merged: list[tuple[int, int]] = []
    cur_s, cur_e = raw[0]
    cur_slice = col_d[cur_s : cur_e + 1]
    cur_min = float(cur_slice.min())
    cur_max = float(cur_slice.max())
    for s, e in raw[1:]:
        nxt_slice = col_d[s : e + 1]
        nxt_min = float(nxt_slice.min())
        nxt_max = float(nxt_slice.max())
        comb_min = min(cur_min, nxt_min)
        comb_max = max(cur_max, nxt_max)
        if s == cur_e + 1 and math.isfinite(comb_max) and comb_max <= 10.0 * comb_min:
            cur_e = e
            cur_min = comb_min
            cur_max = comb_max
        else:
            merged.append((cur_s, cur_e))
            cur_s, cur_e, cur_min, cur_max = s, e, nxt_min, nxt_max
    merged.append((cur_s, cur_e))
    return merged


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
    res.spread(k, float(col_d[start : end + 1].max()))
    if mark_all_int or (col_int is not None and bool(col_int[start : end + 1].any())):
        res.int_paths.add(k)


def _record_array_spreads(
    path: str,
    d: np.ndarray,
    res: Result,
    *,
    mark_int: bool | np.ndarray = False,
) -> None:
    """Record sparse per-index or magnitude-partitioned contiguous-run spreads for differing positions."""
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
    n_var = int(np.count_nonzero(nz_mask))
    if n_var == 0:
        return
    if n_var <= _MAX_SPARSE_SPREADS:
        for idx_arr in np.argwhere(nz_mask):
            idx = tuple(int(i) for i in idx_arr)
            k = f"{path}{_SPARSE_INDEX_SEP}{','.join(str(i) for i in idx)}"
            res.spread(k, float(d[idx]))
            if mark_all_int or (int_mask is not None and bool(int_mask[idx])):
                res.int_paths.add(k)
        return
    # Too many varying positions for per-element keys: partition varying positions into
    # contiguous same-decade runs (never merging stable d == 0 positions or distinct
    # magnitude regimes like 10.0 vs 1e-4). If high-frequency noise produces more than
    # _MAX_SPARSE_SPREADS decade transitions, chunk each contiguous d > 0 span locally.
    tail_shape = d.shape[1:]
    tail_indices = [()] if not tail_shape else list(np.ndindex(tail_shape))
    per_tail_runs: list[tuple[tuple[int, ...], list[tuple[int, int]]]] = []
    total_runs = 0
    for tail in tail_indices:
        col_d = d if not tail else d[(slice(None), *tail)]
        runs = _magnitude_runs(col_d)
        per_tail_runs.append((tail, runs))
        total_runs += len(runs)
    if total_runs <= _MAX_SPARSE_SPREADS:
        for tail, runs in per_tail_runs:
            col_d = d if not tail else d[(slice(None), *tail)]
            col_int = (
                None
                if int_mask is None
                else (int_mask if not tail else int_mask[(slice(None), *tail)])
            )
            tail_suffix = "" if not tail else "," + ",".join(str(i) for i in tail)
            for start, end in runs:
                _emit_run(
                    path, tail_suffix, start, end, col_d, col_int, mark_all_int, res
                )
        return
    chunk = max(1, (n_var + _MAX_SPARSE_SPREADS - 1) // _MAX_SPARSE_SPREADS)
    for tail in tail_indices:
        col_d = d if not tail else d[(slice(None), *tail)]
        col_mask = nz_mask if not tail else nz_mask[(slice(None), *tail)]
        col_int = (
            None
            if int_mask is None
            else (int_mask if not tail else int_mask[(slice(None), *tail)])
        )
        tail_suffix = "" if not tail else "," + ",".join(str(i) for i in tail)
        for span_start, span_end in _contiguous_runs(col_mask):
            pos = span_start
            while pos <= span_end:
                sub_end = min(span_end, pos + chunk - 1)
                _emit_run(
                    path, tail_suffix, pos, sub_end, col_d, col_int, mark_all_int, res
                )
                pos = sub_end + 1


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
                if n_sig_g >= _COLLAPSE_MIN_SIG_COUNT:
                    if not np.any(c_fin != 0.0):
                        res.fail(
                            path,
                            f"collapsed to all zeros ({n_sig_g} of {g_fin.size} expected nonzero)",
                        )
                        return
                    l1_ratio = c_l1 / g_l1
                    l2_ratio = c_l2 / g_l2
                    if (
                        l1_ratio < _COLLAPSE_MIN_L1_RATIO
                        or l2_ratio < _COLLAPSE_MIN_L2_RATIO
                    ):
                        res.fail(
                            path,
                            f"field norm collapsed (L1 ratio {l1_ratio:.3g}, L2 ratio {l2_ratio:.3g})",
                        )
                        return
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
                    if g.ndim > 1:
                        finite_rows = finite.all(axis=tuple(range(1, g.ndim)))
                        g_rows = g[finite_rows]
                        c_rows = c[finite_rows]
                    else:
                        g_rows = g_fin
                        c_rows = c_fin
                    if g_rows.shape[0] >= _COLLAPSE_MIN_SIG_COUNT:
                        g_rows_max = float(np.abs(g_rows).max())
                        if g_rows_max > 0.0:
                            g_rows_s = g_rows / g_rows_max
                            g_centered = (
                                g_rows_s - g_rows_s.mean(axis=0, keepdims=True)
                            ).ravel()
                            g_norm = float(np.linalg.norm(g_centered))
                            g_std = g_norm / math.sqrt(g_rows_s.size)
                            if g_std > _COLLAPSE_MIN_GOLD_STD:
                                c_centered: np.ndarray | None = None
                                c_norm = 0.0
                                if bool(np.all(c_rows == c_rows[0])):
                                    c_std = 0.0
                                else:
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
                                                c_std = c_std_unit * (
                                                    c_scale / g_rows_max
                                                )
                                std_ratio = c_std / g_std
                                if std_ratio < _COLLAPSE_MIN_STD_RATIO:
                                    res.fail(
                                        path,
                                        f"field variation collapsed (std ratio {std_ratio:.3g})",
                                    )
                                    return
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
        if not calibrating and defined_masks and path in defined_masks:
            defined = defined_masks[path]
            if not c.is_int or c.data.dtype.kind != "i":
                res.fail(path, "integer list with finite 64-bit labels expected")
                return
            if defined.any():
                g_i64 = g.data.astype(np.int64, copy=False)
                c_i64 = c.data.astype(np.int64, copy=False)
                diff = defined & (g_i64 != c_i64)
                if diff.any():
                    idx = np.argwhere(diff)
                    i = tuple(idx[0])
                    res.fail(
                        path,
                        f"{int(diff.sum())} of {int(defined.sum())} defined mesh-level "
                        f"numbers differ; first at {list(i)}: "
                        f"expected {int(g_i64[i])!r}, got {int(c_i64[i])!r}",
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
    if len(vg) != len(vc):
        res.fail(path, f"{len(vg)} items expected, got {len(vc)}")
        return
    for j, (a, b) in enumerate(zip(vg, vc)):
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
_LEGACY_VOLATILE_PREFIX = re.compile(
    r"^(?:(?:.+/)?optimisation/CPUcost:|(?:.+/)?TDAC/cpu_[^/:]+\.out:|(?:.+/)?[^/:]+\.xmol:)$"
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
    memory, CPU-cost, or stochastic xmol coordinate template (d964394 compatibility)."""
    if _LEGACY_VOLATILE_PREFIX.match(prefix):
        return True
    return bool(_LEGACY_VOLATILE_SKELETON.search(line_skeleton))


def is_valid_masked_key(key: str) -> bool:
    """Validate a manifest `masked` key: occurrence-indexed (`#<occ>#<col>`) keys are
    always valid; legacy unindexed (`#<col>`) keys are accepted only for verified volatile
    templates so stable repeated lines cannot be masked ambiguously."""
    if _OCC_MASKED_KEY.search(key):
        return True
    base, sep, col = key.rpartition("#")
    if not sep or not col.isdigit():
        return False
    if base.startswith("stdout "):
        prefix, sg = "stdout ", base[len("stdout ") :]
    elif base.startswith("stderr "):
        prefix, sg = "stderr ", base[len("stderr ") :]
    elif ":" in base:
        p, sg = base.split(":", 1)
        prefix = f"{p}:"
    else:
        prefix, sg = "", base
    return is_volatile_legacy_line_key(prefix, sg)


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
            g = ff.Num(float(tg), tg)
            c = ff.Num(float(tc), tc)
            sub = Result()
            _walk(key, g, c, tols, sub, calibrating)
            for p, d in sub.spreads.items():
                res.spread(p, d)
            res.int_paths |= sub.int_paths
            if sub.n_mismatches:
                res.fail(f"{prefix}line {n}", f"expected {lg!r}, got {lc!r}")
                break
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


def _extract_label_list(doc: ff.Dict) -> np.ndarray | None:
    """Extract a 1D signed-integer label list from a parsed labelIOList/labelList FoamFile."""
    bare = [vals for k, vals in doc.entries if k is None]
    if len(bare) != 1:
        return None
    items = bare[0]
    if len(items) == 2 and isinstance(items[0], ff.Num) and items[0].is_int:
        count = int(items[0].text)
        body = items[1]
        if (
            isinstance(body, ff.Arr)
            and body.is_int
            and body.data.ndim == 1
            and body.data.dtype.kind == "i"
            and len(body.data) == count
        ):
            return body.data.astype(np.int64, copy=False)
        if (
            isinstance(body, ff.Seq)
            and body.kind == "("
            and not body.items
            and count == 0
        ):
            return np.empty(0, dtype=np.int64)
        if (
            isinstance(body, ff.Seq)
            and body.kind == "{"
            and len(body.items) == 1
            and isinstance(body.items[0], ff.Num)
            and body.items[0].is_int
            and 0 <= count <= _MAX_UNIFORM_LABEL_LIST
        ):
            val = int(body.items[0].text)
            if -(1 << 63) <= val < (1 << 63):
                return np.full(count, val, dtype=np.int64)
        return None
    if len(items) == 1:
        body = items[0]
        if (
            isinstance(body, ff.Arr)
            and body.is_int
            and body.data.ndim == 1
            and body.data.dtype.kind == "i"
        ):
            return body.data.astype(np.int64, copy=False)
        if isinstance(body, ff.Seq) and body.kind == "(" and not body.items:
            return np.empty(0, dtype=np.int64)
    return None


def _extract_gold_level_array(
    doc: ff.Dict, prefix: str
) -> tuple[str, np.ndarray] | None:
    """Return (walk_path, int64_array) for a non-uniform bare label list in `doc`."""
    bare = [vals for k, vals in doc.entries if k is None]
    if len(bare) != 1:
        return None
    items = bare[0]
    if (
        len(items) == 2
        and isinstance(items[0], ff.Num)
        and items[0].is_int
        and isinstance(items[1], ff.Arr)
    ):
        arr = items[1]
        if arr.is_int and arr.data.ndim == 1 and arr.data.dtype.kind == "i":
            return f"{prefix}/-#1", arr.data.astype(np.int64, copy=False)
    if len(items) == 1 and isinstance(items[0], ff.Arr):
        arr = items[0]
        if arr.is_int and arr.data.ndim == 1 and arr.data.dtype.kind == "i":
            return f"{prefix}/-", arr.data.astype(np.int64, copy=False)
    return None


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
) -> dict[str, np.ndarray] | None:
    """Build an exact defined-index mask for decomposed `pointLevel`/`cellLevel` files.

    In OpenFOAM `decomposePar`, `pointProcAddressing`/`cellProcAddressing` can contain indices
    >= len(parent_level), where OpenFOAM leaves uninitialized values in the processor level file.
    When trusted sibling addressing and parent level files are present and every in-bounds entry
    of `g` matches `parent[addr]`, returns `{arr_path: defined_bool_mask}` so comparison enforces
    exact equality on defined positions and only requires valid finite labels on undefined ones.
    """
    extracted = _extract_gold_level_array(g, prefix)
    if extracted is None:
        return None
    arr_path, gold_arr = extracted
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
    if defined.any() and not np.array_equal(gold_arr[defined], parent[addr[defined]]):
        return None
    return {arr_path: defined}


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
            return _compare_foam(
                g,
                cd_raw,
                tols,
                res,
                prefix,
                calibrating,
                decompress=False,
                defined_masks=defined_masks,
            )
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
        return _compare_foam(
            g,
            cd,
            tols,
            res,
            prefix,
            calibrating,
            decompress=False,
            defined_masks=defined_masks,
        )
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
