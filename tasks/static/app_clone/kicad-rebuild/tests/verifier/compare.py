"""Compares one output file, or one output stream, with the recorded one."""

from __future__ import annotations

import io
import json
import math
import os
import re
import tempfile
import zipfile
from pathlib import Path

from . import render
from .contracts import EvaluationError
from .normalise import canonical, normalise

PLOTS = {".svg": "svg", ".pdf": "pdf", ".ps": "ps"}
NUMBER = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")


def _ext(rel: str) -> str:
    base = rel.rsplit("/", 1)[-1]
    return "." + base.rsplit(".", 1)[1].lower() if "." in base else ""


def _tolerance(token: str, fixed_point: bool = True) -> float:
    """One unit of the expected number's last printed digit; 0 for a short integer (a count, a
    pin number, a line number), which must match exactly. Integers of 5 or more digits are
    fixed-point coordinates (Gerber, drill, IPC-D-356), where one unit is rounding, but only in
    fabrication outputs (`fixed_point`); in KiCad's own files and in the output streams every
    integer is exact (format versions, counts)."""
    if re.fullmatch(r"[-+]?\d{1,4}", token) or (
        not fixed_point and re.fullmatch(r"[-+]?\d+", token)
    ):
        return 0.0
    mantissa = re.split(r"[eE]", token)[0]
    places = len(mantissa.split(".")[1]) if "." in mantissa else 0
    scale = 10 ** int(re.split(r"[eE]", token)[1]) if re.search(r"[eE]", token) else 1
    return 10**-places * scale * 1.0000001


def compare_text(expected: str, got: str, fixed_point: bool = True) -> str | None:
    """None if the texts match line by line, numbers within one unit of the expected number's last
    printed digit (short integers exactly; see _tolerance)."""
    e, g = expected.splitlines(), got.splitlines()
    for i, (a, b) in enumerate(zip(e, g), 1):
        if a == b:
            continue
        ta, tb = NUMBER.split(a), NUMBER.split(b)
        na, nb = NUMBER.findall(a), NUMBER.findall(b)
        if (
            ta != tb
            or len(na) != len(nb)
            or any(
                abs(float(x) - float(y)) > _tolerance(x, fixed_point)
                for x, y in zip(na, nb)
            )
        ):
            return f"line {i}: expected {a[:120]!r}, got {b[:120]!r}"
    if len(e) != len(g):
        return f"{len(e)} lines expected, got {len(g)}"
    return None


def _reject(name: str):
    raise ValueError(f"{name} is not JSON")


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _json_tolerance(a) -> float:
    """KiCad writes JSON numbers in their shortest round-trip form, so the printed digits are not
    a rounding: integers are exact, a whole number written as a float (10.0) or a bare mantissa
    (1e-05) allows only floating-point noise, others one unit of their last digit."""
    if isinstance(a, int):
        return 0.0
    token = repr(a)
    noise = 1e-9 * max(1.0, abs(a))
    if re.fullmatch(r"-?\d+\.0|-?\d+e[-+]?\d+", token):
        return noise
    return max(noise, _tolerance(token))


