"""Canonical comparators for SolidCraft v0.77.0 outputs.

Supports:
- JSON (volatile timing/port/path normalization, strict bool != int, numeric tolerances)
- CAD geometry cross-open comparison (.sc, .step, .iges, .stl, .obj, .3mf, .glb, .usda, .usdz)
  by evaluating both gold and submission outputs through root-owned gold `solidcraft-cli eval`
  under unprivileged UID 10002 (no arbitrary code execution, NETNS isolated) and comparing
  body counts, volumes, surface areas, bounding boxes, and centers of mass.
- Raster images (.png) via ImageMagick pixel AE / fuzz tolerance (running as UID 10002).
- PDFs (.pdf) via pdftoppm rasterization + PNG comparison.
- Text / DXF / SVG / CSV / URDF with path and timestamp masking.
"""
from __future__ import annotations

import base64
import grp
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from .harness import NETNS, netns_works

COMPARE_UID = 10002
VOLATILE_KEYS = {
    "ms",
    "seconds",
    "elapsed_ms",
    "duration_ms",
    "wall_ms",
    "time_ms",
    "build_ms",
    "pid",
    "port",
    "token",
    "timestamp",
    "revision",
}
CAD_EVAL_EXTS = {".sc", ".step", ".stp", ".iges", ".igs", ".stl", ".obj", ".3mf", ".glb", ".usda", ".usdz"}


_BASE36_ID_RE = re.compile(r"^[0-9a-z]{13}$")
_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_BASE36_ID_KEYS = {
    "id", "source", "drawing", "sheet", "view", "table", "parent",
    "view_id", "revision_id", "note", "frame", "balloon", "parts_list", "datum", "dimension",
}
_EPOCH_KEYS = {"at", "changed", "made"}


def _is_volatile_key(k: str) -> bool:
    return k in VOLATILE_KEYS or k.endswith("_ms")


def mask_text(text: str, prefixes: tuple[str, ...] = ()) -> str:
    out = text
    for pref in prefixes:
        if pref:
            out = out.replace(pref, "<WORKDIR>")
    out = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:<PORT>", out)
    out = re.sub(r"--control\s+\d+", "--control <PORT>", out)
    out = re.sub(r"/tmp/solidcraft-mcp-[0-9a-f-]+", "/tmp/solidcraft-mcp-<ID>", out)
    out = re.sub(r'"([a-zA-Z0-9_]*_ms|ms|seconds)"\s*:\s*[0-9.eE+-]+', r'"\1": 0', out)
    out = re.sub(
        r'("(?:id|source|drawing|sheet|view|table|parent|view_id|revision_id|note|frame|balloon|parts_list|datum|dimension)"\s*:\s*)"[0-9a-z]{13}"',
        r'\1"<ID>"',
        out,
    )
    out = re.sub(r'("guid"\s*:\s*)"[0-9a-f]{32}"', r'\1"<GUID>"', out)
    out = re.sub(r"\bID [0-9a-f]{12}\b", "ID <HASH>", out)
    out = re.sub(r'data-object="[0-9]+"', 'data-object="<OBJ>"', out)
    out = re.sub(r'(id="[a-zA-Z0-9_-]*?)[0-9a-z]{13}([^"]*")', r"\1<ID>\2", out)
    out = re.sub(r"(into the plugin cache in )[0-9.]+ s\b", r"\1<TIME> s", out)
    return out


class _McpJsonText:
    """Tagged wrapper for JSON-encoded MCP TextContent.text strings so raw objects never match strings."""

    __slots__ = ("value",)

    def __init__(self, value: Any) -> None:
        self.value = value


class _ExactSchema:
    """Tagged wrapper for JSON Schema objects compared with exact numeric/integer constraint semantics."""

    __slots__ = ("value",)

    def __init__(self, value: dict[str, Any]) -> None:
        self.value = value


class _UrdfInertia:
    """Tagged wrapper for URDF <inertia> attributes compared relative to the tensor's own scale."""

    __slots__ = ("attrs",)

    def __init__(self, attrs: dict[str, Any]) -> None:
        self.attrs = attrs


_SCHEMA_NONNEG_INT_KEYS = {"minItems", "maxItems", "minLength", "maxLength", "minProperties", "maxProperties"}


_VAR_SIZE_EXPORT_EXTS = (
    ".svg", ".pdf", ".png", ".dxf",
    ".step", ".stp", ".iges", ".igs", ".stl", ".obj", ".3mf", ".glb", ".usda", ".usdz", ".sc",
)


class _McpPngData:
    """Tagged wrapper for base64 PNG payloads in MCP image responses (pixel-compared across PNG encoders)."""

    __slots__ = ("raw",)

    def __init__(self, raw: bytes) -> None:
        self.raw = raw


class _VolatileScalar:
    """Private sentinel for masked runtime volatile values so literal strings cannot forge a match."""

    __slots__ = ("kind",)

    def __init__(self, kind: str) -> None:
        self.kind = kind

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _VolatileScalar) and self.kind == other.kind

    def __repr__(self) -> str:
        return f"_VolatileScalar({self.kind!r})"

    def __str__(self) -> str:
        return f"<VOLATILE_{self.kind.upper()}>"


_VOL_NUM = _VolatileScalar("num")
_VOL_INT = _VolatileScalar("int")
_VOL_PORT = _VolatileScalar("port")
_VOL_PID = _VolatileScalar("pid")
_VOL_STR = _VolatileScalar("str")
_VOL_BYTES = _VolatileScalar("pos_bytes")
_VOL_HASH = _VolatileScalar("hash")
_VOL_EPOCH = _VolatileScalar("epoch")

_VOLATILE_NUM_KEYS = {"ms", "seconds", "elapsed_ms", "duration_ms", "wall_ms", "time_ms", "build_ms"}
_VOLATILE_INT_KEYS = {"pid", "port", "revision"}
_VOLATILE_STR_KEYS = {"token", "timestamp"}


def _mask_volatile_scalar(k: str, v: Any) -> tuple[bool, Any]:
    """Mask ONLY valid scalar runtime volatile values while preserving keys, types, ranges, and JSON Schema/params."""
    if isinstance(v, bool):
        return False, v
    if k in _VOLATILE_NUM_KEYS or k.endswith("_ms"):
        if v is None:
            return True, _VOL_NUM
        if isinstance(v, (int, float)):
            try:
                fv = float(v)
            except OverflowError:
                return False, v
            if math.isfinite(fv) and fv >= 0.0:
                return True, _VOL_NUM
    elif k == "port":
        if isinstance(v, int) and 1 <= v <= 65535:
            return True, _VOL_PORT
    elif k == "pid":
        if isinstance(v, int) and v >= 1:
            return True, _VOL_PID
    elif k == "revision":
        if isinstance(v, int) and v >= 0:
            return True, _VOL_INT
    elif k in _VOLATILE_STR_KEYS:
        if isinstance(v, str) and v:
            return True, _VOL_STR
        if k == "timestamp" and isinstance(v, (int, float)):
            try:
                fv = float(v)
            except OverflowError:
                return False, v
            if math.isfinite(fv) and fv >= 0.0:
                return True, _VOL_NUM
    return False, v


def strip_volatile(
    obj: Any,
    prefixes: tuple[str, ...] = (),
    *,
    _id_map: dict[str, str] | None = None,
    _guid_map: dict[str, str] | None = None,
    _in_schema: bool = False,
    _in_params: bool = False,
) -> Any:
    if _id_map is None:
        _id_map = {}
    if _guid_map is None:
        _guid_map = {}
    if isinstance(obj, dict):
        is_var_export = str(obj.get("path", "")).lower().endswith(_VAR_SIZE_EXPORT_EXTS)
        is_schema_obj = (
            _in_schema
            or "$schema" in obj
            or (obj.get("type") == "object" and isinstance(obj.get("properties"), dict))
        )
        out = {}
        for k, v in sorted(obj.items()):
            child_schema = is_schema_obj or (
                k in ("$defs", "definitions", "patternProperties", "inputSchema", "outputSchema")
                or (
                    k in ("input", "output")
                    and isinstance(v, dict)
                    and ("$schema" in v or (v.get("type") == "object" and isinstance(v.get("properties"), dict)))
                )
            )
            child_params = _in_params or (k == "params" and isinstance(v, dict))
            if (
                is_schema_obj
                and k == "required"
                and isinstance(v, list)
                and all(isinstance(x, str) for x in v)
                and len(set(v)) == len(v)
            ):
                out[k] = sorted(v)
                continue
            if not is_schema_obj and not _in_params:
                masked, mval = _mask_volatile_scalar(k, v)
                if masked:
                    out[k] = mval
                    continue
                if (
                    k.endswith("_ms")
                    and isinstance(v, dict)
                    and all(
                        isinstance(mv, (int, float))
                        and not isinstance(mv, bool)
                        and math.isfinite(float(mv))
                        and float(mv) >= 0.0
                        for mv in v.values()
                    )
                ):
                    out[k] = {mk: _VOL_NUM for mk in sorted(v)}
                    continue
            if k == "bytes" and is_var_export and not is_schema_obj and not _in_params:
                if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                    out[k] = _VOL_BYTES
                else:
                    out[k] = v
                continue
            if not is_schema_obj and not _in_params and k in _BASE36_ID_KEYS and isinstance(v, str) and _BASE36_ID_RE.match(v):
                out[k] = _id_map.setdefault(v, f"<ID_{len(_id_map)}>")
            elif not is_schema_obj and not _in_params and k == "pages" and isinstance(v, list) and all(isinstance(x, str) and _BASE36_ID_RE.match(x) for x in v):
                out[k] = [_id_map.setdefault(x, f"<ID_{len(_id_map)}>") for x in v]
            elif not is_schema_obj and not _in_params and k == "guid" and isinstance(v, str) and _HEX32_RE.match(v):
                out[k] = _guid_map.setdefault(v, f"<GUID_{len(_guid_map)}>")
            elif not is_schema_obj and not _in_params and k == "design_hash" and isinstance(v, str) and _HEX64_RE.match(v):
                out[k] = _VOL_HASH
            elif not is_schema_obj and not _in_params and k in _EPOCH_KEYS and isinstance(v, int) and not isinstance(v, bool) and v >= 1_500_000_000:
                out[k] = _VOL_EPOCH
            elif (
                not is_schema_obj
                and not _in_params
                and k == "data"
                and obj.get("type") == "image"
                and str(obj.get("mimeType", "")).lower() == "image/png"
                and isinstance(v, str)
            ):
                try:
                    raw_img = base64.b64decode(v, validate=True)
                except (ValueError, TypeError):
                    raw_img = b""
                if raw_img.startswith(b"\x89PNG\r\n\x1a\n"):
                    out[k] = _McpPngData(raw_img)
                else:
                    out[k] = v
            elif (
                not is_schema_obj
                and not _in_params
                and k == "text"
                and obj.get("type") == "text"
                and isinstance(v, str)
                and v.lstrip().startswith(("{", "["))
            ):
                try:
                    parsed = _loads_strict(v)
                    out[k] = _McpJsonText(strip_volatile(parsed, prefixes, _id_map=_id_map, _guid_map=_guid_map))
                except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
                    out[k] = mask_text(v, prefixes)
            else:
                child_val = strip_volatile(
                    v,
                    prefixes,
                    _id_map=_id_map,
                    _guid_map=_guid_map,
                    _in_schema=child_schema,
                    _in_params=child_params,
                )
                if child_schema and not is_schema_obj and isinstance(child_val, dict):
                    child_val = _ExactSchema(child_val)
                out[k] = child_val
        return _ExactSchema(out) if (is_schema_obj and not _in_schema) else out
    if isinstance(obj, list):
        # Drawing export view-stats lists come from an unordered map; sort deterministically BEFORE
        # allocating any unseen view IDs so both previously-mapped views (canonical ID order, even when
        # stats tie) and standalone reversed view lists normalize identically.
        if not _in_schema and not _in_params and obj and all(
            isinstance(x, dict)
            and isinstance(x.get("view"), str)
            and _BASE36_ID_RE.match(x["view"])
            and "stats" in x
            for x in obj
        ):
            def _view_sort_key(item: dict[str, Any]) -> tuple[tuple[int, int], str]:
                vid = item["view"]
                known = (0, int(_id_map[vid][4:-1])) if vid in _id_map else (1, 0)
                non_view = strip_volatile(
                    {kk: vv for kk, vv in item.items() if kk != "view"},
                    prefixes,
                    _id_map=dict(_id_map),
                    _guid_map=dict(_guid_map),
                )
                return (known, json.dumps(non_view, sort_keys=True, default=repr))

            ordered = sorted(obj, key=_view_sort_key)
            return [strip_volatile(x, prefixes, _id_map=_id_map, _guid_map=_guid_map) for x in ordered]
        return [
            strip_volatile(x, prefixes, _id_map=_id_map, _guid_map=_guid_map, _in_schema=_in_schema, _in_params=_in_params)
            for x in obj
        ]
    if isinstance(obj, str):
        return obj if _in_schema else mask_text(obj, prefixes)
    return obj


def _compare_mcp_png_bytes(a: bytes, b: bytes) -> bool:
    if a == b:
        return True
    td = Path(tempfile.mkdtemp(prefix="mcp_png_"))
    try:
        pa, pb = td / "ref.png", td / "sub.png"
        pa.write_bytes(a)
        pb.write_bytes(b)
        ok, _why = compare_png(pa, pb, fuzz_pct=2.0, max_diff_ratio=0.005)
        return ok
    finally:
        shutil.rmtree(td, ignore_errors=True)


