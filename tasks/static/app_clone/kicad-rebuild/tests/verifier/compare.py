"""Compares one output file, or one output stream, with the recorded one."""

from __future__ import annotations

import bisect
import collections
import hashlib
import io
import json
import math
import os
import re
import stat
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from . import models, render
from .contracts import EvaluationError
from .normalise import (
    _MEMBERS,
    PROGRESS,
    _count_own_uuids,
    _has_placeholder_token,
    _masked,
    _own_id,
    _resolve_group_digests,
    _strict_top_items,
    canonical,
    normalise,
)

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
    except (ValueError, RecursionError):
        return "not valid JSON (or a key given twice)"
    try:
        return _tree_diff(json.loads(expected), b)
    except RecursionError:
        return "JSON nesting depth exceeded"


def plot_kind(rel: str) -> str | None:
    """ "svg", "pdf" or "ps" for a plot file, else None."""
    return PLOTS.get(_ext(rel))


def compare_plot_pages(expected_pages, got: str, rel: str) -> str | None:
    """None if the plot file at `got` renders to the recorded page images."""
    return render.compare_pages(expected_pages, got, plot_kind(rel))


def kicad_sexpr_kind_bytes(rel: str, data: bytes) -> str | None:
    """Classify a recorded output blob as a KiCad board ('pcb'), schematic/footprint
    ('sexpr'), or None without decoding the whole file."""
    head = data[:1024].lstrip(b" \t\r\n\xef\xbb\xbf")[:16]
    if head.startswith(b"(kicad_pcb"):
        return "pcb"
    if rel.endswith((".kicad_mod", ".kicad_pcb", ".kicad_sch")) or head.startswith(
        (b"(kicad_sch", b"(footprint", b"(module")
    ):
        return "sexpr"
    return None


def _text(
    data: bytes,
    rel: str,
    root: str,
    home: str | None,
    shared_ids: dict[str, str] | None = None,
) -> str | None:
    """The normalised, canonical text of a file, or None if it is not UTF-8 text."""
    try:
        t = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return canonical(rel, normalise(t, root, home), shared_ids=shared_ids)


def _compare_bytes(
    eb: bytes,
    gb: bytes,
    rel: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None,
    got_home: str | None,
    exp_ids: dict[str, str] | None = None,
    got_ids: dict[str, str] | None = None,
) -> str | None:
    if eb == gb and exp_ids is None and got_ids is None:
        return None
    try:
        edec = eb.decode("utf-8")
    except UnicodeDecodeError:
        return None if eb == gb else "content differs"
    try:
        gdec = gb.decode("utf-8")
    except UnicodeDecodeError:
        return "not text"
    et = canonical(rel, normalise(edec, exp_root, exp_home), shared_ids=exp_ids)
    gt = canonical(rel, normalise(gdec, got_root, got_home), shared_ids=got_ids)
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
                json.loads(gdec, object_pairs_hook=_unique)
            except ValueError:
                return "not valid JSON (or a key given twice)"
            return compare_json(et, gt)
    d = compare_text(et, gt)
    if d and ext in STEP:  # entities numbered in another order
        return models.compare_step(et, gt)
    return d


def _binary(
    eb: bytes,
    gb: bytes,
    rel: str,
    roots,
    exp_ids: dict[str, str] | None = None,
    got_ids: dict[str, str] | None = None,
) -> str | None:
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
    return _compare_bytes(eb, gb, rel, *roots, exp_ids=exp_ids, got_ids=got_ids)


def _is_archive(rel: str) -> bool:
    return rel.lower().endswith((".zip", ".tgz", ".tar.gz"))


MAX_ARCHIVE_BYTES = 256 << 20  # 256 MiB total extracted budget per zip/tgz output
MAX_ARCHIVE_MEMBERS = 100_000


def _members(
    data: bytes,
    rel: str = ".zip",
    max_bytes: int = MAX_ARCHIVE_BYTES,
    max_members: int = MAX_ARCHIVE_MEMBERS,
) -> dict[str, bytes] | None:
    """{name: content} of the files of a zip or gzip-compressed tar archive (ODB++ writes
    either); None if it is not one, holds two members of one name, or exceeds `max_bytes`
    total extracted bytes or `max_members` entries. The gzip header's time does not matter."""
    try:
        remaining = max_bytes
        out: dict[str, bytes] = {}
        if rel.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                all_infos = z.infolist()
                if len(all_infos) > max_members:
                    return None
                seen_paths: set[str] = set()
                for i in all_infos:
                    mode = i.external_attr >> 16
                    if mode and stat.S_ISLNK(mode):
                        return None
                    norm = PurePosixPath(i.filename).as_posix()
                    if norm in seen_paths:
                        return None
                    seen_paths.add(norm)
                    if i.is_dir():
                        continue
                    if i.filename in out or i.file_size > remaining:
                        return None
                    with z.open(i) as f:
                        chunk = f.read(remaining + 1)
                    if len(chunk) > remaining:
                        return None
                    remaining -= len(chunk)
                    out[i.filename] = chunk
        else:
            raw_tar = models.gunzip(data, max_bytes=max_bytes)
            if raw_tar is None:
                return None
            seen_entries = 0
            seen_paths = set()
            with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:") as t:
                for m in t:
                    seen_entries += 1
                    if seen_entries > max_members:
                        return None
                    norm = PurePosixPath(m.name).as_posix()
                    if norm in seen_paths:
                        return None
                    seen_paths.add(norm)
                    if m.isdir():
                        continue
                    if not m.isfile():
                        return None
                    if m.name in out or m.size > remaining:
                        return None
                    f = t.extractfile(m)
                    if f is None:
                        return None
                    chunk = f.read(remaining + 1)
                    if len(chunk) > remaining:
                        return None
                    remaining -= len(chunk)
                    out[m.name] = chunk
        return out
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
    kinds = {name: kicad_sexpr_kind_bytes(name, e[name]) for name in e}
    use_shared = sum(1 for k in kinds.values() if k is not None) >= 2
    exp_ids: dict[str, str] | None = {} if use_shared else None
    got_ids: dict[str, str] | None = {} if use_shared else None
    names_ordered = [n for n in sorted(e) if kinds[n] != "pcb"] + [
        n for n in sorted(e) if kinds[n] == "pcb"
    ]
    for name in names_ordered:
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
            share = use_shared and kinds[name] is not None
            diff = _compare_bytes(
                e[name],
                g[name],
                name,
                *roots,
                exp_ids=exp_ids if share else None,
                got_ids=got_ids if share else None,
            )
        if diff:
            return f"{name}: {diff}"
    return None


