"""Output comparison rules for blender-rebuild (gold A / gold B vs submission).

Supports:
  - Text & terminal logs: timing/memory/build/path masking + numeric tolerance (1e-5 rel / 1e-6 abs)
  - JSON files: structural comparison with numeric tolerance (overflow-safe; tool/parse errors on gold raise GoldComparisonError)
  - 3D mesh/scene formats with producer/build-string normalization (per instruction.md):
      * OBJ / MTL: strips `#` producer comment lines, compares directives & coordinates numerically
      * STL (ASCII & binary): ignores 80-byte binary header or ASCII solid name, compares triangle counts & normals/vertices
      * PLY (ASCII & binary): strips `comment` header lines, compares schema & payload numerically/structurally
      * glTF / GLB: strips `asset.generator` / `asset.copyright` from JSON chunk, compares scene JSON & BIN buffer
      * SVG: strips XML comments before numeric text comparison
      * FBX: cross-imported in isolated gold Blender (`uid 10002`, `-Y`) via `fbx_inspect.py`, comparing objects/meshes/materials
  - .blend files: on-disk compression magic verification + cross-open structural comparison
    (preserving sibling library `.blend` files in per-side subdirs so relative links resolve, and
    checking scenes, objects, standalone meshes/fake-users, collections, libraries/overrides,
    materials/links/defaults, actions/fcurves, and packed image pixel digests)
  - OpenEXR / multilayer EXR / Radiance HDR: decoded via OpenImageIO under uid 10002 verifying
    subimages, dimensions, channel inventories, finite masks, and per-channel numerical NRMSE
  - Video outputs (MP4/WEBM/MKV): decoded via ffprobe/ffmpeg under uid 10002 verifying codec,
    container compatibility, frame rate, dimensions, frame count, and decoded RGB frame RMSE
  - Rendered images (PNG/TGA/BMP/TIFF/JPEG/WEBP/JP2/DPX/CIN):
      * verifies detected format (`%m`) and dimensions (`%w %h`)
      * GUI & Workbench/EEVEE/Compositor/VSE: <= 0.5% pixels off by > 2% luminance
      * Cycles CPU path-traced renders: 4x downsampled block-mean RMSE <= 0.06
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

HELPER_UID = 10002  # isolated unprivileged user for image/blend/EXR/FBX/video inspection tools
INSPECT_SCRIPT = Path(__file__).with_name("blend_inspect.py")
FBX_SCRIPT = Path(__file__).with_name("fbx_inspect.py")
EXR_SCRIPT = Path(__file__).with_name("exr_compare.py")
VIDEO_SCRIPT = Path(__file__).with_name("video_compare.py")


class GoldComparisonError(Exception):
    """Raised when a gold-vs-gold comparison fails due to IO, parse, or inspection tool error."""


_TIME_VAL = r"(?:\d+:\d+(?::\d+)?(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:ms|ns|us|s|sec|secs|seconds|min|mins|m|h|hr|hrs)\b)"
_MASK_SUBS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\d{2}:\d{2}:\d{2}\s*\|\s*"), "<TS> | "),
    (re.compile(rf"\b(Time|Remaining|Saving|Elapsed):\s*{_TIME_VAL}", re.IGNORECASE), r"\1: <TIME>"),
    (re.compile(r"\bMem\s*:\s*[0-9.]+\s*[KMGT]?B?\b", re.IGNORECASE), "<MEM>"),
    (re.compile(r"\bPeak\s*[: ]+\s*[0-9.]+\s*[KMGT]?B?\b", re.IGNORECASE), "<PEAK>"),
    (re.compile(r"\b(took|in)\s+[0-9.]+\s*(?:ms|ns|us|s|sec|secs|seconds)\b", re.IGNORECASE), r"\1 <TIME>"),
    (re.compile(r"\b[0-9.]+\s*(?:ms|ns|us|sec|secs|seconds)\b", re.IGNORECASE), "<TIME>"),
    (re.compile(r"/(?:tmp|work|data)/[^\s'\"<>]*/blender_[A-Za-z0-9_.-]+/([^\s'\"<>/]+)"), r"<MASK>/\1"),
    (re.compile(r"/(?:tmp|work|data)/[^\s'\"<>]*/blender_[A-Za-z0-9_.-]+/?"), "<MASK>"),
    (re.compile(r"/(?:tmp|work|data)/case-homes/[^\s'\"<>/]+/([^\s'\"<>/]+)"), r"<MASK>/\1"),
    (re.compile(r"/(?:tmp|work|data)/case-homes/[^\s'\"<>/]+/?"), "<MASK>"),
    (re.compile(r"/(?:tmp|work|data)/(?:[^\s'\"<>]*/)+([^\s'\"<>/]+)"), r"<MASK>/\1"),
    (re.compile(r"/(?:tmp|work|data)/[^\s'\"<>]+"), "<MASK>"),
    (re.compile(r"/opt/gold[^\s'\"<>]*"), "<MASK>"),
    (re.compile(r"/app/rebuild[^\s'\"<>]*"), "<MASK>"),
    (re.compile(r"0x[0-9a-fA-F]{6,16}"), "<MASK>"),
]
_NUM_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")

_IMG_EXT = {".png", ".tga", ".bmp", ".tif", ".tiff", ".webp", ".jpg", ".jpeg", ".jp2", ".dpx", ".cin"}
_TEXT_EXT = {".txt", ".log", ".csv"}


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _blend_encoding(p: Path) -> str:
    head = p.read_bytes()[:8]
    if head.startswith(b"BLENDER"):
        return "plain"
    if head.startswith(b"\x28\xb5\x2f\xfd"):
        return "zstd"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    return "unknown"


_SAVED_RE = re.compile(r"^(Info:\s*)?Saved:\s*(['\"]?)(.+?)\2(\s*)$")
_READ_BLEND_RE = re.compile(r"^Read blend:\s*(['\"]?)(.+?)\1(\s*)$")


def mask_log(text: str) -> str:
    lines: list[str] = []
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if ln.startswith(("Fra:", "build ", "Build ", "ALSA lib", "MESA:", "libEGL")):
            continue
        if ln == "could not get a list of mounted file-systems":
            continue
        m_save = _SAVED_RE.match(ln)
        if m_save:
            base = os.path.basename(m_save.group(3).strip())
            lines.append(f"Saved: {base}")
            continue
        m_read = _READ_BLEND_RE.match(ln)
        if m_read:
            base = os.path.basename(m_read.group(2).strip())
            lines.append(f"Read blend: {base}")
            continue
        cleaned = re.sub(r"[ \t]*\((?:hash|built)\b[^)]*\)", "", ln, flags=re.IGNORECASE)
        for pat, repl in _MASK_SUBS:
            cleaned = pat.sub(repl, cleaned)
        cleaned = cleaned.strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def numbers_close(a: float, b: float, rel: float = 1e-5, abs_tol: float = 1e-6) -> bool:
    if math.isnan(a) and math.isnan(b):
        return True
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= max(abs_tol, rel * max(abs(a), abs(b)))


def _json_close(a, b, rel: float = 1e-4, abs_tol: float = 1e-5) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, int) and isinstance(b, int):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        try:
            fa, fb = float(a), float(b)
        except (OverflowError, ValueError):
            return False
        return numbers_close(fa, fb, rel=rel, abs_tol=abs_tol)
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_close(x, y, rel, abs_tol) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_json_close(a[k], b[k], rel, abs_tol) for k in a)
    return a == b


_OBJ_NUMERIC_DIRECTIVES = frozenset({"v", "vt", "vn", "vp"})
_OBJ_INDEX_DIRECTIVES = frozenset({"f", "l", "p"})


def _compare_obj_text(ta: str, tb: str, rel: float = 1e-4, abs_tol: float = 1e-5) -> tuple[bool, str]:
    """Compare OBJ semantically via resolved per-corner (v, vt, vn) values and vertex-sharing topology.

    Preserves winding, shared-vertex connectivity, material/object/group/smoothing state, and bindings,
    while allowing consistent local table renumbering, `s 0`/`s off` equivalence, and equivalent face
    ordering or cyclic corner rotation within identical `(o, g, usemtl, s)` contexts.
    """

    def _parse_obj(text: str) -> tuple[list[tuple], list[list[float]], int, str] | None:
        streams: dict[str, list[list[float]]] = {"v": [], "vt": [], "vn": [], "vp": []}
        used_v: set[int] = set()
        commands: list[tuple] = []

        def _resolve_idx(tok: str, seen: int) -> int | None:
            try:
                idx = int(tok)
            except ValueError:
                return None
            if idx == 0:
                return None
            r = idx if idx > 0 else (seen + 1 + idx)
            return r if 1 <= r <= seen else None

        def _resolve_corners(tokens: list[str]) -> list[tuple] | None:
            vc, vtc, vnc = len(streams["v"]), len(streams["vt"]), len(streams["vn"])
            out: list[tuple] = []
            for tok in tokens:
                segs = tok.split("/")
                if len(segs) > 3 or not segs[0]:
                    return None
                rv = _resolve_idx(segs[0], vc)
                if rv is None:
                    return None
                used_v.add(rv - 1)
                v_val = streams["v"][rv - 1]
                vt_val: list[float] | None = None
                vn_val: list[float] | None = None
                if len(segs) >= 2 and segs[1]:
                    rvt = _resolve_idx(segs[1], vtc)
                    if rvt is None:
                        return None
                    vt_val = streams["vt"][rvt - 1]
                if len(segs) == 3 and segs[2]:
                    rvn = _resolve_idx(segs[2], vnc)
                    if rvn is None:
                        return None
                    vn_val = streams["vn"][rvn - 1]
                out.append((rv - 1, v_val, vt_val, vn_val))
            return out

        for lineno, raw in enumerate(text.splitlines(), 1):
            ln = raw.split("#", 1)[0].strip()
            if not ln:
                continue
            parts = ln.split()
            directive = parts[0]
            if directive in _OBJ_NUMERIC_DIRECTIVES:
                try:
                    vals = [float(x) for x in parts[1:]]
                except ValueError:
                    return None, [], 0, f"obj-parse(L{lineno}: bad float {ln[:60]!r})"
                streams[directive].append(vals)
            elif directive in _OBJ_INDEX_DIRECTIVES:
                corners = _resolve_corners(parts[1:])
                if corners is None:
                    return None, [], 0, f"obj-parse(L{lineno}: bad index {ln[:60]!r})"
                commands.append((directive, corners))
            elif directive == "s":
                val = parts[1].lower() if len(parts) > 1 else "off"
                if val in {"0", "off"}:
                    val = "off"
                commands.append(("s", val))
            else:
                split_pair = re.split(r"[ \t]+", ln, maxsplit=1)
                commands.append((directive, split_pair[1] if len(split_pair) > 1 else ""))
        loose_v = [streams["v"][i] for i in range(len(streams["v"])) if i not in used_v]
        loose_v.sort()
        return commands, loose_v, len(used_v), ""

    ca, la_loose, n_used_a, erra = _parse_obj(ta)
    cb, lb_loose, n_used_b, errb = _parse_obj(tb)
    if ca is None:
        return False, erra
    if cb is None:
        return False, errb
    if n_used_a != n_used_b:
        return False, f"obj-used-v({n_used_a} vs {n_used_b})"
    if len(la_loose) != len(lb_loose):
        return False, f"obj-loose-v({len(la_loose)} vs {len(lb_loose)})"
    for va, vb in zip(la_loose, lb_loose):
        if len(va) != len(vb) or not all(numbers_close(u, v, rel=rel, abs_tol=abs_tol) for u, v in zip(va, vb)):
            return False, "obj-loose-v-diff"

    def _vec_close(va: list[float] | None, vb: list[float] | None) -> bool:
        if (va is None) != (vb is None):
            return False
        if va is None or vb is None:
            return True
        return len(va) == len(vb) and all(numbers_close(u, v, rel=rel, abs_tol=abs_tol) for u, v in zip(va, vb))

    # Fast path: exact command & face order with bidirectional vertex-sharing verification
    def _compare_exact_order() -> tuple[bool, str]:
        if len(ca) != len(cb):
            return False, f"obj-commands({len(ca)} vs {len(cb)})"
        v_a2b: dict[int, int] = {}
        v_b2a: dict[int, int] = {}
        for idx, (xa, xb) in enumerate(zip(ca, cb), 1):
            if xa[0] != xb[0]:
                return False, f"obj-cmd-diff(#{idx}: {xa[0]!r} vs {xb[0]!r})"
            if xa[0] in _OBJ_INDEX_DIRECTIVES:
                ra, rb = xa[1], xb[1]
                if len(ra) != len(rb):
                    return False, f"obj-face-arity(#{idx}: {len(ra)} vs {len(rb)})"
                for (rva, va, vta, vna), (rvb, vb, vtb, vnb) in zip(ra, rb):
                    if not (_vec_close(va, vb) and _vec_close(vta, vtb) and _vec_close(vna, vnb)):
                        return False, f"obj-corner-diff(#{idx})"
                    prev_b = v_a2b.get(rva)
                    prev_a = v_b2a.get(rvb)
                    if (prev_b is not None and prev_b != rvb) or (prev_a is not None and prev_a != rva):
                        return False, f"obj-vertex-sharing(#{idx})"
                    v_a2b[rva] = rvb
                    v_b2a[rvb] = rva
            elif xa[1] != xb[1]:
                return False, f"obj-cmd-diff(#{idx}: gold={str(xa)[:60]!r} sub={str(xb)[:60]!r})"
        return True, "obj-close"

    ok_exact, why_exact = _compare_exact_order()
    if ok_exact:
        return True, why_exact

    # Context-grouped tolerance-aware canonical comparison: allows equivalent face ordering,
    # cyclic corner rotation, and clean-room decimal formatting within identical
    # `(o, g, usemtl, s)` contexts while strictly checking winding, corner bindings,
    # multiplicity, and a complete shared-vertex bijection.
    def _group_by_context(cmds: list[tuple]) -> tuple[list[tuple[str, str]], dict[tuple, list[list[tuple]]]]:
        cur_o, cur_g, cur_m, cur_s = "", "", "", "off"
        globals_list: list[tuple[str, str]] = []
        buckets: dict[tuple, list[list[tuple]]] = {}
        for d, payload in cmds:
            if d == "o":
                cur_o = payload
            elif d == "g":
                cur_g = payload
            elif d == "usemtl":
                cur_m = payload
            elif d == "s":
                cur_s = payload
            elif d in _OBJ_INDEX_DIRECTIVES:
                ctx = (d, cur_o, cur_g, cur_m, cur_s)
                buckets.setdefault(ctx, []).append(payload)
            else:
                globals_list.append((d, payload))
        return globals_list, buckets

    ga, ba = _group_by_context(ca)
    gb, bb = _group_by_context(cb)
    if ga != gb or ba.keys() != bb.keys():
        return False, why_exact

    # Exact per-vertex corner-use degrees (integer topology invariant, no rounding)
    deg_a: dict[int, int] = {}
    deg_b: dict[int, int] = {}
    max_coord = 1.0
    for elems in ba.values():
        for corners in elems:
            for rv, v, _vt, _vn in corners:
                deg_a[rv] = deg_a.get(rv, 0) + 1
                for cval in v:
                    if abs(cval) > max_coord:
                        max_coord = abs(cval)
    for elems in bb.values():
        for corners in elems:
            for rv, v, _vt, _vn in corners:
                deg_b[rv] = deg_b.get(rv, 0) + 1
                for cval in v:
                    if abs(cval) > max_coord:
                        max_coord = abs(cval)
    if sorted(deg_a.values()) != sorted(deg_b.values()):
        return False, "obj-vertex-sharing"

    cell = max(1e-2, max_coord * rel * 10.0)

    def _centroid_cell(corners: list[tuple]) -> tuple[int, int, int]:
        n = len(corners) or 1
        sx = sy = sz = 0.0
        for _rv, v, _vt, _vn in corners:
            sx += v[0] if len(v) > 0 else 0.0
            sy += v[1] if len(v) > 1 else 0.0
            sz += v[2] if len(v) > 2 else 0.0
        return (math.floor((sx / n) / cell), math.floor((sy / n) / cell), math.floor((sz / n) / cell))

    def _match_rotations(directive: str, ra: list[tuple], rb: list[tuple]) -> list[int]:
        if len(ra) != len(rb):
            return []
        rots = range(len(ra)) if (directive == "f" and len(ra) > 1) else (0,)
        hits: list[int] = []
        for rot in rots:
            ok = True
            for k in range(len(ra)):
                _rva, va, vta, vna = ra[k]
                _rvb, vb, vtb, vnb = rb[(k + rot) % len(rb)]
                if not (_vec_close(va, vb) and _vec_close(vta, vtb) and _vec_close(vna, vnb)):
                    ok = False
                    break
            if ok:
                hits.append(rot)
        return hits

    def _bijection_ok(ra: list[tuple], rb: list[tuple], rot: int, a2b: dict[int, int], b2a: dict[int, int]) -> bool:
        local_a2b: dict[int, int] = {}
        local_b2a: dict[int, int] = {}
        n = len(ra)
        for k in range(n):
            rva = ra[k][0]
            rvb = rb[(k + rot) % n][0]
            if deg_a.get(rva) != deg_b.get(rvb):
                return False
            pb = a2b.get(rva, local_a2b.get(rva))
            pa = b2a.get(rvb, local_b2a.get(rvb))
            if (pb is not None and pb != rvb) or (pa is not None and pa != rva):
                return False
            local_a2b[rva] = rvb
            local_b2a[rvb] = rva
        return True

    v_a2b: dict[int, int] = {}
    v_b2a: dict[int, int] = {}
    for ctx in sorted(ba.keys()):
        directive = ctx[0]
        ea, eb = ba[ctx], bb[ctx]
        if len(ea) != len(eb):
            return False, f"obj-ctx-count({ctx}: {len(ea)} vs {len(eb)})"
        grid: dict[tuple[int, int, int], list[int]] = {}
        for j, rb in enumerate(eb):
            grid.setdefault(_centroid_cell(rb), []).append(j)
        used_b: set[int] = set()
        # Match elements with unambiguous candidates first so v_a2b anchors tightly before any ties
        pending: list[list[tuple]] = []
        for ra in ea:
            cx, cy, cz = _centroid_cell(ra)
            cands: list[tuple[int, int]] = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in grid.get((cx + dx, cy + dy, cz + dz), ()):
                            if j in used_b:
                                continue
                            for rot in _match_rotations(directive, ra, eb[j]):
                                if _bijection_ok(ra, eb[j], rot, v_a2b, v_b2a):
                                    cands.append((j, rot))
            if not cands:
                return False, why_exact
            if len(cands) == 1:
                j_hit, rot_hit = cands[0]
                used_b.add(j_hit)
                rb = eb[j_hit]
                n = len(ra)
                for k in range(n):
                    rva = ra[k][0]
                    rvb = rb[(k + rot_hit) % n][0]
                    v_a2b[rva] = rvb
                    v_b2a[rvb] = rva
            else:
                pending.append(ra)
        for ra in pending:
            cx, cy, cz = _centroid_cell(ra)
            chosen: tuple[int, int] | None = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in grid.get((cx + dx, cy + dy, cz + dz), ()):
                            if j in used_b:
                                continue
                            for rot in _match_rotations(directive, ra, eb[j]):
                                if _bijection_ok(ra, eb[j], rot, v_a2b, v_b2a):
                                    chosen = (j, rot)
                                    break
                            if chosen is not None:
                                break
                        if chosen is not None:
                            break
                    if chosen is not None:
                        break
                if chosen is not None:
                    break
            if chosen is None:
                return False, "obj-vertex-sharing"
            j_hit, rot_hit = chosen
            used_b.add(j_hit)
            rb = eb[j_hit]
            n = len(ra)
            for k in range(n):
                rva = ra[k][0]
                rvb = rb[(k + rot_hit) % n][0]
                v_a2b[rva] = rvb
                v_b2a[rvb] = rva
    if len(v_a2b) != n_used_a or len(v_b2a) != n_used_b:
        return False, "obj-vertex-sharing"
    return True, "obj-close"


def _text_numeric_close(ta: str, tb: str, rel: float = 1e-5, abs_tol: float = 1e-6) -> tuple[bool, str]:
    la = ta.splitlines()
    lb = tb.splitlines()
    if len(la) != len(lb):
        first_a = la[0][:80] if la else ""
        first_b = lb[0][:80] if lb else ""
        for idx, (x, y) in enumerate(zip(la, lb)):
            if x != y:
                return False, f"text-diff(lines={len(la)}v{len(lb)} L{idx}: gold={x[:80]!r} sub={y[:80]!r})"
        extra = (la[len(lb)] if len(la) > len(lb) else lb[len(la)])[:80]
        return False, f"text-diff(lines={len(la)}v{len(lb)} extra={extra!r} first={first_a!r}/{first_b!r})"
    for idx, (x, y) in enumerate(zip(la, lb)):
        if x == y:
            continue
        if _NUM_RE.sub("<N>", x) != _NUM_RE.sub("<N>", y):
            return False, f"text-diff(L{idx}: gold={x[:80]!r} sub={y[:80]!r})"
        try:
            na = [float(m) for m in _NUM_RE.findall(x)]
            nb = [float(m) for m in _NUM_RE.findall(y)]
        except (OverflowError, ValueError):
            return False, f"text-diff(num-parse L{idx})"
        if len(na) != len(nb) or not all(numbers_close(u, v, rel, abs_tol) for u, v in zip(na, nb)):
            return False, f"text-diff(num L{idx}: gold={x[:80]!r} sub={y[:80]!r})"
    return True, "text-close"


def _strip_hash_comments(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))


def _compare_stl(pa: Path, pb: Path) -> tuple[bool, str]:
    """Compare ASCII or binary STL while ignoring allowed producer/build header strings."""
    da, db = pa.read_bytes(), pb.read_bytes()

    def _is_binary_stl(raw: bytes) -> bool:
        if len(raw) < 84:
            return False
        n_tris = struct.unpack_from("<I", raw, 80)[0]
        return len(raw) == 84 + 50 * n_tris

    ba, bb = _is_binary_stl(da), _is_binary_stl(db)
    if ba != bb:
        return False, f"stl format mismatch (binary={ba} vs {bb})"
    if ba:
        na = struct.unpack_from("<I", da, 80)[0]
        nb = struct.unpack_from("<I", db, 80)[0]
        if na != nb:
            return False, f"stl binary tris {na} vs {nb}"
        if da[80:] == db[80:]:
            return True, f"stl-bin-exact({na})"
        for i in range(na):
            off = 84 + i * 50
            fa = struct.unpack_from("<12fH", da, off)
            fb = struct.unpack_from("<12fH", db, off)
            if fa[12] != fb[12] or not all(numbers_close(u, v, rel=1e-4, abs_tol=1e-5) for u, v in zip(fa[:12], fb[:12])):
                return False, f"stl binary tri {i} diff"
        return True, f"stl-bin-close({na})"

    # ASCII STL: normalize `solid <name>` / `endsolid <name>` headers and numeric whitespace
    def _norm_ascii_stl_lines(raw: bytes) -> list[list[str]]:
        out: list[list[str]] = []
        for ln in raw.decode("utf-8", errors="replace").splitlines():
            s = ln.strip()
            if not s:
                continue
            toks = s.split()
            low0 = toks[0].lower()
            if low0 == "solid":
                out.append(["solid"])
            elif low0 == "endsolid":
                out.append(["endsolid"])
            else:
                out.append(toks)
        return out

    la, lb = _norm_ascii_stl_lines(da), _norm_ascii_stl_lines(db)
    if len(la) != len(lb):
        return False, f"stl-ascii-lines({len(la)} vs {len(lb)})"
    for idx, (ta, tb) in enumerate(zip(la, lb), 1):
        if ta == tb:
            continue
        if len(ta) != len(tb):
            return False, f"stl-ascii-diff(L{idx}: {ta} vs {tb})"
        if ta[0] == "vertex" and tb[0] == "vertex" and len(ta) == 4:
            try:
                if not all(numbers_close(float(u), float(v), rel=1e-4, abs_tol=1e-5) for u, v in zip(ta[1:], tb[1:])):
                    return False, f"stl-ascii-diff(L{idx}: {ta} vs {tb})"
            except ValueError:
                return False, f"stl-ascii-diff(L{idx}: {ta} vs {tb})"
        elif len(ta) == 5 and ta[:2] == ["facet", "normal"] and tb[:2] == ["facet", "normal"]:
            try:
                if not all(numbers_close(float(u), float(v), rel=1e-4, abs_tol=1e-5) for u, v in zip(ta[2:], tb[2:])):
                    return False, f"stl-ascii-diff(L{idx}: {ta} vs {tb})"
            except ValueError:
                return False, f"stl-ascii-diff(L{idx}: {ta} vs {tb})"
        else:
            return False, f"stl-ascii-diff(L{idx}: {ta} vs {tb})"
    return True, "stl-ascii-close"


_PLY_TYPE_CANON: dict[str, str] = {
    "char": "int8", "int8": "int8",
    "uchar": "uint8", "uint8": "uint8",
    "short": "int16", "int16": "int16",
    "ushort": "uint16", "uint16": "uint16",
    "int": "int32", "int32": "int32",
    "uint": "uint32", "uint32": "uint32",
    "float": "float32", "float32": "float32",
    "double": "float64", "float64": "float64",
}


def _parse_ply_elements(header: list[str]) -> tuple[list[tuple[str, int, list[tuple]]] | None, str]:
    """Parse canonical PLY element and typed property declarations preserving property names."""
    elements: list[tuple[str, int, list[tuple]]] = []
    for ln in header:
        toks = ln.split()
        if not toks or toks[0] in {"ply", "format", "obj_info"}:
            continue
        if toks[0] == "element" and len(toks) == 3:
            try:
                cnt = int(toks[2])
            except ValueError:
                return None, "ply-bad-element"
            if cnt < 0:
                return None, "ply-bad-element"
            elements.append((toks[1], cnt, []))
        elif toks[0] == "property" and elements:
            if len(toks) == 5 and toks[1] == "list":
                c_canon = _PLY_TYPE_CANON.get(toks[2], toks[2])
                i_canon = _PLY_TYPE_CANON.get(toks[3], toks[3])
                ct, it = _PLY_TYPES.get(c_canon), _PLY_TYPES.get(i_canon)
                if ct is None or it is None:
                    return None, f"ply-unknown-type({toks[2]},{toks[3]})"
                elements[-1][2].append((toks[4], "list", c_canon, i_canon, ct[0], it[0], it[1]))
            elif len(toks) == 3 and toks[1] != "list":
                p_canon = _PLY_TYPE_CANON.get(toks[1], toks[1])
                pt = _PLY_TYPES.get(p_canon)
                if pt is None:
                    return None, f"ply-unknown-type({toks[1]})"
                elements[-1][2].append((toks[2], "scalar", p_canon, "", pt[0], "", pt[1]))
            else:
                return None, f"ply-bad-property({ln})"
        else:
            return None, f"ply-unknown-header({ln})"
    return elements, ""


def _decode_ply_ascii(elements: list[tuple[str, int, list[tuple]]], body: str) -> tuple[list[list[dict[str, object]]] | None, str]:
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    row_idx = 0
    decoded: list[list[dict[str, object]]] = []
    for _ename, count, props in elements:
        recs: list[dict[str, object]] = []
        for _ in range(count):
            if row_idx >= len(lines):
                return None, "ply-ascii-truncated"
            toks = lines[row_idx].split()
            row_idx += 1
            ti = 0
            rec: dict[str, object] = {}
            for pname, kind, _c_can, _i_can, _cc, _ic, is_flt in props:
                if kind == "scalar":
                    if ti >= len(toks):
                        return None, f"ply-ascii-short(L{row_idx})"
                    try:
                        rec[pname] = float(toks[ti]) if is_flt else int(toks[ti])
                    except ValueError:
                        return None, f"ply-ascii-badval(L{row_idx})"
                    ti += 1
                else:
                    if ti >= len(toks):
                        return None, f"ply-ascii-short(L{row_idx})"
                    try:
                        n = int(toks[ti])
                    except ValueError:
                        return None, f"ply-ascii-badlen(L{row_idx})"
                    ti += 1
                    if n < 0 or ti + n > len(toks):
                        return None, f"ply-ascii-listbounds(L{row_idx})"
                    try:
                        rec[pname] = [float(toks[ti + k]) if is_flt else int(toks[ti + k]) for k in range(n)]
                    except ValueError:
                        return None, f"ply-ascii-badval(L{row_idx})"
                    ti += n
            if ti != len(toks):
                return None, f"ply-ascii-extra-tokens(L{row_idx})"
            recs.append(rec)
        decoded.append(recs)
    if row_idx != len(lines):
        return None, f"ply-ascii-trailing({len(lines) - row_idx})"
    return decoded, ""


def _decode_ply_binary(elements: list[tuple[str, int, list[tuple]]], body: bytes, fmt_line: str) -> tuple[list[list[dict[str, object]]] | None, str]:
    endian = "<" if "little_endian" in fmt_line else (">" if "big_endian" in fmt_line else "")
    if not endian:
        return None, f"ply-bin-unsupported-format({fmt_line})"
    pos = 0
    decoded: list[list[dict[str, object]]] = []
    try:
        for _ename, count, props in elements:
            recs: list[dict[str, object]] = []
            for _ in range(count):
                rec: dict[str, object] = {}
                for pname, kind, _c_can, _i_can, c_code, i_code, _is_flt in props:
                    if kind == "scalar":
                        sz = struct.calcsize(endian + c_code)
                        if pos + sz > len(body):
                            return None, "ply-bin-truncated"
                        rec[pname] = struct.unpack_from(endian + c_code, body, pos)[0]
                        pos += sz
                    else:
                        csz = struct.calcsize(endian + c_code)
                        if pos + csz > len(body):
                            return None, "ply-bin-truncated"
                        n = struct.unpack_from(endian + c_code, body, pos)[0]
                        pos += csz
                        if n < 0:
                            return None, f"ply-bin-badlen({n})"
                        if n == 0:
                            rec[pname] = []
                        else:
                            isz = struct.calcsize(endian + i_code) * n
                            if pos + isz > len(body):
                                return None, "ply-bin-truncated"
                            rec[pname] = list(struct.unpack_from(f"{endian}{n}{i_code}", body, pos))
                            pos += isz
                recs.append(rec)
            decoded.append(recs)
    except struct.error as exc:
        return None, f"ply-bin-error:{exc}"
    if pos != len(body):
        return None, f"ply-bin-trailing({len(body) - pos})"
    return decoded, ""


def _compare_ply(pa: Path, pb: Path) -> tuple[bool, str]:
    """Compare ASCII or binary PLY decoding each side via its own header and matching named typed properties."""
    da, db = pa.read_bytes(), pb.read_bytes()

    def _canon_ply_line(ln: str) -> str:
        toks = ln.split()
        if not toks:
            return ""
        if toks[0] == "property":
            if len(toks) == 5 and toks[1] == "list":
                toks[2] = _PLY_TYPE_CANON.get(toks[2], toks[2])
                toks[3] = _PLY_TYPE_CANON.get(toks[3], toks[3])
            elif len(toks) == 3 and toks[1] != "list":
                toks[1] = _PLY_TYPE_CANON.get(toks[1], toks[1])
        return " ".join(toks)

    def _split_ply(raw: bytes) -> tuple[list[str], bytes, str] | None:
        m = re.search(rb"end_header\r?\n", raw)
        if not m:
            return None
        header_lines: list[str] = []
        for ln in raw[: m.start()].decode("utf-8", errors="replace").splitlines():
            toks = ln.split()
            if not toks or toks[0] == "comment":
                continue
            header_lines.append(_canon_ply_line(ln))
        if not header_lines or header_lines[0] != "ply":
            return None
        fmt = next((ln for ln in header_lines if ln.startswith("format ")), "")
        return header_lines, raw[m.end() :], fmt

    sa, sb = _split_ply(da), _split_ply(db)
    if sa is None or sb is None:
        return False, "invalid ply header"
    ha, body_a, fmt_a = sa
    hb, body_b, fmt_b = sb
    if fmt_a != fmt_b:
        return False, f"ply format diff ({fmt_a} vs {fmt_b})"
    ea, erra = _parse_ply_elements(ha)
    eb, errb = _parse_ply_elements(hb)
    if ea is None or eb is None:
        return False, erra or errb
    if len(ea) != len(eb):
        return False, f"ply element count diff ({len(ea)} vs {len(eb)})"
    for (na, ca, pa_props), (nb, cb, pb_props) in zip(ea, eb):
        if na != nb or ca != cb:
            return False, f"ply element diff ({na}:{ca} vs {nb}:{cb})"
        map_a = {p[0]: (p[1], p[2], p[3]) for p in pa_props}
        map_b = {p[0]: (p[1], p[2], p[3]) for p in pb_props}
        if len(map_a) != len(pa_props) or len(map_b) != len(pb_props) or map_a != map_b:
            return False, f"ply property schema diff ({na})"
    if ha == hb and "ascii" not in fmt_a and body_a == body_b:
        return True, "ply-bin-exact"
    if "ascii" in fmt_a:
        reca, da_err = _decode_ply_ascii(ea, body_a.decode("utf-8", errors="replace"))
        recb, db_err = _decode_ply_ascii(eb, body_b.decode("utf-8", errors="replace"))
        tag = "ply-ascii"
    else:
        reca, da_err = _decode_ply_binary(ea, body_a, fmt_a)
        recb, db_err = _decode_ply_binary(eb, body_b, fmt_b)
        tag = "ply-bin"
    if reca is None or recb is None:
        return False, da_err or db_err
    for (ename, _cnt, props_a), rows_a, rows_b in zip(ea, reca, recb):
        for r_idx, (ra, rb) in enumerate(zip(rows_a, rows_b)):
            for pname, kind, _c_can, _i_can, _cc, _ic, is_flt in props_a:
                va, vb = ra[pname], rb[pname]
                if kind == "scalar":
                    if is_flt:
                        if not numbers_close(float(va), float(vb), rel=1e-4, abs_tol=1e-5):  # type: ignore[arg-type]
                            return False, f"{tag}-float-diff({ename}[{r_idx}].{pname}: {va} vs {vb})"
                    elif va != vb:
                        return False, f"{tag}-int-diff({ename}[{r_idx}].{pname}: {va} vs {vb})"
                else:
                    la_v, lb_v = va, vb
                    assert isinstance(la_v, list) and isinstance(lb_v, list)
                    if len(la_v) != len(lb_v):
                        return False, f"{tag}-listlen-diff({ename}[{r_idx}].{pname}: {len(la_v)} vs {len(lb_v)})"
                    if is_flt:
                        if not all(numbers_close(float(u), float(v), rel=1e-4, abs_tol=1e-5) for u, v in zip(la_v, lb_v)):
                            return False, f"{tag}-listfloat-diff({ename}[{r_idx}].{pname})"
                    elif la_v != lb_v:
                        return False, f"{tag}-listint-diff({ename}[{r_idx}].{pname})"
    return True, f"{tag}-close"


_PLY_TYPES: dict[str, tuple[str, bool]] = {
    "char": ("b", False), "int8": ("b", False),
    "uchar": ("B", False), "uint8": ("B", False),
    "short": ("h", False), "int16": ("h", False),
    "ushort": ("H", False), "uint16": ("H", False),
    "int": ("i", False), "int32": ("i", False),
    "uint": ("I", False), "uint32": ("I", False),
    "float": ("f", True), "float32": ("f", True),
    "double": ("d", True), "float64": ("d", True),
}


def _compare_svg(pa: Path, pb: Path, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Compare SVG structurally in drawing order ignoring XML attribute order and comments."""
    import xml.etree.ElementTree as ET

    try:
        ra = ET.fromstring(pa.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ET.ParseError) as exc:
        if strict_gold:
            raise GoldComparisonError(f"gold_A svg parse error: {exc}") from exc
        return False, f"svg-a-error:{exc}"
    try:
        rb = ET.fromstring(pb.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ET.ParseError) as exc:
        if strict_gold:
            raise GoldComparisonError(f"gold_B svg parse error: {exc}") from exc
        return False, f"svg-b-error:{exc}"

    _SVG_NUM_PREFIX = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
    _SVG_WSP = re.compile(r"[ \t\r\n]+")
    _SVG_COMMA_WSP = re.compile(r"(?:[ \t\r\n]+,?[ \t\r\n]*|,[ \t\r\n]*)")
    _SVG_PATH_ARITY = {
        "M": 2, "m": 2, "L": 2, "l": 2, "T": 2, "t": 2,
        "H": 1, "h": 1, "V": 1, "v": 1,
        "S": 4, "s": 4, "Q": 4, "q": 4,
        "C": 6, "c": 6,
        "A": 7, "a": 7,
        "Z": 0, "z": 0,
    }
    _SVG_NAMED_COLORS = {
        "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
        "lime": (0, 255, 0), "green": (0, 128, 0), "blue": (0, 0, 255),
        "yellow": (255, 255, 0), "cyan": (0, 255, 255), "aqua": (0, 255, 255),
        "magenta": (255, 0, 255), "fuchsia": (255, 0, 255), "gray": (128, 128, 128),
        "grey": (128, 128, 128), "silver": (192, 192, 192), "maroon": (128, 0, 0),
        "olive": (128, 128, 0), "purple": (128, 0, 128), "teal": (0, 128, 128),
        "navy": (0, 0, 128), "orange": (255, 165, 0),
    }

    def _parse_svg_num_list(s: str) -> list[float] | None:
        """Full-consumption SVG number list parser rejecting doubled/leading/trailing commas."""
        n = len(s)
        pos = 0
        m = _SVG_WSP.match(s, pos)
        if m:
            pos = m.end()
        if pos == n:
            return []
        nums: list[float] = []
        while pos < n:
            mn = _SVG_NUM_PREFIX.match(s, pos)
            if not mn:
                return None
            nums.append(float(mn.group(0)))
            pos = mn.end()
            if pos == n:
                break
            mc = _SVG_COMMA_WSP.match(s, pos)
            if mc:
                pos = mc.end()
                if pos == n:
                    # Reject trailing comma (whitespace-only trailing is valid)
                    if "," in mc.group(0):
                        return None
                    break
            elif s[pos] in "+-.":
                # SVG allows tightly packed signed/dot numbers like '10-20' or '.5.5'
                continue
            else:
                return None
        return nums

    def _parse_svg_path(s: str) -> list[tuple[str, list[float]]] | None:
        """Full-consumption SVG path grammar parser + implicit command repetition canonicalizer."""
        n = len(s)
        pos = 0
        out: list[tuple[str, list[float]]] = []
        while True:
            mw = _SVG_WSP.match(s, pos)
            if mw:
                pos = mw.end()
            if pos >= n:
                return out
            cmd = s[pos]
            if cmd not in _SVG_PATH_ARITY:
                return None
            pos += 1
            arity = _SVG_PATH_ARITY[cmd]
            if arity == 0:
                out.append((cmd, []))
                continue
            mw = _SVG_WSP.match(s, pos)
            if mw:
                pos = mw.end()
            # Must have at least one parameter group after non-Z command (and no leading comma)
            if pos >= n or s[pos] == ",":
                return None
            cur_cmd = cmd
            first_group = True
            while pos < n:
                if not first_group:
                    mc = _SVG_COMMA_WSP.match(s, pos)
                    if mc:
                        if mc.end() >= n:
                            if "," in mc.group(0):
                                return None
                            pos = mc.end()
                            break
                        if s[mc.end()] in _SVG_PATH_ARITY:
                            if "," in mc.group(0):
                                return None
                            pos = mc.end()
                            break
                        pos = mc.end()
                    elif s[pos] in _SVG_PATH_ARITY:
                        break
                    elif s[pos] not in "+-.0123456789":
                        return None
                args: list[float] = []
                for pi in range(arity):
                    if pi > 0:
                        mc = _SVG_COMMA_WSP.match(s, pos)
                        if mc:
                            pos = mc.end()
                    if pos >= n:
                        return None
                    if cur_cmd in ("A", "a") and pi in (3, 4):
                        if s[pos] not in ("0", "1"):
                            return None
                        args.append(float(s[pos]))
                        pos += 1
                    else:
                        mn = _SVG_NUM_PREFIX.match(s, pos)
                        if not mn:
                            return None
                        args.append(float(mn.group(0)))
                        pos = mn.end()
                out.append((cur_cmd, args))
                if cur_cmd == "M":
                    cur_cmd = "L"
                elif cur_cmd == "m":
                    cur_cmd = "l"
                first_group = False

    _CSS_NUM_RE = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"

    def _parse_svg_color(s: str) -> tuple[int, int, int, float] | None:
        """Parse strict CSS Color 4 syntax supporting legacy comma, modern space, alpha, and hex."""
        t = s.strip().lower()
        if t == "transparent":
            return (0, 0, 0, 0.0)
        if t in _SVG_NAMED_COLORS:
            r, g, b = _SVG_NAMED_COLORS[t]
            return (r, g, b, 1.0)
        if re.fullmatch(r"#[0-9a-f]{6}", t):
            return (int(t[1:3], 16), int(t[3:5], 16), int(t[5:7], 16), 1.0)
        if re.fullmatch(r"#[0-9a-f]{3}", t):
            return (int(t[1] * 2, 16), int(t[2] * 2, 16), int(t[3] * 2, 16), 1.0)
        if re.fullmatch(r"#[0-9a-f]{8}", t):
            return (int(t[1:3], 16), int(t[3:5], 16), int(t[5:7], 16), int(t[7:9], 16) / 255.0)
        if re.fullmatch(r"#[0-9a-f]{4}", t):
            return (int(t[1] * 2, 16), int(t[2] * 2, 16), int(t[3] * 2, 16), int(t[4] * 2, 16) / 255.0)
        m_fn = re.fullmatch(r"(rgba?)\(\s*(.*?)\s*\)", t)
        if not m_fn:
            return None
        inner = m_fn.group(2)

        def _parse_alpha(tok: str) -> float | None:
            ma = re.fullmatch(rf"({_CSS_NUM_RE})(%?)", tok)
            if not ma:
                return None
            v = float(ma.group(1))
            if ma.group(2) == "%":
                v /= 100.0
            return max(0.0, min(1.0, v))

        def _parse_chan(tok: str) -> tuple[int, bool] | None:
            mc = re.fullmatch(rf"({_CSS_NUM_RE})(%?)", tok)
            if not mc:
                return None
            v = float(mc.group(1))
            is_pct = mc.group(2) == "%"
            if is_pct:
                v = v * 255.0 / 100.0
            return max(0, min(255, int(round(v)))), is_pct

        if "," in inner:
            if "/" in inner:
                return None
            parts = [p.strip() for p in inner.split(",")]
            if len(parts) not in (3, 4) or any(not p for p in parts):
                return None
            chans = [_parse_chan(parts[i]) for i in range(3)]
            if any(c is None for c in chans):
                return None
            # Legacy comma syntax forbids mixing numbers and percentages
            pct_flags = {c[1] for c in chans if c is not None}
            if len(pct_flags) != 1:
                return None
            alpha = 1.0
            if len(parts) == 4:
                a_val = _parse_alpha(parts[3])
                if a_val is None:
                    return None
                alpha = a_val
            return (chans[0][0], chans[1][0], chans[2][0], alpha)  # type: ignore[index]
        # Modern space-separated syntax: rgb(r g b) or rgb(r g b / a)
        alpha = 1.0
        if "/" in inner:
            halves = inner.split("/")
            if len(halves) != 2:
                return None
            rgb_str, a_str = halves[0].strip(), halves[1].strip()
            a_val = _parse_alpha(a_str)
            if a_val is None:
                return None
            alpha = a_val
        else:
            rgb_str = inner
        parts = rgb_str.split()
        if len(parts) != 3:
            return None
        chans = [_parse_chan(p) for p in parts]
        if any(c is None for c in chans):
            return None
        return (chans[0][0], chans[1][0], chans[2][0], alpha)  # type: ignore[index]

    def _svg_points_close(va: str, vb: str) -> bool:
        na, nb = _parse_svg_num_list(va), _parse_svg_num_list(vb)
        if na is None or nb is None or (len(na) % 2) != 0 or len(na) != len(nb):
            return False
        return all(numbers_close(u, v, rel=1e-4, abs_tol=1e-5) for u, v in zip(na, nb))

    def _svg_viewbox_close(va: str, vb: str) -> bool:
        na, nb = _parse_svg_num_list(va), _parse_svg_num_list(vb)
        if na is None or nb is None or len(na) != 4 or len(nb) != 4:
            return False
        return all(numbers_close(u, v, rel=1e-4, abs_tol=1e-5) for u, v in zip(na, nb))

    def _canonicalize_svg_path(cmds: list[tuple[str, list[float]]]) -> list[tuple[str, list[float]]]:
        """Convert SVG path commands into canonical absolute segments (M, L, C, Q, A, Z)."""
        out: list[tuple[str, list[float]]] = []
        cx = cy = 0.0
        sx = sy = 0.0
        last_cmd = ""
        last_ctrl: tuple[float, float] | None = None
        for idx, (cmd, args) in enumerate(cmds):
            if cmd == "M":
                cx, cy = args[0], args[1]
                sx, sy = cx, cy
                out.append(("M", [cx, cy]))
                last_ctrl = None
            elif cmd == "m":
                if idx == 0:
                    cx, cy = args[0], args[1]
                else:
                    cx += args[0]
                    cy += args[1]
                sx, sy = cx, cy
                out.append(("M", [cx, cy]))
                last_ctrl = None
            elif cmd == "L":
                cx, cy = args[0], args[1]
                out.append(("L", [cx, cy]))
                last_ctrl = None
            elif cmd == "l":
                cx += args[0]
                cy += args[1]
                out.append(("L", [cx, cy]))
                last_ctrl = None
            elif cmd == "H":
                cx = args[0]
                out.append(("L", [cx, cy]))
                last_ctrl = None
            elif cmd == "h":
                cx += args[0]
                out.append(("L", [cx, cy]))
                last_ctrl = None
            elif cmd == "V":
                cy = args[0]
                out.append(("L", [cx, cy]))
                last_ctrl = None
            elif cmd == "v":
                cy += args[0]
                out.append(("L", [cx, cy]))
                last_ctrl = None
            elif cmd == "C":
                x1, y1, x2, y2, x, y = args
                out.append(("C", [x1, y1, x2, y2, x, y]))
                last_ctrl = (x2, y2)
                cx, cy = x, y
            elif cmd == "c":
                x1, y1, x2, y2, x, y = cx + args[0], cy + args[1], cx + args[2], cy + args[3], cx + args[4], cy + args[5]
                out.append(("C", [x1, y1, x2, y2, x, y]))
                last_ctrl = (x2, y2)
                cx, cy = x, y
            elif cmd in ("S", "s"):
                if last_cmd in ("C", "c", "S", "s") and last_ctrl is not None:
                    x1, y1 = 2.0 * cx - last_ctrl[0], 2.0 * cy - last_ctrl[1]
                else:
                    x1, y1 = cx, cy
                if cmd == "S":
                    x2, y2, x, y = args
                else:
                    x2, y2, x, y = cx + args[0], cy + args[1], cx + args[2], cy + args[3]
                out.append(("C", [x1, y1, x2, y2, x, y]))
                last_ctrl = (x2, y2)
                cx, cy = x, y
            elif cmd == "Q":
                x1, y1, x, y = args
                out.append(("Q", [x1, y1, x, y]))
                last_ctrl = (x1, y1)
                cx, cy = x, y
            elif cmd == "q":
                x1, y1, x, y = cx + args[0], cy + args[1], cx + args[2], cy + args[3]
                out.append(("Q", [x1, y1, x, y]))
                last_ctrl = (x1, y1)
                cx, cy = x, y
            elif cmd in ("T", "t"):
                if last_cmd in ("Q", "q", "T", "t") and last_ctrl is not None:
                    x1, y1 = 2.0 * cx - last_ctrl[0], 2.0 * cy - last_ctrl[1]
                else:
                    x1, y1 = cx, cy
                if cmd == "T":
                    x, y = args
                else:
                    x, y = cx + args[0], cy + args[1]
                out.append(("Q", [x1, y1, x, y]))
                last_ctrl = (x1, y1)
                cx, cy = x, y
            elif cmd == "A":
                rx, ry, rot, large, sweep, x, y = args
                out.append(("A", [rx, ry, rot, large, sweep, x, y]))
                cx, cy = x, y
                last_ctrl = None
            elif cmd == "a":
                rx, ry, rot, large, sweep, dx, dy = args
                cx += dx
                cy += dy
                out.append(("A", [rx, ry, rot, large, sweep, cx, cy]))
                last_ctrl = None
            elif cmd in ("Z", "z"):
                out.append(("Z", []))
                cx, cy = sx, sy
                last_ctrl = None
            last_cmd = cmd
        return out

    def _svg_path_close(va: str, vb: str) -> bool:
        pa_raw, pb_raw = _parse_svg_path(va), _parse_svg_path(vb)
        if pa_raw is None or pb_raw is None:
            return False
        pa, pb = _canonicalize_svg_path(pa_raw), _canonicalize_svg_path(pb_raw)
        if len(pa) != len(pb):
            return False
        for (ca, aa), (cb, ab) in zip(pa, pb):
            if ca != cb or len(aa) != len(ab):
                return False
            if not all(numbers_close(u, v, rel=1e-4, abs_tol=1e-5) for u, v in zip(aa, ab)):
                return False
        return True

    _SVG_LEN_ATTRS = frozenset({"width", "height", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "stroke-width"})
    _SVG_PX_RE = re.compile(r"^\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)\s*(?:px)?\s*$", re.IGNORECASE)

    def _val_close(va: str, vb: str, attr_name: str = "") -> bool:
        local = attr_name.rsplit("}", 1)[-1]
        if local == "points":
            return _svg_points_close(va, vb)
        if local == "d":
            return _svg_path_close(va, vb)
        if local == "viewBox":
            return _svg_viewbox_close(va, vb)
        if local in _SVG_LEN_ATTRS:
            ma, mb = _SVG_PX_RE.match(va), _SVG_PX_RE.match(vb)
            if ma and mb:
                return numbers_close(float(ma.group(1)), float(mb.group(1)), rel=1e-4, abs_tol=1e-5)
        if local in ("fill", "stroke", "stop-color", "color"):
            if va.strip().lower() == vb.strip().lower():
                return True
            ca, cb = _parse_svg_color(va), _parse_svg_color(vb)
            if ca is not None and cb is not None:
                return ca[:3] == cb[:3] and abs(ca[3] - cb[3]) <= 1e-3
            return False
        if va == vb:
            return True
        ok, _ = _text_numeric_close(va.strip(), vb.strip(), rel=1e-4, abs_tol=1e-5)
        return ok

    def _elem_close(ea: ET.Element, eb: ET.Element) -> tuple[bool, str]:
        if ea.tag != eb.tag:
            return False, f"svg-tag({ea.tag} vs {eb.tag})"
        if set(ea.attrib.keys()) != set(eb.attrib.keys()):
            return False, f"svg-attrs({sorted(ea.attrib)} vs {sorted(eb.attrib)})"
        for k in sorted(ea.attrib.keys()):
            if not _val_close(ea.attrib[k], eb.attrib[k], k):
                return False, f"svg-attr({k}: {ea.attrib[k][:40]!r} vs {eb.attrib[k][:40]!r})"
        ta = (ea.text or "").strip()
        tb = (eb.text or "").strip()
        if ta != tb and not _val_close(ta, tb):
            return False, f"svg-text({ta[:40]!r} vs {tb[:40]!r})"
        ca, cb = list(ea), list(eb)
        if len(ca) != len(cb):
            return False, f"svg-children({len(ca)} vs {len(cb)})"
        for x, y in zip(ca, cb):
            ok, why = _elem_close(x, y)
            if not ok:
                return False, why
        return True, "svg-close"

    return _elem_close(ra, rb)


