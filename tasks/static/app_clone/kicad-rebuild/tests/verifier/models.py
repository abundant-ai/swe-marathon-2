"""Compares 3D outputs (STEP, GLB, STL, PLY, 3D PDF) and rendered images (PNG, JPEG).

KiCad numbers STEP entities in the order its parallel export finishes them, so a STEP file is
compared as a graph: each entity by its type, its values and the entities it refers to, not by
its number. Binary meshes are compared value by value, coordinates within float noise. GLB and
3D PDF files carry a creation time, and a 3D PDF a random title. Renders are compared pixel by
pixel, allowing the scattered noise of KiCad's ray tracer but not a local difference.
"""

from __future__ import annotations

import collections
import gzip
import hashlib
import io
import json
import re
import struct

import numpy as np

from .contracts import EvaluationError

REL = 1e-5  # relative tolerance of a float coordinate in a binary mesh
ABS = 1e-6  # absolute tolerance, for coordinates near zero (millimetres or metres)


# ---------- STEP ----------
_STR = re.compile(r"'(?:[^']|'')*'")
_REF = re.compile(r"#(\d+)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def _statements(section: str):
    """The ;-terminated statements of a STEP section, strings respected."""
    out, start, i, n = [], 0, 0, len(section)
    while i < n:
        c = section[i]
        if c == "'":
            j = i + 1
            while j < n:
                if section[j] == "'":
                    if j + 1 < n and section[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            continue
        if c == ";":
            out.append(section[start:i].strip())
            start = i + 1
        i += 1
    tail = section[start:].strip()
    if tail:
        out.append(tail)
    return out


def step_graph(text: str) -> tuple[str, collections.Counter] | None:
    """(normalised header, multiset of entity hashes) of a STEP file; None if it is not one.
    An entity's hash covers its own text with every reference replaced by the referred
    entity's hash, so two files match when their entity graphs are the same."""
    t = text.strip()
    if not (t.startswith("ISO-10303-21;") and t.endswith("END-ISO-10303-21;")):
        return None
    m = re.search(r"\bDATA\s*;(.*?)\bENDSEC\s*;", text, re.DOTALL)
    h = re.search(r"\bHEADER\s*;(.*?)\bENDSEC\s*;", text, re.DOTALL)
    if not m or not h:
        return None
    header = re.sub(r"\s+", " ", _DATE.sub("<DATE>", h.group(1))).strip()
    body: dict[str, str] = {}
    for st in _statements(m.group(1)):
        k = re.match(r"#(\d+)\s*=\s*(.*)\Z", st, re.DOTALL)
        if not k or k.group(1) in body:  # not an entity, or one defined twice
            return None
        body[k.group(1)] = re.sub(r"\s+", " ", k.group(2)).strip()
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


def compare_step(expected: str, got: str) -> str | None:
    e, g = step_graph(expected), step_graph(got)
    if g is None:
        return "not a STEP file"
    if e is None:
        return "content differs"
    if e[0] != g[0]:
        return "STEP header differs"
    if e[1] != g[1]:
        missing = sum((e[1] - g[1]).values())
        extra = sum((g[1] - e[1]).values())
        return f"STEP entities differ: {missing} of {sum(e[1].values())} expected not found, {extra} unexpected"
    return None


def gunzip(data: bytes) -> bytes | None:
    try:
        return gzip.decompress(data)
    except (OSError, EOFError):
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
    if version != 2 or length != len(data):
        raise ValueError(
            f"GLB header invalid (version {version}, length {length} of {len(data)})"
        )
    off, js, bin_ = 12, None, b""
    while off < len(data):
        if off + 8 > len(data):
            raise ValueError("GLB chunk header truncated")
        n, kind = struct.unpack_from("<I4s", data, off)
        if off + 8 + n > len(data):
            raise ValueError("GLB chunk truncated")
        chunk = data[off + 8 : off + 8 + n]
        if kind == b"JSON":
            js = json.loads(chunk.decode("utf-8").rstrip(" \0"))
        elif kind == b"BIN\0":
            bin_ = chunk
        off += 8 + n
    if js is None:
        raise ValueError("GLB without JSON")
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


def _float_spans(js) -> list[tuple[int, int]]:
    """(start, end) byte ranges of the binary chunk holding float accessors."""
    spans = []
    views = js.get("bufferViews", [])
    for acc in js.get("accessors", []):
        if acc.get("componentType") != 5126 or "bufferView" not in acc:
            continue
        v = views[acc["bufferView"]]
        start = v.get("byteOffset", 0) + acc.get("byteOffset", 0)
        n = acc["count"] * _COUNT.get(acc.get("type"), 1) * 4
        if v.get("byteStride", 0) in (0, _COUNT.get(acc.get("type"), 1) * 4):
            spans.append((start, start + n))
    return spans


def compare_glb(eb: bytes, gb: bytes, json_diff) -> str | None:
    try:
        ej, ebin = _glb(eb)
    except ValueError:
        return "content differs"
    try:
        gj, gbin = _glb(gb)
    except ValueError as x:
        return str(x)
    strip = lambda j: json.loads(_DATE.sub("<DATE>", json.dumps(j)))
    d = json_diff(strip(ej), strip(gj))
    if d:
        return f"glTF JSON {d}"
    if ebin == gbin:
        return None
    if len(ebin) != len(gbin):
        return f"binary chunk of {len(ebin)} bytes expected, got {len(gbin)}"
    e, g = np.frombuffer(ebin, np.uint8).copy(), np.frombuffer(gbin, np.uint8).copy()
    for a, b in _float_spans(ej):
        if not _close(e[a:b].view("<f4"), g[a:b].view("<f4")):
            return "vertex data differs"
        e[a:b] = g[a:b] = 0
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


def compare_binary_ply(eb: bytes, gb: bytes) -> str | None:
    end = b"end_header\n"
    ie, ig = eb.find(end), gb.find(end)
    if ig < 0:
        return "not a PLY file"
    if ie < 0:
        return "content differs"
    he, hg = eb[: ie + len(end)], gb[: ig + len(end)]
    if he != hg:
        return "PLY header differs"
    header = he.decode("ascii", "replace").splitlines()
    order = "<" if any("binary_little_endian" in l for l in header) else ">"
    be, bg = eb[len(he) :], gb[len(hg) :]
    if len(be) != len(bg):
        return f"PLY body of {len(be)} bytes expected, got {len(bg)}"
    # Fixed-size elements are compared field by field, floats within noise; the rest exactly.
    off, elems, cur = 0, [], None
    for l in header:
        w = l.split()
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


# ---------- 3D PDF ----------
# Creation and modification dates, and the random six-character title KiCad gives a 3D PDF.
_PDF_VOLATILE = re.compile(rb"(/(?:CreationDate|ModDate|Title) \()([^)]*)\)")


def is_3d_pdf(data: bytes) -> bool:
    return data[:5] == b"%PDF-" and (
        b"/U3D" in data or b"/3D" in data or b"/PRC" in data
    )


def normalise_pdf(data: bytes) -> bytes:
    """A 3D PDF with its dates and title blanked, every byte offset kept."""
    return _PDF_VOLATILE.sub(lambda m: m.group(1) + b"x" * len(m.group(2)) + b")", data)


# ---------- rendered images ----------
NOISE = 48  # levels (0-255) a channel may differ by: the ray tracer's sampling noise
MAX_SHARE = 0.005  # share of pixels allowed beyond the noise (scattered speckle)
BLOCK = 8
MAX_IN_BLOCK = 32  # pixels beyond the noise in one 8x8 block: a local difference


def _image(data: bytes) -> tuple[str, np.ndarray]:
    """(format, RGBA pixels) of a PNG or JPEG file."""
    from PIL import Image

    im = Image.open(io.BytesIO(data))
    im.load()
    return im.format, np.asarray(im.convert("RGBA"), dtype=np.float32)


def compare_image(eb: bytes, gb: bytes) -> str | None:
    """None if two rendered images match within the ray tracer's noise."""
    try:
        fa, a = _image(eb)
    except Exception as x:
        raise EvaluationError("recorded image cannot be decoded") from x
    try:
        fb, b = _image(gb)
    except Exception:  # noqa: BLE001 - a submitted file that is not an image fails
        return "not an image"
    if fa != fb:
        return f"{fa} image expected, got {fb}"
    if a.shape != b.shape:
        return f"image of {a.shape[1]}x{a.shape[0]} px expected, got {b.shape[1]}x{b.shape[0]}"
    bad = np.abs(a - b).max(axis=-1) > NOISE
    share = float(bad.mean())
    if share > MAX_SHARE:
        return f"{share:.1%} of the image differs"
    from .render import worst_block

    worst = worst_block(bad)
    if worst >= MAX_IN_BLOCK:
        return f"image differs locally ({worst} pixels in an {BLOCK}x{BLOCK} block)"
    return None
