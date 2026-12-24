"""Compares 3D outputs (STEP, GLB, STL, PLY, VRML, 3D PDF) and rendered images (PNG, JPEG).

KiCad numbers STEP entities in the order its parallel export finishes them, so a STEP file is
compared as a graph: each entity by its type, its values and the entities it refers to, not by
its number. Binary and ASCII meshes (GLB, STL, PLY, VRML) are parsed according to their format
and compared value by value, with floating-point tolerance limited strictly to typed mesh
coordinate fields. 3D PDF files are parsed into their PDF object graph and embedded 3D model
streams so volatile metadata (/CreationDate, /ModDate, /Title, /ID) and serialization/xref
offsets are excluded while document objects and embedded 3D payloads are compared structurally.
Renders are compared pixel by pixel, allowing the scattered noise of KiCad's ray tracer but not
a local difference.
"""

from __future__ import annotations

import base64
import collections
import gzip
import hashlib
import io
import json
import math
import re
import struct
import zlib
from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from .contracts import EvaluationError

REL = 1e-5  # relative tolerance of a float coordinate in a mesh
ABS = 1e-6  # absolute tolerance, for coordinates near zero (millimetres or metres)


# ---------- STEP ----------
_STR = re.compile(r"'(?:[^']|'')*'")
_REF = re.compile(r"#(\d+)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_STEP_SPECIAL = re.compile(r"'|/\*")
_STEP_PUNCT_WS = re.compile(r"\s*([(),=;])\s*")


def _normalise_step_ws(text: str) -> str:
    """Normalise insignificant STEP whitespace outside '...' string literals so line-wrapped
    entities compare equal while preserving spaces inside single-quoted strings."""
    parts = _STR.split(text)
    strings = _STR.findall(text)
    out: list[str] = []
    for i, p in enumerate(parts):
        p = re.sub(r"\s+", " ", p)
        p = _STEP_PUNCT_WS.sub(r"\1", p)
        if i == 0:
            p = p.lstrip()
        if i == len(parts) - 1:
            p = p.rstrip()
        out.append(p)
        if i < len(strings):
            out.append(strings[i])
    return "".join(out)


def _strip_step_comments(text: str) -> str | None:
    """Remove STEP /* ... */ comments outside '...' string literals.
    Returns None on unterminated comment or unterminated string literal."""
    if "/*" not in text and "'" not in text:
        return text
    out: list[str] = []
    pos = 0
    n = len(text)
    search = _STEP_SPECIAL.search
    while pos < n:
        m = search(text, pos)
        if m is None:
            out.append(text[pos:])
            break
        start = m.start()
        if text[start] == "'":
            j = start + 1
            while j < n:
                k = text.find("'", j)
                if k < 0:
                    return None
                if k + 1 < n and text[k + 1] == "'":
                    j = k + 2
                    continue
                j = k + 1
                break
            else:
                return None
            out.append(text[pos:j])
            pos = j
        else:
            end = text.find("*/", start + 2)
            if end < 0:
                return None
            out.append(text[pos:start])
            out.append(" ")
            pos = end + 2
    return "".join(out)


def _statements(section: str) -> list[str] | None:
    """The ;-terminated statements of a STEP text, strings respected.
    Returns None on unterminated string literal or non-whitespace trailing text without ';'."""
    out: list[str] = []
    start, i, n = 0, 0, len(section)
    while i < n:
        c = section[i]
        if c == "'":
            j = i + 1
            while j < n:
                k = section.find("'", j)
                if k < 0:
                    return None
                if k + 1 < n and section[k + 1] == "'":
                    j = k + 2
                    continue
                j = k + 1
                break
            else:
                return None
            i = j
            continue
        if c == ";":
            out.append(section[start:i].strip())
            start = i + 1
        i += 1
    if section[start:].strip():
        return None
    return out


def _parse_step(text: str) -> tuple[str, dict[str, str]] | None:
    """Parse a STEP file into `(normalised_header, {entity_id: normalised_body})`, or None
    if it is not a valid ISO-10303-21 STEP file."""
    cleaned = _strip_step_comments(text)
    if cleaned is None:
        return None
    stmts = _statements(cleaned)
    if stmts is None or len(stmts) < 5:
        return None
    if (
        stmts[0] != "ISO-10303-21"
        or stmts[1] != "HEADER"
        or stmts[-1] != "END-ISO-10303-21"
    ):
        return None
    try:
        h_end = stmts.index("ENDSEC", 2)
    except ValueError:
        return None
    if h_end + 1 >= len(stmts) - 2 or stmts[h_end + 1] != "DATA":
        return None
    if stmts[-2] != "ENDSEC":
        return None
    header_raw = "; ".join(stmts[2:h_end]) + (";" if h_end > 2 else "")
    header = _normalise_step_ws(_DATE.sub("<DATE>", header_raw))
    body: dict[str, str] = {}
    for st in stmts[h_end + 2 : -2]:
        k = re.match(r"#(\d+)\s*=\s*(.*)\Z", st, re.DOTALL)
        if not k or k.group(1) in body:  # not an entity, or one defined twice
            return None
        body[k.group(1)] = _normalise_step_ws(k.group(2))
    return header, body


def step_graph(text: str) -> tuple[str, collections.Counter] | None:
    """(normalised header, multiset of entity hashes) of a STEP file; None if it is not one.
    An entity's hash covers its own text with every reference replaced by the referred
    entity's hash."""
    parsed = _parse_step(text)
    if parsed is None:
        return None
    header, body = parsed
    refs = {n: _REF.findall(_STR.sub("''", t)) for n, t in body.items()}
    memo: dict[str, str] = {}
    on_path: set[str] = set()

    def digest(n: str) -> str:
        parts = _STR.split(body[n])
        strings = _STR.findall(body[n])
        text_n = ""
        for i, p in enumerate(parts):
            # a reference to an undefined entity, or back along the current path (a cycle),
            # is hashed as such
            text_n += _REF.sub(
                lambda r: (
                    "#"
                    + memo.get(
                        r.group(1), "<cycle>" if r.group(1) in body else "<missing>"
                    )
                ),
                p,
            )
            if i < len(strings):
                text_n += strings[i]
        return hashlib.sha1(text_n.encode()).hexdigest()[:16]

    for root in body:
        if root in memo:
            continue
        # iterative depth-first post-order: a deep chain would overflow the recursion
        stack = [(root, iter(refs[root]))]
        on_path.add(root)
        while stack:
            n, it = stack[-1]
            for r in it:
                if r in body and r not in memo and r not in on_path:
                    on_path.add(r)
                    stack.append((r, iter(refs[r])))
                    break
            else:
                stack.pop()
                on_path.discard(n)
                memo[n] = digest(n)
    return header, collections.Counter(memo.values())


_STEP_ISO_MAX_STEPS = 50_000


def _step_indexed_graph(
    body: dict[str, str],
) -> tuple[
    list[str],
    list[tuple[int | None, ...]],
    list[list[tuple[int, int]]],
    list[tuple[int, ...]],
]:
    """Convert a parsed STEP entity map into compact integer-indexed structures:
    `(skeletons, out_refs, in_refs, intra_ref_patterns)` preserving exact ordered
    reference slots, self/repeated reference sharing, and missing-ref positions."""
    id_to_idx = {nid: idx for idx, nid in enumerate(body)}
    n = len(body)
    skels: list[str] = [""] * n
    out_refs: list[tuple[int | None, ...]] = [()] * n
    in_refs: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    intra_pats: list[tuple[int, ...]] = [()] * n
    for nid, idx in id_to_idx.items():
        raw = body[nid]
        parts = _STR.split(raw)
        strings = _STR.findall(raw)
        skel_parts: list[str] = []
        refs: list[int | None] = []
        for pi, p in enumerate(parts):

            def _rep(m: re.Match[str], _refs: list[int | None] = refs) -> str:
                target = id_to_idx.get(m.group(1))
                _refs.append(target)
                return "#?" if target is not None else "#<missing>"

            skel_parts.append(_REF.sub(_rep, p))
            if pi < len(strings):
                skel_parts.append(strings[pi])
        skels[idx] = "".join(skel_parts)
        out_t = tuple(refs)
        out_refs[idx] = out_t
        first_seen: dict[int, int] = {}
        pat: list[int] = []
        for slot, target in enumerate(out_t):
            if target is None:
                pat.append(-1)
            else:
                in_refs[target].append((idx, slot))
                pat.append(first_seen.setdefault(target, slot))
        intra_pats[idx] = tuple(pat)
    return skels, out_refs, in_refs, intra_pats


def _step_graphs_isomorphic(ebody: dict[str, str], gbody: dict[str, str]) -> str | None:
    """Verify a consistent 1-to-1 entity bijection between two STEP DATA sections,
    preserving entity templates, ordered references, sharing, and multiplicity.
    Uses bidirectional 1-WL color refinement followed by iterative forward-checking
    backtracking on any remaining symmetric color classes."""
    n = len(ebody)
    if n != len(gbody):
        return f"STEP entities differ: {n} expected, got {len(gbody)}"
    if n == 0:
        return None

    e_skel, e_out, e_in, e_intra = _step_indexed_graph(ebody)
    g_skel, g_out, g_in, g_intra = _step_indexed_graph(gbody)

    # Round 0 colors: exact skeleton + intra-entity sharing pattern + out-degree + in-degree.
    color_ids: dict[object, int] = {}

    def _cid(key: object) -> int:
        c = color_ids.get(key)
        if c is None:
            c = len(color_ids)
            color_ids[key] = c
        return c

    e_col = [
        _cid((e_skel[u], e_intra[u], len(e_out[u]), len(e_in[u]))) for u in range(n)
    ]
    g_col = [
        _cid((g_skel[v], g_intra[v], len(g_out[v]), len(g_in[v]))) for v in range(n)
    ]
    ec = collections.Counter(e_col)
    gc = collections.Counter(g_col)
    if ec != gc:
        missing = sum((ec - gc).values())
        extra = sum((gc - ec).values())
        return f"STEP entities differ: {missing} of {n} expected not found, {extra} unexpected"

    # Bidirectional 1-WL color refinement (ordered outgoing colors + incoming (color, slot) multiset).
    prev_classes = len(ec)
    for _ in range(min(n, 64)):
        next_ids: dict[object, int] = {}

        def _ncid(key: object, _ids: dict[object, int] = next_ids) -> int:
            c = _ids.get(key)
            if c is None:
                c = len(_ids)
                _ids[key] = c
            return c

        e_next = [
            _ncid(
                (
                    e_col[u],
                    tuple(e_col[r] if r is not None else -1 for r in e_out[u]),
                    tuple(
                        sorted(
                            collections.Counter(
                                (e_col[src], slot) for src, slot in e_in[u]
                            ).items()
                        )
                    ),
                )
            )
            for u in range(n)
        ]
        g_next = [
            _ncid(
                (
                    g_col[v],
                    tuple(g_col[r] if r is not None else -1 for r in g_out[v]),
                    tuple(
                        sorted(
                            collections.Counter(
                                (g_col[src], slot) for src, slot in g_in[v]
                            ).items()
                        )
                    ),
                )
            )
            for v in range(n)
        ]
        ec = collections.Counter(e_next)
        gc = collections.Counter(g_next)
        if ec != gc:
            missing = sum((ec - gc).values())
            extra = sum((gc - ec).values())
            return f"STEP entities differ: {missing} of {n} expected not found, {extra} unexpected"
        e_col, g_col = e_next, g_next
        if len(ec) == prev_classes:
            break
        prev_classes = len(ec)

    e_by_col: dict[int, list[int]] = collections.defaultdict(list)
    g_by_col: dict[int, list[int]] = collections.defaultdict(list)
    for u, c in enumerate(e_col):
        e_by_col[c].append(u)
    for v, c in enumerate(g_col):
        g_by_col[c].append(v)

    phi = [-1] * n
    inv = [-1] * n
    trail: list[tuple[int, int]] = []

    def _assign_and_propagate(u0: int, v0: int) -> bool:
        q = collections.deque([(u0, v0)])
        while q:
            a, b = q.popleft()
            if phi[a] != -1:
                if phi[a] != b:
                    return False
                continue
            if inv[b] != -1 or e_col[a] != g_col[b]:
                return False
            phi[a] = b
            inv[b] = a
            trail.append((a, b))
            # Ordered outgoing references are uniquely forced.
            for ea, gb in zip(e_out[a], g_out[b]):
                if (ea is None) != (gb is None):
                    return False
                if ea is None:
                    continue
                if phi[ea] != -1:
                    if phi[ea] != gb:
                        return False
                else:
                    q.append((ea, gb))
            # Already-assigned predecessors must point to the matching target.
            for src_e, slot in e_in[a]:
                ps = phi[src_e]
                if ps != -1 and g_out[ps][slot] != b:
                    return False
            for src_g, slot in g_in[b]:
                isrc = inv[src_g]
                if isrc != -1 and e_out[isrc][slot] != a:
                    return False
        return True

    def _undo(mark: int) -> None:
        while len(trail) > mark:
            a, b = trail.pop()
            phi[a] = -1
            inv[b] = -1

    # Fix every singleton color class first (resolves almost all entities in O(N)).
    for c, us in e_by_col.items():
        if len(us) == 1 and not _assign_and_propagate(us[0], g_by_col[c][0]):
            return "STEP entity reference topology differs"

    if len(trail) < n:
        ambiguous_colors = sorted(
            (c for c, us in e_by_col.items() if len(us) > 1),
            key=lambda c: len(e_by_col[c]),
        )

        def _pick_next() -> tuple[int, list[int]] | None:
            best_u = -1
            best_cands: list[int] | None = None
            for c in ambiguous_colors:
                for u in e_by_col[c]:
                    if phi[u] != -1:
                        continue
                    # Intersect unassigned nodes in g_by_col[c] with constraints from any
                    # already-assigned outgoing target of `u`.
                    cands: list[int] | None = None
                    for slot, ea in enumerate(e_out[u]):
                        if ea is not None and phi[ea] != -1:
                            target_g = phi[ea]
                            allowed = {
                                src_g
                                for src_g, s in g_in[target_g]
                                if s == slot and inv[src_g] == -1 and g_col[src_g] == c
                            }
                            if cands is None:
                                cands = sorted(allowed)
                            else:
                                cands = [v for v in cands if v in allowed]
                            if not cands:
                                return u, []
                    if cands is None:
                        cands = [v for v in g_by_col[c] if inv[v] == -1]
                    if best_cands is None or len(cands) < len(best_cands):
                        best_u = u
                        best_cands = cands
                        if len(best_cands) <= 1:
                            return best_u, best_cands
            if best_u == -1 or best_cands is None:
                return None
            return best_u, best_cands

        # Iterative backtracking search over remaining symmetric classes.
        stack: list[tuple[int, list[int], int, int]] = []
        steps = 0
        while len(trail) < n:
            nxt = _pick_next()
            if nxt is None:
                break
            u, cands = nxt
            matched = False
            mark = len(trail)
            for idx, v in enumerate(cands):
                steps += 1
                if steps > _STEP_ISO_MAX_STEPS:
                    return "STEP entity reference topology differs"
                if _assign_and_propagate(u, v):
                    stack.append((u, cands, idx + 1, mark))
                    matched = True
                    break
                _undo(mark)
            if matched:
                continue
            # Backtrack iteratively.
            while stack:
                pu, pcands, pnext, pmark = stack.pop()
                _undo(pmark)
                found_alt = False
                for idx in range(pnext, len(pcands)):
                    steps += 1
                    if steps > _STEP_ISO_MAX_STEPS:
                        return "STEP entity reference topology differs"
                    if _assign_and_propagate(pu, pcands[idx]):
                        stack.append((pu, pcands, idx + 1, pmark))
                        found_alt = True
                        break
                    _undo(pmark)
                if found_alt:
                    break
            else:
                return "STEP entity reference topology differs"

    # Final O(V + E) verification of the complete bijection.
    if len(trail) != n:
        return "STEP entity reference topology differs"
    for u in range(n):
        v = phi[u]
        if v < 0 or e_skel[u] != g_skel[v]:
            return "STEP entity reference topology differs"
        eo, go = e_out[u], g_out[v]
        if len(eo) != len(go):
            return "STEP entity reference topology differs"
        for ea, gb in zip(eo, go):
            if (ea is None) != (gb is None):
                return "STEP entity reference topology differs"
            if ea is not None and phi[ea] != gb:
                return "STEP entity reference topology differs"
    return None


def compare_step(expected: str, got: str) -> str | None:
    e, g = _parse_step(expected), _parse_step(got)
    if g is None:
        return "not a STEP file"
    if e is None:
        return "content differs"
    if e[0] != g[0]:
        return "STEP header differs"
    return _step_graphs_isomorphic(e[1], g[1])


MAX_DECOMPRESSED_BYTES = 256 << 20  # 256 MiB cap on decoded streams and gzip payloads


def gunzip(data: bytes, max_bytes: int = MAX_DECOMPRESSED_BYTES) -> bytes | None:
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
            out = gz.read(max_bytes + 1)
        if len(out) > max_bytes:
            return None
        return out
    except (OSError, EOFError, zlib.error):
        return None


# ---------- floats ----------
def _close(a: np.ndarray, b: np.ndarray) -> bool:
    if a.shape != b.shape:
        return False
    if not (np.isfinite(b).all() or np.array_equal(a, b, equal_nan=True)):
        return False
    return bool(
        np.all(
            np.abs(a.astype(np.float64) - b) <= ABS + REL * np.abs(a.astype(np.float64))
        )
    )


# ---------- GLB ----------
def _glb(data: bytes):
    """(JSON dict, binary chunk) of a GLB file; raises ValueError."""
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("not a GLB file")
    version, length = struct.unpack_from("<II", data, 4)
    if version != 2 or length != len(data) or length % 4 != 0:
        raise ValueError(
            f"GLB header invalid (version {version}, length {length} of {len(data)})"
        )
    off, js, bin_ = 12, None, b""
    chunk_idx = 0
    seen_bin = False
    while off < len(data):
        if off % 4 != 0:
            raise ValueError(
                f"GLB chunk {chunk_idx} start offset {off} not 4-byte aligned"
            )
        if off + 8 > len(data):
            raise ValueError("GLB chunk header truncated")
        n, kind = struct.unpack_from("<I4s", data, off)
        if n % 4 != 0:
            raise ValueError(f"GLB chunk {chunk_idx} length {n} not 4-byte aligned")
        if off + 8 + n > len(data):
            raise ValueError("GLB chunk truncated")
        chunk = data[off + 8 : off + 8 + n]
        if chunk_idx == 0:
            if kind != b"JSON":
                raise ValueError("GLB chunk 0 must be JSON")
            if n == 0:
                raise ValueError("GLB JSON chunk is empty")
            try:
                raw_text = chunk.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("GLB JSON chunk is not valid UTF-8") from exc
            idx = len(raw_text) - len(raw_text.lstrip(" \t\r\n"))

            def _unique_glb_pairs(pairs):
                keys = [k for k, _ in pairs]
                if len(set(keys)) != len(keys):
                    raise ValueError("GLB JSON chunk contains duplicate object key")
                return dict(pairs)

            try:
                js, end = json.JSONDecoder(
                    object_pairs_hook=_unique_glb_pairs
                ).raw_decode(raw_text, idx)
            except json.JSONDecodeError as exc:
                raise ValueError(f"GLB JSON chunk invalid: {exc}") from exc
            if not isinstance(js, dict):
                raise ValueError("GLB JSON chunk must be a JSON object")
            tail = raw_text[end:]
            if any(ch != " " for ch in tail):
                raise ValueError("GLB JSON chunk padding must use space (0x20) bytes")
        elif kind == b"JSON":
            raise ValueError("duplicate GLB JSON chunk")
        elif kind == b"BIN\0":
            if chunk_idx != 1 or seen_bin:
                raise ValueError(
                    "GLB BIN chunk must be chunk 1 and appear at most once"
                )
            bin_ = chunk
            seen_bin = True
        chunk_idx += 1
        off += 8 + n
    if js is None:
        raise ValueError("GLB without JSON")
    if seen_bin:
        buffers = js.get("buffers")
        if (
            isinstance(buffers, list)
            and buffers
            and isinstance(buffers[0], dict)
            and "uri" not in buffers[0]
            and isinstance(buffers[0].get("byteLength"), int)
            and not isinstance(buffers[0].get("byteLength"), bool)
        ):
            buf_len = buffers[0]["byteLength"]
            if buf_len < 0 or buf_len > len(bin_) or len(bin_) - buf_len >= 4:
                raise ValueError(
                    f"GLB BIN chunk length {len(bin_)} incompatible with buffer byteLength {buf_len}"
                )
            if any(b != 0 for b in bin_[buf_len:]):
                raise ValueError("GLB BIN chunk padding must use NUL (0x00) bytes")
    return js, bin_


_COMPONENT = {
    5120: "i1",
    5121: "u1",
    5122: "<i2",
    5123: "<u2",
    5125: "<u4",
    5126: "<f4",
}
_COUNT = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}