def _canonicalize_gltf_defaults(doc: dict) -> dict:
    """Strip schema-defined glTF 2.0 defaults at their specific object locations."""
    import copy

    out = copy.deepcopy(doc)

    def _is_vec(val: object, target: list[float]) -> bool:
        return (
            isinstance(val, list)
            and len(val) == len(target)
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and numbers_close(float(x), t, rel=1e-6, abs_tol=1e-6) for x, t in zip(val, target))
        )

    if isinstance(out.get("bufferViews"), list):
        for bv in out["bufferViews"]:
            if isinstance(bv, dict) and bv.get("byteOffset") == 0:
                bv.pop("byteOffset", None)
    if isinstance(out.get("accessors"), list):
        for acc in out["accessors"]:
            if isinstance(acc, dict):
                if acc.get("byteOffset") == 0:
                    acc.pop("byteOffset", None)
                if acc.get("normalized") is False:
                    acc.pop("normalized", None)
    if isinstance(out.get("meshes"), list):
        for mesh in out["meshes"]:
            if isinstance(mesh, dict) and isinstance(mesh.get("primitives"), list):
                for prim in mesh["primitives"]:
                    if isinstance(prim, dict) and prim.get("mode") == 4:
                        prim.pop("mode", None)
    if isinstance(out.get("materials"), list):
        for mat in out["materials"]:
            if not isinstance(mat, dict):
                continue
            if mat.get("alphaMode") == "OPAQUE":
                mat.pop("alphaMode", None)
            if mat.get("alphaMode") is None and isinstance(mat.get("alphaCutoff"), (int, float)) and numbers_close(float(mat["alphaCutoff"]), 0.5):
                mat.pop("alphaCutoff", None)
            if mat.get("doubleSided") is False:
                mat.pop("doubleSided", None)
            if _is_vec(mat.get("emissiveFactor"), [0.0, 0.0, 0.0]):
                mat.pop("emissiveFactor", None)
            pbr = mat.get("pbrMetallicRoughness")
            if isinstance(pbr, dict):
                if _is_vec(pbr.get("baseColorFactor"), [1.0, 1.0, 1.0, 1.0]):
                    pbr.pop("baseColorFactor", None)
                if isinstance(pbr.get("metallicFactor"), (int, float)) and numbers_close(float(pbr["metallicFactor"]), 1.0):
                    pbr.pop("metallicFactor", None)
                if isinstance(pbr.get("roughnessFactor"), (int, float)) and numbers_close(float(pbr["roughnessFactor"]), 1.0):
                    pbr.pop("roughnessFactor", None)
                for tk in ("baseColorTexture", "metallicRoughnessTexture"):
                    ti = pbr.get(tk)
                    if isinstance(ti, dict) and ti.get("texCoord") == 0:
                        ti.pop("texCoord", None)
            for tk in ("normalTexture", "occlusionTexture", "emissiveTexture"):
                ti = mat.get(tk)
                if isinstance(ti, dict):
                    if ti.get("texCoord") == 0:
                        ti.pop("texCoord", None)
                    if tk == "normalTexture" and isinstance(ti.get("scale"), (int, float)) and numbers_close(float(ti["scale"]), 1.0):
                        ti.pop("scale", None)
                    if tk == "occlusionTexture" and isinstance(ti.get("strength"), (int, float)) and numbers_close(float(ti["strength"]), 1.0):
                        ti.pop("strength", None)
    if isinstance(out.get("nodes"), list):
        ident_mat = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        for nd in out["nodes"]:
            if not isinstance(nd, dict):
                continue
            if _is_vec(nd.get("translation"), [0.0, 0.0, 0.0]):
                nd.pop("translation", None)
            if _is_vec(nd.get("rotation"), [0.0, 0.0, 0.0, 1.0]):
                nd.pop("rotation", None)
            if _is_vec(nd.get("scale"), [1.0, 1.0, 1.0]):
                nd.pop("scale", None)
            if _is_vec(nd.get("matrix"), ident_mat):
                nd.pop("matrix", None)
    if isinstance(out.get("samplers"), list):
        for smp in out["samplers"]:
            if isinstance(smp, dict):
                if smp.get("wrapS") == 10497:
                    smp.pop("wrapS", None)
                if smp.get("wrapT") == 10497:
                    smp.pop("wrapT", None)
    if isinstance(out.get("animations"), list):
        for anim in out["animations"]:
            if isinstance(anim, dict) and isinstance(anim.get("samplers"), list):
                for smp in anim["samplers"]:
                    if isinstance(smp, dict) and smp.get("interpolation") == "LINEAR":
                        smp.pop("interpolation", None)
    return out


