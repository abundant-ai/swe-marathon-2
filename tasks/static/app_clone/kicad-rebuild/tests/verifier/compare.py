"""Compares one output file, or one output stream, with the recorded one."""

from __future__ import annotations

import collections
import hashlib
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
from .normalise import _MEMBERS, _masked, _own_id, _top_items, canonical, normalise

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


MAX_ARCHIVE_BYTES = 256 << 20  # 256 MiB total extracted budget per zip/tgz output


def _members(
    data: bytes, rel: str = ".zip", max_bytes: int = MAX_ARCHIVE_BYTES
) -> dict[str, bytes] | None:
    """{name: content} of the files of a zip or gzip-compressed tar archive (ODB++ writes
    either); None if it is not one, holds two members of one name, or exceeds `max_bytes`
    total extracted bytes. The gzip header's time does not matter."""
    try:
        remaining = max_bytes
        out: dict[str, bytes] = {}
        if rel.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                for i in infos:
                    if i.file_size > remaining:
                        return None
                    with z.open(i) as f:
                        chunk = f.read(remaining + 1)
                    if len(chunk) > remaining:
                        return None
                    remaining -= len(chunk)
                    out[i.filename] = chunk
        else:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
                infos = [m for m in t.getmembers() if m.isfile()]
                for m in infos:
                    if m.size > remaining:
                        return None
                    f = t.extractfile(m)
                    if f is None:
                        return None
                    chunk = f.read(remaining + 1)
                    if len(chunk) > remaining:
                        return None
                    remaining -= len(chunk)
                    out[m.name] = chunk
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


_EASYEDA_COORD_RE = re.compile(
    r"\((at|start|end|mid|xy|center)\s+"
    r"([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)"
    r"(?:\s+([-+]?\d+(?:\.\d+)?))?\)"
)
_EASYEDA_STR_FLOAT_RE = re.compile(r"[-+]?\d+\.\d{4,}")
_EASYEDA_COORD_TOL = 1e-4  # mm tolerance for EasyEDA Standard coordinate jitter
_FP_PREFIXES = ("(footprint", "(module")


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
    """Exact maximum bipartite matching (Kuhn's algorithm): True iff every left node can be
    matched to a distinct right node."""
    n_left = len(adj)
    if n_left != n_right:
        return False
    match_r = [-1] * n_right

    def _dfs(u: int, seen: list[bool]) -> bool:
        for v in adj[u]:
            if seen[v]:
                continue
            seen[v] = True
            if match_r[v] == -1 or _dfs(match_r[v], seen):
                match_r[v] = u
                return True
        return False

    for u in range(n_left):
        if not _dfs(u, [False] * n_right):
            return False
    return True


def _footprint_descriptor(
    chunk: str,
) -> tuple[str, tuple[tuple[float, ...], dict[str, list[tuple[float, ...]]]]]:
    """Build a coordinate-jitter-independent key and per-child-skeleton coordinate map for a
    footprint, avoiding quantization-boundary sort flips on sibling children."""
    sub_spans = _top_items(chunk)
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