def _float_accessors(js, bin_len: int) -> list[tuple[int, int, int, int]]:
    """Return `(start, elem_bytes, stride, count)` for every float32 accessor in the glTF
    binary chunk, supporting both tightly packed and interleaved (`byteStride`) layouts."""
    out: list[tuple[int, int, int, int]] = []
    views = js.get("bufferViews", [])
    for acc in js.get("accessors", []):
        if acc.get("componentType") != 5126 or "bufferView" not in acc:
            continue
        bv_idx = acc["bufferView"]
        if (
            not isinstance(bv_idx, int)
            or isinstance(bv_idx, bool)
            or not (0 <= bv_idx < len(views))
        ):
            continue
        v = views[bv_idx]
        count = acc.get("count", 0)
        if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            continue
        comp_count = _COUNT.get(acc.get("type"))
        if comp_count is None:
            continue
        elem_bytes = comp_count * 4
        start = v.get("byteOffset", 0) + acc.get("byteOffset", 0)
        raw_stride = v.get("byteStride", 0)
        stride = elem_bytes if raw_stride == 0 else raw_stride
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or start < 0
            or not isinstance(stride, int)
            or isinstance(stride, bool)
            or stride < elem_bytes
        ):
            continue
        end = start + (count - 1) * stride + elem_bytes
        if end <= bin_len:
            out.append((start, elem_bytes, stride, count))
    return out


def _close_scalar(a: float, b: float) -> bool:
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    return abs(a - b) <= ABS + REL * abs(a)


_GLTF_FLOAT_KEYS = frozenset(
    {
        "min",
        "max",
        "translation",
        "rotation",
        "scale",
        "matrix",
    }
)


def _gltf_json_diff(a, b, path: str = "", in_float_field: bool = False) -> str | None:
    """Compare glTF JSON trees, allowing mesh-coordinate float rounding only on typed geometry
    bounds and transform arrays (`min`, `max`, `translation`, `rotation`, `scale`, `matrix`)."""
    a_num = isinstance(a, (int, float)) and not isinstance(a, bool)
    b_num = isinstance(b, (int, float)) and not isinstance(b, bool)
    if a_num and b_num:
        if a == b:
            return None
        if in_float_field and _close_scalar(float(a), float(b)):
            return None
        return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
    if type(a) is not type(b):
        return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f"{path or '/'}: keys {sorted(a)[:8]} expected, got {sorted(b)[:8]}"
        for k in a:
            d = _gltf_json_diff(
                a[k],
                b[k],
                f"{path}/{k}",
                in_float_field=in_float_field or k in _GLTF_FLOAT_KEYS,
            )
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path or '/'}: {len(a)} items expected, got {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = _gltf_json_diff(x, y, f"{path}[{i}]", in_float_field=in_float_field)
            if d:
                return d
        return None
    if a != b:
        return f"{path or '/'}: expected {json.dumps(a)[:80]}, got {json.dumps(b)[:80]}"
    return None


def compare_glb(eb: bytes, gb: bytes, json_diff=None) -> str | None:
    try:
        ej, ebin = _glb(eb)
    except ValueError:
        return "content differs"
    try:
        gj, gbin = _glb(gb)
    except ValueError as x:
        return str(x)

    def strip(j):
        return json.loads(_DATE.sub("<DATE>", json.dumps(j)))

    diff_fn = json_diff if json_diff is not None else _gltf_json_diff
    d = diff_fn(strip(ej), strip(gj))
    if d:
        return f"glTF JSON {d}"
    if ebin == gbin:
        return None
    if len(ebin) != len(gbin):
        return f"binary chunk of {len(ebin)} bytes expected, got {len(gbin)}"
    e, g = np.frombuffer(ebin, np.uint8).copy(), np.frombuffer(gbin, np.uint8).copy()
    for start, elem_bytes, stride, count in _float_accessors(ej, len(ebin)):
        if stride == elem_bytes:
            end = start + count * elem_bytes
            if not _close(e[start:end].view("<f4"), g[start:end].view("<f4")):
                return "vertex data differs"
            e[start:end] = g[start:end] = 0
        else:
            if count > 1:
                head_end = start + (count - 1) * stride
                e_head = e[start:head_end].reshape(count - 1, stride)[:, :elem_bytes]
                g_head = g[start:head_end].reshape(count - 1, stride)[:, :elem_bytes]
                if not _close(
                    np.ascontiguousarray(e_head).view("<f4"),
                    np.ascontiguousarray(g_head).view("<f4"),
                ):
                    return "vertex data differs"
                e_head[:] = 0
                g_head[:] = 0
            last = start + (count - 1) * stride
            if not _close(
                e[last : last + elem_bytes].view("<f4"),
                g[last : last + elem_bytes].view("<f4"),
            ):
                return "vertex data differs"
            e[last : last + elem_bytes] = 0
            g[last : last + elem_bytes] = 0
    return None if np.array_equal(e, g) else "binary chunk differs"


# ---------- STL / PLY ----------
def compare_binary_stl(eb: bytes, gb: bytes) -> str | None:
    if len(gb) < 84:
        return "not a binary STL file"
    ne, ng = struct.unpack_from("<I", eb, 80)[0], struct.unpack_from("<I", gb, 80)[0]
    if ne != ng or len(eb) != len(gb) or len(eb) != 84 + 50 * ne:
        return f"{ne} triangles expected, got {ng}"
    if eb[:80].rstrip(b"\0 ") != gb[:80].rstrip(b"\0 "):
        return "STL header differs"
    dt = np.dtype([("v", "<f4", (12,)), ("a", "<u2")])
    a, b = np.frombuffer(eb, dt, ne, 84), np.frombuffer(gb, dt, ng, 84)
    if not np.array_equal(a["a"], b["a"]):
        return "triangle attributes differ"
    return None if _close(a["v"], b["v"]) else "triangles differ"


_PLY_TYPES = {
    "char": "i1",
    "uchar": "u1",
    "short": "i2",
    "ushort": "u2",
    "int": "i4",
    "uint": "u4",
    "float": "f4",
    "double": "f8",
    "int8": "i1",
    "uint8": "u1",
    "int16": "i2",
    "uint16": "u2",
    "int32": "i4",
    "uint32": "u4",
    "float32": "f4",
    "float64": "f8",
}


_PLY_GENERATED_AT_RE = re.compile(
    r"^(comment generated_at:.*?)"
    r"(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"[T ](?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?"
    r"(?:[+-](?:[01]\d|2[0-3]):?[0-5]\d|Z)?\Z"
)


def _normalise_ply_header_lines(lines: list[str]) -> list[str]:
    """Normalise only KiCad's `comment generated_at:` ISO timestamp line in PLY headers,
    keeping all other comments, format declarations, elements, and properties exact."""
    return [
        _PLY_GENERATED_AT_RE.sub(r"\1<DATE>", line)
        if line.startswith("comment generated_at:")
        else line
        for line in lines
    ]


def compare_binary_ply(eb: bytes, gb: bytes) -> str | None:
    end = b"end_header\n"
    ie, ig = eb.find(end), gb.find(end)
    if ig < 0:
        return "not a PLY file"
    if ie < 0:
        return "content differs"
    he, hg = eb[: ie + len(end)], gb[: ig + len(end)]
    header = he.decode("ascii", "replace").splitlines()
    if he != hg:
        try:
            he_txt = he.decode("ascii")
            hg_txt = hg.decode("ascii")
        except UnicodeDecodeError:
            return "PLY header differs"
        if (b"\r\n" in he) != (b"\r\n" in hg) or _normalise_ply_header_lines(
            he_txt.splitlines()
        ) != _normalise_ply_header_lines(hg_txt.splitlines()):
            return "PLY header differs"
    order = "<" if any("binary_little_endian" in line for line in header) else ">"
    be, bg = eb[len(he) :], gb[len(hg) :]
    if len(be) != len(bg):
        return f"PLY body of {len(be)} bytes expected, got {len(bg)}"
    # Fixed-size elements are compared field by field, floats within noise; the rest exactly.
    off, elems, cur = 0, [], None
    for line in header:
        w = line.split()
        if w[:1] == ["element"]:
            cur = [w[1], int(w[2]), []]
            elems.append(cur)
        elif w[:1] == ["property"] and cur is not None:
            cur[2].append(
                None if w[1] == "list" else (w[-1], order + _PLY_TYPES.get(w[1], "u1"))
            )
    for name, count, props in elems:
        if (
            None in props
        ):  # a list property: the rest of the body is compared byte for byte
            return None if be[off:] == bg[off:] else f"PLY {name} data differs"
        dt = np.dtype(props)
        n = dt.itemsize * count
        a, b = np.frombuffer(be, dt, count, off), np.frombuffer(bg, dt, count, off)
        for f, _ in props:
            if a[f].dtype.kind == "f":
                if not _close(a[f], b[f]):
                    return f"PLY {name} {f} differs"
            elif not np.array_equal(a[f], b[f]):
                return f"PLY {name} {f} differs"
        off += n
    return None if be[off:] == bg[off:] else "PLY data differs"


# ---------- ASCII STL / PLY / VRML ----------
_PLY_FLOAT_TYPES = frozenset({"float", "double", "float32", "float64"})
_INT_RE = re.compile(r"[-+]?[0-9]+\Z")
_FLOAT_TOKEN = re.compile(
    r"[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][-+]?[0-9]+)?\Z"
)


def _parse_ascii_float(tok: str) -> float | None:
    """Strictly parse an ASCII decimal or scientific-notation float token, rejecting
    Python-specific numeric separators (e.g. `1_0_0`) and non-finite literals."""
    if not _FLOAT_TOKEN.match(tok):
        return None
    val = float(tok)
    return val if math.isfinite(val) else None


def compare_ascii_stl(expected: str, got: str) -> str | None:
    """Compare ASCII STL meshes structurally: exact headers/keywords, float tolerance on
    parsed normal and vertex coordinates only."""
    el = [line.strip() for line in expected.splitlines() if line.strip()]
    gl = [line.strip() for line in got.splitlines() if line.strip()]
    if not el or not el[0].startswith("solid"):
        return "content differs"
    if not gl or not gl[0].startswith("solid"):
        return "not an ASCII STL file"
    if len(el) != len(gl):
        return f"ASCII STL: {len(el)} lines expected, got {len(gl)}"
    for i, (a, b) in enumerate(zip(el, gl), 1):
        if a == b:
            continue
        wa, wb = a.split(), b.split()
        if (
            len(wa) == 5
            and wa[:2] == ["facet", "normal"]
            and wb[:2] == ["facet", "normal"]
            and len(wb) == 5
        ):
            fa = [_parse_ascii_float(x) for x in wa[2:]]
            fb = [_parse_ascii_float(x) for x in wb[2:]]
            if any(x is None for x in fa) or any(x is None for x in fb):
                return f"ASCII STL line {i}: invalid normal"
            if all(_close_scalar(x, y) for x, y in zip(fa, fb)):  # type: ignore[arg-type]
                continue
        elif len(wa) == 4 and wa[0] == "vertex" and wb[0] == "vertex" and len(wb) == 4:
            fa = [_parse_ascii_float(x) for x in wa[1:]]
            fb = [_parse_ascii_float(x) for x in wb[1:]]
            if any(x is None for x in fa) or any(x is None for x in fb):
                return f"ASCII STL line {i}: invalid vertex"
            if all(_close_scalar(x, y) for x, y in zip(fa, fb)):  # type: ignore[arg-type]
                continue
        return f"ASCII STL line {i}: expected {a[:120]!r}, got {b[:120]!r}"
    return None


def compare_ascii_ply(expected: str, got: str) -> str | None:
    """Compare ASCII PLY meshes by parsing their declared element/property schema: float
    properties allow coordinate rounding, while headers, integers and list counts match exact."""
    el = expected.splitlines()
    gl = got.splitlines()
    try:
        ie = el.index("end_header")
    except ValueError:
        return "content differs"
    try:
        ig = gl.index("end_header")
    except ValueError:
        return "not an ASCII PLY file"
    he, hg = el[: ie + 1], gl[: ig + 1]
    if _normalise_ply_header_lines(he) != _normalise_ply_header_lines(hg):
        return "PLY header differs"
    if not any("format ascii" in line for line in he):
        return "not an ASCII PLY file"
    elems: list[tuple[str, int, list]] = []
    cur = None
    for line in he:
        w = line.split()
        if w[:1] == ["element"] and len(w) == 3:
            cur = (w[1], int(w[2]), [])
            elems.append(cur)
        elif w[:1] == ["property"] and cur is not None:
            if len(w) >= 5 and w[1] == "list":
                cur[2].append(("list", w[2], w[3], w[4]))
            elif len(w) >= 3:
                cur[2].append(("scalar", w[1], w[-1]))
    be = [line.strip() for line in el[ie + 1 :] if line.strip()]
    bg = [line.strip() for line in gl[ig + 1 :] if line.strip()]
    if len(be) != len(bg):
        return f"PLY body: {len(be)} rows expected, got {len(bg)}"
    row_idx = 0
    for name, count, props in elems:
        if row_idx + count > len(be):
            return f"PLY {name}: truncated"
        for r in range(count):
            ta = be[row_idx].split()
            tb = bg[row_idx].split()
            row_idx += 1
            if ta == tb:
                continue
            if len(ta) != len(tb):
                return f"PLY {name} row {r}: expected {len(ta)} values, got {len(tb)}"
            pos = 0
            for prop in props:
                if prop[0] == "scalar":
                    _, ptype, pname = prop
                    if pos >= len(ta):
                        return f"PLY {name} {pname} row {r}: missing value"
                    xa, xb = ta[pos], tb[pos]
                    pos += 1
                    if xa == xb:
                        continue
                    if ptype in _PLY_FLOAT_TYPES:
                        fa = _parse_ascii_float(xa)
                        fb = _parse_ascii_float(xb)
                        if fa is not None and fb is not None and _close_scalar(fa, fb):
                            continue
                    return f"PLY {name} {pname} row {r}: expected {xa!r}, got {xb!r}"
                else:
                    _, _ctype, itype, pname = prop
                    if pos >= len(ta):
                        return f"PLY {name} {pname} row {r}: missing list count"
                    ca, cb = ta[pos], tb[pos]
                    pos += 1
                    if not (_INT_RE.match(ca) and _INT_RE.match(cb)) or ca != cb:
                        return f"PLY {name} {pname} row {r}: list count {ca!r} expected, got {cb!r}"
                    n_items = int(ca)
                    if pos + n_items > len(ta):
                        return f"PLY {name} {pname} row {r}: truncated list"
                    for _ in range(n_items):
                        xa, xb = ta[pos], tb[pos]
                        pos += 1
                        if xa == xb:
                            continue
                        if itype in _PLY_FLOAT_TYPES:
                            fa = _parse_ascii_float(xa)
                            fb = _parse_ascii_float(xb)
                            if (
                                fa is not None
                                and fb is not None
                                and _close_scalar(fa, fb)
                            ):
                                continue
                        return (
                            f"PLY {name} {pname} row {r}: expected {xa!r}, got {xb!r}"
                        )
            if pos != len(ta):
                return f"PLY {name} row {r}: trailing tokens"
    if row_idx != len(be):
        return "PLY trailing data differs"
    return None


_VRML_HEADER = re.compile(
    r"^\ufeff?#VRML V2\.0 utf8(?:[ \t][^\r\n]*)?(?:\r\n|\n|\r|\Z)"
)
_VRML_TOKEN = re.compile(r'#[^\r\n]*|"(?:\\[\s\S]|[^"\\])*"|"|[\[\]{}]|[^\s,#\[\]{}"]+')
_VRML_COORD_FIELDS = frozenset(
    {
        "point",
        "vector",
        "translation",
        "rotation",
        "scale",
        "scaleOrientation",
        "center",
    }
)


def _strip_vrml_header(text: str) -> str | None:
    """Validate the mandatory line-1 `#VRML V2.0 utf8` header (allowing an optional
    UTF-8 BOM and optional trailing whitespace/comment on line 1) and return the body
    after line 1, or None if the header is missing or invalid."""
    m = _VRML_HEADER.match(text)
    if not m:
        return None
    return text[m.end() :]


def _vrml_tokens(text: str) -> list[tuple[str, bool]] | None:
    """Tokenise VRML 2.0 text (ignoring comments and comma separators) and tag each token
    with whether it belongs to a typed coordinate/transform field. Returns None on
    unterminated quoted strings."""
    raw = [t for t in _VRML_TOKEN.findall(text) if not t.startswith("#")]
    out: list[tuple[str, bool]] = []
    # Track nesting of {...} and [...] and whether we are inside a coordinate field.
    in_field: str | None = None
    in_coord_list = 0
    brace_stack: list[str | None] = []
    for tok in raw:
        if tok == '"':
            return None
        if tok == "{":
            brace_stack.append(in_field)
            in_field = None
            out.append((tok, False))
            continue
        if tok == "}":
            in_field = brace_stack.pop() if brace_stack else None
            out.append((tok, False))
            continue
        if tok == "[":
            if in_field in _VRML_COORD_FIELDS:
                in_coord_list += 1
            out.append((tok, False))
            continue
        if tok == "]":
            if in_coord_list > 0:
                in_coord_list -= 1
                if in_coord_list == 0:
                    in_field = None
            out.append((tok, False))
            continue
        is_num = bool(_FLOAT_TOKEN.match(tok))
        if in_coord_list > 0:
            out.append((tok, is_num))
        elif in_field in _VRML_COORD_FIELDS and is_num:
            out.append((tok, True))
        else:
            if not is_num and not tok.startswith('"'):
                in_field = tok
            out.append((tok, False))
    return out


def compare_vrml(expected: str, got: str) -> str | None:
    """Compare VRML 2.0 files structurally: exact node/field/index tokens, float coordinate
    tolerance strictly inside typed geometry coordinate and transform fields."""
    ebody = _strip_vrml_header(expected)
    if ebody is None:
        return "content differs"
    gbody = _strip_vrml_header(got)
    if gbody is None:
        return "not a VRML 2.0 file"
    ea = _vrml_tokens(ebody)
    ga = _vrml_tokens(gbody)
    if ea is None:
        return "content differs"
    if ga is None:
        return "invalid VRML file (unterminated string)"
    if len(ea) != len(ga):
        return f"VRML: {len(ea)} tokens expected, got {len(ga)}"
    for i, ((ta, is_coord_a), (tb, is_coord_b)) in enumerate(zip(ea, ga)):
        if ta == tb:
            continue
        if is_coord_a and is_coord_b:
            try:
                if _close_scalar(float(ta), float(tb)):
                    continue
            except ValueError:
                pass
        return f"VRML token {i}: expected {ta!r}, got {tb!r}"
    return None


# ---------- 3D PDF ----------
_PDF_WS = b" \t\r\n\x0c\x00"
_PDF_DELIMS = b"()<>[]{}/%"
_PDF_VOLATILE_KEYS = frozenset({"/CreationDate", "/ModDate", "/Title", "/ID"})
_PDF_DATE_VAL = re.compile(rb"^D:\d{14}(?:[+-]\d{2}'\d{2}'?|Z)?$")
_PDF_XMP_DATE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[+-]\d{2}:?\d{2}|Z)?"
)
_PDF_XMP_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