def _normalize_gltf_json(doc: object) -> dict:
    if not isinstance(doc, dict):
        raise ValueError(f"gltf JSON root must be an object, got {type(doc).__name__}")
    out = _canonicalize_gltf_defaults(doc)
    if isinstance(out.get("asset"), dict):
        asset = dict(out["asset"])
        asset.pop("generator", None)
        asset.pop("copyright", None)
        out["asset"] = asset
    return out


_GLTF_TYPE_COMPS = {
    "SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16,
}
_GLTF_COMP_FMT: dict[int, tuple[str, int, bool]] = {
    5120: ("b", 1, False),
    5121: ("B", 1, False),
    5122: ("h", 2, False),
    5123: ("H", 2, False),
    5125: ("I", 4, False),
    5126: ("f", 4, True),
}


def _normalize_gltf_rel_uri(uri: str) -> str | None:
    """Validate and normalize a relative external glTF buffer URI (e.g. `./a.bin` -> `a.bin`)."""
    from pathlib import PurePosixPath
    from urllib.parse import unquote

    if not isinstance(uri, str) or not uri or len(uri) > 255 or "\x00" in uri:
        return None
    decoded = unquote(uri)
    if not decoded or len(decoded) > 255 or "\x00" in decoded or decoded.startswith(("/", "\\")) or "\\" in decoded:
        return None
    p = PurePosixPath(decoded)
    if p.is_absolute() or ".." in p.parts:
        return None
    norm = p.as_posix()
    if not norm or norm == "." or norm.startswith("/"):
        return None
    return norm