def _canonical_board_items_for_invariants(
    text: str,
) -> list[tuple[str, object]] | None:
    """Return `(skeleton_key, payload)` for every top-level item of a `.kicad_pcb` with UUIDs
    and teardrop priorities masked, group member hashes computed over coordinate-masked
    skeletons (so 6th-decimal jitter never perturbs group hashes), and footprint children
    grouped by exact skeleton without quantization-boundary sorting."""
    spans = _board_top_item_spans(text)
    if spans is None:
        return None
    raw_items = [text[a:b] for a, b in spans]

    # Compute coordinate-invariant hashes for every board/footprint item UUID so `(group ...)`
    # member sets do not flip when member coordinates jitter by 1e-6 mm.
    names: dict[str, str] = {}
    for r in raw_items:
        if r.startswith(_FP_PREFIXES):
            fp_key, _ = _footprint_descriptor(_masked(r))
            fid = _own_id(r)
            if fid:
                names[fid] = hashlib.sha1(fp_key.encode()).hexdigest()[:12]
            for sa, sb in _top_items(r):
                sub = r[sa:sb]
                sid = _own_id(sub)
                if sid:
                    s_skel, _ = _extract_coord_skeleton(_masked(sub))
                    names[sid] = hashlib.sha1(s_skel.encode()).hexdigest()[:12]
        else:
            iid = _own_id(r)
            if iid:
                skel, _ = _extract_coord_skeleton(_masked(r))
                names[iid] = hashlib.sha1(skel.encode()).hexdigest()[:12]

    def _resolve_members(m: re.Match[str]) -> str:
        ids = re.findall(r'"([^"]*)"', m.group(1))
        return (
            "(members " + " ".join(sorted(names.get(i.lower(), "?") for i in ids)) + ")"
        )

    kids = list(raw_items)
    groups = [(idx, r) for idx, r in enumerate(raw_items) if r.startswith("(group")]
    for _ in range(len(groups) + 1):
        before = dict(names)
        for idx, r in groups:
            kids[idx] = _MEMBERS.sub(_resolve_members, r)
            gid = _own_id(r)
            if gid:
                g_skel, _ = _extract_coord_skeleton(_masked(kids[idx]))
                names[gid] = hashlib.sha1(g_skel.encode()).hexdigest()[:12]
        if names == before:
            break

    out: list[tuple[str, object]] = []
    for k in kids:
        if k.startswith("(zone") and "(teardrop" in k:
            k = re.sub(r"\(priority \d+\)", "(priority <N>)", k)
        masked = _masked(k)
        if masked.startswith(_FP_PREFIXES):
            fp_key, fp_data = _footprint_descriptor(masked)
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
    # Exact bipartite matching for small groups, greedy nearest-neighbor fallback for large ones
    if len(se) <= 128:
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
    used = [False] * len(sg)
    for a in se:
        best_j = -1
        best_d = _EASYEDA_COORD_TOL + 1.0
        for j, b in enumerate(sg):
            if used[j] or len(a) != len(b):
                continue
            d = max((abs(x - y) for x, y in zip(a, b)), default=0.0)
            if d <= _EASYEDA_COORD_TOL and d < best_d:
                best_d = d
                best_j = j
        if best_j < 0:
            return False
        used[best_j] = True
    return True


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
    return all(_match_coord_vectors(eg[k], gg[k]) for k in eg)


def _match_footprints(exp_fps: list, got_fps: list) -> bool:
    if len(exp_fps) != len(got_fps):
        return False
    if len(exp_fps) == 1:
        return _footprints_match(exp_fps[0], got_fps[0])
    adj = [
        [j for j, gfp in enumerate(got_fps) if _footprints_match(efp, gfp)]
        for efp in exp_fps
    ]
    return _bipartite_match(adj, len(got_fps))


def compare_board_invariants(expected: str, got: str) -> str | None:
    """Compare a KiCad PCB preserving full board structure (footprints with pads, track
    widths, layers, nets, vias, zones, groups, properties) while allowing `_EASYEDA_COORD_TOL`
    jitter only on coordinate tuples `(at|start|end|mid|xy|center)`."""
    ei = _canonical_board_items_for_invariants(expected)
    gi = _canonical_board_items_for_invariants(got)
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
    """Coordinate-free template key for grouping unordered report list entries."""
    if isinstance(v, str):
        return _EASYEDA_STR_FLOAT_RE.sub("<F>", v)
    if isinstance(v, dict):
        return json.dumps(
            {k: _report_template_key(val) for k, val in sorted(v.items())},
            sort_keys=True,
        )
    if isinstance(v, list):
        return json.dumps([_report_template_key(x) for x in v])
    if isinstance(v, float):
        return "<F>"
    return json.dumps(v)


def _is_numeric_list(lst: list) -> bool:
    return bool(lst) and all(
        isinstance(x, (int, float)) and not isinstance(x, bool) for x in lst
    )


def _report_tree_diff(a, b, path: str = "") -> str | None:
    """Compare JSON import reports preserving exact booleans, integers, keys, list lengths,
    ordered numeric coordinate arrays, and status strings while tolerating `_EASYEDA_COORD_TOL`
    only on float values and 4+-decimal coordinates inside strings."""
    if type(a) is not type(b):
        return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
    if isinstance(a, (bool, int)) or a is None:
        if a != b:
            return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
        return None
    if isinstance(a, float):
        if not (math.isfinite(b) and abs(a - b) <= _EASYEDA_COORD_TOL):
            return f"{path or '/'}: expected {a}, got {b}"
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
    except ValueError:
        return "not valid JSON (or a key given twice)"
    return _report_tree_diff(ej, gj)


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
