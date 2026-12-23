"""Compares one output file, or one output stream, with the recorded one."""

from __future__ import annotations

import collections
import io
import json
import math
import os
import re
import tarfile
import tempfile
import zipfile
from pathlib import Path

from . import models, render
from .contracts import EvaluationError
from .normalise import _top_items, canonical, normalise

PLOTS = {".svg": "svg", ".pdf": "pdf", ".ps": "ps"}
IMAGES = (".png", ".jpg", ".jpeg")
STEP = (".step", ".stp")
VRML = (".wrl", ".vrml")


def _ext(rel: str) -> str:
    base = rel.rsplit("/", 1)[-1]
    return "." + base.rsplit(".", 1)[1].lower() if "." in base else ""


def compare_text(expected: str, got: str) -> str | None:
    """None if the texts match exactly line for line. Numeric rounding tolerance is
    restricted to typed mesh formats (STL, PLY, GLB, VRML) in models.py, never applied
    generically to native board/schematic files or other text outputs."""
    e, g = expected.splitlines(), got.splitlines()
    for i, (a, b) in enumerate(zip(e, g), 1):
        if a != b:
            return f"line {i}: expected {a[:120]!r}, got {b[:120]!r}"
    if len(e) != len(g):
        return f"{len(e)} lines expected, got {len(g)}"
    return None


def _reject(name: str):
    raise ValueError(f"{name} is not JSON")


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _tree_diff(a, b, path="") -> str | None:
    if _number(a) and _number(b):
        if not (math.isfinite(b) and a == b):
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