def _strip_gltf_packing(doc: dict) -> dict:
    """Remove physical buffer-packing layout details while preserving logical schema, bindings, and metadata."""
    out = dict(doc)
    out.pop("bufferViews", None)
    if isinstance(out.get("buffers"), list):
        norm_bufs = []
        for b in out["buffers"]:
            if isinstance(b, dict):
                nb = dict(b)
                nb.pop("byteLength", None)
                u = nb.get("uri")
                if isinstance(u, str):
                    if u.startswith("data:"):
                        nb["uri"] = "<embedded>"
                    else:
                        nu = _normalize_gltf_rel_uri(u)
                        if nu is not None:
                            nb["uri"] = nu
                norm_bufs.append(nb)
            else:
                norm_bufs.append(b)
        out["buffers"] = norm_bufs
    # Collect accessors used exclusively as mesh primitive indices (unsigned scalar index widths 5121/5123/5125 are interchangeable)
    idx_accs: set[int] = set()
    non_idx_accs: set[int] = set()
    for mesh in out.get("meshes") or []:
        if not isinstance(mesh, dict):
            continue
        for prim in mesh.get("primitives") or []:
            if not isinstance(prim, dict):
                continue
            ii = prim.get("indices")
            if type(ii) is int:
                idx_accs.add(ii)
            attrs = prim.get("attributes")
            if isinstance(attrs, dict):
                for v in attrs.values():
                    if type(v) is int:
                        non_idx_accs.add(v)
            for tgt in prim.get("targets") or []:
                if isinstance(tgt, dict):
                    for v in tgt.values():
                        if type(v) is int:
                            non_idx_accs.add(v)
    for skin in out.get("skins") or []:
        if isinstance(skin, dict) and type(skin.get("inverseBindMatrices")) is int:
            non_idx_accs.add(skin["inverseBindMatrices"])
    for anim in out.get("animations") or []:
        if not isinstance(anim, dict):
            continue
        for smp in anim.get("samplers") or []:
            if isinstance(smp, dict):
                for k in ("input", "output"):
                    if type(smp.get(k)) is int:
                        non_idx_accs.add(smp[k])
    pure_idx_accs = idx_accs - non_idx_accs

    if isinstance(out.get("accessors"), list):
        norm_accs = []
        for acc_i, acc in enumerate(out["accessors"]):
            if isinstance(acc, dict):
                na = dict(acc)
                na.pop("bufferView", None)
                na.pop("byteOffset", None)
                if acc_i in pure_idx_accs and na.get("type") == "SCALAR" and na.get("componentType") in {5121, 5123, 5125}:
                    na["componentType"] = "<UINT_INDEX>"
                if isinstance(na.get("sparse"), dict):
                    sp = dict(na["sparse"])
                    if isinstance(sp.get("indices"), dict):
                        si = dict(sp["indices"])
                        si.pop("bufferView", None)
                        si.pop("byteOffset", None)
                        sp["indices"] = si
                    if isinstance(sp.get("values"), dict):
                        sv = dict(sp["values"])
                        sv.pop("bufferView", None)
                        sv.pop("byteOffset", None)
                        sp["values"] = sv
                    na["sparse"] = sp
                norm_accs.append(na)
            else:
                norm_accs.append(acc)
        out["accessors"] = norm_accs
    if isinstance(out.get("images"), list):
        norm_imgs = []
        for im in out["images"]:
            if isinstance(im, dict):
                ni = dict(im)
                ni.pop("bufferView", None)
                norm_imgs.append(ni)
            else:
                norm_imgs.append(im)
        out["images"] = norm_imgs
    return out