def _schema_exact_equal(a: Any, b: Any, *, key: str = "") -> bool:
    """Compare JSON Schema structures with exact value equality and valid non-negative integer keyword checks."""
    if isinstance(a, _ExactSchema):
        a = a.value
    if isinstance(b, _ExactSchema):
        b = b.value
    if key in _SCHEMA_NONNEG_INT_KEYS:
        if isinstance(a, bool) or isinstance(b, bool):
            return False
        if not (isinstance(a, int) and a >= 0 and isinstance(b, int) and b >= 0):
            return False
        return a == b
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if isinstance(a, float) and math.isnan(a):
            return False
        if isinstance(b, float) and math.isnan(b):
            return False
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_schema_exact_equal(a[k], b[k], key=k) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(_schema_exact_equal(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def _urdf_inertia_close(ra: dict[str, Any], sb: dict[str, Any]) -> bool:
    """Compare URDF <inertia> tensors relative to their own Frobenius/max magnitude so small tensors cannot zero out."""
    if ra.keys() != sb.keys():
        return False
    comp_keys = ("ixx", "ixy", "ixz", "iyy", "iyz", "izz")
    r_vals: list[float] = []
    s_vals: list[float] = []
    for k in comp_keys:
        if k in ra:
            rv, sv = ra[k], sb[k]
            if not (isinstance(rv, (int, float)) and not isinstance(rv, bool) and isinstance(sv, (int, float)) and not isinstance(sv, bool)):
                if rv != sv:
                    return False
                continue
            r_vals.append(float(rv))
            s_vals.append(float(sv))
    scale = max([abs(v) for v in (*r_vals, *s_vals)], default=0.0)
    tol = max(1e-12, 1e-3 * scale)
    for k in ra:
        rv, sv = ra[k], sb[k]
        if k in comp_keys and isinstance(rv, (int, float)) and not isinstance(rv, bool) and isinstance(sv, (int, float)) and not isinstance(sv, bool):
            if math.isnan(float(rv)) or math.isnan(float(sv)):
                return False
            if abs(float(rv) - float(sv)) > tol:
                return False
        elif not _json_close(rv, sv, rel_tol=1e-3, abs_tol=1e-4):
            return False
    return True


def _json_close(
    a: Any,
    b: Any,
    *,
    rel_tol: float = 1e-4,
    abs_tol: float = 1e-5,
    strict_zero: bool = False,
) -> bool:
    if isinstance(a, _ExactSchema) or isinstance(b, _ExactSchema):
        if not (isinstance(a, _ExactSchema) and isinstance(b, _ExactSchema)):
            return False
        return _schema_exact_equal(a.value, b.value)
    if isinstance(a, _UrdfInertia) or isinstance(b, _UrdfInertia):
        if not (isinstance(a, _UrdfInertia) and isinstance(b, _UrdfInertia)):
            return False
        return _urdf_inertia_close(a.attrs, b.attrs)
    if isinstance(a, _VolatileScalar) or isinstance(b, _VolatileScalar):
        return isinstance(a, _VolatileScalar) and isinstance(b, _VolatileScalar) and a.kind == b.kind
    if isinstance(a, _McpPngData) or isinstance(b, _McpPngData):
        if not (isinstance(a, _McpPngData) and isinstance(b, _McpPngData)):
            return False
        return _compare_mcp_png_bytes(a.raw, b.raw)
    if isinstance(a, _McpJsonText) or isinstance(b, _McpJsonText):
        if not (isinstance(a, _McpJsonText) and isinstance(b, _McpJsonText)):
            return False
        return _json_close(a.value, b.value, rel_tol=rel_tol, abs_tol=abs_tol, strict_zero=strict_zero)
    # Enforce strict bool != int distinction
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        try:
            fa, fb = float(a), float(b)
        except OverflowError:
            return isinstance(a, int) and isinstance(b, int) and a == b
        if math.isnan(fa) or math.isnan(fb):
            return False
        if strict_zero and ((fa == 0.0) != (fb == 0.0)):
            return False
        return math.isclose(fa, fb, rel_tol=rel_tol, abs_tol=abs_tol)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_json_close(a[k], b[k], rel_tol=rel_tol, abs_tol=abs_tol, strict_zero=strict_zero) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(
            _json_close(x, y, rel_tol=rel_tol, abs_tol=abs_tol, strict_zero=strict_zero)
            for x, y in zip(a, b, strict=True)
        )
    return a == b


def _reject_json_constant(val: str) -> Any:
    raise ValueError(f"non-standard JSON token: {val}")


def _loads_strict(text: str) -> Any:
    """Parse strict RFC 8259 JSON, rejecting NaN/Infinity/-Infinity before any normalization."""
    return json.loads(text, parse_constant=_reject_json_constant)


def compare_json(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
    *,
    rel_tol: float = 1e-4,
    abs_tol: float = 1e-5,
) -> bool:
    try:
        r_raw = _loads_strict(ref_text)
        s_raw = _loads_strict(sub_text)
    except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
        return False
    if _is_jsonrpc_obj(r_raw):
        if not _is_jsonrpc_obj(s_raw):
            return False
        if ("id" in r_raw) != ("id" in s_raw):
            return False
        if "id" in r_raw and (type(r_raw["id"]) is not type(s_raw["id"]) or r_raw["id"] != s_raw["id"]):
            return False
    try:
        ra = strip_volatile(r_raw, ref_prefixes)
        sb = strip_volatile(s_raw, sub_prefixes)
        return _json_close(ra, sb, rel_tol=rel_tol, abs_tol=abs_tol)
    except RecursionError:
        return False


def compare_text(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> bool:
    return mask_text(ref_text, ref_prefixes).strip() == mask_text(sub_text, sub_prefixes).strip()


def _validate_png_container(path: Path) -> tuple[bool, str]:
    """Validate that path is a genuine PNG container (signature + IHDR + intact chunk framing + IEND)."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return False, f"png read error: {exc}"
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return False, "invalid png signature"
    pos = 8
    saw_ihdr = False
    saw_iend = False
    n = len(data)
    while pos + 12 <= n:
        clen = int.from_bytes(data[pos : pos + 4], "big")
        ctype = data[pos + 4 : pos + 8]
        end = pos + 12 + clen
        if end > n:
            return False, "truncated png chunk"
        if pos == 8:
            if ctype != b"IHDR" or clen != 13:
                return False, "png missing valid IHDR"
            w = int.from_bytes(data[pos + 8 : pos + 12], "big")
            h = int.from_bytes(data[pos + 12 : pos + 16], "big")
            if w <= 0 or h <= 0:
                return False, "png invalid dimensions"
            saw_ihdr = True
        pos = end
        if ctype == b"IEND":
            if clen != 0:
                return False, "png invalid IEND"
            saw_iend = True
            break
    if not saw_ihdr or not saw_iend:
        return False, "png missing IHDR/IEND"
    return True, "ok"


def _validate_ico_container(path: Path) -> tuple[bool, str]:
    """Validate that path is a genuine ICO container (ICONDIR header + in-bounds directory entries)."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return False, f"ico read error: {exc}"
    n = len(data)
    if n < 22:
        return False, "ico too short"
    reserved = int.from_bytes(data[0:2], "little")
    ico_type = int.from_bytes(data[2:4], "little")
    count = int.from_bytes(data[4:6], "little")
    if reserved != 0 or ico_type != 1 or count < 1:
        return False, f"invalid ico header(reserved={reserved},type={ico_type},count={count})"
    header_end = 6 + 16 * count
    if n < header_end:
        return False, "truncated ico directory"
    for i in range(count):
        base = 6 + 16 * i
        size = int.from_bytes(data[base + 8 : base + 12], "little")
        offset = int.from_bytes(data[base + 12 : base + 16], "little")
        if size <= 0 or offset < header_end or offset + size > n:
            return False, f"invalid ico entry {i}(offset={offset},size={size})"
    return True, "ok"


def _make_private_cmp_dir(cmp_root: Path, prefix: str) -> Path:
    """Create a comparison directory readable ONLY by root and COMPARE_UID (never concurrent worker UIDs)."""
    cmp_root.mkdir(parents=True, exist_ok=True, mode=0o750)
    if os.geteuid() == 0:
        os.chown(cmp_root, 0, COMPARE_UID)
    os.chmod(cmp_root, 0o750)
    td = Path(tempfile.mkdtemp(prefix=prefix, dir=cmp_root))
    if os.geteuid() == 0:
        os.chown(td, 0, COMPARE_UID)
    os.chmod(td, 0o750)
    return td


def _stage_cmp_copy(src: Path, dst: Path) -> None:
    """Copy a file into a private comparison directory with mode 0640 root:COMPARE_UID."""
    shutil.copy2(src, dst)
    if os.geteuid() == 0:
        os.chown(dst, 0, COMPARE_UID)
    os.chmod(dst, 0o640)


def compare_png(
    ref_png: Path,
    sub_png: Path,
    *,
    fuzz_pct: float = 2.0,
    max_diff_ratio: float = 0.005,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
    check_sparse_ink: bool = True,
) -> tuple[bool, str]:
    if not ref_png.is_file() or not sub_png.is_file():
        return False, "missing png"
    ok_r, why_r = _validate_png_container(ref_png)
    if not ok_r:
        return False, f"ref {why_r}"
    ok_s, why_s = _validate_png_container(sub_png)
    if not ok_s:
        return False, f"sub {why_s}"
    if hashlib.sha256(ref_png.read_bytes()).hexdigest() == hashlib.sha256(sub_png.read_bytes()).hexdigest():
        return True, "exact"

    td = _make_private_cmp_dir(cmp_root, "png_")
    try:
        r_copy = td / "ref.png"
        s_copy = td / "sub.png"
        _stage_cmp_copy(ref_png, r_copy)
        _stage_cmp_copy(sub_png, s_copy)

        who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": []} if os.geteuid() == 0 else {}
        prefix = NETNS if (os.geteuid() == 0 and netns_works(COMPARE_UID)) else []

        id_r = subprocess.run(
            [*prefix, "identify", "-format", "%w %h", f"png:{r_copy}"],
            capture_output=True, text=True, timeout=30, check=False, **who,
        )
        id_s = subprocess.run(
            [*prefix, "identify", "-format", "%w %h", f"png:{s_copy}"],
            capture_output=True, text=True, timeout=30, check=False, **who,
        )
        if id_r.returncode != 0 or id_s.returncode != 0:
            return False, "identify failed"
        if id_r.stdout.strip() != id_s.stdout.strip():
            return False, f"dim mismatch: {id_r.stdout.strip()} vs {id_s.stdout.strip()}"
        w, h = (int(x) for x in id_r.stdout.strip().split())
        total_px = max(1, w * h)

        cmp_p = subprocess.run(
            [*prefix, "compare", "-metric", "AE", "-fuzz", f"{fuzz_pct}%", f"png:{r_copy}", f"png:{s_copy}", "null:"],
            capture_output=True, text=True, timeout=60, check=False, **who,
        )
        toks = (cmp_p.stderr or cmp_p.stdout).strip().split()
        try:
            ae = int(float(toks[0]))
        except (IndexError, ValueError):
            return False, f"compare parse error: {(cmp_p.stderr or cmp_p.stdout)[:120]}"
        ratio = ae / total_px
        if ratio > max_diff_ratio:
            return False, f"ae={ae}/{total_px} ({ratio:.4%})"

        # Guard sparse line-art drawings on light or transparent paper: reject blank pages, missing interior parts
        # inside a shared sheet border/title block, or missing views even when whole-page AE is small.
        if check_sparse_ink and ae > 0:
            # Detect transparent-background drawings (corner pixel alpha < 0.5): if transparent background,
            # Detect background color/alpha from reference corner (0,0):
            # - Check %[channels] first (in IM6, p{0,0}.a on an opaque RGB image without alpha returns R, not 1.0!).
            # - Transparent background (has alpha channel AND corner alpha < 0.5): foreground is opaque pixels (`alpha >= 50%`).
            # - Opaque background (light OR dark, e.g. white sheet or #171b20 dark viewport):
            #   foreground is pixels differing from the reference corner color by > 8% fuzz (flat ops, no nested parens).
            corner_p = subprocess.run(
                [*prefix, "convert", f"png:{r_copy}", "-format", "%[fx:p{0,0}.a] %[fx:round(255*p{0,0}.r)] %[fx:round(255*p{0,0}.g)] %[fx:round(255*p{0,0}.b)] %[channels]", "info:"],
                capture_output=True, text=True, timeout=15, check=False, **who,
            )
            transparent_bg = False
            bg_rgb = "srgb(255,255,255)"
            if corner_p.returncode == 0:
                ctoks = corner_p.stdout.strip().split()
                if len(ctoks) >= 5:
                    try:
                        channels_str = " ".join(ctoks[4:]).lower()
                        has_alpha = "a" in channels_str
                        transparent_bg = has_alpha and float(ctoks[0]) < 0.5
                        bg_rgb = f"srgb({int(float(ctoks[1]))},{int(float(ctoks[2]))},{int(float(ctoks[3]))})"
                    except ValueError:
                        pass

            # Precompute binary foreground ink masks (white=1.0 foreground ink, black=0.0 background) once per image.
            # Using `-compose Difference` against reference corner `bg_rgb` measures true color distance to background
            # without ever colliding with black-on-white or white-on-dark strokes!
            masks_dir = td / "masks"
            masks_dir.mkdir(mode=0o700, exist_ok=True)
            if os.geteuid() == 0:
                os.chown(masks_dir, COMPARE_UID, COMPARE_UID)
            mask_r = masks_dir / "mask_r.png"
            mask_s = masks_dir / "mask_s.png"
            if transparent_bg:
                mask_cmd_tail = ["-alpha", "extract", "-threshold", "50%"]
            else:
                mask_cmd_tail = [
                    "-background", bg_rgb, "-alpha", "remove", "-alpha", "off",
                    "(", "+clone", "-fill", bg_rgb, "-colorize", "100%", ")",
                    "-compose", "Difference", "-composite",
                    "-colorspace", "Gray", "-threshold", "8%",
                ]
            mr_p = subprocess.run(
                [*prefix, "convert", f"png:{r_copy}", *mask_cmd_tail, f"png:{mask_r}"],
                capture_output=True, text=True, timeout=30, check=False, **who,
            )
            ms_p = subprocess.run(
                [*prefix, "convert", f"png:{s_copy}", *mask_cmd_tail, f"png:{mask_s}"],
                capture_output=True, text=True, timeout=30, check=False, **who,
            )
            if mr_p.returncode == 0 and ms_p.returncode == 0 and mask_r.is_file() and mask_s.is_file():
                ink_mean_expr = "%w %h %[fx:mean]"

                def _region_ink_check(crop_args: list[str], label: str) -> tuple[bool, str]:
                    ink_r = subprocess.run(
                        [*prefix, "convert", f"png:{mask_r}", *crop_args, "-format", ink_mean_expr, "info:"],
                        capture_output=True, text=True, timeout=30, check=False, **who,
                    )
                    ink_s = subprocess.run(
                        [*prefix, "convert", f"png:{mask_s}", *crop_args, "-format", ink_mean_expr, "info:"],
                        capture_output=True, text=True, timeout=30, check=False, **who,
                    )
                    if ink_r.returncode != 0 or ink_s.returncode != 0:
                        return True, "ok"
                    try:
                        rw, rh, ri_s = ink_r.stdout.strip().split()
                        _sw, _sh, si_s = ink_s.stdout.strip().split()
                        region_px = max(1, int(rw) * int(rh))
                        ri = float(ri_s)
                        si = float(si_s)
                    except ValueError:
                        return True, "ok"
                    if ri <= 0.0 or ri > 0.25:
                        return True, "ok"
                    ref_ink_px = ri * region_px
                    if ref_ink_px < 4.0:
                        return True, "ok"
                    if crop_args:
                        rcmp = subprocess.run(
                            [
                                *prefix, "compare", "-metric", "AE", "-fuzz", f"{fuzz_pct}%",
                                "(", f"png:{r_copy}", *crop_args, ")",
                                "(", f"png:{s_copy}", *crop_args, ")",
                                "null:",
                            ],
                            capture_output=True, text=True, timeout=30, check=False, **who,
                        )
                        rtoks = (rcmp.stderr or rcmp.stdout).strip().split()
                        try:
                            rae = int(float(rtoks[0]))
                        except (IndexError, ValueError):
                            rae = ae
                    else:
                        rae = ae
                    if si < 0.25 * ri or si > 4.0 * ri:
                        return False, f"sparse_{label}_ink_mismatch(ref_ink={ri:.5f},sub_ink={si:.5f},ae={rae})"
                    return True, "ok"

                ok_full, why_full = _region_ink_check([], "page")
                if not ok_full:
                    return False, why_full
                # Exclude outer 7% sheet border/frame so a shared frame cannot mask a missing interior part.
                if w >= 100 and h >= 100:
                    mx, my = max(1, int(w * 0.07)), max(1, int(h * 0.07))
                    iw, ih = max(1, w - 2 * mx), max(1, h - 2 * my)
                    crop_args = ["-crop", f"{iw}x{ih}+{mx}+{my}", "+repage"]
                    ok_int, why_int = _region_ink_check(crop_args, "interior")
                    if not ok_int:
                        return False, why_int

                    def _tile_dilated_mismatch(src_a: Path, src_b: Path, tag: str) -> tuple[bool, str]:
                        p_un = subprocess.run(
                            [
                                *prefix, "convert",
                                "(", f"png:{src_a}", *crop_args, ")",
                                "(", f"png:{src_b}", *crop_args, "-morphology", "Dilate", "Disk:2", ")",
                                "-compose", "MinusSrc", "-composite",
                                "-crop", "4x4@", "+repage",
                                "-format", "%w %h %[fx:mean]\n", "info:",
                            ],
                            capture_output=True, text=True, timeout=30, check=False, **who,
                        )
                        p_ink = subprocess.run(
                            [
                                *prefix, "convert", f"png:{src_a}", *crop_args,
                                "-crop", "4x4@", "+repage",
                                "-format", "%w %h %[fx:mean]\n", "info:",
                            ],
                            capture_output=True, text=True, timeout=30, check=False, **who,
                        )
                        if p_un.returncode != 0 or p_ink.returncode != 0:
                            return True, "ok"
                        u_lines = [ln.strip() for ln in p_un.stdout.splitlines() if ln.strip()]
                        i_lines = [ln.strip() for ln in p_ink.stdout.splitlines() if ln.strip()]
                        if len(u_lines) != len(i_lines):
                            return True, "ok"
                        for ti, (ul, il) in enumerate(zip(u_lines, i_lines, strict=True)):
                            try:
                                tw, th, um_s = ul.split()
                                _iw, _ih, ink_s = il.split()
                                tpx = max(1, int(tw) * int(th))
                                ink = float(ink_s)
                                um = float(um_s)
                            except ValueError:
                                continue
                            ink_px = ink * tpx
                            if 0.0 < ink <= 0.25 and ink_px >= 40.0 and (um / ink) > 0.40:
                                return False, f"sparse_tile_overlap_mismatch({tag},tile={ti},ink_px={ink_px:.0f},unmatched={um / ink:.2%})"
                        return True, "ok"

                    ok_fwd, why_fwd = _tile_dilated_mismatch(mask_r, mask_s, "ref_unmatched")
                    if not ok_fwd:
                        return False, why_fwd
                    ok_rev, why_rev = _tile_dilated_mismatch(mask_s, mask_r, "sub_extra")
                    if not ok_rev:
                        return False, why_rev

        return True, f"ae={ae}/{total_px} ({ratio:.4%})"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def _is_jsonrpc_obj(obj: Any) -> bool:
    return isinstance(obj, dict) and obj.get("jsonrpc") == "2.0"


def compare_json_lines(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
    *,
    rel_tol: float = 1e-4,
    abs_tol: float = 1e-5,
) -> tuple[bool, bool]:
    """Compare NDJSON / JSON-RPC stdio streams message-by-message with strict RFC 8259 decoding.

    Returns (ref_is_ndjson, matched). When reference lines parse as JSON-RPC 2.0 envelopes,
    disallows plain-text fallback, enforces strict JSON decoding (rejecting NaN/Infinity even in
    volatile fields), and compares each message's `id` with exact type and value equality.
    """
    def _split_lf_lines(text: str) -> tuple[list[str] | None, bool]:
        """Split strictly on LF (allowing CRLF, rejecting bare CR inside lines)."""
        out: list[str] = []
        for raw in text.split("\n"):
            if raw.endswith("\r"):
                raw = raw[:-1]
            if "\r" in raw:
                return None, False
            s = raw.strip()
            if s:
                out.append(s)
        return out, True

    r_lines, r_lf_ok = _split_lf_lines(ref_text)
    if not r_lf_ok or not r_lines:
        return False, False
    try:
        r_raw = [_loads_strict(ln) for ln in r_lines]
    except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
        return False, False
    if not all(isinstance(x, (dict, list)) for x in r_raw):
        return False, False
    ref_is_rpc = all(_is_jsonrpc_obj(x) for x in r_raw)
    s_lines, s_lf_ok = _split_lf_lines(sub_text)
    if not s_lf_ok or not s_lines:
        return True, False
    try:
        s_raw = [_loads_strict(ln) for ln in s_lines]
    except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
        # Reference is valid structured JSON/NDJSON -> never fall back to plain-text masking!
        return True, False
    if len(r_raw) != len(s_raw):
        return True, False
    ref_id_map: dict[str, str] = {}
    ref_guid_map: dict[str, str] = {}
    sub_id_map: dict[str, str] = {}
    sub_guid_map: dict[str, str] = {}
    try:
        for ra_orig, sb_orig in zip(r_raw, s_raw, strict=True):
            if ref_is_rpc:
                if not _is_jsonrpc_obj(sb_orig):
                    return True, False
                if ("id" in ra_orig) != ("id" in sb_orig):
                    return True, False
                if "id" in ra_orig:
                    rid, sid = ra_orig["id"], sb_orig["id"]
                    if type(rid) is not type(sid) or rid != sid:
                        return True, False
            ra = strip_volatile(ra_orig, ref_prefixes, _id_map=ref_id_map, _guid_map=ref_guid_map)
            sb = strip_volatile(sb_orig, sub_prefixes, _id_map=sub_id_map, _guid_map=sub_guid_map)
            if not _json_close(ra, sb, rel_tol=rel_tol, abs_tol=abs_tol):
                return True, False
    except RecursionError:
        return True, False
    return True, True


def _validate_pdf_container(path: Path) -> tuple[bool, str]:
    """Validate genuine PDF container signature (%PDF- header and %%EOF trailer marker)."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return False, f"pdf read error: {exc}"
    if len(data) < 16 or not data.startswith(b"%PDF-"):
        return False, "invalid pdf signature"
    if b"%%EOF" not in data[-2048:]:
        return False, "pdf missing %%EOF trailer"
    return True, "ok"


def compare_pdf(ref_pdf: Path, sub_pdf: Path, *, cmp_root: Path = Path("/tmp/solidcraft-png-cmp")) -> tuple[bool, str]:
    """Validate PDF containers, rasterize ALL pages under UID 10002, and compare."""
    if not ref_pdf.is_file() or not sub_pdf.is_file():
        return False, "missing pdf"
    ok_r, why_r = _validate_pdf_container(ref_pdf)
    if not ok_r:
        return False, f"ref {why_r}"
    ok_s, why_s = _validate_pdf_container(sub_pdf)
    if not ok_s:
        return False, f"sub {why_s}"
    td = _make_private_cmp_dir(cmp_root, "pdf_")
    try:
        r_copy, s_copy = td / "ref.pdf", td / "sub.pdf"
        _stage_cmp_copy(ref_pdf, r_copy)
        _stage_cmp_copy(sub_pdf, s_copy)

        out_dir = td / "out"
        out_dir.mkdir(mode=0o700)
        who: dict[str, Any] = {}
        prefix: list[str] = []
        if os.geteuid() == 0:
            os.chown(out_dir, COMPARE_UID, COMPARE_UID)
            who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": []}
            if netns_works(COMPARE_UID):
                prefix = list(NETNS)

        for tag, p in (("r", r_copy), ("s", s_copy)):
            res = subprocess.run(
                [*prefix, "pdftoppm", "-png", "-r", "120", str(p), str(out_dir / tag)],
                capture_output=True, text=True, timeout=60, check=False, **who,
            )
            if res.returncode != 0:
                return False, f"pdftoppm {tag} failed: {res.stderr.strip()[:120]}"

        r_pages = sorted(out_dir.glob("r-*.png"))
        s_pages = sorted(out_dir.glob("s-*.png"))
        if not r_pages:
            return False, "pdftoppm produced zero ref pages"
        if len(r_pages) != len(s_pages):
            return False, f"pdf page count mismatch: {len(r_pages)} vs {len(s_pages)}"
        for idx, (rp, sp) in enumerate(zip(r_pages, s_pages, strict=True), start=1):
            ok, why = compare_png(rp, sp, fuzz_pct=3.0, max_diff_ratio=0.01, cmp_root=cmp_root)
            if not ok:
                return False, f"pdf page {idx}/{len(r_pages)} mismatch: {why}"
        return True, f"pdf_pages={len(r_pages)}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def eval_cad_with_gold(gold_cli: Path, cad_file: Path, *, cmp_root: Path = Path("/tmp/solidcraft-png-cmp")) -> tuple[dict | None, str]:
    """Cross-open a CAD file (.sc/.step/.iges/.stl/.obj/.3mf/.glb) with gold CLI under UID 10002 + NETNS."""
    if not cad_file.is_file():
        return None, "missing cad file"
    td = _make_private_cmp_dir(cmp_root, "cad_")
    try:
        target = td / cad_file.name
        _stage_cmp_copy(cad_file, target)
        home = td / "home"
        home.mkdir()
        who: dict[str, Any] = {}
        prefix: list[str] = []
        if os.geteuid() == 0:
            os.chown(home, COMPARE_UID, COMPARE_UID)
            extra_gids: list[int] = []
            try:
                extra_gids.append(grp.getgrnam("goldcmp").gr_gid)
            except KeyError:
                pass
            who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": extra_gids}
            if netns_works(COMPARE_UID):
                prefix = list(NETNS)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LC_ALL": "C.UTF-8"}
        p = subprocess.run(
            [*prefix, str(gold_cli), "eval", str(target)],
            capture_output=True, text=True, timeout=90, env=env, check=False, **who,
        )
        if p.returncode != 0:
            return None, f"gold eval rc={p.returncode}: {p.stderr.strip()[:160]}"
        return json.loads(p.stdout), "ok"
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return None, f"gold eval error: {exc}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def _validate_usdz_package(usdz_path: Path) -> tuple[bool, str]:
    """Validate USDZ archive structure (uncompressed ZIP_STORED container with a USD scene root)."""
    try:
        with zipfile.ZipFile(usdz_path, "r") as zf:
            infos = zf.infolist()
            if not infos:
                return False, "empty usdz archive"
            has_usd = any(i.filename.lower().endswith((".usd", ".usda", ".usdc")) for i in infos)
            if not has_usd:
                return False, "usdz missing usd scene entry"
            for info in infos:
                if info.compress_type != zipfile.ZIP_STORED:
                    return False, f"usdz entry {info.filename} is compressed (must be ZIP_STORED)"
            return True, "ok"
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError) as exc:
        return False, f"invalid usdz zip: {exc}"


_STEP_ENTITY_RE = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*$", re.DOTALL)


def _split_step_statements(raw: str) -> tuple[list[str] | None, str | None]:
    """Split ISO 10303-21 STEP text into semicolon-delimited statements while respecting strings and /* comments */."""
    stmts: list[str] = []
    cur: list[str] = []
    in_quote = False
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if in_quote:
            cur.append(ch)
            if ch == "'":
                if i + 1 < n and raw[i + 1] == "'":
                    cur.append("'")
                    i += 2
                    continue
                in_quote = False
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            end = raw.find("*/", i + 2)
            if end < 0:
                return None, "unterminated STEP comment"
            cur.append(" ")
            i = end + 2
            continue
        if ch == "'":
            in_quote = True
            cur.append(ch)
            i += 1
            continue
        if ch == ";":
            stmt = "".join(cur).strip()
            if stmt:
                stmts.append(stmt)
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    if in_quote:
        return None, "unterminated STEP string literal"
    tail = "".join(cur).strip()
    if tail:
        return None, f"trailing unterminated STEP token: {tail[:40]!r}"
    return stmts, None


def _parse_step_p21_args(arg_str: str) -> tuple[list[Any] | None, str | None]:
    """Parse ISO 10303-21 header parameter list into Python strings and tuples of strings/values."""
    s = arg_str
    n = len(s)
    pos = 0

    def _skip_ws() -> None:
        nonlocal pos
        while pos < n and s[pos].isspace():
            pos += 1

    def _parse_value() -> tuple[Any, str | None]:
        nonlocal pos
        _skip_ws()
        if pos >= n:
            return None, "unexpected end of argument list"
        ch = s[pos]
        if ch == "'":
            pos += 1
            chars: list[str] = []
            while pos < n:
                c = s[pos]
                if c == "'":
                    if pos + 1 < n and s[pos + 1] == "'":
                        chars.append("'")
                        pos += 2
                        continue
                    pos += 1
                    return "".join(chars), None
                chars.append(c)
                pos += 1
            return None, "unterminated string in header record"
        if ch == "(":
            pos += 1
            items: list[Any] = []
            _skip_ws()
            if pos < n and s[pos] == ")":
                pos += 1
                return tuple(items), None
            while True:
                val, err = _parse_value()
                if err is not None:
                    return None, err
                items.append(val)
                _skip_ws()
                if pos >= n:
                    return None, "unclosed list in header record"
                if s[pos] == ",":
                    pos += 1
                    continue
                if s[pos] == ")":
                    pos += 1
                    return tuple(items), None
                return None, f"expected ',' or ')' in list, got {s[pos]!r}"
        # Non-string scalar (e.g. $, *, enum, number)
        start = pos
        while pos < n and s[pos] not in ",)":
            pos += 1
        tok = s[start:pos].strip()
        if not tok:
            return None, "empty argument in header record"
        return ("RAW", tok), None

    _skip_ws()
    if pos >= n:
        return [], None
    args: list[Any] = []
    while True:
        val, err = _parse_value()
        if err is not None:
            return None, err
        args.append(val)
        _skip_ws()
        if pos >= n:
            break
        if s[pos] == ",":
            pos += 1
            continue
        return None, f"expected ',' between arguments, got {s[pos]!r}"
    return args, None


def validate_step_file(step_path: Path) -> tuple[bool, str]:
    """Validate ISO 10303-21 STEP envelope, tokenized sections, mandatory HEADER arguments, and MANIFOLD_SOLID_BREP shells."""
    try:
        raw = step_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, f"step read error: {exc}"
    stmts, serr = _split_step_statements(raw)
    if serr is not None or stmts is None:
        return False, serr or "invalid STEP syntax"
    if not stmts or stmts[0].strip() != "ISO-10303-21" or stmts[-1].strip() != "END-ISO-10303-21":
        return False, "missing ISO-10303-21 envelope"

    # Extract HEADER and DATA sections from tokenized top-level statements (quoted 'ENDSEC;' never breaks framing).
    hdr_stmts: list[str] | None = None
    data_stmts: list[str] | None = None
    idx = 1
    end_idx = len(stmts) - 1
    while idx < end_idx:
        tok = stmts[idx].strip()
        if tok == "HEADER":
            if hdr_stmts is not None:
                return False, "duplicate HEADER section"
            idx += 1
            sec: list[str] = []
            while idx < end_idx and stmts[idx].strip() != "ENDSEC":
                sec.append(stmts[idx])
                idx += 1
            if idx >= end_idx or stmts[idx].strip() != "ENDSEC":
                return False, "unterminated HEADER section"
            hdr_stmts = sec
            idx += 1
        elif tok == "DATA" or tok.startswith("DATA("):
            if data_stmts is not None:
                return False, "duplicate DATA section"
            idx += 1
            sec = []
            while idx < end_idx and stmts[idx].strip() != "ENDSEC":
                sec.append(stmts[idx])
                idx += 1
            if idx >= end_idx or stmts[idx].strip() != "ENDSEC":
                return False, "unterminated DATA section"
            data_stmts = sec
            idx += 1
        else:
            return False, f"unexpected top-level STEP statement {tok[:32]!r}"

    if hdr_stmts is None:
        return False, "missing HEADER section"
    if data_stmts is None:
        return False, "missing DATA section"

    # Validate mandatory ISO 10303-21 HEADER entities: FILE_DESCRIPTION, FILE_NAME, FILE_SCHEMA.
    hdr_records: dict[str, list[Any]] = {}
    hdr_rec_re = re.compile(r"^([A-Z0-9_]+)\s*\((.*)\)$", re.DOTALL)
    for hstmt in hdr_stmts:
        m = hdr_rec_re.match(hstmt.strip())
        if not m:
            return False, f"malformed HEADER statement: {hstmt[:40]!r}"
        hname, hargs_s = m.group(1), m.group(2)
        parsed_args, aerr = _parse_step_p21_args(hargs_s)
        if aerr is not None or parsed_args is None:
            return False, f"invalid {hname} arguments: {aerr}"
        if hname in hdr_records and hname in ("FILE_DESCRIPTION", "FILE_NAME", "FILE_SCHEMA"):
            return False, f"duplicate mandatory {hname} declaration"
        hdr_records[hname] = parsed_args

    for req in ("FILE_DESCRIPTION", "FILE_NAME", "FILE_SCHEMA"):
        if req not in hdr_records:
            return False, f"missing mandatory {req} declaration"

    def _is_str_list(v: Any) -> bool:
        return isinstance(v, tuple) and all(isinstance(x, str) for x in v)

    fd = hdr_records["FILE_DESCRIPTION"]
    if len(fd) != 2 or not _is_str_list(fd[0]) or not isinstance(fd[1], str):
        return False, "invalid FILE_DESCRIPTION argument count or types (expected (list_of_str, str))"

    fn = hdr_records["FILE_NAME"]
    if (
        len(fn) != 7
        or not isinstance(fn[0], str)
        or not isinstance(fn[1], str)
        or not _is_str_list(fn[2])
        or not _is_str_list(fn[3])
        or not isinstance(fn[4], str)
        or not isinstance(fn[5], str)
        or not isinstance(fn[6], str)
    ):
        return False, "invalid FILE_NAME argument count or types (expected 7 Part 21 arguments)"

    fs = hdr_records["FILE_SCHEMA"]
    if len(fs) != 1 or not _is_str_list(fs[0]) or not fs[0] or any(not s.strip() for s in fs[0]):
        return False, "empty or malformed FILE_SCHEMA declaration"
    # Validate complete ISO 10303 STEP AP schema names (with optional valid ASN.1 OID suffix; never loose prefix matching).
    _STEP_VALID_SCHEMAS = {
        "AUTOMOTIVE_DESIGN",
        "CONFIG_CONTROL_DESIGN",
        "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF",
        "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM",
        "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_REG",
        "AP203_CONFIGURATION_CONTROLLED_3D_DESIGN_OF_MECHANICAL_PARTS_AND_ASSEMBLIES_MIM_LF",
        "AP214_CORE_DATA_FOR_AUTOMOTIVE_MECHANICAL_DESIGN_PROCESSES",
        "CORE_DATA_FOR_AUTOMOTIVE_MECHANICAL_DESIGN_PROCESSES",
        "AP209_MULTIDISCIPLINARY_ANALYSIS_AND_DESIGN_MIM_LF",
        "AP210_ELECTRONIC_ASSEMBLY_INTERCONNECT_AND_PACKAGING_DESIGN_MIM_LF",
        "AP238_INTEGRATED_CNC_SCHEMA",
        "INTEGRATED_CNC_SCHEMA",
        "AP239_PRODUCT_LIFE_CYCLE_SUPPORT_MIM_LF",
        "MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION",
        "PRODUCT_DEFINITION_SCHEMA",
        "GEOMETRIC_REPRESENTATION_SCHEMA",
    }
    _step_schema_re = re.compile(r"^([A-Z0-9_]+)(?:\s*\{\s*1\s+0\s+10303(?:\s+\d+)+\s*\})?$")
    for raw_sch in fs[0]:
        m_sch = _step_schema_re.match(raw_sch.strip().upper())
        if not m_sch or m_sch.group(1) not in _STEP_VALID_SCHEMAS:
            return False, f"unsupported or undeclared STEP FILE_SCHEMA {raw_sch!r}"

    ent_types: dict[str, str] = {}
    complex_types: dict[str, set[str]] = {}
    ent_args: dict[str, str] = {}
    manifold_solids: list[tuple[str, str, str, list[str]]] = []
    typed_ref_checks: list[tuple[str, str, str, tuple[str, ...]]] = []
    id_prefix_re = re.compile(r"^#(\d+)\s*=")
    for stmt in data_stmts:
        m_id = id_prefix_re.match(stmt)
        if not m_id:
            continue
        eid = m_id.group(1)
        if eid in ent_types:
            return False, f"duplicate STEP entity identifier #{eid}"
        m = _STEP_ENTITY_RE.match(stmt)
        if not m:
            # Complex entity instance such as #5=(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))
            ent_types[eid] = "__COMPLEX__"
            rhs_up = stmt[stmt.find("=") + 1 :]
            # Record every constituent entity type name (outside quoted strings) for typed-reference checks
            rhs_no_q = re.sub(r"'(?:''|[^'])*'", "''", rhs_up)
            complex_types[eid] = set(re.findall(r"\b([A-Z][A-Z0-9_]+)\s*\(", rhs_no_q))
            si_m = re.search(r"\bSI_UNIT\s*\(\s*([^,()]+)\s*,\s*([^,()]+)\s*\)", rhs_up)
            if si_m:
                si_name = si_m.group(2).strip().upper()
                if "LENGTH_UNIT" in rhs_up and si_name != ".METRE.":
                    return False, f"#{eid} LENGTH_UNIT has non-length SI_UNIT {si_name}"
                if "PLANE_ANGLE_UNIT" in rhs_up and si_name != ".RADIAN.":
                    return False, f"#{eid} PLANE_ANGLE_UNIT has non-angle SI_UNIT {si_name}"
                if "SOLID_ANGLE_UNIT" in rhs_up and si_name != ".STERADIAN.":
                    return False, f"#{eid} SOLID_ANGLE_UNIT has non-solid-angle SI_UNIT {si_name}"
            continue
        etype, args = m.group(2), m.group(3)
        ent_types[eid] = etype
        ent_args[eid] = args
        # Validate schema arity and basic argument types for core ISO 10303-42 analytic surfaces, topology & geometry entities.
        _STEP_ARITY: dict[str, tuple[int, tuple[str, ...]]] = {
            "CARTESIAN_POINT": (2, ("str", "num_list_23")),
            "DIRECTION": (2, ("str", "num_list_23")),
            "VECTOR": (3, ("str", "ref", "pos_num")),
            "PLANE": (2, ("str", "ref")),
            "CYLINDRICAL_SURFACE": (3, ("str", "ref", "pos_num")),
            "CONICAL_SURFACE": (4, ("str", "ref", "nonneg_num", "num")),
            "SPHERICAL_SURFACE": (3, ("str", "ref", "pos_num")),
            "TOROIDAL_SURFACE": (4, ("str", "ref", "pos_num", "pos_num")),
            "CIRCLE": (3, ("str", "ref", "pos_num")),
            "ELLIPSE": (4, ("str", "ref", "pos_num", "pos_num")),
            "LINE": (3, ("str", "ref", "ref")),
            "AXIS1_PLACEMENT": (3, ("str", "ref", "opt_ref")),
            "AXIS2_PLACEMENT_2D": (3, ("str", "ref", "opt_ref")),
            "AXIS2_PLACEMENT_3D": (4, ("str", "ref", "opt_ref", "opt_ref")),
            "ADVANCED_FACE": (4, ("str", "ref_list", "ref", "bool")),
            "FACE_OUTER_BOUND": (3, ("str", "ref", "bool")),
            "FACE_BOUND": (3, ("str", "ref", "bool")),
            "EDGE_LOOP": (2, ("str", "nonempty_ref_list")),
            "VERTEX_LOOP": (2, ("str", "ref")),
            "POLY_LOOP": (2, ("str", "nonempty_ref_list")),
            "OPEN_SHELL": (2, ("str", "nonempty_ref_list")),
            "EDGE_CURVE": (5, ("str", "ref", "ref", "ref", "bool")),
            "ORIENTED_EDGE": (5, ("str", "star", "star", "ref", "bool")),
            "VERTEX_POINT": (2, ("str", "ref")),
            "ADVANCED_BREP_SHAPE_REPRESENTATION": (3, ("str", "nonempty_ref_list", "ref")),
            "MANIFOLD_SURFACE_SHAPE_REPRESENTATION": (3, ("str", "nonempty_ref_list", "ref")),
            "FACETED_BREP_SHAPE_REPRESENTATION": (3, ("str", "nonempty_ref_list", "ref")),
            "SHAPE_REPRESENTATION": (3, ("str", "ref_list", "ref")),
            "SHAPE_DEFINITION_REPRESENTATION": (2, ("ref", "ref")),
        }
        _STEP_LABEL_FIRST = {
            "B_SPLINE_CURVE_WITH_KNOTS",
            "B_SPLINE_SURFACE_WITH_KNOTS",
            "RATIONAL_B_SPLINE_CURVE",
            "RATIONAL_B_SPLINE_SURFACE",
            "SURFACE_CURVE",
            "PCURVE",
            "SEAM_CURVE",
            "CARTESIAN_TRANSFORMATION_OPERATOR_3D",
            "GEOMETRIC_SET",
            "SHELL_BASED_SURFACE_MODEL",
        }
        if etype in _STEP_ARITY:
            exp_n, exp_kinds = _STEP_ARITY[etype]
            p_args, perr = _parse_step_p21_args(args)
            if perr is not None or p_args is None or len(p_args) != exp_n:
                return False, f"#{eid} {etype} invalid argument count (expected {exp_n}): {perr or len(p_args or [])}"
            for ai, (av, kind) in enumerate(zip(p_args, exp_kinds, strict=True)):
                if kind == "str":
                    if not isinstance(av, str):
                        return False, f"#{eid} {etype} arg {ai} expected string"
                elif kind == "star":
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and str(av[1]).strip() == "*"):
                        return False, f"#{eid} {etype} arg {ai} expected derived placeholder '*'"
                elif kind == "num_list_23":
                    if not isinstance(av, tuple) or len(av) not in (2, 3):
                        return False, f"#{eid} {etype} arg {ai} expected 2D or 3D numeric tuple"
                    for coord in av:
                        if not (isinstance(coord, tuple) and len(coord) == 2 and coord[0] == "RAW"):
                            return False, f"#{eid} {etype} arg {ai} expected finite numeric coordinate"
                        try:
                            cfv = float(str(coord[1]).strip())
                        except ValueError:
                            return False, f"#{eid} {etype} arg {ai} non-numeric coordinate {coord[1]!r}"
                        if not math.isfinite(cfv):
                            return False, f"#{eid} {etype} arg {ai} non-finite coordinate"
                elif kind == "ref":
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and re.fullmatch(r"#\d+", str(av[1]).strip())):
                        return False, f"#{eid} {etype} arg {ai} expected entity reference"
                elif kind == "opt_ref":
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and (str(av[1]).strip() == "$" or re.fullmatch(r"#\d+", str(av[1]).strip()))):
                        return False, f"#{eid} {etype} arg {ai} expected entity reference or $"
                elif kind in ("ref_list", "nonempty_ref_list"):
                    if not isinstance(av, tuple) or (kind == "nonempty_ref_list" and not av) or any(
                        not (isinstance(x, tuple) and len(x) == 2 and x[0] == "RAW" and re.fullmatch(r"#\d+", str(x[1]).strip()))
                        for x in av
                    ):
                        return False, f"#{eid} {etype} arg {ai} expected {'nonempty ' if kind == 'nonempty_ref_list' else ''}list of entity references"
                elif kind == "bool":
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and str(av[1]).strip().upper() in (".T.", ".F.")):
                        return False, f"#{eid} {etype} arg {ai} expected .T. or .F."
                elif kind in ("num", "pos_num", "nonneg_num"):
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW"):
                        return False, f"#{eid} {etype} arg {ai} expected number"
                    try:
                        fv = float(str(av[1]).strip())
                    except ValueError:
                        return False, f"#{eid} {etype} arg {ai} non-numeric {av[1]!r}"
                    if not math.isfinite(fv):
                        return False, f"#{eid} {etype} arg {ai} non-finite"
                    if kind == "pos_num" and fv <= 0.0:
                        return False, f"#{eid} {etype} arg {ai} must be > 0 (got {fv})"
                    if kind == "nonneg_num" and fv < 0.0:
                        return False, f"#{eid} {etype} arg {ai} must be >= 0 (got {fv})"
            if etype == "EDGE_LOOP":
                for x in p_args[1]:
                    typed_ref_checks.append((eid, etype, str(x[1]).strip()[1:], ("ORIENTED_EDGE",)))
            elif etype == "ORIENTED_EDGE":
                typed_ref_checks.append((eid, etype, str(p_args[3][1]).strip()[1:], ("EDGE_CURVE", "EDGE")))
            elif etype == "VECTOR":
                typed_ref_checks.append((eid, etype, str(p_args[1][1]).strip()[1:], ("DIRECTION",)))
            elif etype == "VERTEX_LOOP":
                typed_ref_checks.append((eid, etype, str(p_args[1][1]).strip()[1:], ("VERTEX_POINT", "VERTEX")))
            elif etype in (
                "ADVANCED_BREP_SHAPE_REPRESENTATION",
                "MANIFOLD_SURFACE_SHAPE_REPRESENTATION",
                "FACETED_BREP_SHAPE_REPRESENTATION",
                "SHAPE_REPRESENTATION",
            ):
                typed_ref_checks.append((
                    eid, etype, str(p_args[2][1]).strip()[1:],
                    ("REPRESENTATION_CONTEXT", "GEOMETRIC_REPRESENTATION_CONTEXT", "GLOBAL_UNIT_ASSIGNED_CONTEXT", "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT"),
                ))
            elif etype == "SHAPE_DEFINITION_REPRESENTATION":
                typed_ref_checks.append((
                    eid, etype, str(p_args[0][1]).strip()[1:],
                    ("PRODUCT_DEFINITION_SHAPE", "PROPERTY_DEFINITION", "SHAPE_ASPECT"),
                ))
                typed_ref_checks.append((
                    eid, etype, str(p_args[1][1]).strip()[1:],
                    (
                        "SHAPE_REPRESENTATION",
                        "ADVANCED_BREP_SHAPE_REPRESENTATION",
                        "MANIFOLD_SURFACE_SHAPE_REPRESENTATION",
                        "FACETED_BREP_SHAPE_REPRESENTATION",
                        "GEOMETRICALLY_BOUNDED_SURFACE_SHAPE_REPRESENTATION",
                        "GEOMETRICALLY_BOUNDED_WIREFRAME_SHAPE_REPRESENTATION",
                        "NON_MANIFOLD_SURFACE_SHAPE_REPRESENTATION",
                        "TESSELLATED_SHAPE_REPRESENTATION",
                        "REPRESENTATION",
                    ),
                ))
        elif etype in _STEP_LABEL_FIRST:
            p_args, perr = _parse_step_p21_args(args)
            if perr is not None or p_args is None or not p_args or not isinstance(p_args[0], str):
                return False, f"#{eid} {etype} arg 0 expected string label"
        if etype in ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS"):
            p_args, perr = _parse_step_p21_args(args)
            expected_n = 2 if etype == "MANIFOLD_SOLID_BREP" else 3
            if perr is not None or p_args is None or len(p_args) != expected_n:
                return False, f"#{eid} {etype} invalid argument count (expected {expected_n}): {perr or len(p_args or [])}"
            if not isinstance(p_args[0], str):
                return False, f"#{eid} {etype} first argument must be a label string"
            shell_arg = p_args[1]
            if not (isinstance(shell_arg, tuple) and len(shell_arg) == 2 and shell_arg[0] == "RAW"):
                return False, f"#{eid} {etype} outer shell argument is not an entity reference"
            m_ref = re.fullmatch(r"#(\d+)", str(shell_arg[1]).strip())
            if not m_ref:
                return False, f"#{eid} {etype} invalid outer shell reference {shell_arg[1]!r}"
            void_refs: list[str] = []
            if etype == "BREP_WITH_VOIDS":
                if not isinstance(p_args[2], tuple) or not p_args[2]:
                    return False, f"#{eid} BREP_WITH_VOIDS voids argument must be a nonempty list of shell references"
                for vitem in p_args[2]:
                    if not (isinstance(vitem, tuple) and len(vitem) == 2 and vitem[0] == "RAW"):
                        return False, f"#{eid} BREP_WITH_VOIDS void entry is not an entity reference"
                    mv = re.fullmatch(r"#(\d+)", str(vitem[1]).strip())
                    if not mv:
                        return False, f"#{eid} BREP_WITH_VOIDS invalid void reference {vitem[1]!r}"
                    void_refs.append(mv.group(1))
            manifold_solids.append((eid, etype, m_ref.group(1), void_refs))

    _STEP_FACE_TYPES = {"FACE", "FACE_SURFACE", "ADVANCED_FACE", "ORIENTED_FACE", "SUBFACE"}

    def _validate_closed_shell(shell_id: str, owner_eid: str) -> tuple[bool, str]:
        stype = ent_types.get(shell_id)
        if stype != "CLOSED_SHELL":
            return False, f"#{owner_eid} outer shell reference #{shell_id} is {stype or 'UNDEFINED'} (expected CLOSED_SHELL)"
        sargs, serr = _parse_step_p21_args(ent_args.get(shell_id, ""))
        if serr is not None or sargs is None or len(sargs) != 2:
            return False, f"#{shell_id} CLOSED_SHELL invalid argument count (expected 2): {serr or len(sargs or [])}"
        if not isinstance(sargs[0], str) or not isinstance(sargs[1], tuple):
            return False, f"#{shell_id} CLOSED_SHELL malformed (name, faces) arguments"
        for fitem in sargs[1]:
            if not (isinstance(fitem, tuple) and len(fitem) == 2 and fitem[0] == "RAW"):
                return False, f"#{shell_id} CLOSED_SHELL face entry is not an entity reference"
            mf = re.fullmatch(r"#(\d+)", str(fitem[1]).strip())
            if not mf:
                return False, f"#{shell_id} CLOSED_SHELL invalid face reference {fitem[1]!r}"
            fid = mf.group(1)
            ftype = ent_types.get(fid)
            if ftype not in _STEP_FACE_TYPES:
                return False, f"#{shell_id} CLOSED_SHELL face reference #{fid} is {ftype or 'UNDEFINED'} (expected face entity)"
        return True, "ok"

    for eid, _etype, shell_id, void_refs in manifold_solids:
        ok_sh, why_sh = _validate_closed_shell(shell_id, eid)
        if not ok_sh:
            return False, why_sh
        for vid in void_refs:
            vtype = ent_types.get(vid)
            if vtype not in ("ORIENTED_CLOSED_SHELL", "CLOSED_SHELL"):
                return False, f"#{eid} BREP_WITH_VOIDS void reference #{vid} is {vtype or 'UNDEFINED'}"
            if vtype == "CLOSED_SHELL":
                ok_v, why_v = _validate_closed_shell(vid, eid)
                if not ok_v:
                    return False, why_v

    for owner_eid, owner_type, target_id, allowed_types in typed_ref_checks:
        ttype = ent_types.get(target_id)
        allowed_set = set(allowed_types)
        matches = (ttype in allowed_set) or (ttype == "__COMPLEX__" and bool(complex_types.get(target_id, set()) & allowed_set))
        if not matches:
            return False, f"#{owner_eid} {owner_type} reference #{target_id} is {ttype or 'UNDEFINED'} (expected {'/'.join(allowed_types)})"

    # Verify EVERY #id entity reference across the entire DATA section (outside quoted strings) resolves to a defined entity,
    # and build the reference graph so product-based exports cannot contain orphaned/unreferenced solids.
    ref_re = re.compile(r"#(\d+)")
    ent_refs: dict[str, list[str]] = {}
    for stmt in data_stmts:
        m_id = id_prefix_re.match(stmt)
        eq_pos = stmt.find("=")
        if not m_id or eq_pos < 0:
            continue
        owner_id = m_id.group(1)
        rhs = stmt[eq_pos + 1 :]
        # Strip single-quoted STEP string literals before scanning #id references
        out_chars: list[str] = []
        in_q = False
        ri = 0
        rn = len(rhs)
        while ri < rn:
            ch = rhs[ri]
            if ch == "'":
                if in_q and ri + 1 < rn and rhs[ri + 1] == "'":
                    ri += 2
                    continue
                in_q = not in_q
                out_chars.append(" ")
            elif not in_q:
                out_chars.append(ch)
            ri += 1
        refs_here: list[str] = []
        for m_ref in ref_re.finditer("".join(out_chars)):
            rid = m_ref.group(1)
            if rid not in ent_types:
                return False, f"unresolved STEP entity reference #{rid}"
            refs_here.append(rid)
        ent_refs[owner_id] = refs_here

    # For product-based STEP exports (having PRODUCT_DEFINITION_SHAPE or SHAPE_DEFINITION_REPRESENTATION),
    # every MANIFOLD_SOLID_BREP / BREP_WITH_VOIDS must be reachable from a SHAPE_DEFINITION_REPRESENTATION.
    has_product_shape = any(t in ("PRODUCT_DEFINITION_SHAPE", "SHAPE_DEFINITION_REPRESENTATION") for t in ent_types.values())
    if has_product_shape and manifold_solids:
        sdr_roots = [eid for eid, t in ent_types.items() if t == "SHAPE_DEFINITION_REPRESENTATION"]
        # Also traverse incoming SHAPE_REPRESENTATION_RELATIONSHIP / CONTEXT_DEPENDENT_SHAPE_REPRESENTATION links
        rep_links: dict[str, list[str]] = {}
        for eid, t in ent_types.items():
            if "REPRESENTATION_RELATIONSHIP" in t or t == "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION":
                rlist = ent_refs.get(eid, [])
                for r in rlist:
                    rep_links.setdefault(r, []).extend(rlist)
        reachable: set[str] = set()
        stack = list(sdr_roots)
        while stack:
            cur = stack.pop()
            if cur in reachable:
                continue
            reachable.add(cur)
            for nxt in ent_refs.get(cur, ()):
                if nxt not in reachable:
                    stack.append(nxt)
            for nxt in rep_links.get(cur, ()):
                if nxt not in reachable:
                    stack.append(nxt)
        for eid, etype, _shell_id, _void_refs in manifold_solids:
            if eid not in reachable:
                return False, f"orphan {etype} #{eid} is not reachable from SHAPE_DEFINITION_REPRESENTATION"
    # Verify every ORIENTED_EDGE arg 3 references an EDGE entity (EDGE_CURVE / EDGE / ORIENTED_EDGE).
    for eid, etype in ent_types.items():
        if etype == "ORIENTED_EDGE":
            p_args, _ = _parse_step_p21_args(ent_args.get(eid, ""))
            if p_args and len(p_args) == 5 and isinstance(p_args[3], tuple):
                eref = str(p_args[3][1]).strip().lstrip("#")
                rtype = ent_types.get(eref)
                if rtype not in ("EDGE_CURVE", "EDGE", "ORIENTED_EDGE"):
                    return False, f"#{eid} ORIENTED_EDGE edge reference #{eref} is {rtype or 'UNDEFINED'} (expected EDGE_CURVE)"
    return True, "ok"


def compare_cad_output(
    gold_cli: Path,
    ref_file: Path,
    sub_file: Path,
    *,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
) -> tuple[bool, str]:
    """Compare two CAD outputs: container validation, byte-identical fast path, else cross-open gold `eval` structural parity."""
    if not ref_file.is_file() or not sub_file.is_file():
        return False, "missing file"
    ext = sub_file.suffix.lower()
    if ext == ".usdz":
        ok_z, why_z = _validate_usdz_package(sub_file)
        if not ok_z:
            return False, why_z
    if ext in (".step", ".stp"):
        ok_sr, why_sr = validate_step_file(ref_file)
        if not ok_sr:
            return False, f"ref_step_invalid:{why_sr}"
        ok_ss, why_ss = validate_step_file(sub_file)
        if not ok_ss:
            return False, f"sub_step_invalid:{why_ss}"
    if hashlib.sha256(ref_file.read_bytes()).hexdigest() == hashlib.sha256(sub_file.read_bytes()).hexdigest():
        return True, "exact"
    ev_r, err_r = eval_cad_with_gold(gold_cli, ref_file, cmp_root=cmp_root)
    if ev_r is None:
        return False, f"ref {err_r}"
    ev_s, err_s = eval_cad_with_gold(gold_cli, sub_file, cmp_root=cmp_root)
    if ev_s is None:
        return False, f"sub {err_s}"
    ok = _json_close(strip_volatile(ev_r), strip_volatile(ev_s), rel_tol=1e-3, abs_tol=1e-3)
    return ok, "cad_eval_match" if ok else "cad_eval_mismatch"


def compare_ico(ref_ico: Path, sub_ico: Path, *, cmp_root: Path = Path("/tmp/solidcraft-png-cmp")) -> tuple[bool, str]:
    """Validate ICO containers, decode ALL frames under UID 10002, and compare dimensions and pixels."""
    if not ref_ico.is_file() or not sub_ico.is_file():
        return False, "missing ico"
    ok_r, why_r = _validate_ico_container(ref_ico)
    if not ok_r:
        return False, f"ref {why_r}"
    ok_s, why_s = _validate_ico_container(sub_ico)
    if not ok_s:
        return False, f"sub {why_s}"
    if hashlib.sha256(ref_ico.read_bytes()).hexdigest() == hashlib.sha256(sub_ico.read_bytes()).hexdigest():
        return True, "exact"
    td = _make_private_cmp_dir(cmp_root, "ico_")
    try:
        r_copy, s_copy = td / "ref.ico", td / "sub.ico"
        _stage_cmp_copy(ref_ico, r_copy)
        _stage_cmp_copy(sub_ico, s_copy)

        out_dir = td / "out"
        out_dir.mkdir(mode=0o700)
        who: dict[str, Any] = {}
        prefix: list[str] = []
        if os.geteuid() == 0:
            os.chown(out_dir, COMPARE_UID, COMPARE_UID)
            who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": []}
            if netns_works(COMPARE_UID):
                prefix = list(NETNS)

        for tag, p in (("r", r_copy), ("s", s_copy)):
            res = subprocess.run(
                [*prefix, "convert", f"ico:{p}", str(out_dir / f"{tag}-%02d.png")],
                capture_output=True, text=True, timeout=60, check=False, **who,
            )
            if res.returncode != 0:
                return False, f"ico decode {tag} failed: {res.stderr.strip()[:120]}"

        r_frames = sorted(out_dir.glob("r-*.png"))
        s_frames = sorted(out_dir.glob("s-*.png"))
        if not r_frames:
            return False, "ico produced zero ref frames"
        if len(r_frames) != len(s_frames):
            return False, f"ico frame count mismatch: {len(r_frames)} vs {len(s_frames)}"
        for idx, (rf, sf) in enumerate(zip(r_frames, s_frames, strict=True), start=1):
            ok, why = compare_png(rf, sf, fuzz_pct=2.0, max_diff_ratio=0.005, cmp_root=cmp_root)
            if not ok:
                return False, f"ico frame {idx}/{len(r_frames)} mismatch: {why}"
        return True, f"ico_frames={len(r_frames)}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


_DXF_FLOAT_CODES = {
    10, 20, 30, 11, 21, 31, 12, 22, 32, 13, 23, 33, 14, 24, 34, 15, 25, 35, 16, 26, 36,
    38, 39, 40, 41, 42, 43, 44, 45, 48, 50, 51, 52, 53, 210, 220, 230,
}
_DXF_TEXT_CODES = {1, 2, 3, 6, 7, 8}
_DXF_INT_CODES = {60, 62, 66, 67, 70, 71, 72, 73, 74, 90, 370, 420}
_DXF_SUBCLASS_ENTITY_TYPES: dict[str, set[str]] = {
    "AcDbEntity": set(),  # universal base subclass for all entities
    "AcDbLine": {"LINE"},
    "AcDbPolyline": {"LWPOLYLINE"},
    "AcDb2dPolyline": {"POLYLINE"},
    "AcDb3dPolyline": {"POLYLINE"},
    "AcDbPolyFaceMesh": {"POLYLINE"},
    "AcDbPolygonMesh": {"POLYLINE"},
    "AcDbVertex": {"VERTEX"},
    "AcDb2dVertex": {"VERTEX"},
    "AcDb3dPolylineVertex": {"VERTEX"},
    "AcDbPolyFaceMeshVertex": {"VERTEX"},
    "AcDbCircle": {"CIRCLE", "ARC"},
    "AcDbArc": {"ARC"},
    "AcDbSpline": {"SPLINE"},
    "AcDbEllipse": {"ELLIPSE"},
    "AcDbPoint": {"POINT"},
    "AcDbText": {"TEXT", "ATTRIB", "ATTDEF"},
    "AcDbMText": {"MTEXT"},
    "AcDbBlockReference": {"INSERT"},
    "AcDbMInsertBlock": {"INSERT"},
    "AcDbDimension": {"DIMENSION"},
    "AcDbAlignedDimension": {"DIMENSION"},
    "AcDbRotatedDimension": {"DIMENSION"},
    "AcDbRadialDimension": {"DIMENSION"},
    "AcDbDiametricDimension": {"DIMENSION"},
    "AcDb3PointAngularDimension": {"DIMENSION"},
    "AcDb2LineAngularDimension": {"DIMENSION"},
    "AcDbOrdinateDimension": {"DIMENSION"},
    "AcDbHatch": {"HATCH"},
    "AcDbLeader": {"LEADER"},
    "AcDbMLeader": {"MULTILEADER"},
    "AcDbSolid": {"SOLID"},
    "AcDbTrace": {"TRACE"},
    "AcDbFace": {"3DFACE"},
    "AcDb3dSolid": {"3DSOLID"},
    "AcDbModelerGeometry": {"3DSOLID", "BODY", "REGION"},
    "AcDbViewport": {"VIEWPORT"},
    "AcDbXline": {"XLINE"},
    "AcDbRay": {"RAY"},
}
_DXF_ASCII_FLOAT_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$", re.ASCII)
_DXF_ASCII_INT_RE = re.compile(r"^[+-]?[0-9]+$", re.ASCII)
_DXF_HEX_HANDLE_RE = re.compile(r"^[0-9A-Fa-f]+$", re.ASCII)


def _dxf_is_global_float_code(code: int) -> bool:
    return (10 <= code <= 59) or (140 <= code <= 149) or (210 <= code <= 239)


def _dxf_is_global_int_code(code: int) -> bool:
    return (
        (60 <= code <= 79)
        or (90 <= code <= 99)
        or (170 <= code <= 179)
        or (270 <= code <= 289)
        or (290 <= code <= 299)
        or (370 <= code <= 379)
        or (380 <= code <= 389)
        or (400 <= code <= 409)
        or (420 <= code <= 429)
        or (440 <= code <= 459)
    )


def _dxf_is_handle_code(code: int) -> bool:
    return code in (5, 105) or (320 <= code <= 369) or (390 <= code <= 399)


def _extract_extrusion_normal(raw_nums: list[tuple[int, float]]) -> tuple[float, float, float]:
    """Extract and unit-normalize DXF extrusion vector (210/220/230), defaulting to +Z (0, 0, 1)."""
    nx, ny, nz = 0.0, 0.0, 1.0
    saw_normal = False
    for c, v in raw_nums:
        if c == 210:
            nx = v
            saw_normal = True
        elif c == 220:
            ny = v
            saw_normal = True
        elif c == 230:
            nz = v
            saw_normal = True
    if not saw_normal:
        return (0.0, 0.0, 1.0)
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag <= 1e-12:
        return (0.0, 0.0, 0.0)
    return (nx / mag, ny / mag, nz / mag)


_DXF_REQUIRED_SUBCLASSES: dict[str, tuple[str, ...]] = {
    "LINE": ("AcDbEntity", "AcDbLine"),
    "LWPOLYLINE": ("AcDbEntity", "AcDbPolyline"),
    "CIRCLE": ("AcDbEntity", "AcDbCircle"),
    "ARC": ("AcDbEntity", "AcDbCircle", "AcDbArc"),
    "ELLIPSE": ("AcDbEntity", "AcDbEllipse"),
    "SPLINE": ("AcDbEntity", "AcDbSpline"),
    "MTEXT": ("AcDbEntity", "AcDbMText"),
    "TEXT": ("AcDbEntity", "AcDbText"),
    "POINT": ("AcDbEntity", "AcDbPoint"),
    "INSERT": ("AcDbEntity", "AcDbBlockReference"),
    "HATCH": ("AcDbEntity", "AcDbHatch"),
}


def _canonicalize_dxf_entity(
    ent: dict[str, Any],
    *,
    acadver_rank: int = 0,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate required/singleton fields, subclass markers, and defaults (62, 370, 420, 60, 67, 39, 210-230, layer case, LWPOLYLINE, SPLINE)."""
    etype = ent["type"]
    subclasses = list(ent.get("subclasses") or ())
    for sc in subclasses:
        if sc not in _DXF_SUBCLASS_ENTITY_TYPES:
            return None, f"{etype} unrecognized subclass marker {sc!r}"
        allowed = _DXF_SUBCLASS_ENTITY_TYPES[sc]
        if allowed and etype not in allowed:
            return None, f"{etype} incompatible subclass marker {sc!r}"
    req_chain = _DXF_REQUIRED_SUBCLASSES.get(etype)
    if req_chain and (subclasses or acadver_rank >= 15):
        # Verify required subclass markers appear in order (as a subsequence)
        pos_sc = 0
        for want_sc in req_chain:
            found_sc = False
            while pos_sc < len(subclasses):
                if subclasses[pos_sc] == want_sc:
                    found_sc = True
                    pos_sc += 1
                    break
                pos_sc += 1
            if not found_sc:
                return None, f"{etype} missing or out-of-order required subclass marker {want_sc!r} (got {subclasses!r})"
    ints = dict(ent["ints"])
    # Default omitted visibility (60=0), space (67=0), ByLayer color (62=256), ByLayer lineweight (370=-1), true color (420=-1 none).
    ints.setdefault("60", 0)
    ints.setdefault("67", 0)
    ints.setdefault("62", 256)
    ints.setdefault("370", -1)
    ints.setdefault("420", -1)
    texts = dict(ent["texts"])
    if etype == "MTEXT" and "3" in texts:
        texts["1"] = texts.pop("3") + texts.get("1", "")
    if "8" in texts:
        texts["8"] = texts["8"].upper()
    raw_nums: list[tuple[int, float]] = list(ent["nums"])
    # Extract entity linetype scale (group 48, default 1.0, must be singleton and > 0)
    ltscale_vals = [v for c, v in raw_nums if c == 48]
    if len(ltscale_vals) > 1:
        return None, f"{etype} duplicate linetype scale (group 48)"
    ltscale = ltscale_vals[0] if ltscale_vals else 1.0
    if not math.isfinite(ltscale) or ltscale <= 0.0:
        return None, f"{etype} invalid linetype scale (group 48={ltscale})"
    # Reject duplicate normal vector components on any entity
    seen_norm: set[int] = set()
    for c, _ in raw_nums:
        if c in (210, 220, 230):
            if c in seen_norm:
                return None, f"{etype} duplicate extrusion group code {c}"
            seen_norm.add(c)
    nx, ny, nz = _extract_extrusion_normal(raw_nums)
    non_norm = [(c, v) for c, v in raw_nums if c not in (48, 210, 220, 230)]

    if etype == "LINE":
        by_code: dict[int, float] = {}
        for c, v in non_norm:
            if c in (10, 20, 30, 11, 21, 31, 39) and c in by_code:
                return None, f"LINE duplicate singleton group code {c}"
            by_code[c] = v
        for req in (10, 20, 11, 21):
            if req not in by_code:
                return None, f"LINE missing required group code {req}"
        # Do NOT sort endpoints lexically here (nearly-vertical lines flip across tolerance boundaries);
        # undirected equivalence is checked directly in _dxf_entity_nums_close and midpoint bucketing.
        nums: list[tuple[int, float]] = [
            (10, by_code[10]), (20, by_code[20]), (30, by_code.get(30, 0.0)),
            (11, by_code[11]), (21, by_code[21]), (31, by_code.get(31, 0.0)),
            (39, by_code.get(39, 0.0)),
            (210, nx), (220, ny), (230, nz),
        ]
        for c, v in sorted(non_norm, key=lambda kv: kv[0]):
            if c not in (10, 20, 30, 11, 21, 31, 39):
                nums.append((c, v))
    elif etype == "LWPOLYLINE":
        if "90" not in ints or ints["90"] < 0:
            return None, "LWPOLYLINE missing valid vertex count (group 90)"
        ints.setdefault("70", 0)
        elev = 0.0
        thick = 0.0
        const_w = 0.0
        seen_ent_codes: set[int] = set()
        # First pass: resolve entity-wide singleton fields (38, 39, 43) regardless of tag ordering!
        for c, v in non_norm:
            if c in (38, 39, 43):
                if c in seen_ent_codes:
                    return None, f"LWPOLYLINE duplicate entity-level group code {c}"
                seen_ent_codes.add(c)
                if c == 38:
                    elev = v
                elif c == 39:
                    thick = v
                elif c == 43:
                    const_w = v
        verts: list[list[float]] = []
        cur_v: list[float] | None = None
        cur_seen: set[int] = set()
        extras: list[tuple[int, float]] = []
        for c, v in non_norm:
            if c in (38, 39, 43):
                continue
            if c == 10:
                if cur_v is not None:
                    if 20 not in cur_seen:
                        return None, "LWPOLYLINE vertex missing required group 20 (Y)"
                    verts.append(cur_v)
                # [x, y, start_width (40), end_width (41), bulge (42)]
                cur_v = [v, 0.0, const_w, const_w, 0.0]
                cur_seen = {10}
            elif c == 20:
                if cur_v is None:
                    return None, "LWPOLYLINE group 20 before group 10"
                if 20 in cur_seen:
                    return None, "LWPOLYLINE duplicate group 20 (Y) in vertex"
                cur_v[1] = v
                cur_seen.add(20)
            elif c == 40:
                if cur_v is None or 40 in cur_seen:
                    return None, "LWPOLYLINE invalid or duplicate group 40 in vertex"
                cur_v[2] = v
                cur_seen.add(40)
            elif c == 41:
                if cur_v is None or 41 in cur_seen:
                    return None, "LWPOLYLINE invalid or duplicate group 41 in vertex"
                cur_v[3] = v
                cur_seen.add(41)
            elif c == 42:
                if cur_v is None or 42 in cur_seen:
                    return None, "LWPOLYLINE invalid or duplicate group 42 in vertex"
                cur_v[4] = v
                cur_seen.add(42)
            else:
                extras.append((c, v))
        if cur_v is not None:
            if 20 not in cur_seen:
                return None, "LWPOLYLINE last vertex missing required group 20 (Y)"
            verts.append(cur_v)
        if len(verts) != ints["90"]:
            return None, f"LWPOLYLINE vertex count mismatch (group 90={ints['90']}, got {len(verts)})"
        nums = [(38, elev), (39, thick)]
        for vx, vy, sw, ew, vb in verts:
            nums.extend(((10, vx), (20, vy), (40, sw), (41, ew), (42, vb)))
        nums.extend(((210, nx), (220, ny), (230, nz)))
        nums.extend(extras)
    elif etype == "SPLINE":
        degree = ints.get("71")
        n_knots = ints.get("72")
        n_ctrl = ints.get("73")
        n_fit = ints.get("74", 0)
        if degree is None or degree < 1:
            return None, f"SPLINE invalid degree (group 71={degree})"
        if n_fit < 0:
            return None, f"SPLINE invalid fit-point count (group 74={n_fit})"
        knots = [v for c, v in non_norm if c == 40]
        x_ctrl = [v for c, v in non_norm if c == 10]
        y_ctrl = [v for c, v in non_norm if c == 20]
        x_fit = [v for c, v in non_norm if c == 11]
        y_fit = [v for c, v in non_norm if c == 21]
        if n_knots is not None and len(knots) != n_knots:
            return None, f"SPLINE knot count mismatch (group 72={n_knots}, got {len(knots)})"
        if n_ctrl is not None and (len(x_ctrl) != n_ctrl or len(y_ctrl) != n_ctrl):
            return None, f"SPLINE control point count mismatch (group 73={n_ctrl}, x={len(x_ctrl)}, y={len(y_ctrl)})"
        if len(x_fit) != n_fit or len(y_fit) != n_fit:
            return None, f"SPLINE fit point count mismatch (group 74={n_fit}, x={len(x_fit)}, y={len(y_fit)})"
        ctrl_cnt = n_ctrl if n_ctrl is not None else len(x_ctrl)
        if ctrl_cnt > 0:
            if ctrl_cnt < degree + 1:
                return None, f"SPLINE insufficient control points ({ctrl_cnt}) for degree {degree}"
            if len(knots) != ctrl_cnt + degree + 1:
                return None, f"SPLINE knot vector length {len(knots)} != ctrl({ctrl_cnt}) + degree({degree}) + 1"
        elif n_fit < 2:
            return None, f"SPLINE has neither control points nor fit points (ctrl={ctrl_cnt}, fit={n_fit})"
        for ki in range(len(knots) - 1):
            if knots[ki] > knots[ki + 1]:
                return None, f"SPLINE non-monotonic knot vector at index {ki}: {knots[ki]} > {knots[ki + 1]}"
        nums = [*non_norm, (210, nx), (220, ny), (230, nz)]
    elif etype in ("CIRCLE", "ARC", "POINT", "TEXT", "MTEXT"):
        by_code = {}
        for c, v in non_norm:
            if c in (10, 20, 30, 40, 50, 51, 39) and c in by_code:
                return None, f"{etype} duplicate singleton group code {c}"
            by_code[c] = v
        if etype in ("CIRCLE", "ARC"):
            req_codes = (10, 20, 40) if etype == "CIRCLE" else (10, 20, 40, 50, 51)
            for req in req_codes:
                if req not in by_code:
                    return None, f"{etype} missing required group code {req}"
        # Emit singleton fields in fixed canonical order regardless of input tag order.
        nums = []
        ordered_keys = (10, 20, 30, 40, 50, 51, 39) if etype == "ARC" else (10, 20, 30, 40, 39) if etype == "CIRCLE" else (10, 20, 30, 39)
        defaults = {30: 0.0, 39: 0.0}
        seen_keys: set[int] = set()
        for k in ordered_keys:
            if k in by_code:
                nums.append((k, by_code[k]))
                seen_keys.add(k)
            elif k in defaults and (k != 30 or (10 in by_code and 20 in by_code)):
                nums.append((k, defaults[k]))
                seen_keys.add(k)
        for c, v in sorted(non_norm, key=lambda kv: kv[0]):
            if c not in seen_keys:
                nums.append((c, v))
        nums.extend(((210, nx), (220, ny), (230, nz)))
    elif etype == "ELLIPSE":
        by_code = {}
        for c, v in non_norm:
            if c in (10, 20, 30, 11, 21, 31, 40, 41, 42) and c in by_code:
                return None, f"ELLIPSE duplicate singleton group code {c}"
            by_code[c] = v
        for req in (10, 20, 11, 21):
            if req not in by_code:
                return None, f"ELLIPSE missing required group code {req}"
        two_pi = 2.0 * math.pi
        mx, my, mz = by_code[11], by_code[21], by_code.get(31, 0.0)
        ratio = by_code.get(40, 1.0)
        s_p = by_code.get(41, 0.0)
        e_p = by_code.get(42, two_pi)
        sw = (e_p - s_p) % two_pi
        is_full = (sw <= 1e-6 and not math.isclose(s_p, e_p, abs_tol=1e-9)) or sw >= two_pi - 1e-6
        if my < -1e-12 or (abs(my) <= 1e-12 and mx < 0.0):
            mx, my = -mx, -my
            if not is_full:
                s_p = (s_p + math.pi) % two_pi
                e_p = (e_p + math.pi) % two_pi
        if is_full:
            s_p, e_p = 0.0, two_pi
        nums = [
            (10, by_code[10]), (20, by_code[20]), (30, by_code.get(30, 0.0)),
            (11, mx), (21, my), (31, mz),
            (40, ratio), (41, s_p), (42, e_p),
        ]
        for c, v in sorted(non_norm, key=lambda kv: kv[0]):
            if c not in (10, 20, 30, 11, 21, 31, 40, 41, 42):
                nums.append((c, v))
        nums.extend(((210, nx), (220, ny), (230, nz)))
    else:
        nums = [*non_norm, (210, nx), (220, ny), (230, nz)]

    return {"type": etype, "texts": texts, "ints": ints, "nums": nums, "ltscale": ltscale}, None


def _assemble_classic_polyline(
    poly: dict[str, Any],
    verts_raw: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str | None]:
    """Assemble classic DXF 2D/3D POLYLINE + ordered VERTEX list into a canonical stride-6 ordered polyline contour."""
    for sc in poly.get("subclasses") or ():
        allowed = _DXF_SUBCLASS_ENTITY_TYPES.get(sc)
        if allowed is not None and allowed and "POLYLINE" not in allowed:
            return None, f"POLYLINE incompatible subclass marker {sc!r}"
    ints = dict(poly["ints"])
    ints.pop("66", None)
    ints.setdefault("70", 0)
    ints["90"] = len(verts_raw)
    ints.setdefault("60", 0)
    ints.setdefault("67", 0)
    ints.setdefault("62", 256)
    ints.setdefault("370", -1)
    ints.setdefault("420", -1)
    texts = dict(poly["texts"])
    if "8" in texts:
        texts["8"] = texts["8"].upper()
    raw_nums = list(poly["nums"])
    ltscale_vals = [v for c, v in raw_nums if c == 48]
    if len(ltscale_vals) > 1:
        return None, "POLYLINE duplicate linetype scale (group 48)"
    ltscale = ltscale_vals[0] if ltscale_vals else 1.0
    if not math.isfinite(ltscale) or ltscale <= 0.0:
        return None, f"POLYLINE invalid linetype scale (group 48={ltscale})"
    nx, ny, nz = _extract_extrusion_normal(raw_nums)
    elev = 0.0
    thick = 0.0
    def_sw = 0.0
    def_ew = 0.0
    for c, v in raw_nums:
        if c == 30:
            elev = v
        elif c == 39:
            thick = v
        elif c == 40:
            def_sw = v
        elif c == 41:
            def_ew = v
    # Preserve per-vertex (10,x), (20,y), (30,z), (40,sw), (41,ew), (42,bulge) so 3D polylines keep vertex Z!
    nums: list[tuple[int, float]] = [(38, elev), (39, thick)]
    for vr in verts_raw:
        for sc in vr.get("subclasses") or ():
            allowed = _DXF_SUBCLASS_ENTITY_TYPES.get(sc)
            if allowed is not None and allowed and "VERTEX" not in allowed:
                return None, f"VERTEX incompatible subclass marker {sc!r}"
        vb = dict(vr["nums"])
        if 10 not in vb or 20 not in vb:
            return None, "POLYLINE VERTEX missing required 10/20 coordinates"
        nums.extend([
            (10, vb[10]),
            (20, vb[20]),
            (30, vb.get(30, elev)),
            (40, vb.get(40, def_sw)),
            (41, vb.get(41, def_ew)),
            (42, vb.get(42, 0.0)),
        ])
    nums.extend(((210, nx), (220, ny), (230, nz)))
    return {"type": "POLYLINE", "texts": texts, "ints": ints, "nums": nums, "ltscale": ltscale}, None


def parse_dxf(text: str) -> dict[str, Any]:
    """Parse an ASCII DXF file with strict physical line endings, SECTION/ENDSEC/EOF framing, global type validation, and group-999 comments."""
    # Split strictly on CRLF / LF (NEVER on \x0b, \x0c, \x85, \u2028, \u2029 which str.splitlines() splits on!)
    raw_lines = text.replace("\r\n", "\n").split("\n")
    while raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    for li, ln in enumerate(raw_lines):
        if any((ord(ch) < 0x20 and ch != "\t") or ord(ch) == 0x7F or ch in "\x85\u2028\u2029" for ch in ln):
            return {"valid": False, "error": f"illegal control character on DXF line {li + 1}"}
    if len(raw_lines) % 2 != 0:
        return {"valid": False, "error": f"odd line count ({len(raw_lines)})"}
    pairs: list[tuple[int, str]] = []
    i = 0
    while i < len(raw_lines):
        code_s = raw_lines[i].strip(" \t")
        val_s = raw_lines[i + 1].strip(" \t")
        i += 2
        if not _DXF_ASCII_INT_RE.match(code_s):
            return {"valid": False, "error": f"invalid group code {code_s!r}"}
        code = int(code_s)
        # Group code 999 is an ASCII DXF comment permitted anywhere in the file (including before SECTION).
        if code == 999:
            continue
        if _dxf_is_handle_code(code):
            if not _DXF_HEX_HANDLE_RE.match(val_s):
                return {"valid": False, "error": f"invalid hex handle {val_s!r} for code {code}"}
        elif _dxf_is_global_float_code(code):
            if not _DXF_ASCII_FLOAT_RE.match(val_s):
                return {"valid": False, "error": f"invalid DXF float syntax {val_s!r} for code {code}"}
            fv = float(val_s)
            if not math.isfinite(fv):
                return {"valid": False, "error": f"non-finite DXF float {val_s!r} for code {code}"}
        elif _dxf_is_global_int_code(code):
            if not _DXF_ASCII_INT_RE.match(val_s):
                return {"valid": False, "error": f"invalid DXF int syntax {val_s!r} for code {code}"}
            iv = int(val_s)
            if 290 <= code <= 299 and iv not in (0, 1):
                return {"valid": False, "error": f"invalid DXF bool {val_s!r} for code {code}"}
        pairs.append((code, val_s))
        if (code, val_s) == (0, "EOF") and i < len(raw_lines):
            # Allow trailing 999 comments only before EOF; any non-999 token after EOF is invalid.
            rem = raw_lines[i:]
            return {"valid": False, "error": f"trailing tokens after EOF ({len(rem)} lines)"}
    if not pairs or pairs[-1] != (0, "EOF"):
        return {"valid": False, "error": "missing EOF marker"}

    section: str | None = None
    in_header_var: str | None = None
    insunits: int | None = None
    insunits_seen_var = 0
    insunits_val_count = 0
    ltscale_global: float = 1.0
    ltscale_seen_var = 0
    ltscale_val_count = 0
    entities: list[dict[str, Any]] = []
    cur_ent: dict[str, Any] | None = None
    cur_poly: dict[str, Any] | None = None
    cur_poly_verts: list[dict[str, Any]] = []
    layers: dict[str, dict[str, Any]] = {}
    cur_layer: dict[str, Any] | None = None
    ltypes: dict[str, dict[str, Any]] = {}
    cur_ltype: dict[str, Any] | None = None
    blocks: dict[str, dict[str, Any]] = {}
    cur_block: dict[str, Any] | None = None
    cur_blk_ent: dict[str, Any] | None = None
    cur_blk_poly: dict[str, Any] | None = None
    cur_blk_poly_verts: list[dict[str, Any]] = []
    cur_table: str | None = None
    cur_table_record: str | None = None
    cur_blkrec_handle: int | None = None
    cur_blkrec_name: str | None = None
    in_block_header = False
    in_102_depth = 0
    seen_handles: set[int] = set()
    block_record_handles: set[int] = set()
    block_record_names: dict[int, str] = {}
    poly_handles: set[int] = set()
    cur_ent_handle: int | None = None
    cur_ent_handle_count = 0
    cur_blk_ent_handle: int | None = None
    cur_blk_ent_handle_count = 0
    owner_refs: list[tuple[str, str, int | None, int, int]] = []  # (section, etype, self_handle, owner_handle, space67)
    seen_sections: set[str] = set()
    header_var_vals = 0
    acadver_seen = False
    acadver_val: str | None = None
    acadver_rank = 0
    has_entities_section = False
    _DXF_REL_RANK = {
        "AC1006": 10, "AC1009": 12, "AC1012": 13, "AC1014": 14, "AC1015": 15,
        "AC1018": 18, "AC1021": 21, "AC1024": 24, "AC1027": 27, "AC1032": 32,
    }

    def _flush_blkrec() -> None:
        nonlocal cur_blkrec_handle, cur_blkrec_name
        if cur_blkrec_handle is not None and cur_blkrec_name:
            block_record_names[cur_blkrec_handle] = cur_blkrec_name.upper()
        cur_blkrec_handle = None
        cur_blkrec_name = None

    def _flush_entity() -> str | None:
        nonlocal cur_ent, cur_poly, cur_poly_verts, cur_ent_handle, cur_ent_handle_count
        if cur_ent is not None:
            if cur_poly is not None:
                if cur_ent["type"] == "VERTEX":
                    if acadver_rank >= 15 and cur_ent_handle_count != 1:
                        return f"VERTEX in {acadver_val} missing valid object handle (group 5)"
                    cur_poly_verts.append(cur_ent)
                    cur_ent = None
                    cur_ent_handle = None
                    cur_ent_handle_count = 0
                    return None
                # Non-VERTEX ended POLYLINE unexpectedly without SEQEND
                return "POLYLINE missing SEQEND terminator"
            if acadver_rank >= 15 and cur_ent_handle_count != 1:
                return f"{cur_ent['type']} in {acadver_val} missing valid object handle (group 5)"
            space67 = cur_ent["ints"].get("67", 0)
            for oh in cur_ent.get("owners_330", ()):
                owner_refs.append(("ENTITIES", cur_ent["type"], cur_ent_handle, oh, space67))
            canon, err = _canonicalize_dxf_entity(cur_ent, acadver_rank=acadver_rank)
            cur_ent = None
            cur_ent_handle = None
            cur_ent_handle_count = 0
            if err is not None or canon is None:
                return err or "invalid entity"
            entities.append(canon)
        return None

    def _finish_poly() -> str | None:
        nonlocal cur_ent, cur_poly, cur_poly_verts
        if cur_ent is not None:
            if cur_ent["type"] == "VERTEX" and cur_poly is not None:
                cur_poly_verts.append(cur_ent)
                cur_ent = None
            else:
                ferr = _flush_entity()
                if ferr is not None:
                    return ferr
        if cur_poly is not None:
            canon, err = _assemble_classic_polyline(cur_poly, cur_poly_verts)
            cur_poly = None
            cur_poly_verts = []
            if err is not None or canon is None:
                return err or "invalid POLYLINE"
            entities.append(canon)
        return None

    def _flush_blk_ent() -> str | None:
        nonlocal cur_blk_ent, cur_blk_poly, cur_blk_poly_verts, cur_blk_ent_handle, cur_blk_ent_handle_count
        if cur_blk_ent is not None and cur_block is not None:
            if cur_blk_poly is not None:
                if cur_blk_ent["type"] == "VERTEX":
                    cur_blk_poly_verts.append(cur_blk_ent)
                    cur_blk_ent = None
                    cur_blk_ent_handle = None
                    cur_blk_ent_handle_count = 0
                    return None
                return "block POLYLINE missing SEQEND terminator"
            space67 = cur_blk_ent["ints"].get("67", 0)
            for oh in cur_blk_ent.get("owners_330", ()):
                owner_refs.append(("BLOCKS", cur_blk_ent["type"], cur_blk_ent_handle, oh, space67))
            canon, err = _canonicalize_dxf_entity(cur_blk_ent, acadver_rank=acadver_rank)
            cur_blk_ent = None
            cur_blk_ent_handle = None
            cur_blk_ent_handle_count = 0
            if err is not None or canon is None:
                return err or "invalid block entity"
            cur_block["entities"].append(canon)
        return None

    def _finish_blk_poly() -> str | None:
        nonlocal cur_blk_ent, cur_blk_poly, cur_blk_poly_verts
        if cur_blk_ent is not None and cur_block is not None:
            if cur_blk_ent["type"] == "VERTEX" and cur_blk_poly is not None:
                cur_blk_poly_verts.append(cur_blk_ent)
                cur_blk_ent = None
            else:
                ferr = _flush_blk_ent()
                if ferr is not None:
                    return ferr
        if cur_blk_poly is not None and cur_block is not None:
            canon, err = _assemble_classic_polyline(cur_blk_poly, cur_blk_poly_verts)
            cur_blk_poly = None
            cur_blk_poly_verts = []
            if err is not None or canon is None:
                return err or "invalid block POLYLINE"
            cur_block["entities"].append(canon)
        return None

    def _flush_layer() -> None:
        nonlocal cur_layer
        if cur_layer is not None and cur_layer.get("name"):
            lname = str(cur_layer["name"]).upper()
            layers[lname] = {
                "color": int(cur_layer.get("color", 7)),
                "true_color": int(cur_layer.get("true_color", -1)),
                "flags": int(cur_layer.get("flags", 0)),
                "linetype": str(cur_layer.get("linetype", "CONTINUOUS")).upper(),
                "lineweight": int(cur_layer.get("lineweight", -3)),
                "plot": int(cur_layer.get("plot", 1)),
            }
        cur_layer = None

    def _flush_ltype() -> str | None:
        nonlocal cur_ltype
        if cur_ltype is not None and cur_ltype.get("name"):
            ltname = str(cur_ltype["name"]).upper()
            elems = list(cur_ltype.get("elements", []))
            decl = cur_ltype.get("declared_count")
            if decl is not None:
                if decl < 0 or decl != len(elems):
                    cur_ltype = None
                    return f"LTYPE {ltname} declared {decl} dash elements (group 73) but found {len(elems)}"
            elif elems:
                cur_ltype = None
                return f"LTYPE {ltname} has {len(elems)} dash elements without group 73 count"
            ltypes[ltname] = {
                "length": float(cur_ltype.get("length", 0.0)),
                "elements": elems,
            }
        cur_ltype = None
        return None

    idx = 0
    while idx < len(pairs):
        code, val = pairs[idx]
        idx += 1
        if code == 0 and val == "EOF":
            if section is not None:
                return {"valid": False, "error": f"unclosed section {section} at EOF"}
            break
        if code == 0 and val == "SECTION":
            if section is not None:
                return {"valid": False, "error": f"unclosed section {section} before new SECTION"}
            if idx >= len(pairs) or pairs[idx][0] != 2 or not pairs[idx][1]:
                return {"valid": False, "error": "SECTION missing group-2 name"}
            sec_raw = pairs[idx][1]
            if sec_raw != sec_raw.upper():
                return {"valid": False, "error": f"non-uppercase SECTION name {sec_raw!r}"}
            section = sec_raw
            idx += 1
            if section in seen_sections:
                return {"valid": False, "error": f"duplicate SECTION {section}"}
            seen_sections.add(section)
            if section == "ENTITIES":
                has_entities_section = True
            continue
        if code == 0 and val == "ENDSEC":
            if section is None:
                return {"valid": False, "error": "unmatched ENDSEC outside any section"}
            ferr = _flush_entity()
            if ferr is not None:
                return {"valid": False, "error": ferr}
            if cur_poly is not None:
                return {"valid": False, "error": "unterminated POLYLINE at ENDSEC"}
            if cur_blk_poly is not None:
                return {"valid": False, "error": "unterminated block POLYLINE at ENDSEC"}
            if section == "HEADER":
                if in_header_var is not None and header_var_vals == 0:
                    return {"valid": False, "error": f"HEADER variable {in_header_var} missing value before ENDSEC"}
                if acadver_seen and acadver_val not in _DXF_REL_RANK:
                    return {"valid": False, "error": f"unrecognized $ACADVER version string {acadver_val!r}"}
                if acadver_val is not None:
                    acadver_rank = _DXF_REL_RANK[acadver_val]
            if section == "TABLES" and cur_table is not None:
                return {"valid": False, "error": f"unclosed TABLE {cur_table!r} record at ENDSEC"}
            if section == "BLOCKS" and cur_block is not None:
                return {"valid": False, "error": "unclosed BLOCK record at ENDSEC (missing ENDBLK)"}
            _flush_blkrec()
            _flush_layer()
            lterr = _flush_ltype()
            if lterr is not None:
                return {"valid": False, "error": lterr}
            section = None
            in_header_var = None
            in_102_depth = 0
            continue
        if section is None:
            return {"valid": False, "error": f"unexpected token ({code}, {val!r}) outside section"}
        if code == 0:
            in_102_depth = 0
        elif code == 102:
            if val.startswith("{"):
                in_102_depth += 1
            elif val == "}" and in_102_depth > 0:
                in_102_depth -= 1
            continue
        if section in ("TABLES", "ENTITIES", "OBJECTS", "BLOCKS") and code in (5, 105) and in_102_depth == 0:
            h_int = int(val, 16)
            if h_int == 0:
                return {"valid": False, "error": f"null object handle {val!r} (group {code})"}
            if h_int in seen_handles:
                return {"valid": False, "error": f"duplicate object handle {val!r}"}
            seen_handles.add(h_int)
            if section == "TABLES" and cur_table == "BLOCK_RECORD" and cur_table_record == "BLOCK_RECORD":
                block_record_handles.add(h_int)
                cur_blkrec_handle = h_int
            elif section == "ENTITIES":
                if cur_ent is not None:
                    cur_ent_handle_count += 1
                    if cur_ent_handle_count > 1:
                        return {"valid": False, "error": f"multiple group-5 handles on {cur_ent['type']}"}
                    cur_ent_handle = h_int
                elif cur_poly is not None:
                    if cur_poly.get("handle_count", 0) >= 1:
                        return {"valid": False, "error": "multiple group-5 handles on POLYLINE"}
                    cur_poly["handle_count"] = 1
                    cur_poly["handle"] = h_int
                    poly_handles.add(h_int)
            elif section == "BLOCKS" and not in_block_header:
                if cur_blk_ent is not None:
                    cur_blk_ent_handle_count += 1
                    if cur_blk_ent_handle_count > 1:
                        return {"valid": False, "error": f"multiple group-5 handles on block {cur_blk_ent['type']}"}
                    cur_blk_ent_handle = h_int
                elif cur_blk_poly is not None:
                    if cur_blk_poly.get("handle_count", 0) >= 1:
                        return {"valid": False, "error": "multiple group-5 handles on block POLYLINE"}
                    cur_blk_poly["handle_count"] = 1
                    cur_blk_poly["handle"] = h_int
                    poly_handles.add(h_int)
        if section == "HEADER":
            if code == 0:
                return {"valid": False, "error": f"illegal group-0 record {val!r} inside HEADER section"}
            if code == 9:
                if in_header_var is not None and header_var_vals == 0:
                    return {"valid": False, "error": f"HEADER variable {in_header_var} missing value"}
                in_header_var = val.upper()
                header_var_vals = 0
                if in_header_var == "$ACADVER":
                    if acadver_seen:
                        return {"valid": False, "error": "duplicate $ACADVER declaration in HEADER"}
                    acadver_seen = True
                elif in_header_var == "$INSUNITS":
                    insunits_seen_var += 1
                    if insunits_seen_var > 1:
                        return {"valid": False, "error": "duplicate $INSUNITS declaration in HEADER"}
                elif in_header_var == "$LTSCALE":
                    ltscale_seen_var += 1
                    if ltscale_seen_var > 1:
                        return {"valid": False, "error": "duplicate $LTSCALE declaration in HEADER"}
            else:
                if in_header_var is None:
                    return {"valid": False, "error": f"orphan HEADER pair ({code}, {val!r}) before any $variable"}
                header_var_vals += 1
                if in_header_var == "$ACADVER":
                    if code != 1 or acadver_val is not None:
                        return {"valid": False, "error": f"invalid $ACADVER entry ({code}, {val!r})"}
                    acadver_val = val.strip()
                elif in_header_var == "$INSUNITS":
                    if code != 70:
                        return {"valid": False, "error": f"unexpected group code {code} under $INSUNITS"}
                    insunits_val_count += 1
                    if insunits_val_count > 1:
                        return {"valid": False, "error": "conflicting/duplicate group 70 values under $INSUNITS"}
                    insunits = int(val)
                elif in_header_var == "$LTSCALE":
                    if code != 40:
                        return {"valid": False, "error": f"unexpected group code {code} under $LTSCALE"}
                    ltscale_val_count += 1
                    if ltscale_val_count > 1:
                        return {"valid": False, "error": "conflicting/duplicate group 40 values under $LTSCALE"}
                    lv = float(val)
                    if not math.isfinite(lv) or lv <= 0.0:
                        return {"valid": False, "error": f"invalid $LTSCALE value {val!r}"}
                    ltscale_global = lv
            continue
        if section == "TABLES":
            if code == 0:
                _flush_blkrec()
                _flush_layer()
                lterr = _flush_ltype()
                if lterr is not None:
                    return {"valid": False, "error": lterr}
                if val != val.upper():
                    return {"valid": False, "error": f"non-uppercase DXF table keyword {val!r}"}
                uv = val
                if uv == "TABLE":
                    if cur_table is not None:
                        return {"valid": False, "error": f"nested TABLE record without ENDTAB (open: {cur_table})"}
                    if idx >= len(pairs) or pairs[idx][0] != 2 or not pairs[idx][1].strip():
                        return {"valid": False, "error": "TABLE missing required nonempty group-2 name"}
                    t_raw = pairs[idx][1].strip()
                    if t_raw != t_raw.upper():
                        return {"valid": False, "error": f"non-uppercase TABLE name {t_raw!r}"}
                    cur_table = t_raw
                    cur_table_record = "TABLE"
                    idx += 1
                elif uv == "ENDTAB":
                    if cur_table is None:
                        return {"valid": False, "error": "unmatched ENDTAB without TABLE"}
                    cur_table = None
                    cur_table_record = None
                elif cur_table is None:
                    return {"valid": False, "error": f"table record {uv!r} outside TABLE/ENDTAB"}
                else:
                    if uv != cur_table:
                        return {"valid": False, "error": f"table record {uv!r} does not match containing TABLE {cur_table!r}"}
                    cur_table_record = uv
                    if uv == "LAYER":
                        cur_layer = {}
                    elif uv == "LTYPE":
                        cur_ltype = {"elements": []}
                continue
            if cur_table == "BLOCK_RECORD" and cur_table_record == "BLOCK_RECORD" and code == 2 and in_102_depth == 0:
                cur_blkrec_name = val.strip()
            if cur_layer is not None:
                if code == 2:
                    cur_layer["name"] = val
                elif code == 6:
                    cur_layer["linetype"] = val.upper()
                elif code == 62:
                    cur_layer["color"] = int(val)
                elif code == 70:
                    cur_layer["flags"] = int(val)
                elif code == 290:
                    cur_layer["plot"] = int(val)
                elif code == 370:
                    cur_layer["lineweight"] = int(val)
                elif code == 420:
                    cur_layer["true_color"] = int(val)
            elif cur_ltype is not None:
                if code == 2:
                    cur_ltype["name"] = val
                elif code == 40:
                    cur_ltype["length"] = float(val)
                elif code == 49:
                    cur_ltype["elements"].append(float(val))
                elif code == 73:
                    cur_ltype["declared_count"] = int(val)
            continue
        if section == "BLOCKS":
            if code == 0:
                if val != val.upper():
                    return {"valid": False, "error": f"non-uppercase DXF block entity type {val!r}"}
                uv = val
                if uv == "SEQEND":
                    perr = _finish_blk_poly()
                    if perr is not None:
                        return {"valid": False, "error": perr}
                    continue
                ferr = _flush_blk_ent()
                if ferr is not None:
                    return {"valid": False, "error": ferr}
                if uv == "BLOCK":
                    if cur_block is not None:
                        return {"valid": False, "error": "nested BLOCK record without ENDBLK"}
                    cur_block = {"name": "", "base": [0.0, 0.0, 0.0], "entities": []}
                    in_block_header = True
                    cur_blk_ent_handle = None
                elif uv == "ENDBLK":
                    if cur_block is None:
                        return {"valid": False, "error": "unmatched ENDBLK without BLOCK"}
                    if cur_blk_poly is not None:
                        return {"valid": False, "error": "unterminated block POLYLINE before ENDBLK"}
                    if cur_block["name"]:
                        blocks[cur_block["name"].upper()] = cur_block
                    cur_block = None
                    in_block_header = False
                    cur_blk_ent_handle = None
                elif cur_block is not None:
                    in_block_header = False
                    cur_blk_ent_handle = None
                    if uv == "POLYLINE":
                        if cur_blk_poly is not None:
                            return {"valid": False, "error": "nested block POLYLINE without SEQEND"}
                        cur_blk_poly = {"type": "POLYLINE", "nums": [], "texts": {}, "ints": {}, "subclasses": []}
                        cur_blk_poly_verts = []
                    elif uv == "VERTEX":
                        if cur_blk_poly is None:
                            return {"valid": False, "error": "orphan VERTEX in BLOCK outside POLYLINE"}
                        cur_blk_ent = {"type": "VERTEX", "nums": [], "texts": {}, "ints": {}, "subclasses": []}
                    else:
                        if cur_blk_poly is not None:
                            return {"valid": False, "error": f"unexpected {uv} inside block POLYLINE"}
                        cur_blk_ent = {"type": uv, "nums": [], "texts": {}, "ints": {}, "subclasses": []}
                else:
                    return {"valid": False, "error": f"entity {uv!r} in BLOCKS outside BLOCK/ENDBLK"}
                continue
            if cur_block is None:
                continue
            if in_block_header:
                if code == 2:
                    cur_block["name"] = val
                elif code == 10:
                    cur_block["base"][0] = float(val)
                elif code == 20:
                    cur_block["base"][1] = float(val)
                elif code == 30:
                    cur_block["base"][2] = float(val)
                continue
            target_blk_ent = cur_blk_ent if cur_blk_ent is not None else cur_blk_poly
            if target_blk_ent is None:
                continue
            if in_102_depth > 0:
                continue
            if code == 100:
                target_blk_ent.setdefault("subclasses", []).append(val)
                continue
            if code == 330:
                oh = int(val, 16)
                if oh != 0:
                    target_blk_ent.setdefault("owners_330", []).append(oh)
                continue
            if code in (5, 102, 105, 360):
                continue
            if code in _DXF_FLOAT_CODES:
                target_blk_ent["nums"].append((code, float(val)))
            elif code in _DXF_TEXT_CODES:
                sk = str(code)
                if code == 3:
                    # MTEXT continuation chunks (group 3) appear in physical order before group 1
                    target_blk_ent["texts"]["3"] = target_blk_ent["texts"].get("3", "") + val
                else:
                    if sk in target_blk_ent["texts"]:
                        return {"valid": False, "error": f"duplicate singleton text group {code} on block {target_blk_ent['type']}"}
                    target_blk_ent["texts"][sk] = val
            elif code in _DXF_INT_CODES:
                sk = str(code)
                if sk in target_blk_ent["ints"]:
                    return {"valid": False, "error": f"duplicate singleton int group {code} on block {target_blk_ent['type']}"}
                target_blk_ent["ints"][sk] = int(val)
            continue
        if section == "ENTITIES":
            if code == 0:
                if val != val.upper():
                    return {"valid": False, "error": f"non-uppercase DXF entity type {val!r}"}
                uv = val
                cur_ent_handle = None
                if uv == "SEQEND":
                    perr = _finish_poly()
                    if perr is not None:
                        return {"valid": False, "error": perr}
                    continue
                ferr = _flush_entity()
                if ferr is not None:
                    return {"valid": False, "error": ferr}
                if uv == "POLYLINE":
                    if cur_poly is not None:
                        return {"valid": False, "error": "nested POLYLINE without SEQEND"}
                    cur_poly = {"type": "POLYLINE", "nums": [], "texts": {}, "ints": {}, "subclasses": []}
                    cur_poly_verts = []
                elif uv == "VERTEX":
                    if cur_poly is None:
                        return {"valid": False, "error": "orphan VERTEX outside POLYLINE"}
                    cur_ent = {"type": "VERTEX", "nums": [], "texts": {}, "ints": {}, "subclasses": []}
                else:
                    if cur_poly is not None:
                        return {"valid": False, "error": f"unexpected {uv} inside POLYLINE"}
                    cur_ent = {"type": uv, "nums": [], "texts": {}, "ints": {}, "subclasses": []}
                continue
            target_ent = cur_ent if cur_ent is not None else cur_poly
            if target_ent is None:
                continue
            if in_102_depth > 0:
                continue
            if code == 100:
                target_ent.setdefault("subclasses", []).append(val)
                continue
            if code == 330:
                oh = int(val, 16)
                if oh != 0:
                    target_ent.setdefault("owners_330", []).append(oh)
                continue
            if code in (5, 102, 105, 360):
                continue
            if code in _DXF_FLOAT_CODES:
                target_ent["nums"].append((code, float(val)))
            elif code in _DXF_TEXT_CODES:
                sk = str(code)
                if code == 3:
                    # MTEXT continuation chunks (group 3) appear in physical order before group 1
                    target_ent["texts"]["3"] = target_ent["texts"].get("3", "") + val
                else:
                    if sk in target_ent["texts"]:
                        return {"valid": False, "error": f"duplicate singleton text group {code} on {target_ent['type']}"}
                    target_ent["texts"][sk] = val
            elif code in _DXF_INT_CODES:
                sk = str(code)
                if sk in target_ent["ints"]:
                    return {"valid": False, "error": f"duplicate singleton int group {code} on {target_ent['type']}"}
                target_ent["ints"][sk] = int(val)

    ferr = _flush_entity()
    if ferr is not None:
        return {"valid": False, "error": ferr}
    if cur_poly is not None:
        return {"valid": False, "error": "unterminated POLYLINE at EOF"}
    ferr_b = _flush_blk_ent()
    if ferr_b is not None:
        return {"valid": False, "error": ferr_b}
    if cur_blk_poly is not None:
        return {"valid": False, "error": "unterminated block POLYLINE at EOF"}
    _flush_layer()
    lterr = _flush_ltype()
    if lterr is not None:
        return {"valid": False, "error": lterr}
    if insunits_seen_var > 0 and insunits_val_count == 0:
        return {"valid": False, "error": "$INSUNITS declared without group 70 value"}
    if ltscale_seen_var > 0 and ltscale_val_count == 0:
        return {"valid": False, "error": "$LTSCALE declared without group 40 value"}
    if section is not None:
        return {"valid": False, "error": f"unclosed section {section}"}
    if not has_entities_section:
        return {"valid": False, "error": "missing ENTITIES section"}
    if acadver_val is not None:
        _DXF_REL_RANK = {
            "AC1006": 10, "AC1009": 12, "AC1012": 13, "AC1014": 14, "AC1015": 15,
            "AC1018": 18, "AC1021": 21, "AC1024": 24, "AC1027": 27, "AC1032": 32,
        }
        _DXF_ENT_MIN_REL = {
            "LWPOLYLINE": 14,
            "HATCH": 14,
            "IMAGE": 14,
            "SPLINE": 13,
            "ELLIPSE": 13,
            "MTEXT": 13,
            "MLINE": 13,
            "RAY": 13,
            "XLINE": 13,
            "LEADER": 13,
            "TOLERANCE": 13,
            "3DSOLID": 13,
            "REGION": 13,
            "BODY": 13,
        }
        rel_rank = _DXF_REL_RANK.get(acadver_val, 0)
        if "OBJECTS" in seen_sections and rel_rank < 13:
            return {"valid": False, "error": f"DXF version {acadver_val} does not support OBJECTS section"}
        if block_record_handles and rel_rank < 13:
            return {"valid": False, "error": f"DXF version {acadver_val} does not support BLOCK_RECORD table"}
        all_raw_ents = list(entities)
        for blk in blocks.values():
            all_raw_ents.extend(blk["entities"])
        for ent in all_raw_ents:
            min_r = _DXF_ENT_MIN_REL.get(ent["type"], 0)
            if rel_rank < min_r:
                return {"valid": False, "error": f"DXF version {acadver_val} does not support {ent['type']} entities"}
    if owner_refs:
        for sec_name, ent_t, self_h, oh, space67 in owner_refs:
            if oh not in seen_handles:
                return {"valid": False, "error": f"{ent_t} dangling owner handle 330={oh:X}"}
            if self_h is not None and oh == self_h:
                return {"valid": False, "error": f"{ent_t} self-owned handle 330={oh:X}"}
            if block_record_handles:
                if ent_t in ("VERTEX", "SEQEND"):
                    if oh not in poly_handles and oh not in block_record_handles:
                        return {"valid": False, "error": f"{ent_t} owner handle 330={oh:X} is not a parent POLYLINE/BLOCK_RECORD"}
                elif oh not in block_record_handles:
                    return {"valid": False, "error": f"{ent_t} owner handle 330={oh:X} is not a valid BLOCK_RECORD"}
                elif sec_name == "ENTITIES" and oh in block_record_names:
                    bname = block_record_names[oh]
                    is_model = bname == "*MODEL_SPACE"
                    is_paper = bname.startswith("*PAPER_SPACE")
                    if not (is_model or is_paper):
                        return {"valid": False, "error": f"{ent_t} in ENTITIES owned by non-space BLOCK_RECORD {bname!r}"}
                    if is_model and space67 != 0:
                        return {"valid": False, "error": f"{ent_t} owned by *MODEL_SPACE but has paper-space flag 67={space67}"}
                    if is_paper and space67 != 1:
                        return {"valid": False, "error": f"{ent_t} owned by {bname!r} (paper space) but has model-space flag 67={space67}"}

    # Expand INSERT entities against parsed BLOCKS (with transform, visibility propagation, cycle detection, and missing-block rejection).
    def _xform_xy(x: float, y: float, z: float, base: list[float], ins: tuple[float, float, float], sc: tuple[float, float, float], rot_deg: float) -> tuple[float, float, float]:
        lx, ly, lz = (x - base[0]) * sc[0], (y - base[1]) * sc[1], (z - base[2]) * sc[2]
        rad = math.radians(rot_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        return (ins[0] + lx * ca - ly * sa, ins[1] + lx * sa + ly * ca, ins[2] + lz)

    def _transform_dxf_entity(
        ent: dict[str, Any],
        base: list[float],
        ins: tuple[float, float, float],
        sc: tuple[float, float, float],
        rot_deg: float,
        parent_layer: str,
        parent_hidden: bool = False,
    ) -> dict[str, Any]:
        et = ent["type"]
        txts = dict(ent["texts"])
        if txts.get("8", "0") == "0" and parent_layer:
            txts["8"] = parent_layer
        ints = dict(ent["ints"])
        if parent_hidden:
            ints["60"] = 1
        nums = list(ent["nums"])
        if et == "LINE" and len(nums) >= 7:
            p0 = _xform_xy(nums[0][1], nums[1][1], nums[2][1], base, ins, sc, rot_deg)
            p1 = _xform_xy(nums[3][1], nums[4][1], nums[5][1], base, ins, sc, rot_deg)
            nums = [(10, p0[0]), (20, p0[1]), (30, p0[2]), (11, p1[0]), (21, p1[1]), (31, p1[2]), *nums[6:]]
        elif et in ("CIRCLE", "ARC") and len(nums) >= 4:
            c0 = _xform_xy(nums[0][1], nums[1][1], nums[2][1], base, ins, sc, rot_deg)
            rx_sc, ry_sc = abs(sc[0]), abs(sc[1])
            if not math.isclose(rx_sc, ry_sc, rel_tol=1e-6, abs_tol=1e-9):
                # Convert non-uniformly scaled CIRCLE/ARC into a canonical ELLIPSE so arbitrarily nested
                # INSERT transforms compose exact axes, scale, rotation, reflection, and arc sweep!
                r0 = nums[3][1]
                two_pi = 2.0 * math.pi
                s_in = math.radians(nums[4][1]) if (et == "ARC" and len(nums) >= 6) else 0.0
                e_in = math.radians(nums[5][1]) if (et == "ARC" and len(nums) >= 6) else two_pi
                by_n = dict(nums)
                ell_ent = {
                    "type": "ELLIPSE",
                    "texts": txts,
                    "ints": ints,
                    "nums": [
                        (10, nums[0][1]), (20, nums[1][1]), (30, nums[2][1]),
                        (11, r0), (21, 0.0), (31, 0.0),
                        (40, 1.0), (41, s_in), (42, e_in),
                        (210, by_n.get(210, 0.0)), (220, by_n.get(220, 0.0)), (230, by_n.get(230, 1.0)),
                    ],
                    "ltscale": ent.get("ltscale", 1.0),
                }
                return _transform_dxf_entity(ell_ent, base, ins, sc, rot_deg, parent_layer, parent_hidden)
            new_n = list(nums)
            new_n[0], new_n[1], new_n[2] = (10, c0[0]), (20, c0[1]), (30, c0[2])
            new_n[3] = (40, nums[3][1] * rx_sc)
            if et == "ARC" and len(new_n) >= 6:
                def _xform_ang(deg: float) -> float:
                    r = math.radians(deg)
                    vx, vy = math.cos(r) * sc[0], math.sin(r) * sc[1]
                    rr = math.radians(rot_deg)
                    ca, sa = math.cos(rr), math.sin(rr)
                    rx, ry = vx * ca - vy * sa, vx * sa + vy * ca
                    return math.degrees(math.atan2(ry, rx)) % 360.0

                ns, ne = _xform_ang(nums[4][1]), _xform_ang(nums[5][1])
                if sc[0] * sc[1] < 0:
                    # Reflection reverses CCW arc orientation: swap start and end angles!
                    ns, ne = ne, ns
                new_n[4] = (50, ns)
                new_n[5] = (51, ne)
            nums = new_n
        elif et in ("LWPOLYLINE", "POLYLINE"):
            stride = 6 if et == "POLYLINE" else 5
            n_v = ints.get("90", 0)
            if len(nums) >= 2 + stride * n_v:
                elev = nums[0][1]
                new_n = list(nums)
                for vi in range(n_v):
                    off = 2 + stride * vi
                    vz = nums[off + 2][1] if stride == 6 else elev
                    px, py, pz = _xform_xy(nums[off][1], nums[off + 1][1], vz, base, ins, sc, rot_deg)
                    new_n[off] = (10, px)
                    new_n[off + 1] = (20, py)
                    if stride == 6:
                        new_n[off + 2] = (30, pz)
                        new_n[off + 3] = (40, nums[off + 3][1] * abs(sc[0]))
                        new_n[off + 4] = (41, nums[off + 4][1] * abs(sc[0]))
                        if sc[0] * sc[1] < 0:
                            new_n[off + 5] = (42, -nums[off + 5][1])
                    else:
                        new_n[off + 2] = (40, nums[off + 2][1] * abs(sc[0]))
                        new_n[off + 3] = (41, nums[off + 3][1] * abs(sc[0]))
                        if sc[0] * sc[1] < 0:
                            new_n[off + 4] = (42, -nums[off + 4][1])
                nums = new_n
        elif et == "ELLIPSE":
            by_c = dict(nums)
            new_n = list(nums)
            if 10 in by_c and 20 in by_c:
                c0 = _xform_xy(by_c[10], by_c[20], by_c.get(30, 0.0), base, ins, sc, rot_deg)
                new_n = [
                    (c, c0[0] if c == 10 else c0[1] if c == 20 else c0[2] if c == 30 else v)
                    for c, v in new_n
                ]
            if 11 in by_c and 21 in by_c:
                # Transform BOTH major axis u and minor axis v = ratio * (-uy, ux) so non-uniform INSERT scaling updates ratio,
                # AND map start/mid/end arc points into the canonical (e1, e2) basis so partial arc phase & reflections are exact!
                two_pi = 2.0 * math.pi
                rad = math.radians(rot_deg)
                ca, sa = math.cos(rad), math.sin(rad)
                ux, uy, uz = by_c[11], by_c[21], by_c.get(31, 0.0)
                ratio_in = by_c.get(40, 1.0)
                vx, vy = -uy * ratio_in, ux * ratio_in

                def _lin_xy(ax: float, ay: float) -> tuple[float, float]:
                    sx, sy = ax * sc[0], ay * sc[1]
                    return (sx * ca - sy * sa, sx * sa + sy * ca)

                tux, tuy = _lin_xy(ux, uy)
                tvx, tvy = _lin_xy(vx, vy)
                tuz = uz * sc[2]
                # Exact canonical semi-axes (a >= b) from 2x2 covariance M M^T of transformed conjugate radii (u', v')
                m11 = tux * tux + tvx * tvx
                m22 = tuy * tuy + tvy * tvy
                m12 = tux * tuy + tvx * tvy
                tr = m11 + m22
                disc = math.hypot(m11 - m22, 2.0 * m12)
                a_len = math.sqrt(max(0.0, 0.5 * (tr + disc)))
                b_len = math.sqrt(max(0.0, 0.5 * (tr - disc)))
                phi = 0.5 * math.atan2(2.0 * m12, m11 - m22)
                e1x, e1y = math.cos(phi), math.sin(phi)
                if e1y < -1e-12 or (abs(e1y) <= 1e-12 and e1x < 0.0):
                    e1x, e1y = -e1x, -e1y
                e2x, e2y = -e1y, e1x
                new_mx, new_my = a_len * e1x, a_len * e1y
                new_ratio = (b_len / a_len) if a_len > 1e-12 else 0.0

                s_in = by_c.get(41, 0.0)
                e_in = by_c.get(42, two_pi)
                sw_in = (e_in - s_in) % two_pi
                is_full = (sw_in <= 1e-6 and not math.isclose(s_in, e_in, abs_tol=1e-9)) or sw_in >= two_pi - 1e-6
                if is_full or a_len <= 1e-12 or b_len <= 1e-12:
                    ns_p, ne_p = 0.0, two_pi
                else:
                    def _proj_theta(t_param: float) -> float:
                        ct, st = math.cos(t_param), math.sin(t_param)
                        px, py = tux * ct + tvx * st, tuy * ct + tvy * st
                        cx_b = (px * e1x + py * e1y) / a_len
                        cy_b = (px * e2x + py * e2y) / b_len
                        return math.atan2(cy_b, cx_b) % two_pi

                    th0 = _proj_theta(s_in)
                    thm = _proj_theta(s_in + 0.5 * sw_in)
                    th1 = _proj_theta(e_in)
                    if ((thm - th0) % two_pi) > ((th1 - th0) % two_pi):
                        ns_p, ne_p = th1, th0
                    else:
                        ns_p, ne_p = th0, th1

                new_n = [
                    (
                        c,
                        new_mx if c == 11 else new_my if c == 21 else tuz if c == 31
                        else new_ratio if c == 40 else ns_p if c == 41 else ne_p if c == 42 else v,
                    )
                    for c, v in new_n
                ]
            nums = new_n
        elif et in ("TEXT", "MTEXT", "POINT", "DIMENSION"):
            by_c = dict(nums)
            new_n = list(nums)
            # Transform coordinate triples (10/20/30, 11/21/31, 13/23/33, 14/24/34, 15/25/35, 16/26/36)
            for cx, cy, cz in ((10, 20, 30), (11, 21, 31), (13, 23, 33), (14, 24, 34), (15, 25, 35), (16, 26, 36)):
                if cx in by_c and cy in by_c:
                    pt = _xform_xy(by_c[cx], by_c[cy], by_c.get(cz, 0.0), base, ins, sc, rot_deg)
                    new_n = [
                        (c, pt[0] if c == cx else pt[1] if c == cy else pt[2] if c == cz else v)
                        for c, v in new_n
                    ]
            if et in ("TEXT", "MTEXT"):
                new_n = [
                    (c, v * abs(sc[1]) if c == 40 else ((v + rot_deg) % 360.0 if c == 50 else v))
                    for c, v in new_n
                ]
                if sc[0] < 0:
                    ints["mirror_x"] = ints.get("mirror_x", 0) ^ 1
                if sc[1] < 0:
                    ints["mirror_y"] = ints.get("mirror_y", 0) ^ 1
            nums = new_n
        else:
            # Generic fallback for SPLINE or other entities with sequential (10,20[,30]) / (11,21[,31]) points
            new_n = list(nums)
            ti = 0
            while ti < len(new_n):
                c0 = new_n[ti][0]
                if c0 in (10, 11) and ti + 1 < len(new_n) and new_n[ti + 1][0] == c0 + 10:
                    has_z = ti + 2 < len(new_n) and new_n[ti + 2][0] == c0 + 20
                    zv = new_n[ti + 2][1] if has_z else 0.0
                    pt = _xform_xy(new_n[ti][1], new_n[ti + 1][1], zv, base, ins, sc, rot_deg)
                    new_n[ti] = (c0, pt[0])
                    new_n[ti + 1] = (c0 + 10, pt[1])
                    if has_z:
                        new_n[ti + 2] = (c0 + 20, pt[2])
                        ti += 3
                    else:
                        ti += 2
                else:
                    ti += 1
            nums = new_n
        return {"type": et, "texts": txts, "ints": ints, "nums": nums, "ltscale": ent.get("ltscale", 1.0)}

    def _expand_inserts(ents: list[dict[str, Any]], visiting: set[str]) -> tuple[list[dict[str, Any]] | None, str | None]:
        out_ents: list[dict[str, Any]] = []
        for e in ents:
            if e["type"] != "INSERT":
                out_ents.append(e)
                continue
            bname = e["texts"].get("2", "").strip().upper()
            if not bname or bname not in blocks:
                return None, f"INSERT references missing block {bname!r}"
            if bname in visiting:
                return None, f"cyclic INSERT block reference {bname!r}"
            blk = blocks[bname]
            by_c = dict(e["nums"])
            ins_pt = (by_c.get(10, 0.0), by_c.get(20, 0.0), by_c.get(30, 0.0))
            sc = (by_c.get(41, 1.0), by_c.get(42, 1.0), by_c.get(43, 1.0))
            rot = by_c.get(50, 0.0)
            col_count = int(e["ints"].get("70", 1))
            row_count = int(e["ints"].get("71", 1))
            col_sp = by_c.get(44, 0.0)
            row_sp = by_c.get(45, 0.0)
            if col_count < 1 or row_count < 1 or col_count * row_count > 10000:
                return None, f"invalid INSERT grid ({col_count}x{row_count})"
            p_layer = e["texts"].get("8", "0").upper()
            p_hidden = e["ints"].get("60", 0) != 0
            sub_expanded, serr = _expand_inserts(blk["entities"], visiting | {bname})
            if serr is not None or sub_expanded is None:
                return None, serr
            rad = math.radians(rot)
            ca, sa = math.cos(rad), math.sin(rad)
            for ci in range(col_count):
                for ri in range(row_count):
                    dx = ci * col_sp
                    dy = ri * row_sp
                    cell_ins = (ins_pt[0] + dx * ca - dy * sa, ins_pt[1] + dx * sa + dy * ca, ins_pt[2])
                    for se in sub_expanded:
                        out_ents.append(_transform_dxf_entity(se, blk["base"], cell_ins, sc, rot, p_layer, parent_hidden=p_hidden))
        return out_ents, None

    expanded_ents, exp_err = _expand_inserts(entities, set())
    if exp_err is not None or expanded_ents is None:
        return {"valid": False, "error": exp_err or "INSERT expansion failed"}
    entities = expanded_ents

    # Resolve effective entity linetype and effective linetype scale (group 48 * $LTSCALE) for patterned entities.
    for e in entities:
        raw_lt = e["texts"].pop("6", "").strip().upper()
        layer_name = e["texts"].get("8", "0").upper()
        layer_lt = str(layers.get(layer_name, {}).get("linetype", "CONTINUOUS")).upper()
        eff_lt = layer_lt if (not raw_lt or raw_lt == "BYLAYER") else raw_lt
        e["texts"]["eff_ltype"] = eff_lt
        lt_def = ltypes.get(eff_lt)
        is_patterned = (eff_lt != "CONTINUOUS") or bool(lt_def and lt_def.get("elements"))
        if is_patterned:
            eff_scale = ltscale_global * float(e.get("ltscale", 1.0))
            e["nums"] = [*e["nums"], (48, eff_scale)]

    by_type: dict[str, int] = {}
    for e in entities:
        t = e["type"]
        by_type[t] = by_type.get(t, 0) + 1
    return {
        "valid": True,
        "insunits": insunits,
        "layers": layers,
        "ltypes": ltypes,
        "entity_count": len(entities),
        "by_type": by_type,
        "entities": entities,
    }


def _dxf_val_close(v1: float, v2: float) -> bool:
    return math.isclose(v1, v2, rel_tol=1e-5, abs_tol=0.01)


def _dxf_open_endpoint_counts(entities: list[dict[str, Any]], snap_mm: float = 1e-6) -> dict[str, int]:
    """Count dangling (odd-valence) endpoints per layer using exact stock-importer snap tolerance (1e-6 mm).

    Catches small breaks/gaps in closed outlines (even 0.0001 mm at x=90) while accepting corners
    where both meeting endpoints move together cleanly.
    """
    by_layer_pts: dict[str, list[tuple[float, float, float]]] = {}
    for e in entities:
        if e["ints"].get("60", 0) != 0:
            continue
        layer = e["texts"].get("8", "0")
        etype = e["type"]
        nums = e["nums"]
        if etype == "LINE" and len(nums) >= 6:
            pts = by_layer_pts.setdefault(layer, [])
            pts.append((nums[0][1], nums[1][1], nums[2][1]))
            pts.append((nums[3][1], nums[4][1], nums[5][1]))
        elif etype in ("LWPOLYLINE", "POLYLINE") and (e["ints"].get("70", 0) & 1) == 0 and e["ints"].get("90", 0) >= 2:
            # Open polyline start and end vertices (stride 5 for LWPOLYLINE, stride 6 with Z for POLYLINE)
            stride = 6 if etype == "POLYLINE" else 5
            n_verts = e["ints"]["90"]
            if len(nums) >= 2 + stride * n_verts:
                elev = nums[0][1]
                x0, y0 = nums[2][1], nums[3][1]
                z0 = nums[4][1] if stride == 6 else elev
                last_off = 2 + stride * (n_verts - 1)
                x1, y1 = nums[last_off][1], nums[last_off + 1][1]
                z1 = nums[last_off + 2][1] if stride == 6 else elev
                pts = by_layer_pts.setdefault(layer, [])
                pts.append((x0, y0, z0))
                pts.append((x1, y1, z1))

    dangling: dict[str, int] = {}
    for layer, pts in by_layer_pts.items():
        if len(pts) > 4000:
            continue
        # Cluster endpoints within snap_mm via union-find over a spatial grid
        cell = snap_mm
        grid: dict[tuple[int, int, int], list[int]] = {}
        parent = list(range(len(pts)))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for idx, (px, py, pz) in enumerate(pts):
            try:
                gx, gy, gz = math.floor(px / cell), math.floor(py / cell), math.floor(pz / cell)
            except OverflowError:
                continue
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for j in grid.get((gx + dx, gy + dy, gz + dz), ()):
                            qx, qy, qz = pts[j]
                            if math.hypot(px - qx, py - qy, pz - qz) <= snap_mm:
                                ra, rb = _find(idx), _find(j)
                                if ra != rb:
                                    parent[ra] = rb
            grid.setdefault((gx, gy, gz), []).append(idx)

        cluster_sizes: dict[int, int] = {}
        for idx in range(len(pts)):
            r = _find(idx)
            cluster_sizes[r] = cluster_sizes.get(r, 0) + 1
        dangling[layer] = sum(1 for cnt in cluster_sizes.values() if cnt == 1)
    return dangling


def _dxf_nums_close(a: list[tuple[int, float]], b: list[tuple[int, float]]) -> bool:
    if len(a) != len(b):
        return False
    return all(c1 == c2 and _dxf_val_close(v1, v2) for (c1, v1), (c2, v2) in zip(a, b, strict=True))


def _is_undirected_straight_lwpoly(etype: str, ints_dict: dict[str, int], nums: list[tuple[int, float]]) -> bool:
    """True for an open 2-vertex zero-bulge uniform-width LWPOLYLINE (geometrically identical under endpoint reversal)."""
    if etype != "LWPOLYLINE":
        return False
    if (ints_dict.get("70", 0) & 1) != 0 or ints_dict.get("90") != 2:
        return False
    if len(nums) < 12:
        return False
    # Layout: (38, elev), (39, thick), [0]: (10,x0),(20,y0),(40,sw0),(41,ew0),(42,b0), [1]: (10,x1),(20,y1),(40,sw1),(41,ew1),(42,b1)
    return abs(nums[6][1]) <= 1e-6 and abs(nums[11][1]) <= 1e-6 and _dxf_val_close(nums[4][1], nums[5][1])


def _dxf_normals_close(a: list[tuple[int, float]], b: list[tuple[int, float]], max_radius: float) -> bool:
    """Compare normalized extrusion vectors (210/220/230) with radius-scaled displacement bound <= 0.01 mm."""
    na = {c: v for c, v in a if c in (210, 220, 230)}
    nb = {c: v for c, v in b if c in (210, 220, 230)}
    if not na and not nb:
        return True
    dx = na.get(210, 0.0) - nb.get(210, 0.0)
    dy = na.get(220, 0.0) - nb.get(220, 0.0)
    dz = na.get(230, 1.0) - nb.get(230, 1.0)
    diff = math.sqrt(dx * dx + dy * dy + dz * dz)
    return (max(1.0, max_radius) * diff) <= 0.01 and diff <= 1e-3


def _dxf_max_coord_radius(nums: list[tuple[int, float]]) -> float:
    r = 1.0
    for c, v in nums:
        if c in (10, 20, 30, 11, 21, 31, 40):
            r = max(r, abs(v))
    return r


def _lwpoly_nums_close(
    ints_dict: dict[str, int],
    a: list[tuple[int, float]],
    b: list[tuple[int, float]],
    *,
    stride: int = 5,
) -> bool:
    """Compare LWPOLYLINE (stride 5) or POLYLINE (stride 6 with Z) vertices/widths/bulges/normal; supports closed cyclic rotation."""
    if len(a) != len(b):
        return False
    n_verts = ints_dict.get("90", 0)
    vert_end = 2 + stride * n_verts
    if len(a) < vert_end:
        return _dxf_nums_close(a, b)
    if not _dxf_nums_close(a[:2], b[:2]):
        return False
    if not _dxf_normals_close(a[vert_end:], b[vert_end:], _dxf_max_coord_radius(a)):
        return False
    a_tail_non_norm = [(c, v) for c, v in a[vert_end:] if c not in (210, 220, 230)]
    b_tail_non_norm = [(c, v) for c, v in b[vert_end:] if c not in (210, 220, 230)]
    if not _dxf_nums_close(a_tail_non_norm, b_tail_non_norm):
        return False
    closed = (ints_dict.get("70", 0) & 1) != 0

    def _check_shift(shift: int) -> bool:
        for vi in range(n_verts):
            off_a = 2 + stride * vi
            off_b = 2 + stride * ((vi + shift) % n_verts)
            if stride == 6:
                ax, ay, az, asw, aew, ab = (
                    a[off_a][1], a[off_a + 1][1], a[off_a + 2][1], a[off_a + 3][1], a[off_a + 4][1], a[off_a + 5][1],
                )
                bx, by, bz, bsw, bew, bb = (
                    b[off_b][1], b[off_b + 1][1], b[off_b + 2][1], b[off_b + 3][1], b[off_b + 4][1], b[off_b + 5][1],
                )
                if not (_dxf_val_close(ax, bx) and _dxf_val_close(ay, by) and _dxf_val_close(az, bz) and _dxf_val_close(asw, bsw) and _dxf_val_close(aew, bew)):
                    return False
            else:
                ax, ay, asw, aew, ab = a[off_a][1], a[off_a + 1][1], a[off_a + 2][1], a[off_a + 3][1], a[off_a + 4][1]
                bx, by, bsw, bew, bb = b[off_b][1], b[off_b + 1][1], b[off_b + 2][1], b[off_b + 3][1], b[off_b + 4][1]
                if not (_dxf_val_close(ax, bx) and _dxf_val_close(ay, by) and _dxf_val_close(asw, bsw) and _dxf_val_close(aew, bew)):
                    return False
            if vi + 1 < n_verts or (closed and n_verts >= 2):
                nxt_a = 2 + stride * ((vi + 1) % n_verts)
                chord = math.hypot(a[nxt_a][1] - ax, a[nxt_a + 1][1] - ay)
                sagitta_err = 0.5 * chord * abs(ab - bb)
                if sagitta_err > 0.01 or abs(ab - bb) > 0.005:
                    return False
            elif abs(ab - bb) > 0.005:
                return False
        return True

    if _check_shift(0):
        return True
    if closed and n_verts >= 2:
        for sh in range(1, n_verts):
            if _check_shift(sh):
                return True
    return False


def _arc_nums_close(a: list[tuple[int, float]], b: list[tuple[int, float]]) -> bool:
    """Compare DXF ARC center, radius, thickness, normal, and radius-scaled directed CCW sweep."""
    if len(a) != len(b):
        return False
    da = dict(a)
    db = dict(b)
    if da.keys() != db.keys():
        return False
    for k in (10, 20, 30, 40, 39, 48):
        if k in da and not _dxf_val_close(da[k], db[k]):
            return False
    radius = max(1e-6, abs(da.get(40, 1.0)))
    if not _dxf_normals_close(a, b, max(_dxf_max_coord_radius(a), radius)):
        return False
    s1, e1 = da[50] % 360.0, da[51] % 360.0
    s2, e2 = db[50] % 360.0, db[51] % 360.0
    sw1 = (e1 - s1) % 360.0
    sw2 = (e2 - s2) % 360.0
    if sw1 == 0.0 and da[50] != da[51]:
        sw1 = 360.0
    if sw2 == 0.0 and db[50] != db[51]:
        sw2 = 360.0

    def _ang_dist_deg(u: float, v: float) -> float:
        d = abs(u - v) % 360.0
        return min(d, 360.0 - d)

    ds = _ang_dist_deg(s1, s2)
    de = _ang_dist_deg(e1, e2)
    dsw = abs(sw1 - sw2)
    deg2rad = math.pi / 180.0
    if (radius * ds * deg2rad) > 0.01 or (radius * de * deg2rad) > 0.01:
        return False
    if (radius * dsw * deg2rad) > 0.01 or dsw > 0.1:
        return False
    return True


def _ellipse_nums_close(a: list[tuple[int, float]], b: list[tuple[int, float]]) -> bool:
    """Compare DXF ELLIPSE center, major axis, radius-scaled minor ratio (40), normal, and directed CCW sweep (41..42)."""
    if len(a) != len(b):
        return False
    da = dict(a)
    db = dict(b)
    if da.keys() != db.keys():
        return False
    for k in (10, 20, 30, 11, 21, 31, 48):
        if k in da and not _dxf_val_close(da[k], db[k]):
            return False
    major_r = max(1e-6, math.hypot(da.get(11, 0.0), da.get(21, 0.0), da.get(31, 0.0)))
    if not _dxf_normals_close(a, b, max(_dxf_max_coord_radius(a), major_r)):
        return False
    r1, r2 = da.get(40, 1.0), db.get(40, 1.0)
    if (r1 == 0.0) != (r2 == 0.0):
        return False
    if major_r * abs(r1 - r2) > 0.01 or abs(r1 - r2) > 1e-3:
        return False
    two_pi = 2.0 * math.pi
    s1_raw, e1_raw = da.get(41, 0.0), da.get(42, two_pi)
    s2_raw, e2_raw = db.get(41, 0.0), db.get(42, two_pi)
    s1, e1 = s1_raw % two_pi, e1_raw % two_pi
    s2, e2 = s2_raw % two_pi, e2_raw % two_pi
    sw1 = (e1 - s1) % two_pi
    sw2 = (e2 - s2) % two_pi
    if sw1 == 0.0 and not math.isclose(s1_raw, e1_raw, abs_tol=1e-9):
        sw1 = two_pi
    if sw2 == 0.0 and not math.isclose(s2_raw, e2_raw, abs_tol=1e-9):
        sw2 = two_pi

    def _ang_dist_rad(u: float, v: float) -> float:
        d = abs(u - v) % two_pi
        return min(d, two_pi - d)

    ds = _ang_dist_rad(s1, s2)
    de = _ang_dist_rad(e1, e2)
    dsw = abs(sw1 - sw2)
    if (major_r * ds) > 0.01 or (major_r * de) > 0.01:
        return False
    if (major_r * dsw) > 0.01 or dsw > 2e-3:
        return False
    return True


def _dxf_entity_nums_close(
    etype: str,
    ints_dict: dict[str, int],
    a: list[tuple[int, float]],
    b: list[tuple[int, float]],
) -> bool:
    if len(a) != len(b):
        return False
    if etype in ("LWPOLYLINE", "POLYLINE"):
        stride = 6 if etype == "POLYLINE" else 5
        if _lwpoly_nums_close(ints_dict, a, b, stride=stride):
            return True
        if etype == "LWPOLYLINE" and _is_undirected_straight_lwpoly(etype, ints_dict, a) and _is_undirected_straight_lwpoly(etype, ints_dict, b):
            a_rev = [a[0], a[1], a[7], a[8], a[4], a[5], a[6], a[2], a[3], a[9], a[10], a[11], *a[12:]]
            return _lwpoly_nums_close(ints_dict, a_rev, b, stride=5)
        return False
    if etype == "ARC":
        return _arc_nums_close(a, b)
    if etype == "ELLIPSE":
        return _ellipse_nums_close(a, b)
    if not _dxf_normals_close(a, b, _dxf_max_coord_radius(a)):
        return False
    if _dxf_nums_close(a, b):
        return True
    if etype == "LINE" and len(a) >= 10:
        # Check reversed endpoints (p0 <-> p1) while keeping thickness (index 6), normal (7..9), and extras matched.
        a_rev = [
            (10, a[3][1]), (20, a[4][1]), (30, a[5][1]),
            (11, a[0][1]), (21, a[1][1]), (31, a[2][1]),
            *a[6:],
        ]
        return _dxf_nums_close(a_rev, b)
    return False


def _dxf_exact_sig(etype: str, ints_dict: dict[str, int], nums: list[tuple[int, float]]) -> tuple[tuple[int, float], ...]:
    """Canonical exact signature for O(N) fast-path multiset cancellation (undirected & cyclic-rotation safe)."""
    rounded = tuple((c, round(v, 9) if abs(v) < 1e15 else v) for c, v in nums)
    if etype == "LINE" and len(rounded) >= 7:
        p0 = (rounded[0][1], rounded[1][1], rounded[2][1])
        p1 = (rounded[3][1], rounded[4][1], rounded[5][1])
        if p1 < p0:
            return (
                (10, p1[0]), (20, p1[1]), (30, p1[2]),
                (11, p0[0]), (21, p0[1]), (31, p0[2]),
                *rounded[6:],
            )
    elif _is_undirected_straight_lwpoly(etype, ints_dict, nums):
        p0 = (rounded[2][1], rounded[3][1])
        p1 = (rounded[7][1], rounded[8][1])
        if p1 < p0:
            return (rounded[0], rounded[1], rounded[7], rounded[8], rounded[4], rounded[5], rounded[6], rounded[2], rounded[3], rounded[9], rounded[10], rounded[11], *rounded[12:])
    elif etype in ("LWPOLYLINE", "POLYLINE") and (ints_dict.get("70", 0) & 1) != 0 and ints_dict.get("90", 0) >= 2:
        stride = 6 if etype == "POLYLINE" else 5
        n_v = ints_dict["90"]
        if len(rounded) >= 2 + stride * n_v:
            vtuples = [rounded[2 + stride * k : 2 + stride * (k + 1)] for k in range(n_v)]
            best = min(range(n_v), key=lambda sh: vtuples[sh:] + vtuples[:sh])
            rot = [item for grp in (vtuples[best:] + vtuples[:best]) for item in grp]
            return (rounded[0], rounded[1], *rot, *rounded[2 + stride * n_v :])
    return rounded


def _dxf_bucket_key(etype: str, ints_dict: dict[str, int], nums: list[tuple[int, float]], cell: float = 0.25) -> tuple[int, int, int]:
    """Coarse spatial hash (len, qx, qy); uses midpoint/centroid for rotation- and reversal-invariant bucketing."""
    stride = 6 if etype == "POLYLINE" else 5
    if etype == "LINE" and len(nums) >= 6:
        x = 0.5 * (nums[0][1] + nums[3][1])
        y = 0.5 * (nums[1][1] + nums[4][1])
    elif etype in ("LWPOLYLINE", "POLYLINE") and ints_dict.get("90", 0) >= 2 and len(nums) >= 2 + stride * ints_dict["90"]:
        n_v = ints_dict["90"]
        x = sum(nums[2 + stride * k][1] for k in range(n_v)) / n_v
        y = sum(nums[2 + stride * k + 1][1] for k in range(n_v)) / n_v
    elif etype in ("LWPOLYLINE", "POLYLINE") and len(nums) >= 4:
        x = nums[2][1]
        y = nums[3][1]
    else:
        x = nums[0][1] if len(nums) > 0 else 0.0
        y = nums[1][1] if len(nums) > 1 else 0.0
    try:
        qx = math.floor(x / cell)
        qy = math.floor(y / cell)
    except OverflowError:
        return (len(nums), 0, 0)
    return (len(nums), qx, qy)


def _bipartite_perfect_match(n: int, adj: list[list[int]]) -> tuple[bool, int]:
    """Complete bipartite matching (Kuhn augmenting paths) over n left/right residual nodes."""
    match_r = [-1] * n
    # Greedy warm start
    matched_l = [False] * n
    for u in range(n):
        for v in adj[u]:
            if match_r[v] == -1:
                match_r[v] = u
                matched_l[u] = True
                break

    def _dfs(u: int, seen: list[bool]) -> bool:
        for v in adj[u]:
            if seen[v]:
                continue
            seen[v] = True
            if match_r[v] == -1 or _dfs(match_r[v], seen):
                match_r[v] = u
                return True
        return False

    for u in range(n):
        if matched_l[u]:
            continue
        seen = [False] * n
        if not _dfs(u, seen):
            return False, u
    return True, -1


def compare_dxf(ref_text: str, sub_text: str) -> tuple[bool, str, dict[str, Any]]:
    """Compare two DXF files structurally with exact multiset cancellation + complete bipartite tolerance matching."""
    rp = parse_dxf(ref_text)
    sp = parse_dxf(sub_text)
    info: dict[str, Any] = {
        "ref_valid": rp["valid"],
        "sub_valid": sp["valid"],
        "ref_units": rp.get("insunits"),
        "sub_units": sp.get("insunits"),
        "ref_counts": rp.get("by_type", {}),
        "sub_counts": sp.get("by_type", {}),
    }
    if not rp["valid"] or not sp["valid"]:
        return False, f"invalid_dxf(ref={rp.get('error')},sub={sp.get('error')})", info
    if rp["insunits"] != sp["insunits"]:
        return False, f"dxf_units_mismatch({rp['insunits']}!={sp['insunits']})", info
    if rp["layers"] != sp["layers"]:
        return False, f"dxf_layers_mismatch({rp['layers']}!={sp['layers']})", info
    # Verify every referenced LTYPE pattern definition (total length + ordered dash/gap elements) matches.
    ref_ltypes = rp.get("ltypes", {})
    sub_ltypes = sp.get("ltypes", {})
    referenced_lts = {e["texts"].get("eff_ltype", "CONTINUOUS") for e in rp["entities"]}
    for linfo in rp["layers"].values():
        referenced_lts.add(str(linfo.get("linetype", "CONTINUOUS")).upper())
    for lt in sorted(referenced_lts):
        rl = ref_ltypes.get(lt)
        sl = sub_ltypes.get(lt)
        if rl is None and sl is None:
            continue
        if rl is None or sl is None:
            return False, f"dxf_ltype_missing({lt})", info
        if not _dxf_val_close(rl["length"], sl["length"]) or len(rl["elements"]) != len(sl["elements"]):
            return False, f"dxf_ltype_pattern_mismatch({lt})", info
        if not all(_dxf_val_close(x, y) for x, y in zip(rl["elements"], sl["elements"], strict=True)):
            return False, f"dxf_ltype_elements_mismatch({lt})", info
    if rp["entity_count"] != sp["entity_count"] or rp["by_type"] != sp["by_type"]:
        return False, f"dxf_entity_counts_mismatch({rp['by_type']}!={sp['by_type']})", info
    ref_open = _dxf_open_endpoint_counts(rp["entities"])
    sub_open = _dxf_open_endpoint_counts(sp["entities"])
    if ref_open != sub_open:
        return False, f"dxf_outline_connectivity_mismatch(ref_open={ref_open},sub_open={sub_open})", info

    def _group_key(e: dict[str, Any]) -> tuple[Any, ...]:
        return (
            e["type"],
            tuple(sorted(e["texts"].items())),
            tuple(sorted(e["ints"].items())),
        )

    ref_groups: dict[tuple[Any, ...], list[list[tuple[int, float]]]] = {}
    sub_groups: dict[tuple[Any, ...], list[list[tuple[int, float]]]] = {}
    for e in rp["entities"]:
        ref_groups.setdefault(_group_key(e), []).append(e["nums"])
    for e in sp["entities"]:
        sub_groups.setdefault(_group_key(e), []).append(e["nums"])

    if ref_groups.keys() != sub_groups.keys():
        return False, "dxf_entity_attr_group_mismatch", info

    for gk, r_list in ref_groups.items():
        s_list = sub_groups[gk]
        if len(r_list) != len(s_list):
            return False, f"dxf_group_count_mismatch({gk[0]}:{len(r_list)}!={len(s_list)})", info
        etype = gk[0]
        ints_dict = dict(gk[2])

        # Stage 1: O(N) exact multiset cancellation (immediately resolves byte-identical and exact entities).
        s_by_sig: dict[tuple[tuple[int, float], ...], list[int]] = {}
        for j, sn in enumerate(s_list):
            s_by_sig.setdefault(_dxf_exact_sig(etype, ints_dict, sn), []).append(j)
        s_used = [False] * len(s_list)
        rem_r: list[tuple[int, list[tuple[int, float]]]] = []
        for r_idx, rn in enumerate(r_list):
            sig = _dxf_exact_sig(etype, ints_dict, rn)
            bucket = s_by_sig.get(sig)
            if bucket:
                j = bucket.pop()
                s_used[j] = True
            else:
                rem_r.append((r_idx, rn))
        if not rem_r:
            continue
        rem_s = [sn for j, sn in enumerate(s_list) if not s_used[j]]

        # Stage 2: Complete bipartite matching on residual tolerance-perturbed entities.
        n_rem = len(rem_r)
        buckets: dict[tuple[int, int, int], list[int]] = {}
        for j, sn in enumerate(rem_s):
            buckets.setdefault(_dxf_bucket_key(etype, ints_dict, sn), []).append(j)
        adj: list[list[int]] = []
        for orig_idx, rn in rem_r:
            nlen, qx, qy = _dxf_bucket_key(etype, ints_dict, rn)
            cand_js: list[int] = []
            seen_j: set[int] = set()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in buckets.get((nlen, qx + dx, qy + dy), ()):
                        if j not in seen_j and _dxf_entity_nums_close(etype, ints_dict, rn, rem_s[j]):
                            cand_js.append(j)
                            seen_j.add(j)
            # Fallback scan for large-magnitude rel_tol matches spanning multiple 0.25 cells.
            if not cand_js:
                for j, sn in enumerate(rem_s):
                    if _dxf_entity_nums_close(etype, ints_dict, rn, sn):
                        cand_js.append(j)
            if not cand_js:
                if rp["entity_count"] <= 20:
                    info["ref_entities"] = rp["entities"]
                    info["sub_entities"] = sp["entities"]
                return False, f"dxf_entity_geom_mismatch({etype}#{orig_idx})", info
            adj.append(cand_js)

        ok_m, fail_u = _bipartite_perfect_match(n_rem, adj)
        if not ok_m:
            if rp["entity_count"] <= 20:
                info["ref_entities"] = rp["entities"]
                info["sub_entities"] = sp["entities"]
            return False, f"dxf_entity_geom_mismatch({etype}#{rem_r[fail_u][0]})", info

    return True, f"dxf_match(entities={rp['entity_count']},units={rp['insunits']})", info


_URDF_NUMERIC_ATTRS = {
    "xyz", "rpy", "value", "size", "radius", "length",
    "ixx", "ixy", "ixz", "iyy", "iyz", "izz",
    "lower", "upper", "effort", "velocity", "damping", "friction",
    "rgba", "scale", "multiplier", "offset",
}


def _parse_urdf_attr(key: str, val: str) -> Any:
    """Parse ONLY known numeric URDF attributes into floats; preserve link/joint/mesh identifiers as strings."""
    if key not in _URDF_NUMERIC_ATTRS:
        return val.strip()
    toks = val.split()
    if not toks:
        return ""
    try:
        nums = [float(t) for t in toks]
        return nums[0] if len(nums) == 1 else nums
    except ValueError:
        return val.strip()


def _urdf_to_obj(elem: ET.Element, prefixes: tuple[str, ...]) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    for k, v in sorted(elem.attrib.items()):
        v_masked = mask_text(v, prefixes)
        attrs[k] = _parse_urdf_attr(k, v_masked)
    children = [_urdf_to_obj(c, prefixes) for c in elem]
    # Canonicalize unordered sibling groups:
    # - <robot>, <joint>, <inertial>, <visual>, <collision>: sort by (tag, name, canonical repr)
    # - <link>: stably group children by role tag (inertial/visual/collision), preserving relative order within each role!
    if elem.tag in ("robot", "joint", "inertial", "visual", "collision"):
        children.sort(key=lambda c: (c["tag"], str(c["attrib"].get("name", "") if isinstance(c["attrib"], dict) else ""), json.dumps(c, sort_keys=True, default=repr)))
    elif elem.tag == "link":
        children.sort(key=lambda c: c["tag"])
    text = (elem.text or "").strip()
    attrib_val: Any = _UrdfInertia(attrs) if elem.tag == "inertia" else attrs
    return {"tag": elem.tag, "attrib": attrib_val, "text": mask_text(text, prefixes), "children": children}


def _validate_urdf_links(root: ET.Element) -> tuple[bool, str]:
    """Verify every URDF joint parent/child link reference resolves to a defined <link name='...'>."""
    defined_links = {
        el.attrib["name"].strip()
        for el in root.findall("link")
        if "name" in el.attrib and el.attrib["name"].strip()
    }
    for j in root.findall("joint"):
        jname = j.attrib.get("name", "<unnamed>")
        for role in ("parent", "child"):
            ref = j.find(role)
            if ref is None:
                return False, f"urdf_joint_missing_{role}:{jname}"
            lname = ref.attrib.get("link", "").strip()
            if lname not in defined_links:
                return False, f"urdf_undefined_{role}_link:{jname}->{lname}"
    return True, "ok"


def extract_urdf_mesh_refs(urdf_text: str) -> list[str]:
    """Return all <mesh filename="..."/> paths referenced by visual/collision elements in a URDF."""
    try:
        root = ET.fromstring(urdf_text)
    except ET.ParseError:
        return []
    refs: list[str] = []
    for mesh in root.iter("mesh"):
        fn = (mesh.attrib.get("filename") or "").strip()
        if fn and fn not in refs:
            refs.append(fn)
    return refs


def compare_urdf(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Compare URDF XML robot descriptions semantically (strict identifier strings + link resolution)."""
    try:
        r_root = ET.fromstring(ref_text)
        s_root = ET.fromstring(sub_text)
    except (ET.ParseError, RecursionError) as exc:
        return False, f"urdf_parse_error:{exc}"
    if r_root.tag != "robot" or s_root.tag != "robot":
        return False, f"urdf_bad_root:{r_root.tag}/{s_root.tag}"
    try:
        ok_rl, why_rl = _validate_urdf_links(r_root)
        if not ok_rl:
            return False, f"ref_{why_rl}"
        ok_sl, why_sl = _validate_urdf_links(s_root)
        if not ok_sl:
            return False, f"sub_{why_sl}"
        ro = _urdf_to_obj(r_root, ref_prefixes)
        so = _urdf_to_obj(s_root, sub_prefixes)
        ok = _json_close(ro, so, rel_tol=1e-3, abs_tol=1e-4)
        return ok, "urdf_match" if ok else "urdf_mismatch"
    except RecursionError:
        return False, "urdf_too_deep"


def _eval_blend_with_gold(gold_cli: Path, blend_file: Path, *, cmp_root: Path = Path("/tmp/solidcraft-png-cmp")) -> tuple[dict | None, str]:
    """Validate Blender header and cross-import .blend via gold `form.blend.import` under UID 10002."""
    if not blend_file.is_file():
        return None, "missing blend"
    head = blend_file.read_bytes()[:7]
    if head != b"BLENDER":
        return None, f"invalid blend magic: {head!r}"
    td = _make_private_cmp_dir(cmp_root, "blend_")
    try:
        target = td / blend_file.name
        _stage_cmp_copy(blend_file, target)
        home = td / "home"
        home.mkdir()
        script = td / "import.json"
        script.write_text(
            json.dumps([
                {"command": "form.blend.import", "params": {"path": str(target)}},
                {"command": "inspect.measure", "params": {}},
            ]),
            encoding="utf-8",
        )
        if os.geteuid() == 0:
            os.chown(script, 0, COMPARE_UID)
        os.chmod(script, 0o640)
        who: dict[str, Any] = {}
        prefix: list[str] = []
        if os.geteuid() == 0:
            os.chown(home, COMPARE_UID, COMPARE_UID)
            extra_gids: list[int] = []
            try:
                extra_gids.append(grp.getgrnam("goldcmp").gr_gid)
            except KeyError:
                pass
            who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": extra_gids}
            if netns_works(COMPARE_UID):
                prefix = list(NETNS)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LC_ALL": "C.UTF-8"}
        p = subprocess.run(
            [*prefix, str(gold_cli), "run", str(script), "--results"],
            capture_output=True, text=True, timeout=90, env=env, check=False, **who,
        )
        if p.returncode != 0:
            return None, f"gold blend import rc={p.returncode}: {p.stderr.strip()[:140]}"
        return _loads_strict(p.stdout), "ok"
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, ValueError) as exc:
        return None, f"gold blend error: {exc}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def compare_blend(gold_cli: Path, ref_blend: Path, sub_blend: Path) -> tuple[bool, str]:
    if not ref_blend.is_file() or not sub_blend.is_file():
        return False, "missing blend"
    if hashlib.sha256(ref_blend.read_bytes()).hexdigest() == hashlib.sha256(sub_blend.read_bytes()).hexdigest():
        return True, "exact"
    ev_r, err_r = _eval_blend_with_gold(gold_cli, ref_blend)
    if ev_r is None:
        return False, f"ref {err_r}"
    ev_s, err_s = _eval_blend_with_gold(gold_cli, sub_blend)
    if ev_s is None:
        return False, f"sub {err_s}"
    ok = _json_close(strip_volatile(ev_r), strip_volatile(ev_s), rel_tol=1e-3, abs_tol=1e-3)
    return ok, "blend_import_match" if ok else "blend_import_mismatch"


_SVG_NS = "http://www.w3.org/2000/svg"
_SVG_NUM_ATTRS = {
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "width", "height", "viewBox", "points", "d", "transform",
    "stroke-width", "stroke-miterlimit", "font-size", "opacity",
    "fill-opacity", "stroke-opacity", "dx", "dy", "offset",
}
_SVG_TOKEN_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z%]+|[,()]")


_SVG_PATH_TOKEN_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|[MmLlHhVvCcSsQqTtAaZz]|,")
_SVG_PATH_ARITY = {
    "M": 2, "L": 2, "T": 2,
    "H": 1, "V": 1,
    "S": 4, "Q": 4,
    "C": 6,
    "A": 7,
    "Z": 0,
}


_SVG_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_SVG_CMD_RE = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]")


def _canonicalize_svg_path(val: str) -> tuple[list[Any] | None, str | None]:
    """Parse SVG path `d` strictly into canonical absolute segments (strict comma-wsp grammar, S/T expansion, compact arc flags)."""
    pos = 0
    n = len(val)
    segs: list[Any] = []
    cx = cy = sx = sy = 0.0
    cur_cmd: str | None = None
    last_cmd_upper: str | None = None
    last_ctrl: tuple[float, float] | None = None

    def _skip_wsp() -> None:
        nonlocal pos
        while pos < n and val[pos].isspace():
            pos += 1

    def _skip_arg_sep(allow_comma: bool) -> str | None:
        nonlocal pos
        _skip_wsp()
        if pos < n and val[pos] == ",":
            if not allow_comma:
                return "unexpected_comma"
            pos += 1
            _skip_wsp()
            if pos >= n or val[pos] == "," or _SVG_CMD_RE.match(val, pos) is not None:
                return "dangling_or_repeated_comma"
        return None

    def _read_num(allow_leading_comma: bool) -> tuple[float | None, str | None]:
        nonlocal pos
        serr = _skip_arg_sep(allow_leading_comma)
        if serr is not None:
            return None, serr
        m = _SVG_NUM_RE.match(val, pos)
        if m is None:
            got = val[pos] if pos < n else "EOF"
            return None, f"expected_number_got:{got!r}"
        pos = m.end()
        fv = float(m.group(0))
        if not math.isfinite(fv):
            return None, f"non_finite_number:{m.group(0)!r}"
        return fv, None

    def _read_flag(allow_leading_comma: bool) -> tuple[float | None, str | None]:
        nonlocal pos
        serr = _skip_arg_sep(allow_leading_comma)
        if serr is not None:
            return None, serr
        if pos >= n or val[pos] not in ("0", "1"):
            got = val[pos] if pos < n else "EOF"
            return None, f"expected_arc_flag_got:{got!r}"
        fv = float(int(val[pos]))
        pos += 1
        return fv, None

    first_of_cmd = True
    while True:
        _skip_wsp()
        if pos >= n:
            break
        if val[pos] == ",":
            if cur_cmd is None or cur_cmd.upper() == "Z":
                return None, "unexpected_comma"
            # Comma only permitted between repeated parameter groups of the same command, NEVER before a new command or EOF
            pos += 1
            _skip_wsp()
            if pos >= n or val[pos] == "," or _SVG_CMD_RE.match(val, pos) is not None:
                return None, "dangling_or_repeated_comma"
            first_of_cmd = False
        else:
            cm = _SVG_CMD_RE.match(val, pos)
            if cm is not None:
                cur_cmd = cm.group(0)
                pos = cm.end()
                first_of_cmd = True
            elif cur_cmd is None:
                return None, f"unexpected_char:{val[pos]!r}"
            else:
                first_of_cmd = False

        if not first_of_cmd:
            if cur_cmd == "M":
                cur_cmd = "L"
            elif cur_cmd == "m":
                cur_cmd = "l"

        assert cur_cmd is not None
        up = cur_cmd.upper()
        rel = cur_cmd.islower()
        if up == "Z":
            segs.append(["Z"])
            cx, cy = sx, sy
            cur_cmd = None
            last_cmd_upper = "Z"
            last_ctrl = None
            continue
        if up == "A":
            vals_a: list[float] = []
            readers = (_read_num, _read_num, _read_num, _read_flag, _read_flag, _read_num, _read_num)
            for arg_i, reader in enumerate(readers):
                v, err = reader(arg_i > 0)
                if err is not None or v is None:
                    return None, err
                vals_a.append(v)
            rx, ry, rot, large, sweep, x, y = vals_a
            if rel:
                x += cx
                y += cy
            # Per SVG 1.1/2.0 F.6.2: coincident endpoints draw nothing (omit segment so near-full arcs never match vanished arcs).
            if x == cx and y == cy:
                last_cmd_upper = "A"
                last_ctrl = None
                continue
            rx_a, ry_a = abs(rx), abs(ry)
            if rx_a <= 1e-12 or ry_a <= 1e-12:
                cx, cy = x, y
                segs.append(["L", cx, cy])
                last_cmd_upper = "A"
                last_ctrl = None
                continue
            # SVG F.6.5 endpoint-to-center parameterization for directed sweep angle (overflow/underflow safe).
            phi = math.radians(rot % 360.0)
            cphi, sphi = math.cos(phi), math.sin(phi)
            dx2, dy2 = (cx - x) / 2.0, (cy - y) / 2.0
            x1p = cphi * dx2 + sphi * dy2
            y1p = -sphi * dx2 + cphi * dy2
            try:
                ux_n, uy_n = x1p / rx_a, y1p / ry_a
                lam = ux_n * ux_n + uy_n * uy_n
                if not math.isfinite(lam):
                    cx, cy = x, y
                    segs.append(["L", cx, cy])
                    last_cmd_upper = "A"
                    last_ctrl = None
                    continue
                if lam > 1.0:
                    s_lam = math.sqrt(lam)
                    rx_a *= s_lam
                    ry_a *= s_lam
                    ux_n, uy_n = x1p / rx_a, y1p / ry_a
                # Compute coef = sqrt(max(0, (1 - ux_n^2 - uy_n^2) / (ux_n^2 + uy_n^2))) safely without rx^2*ry^2 underflow
                den_n = max(1e-30, ux_n * ux_n + uy_n * uy_n)
                num_n = max(0.0, 1.0 - den_n)
                coef = math.sqrt(num_n / den_n)
            except (ZeroDivisionError, OverflowError, ValueError):
                cx, cy = x, y
                segs.append(["L", cx, cy])
                last_cmd_upper = "A"
                last_ctrl = None
                continue
            if (large > 0.5) == (sweep > 0.5):
                coef = -coef
            cxp = coef * (rx_a * y1p / ry_a)
            cyp = coef * (-ry_a * x1p / rx_a)

            def _vec_ang(ux: float, uy: float, vx: float, vy: float) -> float:
                dot = ux * vx + uy * vy
                nrm = max(1e-18, math.hypot(ux, uy) * math.hypot(vx, vy))
                ang = math.acos(max(-1.0, min(1.0, dot / nrm)))
                return -ang if (ux * vy - uy * vx) < 0 else ang

            dtheta = math.degrees(_vec_ang((x1p - cxp) / rx_a, (y1p - cyp) / ry_a, (-x1p - cxp) / rx_a, (-y1p - cyp) / ry_a))
            if sweep < 0.5 and dtheta > 0:
                dtheta -= 360.0
            elif sweep > 0.5 and dtheta < 0:
                dtheta += 360.0
            arc_cx = cphi * cxp - sphi * cyp + (cx + x) / 2.0
            arc_cy = sphi * cxp + cphi * cyp + (cy + y) / 2.0
            cx, cy = x, y
            segs.append(["A", arc_cx, arc_cy, rx_a, ry_a, rot % 360.0, large, sweep, dtheta, cx, cy])
            last_cmd_upper = "A"
            last_ctrl = None
            continue
        arity = _SVG_PATH_ARITY[up]
        vals: list[float] = []
        for arg_i in range(arity):
            v, err = _read_num(arg_i > 0)
            if err is not None or v is None:
                return None, err
            vals.append(v)
        if up == "M":
            x, y = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            cx = sx = x
            cy = sy = y
            segs.append(["M", cx, cy])
            last_cmd_upper = "M"
            last_ctrl = None
        elif up == "L":
            x, y = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            cx, cy = x, y
            segs.append(["L", cx, cy])
            last_cmd_upper = "L"
            last_ctrl = None
        elif up == "H":
            cx = (cx + vals[0]) if rel else vals[0]
            segs.append(["L", cx, cy])
            last_cmd_upper = "H"
            last_ctrl = None
        elif up == "V":
            cy = (cy + vals[0]) if rel else vals[0]
            segs.append(["L", cx, cy])
            last_cmd_upper = "V"
            last_ctrl = None
        elif up == "C":
            x1, y1 = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            x2, y2 = (cx + vals[2], cy + vals[3]) if rel else (vals[2], vals[3])
            x, y = (cx + vals[4], cy + vals[5]) if rel else (vals[4], vals[5])
            segs.append(["C", x1, y1, x2, y2, x, y])
            last_ctrl = (x2, y2)
            cx, cy = x, y
            last_cmd_upper = "C"
        elif up == "S":
            if last_cmd_upper in ("C", "S") and last_ctrl is not None:
                x1, y1 = 2.0 * cx - last_ctrl[0], 2.0 * cy - last_ctrl[1]
            else:
                x1, y1 = cx, cy
            x2, y2 = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            x, y = (cx + vals[2], cy + vals[3]) if rel else (vals[2], vals[3])
            segs.append(["C", x1, y1, x2, y2, x, y])
            last_ctrl = (x2, y2)
            cx, cy = x, y
            last_cmd_upper = "S"
        elif up == "Q":
            x1, y1 = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            x, y = (cx + vals[2], cy + vals[3]) if rel else (vals[2], vals[3])
            segs.append(["Q", x1, y1, x, y])
            last_ctrl = (x1, y1)
            cx, cy = x, y
            last_cmd_upper = "Q"
        elif up == "T":
            if last_cmd_upper in ("Q", "T") and last_ctrl is not None:
                x1, y1 = 2.0 * cx - last_ctrl[0], 2.0 * cy - last_ctrl[1]
            else:
                x1, y1 = cx, cy
            x, y = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            segs.append(["Q", x1, y1, x, y])
            last_ctrl = (x1, y1)
            cx, cy = x, y
            last_cmd_upper = "T"
    return segs, None


_SVG_SCALAR_LEN_ATTRS = {
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "width", "height", "stroke-width", "stroke-miterlimit", "font-size",
    "opacity", "fill-opacity", "stroke-opacity", "dx", "dy", "offset",
}
_SVG_SCALAR_LEN_RE = re.compile(
    r"^\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)(px|pt|pc|mm|cm|in|em|ex|%)?\s*$",
    re.ASCII,
)
_SVG_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_SVG_URL_REF_RE = re.compile(r"""url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)""")


def _parse_svg_comma_wsp_nums(val: str) -> tuple[list[float] | None, str | None]:
    """Parse a comma-wsp separated list of SVG numbers (rejects leading/trailing/repeated commas)."""
    s = val.strip()
    if not s:
        return [], None
    out: list[float] = []
    pos = 0
    n = len(s)
    while pos < n:
        if out:
            while pos < n and s[pos].isspace():
                pos += 1
            if pos < n and s[pos] == ",":
                pos += 1
                while pos < n and s[pos].isspace():
                    pos += 1
                if pos >= n or s[pos] == ",":
                    return None, "invalid_comma_separator"
        m = _SVG_NUM_RE.match(s, pos)
        if m is None:
            return None, f"expected_number_got:{s[pos]!r}"
        fv = float(m.group(0))
        if not math.isfinite(fv):
            return None, "non_finite_number"
        out.append(fv)
        pos = m.end()
        while pos < n and s[pos].isspace():
            pos += 1
    return out, None


def _svg_cos_sin_deg(deg: float) -> tuple[float, float]:
    """Exact cosine/sine at multiples of 90 degrees so rotate(90) == matrix(0 1 -1 0 0 0)."""
    rem = deg % 360.0
    if rem == 0.0:
        return 1.0, 0.0
    if rem == 90.0:
        return 0.0, 1.0
    if rem == 180.0:
        return -1.0, 0.0
    if rem == 270.0:
        return 0.0, -1.0
    r = math.radians(deg)
    return math.cos(r), math.sin(r)


def _svg_mat_mul(
    m1: tuple[float, float, float, float, float, float],
    m2: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _parse_svg_transform(val: str) -> tuple[list[Any] | None, str | None]:
    """Parse SVG transform list strictly and compose into a single canonical affine matrix."""
    s = val.strip()
    if not s:
        return [], None
    mat: tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    count = 0
    pos = 0
    n = len(s)
    func_re = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")
    arity_map = {"matrix": (6,), "translate": (1, 2), "scale": (1, 2), "rotate": (1, 3), "skewX": (1,), "skewY": (1,)}
    while pos < n:
        if count > 0:
            while pos < n and s[pos].isspace():
                pos += 1
            if pos < n and s[pos] == ",":
                pos += 1
                while pos < n and s[pos].isspace():
                    pos += 1
                if pos >= n:
                    return None, "dangling_comma_in_transform"
        m = func_re.match(s, pos)
        if m is None:
            return None, f"invalid_transform_at:{s[pos:pos+16]!r}"
        fname, fargs = m.group(1), m.group(2)
        nums, nerr = _parse_svg_comma_wsp_nums(fargs)
        if nerr is not None or nums is None or len(nums) not in arity_map[fname]:
            return None, f"invalid_transform_args:{fname}"
        if fname == "matrix":
            step = (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])
        elif fname == "translate":
            tx = nums[0]
            ty = nums[1] if len(nums) == 2 else 0.0
            step = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif fname == "scale":
            sx = nums[0]
            sy = nums[1] if len(nums) == 2 else sx
            step = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif fname == "rotate":
            ca, sa = _svg_cos_sin_deg(nums[0])
            if len(nums) == 3:
                cx, cy = nums[1], nums[2]
                step = _svg_mat_mul(_svg_mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), (ca, sa, -sa, ca, 0.0, 0.0)), (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                step = (ca, sa, -sa, ca, 0.0, 0.0)
        elif fname == "skewX":
            t = math.tan(math.radians(nums[0]))
            if not math.isfinite(t):
                return None, "non_finite_skewX"
            step = (1.0, 0.0, t, 1.0, 0.0, 0.0)
        else:  # skewY
            t = math.tan(math.radians(nums[0]))
            if not math.isfinite(t):
                return None, "non_finite_skewY"
            step = (1.0, t, 0.0, 1.0, 0.0, 0.0)
        mat = _svg_mat_mul(mat, step)
        if not all(math.isfinite(v) for v in mat):
            return None, "non_finite_transform_matrix"
        count += 1
        pos = m.end()
        while pos < n and s[pos].isspace():
            pos += 1
    # Tag linear matrix entries (a, b, c, d) for zero-vs-nonzero distinction (e.g. scale(0) != scale(5e-6))
    tagged = [(["ZERO"] if v == 0.0 else ["NZ", v]) if idx < 4 else v for idx, v in enumerate(mat)]
    return [["matrix", *tagged]], None


_SVG_FONT_SIZE_KEYWORDS = {
    "xx-small", "x-small", "small", "medium", "large", "x-large", "xx-large", "xxx-small", "smaller", "larger",
}
_SVG_STYLE_ID_RE = re.compile(r"#([A-Za-z_][A-Za-z0-9_-]*)")
_SVG_LEN_TOKEN_RE = re.compile(
    r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)(px|pt|pc|mm|cm|in|em|ex|%)?",
    re.ASCII,
)


def _parse_svg_len_list(val: str) -> tuple[list[Any] | None, str | None]:
    """Parse an SVG comma-wsp list of lengths (e.g. <text x="10 30 50">), rejecting invalid commas."""
    s = val.strip()
    if not s:
        return [], None
    out: list[Any] = []
    pos = 0
    n = len(s)
    while pos < n:
        if out:
            while pos < n and s[pos].isspace():
                pos += 1
            if pos < n and s[pos] == ",":
                pos += 1
                while pos < n and s[pos].isspace():
                    pos += 1
                if pos >= n or s[pos] == ",":
                    return None, "invalid_comma_separator"
        m = _SVG_LEN_TOKEN_RE.match(s, pos)
        if m is None:
            return None, f"expected_length_got:{s[pos]!r}"
        fv = float(m.group(1))
        if not math.isfinite(fv):
            return None, "non_finite_number"
        unit = m.group(2) or ""
        if unit == "px":
            unit = ""
        out.append([fv, unit] if unit else fv)
        pos = m.end()
        while pos < n and s[pos].isspace():
            pos += 1
    return out, None


def _parse_svg_geom_attr(tag: str, ak: str, val: str) -> tuple[list[Any] | None, str | None]:
    """Validate and parse an SVG geometry attribute according to its element and attribute type."""
    if tag in ("text", "tspan") and ak in ("x", "y", "dx", "dy"):
        return _parse_svg_len_list(val)
    if ak == "font-size":
        low = val.strip().lower()
        if low in _SVG_FONT_SIZE_KEYWORDS:
            return [low], None
    if ak in _SVG_SCALAR_LEN_ATTRS:
        m = _SVG_SCALAR_LEN_RE.match(val)
        if m is None:
            return None, f"invalid_scalar_length:{val!r}"
        fv = float(m.group(1))
        unit = m.group(2) or ""
        if ak not in ("opacity", "fill-opacity", "stroke-opacity") and unit == "px":
            unit = ""
        if ak in ("stroke-width", "opacity", "fill-opacity", "stroke-opacity"):
            tag_v: Any = ["ZERO"] if fv == 0.0 else ["NZ", fv]
            return ([tag_v, unit] if unit else [tag_v]), None
        return ([fv, unit] if unit else [fv]), None
    if ak == "viewBox":
        nums, err = _parse_svg_comma_wsp_nums(val)
        if err is not None or nums is None or len(nums) != 4:
            return None, f"invalid_viewBox:{err or 'expected_4_numbers'}"
        return nums, None
    if ak == "points":
        nums, err = _parse_svg_comma_wsp_nums(val)
        if err is not None or nums is None or len(nums) % 2 != 0:
            return None, f"invalid_points:{err or 'odd_coord_count'}"
        return nums, None
    if ak == "transform":
        return _parse_svg_transform(val)
    return _parse_svg_comma_wsp_nums(val)


def _collect_svg_ids(root: ET.Element) -> tuple[dict[str, str] | None, str | None]:
    """Collect all element IDs across an SVG document in deterministic order; reject duplicates."""
    id_map: dict[str, str] = {}
    for el in root.iter():
        raw_id = el.attrib.get("id")
        if raw_id is not None:
            if raw_id in id_map:
                return None, f"duplicate_id:{raw_id}"
            id_map[raw_id] = f"<SVG_ID_{len(id_map)}>"
    return id_map, None


def _svg_to_obj(
    elem: ET.Element,
    prefixes: tuple[str, ...],
    id_map: dict[str, str],
) -> tuple[dict[str, Any] | None, str | None]:
    if not elem.tag.startswith(f"{{{_SVG_NS}}}"):
        return None, f"non_svg_namespace:{elem.tag}"
    tag = elem.tag[len(_SVG_NS) + 2 :]
    attrs: dict[str, Any] = {}
    for k, v in sorted(elem.attrib.items()):
        if k.startswith("{"):
            ns, local = k[1:].split("}", 1)
            ak = f"{{{ns}}}{local}"
        else:
            ak = k
        if ak == "data-object":
            attrs[ak] = "<OBJ>"
        elif ak == "id":
            attrs[ak] = id_map[v]
        elif ak in ("href", _SVG_XLINK_HREF) and v.strip().startswith("#"):
            target_id = v.strip()[1:]
            if target_id not in id_map:
                return None, f"dangling_ref:#{target_id}"
            attrs[ak] = f"#{id_map[target_id]}"
        elif ak == "d" and tag == "path":
            parsed, perr = _canonicalize_svg_path(mask_text(v, prefixes))
            if perr is not None:
                return None, f"invalid_geom_attr:d:{perr}"
            attrs[ak] = parsed
        elif ak in _SVG_NUM_ATTRS:
            parsed, perr = _parse_svg_geom_attr(tag, ak, mask_text(v, prefixes))
            if perr is not None:
                return None, f"invalid_geom_attr:{ak}:{perr}"
            attrs[ak] = parsed
        else:
            vm = mask_text(v, prefixes).strip()
            # Resolve and validate any local url(#id) references (clip-path, fill, stroke, mask, filter, style, etc.)
            dangling: list[str] = []

            def _repl_url(m: re.Match[str]) -> str:
                tid = m.group(2)
                if tid not in id_map:
                    dangling.append(tid)
                    return m.group(0)
                return f"url(#{id_map[tid]})"

            vm = _SVG_URL_REF_RE.sub(_repl_url, vm)
            if dangling:
                return None, f"dangling_ref:#{dangling[0]}"
            attrs[ak] = " ".join(vm.split())
    children = []
    for c in elem:
        co, cerr = _svg_to_obj(c, prefixes, id_map)
        if cerr is not None:
            return None, cerr
        tail_raw = c.tail or ""
        tail = mask_text(tail_raw, prefixes) if tag in ("text", "tspan") else tail_raw.strip()
        if tail:
            co["tail"] = " ".join(tail.split())
        children.append(co)
    # Canonicalize ONLY contiguous runs of demonstrably disjoint view_label groups emitted from Rust HashMaps;
    # preserve paint order whenever any two labels could overlap or have unknown bounds!
    if tag == "svg" and len(children) > 1:
        def _svg_num_val(v: Any, default: float = 0.0) -> float:
            if isinstance(v, (int, float)):
                return float(v)
            if isinstance(v, list) and v:
                if isinstance(v[0], (int, float)):
                    return float(v[0])
                if isinstance(v[0], list) and v[0]:
                    if v[0][0] == "ZERO":
                        return 0.0
                    if v[0][0] == "NZ" and len(v[0]) >= 2:
                        return float(v[0][1])
            return default

        def _svg_extract_mat(node_attrib: dict[str, Any]) -> tuple[float, float, float, float, float, float]:
            tf = node_attrib.get("transform")
            if isinstance(tf, list) and tf and isinstance(tf[0], list) and tf[0][0] == "matrix" and len(tf[0]) == 7:
                vals: list[float] = []
                for it in tf[0][1:]:
                    if isinstance(it, list):
                        vals.append(0.0 if it[0] == "ZERO" else float(it[1]))
                    else:
                        vals.append(float(it))
                return (vals[0], vals[1], vals[2], vals[3], vals[4], vals[5])
            return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

        def _svg_node_bbox(
            node: dict[str, Any],
            cur_mat: tuple[float, float, float, float, float, float],
        ) -> tuple[float, float, float, float] | None:
            mat = _svg_mat_mul(cur_mat, _svg_extract_mat(node["attrib"]))
            t = node["tag"]
            at = node["attrib"]
            pts: list[tuple[float, float]] = []
            if t == "g":
                boxes: list[tuple[float, float, float, float]] = []
                for ch in node["children"]:
                    cb = _svg_node_bbox(ch, mat)
                    if cb is None:
                        return None
                    boxes.append(cb)
                if not boxes:
                    return None
                return (
                    min(b[0] for b in boxes),
                    min(b[1] for b in boxes),
                    max(b[2] for b in boxes),
                    max(b[3] for b in boxes),
                )
            if t == "rect":
                x, y = _svg_num_val(at.get("x")), _svg_num_val(at.get("y"))
                w, h = _svg_num_val(at.get("width")), _svg_num_val(at.get("height"))
                pts = [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
            elif t == "line":
                pts = [
                    (_svg_num_val(at.get("x1")), _svg_num_val(at.get("y1"))),
                    (_svg_num_val(at.get("x2")), _svg_num_val(at.get("y2"))),
                ]
            elif t == "circle":
                cx, cy, r = _svg_num_val(at.get("cx")), _svg_num_val(at.get("cy")), abs(_svg_num_val(at.get("r")))
                pts = [(cx - r, cy - r), (cx + r, cy - r), (cx - r, cy + r), (cx + r, cy + r)]
            elif t == "ellipse":
                cx, cy = _svg_num_val(at.get("cx")), _svg_num_val(at.get("cy"))
                rx, ry = abs(_svg_num_val(at.get("rx"))), abs(_svg_num_val(at.get("ry")))
                pts = [(cx - rx, cy - ry), (cx + rx, cy - ry), (cx - rx, cy + ry), (cx + rx, cy + ry)]
            elif t == "text":
                x, y = _svg_num_val(at.get("x")), _svg_num_val(at.get("y"))
                fs = max(1.0, abs(_svg_num_val(at.get("font-size"), 12.0)))
                txt_len = max(1, len(node.get("text", "")))
                w_est = txt_len * fs * 1.2 + fs
                anchor = str(at.get("text-anchor", "start")).lower()
                if anchor == "middle":
                    x0, x1 = x - 0.5 * w_est, x + 0.5 * w_est
                elif anchor == "end":
                    x0, x1 = x - w_est, x + fs
                else:
                    x0, x1 = x - fs, x + w_est
                pts = [(x0, y - 1.2 * fs), (x1, y - 1.2 * fs), (x0, y + 0.5 * fs), (x1, y + 0.5 * fs)]
            elif t in ("polygon", "polyline") and isinstance(at.get("points"), list) and len(at["points"]) >= 2:
                raw_p = at["points"]
                pts = [(float(raw_p[k]), float(raw_p[k + 1])) for k in range(0, len(raw_p) - 1, 2)]
            elif t == "path" and isinstance(at.get("d"), list):
                for seg in at["d"]:
                    if not isinstance(seg, list) or not seg:
                        continue
                    op = seg[0]
                    if op in ("M", "L") and len(seg) >= 3:
                        pts.append((float(seg[1]), float(seg[2])))
                    elif op == "C" and len(seg) >= 7:
                        pts.extend([(float(seg[1]), float(seg[2])), (float(seg[3]), float(seg[4])), (float(seg[5]), float(seg[6]))])
                    elif op == "Q" and len(seg) >= 5:
                        pts.extend([(float(seg[1]), float(seg[2])), (float(seg[3]), float(seg[4]))])
                    elif op == "A" and len(seg) >= 10:
                        cx_a, cy_a, rx_a, ry_a = float(seg[1]), float(seg[2]), abs(float(seg[3])), abs(float(seg[4]))
                        r_a = max(rx_a, ry_a)
                        pts.extend([
                            (cx_a - r_a, cy_a - r_a), (cx_a + r_a, cy_a - r_a),
                            (cx_a - r_a, cy_a + r_a), (cx_a + r_a, cy_a + r_a),
                            (float(seg[8]), float(seg[9])),
                        ])
                if not pts:
                    return None
            else:
                return None
            a, b, c, d, e, f = mat
            tpts = [(a * px + c * py + e, b * px + d * py + f) for px, py in pts]
            return (
                min(p[0] for p in tpts),
                min(p[1] for p in tpts),
                max(p[0] for p in tpts),
                max(p[1] for p in tpts),
            )

        def _svg_norm_color(raw: Any) -> str | None:
            if not isinstance(raw, str):
                return None
            c = raw.strip().lower()
            if c in ("none", "transparent"):
                return "none"
            if c in ("#000", "#000000", "black", "rgb(0,0,0)", "rgb(0, 0, 0)"):
                return "#000000"
            if c in ("#fff", "#ffffff", "white", "rgb(255,255,255)", "rgb(255, 255, 255)"):
                return "#ffffff"
            if re.fullmatch(r"#[0-9a-f]{3}", c):
                return "#" + "".join(ch * 2 for ch in c[1:])
            if re.fullmatch(r"#[0-9a-f]{6}", c):
                return c
            return c

        def _svg_monochrome_opaque_color(node: dict[str, Any], inh_fill: str = "#000000", inh_stroke: str = "none") -> str | None:
            """Return the single opaque painted color of node iff EVERY painted primitive uses that exact opaque color."""
            at = node["attrib"]
            for opk in ("opacity", "fill-opacity", "stroke-opacity"):
                if opk in at:
                    if _svg_num_val(at[opk], 1.0) < 1.0 - 1e-9:
                        return None
            if "style" in at or "class" in at or "filter" in at or "mask" in at:
                return None
            cur_fill = _svg_norm_color(at["fill"]) if "fill" in at else inh_fill
            cur_stroke = _svg_norm_color(at["stroke"]) if "stroke" in at else inh_stroke
            if cur_fill is None or cur_stroke is None:
                return None
            if cur_fill.startswith("url(") or cur_stroke.startswith("url("):
                return None
            if node["tag"] == "g":
                colors: set[str] = set()
                for ch in node["children"]:
                    cc = _svg_monochrome_opaque_color(ch, cur_fill, cur_stroke)
                    if cc is None:
                        return None
                    colors.add(cc)
                return next(iter(colors)) if len(colors) == 1 else None
            painted: set[str] = set()
            if cur_fill != "none":
                painted.add(cur_fill)
            if cur_stroke != "none":
                painted.add(cur_stroke)
            if not painted:
                # Default SVG stroked path with stroke-width but omitted stroke inherits parent (or black)
                return None
            return next(iter(painted)) if len(painted) == 1 else None

        def _view_labels_commute(
            run_items: list[dict[str, Any]],
            boxes: list[tuple[float, float, float, float] | None],
        ) -> bool:
            root_fill = _svg_norm_color(attrs.get("fill")) if "fill" in attrs else "#000000"
            root_stroke = _svg_norm_color(attrs.get("stroke")) if "stroke" in attrs else "none"
            if root_fill is None or root_stroke is None:
                monos: list[str | None] = [None] * len(run_items)
            else:
                monos = [_svg_monochrome_opaque_color(it, root_fill, root_stroke) for it in run_items]
            for bi in range(len(run_items)):
                for bj in range(bi + 1, len(run_items)):
                    ba, bb = boxes[bi], boxes[bj]
                    if ba is not None and bb is not None:
                        if ba[2] < bb[0] or bb[2] < ba[0] or ba[3] < bb[1] or bb[3] < ba[1]:
                            continue
                    # Overlapping or unknown bounds: only commute when BOTH paint the exact same single opaque color!
                    if monos[bi] is not None and monos[bi] == monos[bj]:
                        continue
                    return False
            return True

        canon_children: list[dict[str, Any]] = []
        idx = 0
        while idx < len(children):
            c = children[idx]
            dk = c["attrib"].get("data-kind") if c["tag"] == "g" else None
            if dk == "view_label" and c["attrib"].get("data-object") == "<OBJ>":
                j = idx + 1
                while (
                    j < len(children)
                    and children[j]["tag"] == "g"
                    and children[j]["attrib"].get("data-kind") == "view_label"
                    and children[j]["attrib"].get("data-object") == "<OBJ>"
                ):
                    j += 1
                run = children[idx:j]
                if len(run) > 1:
                    run_boxes = [_svg_node_bbox(it, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)) for it in run]
                    if _view_labels_commute(run, run_boxes):
                        run.sort(key=lambda item: json.dumps(item, sort_keys=True))
                canon_children.extend(run)
                idx = j
            else:
                canon_children.append(c)
                idx += 1
        children = canon_children
    text_raw = elem.text or ""
    if tag == "style":
        # Map CSS #id selectors through document id_map so renaming an id onto a styled selector cannot hide mismatches.
        def _repl_style_id(m: re.Match[str]) -> str:
            ident = m.group(1)
            return f"#{id_map[ident]}" if ident in id_map else m.group(0)

        text = " ".join(_SVG_STYLE_ID_RE.sub(_repl_style_id, mask_text(text_raw, prefixes)).split())
    elif tag in ("text", "tspan"):
        text = " ".join(mask_text(text_raw, prefixes).split())
    else:
        text = text_raw.strip()
    return {"tag": tag, "attrib": attrs, "text": text, "children": children}, None


def compare_svg(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Compare SVG XML documents semantically (strict SVG namespace, ID/ref integrity, geometry tolerance)."""
    try:
        r_root = ET.fromstring(ref_text)
        s_root = ET.fromstring(sub_text)
    except (ET.ParseError, RecursionError) as exc:
        return False, f"svg_parse_error:{exc}"
    if r_root.tag != f"{{{_SVG_NS}}}svg" or s_root.tag != f"{{{_SVG_NS}}}svg":
        return False, f"svg_bad_root:{r_root.tag}/{s_root.tag}"
    try:
        r_ids, ri_err = _collect_svg_ids(r_root)
        if ri_err is not None or r_ids is None:
            return False, f"ref_{ri_err}"
        s_ids, si_err = _collect_svg_ids(s_root)
        if si_err is not None or s_ids is None:
            return False, f"sub_{si_err}"
        ro, rerr = _svg_to_obj(r_root, ref_prefixes, r_ids)
        if rerr is not None:
            return False, f"ref_{rerr}"
        so, serr = _svg_to_obj(s_root, sub_prefixes, s_ids)
        if serr is not None:
            return False, f"sub_{serr}"
        ok = _json_close(ro, so, rel_tol=1e-6, abs_tol=1e-5)
        return ok, "svg_match" if ok else "svg_mismatch"
    except RecursionError:
        return False, "svg_too_deep"


def compare_gltf(ref_path: Path, sub_path: Path) -> tuple[bool, str]:
    """Compare JSON-based glTF 2.0 files structurally (ignores key order/whitespace, validates asset & external buffers)."""
    if not ref_path.is_file() or not sub_path.is_file():
        return False, "missing gltf"
    try:
        ra = _loads_strict(ref_path.read_text(encoding="utf-8", errors="replace"))
        sb = _loads_strict(sub_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        return False, f"gltf_parse_error:{exc}"
    if not isinstance(ra, dict) or not isinstance(sb, dict):
        return False, "gltf_not_object"
    if not isinstance(sb.get("asset"), dict) or not isinstance(sb["asset"].get("version"), str):
        return False, "gltf_missing_asset_version"
    r_bufs = ra.get("buffers")
    s_bufs = sb.get("buffers")
    if s_bufs is not None and not isinstance(s_bufs, list):
        return False, "gltf_invalid_buffers"
    if r_bufs is not None and not isinstance(r_bufs, list):
        return False, "gltf_invalid_ref_buffers"
    # Validate external buffer URIs, declared byteLength, and binary content parity
    if isinstance(s_bufs, list):
        if isinstance(r_bufs, list) and len(r_bufs) != len(s_bufs):
            return False, "gltf_buffer_count_mismatch"
        for idx, buf in enumerate(s_bufs):
            if not isinstance(buf, dict):
                return False, f"gltf_invalid_buffer_entry:{idx}"
            uri = buf.get("uri")
            if uri is not None:
                if not isinstance(uri, str):
                    return False, f"gltf_invalid_buffer_uri_type:{idx}"
                if not uri.startswith("data:"):
                    if uri.startswith("/") or ".." in Path(uri).parts:
                        return False, f"gltf_invalid_buffer_uri:{uri}"
                    bp = sub_path.parent / uri
                    if not bp.is_file():
                        return False, f"gltf_missing_buffer:{uri}"
                    sub_bytes = bp.read_bytes()
                    blen = buf.get("byteLength")
                    if isinstance(blen, int) and not isinstance(blen, bool) and len(sub_bytes) < blen:
                        return False, f"gltf_truncated_buffer:{uri}"
                    if isinstance(r_bufs, list) and idx < len(r_bufs) and isinstance(r_bufs[idx], dict):
                        r_uri = r_bufs[idx].get("uri")
                        if isinstance(r_uri, str) and not r_uri.startswith("data:") and not r_uri.startswith("/") and ".." not in Path(r_uri).parts:
                            rbp = ref_path.parent / r_uri
                            if rbp.is_file() and rbp.read_bytes() != sub_bytes:
                                return False, f"gltf_buffer_content_mismatch:{uri}"
    try:
        ok = _json_close(ra, sb, rel_tol=1e-4, abs_tol=1e-5)
    except RecursionError:
        return False, "gltf_too_deep"
    return ok, "gltf_match" if ok else "gltf_mismatch"


def compare_output_file(
    rel: str,
    ref_path: Path,
    sub_path: Path,
    gold_cli: Path,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
    *,
    is_gui: bool = False,
) -> tuple[bool, str]:
    """Dispatch comparison by file extension/kind."""
    if not ref_path.is_file() or not sub_path.is_file():
        return False, f"missing:{rel}"
    ext = Path(rel).suffix.lower()
    if ext == ".png":
        return compare_png(ref_path, sub_path, fuzz_pct=2.0, max_diff_ratio=0.005 if is_gui else 0.002)
    if ext == ".ico":
        return compare_ico(ref_path, sub_path)
    if ext == ".pdf":
        return compare_pdf(ref_path, sub_path)
    if ext == ".dxf":
        ok, why, _info = compare_dxf(
            ref_path.read_text(encoding="utf-8", errors="replace"),
            sub_path.read_text(encoding="utf-8", errors="replace"),
        )
        return ok, why
    if ext == ".svg":
        return compare_svg(
            ref_path.read_text(encoding="utf-8", errors="replace"),
            sub_path.read_text(encoding="utf-8", errors="replace"),
            ref_prefixes,
            sub_prefixes,
        )
    if ext == ".urdf":
        return compare_urdf(
            ref_path.read_text(encoding="utf-8", errors="replace"),
            sub_path.read_text(encoding="utf-8", errors="replace"),
            ref_prefixes,
            sub_prefixes,
        )
    if ext == ".gltf":
        return compare_gltf(ref_path, sub_path)
    if ext == ".blend":
        return compare_blend(gold_cli, ref_path, sub_path)
    if ext in CAD_EVAL_EXTS:
        return compare_cad_output(gold_cli, ref_path, sub_path)
    if ext == ".json":
        ok = compare_json(
            ref_path.read_text(encoding="utf-8", errors="replace"),
            sub_path.read_text(encoding="utf-8", errors="replace"),
            ref_prefixes,
            sub_prefixes,
        )
        return ok, "json_match" if ok else "json_mismatch"
    if rel in ("stdout.txt", "stderr.txt"):
        # Read raw bytes without Python universal-newline conversion so bare CR cannot mimic LF framing!
        rt = ref_path.read_bytes().decode("utf-8", errors="replace")
        st = sub_path.read_bytes().decode("utf-8", errors="replace")
        # If reference is a single standalone (NON-JSON-RPC) RFC 8259 JSON document, allow pretty-printing;
        # JSON-RPC 2.0 / MCP stdio messages ALWAYS require strict line-framed NDJSON (compare_json_lines)!
        ref_is_single_cli_json = False
        if rt.lstrip().startswith(("{", "[")):
            try:
                parsed_r = _loads_strict(rt)
                ref_is_single_cli_json = isinstance(parsed_r, (dict, list)) and not _is_jsonrpc_obj(parsed_r)
            except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
                ref_is_single_cli_json = False
        if ref_is_single_cli_json:
            ok_j = compare_json(rt, st, ref_prefixes, sub_prefixes)
            return ok_j, "json_stdout_match" if ok_j else "json_stdout_mismatch"
        # Check line-framed NDJSON / JSON-RPC 2.0 stdio streams authoritatively (even for a single message!).
        parsed_ndjson, ndjson_ok = compare_json_lines(rt, st, ref_prefixes, sub_prefixes)
        if parsed_ndjson:
            return ndjson_ok, "ndjson_match" if ndjson_ok else "ndjson_mismatch"
        ok = compare_text(rt, st, ref_prefixes, sub_prefixes)
        return ok, "text_match" if ok else "text_mismatch"
    if hashlib.sha256(ref_path.read_bytes()).hexdigest() == hashlib.sha256(sub_path.read_bytes()).hexdigest():
        return True, "exact"
    if ext in (".csv", ".txt"):
        ok = compare_text(
            ref_path.read_text(encoding="utf-8", errors="replace"),
            sub_path.read_text(encoding="utf-8", errors="replace"),
            ref_prefixes,
            sub_prefixes,
        )
        return ok, "text_match" if ok else "text_mismatch"
    return False, "bytes_mismatch"