def _unique(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")
    return dict(pairs)


def compare_json(expected: str, got: str) -> str | None:
    try:
        b = json.loads(got, parse_constant=_reject, object_pairs_hook=_unique)
    except ValueError:
        return "not valid JSON (or a key given twice)"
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
    ext = _ext(rel)
    if ext == ".stl":
        return models.compare_ascii_stl(et, gt)
    if ext == ".ply":
        return models.compare_ascii_ply(et, gt)
    if ext in VRML:
        return models.compare_vrml(et, gt)
    if ext in (".json", ".gbrjob"):
        try:
            json.loads(et)
        except ValueError:
            pass
        else:
            try:  # a duplicate key would vanish in the canonical form
                json.loads(gb.decode("utf-8"), object_pairs_hook=_unique)
            except ValueError:
                return "not valid JSON (or a key given twice)"
            return compare_json(et, gt)
    d = compare_text(et, gt)
    if d and ext in STEP:  # entities numbered in another order
        return models.compare_step(et, gt)
    return d


def _binary(eb: bytes, gb: bytes, rel: str, roots) -> str | None:
    """Formats compared otherwise than as text: rendered images, GLB, compressed STEP, binary
    STL and PLY, and 3D PDF (which is not plotted, so not rendered). None if `rel` is none of
    these or they match; else the first difference."""
    ext = _ext(rel)
    if ext in IMAGES:
        return models.compare_image(eb, gb)
    if ext == ".glb":
        return models.compare_glb(eb, gb)
    if ext == ".stpz":
        e, g = models.gunzip(eb), models.gunzip(gb)
        if g is None:
            return "not gzip-compressed"
        if e is None:
            return "content differs"
        return _compare_bytes(e, g, rel[:-1], *roots)
    if ext == ".pdf" and models.is_3d_pdf(eb):
        return models.compare_3d_pdf(eb, gb)
    if ext == ".stl" and (
        not eb.lstrip().startswith(b"solid")
        or _text(eb, rel, roots[0], roots[2]) is None
    ):
        return models.compare_binary_stl(eb, gb)
    if ext == ".ply" and (
        b"format ascii" not in eb[:256] or _text(eb, rel, roots[0], roots[2]) is None
    ):
        return models.compare_binary_ply(eb, gb)
    return _compare_bytes(eb, gb, rel, *roots)


def _is_archive(rel: str) -> bool:
    return rel.lower().endswith((".zip", ".tgz", ".tar.gz"))


def _members(data: bytes, rel: str = ".zip") -> dict[str, bytes] | None:
    """{name: content} of the files of a zip or gzip-compressed tar archive (ODB++ writes
    either); None if it is not one or holds two members of one name. The gzip header's time
    does not matter."""
    try:
        if rel.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                out = {i.filename: z.read(i) for i in infos}
        else:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
                infos = [m for m in t.getmembers() if m.isfile()]
                out = {m.name: t.extractfile(m).read() for m in infos}
        # an archive holding two members of one name is not a valid output
        return out if len(out) == len(infos) else None
    except (zipfile.BadZipFile, tarfile.TarError, OSError, EOFError):
        return None


def _compare_zip(eb: bytes, gb: bytes, roots, rel: str = ".zip") -> str | None:
    """Archives (zip, .tgz) match if they hold the same members and each member matches."""
    e, g = _members(eb, rel), _members(gb, rel)
    if g is None:
        return (
            "not a zip archive"
            if rel.lower().endswith(".zip")
            else "not a .tgz archive"
        )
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
    if _is_archive(rel):
        m = _members(data, rel)
        if m is not None:
            return b"\0".join(
                n.encode() + b"\0" + canonical_bytes(m[n], n, root, home)
                for n in sorted(m)
            )
    ext = _ext(rel)
    if ext == ".stpz":
        inner = models.gunzip(data)
        if inner is not None:
            return canonical_bytes(inner, rel[:-1], root, home)
    if ext == ".pdf" and models.is_3d_pdf(data):
        return models.normalise_pdf(data)
    if ext == ".glb":
        try:
            j, b = models._glb(data)
            return (
                models._DATE.sub("<DATE>", json.dumps(j, sort_keys=True)).encode() + b
            )
        except ValueError:
            return data
    t = _text(data, rel, root, home)
    if t is not None and ext in STEP:
        g = models.step_graph(t)
        if g is not None:
            return (g[0] + "\n" + "\n".join(sorted(g[1].elements()))).encode()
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
    side's run folder and HOME (a STEP file also as an entity graph); zip archives member by
    member; images, GLB, gzip-compressed STEP, binary STL and PLY and 3D PDF by models.py; other
    files byte for byte."""
    gb = Path(got).read_bytes()
    if expected == gb:
        return None
    roots = (exp_root, got_root, exp_home, got_home)
    if _is_archive(rel):
        return _compare_zip(expected, gb, roots, rel)
    return _binary(expected, gb, rel, roots)


# KiCad's warning that another instance holds a project's lock file, on stderr.
LOCK_WARNING = re.compile(r"^.*Invalid lock file .*\n?", re.MULTILINE)


def compare_stream(
    expected: str,
    got: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None = None,
    got_home: str | None = None,
) -> str | None:
    """Standard output or error; KiCad's lock-file warning is left out."""
    return compare_text(
        LOCK_WARNING.sub("", normalise(expected, exp_root, exp_home)),
        LOCK_WARNING.sub("", normalise(got, got_root, got_home)),
    )


_BOARD_COORD_RE = re.compile(
    r"\((?:at|start|end|mid|xy|center)\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)"
)
_FP_NAME_RE = re.compile(r'^\((?:footprint|module)\s+"([^"]*)"')
_FP_PROP_RE = re.compile(r'\(property\s+"(Reference|Value)"\s+"([^"]*)"')
_FP_TEXT_RE = re.compile(r'\(fp_text\s+(reference|value)\s+"([^"]*)"')
_NET_RE = re.compile(r'^\(net\s+\d+\s+"([^"]*)"')
_TAG_RE = re.compile(r"^\(\s*([A-Za-z0-9_]+)")
_BOARD_BBOX_TOL = 0.1  # mm tolerance for EasyEDA coordinate jitter


def _board_invariants(text: str) -> dict | None:
    """Extract stable structural invariants from a KiCad .kicad_pcb s-expression."""
    if not text.lstrip().startswith("(kicad_pcb"):
        return None
    items = _top_items(text)
    if not items:
        return None
    version = None
    layers = None
    nets: list[str] = []
    tags: collections.Counter[str] = collections.Counter()
    footprints: list[tuple[str, str, str]] = []
    xs: list[float] = []
    ys: list[float] = []
    for a, b in items:
        chunk = text[a:b]
        m = _TAG_RE.match(chunk)
        if not m:
            continue
        tag = m.group(1)
        tags[tag] += 1
        if tag == "version":
            version = re.sub(r"\s+", " ", chunk.strip())
        elif tag == "layers":
            layer_kids = [chunk[x:y] for x, y in _top_items(chunk)]
            layers = sorted(re.sub(r"\s+", " ", k.strip()) for k in layer_kids)
        elif tag == "net":
            nm = _NET_RE.match(chunk)
            if nm:
                nets.append(nm.group(1))
        elif tag in ("footprint", "module"):
            fm = _FP_NAME_RE.match(chunk)
            lib_id = fm.group(1) if fm else ""
            props = dict(_FP_PROP_RE.findall(chunk))
            if not props:
                for k, v in _FP_TEXT_RE.findall(chunk):
                    props[k.capitalize()] = v
            footprints.append(
                (lib_id, props.get("Reference", ""), props.get("Value", ""))
            )
        for cm in _BOARD_COORD_RE.finditer(chunk):
            try:
                xs.append(float(cm.group(1)))
                ys.append(float(cm.group(2)))
            except ValueError:
                pass
    bbox = (min(xs), min(ys), max(xs), max(ys)) if xs and ys else None
    return {
        "version": version,
        "layers": layers,
        "nets": sorted(nets),
        "tags": dict(sorted(tags.items())),
        "footprints": sorted(footprints),
        "bbox": bbox,
    }


def compare_board_invariants(expected: str, got: str) -> str | None:
    """Compare observable structural invariants of a KiCad PCB file (version, layers, nets,
    element counts, footprint inventory, and coordinate bounding box)."""
    ea = _board_invariants(expected)
    ga = _board_invariants(got)
    if ea is None:
        return "content differs"
    if ga is None:
        return "not a valid KiCad PCB file"
    for field in ("version", "layers", "nets", "tags", "footprints"):
        if ea[field] != ga[field]:
            return f"board {field} differs"
    eb, gb = ea["bbox"], ga["bbox"]
    if (eb is None) != (gb is None):
        return "board geometry bounding box differs"
    if (
        eb is not None
        and gb is not None
        and any(abs(x - y) > _BOARD_BBOX_TOL for x, y in zip(eb, gb))
    ):
        return f"board bounding box {eb} expected, got {gb}"
    return None


def compare_report_invariants(expected: str, got: str) -> str | None:
    """Compare structural invariants of a JSON import report (valid JSON, matching schema keys,
    value types, and list non-empty parity)."""
    try:
        ej = json.loads(expected)
    except ValueError:
        return "content differs"
    try:
        gj = json.loads(got, parse_constant=_reject, object_pairs_hook=_unique)
    except ValueError:
        return "not valid JSON (or a key given twice)"
    if type(ej) is not type(gj):
        return f"report type {type(ej).__name__} expected, got {type(gj).__name__}"
    if isinstance(ej, dict):
        if ej.keys() != gj.keys():
            return f"report keys {sorted(ej)[:8]} expected, got {sorted(gj)[:8]}"
        for k in sorted(ej):
            ev, gv = ej[k], gj[k]
            if type(ev) is not type(gv):
                return f"report/{k}: type {type(ev).__name__} expected, got {type(gv).__name__}"
            if isinstance(ev, list) and bool(ev) != bool(gv):
                return f"report/{k}: non-empty={bool(ev)} expected, got {bool(gv)}"
    return None


def compare_invariant_file(
    expected: bytes,
    got: str,
    rel: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None = None,
    got_home: str | None = None,
) -> str | None:
    """Compare observable semantic invariants for outputs whose exact coordinates vary across
    KiCad runs (such as EasyEDA Standard imports)."""
    gb = Path(got).read_bytes()
    if expected == gb:
        return None
    try:
        et = normalise(expected.decode("utf-8"), exp_root, exp_home)
    except UnicodeDecodeError:
        return "content differs"
    try:
        gt = normalise(gb.decode("utf-8"), got_root, got_home)
    except UnicodeDecodeError:
        return "not text"
    ext = _ext(rel)
    if ext == ".kicad_pcb" or et.lstrip().startswith("(kicad_pcb"):
        return compare_board_invariants(et, gt)
    if ext == ".json":
        return compare_report_invariants(et, gt)
    return compare_text(et, gt)