def _strict_nonneg_int(obj: dict, key: str, default: int | None = None) -> int | None:
    """Return a validated non-negative int (rejecting bool, None, float, str) or default if key is absent."""
    if key not in obj:
        return default
    val = obj[key]
    if type(val) is not int or val < 0:
        return None
    return val


def _canonicalize_gltf_accessors(doc: dict) -> tuple[dict, list[int]]:
    """Assign deterministic canonical accessor IDs by semantic first-encounter order across the glTF graph."""
    import copy

    out = copy.deepcopy(doc)
    accs = out.get("accessors")
    if not isinstance(accs, list) or not accs:
        return out, []

    old_to_new: dict[int, int] = {}
    new_to_old: list[int] = []

    def _remap(val: object) -> object:
        if type(val) is int and 0 <= val < len(accs):
            if val not in old_to_new:
                old_to_new[val] = len(new_to_old)
                new_to_old.append(val)
            return old_to_new[val]
        return val

    for mesh in out.get("meshes") or []:
        if not isinstance(mesh, dict):
            continue
        for prim in mesh.get("primitives") or []:
            if not isinstance(prim, dict):
                continue
            attrs = prim.get("attributes")
            if isinstance(attrs, dict):
                for k in sorted(attrs.keys()):
                    attrs[k] = _remap(attrs[k])
            if "indices" in prim:
                prim["indices"] = _remap(prim["indices"])
            for tgt in prim.get("targets") or []:
                if isinstance(tgt, dict):
                    for k in sorted(tgt.keys()):
                        tgt[k] = _remap(tgt[k])
    for skin in out.get("skins") or []:
        if isinstance(skin, dict) and "inverseBindMatrices" in skin:
            skin["inverseBindMatrices"] = _remap(skin["inverseBindMatrices"])
    for anim in out.get("animations") or []:
        if not isinstance(anim, dict):
            continue
        for smp in anim.get("samplers") or []:
            if isinstance(smp, dict):
                if "input" in smp:
                    smp["input"] = _remap(smp["input"])
                if "output" in smp:
                    smp["output"] = _remap(smp["output"])
    for idx in range(len(accs)):
        if idx not in old_to_new:
            old_to_new[idx] = len(new_to_old)
            new_to_old.append(idx)
    out["accessors"] = [accs[old_i] for old_i in new_to_old]
    return out, new_to_old


def _validate_gltf_buffer_views(
    doc: dict,
    buffers: list[bytes],
    *,
    is_glb: bool = False,
) -> tuple[bool, str, list[int]]:
    """Validate declared buffer byteLengths, required bufferView.buffer refs, target consistency, and alignment."""
    bufs_spec = doc.get("buffers")
    declared_lens: list[int] = []
    if bufs_spec is not None:
        if not isinstance(bufs_spec, list) or len(bufs_spec) != len(buffers):
            return False, "gltf-buffers-count-mismatch", []
        for idx, b_entry in enumerate(bufs_spec):
            if not isinstance(b_entry, dict):
                return False, f"gltf-buffer-invalid({idx})", []
            decl = _strict_nonneg_int(b_entry, "byteLength", default=None)
            if decl is None or decl <= 0:
                return False, f"gltf-buffer-bytelength-invalid({idx})", []
            actual = len(buffers[idx])
            if decl > actual:
                return False, f"gltf-buffer-bytelength-overflow({idx}:{decl}>{actual})", []
            # GLB BIN chunk may only have up to 3 bytes of 4-byte alignment padding; external buffers may be larger/aligned
            pad = actual - decl
            if is_glb and pad > 3:
                return False, f"gltf-buffer-bytelength-underdeclared({idx}:{decl}<{actual})", []
            declared_lens.append(decl)
    else:
        if doc.get("bufferViews"):
            return False, "gltf-buffers-missing", []
        declared_lens = [len(b) for b in buffers]

    bvs = doc.get("bufferViews")
    if bvs is None:
        return True, "", declared_lens
    if not isinstance(bvs, list):
        return False, "gltf-bufferviews-invalid", []
    for idx, bv in enumerate(bvs):
        if not isinstance(bv, dict):
            return False, f"gltf-bv-invalid({idx})", []
        # Per glTF 2.0 spec, bufferView.buffer is REQUIRED (must not default to 0)
        b_idx = _strict_nonneg_int(bv, "buffer", default=None)
        b_off = _strict_nonneg_int(bv, "byteOffset", default=0)
        b_len = _strict_nonneg_int(bv, "byteLength", default=None)
        if b_idx is None or not (0 <= b_idx < len(declared_lens)):
            return False, f"gltf-bv-buffer({idx})", []
        if b_off is None or b_len is None or b_len <= 0:
            return False, f"gltf-bv-bounds({idx})", []
        if "byteStride" in bv:
            stride = _strict_nonneg_int(bv, "byteStride", default=None)
            if stride is None or stride < 4 or stride > 252 or (stride % 4) != 0:
                return False, f"gltf-bv-stride({idx})", []
        if "target" in bv:
            tgt = bv["target"]
            if type(tgt) is not int or tgt not in (34962, 34963):
                return False, f"gltf-bv-target({idx})", []
        if b_off + b_len > declared_lens[b_idx]:
            return False, f"gltf-bv-overflow({idx})", []

    # Validate accessor target consistency (ARRAY_BUFFER=34962 vs ELEMENT_ARRAY_BUFFER=34963)
    accs = doc.get("accessors") or []
    if isinstance(accs, list):
        vertex_accs: set[int] = set()
        index_accs: set[int] = set()
        for mesh in doc.get("meshes") or []:
            if not isinstance(mesh, dict):
                continue
            for prim in mesh.get("primitives") or []:
                if not isinstance(prim, dict):
                    continue
                attrs = prim.get("attributes")
                if isinstance(attrs, dict):
                    for v in attrs.values():
                        if type(v) is int:
                            vertex_accs.add(v)
                if type(prim.get("indices")) is int:
                    index_accs.add(prim["indices"])
                for tgt in prim.get("targets") or []:
                    if isinstance(tgt, dict):
                        for v in tgt.values():
                            if type(v) is int:
                                vertex_accs.add(v)
        for acc_i in vertex_accs:
            if not (0 <= acc_i < len(accs)) or not isinstance(accs[acc_i], dict):
                return False, f"gltf-vertex-acc-range({acc_i})", []
            bvi = _strict_nonneg_int(accs[acc_i], "bufferView", default=None)
            if bvi is not None and 0 <= bvi < len(bvs):
                if bvs[bvi].get("target") == 34963:
                    return False, f"gltf-vertex-acc-wrong-target({acc_i})", []
        for acc_i in index_accs:
            if not (0 <= acc_i < len(accs)) or not isinstance(accs[acc_i], dict):
                return False, f"gltf-index-acc-range({acc_i})", []
            bvi = _strict_nonneg_int(accs[acc_i], "bufferView", default=None)
            if bvi is not None and 0 <= bvi < len(bvs):
                if bvs[bvi].get("target") == 34962:
                    return False, f"gltf-index-acc-wrong-target({acc_i})", []
    return True, "", declared_lens


def _read_gltf_accessor_values(
    doc: dict,
    buffers: list[bytes],
    acc: dict,
    declared_lens: list[int],
) -> tuple[list[tuple] | None, bool, str]:
    if not isinstance(acc, dict):
        return None, False, "gltf-acc-not-dict"
    ctype = acc.get("componentType")
    if type(ctype) is not int or ctype not in _GLTF_COMP_FMT:
        return None, False, f"gltf-acc-ctype({ctype})"
    fmt_char, comp_sz, is_flt = _GLTF_COMP_FMT[ctype]
    n_comps = _GLTF_TYPE_COMPS.get(str(acc.get("type", "")))
    count = _strict_nonneg_int(acc, "count", default=None)
    if not n_comps or count is None:
        return None, False, "gltf-acc-invalid"
    bvs = doc.get("bufferViews") or []
    elem_bytes = n_comps * comp_sz
    if "bufferView" in acc:
        bv_idx = _strict_nonneg_int(acc, "bufferView", default=None)
        if bv_idx is None or not (0 <= bv_idx < len(bvs)):
            return None, False, "gltf-acc-bv-range"
    else:
        bv_idx = None
    if bv_idx is None:
        if "byteOffset" in acc:
            if _strict_nonneg_int(acc, "byteOffset", default=None) is None:
                return None, False, "gltf-acc-offset-invalid"
        vals: list[tuple] = [tuple(0.0 if is_flt else 0 for _ in range(n_comps)) for _ in range(count)]
    else:
        bv = bvs[bv_idx]
        b_idx = _strict_nonneg_int(bv, "buffer", default=None)
        if b_idx is None or not (0 <= b_idx < len(buffers)):
            return None, False, "gltf-acc-buf-range"
        raw = buffers[b_idx]
        decl_len = declared_lens[b_idx] if b_idx < len(declared_lens) else len(raw)
        bv_off = _strict_nonneg_int(bv, "byteOffset", default=0)
        bv_len = _strict_nonneg_int(bv, "byteLength", default=None)
        acc_off = _strict_nonneg_int(acc, "byteOffset", default=0)
        stride = _strict_nonneg_int(bv, "byteStride", default=elem_bytes)
        if bv_off is None or bv_len is None or acc_off is None or stride is None:
            return None, False, "gltf-acc-offset-invalid"
        if stride < elem_bytes or bv_off + bv_len > decl_len or bv_off + bv_len > len(raw):
            return None, False, "gltf-acc-bv-bounds"
        base = bv_off + acc_off
        # Per glTF 2.0 spec, accessor offsets and effective start offset must be aligned to component byte size
        if (acc_off % comp_sz) != 0 or (base % comp_sz) != 0:
            return None, False, "gltf-acc-misaligned"
        vals = []
        unpack_fmt = f"<{n_comps}{fmt_char}"
        for i in range(count):
            off = base + i * stride
            if off + elem_bytes > bv_off + bv_len or off + elem_bytes > len(raw):
                return None, False, "gltf-acc-overflow"
            vals.append(struct.unpack_from(unpack_fmt, raw, off))
    if "sparse" in acc:
        sparse = acc.get("sparse")
        if not isinstance(sparse, dict):
            return None, False, "gltf-sparse-invalid"
        s_cnt = _strict_nonneg_int(sparse, "count", default=None)
        s_ind = sparse.get("indices")
        s_val = sparse.get("values")
        if s_cnt is None or not isinstance(s_ind, dict) or not isinstance(s_val, dict):
            return None, False, "gltf-sparse-invalid"
        i_ctype = s_ind.get("componentType")
        if type(i_ctype) is not int or i_ctype not in (5121, 5123, 5125):
            return None, False, "gltf-sparse-ind-ctype"
        ic_char, ic_sz, _ = _GLTF_COMP_FMT[i_ctype]
        ibv_i = _strict_nonneg_int(s_ind, "bufferView", default=None)
        vbv_i = _strict_nonneg_int(s_val, "bufferView", default=None)
        if ibv_i is None or vbv_i is None or not (0 <= ibv_i < len(bvs)) or not (0 <= vbv_i < len(bvs)):
            return None, False, "gltf-sparse-bv"
        ibv, vbv = bvs[ibv_i], bvs[vbv_i]
        ib_idx = _strict_nonneg_int(ibv, "buffer", default=0)
        vb_idx = _strict_nonneg_int(vbv, "buffer", default=0)
        ibv_off = _strict_nonneg_int(ibv, "byteOffset", default=0)
        ibv_len = _strict_nonneg_int(ibv, "byteLength", default=None)
        vbv_off = _strict_nonneg_int(vbv, "byteOffset", default=0)
        vbv_len = _strict_nonneg_int(vbv, "byteLength", default=None)
        si_off = _strict_nonneg_int(s_ind, "byteOffset", default=0)
        sv_off = _strict_nonneg_int(s_val, "byteOffset", default=0)
        if None in (ib_idx, vb_idx, ibv_off, ibv_len, vbv_off, vbv_len, si_off, sv_off):
            return None, False, "gltf-sparse-offset-invalid"
        assert ib_idx is not None and vb_idx is not None and ibv_off is not None and ibv_len is not None
        assert vbv_off is not None and vbv_len is not None and si_off is not None and sv_off is not None
        iraw = buffers[ib_idx]
        vraw = buffers[vb_idx]
        ibase = ibv_off + si_off
        vbase = vbv_off + sv_off
        for k in range(s_cnt):
            ioff = ibase + k * ic_sz
            voff = vbase + k * elem_bytes
            if ioff + ic_sz > ibv_off + ibv_len or voff + elem_bytes > vbv_off + vbv_len:
                return None, False, "gltf-sparse-overflow"
            target_idx = struct.unpack_from(f"<{ic_char}", iraw, ioff)[0]
            if not (0 <= target_idx < len(vals)):
                return None, False, "gltf-sparse-target"
            vals[target_idx] = struct.unpack_from(f"<{n_comps}{fmt_char}", vraw, voff)
    return vals, is_flt, ""


