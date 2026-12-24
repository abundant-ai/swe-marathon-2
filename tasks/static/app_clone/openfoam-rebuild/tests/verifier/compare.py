"""Compares output with the expected output.

Text is compared exactly. Integers must be equal. Any other number may differ by max(tolerance
for its path, one unit in the last digit printed by OpenFOAM, at most one in the sixth
significant digit in exponent form); binary numbers by a relative 1e-12. Files the reader cannot interpret
must be identical byte for byte. With calibrating=True nothing is
judged: the largest difference per path is recorded instead.
"""

from __future__ import annotations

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
_MESH_LEVEL_PATH = re.compile(r"(?:^|/)polyMesh/(?:point|cell)Level/-#\d+$")
_MESH_LEVEL_OUTLIER_FRACTION = 0.001
_MESH_LEVEL_MIN_SIZE = 1000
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
        self.spreads[path] = max(self.spreads.get(path, 0.0), d)


def _numbers(
    path: str,
    g: np.ndarray | list[float],
    c: np.ndarray | list[float],
    units: np.ndarray | float,
    tols: Mapping[str, float],
    res: Result,
    calibrating: bool,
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
        tols: Empirical absolute tolerances by path.
        res: Accumulates the first mismatch or the measured spread.
        calibrating: Whether this compares two reference runs.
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
        res.spread(path, float(d.max()) if d.size else 0.0)
        return
    tol = tols.get(path, 0.0)
    finite = np.isfinite(g) & np.isfinite(c)
    nonfinite_bad = ~finite & ~(both_nan | same_inf)
    if (
        tol > 0
        and math.isfinite(tol)
        and g.size >= _MESH_LEVEL_MIN_SIZE
        and _MESH_LEVEL_PATH.search(path)
    ):
        unit_roundoff = np.where(
            finite & (units > 0), 4 * np.finfo(float).eps * np.abs(g), 0
        )
        exact_bad = (finite & (d > units + unit_roundoff)) | nonfinite_bad
        if not exact_bad.any():
            return
        if (
            not nonfinite_bad.any()
            and int(exact_bad.sum()) / g.size <= _MESH_LEVEL_OUTLIER_FRACTION
        ):
            return
        idx = np.argwhere(exact_bad)
        i = tuple(idx[0])
        res.fail(
            path,
            f"{int(exact_bad.sum())} of {g.size} numbers differ; first at {list(i)}: "
            f"expected {g[i]!r}, got {c[i]!r} (allowed {float(np.broadcast_to(units, g.shape)[i]):.3g})",
        )
        return
    allowed = np.maximum(tol, units)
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


def _walk(
    path: str, g: Any, c: Any, tols: Mapping[str, float], res: Result, calibrating: bool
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
        if g.is_int and (c.is_int or g.texts is None) and path not in tols:
            if not np.array_equal(g.data.astype(object), c.data.astype(object)):
                if calibrating:
                    res.spread(
                        path,
                        float(
                            np.abs(g.data.astype(object) - c.data.astype(object)).max()
                        ),
                    )
                    res.int_paths.add(path)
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
                if path not in tols and exact.any():
                    if not np.array_equal(
                        g.data[exact].astype(object), c.data[exact].astype(object)
                    ):
                        if calibrating:
                            res.spread(
                                path,
                                float(
                                    np.abs(
                                        g.data[exact].astype(object)
                                        - c.data[exact].astype(object)
                                    ).max()
                                ),
                            )
                            res.int_paths.add(path)
                        else:
                            res.fail(path, "integer list differs")
                            return
                    if g.data.dtype == object or c.data.dtype == object:
                        g_num = np.where(exact, 0.0, g.data)
                        c_num = np.where(exact, 0.0, c.data)
            _numbers(path, g_num, c_num, units, tols, res, calibrating)
            return
        elif g.is_int:
            units = 0.0
        else:
            finite = np.abs(g.data[np.isfinite(g.data)])
            units = _BINARY_REL * (finite.max() if finite.size else 0.0)
        _numbers(path, g.data, c.data, units, tols, res, calibrating)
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
            _walk(f"{path}[{i}]", a, b, tols, res, calibrating)
        return
    if isinstance(g, ff.Dict):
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


def _value(path, vg, vc, tols, res, calibrating):
    if len(vg) != len(vc):
        res.fail(path, f"{len(vg)} items expected, got {len(vc)}")
        return
    for j, (a, b) in enumerate(zip(vg, vc)):
        _walk(path if len(vg) == 1 else f"{path}#{j}", a, b, tols, res, calibrating)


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


def compare_lines(
    expected: list[str],
    cand: list[str],
    tols=None,
    res=None,
    prefix="",
    calibrating=False,
) -> Result:
    """Line by line: text exact, numbers within tolerance. A number's path is the line with
    numbers replaced by '#', plus its position in the line."""
    tols = tols or {}
    res = res or Result()
    if len(expected) != len(cand):
        res.fail(
            prefix or "output",
            f"{len(expected)} lines expected, got {len(cand)}"
            + _first_diff(expected, cand),
        )
        return res
    for n, (lg, lc) in enumerate(zip(expected, cand), 1):
        lg_lits, lg_nums = _split_line(lg)
        lc_lits, lc_nums = _split_line(lc)
        if lg_lits != lc_lits or len(lg_nums) != len(lc_nums):
            res.fail(f"{prefix}line {n}", f"expected {lg!r}, got {lc!r}")
            continue
        sg = "#".join(lg_lits)
        for k, (tg, tc) in enumerate(zip(lg_nums, lc_nums, strict=True)):
            key = f"{prefix}{sg}#{k}"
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


def _compare_foam(
    g: ff.Dict,
    cd: bytes,
    tols: Mapping[str, float],
    res: Result,
    prefix: str,
    calibrating: bool,
    *,
    decompress: bool = False,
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
    _walk(prefix, g, c, tols, res, calibrating)
    return res


def compare_file(
    exp_path: str | os.PathLike[str],
    cand_path: str | os.PathLike[str],
    tols: Mapping[str, float] | None = None,
    res: Result | None = None,
    prefix: str = "",
    calibrating: bool = False,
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
            return _compare_foam(
                g, cd_raw, tols, res, prefix, calibrating, decompress=False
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
        return _compare_foam(g, cd, tols, res, prefix, calibrating, decompress=False)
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