def canonical_bytes(
    data: bytes,
    rel: str,
    root: str,
    home: str | None = None,
    shared_ids: dict[str, str] | None = None,
) -> bytes:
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
    t = _text(data, rel, root, home, shared_ids=shared_ids)
    if t is not None and ext in STEP:
        g = models.step_graph(t)
        if g is not None:
            return (g[0] + "\n" + "\n".join(sorted(g[1].elements()))).encode()
    return data if t is None else t.encode()


MAX_FILE_BYTES = 512 << 20  # 512 MiB cap on any candidate output file read


def _read_candidate_bytes(
    path: str, max_bytes: int = MAX_FILE_BYTES
) -> tuple[bytes | None, str | None]:
    """Read a candidate regular file up to `max_bytes` without following symlinks.
    Returns `(data, None)` on success or `(None, error_message)` on rejection."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        return None, f"unreadable output ({type(exc).__name__})"
    if not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    if st.st_size > max_bytes:
        return None, f"file exceeds maximum size ({st.st_size} > {max_bytes} bytes)"
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
    except OSError as exc:
        return None, f"unreadable output ({type(exc).__name__})"
    try:
        with os.fdopen(fd, "rb") as f:
            data = f.read(max_bytes + 1)
    except OSError as exc:
        return None, f"unreadable output ({type(exc).__name__})"
    if len(data) > max_bytes:
        return None, f"file exceeds maximum size (>{max_bytes} bytes)"
    return data, None


def compare_file(
    expected: bytes,
    got: str,
    rel: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None = None,
    got_home: str | None = None,
    *,
    exp_ids: dict[str, str] | None = None,
    got_ids: dict[str, str] | None = None,
) -> str | None:
    """None if the file at `got` matches the recorded content `expected`, else the first
    difference. Any UTF-8 file is compared as text after normalising paths and dates with each
    side's run folder and HOME (a STEP file also as an entity graph); zip archives member by
    member; images, GLB, gzip-compressed STEP, binary STL and PLY and 3D PDF by models.py; other
    files byte for byte."""
    gb, err = _read_candidate_bytes(got)
    if err is not None:
        return err
    if expected == gb and exp_ids is None and got_ids is None:
        return None
    roots = (exp_root, got_root, exp_home, got_home)
    if _is_archive(rel):
        return _compare_zip(expected, gb, roots, rel)
    return _binary(expected, gb, rel, roots, exp_ids=exp_ids, got_ids=got_ids)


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
    """Standard output or error; KiCad's lock-file warning and ray-tracer progress lines are
    left out."""
    return compare_text(
        PROGRESS.sub("", LOCK_WARNING.sub("", normalise(expected, exp_root, exp_home))),
        PROGRESS.sub("", LOCK_WARNING.sub("", normalise(got, got_root, got_home))),
    )


_EASYEDA_COORD_RE = re.compile(
    r"\((at|start|end|mid|xy|center)\s+"
    r"([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)"
    r"(?:\s+([-+]?\d+(?:\.\d+)?))?\)"
)
_EASYEDA_STR_FLOAT_RE = re.compile(r"[-+]?\d+\.\d{4,}")
_EASYEDA_COORD_TOL = 1e-4  # mm tolerance for EasyEDA Standard coordinate jitter
_EASYEDA_ARC_TOL = 1e-3  # mm tolerance (1 µm) for EasyEDA geometric arc matching
_MAX_BIPARTITE_MATCH_SIZE = 4096
_FP_PREFIXES = ("(footprint", "(module")
_ARC_HEAD_RE = re.compile(r"^\((?:gr_arc|fp_arc|arc)(?:\s|$)")
_ARC_COORD_PLACEHOLDER_RE = re.compile(r"\((at|start|end|mid|xy|center)((?:\s+<C>)+)\)")


def _extract_coord_skeleton(chunk: str) -> tuple[str, tuple[float, ...]]:
    """Replace only coordinate tuples `(at|start|end|mid|xy|center x y [a])` with
    placeholders while preserving all other fields (widths, layers, nets, pads, vias,
    zones, properties) verbatim."""
    coords: list[float] = []

    def _sub(m: re.Match[str]) -> str:
        coords.append(float(m.group(2)))
        coords.append(float(m.group(3)))
        if m.group(4) is not None:
            coords.append(float(m.group(4)))
            return f"({m.group(1)} <C> <C> <C>)"
        return f"({m.group(1)} <C> <C>)"

    skel = _EASYEDA_COORD_RE.sub(_sub, chunk)
    return skel, tuple(coords)


def _bipartite_match(adj: list[list[int]], n_right: int) -> bool:
    """Exact maximum bipartite matching (iterative Hopcroft-Karp): True iff every left
    node can be matched to a distinct right node."""
    n_left = len(adj)
    if n_left != n_right:
        return False
    if n_left == 0:
        return True
    pair_u = [-1] * n_left
    pair_v = [-1] * n_right
    matched = 0
    for u in range(n_left):
        for v in adj[u]:
            if pair_v[v] == -1:
                pair_u[u] = v
                pair_v[v] = u
                matched += 1
                break
    if matched == n_left:
        return True
    dist = [0] * n_left
    while matched < n_left:
        q: collections.deque[int] = collections.deque()
        for u in range(n_left):
            if pair_u[u] == -1:
                dist[u] = 0
                q.append(u)
            else:
                dist[u] = -1
        found_dist = -1
        while q:
            u = q.popleft()
            du = dist[u]
            if found_dist != -1 and du >= found_dist:
                continue
            for v in adj[u]:
                u2 = pair_v[v]
                if u2 == -1:
                    found_dist = du
                elif dist[u2] == -1:
                    dist[u2] = du + 1
                    q.append(u2)
        if found_dist == -1:
            return False
        iters = [0] * n_left
        for start in range(n_left):
            if pair_u[start] != -1:
                continue
            stack: list[int] = [start]
            chosen_v: list[int] = []
            while stack:
                u = stack[-1]
                idx = iters[u]
                nbrs = adj[u]
                if idx < len(nbrs):
                    iters[u] = idx + 1
                    v = nbrs[idx]
                    u2 = pair_v[v]
                    if u2 == -1:
                        chosen_v.append(v)
                        for pu, pv in zip(stack, chosen_v):
                            pair_u[pu] = pv
                            pair_v[pv] = pu
                            dist[pu] = -1
                        matched += 1
                        break
                    if dist[u2] == dist[u] + 1:
                        chosen_v.append(v)
                        stack.append(u2)
                else:
                    dist[u] = -1
                    stack.pop()
                    if chosen_v:
                        chosen_v.pop()
    return matched == n_left


def _is_arc_skeleton(skel: str) -> bool:
    """True iff `skel` is a 3-point arc item `(gr_arc|fp_arc|arc ...)` with exact
    coordinate placeholders `(start <C> <C>)`, `(mid <C> <C>)`, `(end <C> <C>)`."""
    raw = skel.removeprefix("item:")
    if not _ARC_HEAD_RE.match(raw):
        return False
    matches = _ARC_COORD_PLACEHOLDER_RE.findall(raw)
    return [tag for tag, _ in matches] == ["start", "mid", "end"] and all(
        cs.count("<C>") == 2 for _, cs in matches
    )


def _pt_close(
    ax: float, ay: float, bx: float, by: float, tol: float = _EASYEDA_ARC_TOL
) -> bool:
    return math.hypot(ax - bx, ay - by) <= tol


def _circumcircle(
    x1: float, y1: float, xm: float, ym: float, x2: float, y2: float
) -> tuple[float, float, float] | None:
    """Return `(cx, cy, r)` of the circle through `(x1, y1)`, `(xm, ym)`, `(x2, y2)`,
    or `None` if the points are collinear or degenerate."""
    bx, by = xm - x1, ym - y1
    cx, cy = x2 - x1, y2 - y1
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    if b2 == 0.0 or c2 == 0.0:
        return None
    d = 2.0 * (bx * cy - by * cx)
    if abs(d) <= 1e-12 * math.sqrt(b2 * c2):
        return None
    ux = (cy * b2 - by * c2) / d
    uy = (bx * c2 - cx * b2) / d
    ox, oy = x1 + ux, y1 + uy
    r = math.hypot(ux, uy)
    if not (math.isfinite(ox) and math.isfinite(oy) and math.isfinite(r)):
        return None
    return ox, oy, r


def _cross2(ax: float, ay: float, bx: float, by: float, px: float, py: float) -> float:
    return (bx - ax) * (py - ay) - (by - ay) * (px - ax)


def _arcs_match(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    """True iff two 3-point arcs `(x1, y1, xm, ym, x2, y2)` represent the exact same
    geometric circular arc within `_EASYEDA_ARC_TOL` (1 µm), evaluated in curve space
    (point-to-arc distance) rather than circumcenter/radius space so shallow large-radius
    arcs remain well-conditioned."""
    if len(a) != 6 or len(b) != 6:
        return False
    x1, y1, xm, ym, x2, y2 = a
    u1, v1, um, vm, u2, v2 = b
    tol = _EASYEDA_ARC_TOL
    endpoints_match = (
        _pt_close(x1, y1, u1, v1, tol) and _pt_close(x2, y2, u2, v2, tol)
    ) or (_pt_close(x1, y1, u2, v2, tol) and _pt_close(x2, y2, u1, v1, tol))
    if not endpoints_match:
        return False
    if _pt_close(xm, ym, um, vm, tol):
        return True
    ca = _circumcircle(x1, y1, xm, ym, x2, y2)
    cb = _circumcircle(u1, v1, um, vm, u2, v2)
    if ca is None or cb is None:
        return False
    ox_a, oy_a, r_a = ca
    ox_b, oy_b, r_b = cb
    if abs(math.hypot(um - ox_a, vm - oy_a) - r_a) > tol:
        return False
    if abs(math.hypot(xm - ox_b, ym - oy_b) - r_b) > tol:
        return False
    # Check both midpoints lie on the same side of the chord (same minor/major arc branch)
    # and the arc midpoint of each lies within tol of the other circle as well.
    sa = _cross2(x1, y1, x2, y2, xm, ym)
    sa_other = _cross2(x1, y1, x2, y2, um, vm)
    sb = _cross2(u1, v1, u2, v2, um, vm)
    sb_other = _cross2(u1, v1, u2, v2, xm, ym)
    return (sa * sa_other > 0.0) and (sb * sb_other > 0.0)


def _match_arc_vectors(
    exp_vecs: list[tuple[float, ...]], got_vecs: list[tuple[float, ...]]
) -> bool:
    """True iff `exp_vecs` and `got_vecs` can be paired 1-to-1 as geometrically
    equivalent circular arcs within `_EASYEDA_ARC_TOL`."""
    if len(exp_vecs) != len(got_vecs):
        return False
    if not exp_vecs:
        return True
    if any(len(v) != 6 for v in exp_vecs) or any(len(v) != 6 for v in got_vecs):
        return _match_coord_vectors(exp_vecs, got_vecs)
    if len(exp_vecs) == 1:
        return _arcs_match(exp_vecs[0], got_vecs[0])
    if len(exp_vecs) > _MAX_BIPARTITE_MATCH_SIZE:
        return False
    got_sorted = sorted(got_vecs, key=lambda v: min(v[0], v[4]))
    got_keys = [min(v[0], v[4]) for v in got_sorted]
    win = _EASYEDA_ARC_TOL + 1e-12
    adj: list[list[int]] = []
    for a in exp_vecs:
        ka = min(a[0], a[4])
        lo = bisect.bisect_left(got_keys, ka - win)
        hi = bisect.bisect_right(got_keys, ka + win)
        nbrs = [j for j in range(lo, hi) if _arcs_match(a, got_sorted[j])]
        if not nbrs:
            return False
        adj.append(nbrs)
    return _bipartite_match(adj, len(got_sorted))


def _footprint_descriptor(
    chunk: str,
) -> tuple[str, tuple[tuple[float, ...], dict[str, list[tuple[float, ...]]]]] | None:
    """Build a coordinate-jitter-independent key and per-child-skeleton coordinate map for a
    footprint, avoiding quantization-boundary sort flips on sibling children. Returns None if
    `chunk` is not a balanced s-expression or contains stray non-whitespace between children."""
    sub_spans = _strict_top_items(chunk, allow_head_atoms=True)
    if sub_spans is None:
        return None
    if not sub_spans:
        skel, coords = _extract_coord_skeleton(chunk)
        return skel, (coords, {})
    head_skel, head_coords = _extract_coord_skeleton(chunk[: sub_spans[0][0]])
    tail_skel, tail_coords = _extract_coord_skeleton(chunk[sub_spans[-1][1] :])
    child_groups: dict[str, list[tuple[float, ...]]] = collections.defaultdict(list)
    child_skels: list[str] = []
    for sa, sb in sub_spans:
        s_skel, s_coords = _extract_coord_skeleton(chunk[sa:sb])
        child_skels.append(s_skel)
        child_groups[s_skel].append(s_coords)
    key = head_skel + "\n".join(sorted(child_skels)) + tail_skel
    return key, (head_coords + tail_coords, dict(child_groups))


def _board_top_item_spans(text: str) -> list[tuple[int, int]] | None:
    """Validate that `text` is a single balanced `(kicad_pcb ...)` s-expression with no
    invalid prefix, depth-1 bare tokens, or trailing tokens, and return `(start, end)` spans
    of its direct child s-expressions."""
    n = len(text)
    i = 0
    while i < n and text[i].isspace():
        i += 1
    head = "(kicad_pcb"
    if not text.startswith(head, i):
        return None
    i += len(head)
    if i >= n or not (text[i].isspace() or text[i] == "("):
        return None
    items: list[tuple[int, int]] = []
    depth = 1
    start = 0
    in_str = False
    root_closed = False
    while i < n:
        c = text[i]
        if root_closed:
            if not c.isspace():
                return None
        elif in_str:
            if c == "\\":
                i += 1
                if i >= n:
                    return None
            elif c == '"':
                in_str = False
        elif depth == 1:
            if c.isspace():
                pass
            elif c == "(":
                depth = 2
                start = i
            elif c == ")":
                depth = 0
                root_closed = True
            else:
                return None
        else:
            if c == '"':
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                if depth == 2:
                    items.append((start, i + 1))
                depth -= 1
        i += 1
    if in_str or not root_closed or depth != 0 or not items:
        return None
    return items


_MAX_GROUP_EXPANSION_NODES = 100_000
_MAX_GROUP_DEPTH = 32


def _canonical_board_items_for_invariants(
    text: str,
    shared_ids: dict[str, str] | None = None,
) -> list[tuple[str, object]] | None:
    """Return `(skeleton_key, payload)` for every top-level item of a `.kicad_pcb` with UUIDs
    and teardrop priorities masked, group member hashes computed over coordinate-masked
    skeletons (so 6th-decimal jitter never perturbs group hashes), exact geometric payloads
    attached to every group's members (so swapping members across different positions fails),
    and footprint children grouped by exact skeleton without quantization-boundary sorting."""
    if _has_placeholder_token(text):
        return None
    spans = _board_top_item_spans(text)
    if spans is None:
        return None
    uuid_counts = _count_own_uuids(text)
    raw_items = [text[a:b] for a, b in spans]

    # Compute coordinate-invariant hashes AND exact geometric descriptors for every
    # board/footprint item UUID so `(group ...)` member hashes never flip on coordinate
    # jitter while group matching still enforces member coordinates within tolerance.
    names: dict[str, str] = {}
    member_descs: dict[str, tuple[str, object]] = {}
    for r in raw_items:
        if r.startswith(_FP_PREFIXES):
            fp_desc = _footprint_descriptor(_masked(r, uuid_counts, shared_ids))
            if fp_desc is None:
                return None
            fp_key, fp_data = fp_desc
            fp_at = tuple(
                coord
                for cskel in sorted(fp_data[1])
                if cskel.startswith("(at") and len(cskel) > 3 and cskel[3].isspace()
                for cvec in sorted(fp_data[1][cskel])
                for coord in cvec
            )
            parent_coords = fp_data[0] + fp_at
            fid = _own_id(r)
            if fid:
                names[fid] = hashlib.sha1(fp_key.encode()).hexdigest()[:12]
                member_descs[fid] = ("fp:" + fp_key, fp_data)
            sub_spans = _strict_top_items(r, allow_head_atoms=True)
            if sub_spans is None:
                return None
            for sa, sb in sub_spans:
                sub = r[sa:sb]
                sid = _own_id(sub)
                if sid:
                    s_skel, s_coords = _extract_coord_skeleton(
                        _masked(sub, uuid_counts, shared_ids)
                    )
                    names[sid] = hashlib.sha1(s_skel.encode()).hexdigest()[:12]
                    sub_tag = "sub_arc:" if _is_arc_skeleton(s_skel) else "sub:"
                    member_descs[sid] = (
                        f"{sub_tag}{fp_key}|{s_skel}",
                        (parent_coords, s_coords),
                    )
        elif not r.startswith("(group"):
            iid = _own_id(r)
            if iid:
                item_r = (
                    re.sub(r"\(priority \d+\)", "(priority <N>)", r)
                    if r.startswith("(zone") and "(teardrop" in r
                    else r
                )
                skel, coords = _extract_coord_skeleton(
                    _masked(item_r, uuid_counts, shared_ids)
                )
                names[iid] = hashlib.sha1(skel.encode()).hexdigest()[:12]
                member_descs[iid] = ("item:" + skel, coords)

    kids = list(raw_items)
    groups = [(idx, r) for idx, r in enumerate(raw_items) if r.startswith("(group")]
    _resolve_group_digests(
        groups,
        kids,
        names,
        lambda resolved: hashlib.sha1(
            _extract_coord_skeleton(_masked(resolved, uuid_counts, shared_ids))[
                0
            ].encode()
        ).hexdigest()[:12],
    )

    group_by_id: dict[str, tuple[str, str, tuple[float, ...]]] = {}
    group_info_by_idx: dict[int, tuple[str, tuple[float, ...], str | None]] = {}
    for idx, r in groups:
        g_skel, g_coords = _extract_coord_skeleton(
            _masked(kids[idx], uuid_counts, shared_ids)
        )
        gid = _own_id(r)
        group_info_by_idx[idx] = (g_skel, g_coords, gid)
        if gid:
            group_by_id[gid] = (r, g_skel, g_coords)

    group_budget = [_MAX_GROUP_EXPANSION_NODES]

    def _group_member_groups(
        group_raw: str, ancestors: frozenset[str], depth: int = 0
    ) -> dict[str, list[object]] | None:
        if depth > _MAX_GROUP_DEPTH:
            return None
        mg: dict[str, list[object]] = collections.defaultdict(list)
        for mm in _MEMBERS.finditer(group_raw):
            for raw_id in re.findall(r'"([^"]*)"', mm.group(1)):
                group_budget[0] -= 1
                if group_budget[0] < 0:
                    return None
                mid = raw_id.lower()
                if mid in group_by_id:
                    if mid in ancestors:
                        mg["cycle"].append(())
                    else:
                        child_raw, child_skel, child_coords = group_by_id[mid]
                        child_mg = _group_member_groups(
                            child_raw, ancestors | {mid}, depth + 1
                        )
                        if child_mg is None:
                            return None
                        mg["group:" + child_skel].append((child_coords, child_mg))
                elif mid in member_descs:
                    mskel, mpayload = member_descs[mid]
                    mg[mskel].append(mpayload)
                else:
                    mg["?"].append(())
        return dict(mg)

    out: list[tuple[str, object]] = []
    for idx, k in enumerate(kids):
        if idx in group_info_by_idx:
            g_skel, g_coords, gid = group_info_by_idx[idx]
            anc = frozenset({gid}) if gid else frozenset()
            mg = _group_member_groups(raw_items[idx], anc)
            if mg is None:
                return None
            out.append(("group:" + g_skel, (g_coords, mg)))
            continue
        if k.startswith("(zone") and "(teardrop" in k:
            k = re.sub(r"\(priority \d+\)", "(priority <N>)", k)
        masked = _masked(k, uuid_counts, shared_ids)
        if masked.startswith(_FP_PREFIXES):
            fp_desc = _footprint_descriptor(masked)
            if fp_desc is None:
                return None
            fp_key, fp_data = fp_desc
            out.append(("fp:" + fp_key, fp_data))
        else:
            skel, coords = _extract_coord_skeleton(masked)
            out.append(("item:" + skel, coords))
    return out


def _match_coord_vectors(
    exp_vecs: list[tuple[float, ...]], got_vecs: list[tuple[float, ...]]
) -> bool:
    """True if `exp_vecs` and `got_vecs` can be paired 1-to-1 within _EASYEDA_COORD_TOL."""
    if len(exp_vecs) != len(got_vecs):
        return False
    if not exp_vecs:
        return True
    if len(exp_vecs) == 1:
        return len(exp_vecs[0]) == len(got_vecs[0]) and all(
            abs(x - y) <= _EASYEDA_COORD_TOL for x, y in zip(exp_vecs[0], got_vecs[0])
        )
    # Fast path: sort by coordinates and check pairwise match
    se = sorted(exp_vecs)
    sg = sorted(got_vecs)
    if all(
        len(a) == len(b) and all(abs(x - y) <= _EASYEDA_COORD_TOL for x, y in zip(a, b))
        for a, b in zip(se, sg)
    ):
        return True
    if len(se) > _MAX_BIPARTITE_MATCH_SIZE:
        return False
    if any(not v for v in se) or any(not v for v in sg):
        adj = [
            [
                j
                for j, b in enumerate(sg)
                if len(a) == len(b)
                and all(abs(x - y) <= _EASYEDA_COORD_TOL for x, y in zip(a, b))
            ]
            for a in se
        ]
        return _bipartite_match(adj, len(sg))
    got_x = [b[0] for b in sg]
    win = _EASYEDA_COORD_TOL + 1e-12
    adj = []
    for a in se:
        x0 = a[0]
        lo = bisect.bisect_left(got_x, x0 - win)
        hi = bisect.bisect_right(got_x, x0 + win)
        nbrs = [
            j
            for j in range(lo, hi)
            if len(a) == len(sg[j])
            and all(abs(x - y) <= _EASYEDA_COORD_TOL for x, y in zip(a, sg[j]))
        ]
        if not nbrs:
            return False
        adj.append(nbrs)
    return _bipartite_match(adj, len(sg))


def _footprints_match(
    efp: tuple[tuple[float, ...], dict[str, list[tuple[float, ...]]]],
    gfp: tuple[tuple[float, ...], dict[str, list[tuple[float, ...]]]],
) -> bool:
    ec, eg = efp
    gc, gg = gfp
    if len(ec) != len(gc) or any(
        abs(x - y) > _EASYEDA_COORD_TOL for x, y in zip(ec, gc)
    ):
        return False
    if eg.keys() != gg.keys():
        return False
    return all(
        _match_arc_vectors(eg[k], gg[k])
        if _is_arc_skeleton(k)
        else _match_coord_vectors(eg[k], gg[k])
        for k in eg
    )


def _match_footprints(exp_fps: list, got_fps: list) -> bool:
    if len(exp_fps) != len(got_fps):
        return False
    if len(exp_fps) == 1:
        return _footprints_match(exp_fps[0], got_fps[0])
    if len(exp_fps) > _MAX_BIPARTITE_MATCH_SIZE:
        return False
    adj = [
        [j for j, gfp in enumerate(got_fps) if _footprints_match(efp, gfp)]
        for efp in exp_fps
    ]
    return _bipartite_match(adj, len(got_fps))


def _match_sub_items(exp_subs: list, got_subs: list, *, is_arc: bool) -> bool:
    if len(exp_subs) != len(got_subs):
        return False
    if not exp_subs:
        return True
    if not is_arc:
        return _match_coord_vectors(
            [a + b for a, b in exp_subs], [a + b for a, b in got_subs]
        )

    def _sub_arc_eq(e_sub, g_sub) -> bool:
        ef, ea = e_sub
        gf, ga = g_sub
        return (
            len(ef) == len(gf)
            and all(abs(x - y) <= _EASYEDA_COORD_TOL for x, y in zip(ef, gf))
            and _arcs_match(ea, ga)
        )

    if len(exp_subs) == 1:
        return _sub_arc_eq(exp_subs[0], got_subs[0])
    if len(exp_subs) > _MAX_BIPARTITE_MATCH_SIZE:
        return False
    adj = [
        [j for j, gs in enumerate(got_subs) if _sub_arc_eq(es, gs)] for es in exp_subs
    ]
    return _bipartite_match(adj, len(got_subs))


def _groups_match(
    eg: tuple[tuple[float, ...], dict[str, list]],
    gg: tuple[tuple[float, ...], dict[str, list]],
) -> bool:
    ec, em = eg
    gc, gm = gg
    if len(ec) != len(gc) or any(
        abs(x - y) > _EASYEDA_COORD_TOL for x, y in zip(ec, gc)
    ):
        return False
    if em.keys() != gm.keys():
        return False
    for k in em:
        ev, gv = em[k], gm[k]
        if len(ev) != len(gv):
            return False
        if k.startswith("fp:"):
            if not _match_footprints(ev, gv):
                return False
        elif k.startswith("group:"):
            if not _match_groups(ev, gv):
                return False
        elif k.startswith("sub_arc:"):
            if not _match_sub_items(ev, gv, is_arc=True):
                return False
        elif k.startswith("sub:"):
            if not _match_sub_items(ev, gv, is_arc=False):
                return False
        elif _is_arc_skeleton(k):
            if not _match_arc_vectors(ev, gv):
                return False
        elif not _match_coord_vectors(ev, gv):
            return False
    return True


def _match_groups(exp_grps: list, got_grps: list) -> bool:
    if len(exp_grps) != len(got_grps):
        return False
    if len(exp_grps) == 1:
        return _groups_match(exp_grps[0], got_grps[0])
    if len(exp_grps) > _MAX_BIPARTITE_MATCH_SIZE:
        return False
    adj = [
        [j for j, gg in enumerate(got_grps) if _groups_match(eg, gg)] for eg in exp_grps
    ]
    return _bipartite_match(adj, len(got_grps))


def compare_board_invariants(
    expected: str,
    got: str,
    *,
    exp_ids: dict[str, str] | None = None,
    got_ids: dict[str, str] | None = None,
) -> str | None:
    """Compare a KiCad PCB preserving full board structure (footprints with pads, track
    widths, layers, nets, vias, zones, groups, properties) while allowing `_EASYEDA_COORD_TOL`
    jitter only on coordinate tuples `(at|start|end|mid|xy|center)`."""
    ei = _canonical_board_items_for_invariants(expected, shared_ids=exp_ids)
    gi = _canonical_board_items_for_invariants(got, shared_ids=got_ids)
    if ei is None:
        return "content differs"
    if gi is None:
        return "not a valid KiCad PCB file"
    exp_groups: dict[str, list] = collections.defaultdict(list)
    got_groups: dict[str, list] = collections.defaultdict(list)
    for skel, payload in ei:
        exp_groups[skel].append(payload)
    for skel, payload in gi:
        got_groups[skel].append(payload)
    if exp_groups.keys() != got_groups.keys():
        missing = sorted(exp_groups.keys() - got_groups.keys())
        extra = sorted(got_groups.keys() - exp_groups.keys())
        sample = (missing or extra)[0][:120]
        return f"board item structure differs ({sample!r})"
    for skel in sorted(exp_groups):
        if len(exp_groups[skel]) != len(got_groups[skel]):
            return f"board item count differs for {skel[:100]!r}"
        if skel.startswith("fp:"):
            if not _match_footprints(exp_groups[skel], got_groups[skel]):
                return f"footprint coordinates differ beyond {_EASYEDA_COORD_TOL} mm for {skel[:100]!r}"
        elif skel.startswith("group:"):
            if not _match_groups(exp_groups[skel], got_groups[skel]):
                return f"group member coordinates differ beyond {_EASYEDA_COORD_TOL} mm for {skel[:100]!r}"
        elif _is_arc_skeleton(skel):
            if not _match_arc_vectors(exp_groups[skel], got_groups[skel]):
                return f"board item coordinates differ beyond {_EASYEDA_ARC_TOL} mm for {skel[:100]!r}"
        elif not _match_coord_vectors(exp_groups[skel], got_groups[skel]):
            return f"board item coordinates differ beyond {_EASYEDA_COORD_TOL} mm for {skel[:100]!r}"
    return None


def _compare_report_string(a: str, b: str) -> bool:
    """Exact string equality except 4+-decimal float coordinates may differ within
    `_EASYEDA_COORD_TOL`."""
    if a == b:
        return True
    ta = _EASYEDA_STR_FLOAT_RE.split(a)
    tb = _EASYEDA_STR_FLOAT_RE.split(b)
    if ta != tb:
        return False
    na = [float(x) for x in _EASYEDA_STR_FLOAT_RE.findall(a)]
    nb = [float(x) for x in _EASYEDA_STR_FLOAT_RE.findall(b)]
    return len(na) == len(nb) and all(
        abs(x - y) <= _EASYEDA_COORD_TOL for x, y in zip(na, nb)
    )


def _report_template_key(v) -> str:
    """Linear-size, non-recursive coordinate-free template key for grouping unordered
    report list entries without exponential JSON escaping."""
    parts: list[str] = []
    stack: list[tuple[int, object]] = [(0, v)]
    while stack:
        op, cur = stack.pop()
        if op == 1:
            parts.append(cur)  # type: ignore[arg-type]
            continue
        if isinstance(cur, str):
            parts.append(json.dumps(_EASYEDA_STR_FLOAT_RE.sub("<F>", cur)))
        elif _number(cur):
            parts.append("#")
        elif isinstance(cur, bool) or cur is None:
            parts.append(json.dumps(cur))
        elif isinstance(cur, dict):
            parts.append("{")
            items = sorted(cur.items())
            stack.append((1, "}"))
            for idx in range(len(items) - 1, -1, -1):
                k, val = items[idx]
                stack.append((0, val))
                stack.append((1, json.dumps(k) + ":"))
                if idx > 0:
                    stack.append((1, ","))
        elif isinstance(cur, list):
            parts.append("[")
            stack.append((1, "]"))
            for idx in range(len(cur) - 1, -1, -1):
                stack.append((0, cur[idx]))
                if idx > 0:
                    stack.append((1, ","))
        else:
            parts.append(json.dumps(cur))
    return "".join(parts)


def _is_numeric_list(lst: list) -> bool:
    return bool(lst) and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) for x in lst
    )


def _report_tree_diff(a, b, path: str = "") -> str | None:
    """Compare JSON import reports preserving exact booleans, keys, list lengths,
    ordered numeric coordinate arrays, and status strings while treating JSON int/float
    (excluding bool) as compatible numeric types and tolerating `_EASYEDA_COORD_TOL`
    on numeric coordinates and 4+-decimal coordinates inside strings."""
    if _number(a) and _number(b):
        if isinstance(a, int) and isinstance(b, int):
            if a != b:
                return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
            return None
        try:
            ok = (
                math.isfinite(a)
                and math.isfinite(b)
                and abs(a - b) <= _EASYEDA_COORD_TOL
            )
        except OverflowError:
            ok = False
        if not ok:
            return f"{path or '/'}: expected {a}, got {b}"
        return None
    if type(a) is not type(b):
        return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
    if isinstance(a, bool) or a is None:
        if a != b:
            return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
        return None
    if isinstance(a, str):
        if not _compare_report_string(a, b):
            return f"{path or '/'}: expected {a[:80]!r}, got {b[:80]!r}"
        return None
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f"{path or '/'}: keys {sorted(a)[:8]} expected, got {sorted(b)[:8]}"
        for k in sorted(a):
            d = _report_tree_diff(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path or '/'}: {len(a)} items expected, got {len(b)}"
        # Try direct order first. Numeric coordinate lists (e.g. [x, y]) must stay ordered.
        direct_err = None
        for i, (x, y) in enumerate(zip(a, b)):
            d = _report_tree_diff(x, y, f"{path}[{i}]")
            if d:
                direct_err = d
                break
        if direct_err is None or _is_numeric_list(a) or _is_numeric_list(b):
            return direct_err
        # For unordered lists of dicts/strings, group by coordinate-masked template and match
        # within each template group by exact bipartite matching.
        eg: dict[str, list] = collections.defaultdict(list)
        gg: dict[str, list] = collections.defaultdict(list)
        for item in a:
            eg[_report_template_key(item)].append(item)
        for item in b:
            gg[_report_template_key(item)].append(item)
        if eg.keys() != gg.keys():
            return direct_err
        for key in sorted(eg):
            ea, ga = eg[key], gg[key]
            if len(ea) != len(ga):
                return direct_err
            adj = [
                [
                    j
                    for j, g_item in enumerate(ga)
                    if _report_tree_diff(e_item, g_item) is None
                ]
                for e_item in ea
            ]
            if not _bipartite_match(adj, len(ga)):
                return direct_err
        return None
    return None if a == b else f"{path or '/'}: differs"


def compare_report_invariants(expected: str, got: str) -> str | None:
    """Compare JSON import reports strictly on all non-coordinate scalars (booleans, counts,
    status strings), keys, and list lengths while allowing `_EASYEDA_COORD_TOL` coordinate
    jitter."""
    try:
        ej = json.loads(expected)
    except ValueError:
        return "content differs"
    try:
        gj = json.loads(got, parse_constant=_reject, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return "not valid JSON (or a key given twice)"
    try:
        return _report_tree_diff(ej, gj)
    except RecursionError:
        return "JSON nesting depth exceeded"


def compare_invariant_file(
    expected: bytes,
    got: str,
    rel: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None = None,
    got_home: str | None = None,
    *,
    exp_ids: dict[str, str] | None = None,
    got_ids: dict[str, str] | None = None,
) -> str | None:
    """Compare observable semantic invariants for outputs whose exact coordinates vary across
    KiCad runs (such as EasyEDA Standard imports)."""
    gb, err = _read_candidate_bytes(got)
    if err is not None:
        return err
    if expected == gb and exp_ids is None and got_ids is None:
        return None
    try:
        et = normalise(expected.decode("utf-8"), exp_root, exp_home)
    except UnicodeDecodeError:
        return None if expected == gb else "content differs"
    try:
        gt = normalise(gb.decode("utf-8"), got_root, got_home)
    except UnicodeDecodeError:
        return "not text"
    ext = _ext(rel)
    if ext == ".kicad_pcb" or et.lstrip().startswith("(kicad_pcb"):
        return compare_board_invariants(et, gt, exp_ids=exp_ids, got_ids=got_ids)
    if ext == ".json":
        return compare_report_invariants(et, gt)
    return compare_text(et, gt)