def _compare_gltf_logical_data(
    ja: dict,
    bufs_a: list[bytes],
    jb: dict,
    bufs_b: list[bytes],
    *,
    only_buffer_a: int | None = None,
    only_buffer_b: int | None = None,
    is_glb: bool = False,
) -> tuple[bool, str]:
    """Compare logical accessor values and bufferView-backed images resolved via each side's own descriptor."""
    ok_a, err_a, decl_a = _validate_gltf_buffer_views(ja, bufs_a, is_glb=is_glb)
    if not ok_a:
        return False, f"gold-{err_a}"
    ok_b, err_b, decl_b = _validate_gltf_buffer_views(jb, bufs_b, is_glb=is_glb)
    if not ok_b:
        return False, f"cand-{err_b}"
    accs_a = ja.get("accessors") or []
    accs_b = jb.get("accessors") or []
    imgs_a = ja.get("images") or []
    imgs_b = jb.get("images") or []
    if not isinstance(accs_a, list) or not isinstance(accs_b, list) or not isinstance(imgs_a, list) or not isinstance(imgs_b, list):
        return False, "gltf-top-list-invalid"
    if not accs_a and not accs_b and not imgs_a and not imgs_b:
        if bufs_a != bufs_b:
            return False, "gltf-bin-raw-diff"
        return True, "gltf-bin-exact"
    if len(accs_a) != len(accs_b):
        return False, f"gltf-accessors-count({len(accs_a)} vs {len(accs_b)})"
    bvs_a = ja.get("bufferViews") or []
    bvs_b = jb.get("bufferViews") or []
    _, order_a = _canonicalize_gltf_accessors(ja)
    _, order_b = _canonicalize_gltf_accessors(jb)
    for canon_idx, (oa, ob) in enumerate(zip(order_a, order_b)):
        aa, ab = accs_a[oa], accs_b[ob]
        if only_buffer_a is not None or only_buffer_b is not None:
            bva_i = _strict_nonneg_int(aa, "bufferView", default=None) if isinstance(aa, dict) else None
            bvb_i = _strict_nonneg_int(ab, "bufferView", default=None) if isinstance(ab, dict) else None
            ba_match = bva_i is not None and 0 <= bva_i < len(bvs_a) and _strict_nonneg_int(bvs_a[bva_i], "buffer", default=None) == only_buffer_a
            bb_match = bvb_i is not None and 0 <= bvb_i < len(bvs_b) and _strict_nonneg_int(bvs_b[bvb_i], "buffer", default=None) == only_buffer_b
            if not ba_match and not bb_match:
                continue
            if ba_match != bb_match:
                return False, f"gltf-acc-buffer-mismatch({canon_idx})"
        va, is_flt_a, ea = _read_gltf_accessor_values(ja, bufs_a, aa, decl_a)
        vb, is_flt_b, eb = _read_gltf_accessor_values(jb, bufs_b, ab, decl_b)
        if va is None or vb is None:
            return False, ea or eb
        if is_flt_a != is_flt_b or len(va) != len(vb):
            return False, f"gltf-acc-shape({canon_idx})"
        if is_flt_a:
            for k, (xa, xb) in enumerate(zip(va, vb)):
                if not all(numbers_close(float(u), float(v), rel=1e-4, abs_tol=1e-5) for u, v in zip(xa, xb)):
                    return False, f"gltf-acc-float-diff(acc={canon_idx},i={k})"
        elif va != vb:
            return False, f"gltf-acc-int-diff(acc={canon_idx})"
    if len(imgs_a) != len(imgs_b):
        return False, f"gltf-images-count({len(imgs_a)} vs {len(imgs_b)})"
    for idx, (ia, ib) in enumerate(zip(imgs_a, imgs_b)):
        if not isinstance(ia, dict) or not isinstance(ib, dict):
            return False, f"gltf-image-invalid({idx})"
        has_bva = "bufferView" in ia
        has_bvb = "bufferView" in ib
        if has_bva != has_bvb:
            return False, f"gltf-image-bv-mismatch({idx})"
        if has_bva:
            bva_i = _strict_nonneg_int(ia, "bufferView", default=None)
            bvb_i = _strict_nonneg_int(ib, "bufferView", default=None)
            if bva_i is None or bvb_i is None or not (0 <= bva_i < len(bvs_a)) or not (0 <= bvb_i < len(bvs_b)):
                return False, f"gltf-image-bv-range({idx})"
            bva, bvb = bvs_a[bva_i], bvs_b[bvb_i]
            ba_idx = _strict_nonneg_int(bva, "buffer", default=0)
            bb_idx = _strict_nonneg_int(bvb, "buffer", default=0)
            if ba_idx is None or bb_idx is None:
                return False, f"gltf-image-buf({idx})"
            if only_buffer_a is not None and ba_idx != only_buffer_a and bb_idx != only_buffer_b:
                continue
            off_a = _strict_nonneg_int(bva, "byteOffset", default=0) or 0
            len_a = _strict_nonneg_int(bva, "byteLength", default=0) or 0
            off_b = _strict_nonneg_int(bvb, "byteOffset", default=0) or 0
            len_b = _strict_nonneg_int(bvb, "byteLength", default=0) or 0
            pa_raw = bufs_a[ba_idx][off_a : off_a + len_a]
            pb_raw = bufs_b[bb_idx][off_b : off_b + len_b]
            if pa_raw != pb_raw:
                return False, f"gltf-image-bytes-diff({idx})"
    return True, "gltf-logical-close"


_MAX_GLTF_BUFFER_BYTES = 64 * 1024 * 1024


def _load_gltf_external_buffers(doc: dict, base_dir: Path) -> list[bytes] | None:
    """Safely load external or data-URI glTF buffers strictly contained within base_dir."""
    import base64
    import binascii
    import stat as _stat

    bufs_spec = doc.get("buffers")
    if bufs_spec is None:
        return []
    if not isinstance(bufs_spec, list):
        return None
    try:
        base_resolved = base_dir.resolve(strict=True)
    except OSError:
        return None
    out: list[bytes] = []
    for entry in bufs_spec:
        if not isinstance(entry, dict):
            return None
        uri = entry.get("uri")
        if not isinstance(uri, str) or not uri:
            return None
        if uri.startswith("data:"):
            if len(uri) > (_MAX_GLTF_BUFFER_BYTES * 2):
                return None
            comma = uri.find(",")
            if comma < 0:
                return None
            try:
                raw = base64.b64decode(uri[comma + 1 :], validate=True)
            except (ValueError, TypeError, binascii.Error):
                return None
            if len(raw) > _MAX_GLTF_BUFFER_BYTES:
                return None
            out.append(raw)
        else:
            norm_rel = _normalize_gltf_rel_uri(uri)
            if norm_rel is None:
                return None
            try:
                cand = base_dir / norm_rel
                if cand.is_symlink():
                    return None
                resolved = cand.resolve(strict=True)
                if not resolved.is_relative_to(base_resolved):
                    return None
                st = resolved.stat()
                if not _stat.S_ISREG(st.st_mode) or st.st_size > _MAX_GLTF_BUFFER_BYTES:
                    return None
                out.append(resolved.read_bytes())
            except OSError:
                return None
    return out