@dataclass(frozen=True)
class _PdfRef:
    num: int
    gen: int


@dataclass(frozen=True)
class _PdfName:
    value: str


@dataclass(frozen=True)
class _PdfStream:
    info: dict
    data: bytes
    length_valid: bool = True


class _PdfParseError(ValueError):
    pass


def _pdf_skip_ws(data: bytes, i: int) -> int:
    n = len(data)
    while i < n:
        c = data[i]
        if c in _PDF_WS:
            i += 1
        elif c == 0x25:  # '%' comment
            i += 1
            while i < n and data[i] not in (0x0A, 0x0D):
                i += 1
        else:
            break
    return i


def _pdf_read_literal_string(data: bytes, i: int) -> tuple[bytes, int]:
    """Read a PDF literal string starting at '('."""
    n = len(data)
    i += 1
    depth = 1
    out = bytearray()
    while i < n and depth > 0:
        c = data[i]
        if c == 0x5C:  # backslash escape
            i += 1
            if i >= n:
                break
            e = data[i]
            if e == 0x6E:  # \n
                out.append(0x0A)
                i += 1
            elif e == 0x72:  # \r
                out.append(0x0D)
                i += 1
            elif e == 0x74:  # \t
                out.append(0x09)
                i += 1
            elif e == 0x62:  # \b
                out.append(0x08)
                i += 1
            elif e == 0x66:  # \f
                out.append(0x0C)
                i += 1
            elif e in (0x28, 0x29, 0x5C):  # \( \) \\
                out.append(e)
                i += 1
            elif e == 0x0D:  # line continuation \\\r or \\\r\n
                i += 1
                if i < n and data[i] == 0x0A:
                    i += 1
            elif e == 0x0A:  # line continuation \\\n
                i += 1
            elif 0x30 <= e <= 0x37:  # octal \ddd (1-3 digits)
                val = e - 0x30
                i += 1
                for _ in range(2):
                    if i < n and 0x30 <= data[i] <= 0x37:
                        val = val * 8 + (data[i] - 0x30)
                        i += 1
                    else:
                        break
                out.append(val & 0xFF)
            else:
                out.append(e)
                i += 1
        elif c == 0x28:  # '('
            depth += 1
            out.append(c)
            i += 1
        elif c == 0x29:  # ')'
            depth -= 1
            if depth > 0:
                out.append(c)
            i += 1
        elif c == 0x0D:  # PDF normalizes bare CR / CRLF in literal strings to LF
            out.append(0x0A)
            i += 1
            if i < n and data[i] == 0x0A:
                i += 1
        else:
            out.append(c)
            i += 1
    if depth != 0:
        raise _PdfParseError("unterminated PDF literal string")
    return bytes(out), i


def _pdf_read_hex_string(data: bytes, i: int) -> tuple[bytes, int]:
    """Read a PDF hex string starting at '<' (not '<<')."""
    end = data.find(b">", i + 1)
    if end < 0:
        raise _PdfParseError("unterminated PDF hex string")
    hex_digits = re.sub(rb"\s+", b"", data[i + 1 : end])
    if len(hex_digits) % 2 == 1:
        hex_digits += b"0"
    try:
        return bytes.fromhex(hex_digits.decode("ascii")), end + 1
    except ValueError as exc:
        raise _PdfParseError("invalid PDF hex string") from exc