def _tree_diff(a, b, path="") -> str | None:
    if _number(a) and _number(b):
        if a != b and not (math.isfinite(b) and abs(a - b) <= _json_tolerance(a)):
            return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
        return None
    if type(a) is not type(b):
        return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f"{path or '/'}: keys {sorted(a)[:8]} expected, got {sorted(b)[:8]}"
        for k in a:
            d = _tree_diff(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path or '/'}: {len(a)} items expected, got {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = _tree_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    if a != b:
        return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
    return None


def compare_json(expected: str, got: str) -> str | None:
    try:
        b = json.loads(got, parse_constant=_reject)
    except ValueError:
        return "not valid JSON"
    return _tree_diff(json.loads(expected), b)


def plot_kind(rel: str) -> str | None:
    """ "svg", "pdf" or "ps" for a plot file, else None."""
    return PLOTS.get(_ext(rel))


def compare_plot_pages(expected_pages, got: str, rel: str) -> str | None:
    """None if the plot file at `got` renders to the recorded page images."""
    return render.compare_pages(expected_pages, got, plot_kind(rel))


def _text(data: bytes, rel: str, root: str, home: str | None) -> str | None:
    """The normalised, canonical text of a file, or None if it is not UTF-8 text."""
    try:
        t = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return canonical(rel, normalise(t, root, home))


def _compare_bytes(
    eb: bytes,
    gb: bytes,
    rel: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None,
    got_home: str | None,
) -> str | None:
    if eb == gb:
        return None
    et = _text(eb, rel, exp_root, exp_home)
    if et is None:
        return "content differs"
    gt = _text(gb, rel, got_root, got_home)
    if gt is None:
        return "not text"
    if _ext(rel) in (".json", ".gbrjob"):
        try:
            json.loads(et)
            return compare_json(et, gt)
        except ValueError:
            pass
    return compare_text(et, gt, fixed_point=not _ext(rel).startswith(".kicad_"))


def _members(data: bytes) -> dict[str, bytes] | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
    except (zipfile.BadZipFile, OSError):
        return None


def _compare_zip(eb: bytes, gb: bytes, roots) -> str | None:
    """Zip archives match if they hold the same members and each member matches."""
    e, g = _members(eb), _members(gb)
    if g is None:
        return "not a zip archive"
    if e is None:
        return "content differs" if eb != gb else None
    if sorted(e) != sorted(g):
        return f"members {sorted(e)[:6]} expected, got {sorted(g)[:6]}"
    for name in sorted(e):
        kind = plot_kind(name)
        if kind and e[name] != g[name]:
            with tempfile.TemporaryDirectory() as d:
                pe, pg = (
                    os.path.join(d, "e" + _ext(name)),
                    os.path.join(d, "g" + _ext(name)),
                )
                Path(pe).write_bytes(e[name])
                Path(pg).write_bytes(g[name])
                try:  # the recorded plot failing to render is the verifier's fault
                    want = render.pages(pe, kind)
                except Exception as err:
                    raise EvaluationError(
                        f"recorded plot {name} could not be rendered"
                    ) from err
                diff = render.compare_pages(want, pg, kind)
        else:
            diff = _compare_bytes(e[name], g[name], name, *roots)
        if diff:
            return f"{name}: {diff}"
    return None


def canonical_bytes(data: bytes, rel: str, root: str, home: str | None = None) -> bytes:
    """What the comparison sees of a file: for telling whether two runs' files would compare
    equal (zip members are taken one by one)."""
    if _ext(rel) == ".zip":
        m = _members(data)
        if m is not None:
            return b"\0".join(
                n.encode() + b"\0" + canonical_bytes(m[n], n, root, home)
                for n in sorted(m)
            )
    t = _text(data, rel, root, home)
    return data if t is None else t.encode()


def compare_file(
    expected: bytes,
    got: str,
    rel: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None = None,
    got_home: str | None = None,
) -> str | None:
    """None if the file at `got` matches the recorded content `expected`, else the first
    difference. Any UTF-8 file is compared as text after normalising paths and dates with each
    side's run folder and HOME; zip archives member by member; other files byte for byte."""
    gb = Path(got).read_bytes()
    if expected == gb:
        return None
    if _ext(rel) == ".zip":
        return _compare_zip(expected, gb, (exp_root, got_root, exp_home, got_home))
    return _compare_bytes(expected, gb, rel, exp_root, got_root, exp_home, got_home)


def compare_stream(
    expected: str,
    got: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None = None,
    got_home: str | None = None,
) -> str | None:
    return compare_text(
        normalise(expected, exp_root, exp_home),
        normalise(got, got_root, got_home),
        fixed_point=False,
    )