def _compare_gltf(pa: Path, pb: Path, *, strict_gold: bool = False) -> tuple[bool, str]:
    try:
        ja = _normalize_gltf_json(json.loads(pa.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        if strict_gold:
            raise GoldComparisonError(f"gold_A gltf parse error: {exc}") from exc
        return False, f"gltf-a-error:{exc}"
    try:
        jb = _normalize_gltf_json(json.loads(pb.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        if strict_gold:
            raise GoldComparisonError(f"gold_B gltf parse error: {exc}") from exc
        return False, f"gltf-b-error:{exc}"
    ca, _ = _canonicalize_gltf_accessors(ja)
    cb, _ = _canonicalize_gltf_accessors(jb)
    if not _json_close(_strip_gltf_packing(ca), _strip_gltf_packing(cb), rel=1e-4, abs_tol=1e-5):
        return False, "gltf-json-diff"
    bufs_a = _load_gltf_external_buffers(ja, pa.parent)
    bufs_b = _load_gltf_external_buffers(jb, pb.parent)
    if bufs_a is not None and bufs_b is not None:
        ok_d, why_d = _compare_gltf_logical_data(ja, bufs_a, jb, bufs_b)
        if not ok_d:
            return False, why_d
    elif (bufs_a is None) != (bufs_b is None):
        return False, "gltf-buffer-missing"
    return True, "gltf-json-close"


def _parse_glb(raw: bytes) -> tuple[dict, bytes] | None:
    if len(raw) < 20 or raw[:4] != b"glTF" or (len(raw) % 4) != 0:
        return None
    version, total_len = struct.unpack_from("<II", raw, 4)
    if version != 2 or total_len != len(raw):
        return None
    pos = 12
    json_chunk: dict | None = None
    bin_chunk: bytes | None = None
    chunk_idx = 0
    while pos < len(raw):
        if pos + 8 > len(raw):
            return None
        clen, ctype = struct.unpack_from("<I4s", raw, pos)
        pos += 8
        if (clen % 4) != 0 or pos + clen > len(raw):
            return None
        payload = raw[pos : pos + clen]
        pos += clen
        if chunk_idx == 0:
            if ctype != b"JSON":
                return None
            # glTF 2.0 spec requires 0x20 space padding (not NUL) on JSON chunks
            json_chunk = _normalize_gltf_json(json.loads(payload.decode("utf-8")))
        elif ctype == b"JSON":
            return None  # duplicate JSON chunk
        elif ctype == b"BIN\x00":
            if chunk_idx != 1 or bin_chunk is not None:
                return None  # BIN must be chunk 1 and appear at most once
            bin_chunk = payload
        chunk_idx += 1
    if pos != len(raw) or json_chunk is None:
        return None
    return json_chunk, (bin_chunk if bin_chunk is not None else b"")


def _compare_glb(pa: Path, pb: Path, *, strict_gold: bool = False) -> tuple[bool, str]:
    try:
        ga = _parse_glb(pa.read_bytes())
    except (OSError, ValueError, struct.error) as exc:
        if strict_gold:
            raise GoldComparisonError(f"gold_A glb parse error: {exc}") from exc
        return False, f"glb-a-error:{exc}"
    if ga is None:
        if strict_gold:
            raise GoldComparisonError("gold_A invalid glb")
        return False, "glb-a-invalid"
    try:
        gb = _parse_glb(pb.read_bytes())
    except (OSError, ValueError, struct.error) as exc:
        if strict_gold:
            raise GoldComparisonError(f"gold_B glb parse error: {exc}") from exc
        return False, f"glb-b-error:{exc}"
    if gb is None:
        return False, "glb-b-invalid"
    ja, bina = ga
    jb, binb = gb
    ca, _ = _canonicalize_gltf_accessors(ja)
    cb, _ = _canonicalize_gltf_accessors(jb)
    if not _json_close(_strip_gltf_packing(ca), _strip_gltf_packing(cb), rel=1e-4, abs_tol=1e-5):
        return False, "glb-json-diff"
    ok_bin, why_bin = _compare_gltf_logical_data(ja, [bina], jb, [binb], is_glb=True)
    if not ok_bin:
        return False, why_bin
    return True, "glb-close"


_MTL_FLOAT_DIRECTIVES = frozenset({
    "Ka", "Kd", "Ks", "Ke", "Ns", "Ni", "d", "Tr", "Tf", "Pm", "Pr", "Ps", "Pc", "Pcr", "aniso", "anisor",
})
_MTL_INT_DIRECTIVES = frozenset({"illum"})


def _compare_mtl_text(ta: str, tb: str, rel: float = 1e-4, abs_tol: float = 1e-5) -> tuple[bool, str]:
    """Compare Wavefront MTL matching unique properties per material by key while preserving repeated order."""

    def _parse_mtl(text: str) -> tuple[list[tuple[str, dict[str, list[object]]]] | None, str]:
        blocks: list[tuple[str, dict[str, list[object]]]] = []
        cur_name = ""
        cur_props: dict[str, list[object]] = {}
        for lineno, raw in enumerate(text.splitlines(), 1):
            ln = raw.split("#", 1)[0].strip()
            if not ln:
                continue
            parts = ln.split()
            key = parts[0]
            if key == "newmtl":
                if cur_name or cur_props:
                    blocks.append((cur_name, cur_props))
                split_pair = re.split(r"[ \t]+", ln, maxsplit=1)
                cur_name = split_pair[1] if len(split_pair) > 1 else ""
                cur_props = {}
                continue
            if key in _MTL_FLOAT_DIRECTIVES:
                try:
                    val: object = [float(x) for x in parts[1:]]
                except ValueError:
                    return None, f"mtl-badfloat(L{lineno}: {ln[:60]!r})"
            elif key in _MTL_INT_DIRECTIVES:
                val = parts[1:]
            else:
                split_pair = re.split(r"[ \t]+", ln, maxsplit=1)
                val = split_pair[1] if len(split_pair) > 1 else ""
            cur_props.setdefault(key, []).append(val)
        if cur_name or cur_props:
            blocks.append((cur_name, cur_props))
        return blocks, ""

    ba, erra = _parse_mtl(ta)
    bb, errb = _parse_mtl(tb)
    if ba is None:
        return False, erra
    if bb is None:
        return False, errb
    if len(ba) != len(bb):
        return False, f"mtl-materials({len(ba)} vs {len(bb)})"
    for (na, pa), (nb, pb) in zip(ba, bb):
        if na != nb:
            return False, f"mtl-name-diff({na!r} vs {nb!r})"
        if pa.keys() != pb.keys():
            return False, f"mtl-keys-diff({na!r}: {sorted(pa.keys())} vs {sorted(pb.keys())})"
        for k in sorted(pa.keys()):
            va_list, vb_list = pa[k], pb[k]
            if len(va_list) != len(vb_list):
                return False, f"mtl-prop-count({na!r}.{k}: {len(va_list)} vs {len(vb_list)})"
            for idx, (va, vb) in enumerate(zip(va_list, vb_list)):
                if k in _MTL_FLOAT_DIRECTIVES:
                    assert isinstance(va, list) and isinstance(vb, list)
                    if len(va) != len(vb) or not all(numbers_close(u, v, rel=rel, abs_tol=abs_tol) for u, v in zip(va, vb)):
                        return False, f"mtl-float-diff({na!r}.{k}[{idx}]: {va} vs {vb})"
                elif va != vb:
                    return False, f"mtl-diff({na!r}.{k}[{idx}]: {va!r} vs {vb!r})"
    return True, "mtl-close"


def _run_as_helper(cmd: list[str], timeout: int = 90, home: Path | None = None) -> subprocess.CompletedProcess:
    """Run an external inspection helper in its own process group, capturing bytes safely and reaping descendants on timeout."""
    import signal

    who = {"user": HELPER_UID, "group": HELPER_UID, "extra_groups": []} if os.geteuid() == 0 else {}
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8", "OMP_NUM_THREADS": "1"}
    if home is not None:
        env["HOME"] = str(home)
        env["TMPDIR"] = str(home)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        env=env,
        start_new_session=True,
        **who,
    )
    max_bytes = 2 * 1024 * 1024
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            pass
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()
        return subprocess.CompletedProcess(cmd, 124, stdout="", stderr="helper timeout")
    return subprocess.CompletedProcess(
        cmd,
        rc,
        stdout=out_b[:max_bytes].decode("utf-8", errors="replace"),
        stderr=err_b[:max_bytes].decode("utf-8", errors="replace"),
    )


def _compare_images(pa: Path, pb: Path, is_cycles: bool, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Compare two images via ImageMagick in a private temp dir under HELPER_UID (format + dims + pixels)."""
    with tempfile.TemporaryDirectory(prefix="imgcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        ca, cb = tdir / f"a{pa.suffix}", tdir / f"b{pb.suffix}"
        shutil.copyfile(pa, ca)
        shutil.copyfile(pb, cb)
        if os.geteuid() == 0:
            os.chown(ca, HELPER_UID, HELPER_UID)
            os.chown(cb, HELPER_UID, HELPER_UID)

        id_a = _run_as_helper(["identify", "-format", "%m %w %h\n", str(ca)])
        id_b = _run_as_helper(["identify", "-format", "%m %w %h\n", str(cb)])
        if id_a.returncode != 0 or id_b.returncode != 0:
            if strict_gold:
                raise GoldComparisonError(f"identify failed on gold image {pa.name}")
            return False, "unreadable image"
        lines_a = [ln.strip() for ln in id_a.stdout.splitlines() if ln.strip()]
        lines_b = [ln.strip() for ln in id_b.stdout.splitlines() if ln.strip()]
        if len(lines_a) != 1:
            if strict_gold:
                raise GoldComparisonError(f"identify unexpected frame count ({len(lines_a)}) on gold image {pa.name}")
            return False, f"unexpected gold frame count {len(lines_a)}"
        if len(lines_b) != 1:
            return False, f"unexpected frame count {len(lines_b)} vs 1"
        parts_a = lines_a[0].split()
        parts_b = lines_b[0].split()
        if len(parts_a) != 3 or len(parts_b) != 3:
            if strict_gold:
                raise GoldComparisonError(f"identify bad output on gold image {pa.name}")
            return False, "unreadable image metadata"
        try:
            fmt_a, w_a, h_a = parts_a[0], int(parts_a[1]), int(parts_a[2])
            fmt_b, w_b, h_b = parts_b[0], int(parts_b[1]), int(parts_b[2])
        except ValueError:
            if strict_gold:
                raise GoldComparisonError(f"identify non-integer dims on gold image {pa.name}")
            return False, "invalid image dimensions"
        if fmt_a in {"BMP", "BMP2", "BMP3"}:
            fmt_a = "BMP"
        if fmt_b in {"BMP", "BMP2", "BMP3"}:
            fmt_b = "BMP"
        if fmt_a != fmt_b:
            return False, f"image format {fmt_a} vs {fmt_b}"
        if fmt_a == "TIFF":
            # Normalize TIFF orientation tags (e.g., bottom-up row storage) before checking displayed dims/pixels
            na, nb = tdir / "orient_a.miff", tdir / "orient_b.miff"
            ra = _run_as_helper(["convert", str(ca), "-auto-orient", str(na)])
            rb = _run_as_helper(["convert", str(cb), "-auto-orient", str(nb)])
            if ra.returncode != 0:
                if strict_gold:
                    raise GoldComparisonError(f"convert -auto-orient failed on gold image {pa.name}")
                return False, "unreadable tiff orientation"
            if rb.returncode != 0:
                return False, "unreadable tiff orientation"
            ida = _run_as_helper(["identify", "-format", "%w %h\n", str(na)])
            idb = _run_as_helper(["identify", "-format", "%w %h\n", str(nb)])
            if ida.returncode != 0 or idb.returncode != 0:
                if strict_gold:
                    raise GoldComparisonError(f"identify oriented failed on gold image {pa.name}")
                return False, "unreadable oriented tiff"
            try:
                oa = ida.stdout.strip().splitlines()[0].split()
                ob = idb.stdout.strip().splitlines()[0].split()
                w_a, h_a = int(oa[0]), int(oa[1])
                w_b, h_b = int(ob[0]), int(ob[1])
            except (IndexError, ValueError):
                if strict_gold:
                    raise GoldComparisonError(f"identify oriented bad dims on gold image {pa.name}")
                return False, "invalid oriented tiff dimensions"
            ca, cb = na, nb
        if pa.suffix.lower() == ".tga":
            ha, hb = pa.read_bytes()[:3], pb.read_bytes()[:3]
            if len(ha) < 3 or len(hb) < 3:
                return False, "tga header truncated"
            if ha[2] != hb[2]:
                return False, f"tga image_type {ha[2]} vs {hb[2]}"
        if (w_a, h_a) != (w_b, h_b):
            return False, f"size {w_a}x{h_a} vs {w_b}x{h_b}"
        total_px = max(1, w_a * h_a)

        if is_cycles:
            fa, fb = tdir / "fa.png", tdir / "fb.png"
            sa, sb = tdir / "sa.png", tdir / "sb.png"
            rfa = _run_as_helper(["convert", str(ca), "-colorspace", "sRGB", "-alpha", "set", f"PNG32:{fa}"])
            rfb = _run_as_helper(["convert", str(cb), "-colorspace", "sRGB", "-alpha", "set", f"PNG32:{fb}"])
            if rfa.returncode != 0:
                if strict_gold:
                    raise GoldComparisonError(f"convert cycles full gold image failed on {pa.name}: {rfa.stderr.strip()[:80]}")
                return False, f"cycles_full_convert_a_error:{rfa.stderr.strip()[:80]}"
            if rfb.returncode != 0:
                if strict_gold:
                    raise GoldComparisonError(f"convert cycles full gold-B image failed on {pb.name}: {rfb.stderr.strip()[:80]}")
                return False, f"cycles_full_convert_b_error:{rfb.stderr.strip()[:80]}"
            ra = _run_as_helper(["convert", str(fa), "-filter", "Box", "-resize", "25%", f"PNG32:{sa}"])
            rb = _run_as_helper(["convert", str(fb), "-filter", "Box", "-resize", "25%", f"PNG32:{sb}"])
            if ra.returncode != 0:
                if strict_gold:
                    raise GoldComparisonError(f"convert cycles gold image failed on {pa.name}: {ra.stderr.strip()[:80]}")
                return False, f"cycles_convert_a_error:{ra.stderr.strip()[:80]}"
            if rb.returncode != 0:
                if strict_gold:
                    raise GoldComparisonError(f"convert cycles gold-B image failed on {pb.name}: {rb.stderr.strip()[:80]}")
                return False, f"cycles_convert_b_error:{rb.stderr.strip()[:80]}"

            def _measure_rmse(img_a: Path, img_b: Path, channel: str | None, tag: str) -> tuple[float | None, str]:
                cmd = ["compare"]
                if channel:
                    cmd.extend(["-channel", channel])
                cmd.extend(["-metric", "RMSE", str(img_a), str(img_b), "null:"])
                rcmp = _run_as_helper(cmd)
                txt = (rcmp.stderr or rcmp.stdout).strip()
                m = re.search(r"\(([0-9eE.+-]+)\)", txt)
                if not m:
                    if strict_gold:
                        raise GoldComparisonError(f"compare {tag} failed on gold image {pa.name}: {txt[:80]}")
                    return None, f"{tag}_error:{txt[:80]}"
                val = float(m.group(1))
                if not math.isfinite(val):
                    if strict_gold:
                        raise GoldComparisonError(f"non-finite {tag} on gold image {pa.name}: {txt[:80]}")
                    return None, f"{tag}_nonfinite:{txt[:80]}"
                return val, ""

            rmse, err = _measure_rmse(sa, sb, "RGBA", "cycles_rmse")
            if rmse is None:
                return False, err
            full_rmse, err = _measure_rmse(fa, fb, "RGBA", "cycles_full_rmse")
            if full_rmse is None:
                return False, err

            # Compare alpha channel independently at both block and full resolution
            aa, ab = tdir / "aa.png", tdir / "ab.png"
            faa, fab = tdir / "faa.png", tdir / "fab.png"
            for src, dst in ((sa, aa), (sb, ab), (fa, faa), (fb, fab)):
                rex = _run_as_helper(["convert", str(src), "-alpha", "extract", str(dst)])
                if rex.returncode != 0:
                    if strict_gold:
                        raise GoldComparisonError(f"alpha extract failed on gold image {pa.name}")
                    return False, "cycles_alpha_extract_error"
            armse, err = _measure_rmse(aa, ab, None, "cycles_alpha_rmse")
            if armse is None:
                return False, err
            full_armse, err = _measure_rmse(faa, fab, None, "cycles_full_alpha_rmse")
            if full_armse is None:
                return False, err

            ok = rmse <= 0.06 and armse <= 0.06 and full_rmse <= 0.15 and full_armse <= 0.12
            return (
                ok,
                f"cycles_block_rmse={rmse:.4f} alpha_rmse={armse:.4f} full_rmse={full_rmse:.4f} full_alpha_rmse={full_armse:.4f}",
            )

        # Normalize ordinary images to matching sRGB+Alpha channel layout without downsampling
        na, nb = tdir / "norm_a.miff", tdir / "norm_b.miff"
        rna = _run_as_helper(["convert", str(ca), "-colorspace", "sRGB", "-alpha", "set", str(na)])
        rnb = _run_as_helper(["convert", str(cb), "-colorspace", "sRGB", "-alpha", "set", str(nb)])
        if rna.returncode != 0 or rnb.returncode != 0:
            if strict_gold:
                raise GoldComparisonError(f"normalize ordinary image failed on {pa.name}")
            return False, "ordinary_normalize_error"
        r = _run_as_helper(["compare", "-fuzz", "2%", "-metric", "AE", str(na), str(nb), "null:"])
        txt = (r.stderr or r.stdout).strip().splitlines()[0] if (r.stderr or r.stdout) else ""
        try:
            diff_px = int(float(txt))
        except ValueError:
            if strict_gold:
                raise GoldComparisonError(f"compare AE error on gold image {pa.name}: {txt[:80]}")
            return False, f"compare error: {txt[:80]}"
        frac = diff_px / total_px
        return (frac <= 0.005, f"px_diff={diff_px}/{total_px} ({frac:.4%})")


def _compare_exr(pa: Path, pb: Path, is_cycles: bool, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Decode and numerically compare EXR/multilayer EXR/HDR via OpenImageIO under HELPER_UID."""
    with tempfile.TemporaryDirectory(prefix="exrcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        script_copy = tdir / "exr_compare.py"
        shutil.copyfile(EXR_SCRIPT, script_copy)
        ext = pa.suffix.lower() or ".exr"
        ca, cb = tdir / f"a{ext}", tdir / f"b{ext}"
        shutil.copyfile(pa, ca)
        shutil.copyfile(pb, cb)
        if os.geteuid() == 0:
            for p in (script_copy, ca, cb):
                os.chown(p, HELPER_UID, HELPER_UID)
        cmd = ["python3", "-I", str(script_copy), str(ca), str(cb)]
        if is_cycles:
            cmd.append("cycles")
        r = _run_as_helper(cmd, timeout=90, home=tdir)
        if r.returncode != 0 or not r.stdout.strip():
            msg = f"exr_compare failed (rc={r.returncode}): {r.stderr.strip()[:120]}"
            if strict_gold:
                raise GoldComparisonError(msg)
            return False, msg
        try:
            res = json.loads(r.stdout.strip().splitlines()[-1])
        except ValueError as exc:
            if strict_gold:
                raise GoldComparisonError(f"exr_compare invalid json: {exc}") from exc
            return False, f"exr_compare invalid json: {exc}"
        if res.get("tool_error") or (strict_gold and res.get("decode_error_b")):
            if strict_gold:
                raise GoldComparisonError(str(res.get("detail", "exr tool error")))
            return False, str(res.get("detail", "exr tool error"))
        return bool(res.get("ok")), str(res.get("detail", "exr"))


def _compare_video(pa: Path, pb: Path, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Decode and numerically compare video frames (.mp4/.webm/.mkv) via ffprobe/ffmpeg under HELPER_UID."""
    with tempfile.TemporaryDirectory(prefix="vidcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        script_copy = tdir / "video_compare.py"
        shutil.copyfile(VIDEO_SCRIPT, script_copy)
        ext = pa.suffix.lower() or ".mp4"
        ca, cb = tdir / f"a{ext}", tdir / f"b{ext}"
        shutil.copyfile(pa, ca)
        shutil.copyfile(pb, cb)
        if os.geteuid() == 0:
            for p in (script_copy, ca, cb):
                os.chown(p, HELPER_UID, HELPER_UID)
        r = _run_as_helper(["python3", "-I", str(script_copy), str(ca), str(cb)], timeout=90, home=tdir)
        if r.returncode != 0 or not r.stdout.strip():
            msg = f"video_compare failed (rc={r.returncode}): {r.stderr.strip()[:120]}"
            if strict_gold:
                raise GoldComparisonError(msg)
            return False, msg
        try:
            res = json.loads(r.stdout.strip().splitlines()[-1])
        except ValueError as exc:
            if strict_gold:
                raise GoldComparisonError(f"video_compare invalid json: {exc}") from exc
            return False, f"video_compare invalid json: {exc}"
        if res.get("tool_error") or (strict_gold and res.get("decode_error_b")):
            if strict_gold:
                raise GoldComparisonError(str(res.get("detail", "video tool error")))
            return False, str(res.get("detail", "video tool error"))
        return bool(res.get("ok")), str(res.get("detail", "video"))


def _compare_fbx(pa: Path, pb: Path, gold_blender: Path | None, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Compare two FBX files by cross-importing both in isolated gold Blender with -Y."""
    if gold_blender is None or not gold_blender.is_file():
        if strict_gold:
            raise GoldComparisonError("gold blender unavailable for .fbx inspection")
        return False, "gold blender unavailable for .fbx inspection"
    with tempfile.TemporaryDirectory(prefix="fbxcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        script_copy = tdir / "fbx_inspect.py"
        shutil.copyfile(FBX_SCRIPT, script_copy)
        if os.geteuid() == 0:
            os.chown(script_copy, HELPER_UID, HELPER_UID)
        digests = []
        for tag, src in (("a", pa), ("b", pb)):
            copy_f = tdir / f"{tag}.fbx"
            out_j = tdir / f"{tag}.json"
            shutil.copyfile(src, copy_f)
            if os.geteuid() == 0:
                os.chown(copy_f, HELPER_UID, HELPER_UID)
            cmd = [
                str(gold_blender),
                "-b",
                "--factory-startup",
                "-noaudio",
                "-Y",
                "--threads",
                "1",
                "--python-exit-code",
                "1",
                "--python",
                str(script_copy),
                "--",
                str(copy_f),
                str(out_j),
            ]
            r = _run_as_helper(cmd, timeout=90, home=tdir)
            if r.returncode != 0 or not out_j.is_file():
                if strict_gold or tag == "a":
                    raise GoldComparisonError(f"fbx_import_{tag} failed on gold (rc={r.returncode})")
                return False, f"fbx_import_{tag} failed (rc={r.returncode})"
            try:
                digests.append(json.loads(out_j.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                if strict_gold or tag == "a":
                    raise GoldComparisonError(f"fbx_digest_{tag} parse error: {exc}") from exc
                return False, f"fbx_digest_{tag} parse error: {exc}"
        ok = _json_close(digests[0], digests[1], rel=1e-3, abs_tol=1e-3)
        return ok, "fbx_digest_match" if ok else "fbx_digest_mismatch"


def _compare_blend(pa: Path, pb: Path, gold_blender: Path | None, *, strict_gold: bool = False) -> tuple[bool, str]:
    """Compare two .blend files: on-disk compression encoding + cross-open in gold Blender with -Y.

    Stages sibling .blend files in per-side subdirectories with original filenames intact so
    relative library links (e.g. //lib.blend) resolve when cross-opening.
    """
    enc_a, enc_b = _blend_encoding(pa), _blend_encoding(pb)
    if enc_a != enc_b:
        return False, f"blend_encoding_mismatch({enc_a} vs {enc_b})"
    if enc_a == "unknown":
        if strict_gold:
            raise GoldComparisonError(f"unknown gold .blend magic header in {pa.name}")
        return False, "blend_encoding_unknown"

    if gold_blender is None or not gold_blender.is_file():
        if strict_gold:
            raise GoldComparisonError("gold blender unavailable for .blend inspection")
        return False, "gold blender unavailable for .blend inspection"
    with tempfile.TemporaryDirectory(prefix="blendcmp_") as td:
        tdir = Path(td)
        if os.geteuid() == 0:
            os.chown(tdir, HELPER_UID, HELPER_UID)
        inspect_copy = tdir / "blend_inspect.py"
        shutil.copyfile(INSPECT_SCRIPT, inspect_copy)
        if os.geteuid() == 0:
            os.chown(inspect_copy, HELPER_UID, HELPER_UID)
        digests = []
        for tag, src in (("a", pa), ("b", pb)):
            side_dir = tdir / f"side_{tag}"
            side_dir.mkdir()
            # Copy target and any sibling .blend files with original names so relative libraries resolve
            for sib in src.parent.glob("*.blend"):
                if sib.is_file():
                    dst_s = side_dir / sib.name
                    shutil.copyfile(sib, dst_s)
                    if os.geteuid() == 0:
                        os.chown(dst_s, HELPER_UID, HELPER_UID)
            copy_b = side_dir / src.name
            if not copy_b.is_file():
                shutil.copyfile(src, copy_b)
                if os.geteuid() == 0:
                    os.chown(copy_b, HELPER_UID, HELPER_UID)
            if os.geteuid() == 0:
                os.chown(side_dir, HELPER_UID, HELPER_UID)
            out_j = tdir / f"{tag}.json"
            cmd = [
                str(gold_blender),
                "-b",
                "--factory-startup",
                "-noaudio",
                "-Y",
                "--threads",
                "1",
                "--python-exit-code",
                "1",
                "--python",
                str(inspect_copy),
                "--",
                str(copy_b),
                str(out_j),
            ]
            r = _run_as_helper(cmd, timeout=90, home=tdir)
            if r.returncode != 0 or not out_j.is_file():
                if strict_gold or tag == "a":
                    raise GoldComparisonError(f"blend_open_{tag} failed on gold (rc={r.returncode})")
                return False, f"blend_open_{tag} failed (rc={r.returncode})"
            try:
                digests.append(json.loads(out_j.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                if strict_gold or tag == "a":
                    raise GoldComparisonError(f"blend_digest_{tag} parse error: {exc}") from exc
                return False, f"blend_digest_{tag} parse error: {exc}"
        ok = _json_close(digests[0], digests[1], rel=1e-4, abs_tol=1e-4)
        return ok, f"blend_digest_match({enc_a})" if ok else f"blend_digest_mismatch({enc_a})"


def same_file(
    pa: Path,
    pb: Path,
    *,
    rel_name: str = "",
    family: str = "",
    gold_blender: Path | None = None,
    strict_gold: bool = False,
) -> tuple[bool, str]:
    """Return (matched, detail) comparing gold output `pa` against candidate/gold-B output `pb`.

    When `strict_gold=True` (Gold-A vs Gold-B stability check), IO/parse/tool errors raise
    GoldComparisonError instead of being silently treated as nondeterminism.
    """
    if not pa.is_file() or not pb.is_file():
        return False, "missing"
    if _sha256(pa) == _sha256(pb):
        return True, "byte-identical"

    ext = pa.suffix.lower()
    if ext == ".json":
        try:
            ja = json.loads(pa.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            if strict_gold:
                raise GoldComparisonError(f"gold_A json parse error ({rel_name or pa.name}): {e}") from e
            return False, f"json-error-a:{e}"
        try:
            jb = json.loads(pb.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            if strict_gold:
                raise GoldComparisonError(f"gold_B json parse error ({rel_name or pb.name}): {e}") from e
            return False, f"json-error:{e}"
        j_rel, j_abs = 1e-4, 1e-5
        if family == "physics":
            j_rel, j_abs = 2e-2, 5e-3
        elif family == "io_media":
            fmt_tag = str(ja.get("fmt", "")).upper() if isinstance(ja, dict) else ""
            if fmt_tag in {"PNG", "BMP", "TARGA", "TARGA_RAW", "TIFF", "OPEN_EXR"}:
                j_rel, j_abs = 5e-3, 5e-3
            elif fmt_tag in {"HDR", "DPX"}:
                j_rel, j_abs = 1.5e-2, 1e-2
            else:
                j_rel, j_abs = 3e-2, 2e-2
        ok = _json_close(ja, jb, rel=j_rel, abs_tol=j_abs)
        return ok, "json-close" if ok else "json-diff"

    if ext == ".blend":
        return _compare_blend(pa, pb, gold_blender, strict_gold=strict_gold)

    if ext == ".fbx":
        return _compare_fbx(pa, pb, gold_blender, strict_gold=strict_gold)

    if ext == ".stl":
        return _compare_stl(pa, pb)

    if ext == ".ply":
        return _compare_ply(pa, pb)

    if ext == ".gltf":
        return _compare_gltf(pa, pb, strict_gold=strict_gold)

    if ext == ".glb":
        return _compare_glb(pa, pb, strict_gold=strict_gold)

    if ext == ".obj":
        return _compare_obj_text(
            _strip_hash_comments(pa.read_text(encoding="utf-8", errors="replace")),
            _strip_hash_comments(pb.read_text(encoding="utf-8", errors="replace")),
            rel=1e-4,
            abs_tol=1e-5,
        )

    if ext == ".mtl":
        ta = _strip_hash_comments(pa.read_text(encoding="utf-8", errors="replace"))
        tb = _strip_hash_comments(pb.read_text(encoding="utf-8", errors="replace"))
        return _compare_mtl_text(ta, tb, rel=1e-4, abs_tol=1e-5)

    if ext == ".bin":
        # Check for sibling .gltf descriptors on each side referencing this external buffer
        def _find_gltf_for_bin(bin_path: Path) -> tuple[dict, int] | None:
            try:
                bin_resolved = bin_path.resolve(strict=True)
                base_resolved = bin_path.parent.resolve(strict=True)
            except OSError:
                return None
            for gltf_cand in sorted(bin_path.parent.glob("*.gltf")):
                try:
                    gdoc = json.loads(gltf_cand.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                bufs = gdoc.get("buffers") if isinstance(gdoc, dict) else None
                if isinstance(bufs, list):
                    for b_idx, b_entry in enumerate(bufs):
                        if not isinstance(b_entry, dict):
                            continue
                        uri = b_entry.get("uri")
                        if not isinstance(uri, str) or uri.startswith("data:"):
                            continue
                        norm_rel = _normalize_gltf_rel_uri(uri)
                        if norm_rel is None:
                            continue
                        try:
                            cand_p = bin_path.parent / norm_rel
                            if cand_p.is_symlink():
                                continue
                            cand_res = cand_p.resolve(strict=True)
                            if cand_res.is_relative_to(base_resolved) and cand_res == bin_resolved:
                                return gdoc, b_idx
                        except OSError:
                            continue
            return None

        fa_desc = _find_gltf_for_bin(pa)
        fb_desc = _find_gltf_for_bin(pb)
        if fa_desc is not None and fb_desc is not None:
            gdoc_a, b_idx_a = fa_desc
            gdoc_b, b_idx_b = fb_desc
            bufs_a = _load_gltf_external_buffers(gdoc_a, pa.parent)
            bufs_b = _load_gltf_external_buffers(gdoc_b, pb.parent)
            if bufs_a is None or bufs_b is None:
                return False, "gltf-bin-descriptor-buffer-missing"
            return _compare_gltf_logical_data(
                gdoc_a,
                bufs_a,
                gdoc_b,
                bufs_b,
                only_buffer_a=b_idx_a,
                only_buffer_b=b_idx_b,
            )
        if fa_desc is not None and fb_desc is None:
            return False, "gltf-bin-missing-candidate-descriptor"

    if ext == ".svg":
        return _compare_svg(pa, pb, strict_gold=strict_gold)

    is_cycles = family in {"render_cycles", "shader_nodes", "upstream_render"} or "cycles" in rel_name.lower()
    if ext in {".exr", ".hdr"}:
        return _compare_exr(pa, pb, is_cycles=is_cycles, strict_gold=strict_gold)

    if ext == ".tga":
        # Enforce raw vs RLE TGA image_type and decode via OpenImageIO (honors TGA image ID field)
        ha, hb = pa.read_bytes()[:18], pb.read_bytes()[:18]
        if len(ha) < 18 or len(hb) < 18:
            if strict_gold and len(ha) < 18:
                raise GoldComparisonError(f"gold_A tga header truncated ({pa.name})")
            return False, "tga header truncated"
        if ha[2] != hb[2]:
            return False, f"tga image_type {ha[2]} vs {hb[2]}"
        return _compare_exr(pa, pb, is_cycles=is_cycles, strict_gold=strict_gold)

    if ext in {".mp4", ".webm", ".mkv"}:
        return _compare_video(pa, pb, strict_gold=strict_gold)

    if ext in _IMG_EXT:
        return _compare_images(pa, pb, is_cycles=is_cycles, strict_gold=strict_gold)

    if ext in _TEXT_EXT or rel_name in {"log", "stdout", "stderr"}:
        ta = pa.read_text(encoding="utf-8", errors="replace")
        tb = pb.read_text(encoding="utf-8", errors="replace")
        if rel_name in {"log", "stdout", "stderr"} or family == "cli":
            ta, tb = mask_log(ta), mask_log(tb)
        return _text_numeric_close(ta, tb)

    return False, f"binary-diff({pa.stat().st_size}/{pb.stat().st_size})"