def _pdf_read_name(data: bytes, i: int) -> tuple[_PdfName, int]:
    """Read a PDF name token starting at '/'."""
    n = len(data)
    j = i + 1
    while j < n and data[j] not in _PDF_WS and data[j] not in _PDF_DELIMS:
        j += 1
    raw = data[i + 1 : j]
    # Decode #XX hex escapes in PDF names
    decoded = re.sub(rb"#([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]), raw)
    return _PdfName("/" + decoded.decode("latin1")), j


def _pdf_read_token(data: bytes, i: int) -> tuple[bytes, int]:
    n = len(data)
    j = i
    while j < n and data[j] not in _PDF_WS and data[j] not in _PDF_DELIMS:
        j += 1
    return data[i:j], j


_PDF_NUM_RE = re.compile(rb"[+-]?(?:\d+\.\d*|\.\d+|\d+)\Z")
_PDF_MAX_NUM_LEN = 64
_PDF_MAX_DEPTH = 256
_PDF_WS_COMMENT = rb"(?:[ \t\r\n\x0c\x00]|%[^\r\n]*[\r\n])+"


def _pdf_parse_value(data: bytes, i: int, depth: int = 0):
    """Parse one PDF value starting at/after index i; returns (value, next_index)."""
    if depth > _PDF_MAX_DEPTH:
        raise _PdfParseError("PDF nesting depth limit exceeded")
    i = _pdf_skip_ws(data, i)
    n = len(data)
    if i >= n:
        raise _PdfParseError("unexpected EOF in PDF")
    c = data[i]
    if c == 0x28:  # '('
        return _pdf_read_literal_string(data, i)
    if c == 0x3C:  # '<' or '<<'
        if i + 1 < n and data[i + 1] == 0x3C:
            i += 2
            d: dict[str, object] = {}
            while True:
                i = _pdf_skip_ws(data, i)
                if i + 1 < n and data[i : i + 2] == b">>":
                    return d, i + 2
                if i >= n:
                    raise _PdfParseError("unterminated PDF dictionary")
                if data[i] != 0x2F:
                    raise _PdfParseError(f"expected PDF name key at {i}")
                k, i = _pdf_read_name(data, i)
                v, i = _pdf_parse_value(data, i, depth + 1)
                d[k.value] = v
        return _pdf_read_hex_string(data, i)
    if c == 0x5B:  # '['
        i += 1
        arr = []
        while True:
            i = _pdf_skip_ws(data, i)
            if i < n and data[i] == 0x5D:
                return arr, i + 1
            if i >= n:
                raise _PdfParseError("unterminated PDF array")
            v, i = _pdf_parse_value(data, i, depth + 1)
            arr.append(v)
    if c == 0x2F:  # '/'
        return _pdf_read_name(data, i)
    tok, j = _pdf_read_token(data, i)
    if not tok:
        raise _PdfParseError(f"unexpected PDF byte {data[i : i + 1]!r} at {i}")
    if tok == b"true":
        return True, j
    if tok == b"false":
        return False, j
    if tok == b"null":
        return None, j
    # Check for indirect reference: N G R (strict bounded digits only)
    if tok.isdigit() and len(tok) <= _PDF_MAX_NUM_LEN:
        k1 = _pdf_skip_ws(data, j)
        tok2, k2 = _pdf_read_token(data, k1)
        if tok2.isdigit() and len(tok2) <= _PDF_MAX_NUM_LEN:
            k3 = _pdf_skip_ws(data, k2)
            tok3, k4 = _pdf_read_token(data, k3)
            if tok3 == b"R":
                return _PdfRef(int(tok), int(tok2)), k4
        return int(tok), j
    # Strict PDF numeric syntax only (no scientific notation, Infinity, or NaN)
    if len(tok) <= _PDF_MAX_NUM_LEN and _PDF_NUM_RE.fullmatch(tok):
        dec = Decimal(tok.decode("ascii"))
        if dec == dec.to_integral_value():
            return int(dec), j
        return dec, j
    return _PdfName(tok.decode("latin1")), j


_PDF_INDIRECT_INT_RE = re.compile(
    rb"(?:^|[\r\n])[ \t\x00]*"
    rb"(\d{1,18})"
    + _PDF_WS_COMMENT
    + rb"(\d{1,18})"
    + _PDF_WS_COMMENT
    + rb"obj"
    + _PDF_WS_COMMENT
    + rb"(\d{1,18})"
    + _PDF_WS_COMMENT
    + rb"endobj\b"
)
_PDF_MAX_XREF_CHAIN = 256


def _pdf_index_indirect_ints(data: bytes) -> dict[tuple[int, int], int]:
    """Pre-index all indirect integer objects `(num, gen) -> int` in one linear pass,
    retaining the last occurrence of each `(num, gen)`."""
    index: dict[tuple[int, int], int] = {}
    for m in _PDF_INDIRECT_INT_RE.finditer(data):
        index[(int(m.group(1)), int(m.group(2)))] = int(m.group(3))
    return index


def _pdf_resolve_indirect_length(
    data: bytes,
    ref: _PdfRef,
    cache: dict[tuple[int, int], int] | None = None,
) -> int | None:
    if cache is not None:
        return cache.get((ref.num, ref.gen))
    return _pdf_index_indirect_ints(data).get((ref.num, ref.gen))


def _zlib_decompress_bounded(
    buf: bytes, max_bytes: int = MAX_DECOMPRESSED_BYTES
) -> bytes:
    """Decompress a zlib stream with a hard upper bound on output size."""
    dec = zlib.decompressobj()
    out = dec.decompress(buf, max_bytes + 1)
    if len(out) > max_bytes or dec.unconsumed_tail:
        raise _PdfParseError("PDF stream exceeds maximum decoded size")
    tail = dec.flush(max_bytes + 1 - len(out))
    if len(out) + len(tail) > max_bytes:
        raise _PdfParseError("PDF stream exceeds maximum decoded size")
    return out + tail


def _pdf_unpredict(
    raw: bytes, parms: dict, max_bytes: int = MAX_DECOMPRESSED_BYTES
) -> bytes:
    """Undo TIFF (2) or PNG (10-15) predictors on FlateDecode stream data.
    Raises _PdfParseError on unsupported or malformed predictor parameters so callers
    never strip /Filter or /DecodeParms from undecoded stream data."""
    pred = parms.get("/Predictor", 1)
    if not isinstance(pred, int):
        raise _PdfParseError(f"invalid PDF predictor {pred!r}")
    if pred == 1:
        return raw
    if not raw:
        return b""
    cols = parms.get("/Columns", 1)
    colors = parms.get("/Colors", 1)
    bpc = parms.get("/BitsPerComponent", 8)
    if not all(isinstance(x, int) and x > 0 for x in (cols, colors, bpc)):
        raise _PdfParseError("invalid PDF predictor geometry")
    bpp = max(1, (colors * bpc + 7) // 8)
    row_bytes = (cols * colors * bpc + 7) // 8
    if row_bytes <= 0 or row_bytes > len(raw) or row_bytes > max_bytes:
        raise _PdfParseError("invalid PDF predictor row size")
    if pred == 2:
        # TIFF Predictor 2: horizontal differencing per row
        if bpc not in (8, 16) or len(raw) % row_bytes != 0:
            raise _PdfParseError("unsupported or malformed TIFF predictor stream")
        out = bytearray()
        if bpc == 8:
            for off in range(0, len(raw), row_bytes):
                row = bytearray(raw[off : off + row_bytes])
                for x in range(colors, row_bytes):
                    row[x] = (row[x] + row[x - colors]) & 0xFF
                out.extend(row)
        else:
            step = colors * 2
            for off in range(0, len(raw), row_bytes):
                row = bytearray(raw[off : off + row_bytes])
                for x in range(step, row_bytes, 2):
                    cur = (row[x] << 8) | row[x + 1]
                    prev = (row[x - step] << 8) | row[x - step + 1]
                    val = (cur + prev) & 0xFFFF
                    row[x] = (val >> 8) & 0xFF
                    row[x + 1] = val & 0xFF
                out.extend(row)
        return bytes(out)
    if 10 <= pred <= 15:
        stride = row_bytes + 1
        if stride > len(raw) or len(raw) % stride != 0:
            raise _PdfParseError("malformed PNG predictor stream length")
        out = bytearray()
        prev = bytearray(row_bytes)
        for off in range(0, len(raw), stride):
            filt = raw[off]
            row = bytearray(raw[off + 1 : off + stride])
            if filt == 1:
                for x in range(bpp, row_bytes):
                    row[x] = (row[x] + row[x - bpp]) & 0xFF
            elif filt == 2:
                for x in range(row_bytes):
                    row[x] = (row[x] + prev[x]) & 0xFF
            elif filt == 3:
                for x in range(row_bytes):
                    left = row[x - bpp] if x >= bpp else 0
                    row[x] = (row[x] + ((left + prev[x]) >> 1)) & 0xFF
            elif filt == 4:
                for x in range(row_bytes):
                    a = row[x - bpp] if x >= bpp else 0
                    b = prev[x]
                    c = prev[x - bpp] if x >= bpp else 0
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                    row[x] = (row[x] + pr) & 0xFF
            elif filt != 0:
                raise _PdfParseError(f"unknown PNG predictor filter {filt}")
            out.extend(row)
            prev = row
        return bytes(out)
    raise _PdfParseError(f"unsupported PDF predictor {pred}")


def _a85_decode_bounded(buf: bytes, max_bytes: int = MAX_DECOMPRESSED_BYTES) -> bytes:
    """Decode Adobe ASCII85 while checking `'z'` 4x zero-block expansion BEFORE decoding."""
    stripped = re.sub(rb"\s+", b"", buf)
    if stripped.startswith(b"<~"):
        stripped = stripped[2:]
    end = stripped.find(b"~>")
    if end >= 0:
        stripped = stripped[:end]
    z_count = stripped.count(b"z")
    other = len(stripped) - z_count
    est = 4 * z_count + (other * 4) // 5
    if est > max_bytes:
        raise _PdfParseError("PDF stream exceeds maximum decoded size")
    out = base64.a85decode(stripped, adobe=False)
    if len(out) > max_bytes:
        raise _PdfParseError("PDF stream exceeds maximum decoded size")
    return out


def _pdf_decode_stream(
    info: dict,
    raw: bytes,
    objects: dict,
    max_bytes: int = MAX_DECOMPRESSED_BYTES,
) -> tuple[bytes, bool]:
    """Decode standard lossless PDF stream filters with bounded output size; returns
    (bytes, decoded_all). Raises _PdfParseError if a stream exceeds `max_bytes`."""
    filt = info.get("/Filter")
    if filt is None:
        if len(raw) > max_bytes:
            raise _PdfParseError("PDF stream exceeds maximum decoded size")
        return raw, True
    if isinstance(filt, _PdfRef):
        filt = objects.get((filt.num, filt.gen))
    filters = filt if isinstance(filt, list) else [filt]
    parms = info.get("/DecodeParms")
    if isinstance(parms, _PdfRef):
        parms = objects.get((parms.num, parms.gen))
    parms_list = parms if isinstance(parms, list) else [parms] * len(filters)
    if len(parms_list) < len(filters):
        parms_list = list(parms_list) + [None] * (len(filters) - len(parms_list))
    buf = raw
    for f, p in zip(filters, parms_list):
        if isinstance(f, _PdfRef):
            f = objects.get((f.num, f.gen))
        if isinstance(p, _PdfRef):
            p = objects.get((p.num, p.gen))
        name = f.value if isinstance(f, _PdfName) else str(f)
        try:
            if name in ("/FlateDecode", "/Fl"):
                buf = _zlib_decompress_bounded(buf, max_bytes=max_bytes)
                if isinstance(p, dict):
                    buf = _pdf_unpredict(buf, p, max_bytes=max_bytes)
            elif name in ("/ASCIIHexDecode", "/AHx"):
                cleaned = re.sub(rb"\s+", b"", buf.split(b">", 1)[0])
                if len(cleaned) // 2 > max_bytes:
                    raise _PdfParseError("PDF stream exceeds maximum decoded size")
                if len(cleaned) % 2 == 1:
                    cleaned += b"0"
                buf = bytes.fromhex(cleaned.decode("ascii"))
            elif name in ("/ASCII85Decode", "/A85"):
                buf = _a85_decode_bounded(buf, max_bytes=max_bytes)
            else:
                return raw, False
        except _PdfParseError as exc:
            if "maximum decoded size" in str(exc):
                raise
            return raw, False
        except Exception:  # noqa: BLE001
            return raw, False
    return buf, True


def _pdf_parse_xref_stream(
    stm: _PdfStream,
    objects: dict[tuple[int, int], object],
    xref_state: dict[int, tuple[str, int, object, int]],
    xref_entries: int,
    xref_budget: list[int],
    xseq: int,
) -> int:
    """Decode and apply a PDF 1.5+ `/Type /XRef` cross-reference stream (ISO 32000-1
    §7.5.8) into `xref_state`, returning the updated total xref entry count."""
    if not stm.data:
        return xref_entries
    w = stm.info.get("/W")
    if not (
        isinstance(w, list)
        and len(w) == 3
        and all(
            isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 8 for x in w
        )
    ):
        return xref_entries
    w1, w2, w3 = w
    entry_size = w1 + w2 + w3
    if entry_size <= 0:
        return xref_entries
    decoded, ok = _pdf_decode_stream(
        stm.info, stm.data, objects, max_bytes=xref_budget[0]
    )
    if not ok:
        raise _PdfParseError("cannot decode PDF /XRef stream")
    xref_budget[0] -= len(decoded)
    if xref_budget[0] < 0:
        raise _PdfParseError("PDF /XRef streams exceed maximum decoded size")
    if len(decoded) < entry_size:
        return xref_entries
    idx_arr = stm.info.get("/Index")
    subsections: list[tuple[int, int]] = []
    if (
        isinstance(idx_arr, list)
        and len(idx_arr) >= 2
        and len(idx_arr) % 2 == 0
        and all(
            isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in idx_arr
        )
    ):
        for k in range(0, len(idx_arr), 2):
            subsections.append((idx_arr[k], idx_arr[k + 1]))
    else:
        size_val = stm.info.get("/Size")
        if (
            isinstance(size_val, int)
            and not isinstance(size_val, bool)
            and size_val >= 0
        ):
            subsections.append((0, size_val))
    pos = 0
    for first_obj, cnt in subsections:
        xref_entries += cnt
        if xref_entries > _PDF_MAX_NODES:
            raise _PdfParseError("PDF xref table exceeds entry limit")
        for idx in range(cnt):
            if pos + entry_size > len(decoded):
                return xref_entries
            f1 = int.from_bytes(decoded[pos : pos + w1], "big") if w1 else 1
            pos += w1
            f2 = int.from_bytes(decoded[pos : pos + w2], "big") if w2 else 0
            pos += w2
            f3 = int.from_bytes(decoded[pos : pos + w3], "big") if w3 else 0
            pos += w3
            obj_num = first_obj + idx
            if f1 == 0:
                xref_state[obj_num] = ("f", f3, None, xseq)
            elif f1 == 1:
                xref_state[obj_num] = ("n", f3, f2, xseq)
            elif f1 == 2:
                xref_state[obj_num] = ("c", 0, (f2, f3), xseq)
            else:
                # Per ISO 32000-1 §7.5.8.3, unknown entry types resolve to null.
                xref_state[obj_num] = ("f", 0, None, xseq)
    return xref_entries


def _parse_pdf(data: bytes) -> tuple[dict[tuple[int, int], object], dict[str, object]]:
    """Parse a PDF byte stream into (indirect_objects, trailer_dict), handling classic xref
    tables, incremental updates, startxref /Prev chains, xref streams, and PDF 1.5+ object
    streams (/ObjStm)."""
    head_pos = data.find(b"%PDF-")
    if head_pos < 0 or head_pos > 1024:
        raise _PdfParseError("missing %PDF- header")
    objects: dict[tuple[int, int], object] = {}
    obj_seq: dict[tuple[int, int], int] = {}
    obj_by_offset: dict[tuple[int, int, int], object] = {}
    trailer: dict[str, object] = {}
    xref_state: dict[int, tuple[str, int, object, int]] = {}
    classic_xrefs: dict[
        int, tuple[dict[int, tuple[str, int, object]], dict[str, object], int]
    ] = {}
    classic_xref_valid: dict[int, bool] = {}
    xref_streams: dict[int, tuple[_PdfStream, int]] = {}
    indirect_ints: dict[tuple[int, int], int] | None = None
    last_startxref: int | None = None
    last_startxref_pos = -1
    last_startxref_end = -1
    last_xref_or_trailer_pos = -1
    xref_entries = 0
    xref_budget = [MAX_DECOMPRESSED_BYTES]
    seq = 0
    i = head_pos
    n = len(data)
    while i < n:
        i = _pdf_skip_ws(data, i)
        if i >= n:
            break
        # Standalone classic trailer dictionary
        if data.startswith(b"trailer", i) and (
            i + 7 >= n or data[i + 7] in _PDF_WS or data[i + 7] in _PDF_DELIMS
        ):
            tpos = i
            j = _pdf_skip_ws(data, i + 7)
            if j + 1 < n and data[j : j + 2] == b"<<":
                td, i = _pdf_parse_value(data, j)
                if isinstance(td, dict):
                    last_xref_or_trailer_pos = max(last_xref_or_trailer_pos, tpos)
                continue
            i += 7
            continue
        # Parse classic xref tables to track free ('f') vs in-use ('n') object entries
        if data.startswith(b"xref", i) and (i + 4 >= n or data[i + 4] in _PDF_WS):
            xref_pos = i
            seq += 1
            xref_seq = seq
            sec_entries: dict[int, tuple[str, int, object]] = {}
            had_bad_entry = False
            j = _pdf_skip_ws(data, i + 4)
            while j < n:
                j = _pdf_skip_ws(data, j)
                if j >= n or data.startswith(b"trailer", j):
                    break
                tok_first, j1 = _pdf_read_token(data, j)
                k1 = _pdf_skip_ws(data, j1)
                tok_cnt, j2 = _pdf_read_token(data, k1)
                if not (
                    tok_first.isdigit()
                    and tok_cnt.isdigit()
                    and len(tok_first) <= _PDF_MAX_NUM_LEN
                    and len(tok_cnt) <= _PDF_MAX_NUM_LEN
                ):
                    had_bad_entry = True
                    break
                first_obj = int(tok_first)
                cnt = int(tok_cnt)
                xref_entries += cnt
                if xref_entries > _PDF_MAX_NODES:
                    raise _PdfParseError("PDF xref table exceeds entry limit")
                j = j2
                bad_entry = False
                for idx in range(cnt):
                    j = _pdf_skip_ws(data, j)
                    t_off, j = _pdf_read_token(data, j)
                    j = _pdf_skip_ws(data, j)
                    t_gen, j = _pdf_read_token(data, j)
                    j = _pdf_skip_ws(data, j)
                    t_flag, j = _pdf_read_token(data, j)
                    if not (
                        t_off.isdigit()
                        and t_gen.isdigit()
                        and len(t_off) <= _PDF_MAX_NUM_LEN
                        and len(t_gen) <= _PDF_MAX_NUM_LEN
                        and t_flag in (b"f", b"n")
                    ):
                        bad_entry = True
                        break
                    sec_entries[first_obj + idx] = (
                        "f" if t_flag == b"f" else "n",
                        int(t_gen),
                        None if t_flag == b"f" else int(t_off),
                    )
                if bad_entry:
                    had_bad_entry = True
                    break
            td_dict: dict[str, object] = {}
            has_trailer = False
            j = _pdf_skip_ws(data, j)
            if not data.startswith(b"trailer", j):
                had_bad_entry = True
                nxt = data.find(b"trailer", j)
                j = nxt if nxt >= 0 else n
            if j < n and data.startswith(b"trailer", j):
                tj = _pdf_skip_ws(data, j + 7)
                if tj + 1 < n and data[tj : tj + 2] == b"<<":
                    parsed_td, i = _pdf_parse_value(data, tj)
                    if isinstance(parsed_td, dict):
                        td_dict = parsed_td
                        has_trailer = True
                else:
                    i = j + 7
            else:
                i = n
            classic_xrefs[xref_pos] = (sec_entries, td_dict, xref_seq)
            classic_xref_valid[xref_pos] = not had_bad_entry and has_trailer
            last_xref_or_trailer_pos = max(last_xref_or_trailer_pos, xref_pos)
            continue
        if data.startswith(b"startxref", i) and (i + 9 >= n or data[i + 9] in _PDF_WS):
            sx_pos = i
            j = _pdf_skip_ws(data, i + 9)
            sx_tok, i = _pdf_read_token(data, j)
            if sx_tok.isdigit() and len(sx_tok) <= _PDF_MAX_NUM_LEN:
                last_startxref = int(sx_tok)
                last_startxref_pos = sx_pos
                last_startxref_end = i
            continue
        # Indirect object: N G obj ... endobj
        obj_start = i
        tok1, j1 = _pdf_read_token(data, i)
        if tok1.isdigit():
            k1 = _pdf_skip_ws(data, j1)
            tok2, j2 = _pdf_read_token(data, k1)
            if tok2.isdigit():
                k2 = _pdf_skip_ws(data, j2)
                tok3, j3 = _pdf_read_token(data, k2)
                if tok3 == b"obj":
                    if len(tok1) > _PDF_MAX_NUM_LEN or len(tok2) > _PDF_MAX_NUM_LEN:
                        raise _PdfParseError("PDF object number exceeds maximum length")
                    obj_num, gen_num = int(tok1), int(tok2)
                    val, pos = _pdf_parse_value(data, j3)
                    pos = _pdf_skip_ws(data, pos)
                    if isinstance(val, dict) and data.startswith(b"stream", pos):
                        spos = pos + 6
                        if spos < n and data[spos] == 0x0D:
                            spos += 1
                            if spos < n and data[spos] == 0x0A:
                                spos += 1
                        elif spos < n and data[spos] == 0x0A:
                            spos += 1
                        length = val.get("/Length")
                        if isinstance(length, _PdfRef):
                            if indirect_ints is None:
                                indirect_ints = _pdf_index_indirect_ints(data)
                            length = _pdf_resolve_indirect_length(
                                data, length, cache=indirect_ints
                            )
                        raw_stream = None
                        length_valid = False
                        if (
                            isinstance(length, int)
                            and not isinstance(length, bool)
                            and length >= 0
                            and spos + length <= n
                        ):
                            after = spos + length
                            check = after
                            if check + 1 < n and data[check : check + 2] == b"\r\n":
                                check += 2
                            elif check < n and data[check] in (0x0D, 0x0A):
                                check += 1
                            if data.startswith(b"endstream", check):
                                raw_stream = data[spos:after]
                                length_valid = True
                                pos = check + 9
                        if raw_stream is None:
                            es = data.find(b"endstream", spos)
                            if es < 0:
                                raise _PdfParseError(
                                    f"unterminated stream in object {obj_num} {gen_num}"
                                )
                            raw_stream = data[spos:es]
                            if raw_stream.endswith(b"\r\n"):
                                raw_stream = raw_stream[:-2]
                            elif raw_stream.endswith((b"\n", b"\r")):
                                raw_stream = raw_stream[:-1]
                            pos = es + 9
                        val = _PdfStream(val, raw_stream, length_valid=length_valid)
                    pos = _pdf_skip_ws(data, pos)
                    if data.startswith(b"endobj", pos):
                        pos += 6
                    seq += 1
                    objects[(obj_num, gen_num)] = val
                    obj_seq[(obj_num, gen_num)] = seq
                    obj_by_offset[(obj_num, gen_num, obj_start)] = val
                    if (
                        isinstance(val, _PdfStream)
                        and isinstance(val.info.get("/Type"), _PdfName)
                        and val.info["/Type"].value == "/XRef"
                    ):
                        xref_streams[obj_start] = (val, seq)
                        last_xref_or_trailer_pos = max(
                            last_xref_or_trailer_pos, obj_start
                        )
                    i = pos
                    continue
        # Advance past unrecognized token or delimiter
        if j1 > i:
            i = j1
        else:
            i += 1

    def _lookup_xref(off: int):
        for cand in (off, head_pos + off if head_pos else -1):
            if cand < 0 or cand >= n:
                continue
            for pos_cand in (cand, _pdf_skip_ws(data, cand)):
                if pos_cand in classic_xrefs:
                    sec_entries, td_dict, xseq = classic_xrefs[pos_cand]
                    return ("classic", pos_cand, sec_entries, td_dict, xseq)
                if pos_cand in xref_streams:
                    stm, xseq = xref_streams[pos_cand]
                    return ("stream", pos_cand, stm, stm.info, xseq)
        return None

    # Validate final startxref + %%EOF container trailer and reachable xref section/chain;
    # never fall back to recovery-mode linear object scanning.
    if last_startxref is None or last_startxref_pos <= last_xref_or_trailer_pos:
        raise _PdfParseError("PDF missing valid final startxref")
    eof_pos = last_startxref_end
    while eof_pos < n and data[eof_pos] in _PDF_WS:
        eof_pos += 1
    if not data.startswith(b"%%EOF", eof_pos):
        raise _PdfParseError("PDF missing final %%EOF marker")
    after_eof = eof_pos + 5
    while after_eof < n and data[after_eof] in _PDF_WS:
        after_eof += 1
    if after_eof != n:
        raise _PdfParseError("PDF has trailing non-whitespace data after %%EOF")
    if _lookup_xref(last_startxref) is None:
        raise _PdfParseError(
            f"PDF startxref offset {last_startxref} does not point to a valid xref section"
        )

    chain = []
    visited_xrefs: set[int] = set()
    cur_off: int | None = last_startxref
    while cur_off is not None:
        if len(chain) >= _PDF_MAX_XREF_CHAIN:
            raise _PdfParseError("PDF xref /Prev chain exceeds depth limit")
        node = _lookup_xref(cur_off)
        if node is None:
            raise _PdfParseError(
                f"PDF xref /Prev offset {cur_off} does not point to a valid xref section"
            )
        kind, real_off, _payload, td_dict, _xseq = node
        if kind == "classic" and not classic_xref_valid.get(real_off, False):
            raise _PdfParseError("malformed PDF classic xref table or missing trailer")
        if real_off in visited_xrefs:
            raise _PdfParseError("cycle in PDF xref /Prev chain")
        visited_xrefs.add(real_off)
        chain.append(node)
        prev = td_dict.get("/Prev")
        if prev is None:
            cur_off = None
        elif isinstance(prev, int) and not isinstance(prev, bool) and prev >= 0:
            cur_off = prev
        else:
            raise _PdfParseError("invalid PDF /Prev offset")
    chain_entries = 0
    for step_idx, (kind, _real_off, payload, td_dict, _xseq) in enumerate(
        reversed(chain), 1
    ):
        for k in ("/Root", "/Info"):
            if k in td_dict:
                trailer[k] = td_dict[k]
        if kind == "classic":
            sec_size = td_dict.get("/Size")
            if (
                not isinstance(sec_size, int)
                or isinstance(sec_size, bool)
                or sec_size < 1
            ):
                raise _PdfParseError("PDF trailer missing valid /Size")
            for onum, (ekind, egen, eloc) in payload.items():
                if onum >= sec_size:
                    raise _PdfParseError(
                        f"PDF xref object {onum} exceeds trailer /Size {sec_size}"
                    )
                xref_state[onum] = (ekind, egen, eloc, step_idx)
            xref_stm_off = td_dict.get("/XRefStm")
            if xref_stm_off is not None:
                if (
                    not isinstance(xref_stm_off, int)
                    or isinstance(xref_stm_off, bool)
                    or xref_stm_off < 0
                ):
                    raise _PdfParseError("invalid PDF /XRefStm offset")
                stm_node = _lookup_xref(xref_stm_off)
                if stm_node is None or stm_node[0] != "stream":
                    raise _PdfParseError(
                        f"PDF /XRefStm offset {xref_stm_off} does not point to an /XRef stream"
                    )
                if not stm_node[2].length_valid:
                    raise _PdfParseError(
                        "PDF /XRefStm stream has missing or mismatched /Length"
                    )
                chain_entries = _pdf_parse_xref_stream(
                    stm_node[2],
                    objects,
                    xref_state,
                    chain_entries,
                    xref_budget,
                    step_idx,
                )
        else:
            sec_size = td_dict.get("/Size")
            if (
                not isinstance(sec_size, int)
                or isinstance(sec_size, bool)
                or sec_size < 1
            ):
                raise _PdfParseError("PDF /XRef stream missing valid /Size")
            if not payload.length_valid:
                raise _PdfParseError(
                    "PDF /XRef stream has missing or mismatched /Length"
                )
            chain_entries = _pdf_parse_xref_stream(
                payload,
                objects,
                xref_state,
                chain_entries,
                xref_budget,
                step_idx,
            )
    final_size = chain[0][3].get("/Size")
    if (
        not isinstance(final_size, int)
        or isinstance(final_size, bool)
        or final_size < 1
    ):
        raise _PdfParseError("PDF final trailer missing valid /Size")
    if xref_state and max(xref_state) >= final_size:
        raise _PdfParseError(
            f"PDF trailer /Size {final_size} is smaller than active object {max(xref_state)}"
        )
    active_objects: dict[tuple[int, int], object] = {}
    active_seq: dict[tuple[int, int], int] = {}
    for onum, (ekind, egen, eloc, xseq) in xref_state.items():
        if ekind != "n" or not isinstance(eloc, int):
            continue
        found = None
        for cand_off in (eloc, head_pos + eloc if head_pos else -1):
            if cand_off < 0 or cand_off >= n:
                continue
            if (onum, egen, cand_off) in obj_by_offset:
                found = obj_by_offset[(onum, egen, cand_off)]
                break
            ws_off = _pdf_skip_ws(data, cand_off)
            if (onum, egen, ws_off) in obj_by_offset:
                found = obj_by_offset[(onum, egen, ws_off)]
                break
        if found is not None:
            active_objects[(onum, egen)] = found
            active_seq[(onum, egen)] = xseq
    for obj_key, obj_val in active_objects.items():
        if isinstance(obj_val, _PdfStream):
            if not obj_val.length_valid:
                raise _PdfParseError(
                    f"PDF stream object {obj_key[0]} {obj_key[1]} has missing or mismatched /Length"
                )
            declared_len = obj_val.info.get("/Length")
            if isinstance(declared_len, _PdfRef):
                resolved_len = active_objects.get((declared_len.num, declared_len.gen))
                if (
                    not isinstance(resolved_len, int)
                    or isinstance(resolved_len, bool)
                    or resolved_len != len(obj_val.data)
                ):
                    raise _PdfParseError(
                        f"PDF stream object {obj_key[0]} {obj_key[1]} has unresolvable or mismatched indirect /Length"
                    )
            elif (
                not isinstance(declared_len, int)
                or isinstance(declared_len, bool)
                or declared_len != len(obj_val.data)
            ):
                raise _PdfParseError(
                    f"PDF stream object {obj_key[0]} {obj_key[1]} has missing or mismatched /Length"
                )
    objects = active_objects
    obj_seq = active_seq
    # Unpack PDF 1.5+ compressed object streams (/ObjStm) in active chain order while
    # strictly respecting the resolved /XRef state.
    objstms = [
        (key, v, obj_seq.get(key, 0))
        for key, v in objects.items()
        if isinstance(v, _PdfStream)
        and isinstance(v.info.get("/Type"), _PdfName)
        and v.info["/Type"].value == "/ObjStm"
    ]
    objstms.sort(key=lambda item: item[2])
    objstm_budget = MAX_DECOMPRESSED_BYTES
    for stm_key, stm, stm_seq in objstms:
        decoded, ok = _pdf_decode_stream(
            stm.info, stm.data, objects, max_bytes=objstm_budget
        )
        if not ok:
            continue
        objstm_budget -= len(decoded)
        if objstm_budget < 0:
            raise _PdfParseError("PDF object streams exceed maximum decoded size")
        count = stm.info.get("/N")
        first = stm.info.get("/First")
        if not (isinstance(count, int) and isinstance(first, int)):
            continue
        if count < 0 or count > _PDF_MAX_NODES or first < 0 or first > len(decoded):
            raise _PdfParseError("invalid PDF /ObjStm header bounds")
        hdr_pos = 0
        pairs = []
        prev_ooff = -1
        for _ in range(count):
            onum, hdr_pos = _pdf_parse_value(decoded, hdr_pos)
            ooff, hdr_pos = _pdf_parse_value(decoded, hdr_pos)
            if isinstance(onum, int) and isinstance(ooff, int):
                if ooff <= prev_ooff or not (0 <= first + ooff < len(decoded)):
                    raise _PdfParseError(
                        "PDF /ObjStm offset out of bounds or non-increasing"
                    )
                prev_ooff = ooff
                pairs.append((onum, ooff))
        for idx, (onum, ooff) in enumerate(pairs):
            state = xref_state.get(onum)
            if state is None:
                continue
            kind, _xgen, xloc, _xseq = state
            if kind != "c" or not (
                isinstance(xloc, tuple)
                and len(xloc) == 2
                and stm_key[0] == xloc[0]
                and idx == xloc[1]
            ):
                continue
            end_off = (
                first + pairs[idx + 1][1] if idx + 1 < len(pairs) else len(decoded)
            )
            val, _ = _pdf_parse_value(decoded[first + ooff : end_off], 0)
            objects[(onum, 0)] = val
            obj_seq[(onum, 0)] = stm_seq
    return objects, trailer


def _pdf_has_3d(objects: dict[tuple[int, int], object]) -> bool:
    """True if the parsed PDF contains a 3D model stream (/U3D, /PRC, /Type /3D) or 3D annot."""
    stack: list[object] = list(objects.values())
    budget = _PDF_MAX_NODES
    while stack and budget > 0:
        v = stack.pop()
        budget -= 1
        d = v.info if isinstance(v, _PdfStream) else v if isinstance(v, dict) else None
        if d is not None:
            t = d.get("/Type")
            st = d.get("/Subtype")
            if isinstance(t, _PdfName) and t.value == "/3D":
                return True
            if isinstance(st, _PdfName) and st.value in ("/U3D", "/PRC", "/3D"):
                return True
            for sub in d.values():
                if isinstance(sub, (dict, list, _PdfStream)):
                    stack.append(sub)
        elif isinstance(v, list):
            for sub in v:
                if isinstance(sub, (dict, list, _PdfStream)):
                    stack.append(sub)
    return False


_PDF_MAX_NODES = 200_000
_PDF_MAX_PAYLOAD_BYTES = 64 << 20  # 64 MiB cap on emitted canonical strings/names/keys


def _pdf_charge_payload(payload_budget: list[int], n: int) -> None:
    payload_budget[0] -= n
    if payload_budget[0] < 0:
        raise _PdfParseError("PDF canonical payload exceeds maximum decoded size")


def _pdf_canonical_node(
    val,
    objects: dict[tuple[int, int], object],
    ancestors: dict[tuple[int, int], int],
    budget: list[int],
    depth: int = 0,
    stream_cache: dict[tuple[int, int] | int, tuple[bool, int, str]] | None = None,
    stream_budget: list[int] | None = None,
    obj_key: tuple[int, int] | None = None,
    payload_budget: list[int] | None = None,
):
    """Canonical JSON-serializable representation of a PDF object graph node, independent of
    object numbers, xref offsets, stream compression level, and volatile metadata."""
    if stream_cache is None:
        stream_cache = {}
    if stream_budget is None:
        stream_budget = [MAX_DECOMPRESSED_BYTES]
    if payload_budget is None:
        payload_budget = [min(MAX_DECOMPRESSED_BYTES, _PDF_MAX_PAYLOAD_BYTES)]
    if depth > _PDF_MAX_DEPTH:
        raise _PdfParseError("PDF object graph depth limit exceeded")
    budget[0] -= 1
    if budget[0] < 0:
        raise _PdfParseError("PDF object graph exceeds node limit")
    if isinstance(val, _PdfRef):
        key = (val.num, val.gen)
        if key in ancestors:
            return ["$cycle", ancestors[key]]
        if key not in objects:
            return None
        ancestors[key] = len(ancestors)
        try:
            return _pdf_canonical_node(
                objects[key],
                objects,
                ancestors,
                budget,
                depth + 1,
                stream_cache,
                stream_budget,
                obj_key=key,
                payload_budget=payload_budget,
            )
        finally:
            del ancestors[key]
    if isinstance(val, _PdfStream):
        cache_key: tuple[int, int] | int = obj_key if obj_key is not None else id(val)
        cached = stream_cache.get(cache_key)
        if cached is not None:
            ok, payload_len, payload_sha = cached
        else:
            decoded, ok = _pdf_decode_stream(
                val.info, val.data, objects, max_bytes=stream_budget[0]
            )
            stream_budget[0] -= len(decoded)
            if stream_budget[0] < 0:
                raise _PdfParseError("PDF streams exceed maximum decoded size")
            payload = decoded
            # Normalise timestamps/UUIDs inside XMP XML metadata streams if present
            t = val.info.get("/Type")
            st = val.info.get("/Subtype")
            if (
                isinstance(t, _PdfName)
                and t.value == "/Metadata"
                and isinstance(st, _PdfName)
                and st.value == "/XML"
            ):
                try:
                    xmp = payload.decode("utf-8")
                    xmp = _PDF_XMP_DATE.sub("<DATE>", xmp)
                    xmp = _PDF_XMP_UUID.sub("<UUID>", xmp)
                    payload = xmp.encode("utf-8")
                except UnicodeDecodeError:
                    pass
            payload_len = len(payload)
            payload_sha = hashlib.sha256(payload).hexdigest()
            stream_cache[cache_key] = (ok, payload_len, payload_sha)
        skip = {"/Length"}
        if ok:
            skip |= {"/Filter", "/DecodeParms"}
        cdict = {}
        for k in sorted(val.info):
            if k in skip or k in _PDF_VOLATILE_KEYS:
                continue
            v = val.info[k]
            if k == "/M" and isinstance(v, bytes) and _PDF_DATE_VAL.match(v):
                continue
            _pdf_charge_payload(payload_budget, len(k))
            cdict[k] = _pdf_canonical_node(
                v,
                objects,
                ancestors,
                budget,
                depth + 1,
                stream_cache,
                stream_budget,
                payload_budget=payload_budget,
            )
        return {
            "$stream": True,
            "dict": cdict,
            "len": payload_len,
            "sha256": payload_sha,
        }
    if isinstance(val, dict):
        cdict = {}
        for k in sorted(val):
            if k in _PDF_VOLATILE_KEYS:
                continue
            v = val[k]
            if k == "/M" and isinstance(v, bytes) and _PDF_DATE_VAL.match(v):
                continue
            _pdf_charge_payload(payload_budget, len(k))
            cdict[k] = _pdf_canonical_node(
                v,
                objects,
                ancestors,
                budget,
                depth + 1,
                stream_cache,
                stream_budget,
                payload_budget=payload_budget,
            )
        return cdict
    if isinstance(val, list):
        return [
            _pdf_canonical_node(
                x,
                objects,
                ancestors,
                budget,
                depth + 1,
                stream_cache,
                stream_budget,
                payload_budget=payload_budget,
            )
            for x in val
        ]
    if isinstance(val, _PdfName):
        _pdf_charge_payload(payload_budget, len(val.value))
        return ["$name", val.value]
    if isinstance(val, bytes):
        encoded_len = ((len(val) + 2) // 3) * 4
        _pdf_charge_payload(payload_budget, encoded_len)
        return ["$bytes", base64.b64encode(val).decode("ascii")]
    if isinstance(val, Decimal):
        norm = val.normalize()
        if norm == 0:
            return ["$num", "0"]
        s = format(norm, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return ["$num", s]
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return ["$num", str(val)]
    return val


def _canonical_pdf_doc(data: bytes) -> dict:
    """Parse a 3D PDF and return its canonical document + embedded 3D model representation."""
    objects, trailer = _parse_pdf(data)
    if "/Root" not in trailer:
        raise _PdfParseError("PDF has no /Root catalog")
    if not _pdf_has_3d(objects):
        raise _PdfParseError("PDF has no embedded 3D model")
    budget = [_PDF_MAX_NODES]
    stream_cache: dict[tuple[int, int] | int, tuple[bool, int, str]] = {}
    stream_budget = [MAX_DECOMPRESSED_BYTES]
    payload_budget = [min(MAX_DECOMPRESSED_BYTES, _PDF_MAX_PAYLOAD_BYTES)]
    doc: dict[str, object] = {
        "root": _pdf_canonical_node(
            trailer["/Root"],
            objects,
            {},
            budget,
            stream_cache=stream_cache,
            stream_budget=stream_budget,
            payload_budget=payload_budget,
        ),
    }
    if "/Info" in trailer:
        info = _pdf_canonical_node(
            trailer["/Info"],
            objects,
            {},
            budget,
            stream_cache=stream_cache,
            stream_budget=stream_budget,
            payload_budget=payload_budget,
        )
        if isinstance(info, dict) and info:
            doc["info"] = info
    return doc


def is_3d_pdf(data: bytes) -> bool:
    if data[:5] != b"%PDF-":
        return False
    try:
        objects, trailer = _parse_pdf(data)
        return "/Root" in trailer and _pdf_has_3d(objects)
    except _PdfParseError:
        return False


def normalise_pdf(data: bytes) -> bytes:
    """Canonical byte representation of a parsed 3D PDF, excluding volatile metadata
    (/CreationDate, /ModDate, /Title, /ID) and xref/serialization offsets."""
    try:
        doc = _canonical_pdf_doc(data)
    except _PdfParseError:
        return data
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _pdf_diff(a, b, path: str = "") -> str | None:
    if type(a) is not type(b):
        return (
            f"3D PDF {path or '/'}: expected {type(a).__name__}, got {type(b).__name__}"
        )
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f"3D PDF {path or '/'}: keys {sorted(a)[:6]} expected, got {sorted(b)[:6]}"
        for k in a:
            d = _pdf_diff(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"3D PDF {path or '/'}: {len(a)} items expected, got {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = _pdf_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    if a != b:
        return f"3D PDF {path or '/'}: expected {str(a)[:60]!r}, got {str(b)[:60]!r}"
    return None


def compare_3d_pdf(eb: bytes, gb: bytes) -> str | None:
    """Compare two 3D PDFs structurally on their parsed document objects and embedded 3D
    model streams, ignoring volatile metadata (/CreationDate, /ModDate, /Title, /ID) and
    xref/serialization offsets."""
    try:
        ed = _canonical_pdf_doc(eb)
    except _PdfParseError as exc:
        raise EvaluationError(f"recorded 3D PDF could not be parsed: {exc}") from exc
    try:
        gd = _canonical_pdf_doc(gb)
    except _PdfParseError as exc:
        return f"invalid 3D PDF ({exc})"
    return _pdf_diff(ed, gd)


# ---------- rendered images ----------
NOISE = 48  # levels (0-255) a channel may differ by: the ray tracer's sampling noise
MAX_MAE = 8.0  # mean per-channel error (0-255): catches global shifts and posterization
MAX_SHARE = 0.005  # share of pixels allowed beyond the noise (scattered speckle)
BLOCK = 8
MAX_IN_BLOCK = 32  # pixels beyond the noise in one 8x8 block: a local difference
MAX_GLOBAL_SHIFT = 12.0  # max signed per-channel mean shift over the full image
MAX_FG_SHIFT = 18.0  # max signed per-channel mean shift over foreground pixels
TILE_SHIFT_TOL = 20.0  # max per-channel mean shift in a smooth 8x8 interior tile
SMOOTH_TILE_STD = (
    20.0  # max per-channel std in a 12x12 padded window around a smooth tile
)
MAX_SHIFTED_TILE_SHARE = 0.05  # share of all 8x8 tiles allowed to be colour-shifted
MAX_SHIFTED_FG_TILE_SHARE = (
    0.15  # share of smooth foreground 8x8 tiles allowed to shift
)
FEATURE_CONTRAST = 56.0  # high-contrast feature diff & reference 5x5 spread threshold
FLAT_CAND_STD = 12.0  # max 5x5 per-channel std for candidate to count as locally flat
MAX_MISSING_FEATURE_PIXELS = 32  # clustered missing-on-flat feature pixels allowed
MOD_FEATURE_CONTRAST = 18.0  # moderate-contrast persistent smoothed-feature threshold
MOD_FLAT_STD = (
    10.0  # max 5x5 per-channel std on smoothed other side for flat background
)
MOD_FEATURE_MIN_COMP = (
    64  # minimum 8-connected component size for smoothed moderate-contrast artwork
)
MOD_FEATURE_MIN_TOTAL = (
    400  # minimum total coherent pixels across large smoothed components
)
SIGNED_RESIDUAL_CLIP = (
    48.0  # per-pixel clamp before 3x3 smoothing so isolated fireflies cannot dominate
)
SIGNED_RESIDUAL_MED_CLAMP = 10.0  # max global/foreground lighting median offset subtracted before residual check
SIGNED_RESIDUAL_THRESH = (
    12.0  # 3x3-smoothed signed per-channel residual threshold (levels)
)
SIGNED_RESIDUAL_MIN_EXCESS = (
    400  # minimum one-sided excess smoothed pixels (pos - 2*neg or neg - 2*pos)
)
SHIFT_INTERVAL_S3_GATE = (
    11.0  # zero-shift 3x3-smoothed magnitude gate (excludes smooth lighting gradients)
)
SHIFT_INTERVAL_THRESH = (
    7.5  # 3x3 shift-interval distance-to-zero threshold on 3x3-smoothed clipped diff
)
SHIFT_INTERVAL_MIN_COMP = 2  # minimum 8-connected component size (catches 1-2px traces, drops isolated specks)
SHIFT_INTERVAL_MIN_TOTAL = (
    300  # minimum total coherent pixels for bidirectional shift-interval residual check
)
STROKE_COMP_PX_THRESH = (
    15.0  # per-pixel same-sign residual threshold for 8-connected thin strokes
)
STROKE_COMP_MIN_SIZE = (
    10  # minimum 8-connected component size (drops independent lighting/MC noise)
)
STROKE_COMP_MIN_MEAN = (
    18.0  # minimum mean signed residual across a qualifying stroke component
)
STROKE_SPLIT_PX_THRESH = (
    11.0  # per-pixel threshold for boundary-centered 1px traces split across 2 columns
)
STROKE_SPLIT_MIN_SIZE = (
    24  # minimum 8-connected component size for lower-contrast split-column strokes
)
STROKE_SPLIT_MIN_MEAN = (
    13.0  # minimum mean signed residual for lower-contrast split-column strokes
)
STROKE_COMP_FLAT_STD = (
    9.0  # max 5x5 per-channel std on either image for flat-background gating
)
STROKE_COMP_MIN_PIXELS = (
    300  # minimum total qualifying stroke pixels (also scales as 0.002 * H * W)
)
STROKE_COMP_AREA_SHARE = (
    0.002  # area-scaled pixel floor for higher-resolution renders (e.g. 960x540+)
)
SUBPIXEL_RAW_MARGIN = (
    12.0  # per-channel margin around 3x3 [min, max] for subpixel-shifted edges
)
SUBPIXEL_S3_MARGIN = (
    18.0  # per-channel margin around 3x3 smoothed [min, max] for 0.5px-split 1px lines
)


def _foreground_mask(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Union foreground mask of `a` and `b` (opaque pixels when alpha is used, else pixels
    differing from a dominant uniform border background covering >= 10% of the image)."""
    if (a[..., 3] < 128).any():
        return (a[..., 3] >= 128) | (b[..., 3] >= 128)
    rgb = np.rint(a[..., :3]).clip(0, 255).astype(np.int64)
    border = np.concatenate(
        [rgb[0, :], rgb[-1, :], rgb[:, 0], rgb[:, -1]],
        axis=0,
    )
    key = border[:, 0] << 16 | border[:, 1] << 8 | border[:, 2]
    k = int(np.bincount(key).argmax())
    bg = np.array([k >> 16 & 255, k >> 8 & 255, k & 255], dtype=np.float32)
    is_bg_a = np.abs(a[..., :3] - bg).max(axis=-1) <= 16.0
    if float(is_bg_a.mean()) < 0.10:
        return np.zeros(a.shape[:2], dtype=bool)
    is_bg_b = np.abs(b[..., :3] - bg).max(axis=-1) <= 16.0
    return (~is_bg_a) | (~is_bg_b)


def _box3_mean(arr: np.ndarray) -> np.ndarray:
    """Separable 3x3 box mean over an (H, W, C) float32 array to suppress independent
    per-pixel ray-tracer noise while preserving coherent multi-pixel traces and artwork."""
    h, w = arr.shape[:2]
    p = np.pad(arr, ((1, 1), (1, 1), (0, 0)), mode="edge")
    v = (p[0:h, :] + p[1 : h + 1, :] + p[2 : h + 2, :]) * (1.0 / 3.0)
    return (v[:, 0:w] + v[:, 1 : w + 1] + v[:, 2 : w + 2]) * (1.0 / 3.0)


def _box5_mean(arr: np.ndarray) -> np.ndarray:
    """Separable 5x5 box mean over an (H, W, C) float32 array."""
    h, w = arr.shape[:2]
    p = np.pad(arr, ((2, 2), (2, 2), (0, 0)), mode="edge")
    v = (p[0:h] + p[1 : h + 1] + p[2 : h + 2] + p[3 : h + 3] + p[4 : h + 4]) * 0.2
    return (
        v[:, 0:w]
        + v[:, 1 : w + 1]
        + v[:, 2 : w + 2]
        + v[:, 3 : w + 3]
        + v[:, 4 : w + 4]
    ) * 0.2


def _box5_std(arr: np.ndarray) -> np.ndarray:
    """Separable 5x5 per-channel maximum standard deviation over an (H, W, C) float32 array."""
    m1 = _box5_mean(arr)
    m2 = _box5_mean(arr * arr)
    return np.sqrt(np.maximum(0.0, m2 - m1 * m1)).max(axis=-1)


def _box3_minmax(arr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Separable 3x3 per-channel (min, max) over an (H, W, C) float32 array."""
    h, w = arr.shape[:2]
    p = np.pad(arr, ((1, 1), (1, 1), (0, 0)), mode="edge")
    lo_v = np.minimum(np.minimum(p[0:h], p[1 : h + 1]), p[2 : h + 2])
    hi_v = np.maximum(np.maximum(p[0:h], p[1 : h + 1]), p[2 : h + 2])
    lo = np.minimum(np.minimum(lo_v[:, 0:w], lo_v[:, 1 : w + 1]), lo_v[:, 2 : w + 2])
    hi = np.maximum(np.maximum(hi_v[:, 0:w], hi_v[:, 1 : w + 1]), hi_v[:, 2 : w + 2])
    return lo, hi


def _connected_stroke_pixels(
    raw_c: np.ndarray,
    flat_any: np.ndarray,
    px_thr: float = STROKE_COMP_PX_THRESH,
    min_comp: int = STROKE_COMP_MIN_SIZE,
    min_mean: float = STROKE_COMP_MIN_MEAN,
) -> int:
    """Angle-agnostic, polarity-symmetric 8-connected same-sign stroke component detector.

    For each colour channel and both residual signs (+1, -1), finds 8-connected components
    of `flat_any & (sign * raw_c > px_thr)` and counts pixels belonging to components with
    size >= `min_comp` and mean signed residual >= `min_mean`. Catches bright OR dark 1 px
    traces at any angle (axial, diagonal, 24:48 oblique, curved) while suppressing
    independent Monte Carlo / binomial lighting noise at all resolutions.
    """
    from .render import _neighbors8

    h, w, ch = raw_c.shape
    total_mask = np.zeros((h, w), dtype=bool)
    for c in range(ch):
        rc = raw_c[..., c]
        for sign in (1.0, -1.0):
            s_rc = rc if sign > 0 else -rc
            cand = flat_any & (s_rc > px_thr)
            if int(cand.sum()) < min_comp:
                continue
            # Vectorized pre-filter drops isolated single noise crossings immediately.
            cand = cand & (_neighbors8(cand) >= 1)
            ys, xs = np.nonzero(cand)
            if ys.size < min_comp:
                continue
            unvisited = cand.copy()
            for sy, sx in zip(ys.tolist(), xs.tolist()):
                if not unvisited[sy, sx]:
                    continue
                unvisited[sy, sx] = False
                stack = [(sy, sx)]
                comp: list[tuple[int, int]] = []
                val_sum = 0.0
                while stack:
                    cy, cx = stack.pop()
                    comp.append((cy, cx))
                    val_sum += float(s_rc[cy, cx])
                    y0 = 0 if cy == 0 else cy - 1
                    y1 = h if cy + 1 >= h else cy + 2
                    x0 = 0 if cx == 0 else cx - 1
                    x1 = w if cx + 1 >= w else cx + 2
                    for ny in range(y0, y1):
                        for nx in range(x0, x1):
                            if unvisited[ny, nx]:
                                unvisited[ny, nx] = False
                                stack.append((ny, nx))
                if len(comp) >= min_comp and (val_sum / len(comp)) >= min_mean:
                    for py, px in comp:
                        total_mask[py, px] = True
    return int(total_mask.sum())


def _align_small_shift(
    comp_a: np.ndarray,
    comp_b: np.ndarray,
    raw_a: np.ndarray,
    raw_b: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Align two images by the best small rigid integer shift (dy, dx) in [-2, 2]^2 using
    exact symmetric overlap slices so rigid 1-2 px shifts cancel cleanly while real feature
    omissions/additions remain exposed even when combined with a small shift."""
    h, w = comp_a.shape[:2]
    if h <= 8 or w <= 8:
        return comp_a, comp_b, raw_a, raw_b
    n_px = h * w
    step = 4 if n_px > 1_000_000 else (2 if n_px > 200_000 else 1)
    la = comp_a[..., :3].sum(axis=-1) + comp_a[..., 6]
    lb = comp_b[..., :3].sum(axis=-1) + comp_b[..., 6]
    best_d = (0, 0)
    best_key = (float("inf"), 0)
    for dy in range(-2, 3):
        ay0 = max(0, -dy)
        ay1 = h - max(0, dy)
        by0 = max(0, dy)
        by1 = h - max(0, -dy)
        for dx in range(-2, 3):
            ax0 = max(0, -dx)
            ax1 = w - max(0, dx)
            bx0 = max(0, dx)
            bx1 = w - max(0, -dx)
            err = float(
                np.abs(
                    la[ay0:ay1:step, ax0:ax1:step] - lb[by0:by1:step, bx0:bx1:step]
                ).mean()
            )
            key = (err, dy * dy + dx * dx)
            if key < best_key:
                best_key = key
                best_d = (dy, dx)
    dy, dx = best_d
    if dy == 0 and dx == 0:
        return comp_a, comp_b, raw_a, raw_b
    ay0 = max(0, -dy)
    ay1 = h - max(0, dy)
    ax0 = max(0, -dx)
    ax1 = w - max(0, dx)
    by0 = max(0, dy)
    by1 = h - max(0, -dy)
    bx0 = max(0, dx)
    bx1 = w - max(0, -dx)
    return (
        comp_a[ay0:ay1, ax0:ax1],
        comp_b[by0:by1, bx0:bx1],
        raw_a[ay0:ay1, ax0:ax1],
        raw_b[by0:by1, bx0:bx1],
    )


def _one_sided_excess(arr: np.ndarray, thresh: float) -> int:
    """Maximum per-channel one-sided pixel excess: max(0, pos - 2*neg) + max(0, neg - 2*pos)."""
    pos = (arr > thresh).sum(axis=(0, 1))
    neg = (arr < -thresh).sum(axis=(0, 1))
    return int((np.maximum(0, pos - 2 * neg) + np.maximum(0, neg - 2 * pos)).max())


def _shift_interval_dist(ca_adj: np.ndarray, cb: np.ndarray) -> np.ndarray:
    """Per-pixel distance from 0 to the interval [min D, max D] over all 9 shifts
    (dy, dx) in [-1, 1]^2 of the 3x3-smoothed clipped difference D = _box3_mean(clip(ca_adj
    - cb_shifted, -48, 48)).

    For any subpixel shift (0.1-1.0 px), BOX/BILINEAR/BICUBIC vs LANCZOS AA (including
    3-colour silkscreen/gold/solder-mask boundaries at any rotation), independent +/-8
    noise, or isolated fireflies, 0 lies inside [min D, max D] (distance == 0) or below
    SHIFT_INTERVAL_THRESH. For missing, added, or interleaved-swapped traces (even 1-2 px
    moderate-contrast traces at 9-11 px pitch), every shift in [-1, 1]^2 retains the same
    sign, producing a large distance to zero with zero cancellation between interleaved
    '+' and '-' edits.
    """
    h, w = ca_adj.shape[:2]
    cb_p = np.pad(cb, ((1, 1), (1, 1), (0, 0)), mode="edge")
    d_lo = np.full_like(ca_adj, np.inf)
    d_hi = np.full_like(ca_adj, -np.inf)
    for dy in range(3):
        for dx in range(3):
            d = _box3_mean(
                np.clip(
                    ca_adj - cb_p[dy : dy + h, dx : dx + w],
                    -SIGNED_RESIDUAL_CLIP,
                    SIGNED_RESIDUAL_CLIP,
                )
            )
            np.minimum(d_lo, d, out=d_lo)
            np.maximum(d_hi, d, out=d_hi)
    return (np.maximum(0.0, d_lo) + np.maximum(0.0, -d_hi)).max(axis=-1)


def _smoothed_residual_check(
    comp_a: np.ndarray,
    comp_b: np.ndarray,
    raw_a: np.ndarray,
    raw_b: np.ndarray,
) -> str | None:
    """Unified symmetric 3x3-smoothed residual check combining:
    1. Global & interior-half one-sided excess (catches systematic missing/added traces
       or half-board swaps while staying invariant to AA, noise, and shifts).
    2. Gated bidirectional 3x3 shift-interval check (catches interleaved-swapped 2 px
       moderate-contrast traces and 1 px traces at 9-11 px pitch while remaining 0 on
       multicolour BOX/BILINEAR/BICUBIC vs LANCZOS AA at any rotation, subpixel shifts,
       +/-8 noise, fireflies, and smooth board lighting gradients).
    """
    ca, cb, ra, rb = _align_small_shift(comp_a, comp_b, raw_a, raw_b)
    opaque = bool((ra[..., 3] == 255).all() and (rb[..., 3] == 255).all())
    ca_c = ca[..., :3] if opaque else ca
    cb_c = cb[..., :3] if opaque else cb
    raw_s = ca_c - cb_c
    fg = _foreground_mask(ra, rb) | _foreground_mask(rb, ra)
    base_s = np.zeros_like(raw_s)
    if fg.any():
        base_s[fg] = np.clip(
            np.median(raw_s[fg], axis=0),
            -SIGNED_RESIDUAL_MED_CLAMP,
            SIGNED_RESIDUAL_MED_CLAMP,
        )
    bg = ~fg
    if bg.any():
        base_s[bg] = np.clip(
            np.median(raw_s[bg], axis=0),
            -SIGNED_RESIDUAL_MED_CLAMP,
            SIGNED_RESIDUAL_MED_CLAMP,
        )
    ca_adj = ca_c - base_s
    raw_clipped = np.clip(ca_adj - cb_c, -SIGNED_RESIDUAL_CLIP, SIGNED_RESIDUAL_CLIP)
    h, w = ca_c.shape[:2]
    min_stroke_px = max(STROKE_COMP_MIN_PIXELS, int(STROKE_COMP_AREA_SHARE * h * w))
    max_raw = np.abs(raw_clipped).max(axis=-1)
    if int((max_raw > STROKE_SPLIT_PX_THRESH).sum()) >= min_stroke_px:
        # Angle-agnostic, polarity-symmetric 8-connected same-sign thin-stroke check over
        # flat backgrounds (5x5 std <= 9 on either side):
        # - Tier 1 (px > 15, size >= 10, mean >= 18): catches pixel-centered bright/dark
        #   1 px traces at any slope (vertical, horizontal, diagonal, 24:48 oblique).
        # - Tier 2 (px > 11, size >= 24, mean >= 13): catches boundary-centered 1 px traces
        #   split 50/50 across two adjacent columns (Lanczos ~16 / BOX ~14 per column)
        #   while staying far below area-scaled floor on 1080p binomial/±11 lighting noise.
        flat_any = (_box5_std(ca_adj) <= STROKE_COMP_FLAT_STD) | (
            _box5_std(cb_c) <= STROKE_COMP_FLAT_STD
        )
        n_stroke = 0
        if int((max_raw > STROKE_COMP_PX_THRESH).sum()) >= min_stroke_px:
            n_stroke = _connected_stroke_pixels(raw_clipped, flat_any)
        if n_stroke < min_stroke_px:
            n_stroke = max(
                n_stroke,
                _connected_stroke_pixels(
                    raw_clipped,
                    flat_any,
                    px_thr=STROKE_SPLIT_PX_THRESH,
                    min_comp=STROKE_SPLIT_MIN_SIZE,
                    min_mean=STROKE_SPLIT_MIN_MEAN,
                ),
            )
        if n_stroke >= min_stroke_px:
            return (
                f"image has unmatched thin connected stroke features "
                f"({n_stroke} stroke pixels over flat background)"
            )

    s3 = _box3_mean(raw_clipped)
    min_signed_exc = max(
        SIGNED_RESIDUAL_MIN_EXCESS, int(STROKE_COMP_AREA_SHARE * h * w)
    )
    min_shift_total = max(SHIFT_INTERVAL_MIN_TOTAL, int(STROKE_COMP_AREA_SHARE * h * w))
    s3_abs = np.abs(s3).max(axis=-1)
    if int((s3_abs > SHIFT_INTERVAL_S3_GATE).sum()) >= min_shift_total:
        # Exclude filter-blur edge redistribution (e.g. BOX/BILINEAR vs LANCZOS on solid
        # or annular through-hole gold pads) where BOTH images contain a strong local edge
        # (3x3 range > 80) AND 5x5 integrated colour coverage agrees within 8 levels.
        lo_a, hi_a = _box3_minmax(ca_adj)
        lo_b, hi_b = _box3_minmax(cb_c)
        both_strong_edge = ((hi_a - lo_a).max(axis=-1) > 80.0) & (
            (hi_b - lo_b).max(axis=-1) > 80.0
        )
        cov_preserved = np.abs(_box5_mean(ca_adj - cb_c)).max(axis=-1) < 8.0
        filter_edge = both_strong_edge & cov_preserved
        if filter_edge.any():
            s3 = np.where(filter_edge[..., None], 0.0, s3)
            s3_abs = np.where(filter_edge, 0.0, s3_abs)

    best_exc = _one_sided_excess(s3, SIGNED_RESIDUAL_THRESH)
    if best_exc < min_signed_exc and h >= 16 and w >= 16:
        base_mask = fg if fg.any() else np.ones((h, w), dtype=bool)
        padded = np.pad(
            base_mask, ((3, 3), (3, 3)), mode="constant", constant_values=False
        )
        interior = np.ones((h, w), dtype=bool)
        for dy in range(7):
            for dx in range(7):
                interior &= padded[dy : dy + h, dx : dx + w]
        if interior.any():
            s3_in = np.where(interior[..., None], s3, 0.0)
            mh, mw = h // 2, w // 2
            for half in (
                s3_in[:, :mw],
                s3_in[:, mw:],
                s3_in[:mh, :],
                s3_in[mh:, :],
            ):
                best_exc = max(
                    best_exc, _one_sided_excess(half, SIGNED_RESIDUAL_THRESH)
                )
    if best_exc >= min_signed_exc:
        return (
            f"image has systematic one-sided feature difference "
            f"({best_exc} excess smoothed pixels)"
        )

    s3_mask = s3_abs > SHIFT_INTERVAL_S3_GATE
    if int(s3_mask.sum()) >= min_shift_total:
        best_local = 0
        for dist in (
            _shift_interval_dist(ca_adj, cb_c),
            _shift_interval_dist(cb_c, ca_adj),
        ):
            m = s3_mask & (dist > SHIFT_INTERVAL_THRESH)
            if int(m.sum()) >= min_shift_total:
                best_local = max(
                    best_local, _large_component_pixels(m, SHIFT_INTERVAL_MIN_COMP)
                )
        if best_local >= min_shift_total:
            return (
                f"image has coherent unmatched local features "
                f"({best_local} smoothed shift-interval pixels)"
            )
    return None


def _large_component_pixels(mask: np.ndarray, min_comp: int) -> int:
    """Total pixel count belonging to 8-connected True components of size >= `min_comp`."""
    ys, xs = np.nonzero(mask)
    if ys.size < min_comp:
        return 0
    h, w = mask.shape
    unvisited = mask.copy()
    total = 0
    for sy, sx in zip(ys.tolist(), xs.tolist()):
        if not unvisited[sy, sx]:
            continue
        unvisited[sy, sx] = False
        stack = [(sy, sx)]
        comp_size = 0
        while stack:
            cy, cx = stack.pop()
            comp_size += 1
            y0 = cy - 1 if cy > 0 else 0
            y1 = cy + 2 if cy + 1 < h else h
            x0 = cx - 1 if cx > 0 else 0
            x1 = cx + 2 if cx + 1 < w else w
            for ny in range(y0, y1):
                for nx in range(x0, x1):
                    if unvisited[ny, nx]:
                        unvisited[ny, nx] = False
                        stack.append((ny, nx))
        if comp_size >= min_comp:
            total += comp_size
    return total


def _smooth_tile_mask(comp_a: np.ndarray, th: int, tw: int) -> np.ndarray:
    """Boolean `(th, tw)` mask of 8x8 tiles whose 12x12 padded neighbourhood in `comp_a`
    (2 px margin on every side) has max per-channel std <= SMOOTH_TILE_STD, computed in
    O(H*W) via 2D integral images."""
    pad = 2
    win = BLOCK + 2 * pad  # 12
    pa = np.pad(comp_a, ((pad, pad), (pad, pad), (0, 0)), mode="edge").astype(
        np.float64
    )
    pa = pa[: th * BLOCK + 2 * pad, : tw * BLOCK + 2 * pad]
    s1 = np.pad(pa, ((1, 0), (1, 0), (0, 0))).cumsum(axis=0).cumsum(axis=1)
    s2 = np.pad(pa * pa, ((1, 0), (1, 0), (0, 0))).cumsum(axis=0).cumsum(axis=1)
    ys = np.arange(th) * BLOCK
    xs = np.arange(tw) * BLOCK
    y0, x0 = ys[:, None], xs[None, :]
    y1, x1 = y0 + win, x0 + win
    area = float(win * win)
    mean1 = (s1[y1, x1] - s1[y0, x1] - s1[y1, x0] + s1[y0, x0]) / area
    mean2 = (s2[y1, x1] - s2[y0, x1] - s2[y1, x0] + s2[y0, x0]) / area
    std = np.sqrt(np.maximum(0.0, mean2 - mean1 * mean1)).max(axis=-1)
    return std <= SMOOTH_TILE_STD


_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _validate_png_container(data: bytes) -> None:
    """Validate PNG container completeness before pixel decoding: exact 8-byte signature,
    well-formed chunk framing, CRC-32 checksum on every chunk, IHDR first, at least one
    IDAT, mandatory zero-length IEND, and no trailing bytes after IEND."""
    if len(data) < 33 or not data.startswith(_PNG_SIG):
        raise ValueError("not a complete PNG file")
    pos = 8
    n = len(data)
    seen_ihdr = False
    seen_idat = False
    seen_iend = False
    while pos < n:
        if pos + 12 > n:
            raise ValueError("truncated PNG chunk header")
        chunk_len = struct.unpack_from(">I", data, pos)[0]
        chunk_type = data[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + chunk_len
        crc_end = data_end + 4
        if crc_end > n:
            raise ValueError("truncated PNG chunk payload")
        expected_crc = struct.unpack_from(">I", data, data_end)[0]
        actual_crc = zlib.crc32(data[pos + 4 : data_end]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"corrupt PNG CRC in {chunk_type!r} chunk")
        if not seen_ihdr:
            if chunk_type != b"IHDR" or chunk_len != 13:
                raise ValueError("PNG missing valid leading IHDR chunk")
            seen_ihdr = True
        elif chunk_type == b"IDAT":
            seen_idat = True
        elif chunk_type == b"IEND":
            if chunk_len != 0:
                raise ValueError("PNG IEND chunk must be empty")
            seen_iend = True
            pos = crc_end
            break
        pos = crc_end
    if not (seen_ihdr and seen_idat and seen_iend) or pos != n:
        raise ValueError("incomplete PNG container or trailing data after IEND")


def _displayed_image_size(im) -> tuple[int, int]:
    """Displayed `(width, height)` after EXIF orientation tag 274, without decoding pixels."""
    w, h = im.size
    try:
        exif = im.getexif()
        orient = exif.get(274) if exif else None
    except Exception:  # noqa: BLE001
        orient = None
    if orient in (5, 6, 7, 8):
        return h, w
    return w, h


def _to_display_srgb_rgba(im) -> np.ndarray:
    """Convert a loaded, EXIF-transposed Pillow image to display sRGB RGBA `float32`:
    scales 16-bit grayscale (`I;16*`) across full 0..65535 -> 0..255 preserving 16-bit
    transparency, and transforms any valid embedded ICC color profile to sRGB while
    preserving the alpha channel separately."""
    from PIL import Image, ImageCms

    icc = im.info.get("icc_profile")
    if im.mode.startswith("I;16"):
        raw = np.asarray(im, dtype=np.float32)
        trans = im.info.get("transparency")
        if isinstance(trans, int):
            alpha = np.where(raw == float(trans), 0.0, 255.0).astype(np.float32)
        else:
            alpha = np.full(raw.shape, 255.0, dtype=np.float32)
        gray = np.clip(raw / 257.0, 0.0, 255.0)
        rgba_arr = np.stack([gray, gray, gray, alpha], axis=-1)
        if isinstance(icc, bytes) and icc:
            try:
                src_prof = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                dst_prof = ImageCms.createProfile("sRGB")
                rgb_im = Image.fromarray(
                    np.rint(rgba_arr[..., :3]).astype(np.uint8), mode="RGB"
                )
                rgb_srgb = ImageCms.profileToProfile(
                    rgb_im, src_prof, dst_prof, outputMode="RGB"
                )
                if rgb_srgb is not None:
                    rgba_arr[..., :3] = np.asarray(rgb_srgb, dtype=np.float32)
            except (ImageCms.PyCMSError, OSError, ValueError):
                return rgba_arr
        return rgba_arr

    rgba = im.convert("RGBA")
    if isinstance(icc, bytes) and icc:
        try:
            src_prof = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            dst_prof = ImageCms.createProfile("sRGB")
            rgb_srgb = ImageCms.profileToProfile(
                rgba.convert("RGB"), src_prof, dst_prof, outputMode="RGB"
            )
            if rgb_srgb is not None:
                out = np.asarray(rgba, dtype=np.float32).copy()
                out[..., :3] = np.asarray(rgb_srgb, dtype=np.float32)
                return out
        except (ImageCms.PyCMSError, OSError, ValueError):
            return np.asarray(rgba, dtype=np.float32)
    return np.asarray(rgba, dtype=np.float32)


def _image(
    data: bytes,
    *,
    expected_format: str | None = None,
    expected_size: tuple[int, int] | None = None,
    expected_frames: int | None = None,
) -> tuple[str | None, np.ndarray | None, tuple[int, int], int]:
    """Decode a PNG or JPEG file into `(format, display-sRGB RGBA pixels, (width, height),
    n_frames)`. Validates PNG chunk completeness, CRCs, and mandatory `IEND` on a separate
    pass before decoding, applies EXIF orientation to match displayed dimensions and pixels,
    scales 16-bit grayscale properly, converts valid embedded ICC profiles to sRGB, and checks
    `expected_format`, `expected_frames`, and `expected_size` (accounting for possible 90°/270°
    EXIF axis swap) before allocating pixel buffers."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as im:
        fmt = im.format
        raw_size = im.size
        n_frames = int(getattr(im, "n_frames", 1))
        if expected_format is not None and fmt != expected_format:
            return fmt, None, raw_size, n_frames
        if expected_frames is not None and n_frames != expected_frames:
            return fmt, None, raw_size, n_frames
        if expected_size is not None and raw_size not in (
            expected_size,
            (expected_size[1], expected_size[0]),
        ):
            return fmt, None, raw_size, n_frames
    if fmt == "PNG":
        _validate_png_container(data)
        with Image.open(io.BytesIO(data)) as im_verify:
            im_verify.verify()
    with Image.open(io.BytesIO(data)) as im:
        size = _displayed_image_size(im)
        if expected_size is not None and size != expected_size:
            return fmt, None, size, n_frames
        im.load()
        im = ImageOps.exif_transpose(im)
        return fmt, _to_display_srgb_rgba(im), im.size, n_frames


def compare_image(eb: bytes, gb: bytes) -> str | None:
    """None if two rendered images match within the ray tracer's noise."""
    try:
        fa, a, size_a, frames_a = _image(eb)
        if a is None:
            raise ValueError("recorded image missing pixel data")
    except Exception as x:
        raise EvaluationError("recorded image cannot be decoded") from x
    try:
        fb, b, size_b, frames_b = _image(
            gb,
            expected_format=fa,
            expected_size=size_a,
            expected_frames=frames_a,
        )
    except Exception:  # noqa: BLE001 - a submitted file that is not an image fails
        return "not an image"
    if fa != fb:
        return f"{fa} image expected, got {fb}"
    if size_a != size_b:
        return (
            f"image of {size_a[0]}x{size_a[1]} px expected, got {size_b[0]}x{size_b[1]}"
        )
    if frames_a != frames_b or b is None:
        return f"{frames_a}-frame image expected, got {frames_b} frames"
    if np.array_equal(a, b):
        return None
    # Compare RGBA images via compositing over both black and white plus direct alpha,
    # so arbitrary invisible RGB channels under transparent (alpha == 0) pixels never
    # trigger false rejections while opaque images behave identically to raw RGBA diffs.
    alpha_a = a[..., 3:4] / 255.0
    alpha_b = b[..., 3:4] / 255.0
    black_a = a[..., :3] * alpha_a
    black_b = b[..., :3] * alpha_b
    white_a = black_a + 255.0 * (1.0 - alpha_a)
    white_b = black_b + 255.0 * (1.0 - alpha_b)
    rgb_diff = np.maximum(np.abs(black_a - black_b), np.abs(white_a - white_b))
    alpha_diff = np.abs(a[..., 3:4] - b[..., 3:4])
    diff = np.concatenate([rgb_diff, alpha_diff], axis=-1)
    mae = float(diff.mean()) if diff.size else 0.0
    if mae > MAX_MAE:
        return f"image mean error {mae:.1f} exceeds {MAX_MAE:.1f}"
    # Composited 7-channel representation [black RGB, white RGB, alpha] eliminates
    # invisible RGB channels under transparent (alpha == 0) pixels from all regional
    # colour-shift and local feature checks.
    comp_a = np.concatenate([black_a, white_a, a[..., 3:4]], axis=-1)
    comp_b = np.concatenate([black_b, white_b, b[..., 3:4]], axis=-1)
    bad = diff.max(axis=-1) > NOISE
    share = float(bad.mean())
    from .render import _neighbors8, worst_block

    worst = worst_block(bad)
    if share > MAX_SHARE or worst >= MAX_IN_BLOCK:
        # Subpixel translations (e.g. 0.25-0.5 px) and small rigid integer shifts on high-
        # contrast silkscreen/pad edges can exceed raw NOISE=48 without any missing or
        # added artwork. Align any small integer shift and exempt pixels symmetrically
        # explained by either the 3x3 raw edge interval or 3x3 locally integrated average.
        ca_al, cb_al, _, _ = _align_small_shift(comp_a, comp_b, a, b)
        bad_al = np.abs(ca_al - cb_al).max(axis=-1) > NOISE
        lo_a, hi_a = _box3_minmax(ca_al)
        lo_b, hi_b = _box3_minmax(cb_al)
        in_raw = (
            (ca_al >= lo_b - SUBPIXEL_RAW_MARGIN)
            & (ca_al <= hi_b + SUBPIXEL_RAW_MARGIN)
            & (cb_al >= lo_a - SUBPIXEL_RAW_MARGIN)
            & (cb_al <= hi_a + SUBPIXEL_RAW_MARGIN)
        ).all(axis=-1)
        s3_a = _box3_mean(ca_al)
        s3_b = _box3_mean(cb_al)
        lo_s3a, hi_s3a = _box3_minmax(s3_a)
        lo_s3b, hi_s3b = _box3_minmax(s3_b)
        in_s3 = (
            (s3_a >= lo_s3b - SUBPIXEL_S3_MARGIN)
            & (s3_a <= hi_s3b + SUBPIXEL_S3_MARGIN)
            & (s3_b >= lo_s3a - SUBPIXEL_S3_MARGIN)
            & (s3_b <= hi_s3a + SUBPIXEL_S3_MARGIN)
        ).all(axis=-1)
        bad_eff = bad_al & ~in_raw & ~in_s3
        share_eff = float(bad_eff.mean())
        if share_eff > MAX_SHARE:
            return f"{share_eff:.1%} of the image differs"
        worst_eff = worst_block(bad_eff)
        if worst_eff >= MAX_IN_BLOCK:
            return f"image differs locally ({worst_eff} pixels in an {BLOCK}x{BLOCK} block)"
    signed_diff = comp_a - comp_b
    global_shift = (
        float(np.abs(signed_diff.mean(axis=(0, 1))).max()) if diff.size else 0.0
    )
    if global_shift > MAX_GLOBAL_SHIFT:
        return f"image colour shifted globally ({global_shift:.1f} levels)"

    h, w = a.shape[:2]
    fg = _foreground_mask(a, b)
    n_fg = int(fg.sum())
    if n_fg >= 64 and n_fg >= 0.01 * (h * w):
        fg_shift = float(np.abs(signed_diff[fg].mean(axis=0)).max())
        if fg_shift > MAX_FG_SHIFT:
            return f"image foreground colour shifted ({fg_shift:.1f} levels)"

    if h >= BLOCK and w >= BLOCK:
        th, tw = h // BLOCK, w // BLOCK
        tile_diff = np.abs(
            signed_diff[: th * BLOCK, : tw * BLOCK]
            .reshape(th, BLOCK, tw, BLOCK, 7)
            .mean(axis=(1, 3))
        ).max(axis=-1)
        smooth_tiles = _smooth_tile_mask(comp_a, th, tw)
        shifted_smooth = smooth_tiles & (tile_diff > TILE_SHIFT_TOL)
        n_shifted = int(shifted_smooth.sum())
        total_tiles = th * tw
        if n_shifted >= 4 and n_shifted / total_tiles > MAX_SHIFTED_TILE_SHARE:
            return (
                f"image region colour shifted ({n_shifted}/{total_tiles} tiles "
                f"differ by >{TILE_SHIFT_TOL:.0f} levels)"
            )
        if n_fg:
            fg_tile = (
                fg[: th * BLOCK, : tw * BLOCK]
                .reshape(th, BLOCK, tw, BLOCK)
                .mean(axis=(1, 3))
                >= 0.5
            )
            smooth_fg = smooth_tiles & fg_tile
            n_smooth_fg = int(smooth_fg.sum())
            n_shifted_fg = int((shifted_smooth & fg_tile).sum())
            if (
                n_smooth_fg >= 4
                and n_shifted_fg / n_smooth_fg > MAX_SHIFTED_FG_TILE_SHARE
            ):
                return (
                    f"image foreground region colour shifted "
                    f"({n_shifted_fg}/{n_smooth_fg} tiles differ by "
                    f">{TILE_SHIFT_TOL:.0f} levels)"
                )

    # Spatially coherent missing OR added high-contrast features (e.g. removed or added
    # silkscreen labels/outlines): check both directions on the same bad-pixel set — pixels
    # where one image has high local contrast and differs from every pixel within 2 px in
    # the other image while the other is locally flat, filtered to connected (>= 2 px)
    # clusters so isolated ray-tracer fireflies and 1-2 px AA/edge shifts still pass.
    n_bad = int(bad.sum())
    if n_bad >= MAX_MISSING_FEATURE_PIXELS:
        ys, xs = np.nonzero(bad)
        pa = np.pad(comp_a, ((2, 2), (2, 2), (0, 0)), mode="edge")
        pb = np.pad(comp_b, ((2, 2), (2, 2), (0, 0)), mode="edge")
        offsets = np.arange(5)
        dy = np.repeat(offsets, 5)[None, :]
        dx = np.tile(offsets, 5)[None, :]
        py = ys[:, None] + dy
        px = xs[:, None] + dx
        patch_a = pa[py, px]  # (n_bad, 25, 7)
        patch_b = pb[py, px]  # (n_bad, 25, 7)
        for is_missing_dir, center, other_patch, own_patch in (
            (True, comp_a[ys, xs][:, None, :], patch_b, patch_a),
            (False, comp_b[ys, xs][:, None, :], patch_a, patch_b),
        ):
            min_diff_2px = np.abs(center - other_patch).max(axis=-1).min(axis=-1)
            spread_own = (own_patch.max(axis=1) - own_patch.min(axis=1)).max(axis=-1)
            std_other = other_patch.std(axis=1).max(axis=-1)
            is_feat = (
                (min_diff_2px > FEATURE_CONTRAST)
                & (spread_own > FEATURE_CONTRAST)
                & (std_other <= FLAT_CAND_STD)
            )
            if int(is_feat.sum()) >= MAX_MISSING_FEATURE_PIXELS:
                feat_mask = np.zeros((h, w), dtype=bool)
                feat_mask[ys[is_feat], xs[is_feat]] = True
                clustered = feat_mask & (_neighbors8(feat_mask) >= 1)
                n_clustered = int(clustered.sum())
                if n_clustered >= MAX_MISSING_FEATURE_PIXELS:
                    if is_missing_dir:
                        return (
                            f"image missing coherent features ({n_clustered} high-contrast "
                            f"pixels flat in candidate)"
                        )
                    return (
                        f"image has extra coherent features ({n_clustered} high-contrast "
                        f"pixels flat in reference)"
                    )

    # Bidirectional persistent moderate-contrast coherent-feature check (e.g. omitted or
    # added copper traces under solder mask whose contrast ~30-40 lies below NOISE=48):
    # light 3x3 smoothing suppresses independent Monte Carlo ray-tracer noise and fireflies
    # while preserving multi-pixel traces; a 2-px neighborhood search preserves AA/subpixel
    # shift tolerance, and requiring large 8-connected components (>= 64 px each, >= 400 px
    # total) prevents small shadow rims or speckles from triggering false rejections.
    sm_a = _box3_mean(comp_a)
    sm_b = _box3_mean(comp_b)
    mod_bad = np.abs(sm_a - sm_b).max(axis=-1) > MOD_FEATURE_CONTRAST
    if int(mod_bad.sum()) >= MOD_FEATURE_MIN_TOTAL:
        mys, mxs = np.nonzero(mod_bad)
        psa = np.pad(sm_a, ((2, 2), (2, 2), (0, 0)), mode="edge")
        psb = np.pad(sm_b, ((2, 2), (2, 2), (0, 0)), mode="edge")
        offsets = np.arange(5)
        dy = np.repeat(offsets, 5)[None, :]
        dx = np.tile(offsets, 5)[None, :]
        py = mys[:, None] + dy
        px = mxs[:, None] + dx
        spatch_a = psa[py, px]
        spatch_b = psb[py, px]
        for is_missing_dir, center, other_patch in (
            (True, sm_a[mys, mxs][:, None, :], spatch_b),
            (False, sm_b[mys, mxs][:, None, :], spatch_a),
        ):
            min_diff_2px = np.abs(center - other_patch).max(axis=-1).min(axis=-1)
            std_other = other_patch.std(axis=1).max(axis=-1)
            is_mod = (min_diff_2px > MOD_FEATURE_CONTRAST) & (std_other <= MOD_FLAT_STD)
            if int(is_mod.sum()) >= MOD_FEATURE_MIN_TOTAL:
                mod_mask = np.zeros((h, w), dtype=bool)
                mod_mask[mys[is_mod], mxs[is_mod]] = True
                n_large = _large_component_pixels(mod_mask, MOD_FEATURE_MIN_COMP)
                if n_large >= MOD_FEATURE_MIN_TOTAL:
                    if is_missing_dir:
                        return (
                            f"image missing coherent moderate-contrast features "
                            f"({n_large} pixels flat in candidate)"
                        )
                    return (
                        f"image has extra coherent moderate-contrast features "
                        f"({n_large} pixels flat in reference)"
                    )

    return _smoothed_residual_check(comp_a, comp_b, a, b)
