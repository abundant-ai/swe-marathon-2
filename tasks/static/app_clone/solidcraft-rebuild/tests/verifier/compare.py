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
from collections import Counter
import copy
import csv
import grp
import hashlib
import heapq
import io
import json
import math
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from urllib.parse import unquote as _url_unquote
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from .harness import NETNS, netns_works

COMPARE_UID = 10002


def _bound_timeout(default_s: float, deadline: float | None) -> float | None:
    """Clamp a subprocess timeout to the remaining grading deadline; return None if already expired."""
    if deadline is None:
        return default_s
    rem = deadline - time.monotonic()
    if rem <= 0.0:
        return None
    return min(default_s, rem)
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


class _UrdfScale:
    """Tagged wrapper for URDF <mesh scale> vectors compared relatively with strict zero preservation."""

    __slots__ = ("vals",)

    def __init__(self, vals: Any) -> None:
        self.vals = vals


class _UrdfLimit:
    """Tagged wrapper for URDF <limit> attributes compared relative to joint travel with locked-vs-movable rejection."""

    __slots__ = ("attrs",)

    def __init__(self, attrs: dict[str, Any]) -> None:
        self.attrs = attrs


class _UrdfMass:
    """Tagged wrapper for URDF <mass> attributes compared relatively with strict zero preservation."""

    __slots__ = ("attrs",)

    def __init__(self, attrs: dict[str, Any]) -> None:
        self.attrs = attrs


class _UrdfRpy:
    """Tagged wrapper for URDF <origin rpy> compared as SO(3) fixed-axis XYZ rotations."""

    __slots__ = ("vals",)

    def __init__(self, vals: Any) -> None:
        self.vals = vals


class _UrdfDim:
    """Tagged wrapper for URDF primitive dimensions (box size, cylinder radius/length, sphere radius) requiring finite positive values."""

    __slots__ = ("vals",)

    def __init__(self, vals: Any) -> None:
        self.vals = vals


class _UrdfDynamics:
    """Tagged wrapper for URDF <dynamics> attributes (defaults damping/friction=0.0, zero-preserving non-negative comparison)."""

    __slots__ = ("attrs",)

    def __init__(self, attrs: dict[str, Any]) -> None:
        self.attrs = attrs


_SCHEMA_NONNEG_INT_KEYS = {"minItems", "maxItems", "minLength", "maxLength", "minProperties", "maxProperties"}


_VAR_SIZE_EXPORT_EXTS = (
    ".svg", ".pdf", ".png", ".dxf", ".urdf", ".gltf", ".blend", ".csv",
    ".step", ".stp", ".iges", ".igs", ".stl", ".obj", ".3mf", ".glb", ".usda", ".usdz", ".sc",
)


class _McpPngData:
    """Tagged wrapper for base64 PNG payloads in MCP image responses (pixel-compared across PNG encoders)."""

    __slots__ = ("raw",)

    def __init__(self, raw: bytes) -> None:
        self.raw = raw


class _VolatileScalar:
    """Private sentinel for masked runtime volatile values so literal strings cannot forge a match."""

    __slots__ = ("kind", "slot")

    def __init__(self, kind: str, slot: int = -1) -> None:
        self.kind = kind
        self.slot = slot

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _VolatileScalar) and self.kind == other.kind and self.slot == other.slot

    def __repr__(self) -> str:
        return f"_VolatileScalar({self.kind!r}, {self.slot!r})" if self.slot >= 0 else f"_VolatileScalar({self.kind!r})"

    def __str__(self) -> str:
        return f"<VOLATILE_{self.kind.upper()}_{self.slot}>" if self.slot >= 0 else f"<VOLATILE_{self.kind.upper()}>"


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


_SCHEMA_LITERAL_DATA_KEYS = {"default", "const", "enum", "examples"}
_JSON_SCHEMA_TYPES = frozenset({"null", "boolean", "object", "array", "number", "string", "integer"})
_JSON_SCHEMA_STRUCT_KEYS = frozenset({
    "properties", "required", "additionalProperties", "patternProperties", "unevaluatedProperties",
    "items", "prefixItems", "additionalItems", "minItems", "maxItems", "uniqueItems",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    "minLength", "maxLength", "pattern", "format", "enum", "const",
    "allOf", "anyOf", "oneOf", "not", "$ref", "$defs", "definitions",
})
_JSON_SCHEMA_ALL_KEYS = _JSON_SCHEMA_STRUCT_KEYS | frozenset({
    "$schema", "$id", "$anchor", "$comment", "$vocabulary", "type",
    "title", "description", "default", "examples", "readOnly", "writeOnly", "deprecated",
    "minProperties", "maxProperties", "propertyNames", "dependentRequired", "dependentSchemas",
    "dependencies", "contains", "minContains", "maxContains", "unevaluatedItems",
    "if", "then", "else", "contentEncoding", "contentMediaType", "contentSchema", "nullable",
})
_NON_CMD_DATA_KEYS = frozenset({
    "result", "error", "errors", "ok", "rc", "exit_code", "status",
    "data", "value", "values", "bodies", "faces", "edges", "volume", "mass", "stdout", "stderr",
})


def _is_schema_root_dict(obj: Any, *, allow_bare_type: bool = False) -> bool:
    """Detect whether a dict in a CLI input/output schema position is a JSON Schema root."""
    if not isinstance(obj, dict):
        return False
    if "$schema" in obj:
        return True
    tv = obj.get("type")
    if tv == "object" and isinstance(obj.get("properties"), dict):
        return True
    if (
        isinstance(tv, str)
        and tv in _JSON_SCHEMA_TYPES
        and (
            any(k in obj for k in _JSON_SCHEMA_STRUCT_KEYS)
            or (allow_bare_type and set(obj.keys()).issubset(_JSON_SCHEMA_ALL_KEYS))
        )
    ):
        return True
    if (
        isinstance(tv, list)
        and len(tv) >= 1
        and len(set(tv)) == len(tv)
        and all(isinstance(t, str) and t in _JSON_SCHEMA_TYPES for t in tv)
        and (
            len(obj) == 1
            or any(k in obj for k in _JSON_SCHEMA_STRUCT_KEYS)
            or (allow_bare_type and set(obj.keys()).issubset(_JSON_SCHEMA_ALL_KEYS))
        )
    ):
        return True
    for comb in ("allOf", "anyOf", "oneOf"):
        cv = obj.get(comb)
        if isinstance(cv, list) and cv and all(isinstance(x, (dict, bool)) for x in cv):
            return True
    if isinstance(obj.get("$ref"), str) and obj["$ref"].startswith("#/"):
        return True
    if allow_bare_type and not obj:
        return True
    return False


def strip_volatile(
    obj: Any,
    prefixes: tuple[str, ...] = (),
    *,
    _id_map: dict[str, str] | None = None,
    _guid_map: dict[str, str] | None = None,
    _in_schema: bool = False,
    _in_schema_prop_map: bool = False,
    _in_schema_data: bool = False,
    _in_params: bool = False,
    _in_cmd_list: bool = False,
) -> Any:
    if _id_map is None:
        _id_map = {}
    if _guid_map is None:
        _guid_map = {}
    if isinstance(obj, dict):
        is_var_export = str(obj.get("path", "")).lower().endswith(_VAR_SIZE_EXPORT_EXTS)
        is_schema_obj = (
            not _in_schema_data
            and (
                _in_schema
                or "$schema" in obj
                or (obj.get("type") == "object" and isinstance(obj.get("properties"), dict))
            )
        )
        is_cmd_record = (
            not is_schema_obj
            and not _in_schema_data
            and not _in_params
            and ("input" in obj or "output" in obj)
            and (
                _in_cmd_list
                or (
                    isinstance(obj.get("id") or obj.get("name"), str)
                    and not (set(obj.keys()) & _NON_CMD_DATA_KEYS)
                )
            )
        )
        out = {}
        for k, v in sorted(obj.items()):
            is_literal_data = _in_schema_data or (
                is_schema_obj and not _in_schema_prop_map and k in _SCHEMA_LITERAL_DATA_KEYS
            )
            child_prop_map = (
                not is_literal_data
                and is_schema_obj
                and not _in_schema_prop_map
                and k in ("properties", "patternProperties", "$defs", "definitions")
            )
            child_schema = (not is_literal_data) and (
                is_schema_obj
                or (
                    k in ("$defs", "definitions", "patternProperties", "inputSchema", "outputSchema")
                    or (
                        k in ("input", "output")
                        and (
                            _is_schema_root_dict(v, allow_bare_type=is_cmd_record)
                            or (is_cmd_record and isinstance(v, bool))
                        )
                    )
                )
            )
            child_cmd_list = (
                not is_schema_obj
                and not _in_schema_data
                and not _in_params
                and k == "commands"
                and isinstance(v, list)
            )
            child_params = _in_params or (k == "params" and isinstance(v, dict))
            if (
                not is_schema_obj
                and not _in_schema_data
                and not _in_params
                and k == "tools"
                and isinstance(v, list)
                and set(obj.keys()).issubset({"tools", "nextCursor", "_meta"})
                and all(isinstance(x, dict) and isinstance(x.get("name"), str) and "inputSchema" in x for x in v)
                and len({x["name"] for x in v}) == len(v)
            ):
                ordered_tools = sorted(v, key=lambda x: x["name"])
                out[k] = [
                    strip_volatile(
                        x, prefixes, _id_map=_id_map, _guid_map=_guid_map,
                        _in_schema=False, _in_schema_data=False, _in_params=False,
                    )
                    for x in ordered_tools
                ]
                continue
            if (
                is_schema_obj
                and not _in_schema_prop_map
                and not _in_schema_data
                and k == "required"
                and isinstance(v, list)
                and all(isinstance(x, str) for x in v)
                and len(set(v)) == len(v)
            ):
                out[k] = sorted(v)
                continue
            if not is_schema_obj and not _in_schema_data and not _in_params:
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
            if k == "bytes" and is_var_export and not is_schema_obj and not _in_schema_data and not _in_params:
                if isinstance(v, int) and not isinstance(v, bool) and v > 0:
                    out[k] = _VOL_BYTES
                else:
                    out[k] = v
                continue
            if not is_schema_obj and not _in_schema_data and not _in_params and k in _BASE36_ID_KEYS and isinstance(v, str) and _BASE36_ID_RE.match(v):
                idx_s = _id_map.setdefault(v, str(len(_id_map)))
                out[k] = _VolatileScalar("id", int(idx_s))
            elif not is_schema_obj and not _in_schema_data and not _in_params and k == "pages" and isinstance(v, list) and all(isinstance(x, str) and _BASE36_ID_RE.match(x) for x in v):
                out[k] = [_VolatileScalar("id", int(_id_map.setdefault(x, str(len(_id_map))))) for x in v]
            elif not is_schema_obj and not _in_schema_data and not _in_params and k == "guid" and isinstance(v, str) and _HEX32_RE.match(v):
                idx_g = _guid_map.setdefault(v, str(len(_guid_map)))
                out[k] = _VolatileScalar("guid", int(idx_g))
            elif not is_schema_obj and not _in_schema_data and not _in_params and k == "design_hash" and isinstance(v, str) and _HEX64_RE.match(v):
                out[k] = _VOL_HASH
            elif not is_schema_obj and not _in_schema_data and not _in_params and k in _EPOCH_KEYS and isinstance(v, int) and not isinstance(v, bool) and v >= 1_500_000_000:
                out[k] = _VOL_EPOCH
            elif (
                not is_schema_obj
                and not _in_schema_data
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
                and not _in_schema_data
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
                    _in_schema_prop_map=child_prop_map,
                    _in_schema_data=is_literal_data,
                    _in_params=child_params,
                    _in_cmd_list=child_cmd_list,
                )
                if child_schema and not is_schema_obj and isinstance(child_val, (dict, bool)):
                    child_val = _ExactSchema(child_val)
                out[k] = child_val
        return _ExactSchema(out) if (is_schema_obj and not _in_schema) else out
    if isinstance(obj, list):
        # Drawing export view-stats / drawing.check view-records lists come from an unordered map; sort deterministically
        # BEFORE allocating any unseen view IDs so both previously-mapped views and standalone reversed lists match.
        if not _in_schema and not _in_schema_data and not _in_params and obj and all(
            isinstance(x, dict)
            and isinstance(x.get("view"), str)
            and _BASE36_ID_RE.match(x["view"])
            and ("stats" in x or "records" in x)
            for x in obj
        ):
            def _view_sort_key(item: dict[str, Any]) -> tuple[tuple[int, int], str]:
                vid = item["view"]
                known = (0, int(_id_map[vid])) if vid in _id_map else (1, 0)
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
            strip_volatile(
                x, prefixes, _id_map=_id_map, _guid_map=_guid_map,
                _in_schema=_in_schema, _in_schema_data=_in_schema_data, _in_params=_in_params,
                _in_cmd_list=_in_cmd_list,
            )
            for x in obj
        ]
    if isinstance(obj, str):
        return obj if (_in_schema or _in_schema_data) else mask_text(obj, prefixes)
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


def _unwrap_exact_schema(obj: Any) -> Any:
    if isinstance(obj, _ExactSchema):
        obj = obj.value
    if isinstance(obj, dict):
        return {k: _unwrap_exact_schema(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_unwrap_exact_schema(x) for x in obj]
    return obj


def _lookup_schema_pointer(root: dict[str, Any], ref: str) -> tuple[bool, Any]:
    """Resolve an internal RFC 6901 JSON Pointer (`#/...`) within a single JSON Schema root (never fetches externals)."""
    if not ref.startswith("#/"):
        return False, None
    cur: Any = root
    for raw_tok in ref[2:].split("/"):
        tok = _url_unquote(raw_tok).replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict):
            if tok not in cur:
                return False, None
            cur = cur[tok]
        elif isinstance(cur, list):
            if not tok.isdigit():
                return False, None
            idx = int(tok)
            if idx < 0 or idx >= len(cur):
                return False, None
            cur = cur[idx]
        else:
            return False, None
    return True, cur


_SCHEMA_LOWER_BOUND_KEYS = {"minimum", "exclusiveMinimum", "minItems", "minLength", "minProperties"}
_SCHEMA_UPPER_BOUND_KEYS = {"maximum", "exclusiveMaximum", "maxItems", "maxLength", "maxProperties"}


def _is_finite_schema_num(v: Any) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(float(v))
    except OverflowError:
        return True


_SCHEMA_PROP_SCOPE_KEYS = {
    "additionalProperties", "patternProperties", "unevaluatedProperties",
    "propertyNames", "minProperties", "maxProperties",
    "dependentRequired", "dependentSchemas", "dependencies",
}
_SCHEMA_META_ANNOTATION_KEYS = {"$schema", "$id", "$defs", "definitions", "title", "description", "$comment"}


def _schema_type_set(val: Any) -> set[str] | None:
    if isinstance(val, str) and val in _JSON_SCHEMA_TYPES:
        return {val}
    if (
        isinstance(val, list)
        and val
        and len(set(val)) == len(val)
        and all(isinstance(t, str) and t in _JSON_SCHEMA_TYPES for t in val)
    ):
        return set(val)
    return None


def _intersect_schema_types(a_val: Any, b_val: Any) -> tuple[bool, Any]:
    ta = _schema_type_set(a_val)
    tb = _schema_type_set(b_val)
    if ta is None or tb is None:
        return False, None
    inter: set[str] = set()
    for t in ("null", "boolean", "object", "array", "string"):
        if t in ta and t in tb:
            inter.add(t)
    if "number" in ta and "number" in tb:
        inter.add("number")
    elif ("integer" in ta and ("integer" in tb or "number" in tb)) or (
        "integer" in tb and "number" in ta
    ):
        inter.add("integer")
    if not inter:
        return False, None
    if len(inter) == 1:
        return True, next(iter(inter))
    return True, sorted(inter)


def _conjunct_schema_dicts(base: dict[str, Any], sibling: dict[str, Any]) -> dict[str, Any]:
    """Conjunctively merge modern JSON Schema `$ref` target and sibling keywords without altering keyword scope."""
    def _violates_prop_scope(scoped_side: dict[str, Any], other_side: dict[str, Any]) -> bool:
        if not (scoped_side.keys() & _SCHEMA_PROP_SCOPE_KEYS):
            return False
        other_non_meta = {k: v for k, v in other_side.items() if k not in _SCHEMA_META_ANNOTATION_KEYS}
        if not (other_non_meta.keys() & ({"properties", "required"} | _SCHEMA_PROP_SCOPE_KEYS)):
            return False
        # Conflicting or extra scoping keywords on the other side cannot be safely flattened.
        for sk_sc in other_non_meta.keys() & _SCHEMA_PROP_SCOPE_KEYS:
            if sk_sc not in scoped_side or scoped_side[sk_sc] != other_non_meta[sk_sc]:
                return True
        # Only properties/required restricted to names ALREADY declared in scoped_side.properties preserve scope!
        # (If scoped_side uses patternProperties/propertyNames/etc., or lacks a properties dict, be conservative.)
        if scoped_side.keys() & (_SCHEMA_PROP_SCOPE_KEYS - {"additionalProperties"}):
            return True
        declared = scoped_side.get("properties")
        if not isinstance(declared, dict):
            return True
        other_props = other_non_meta.get("properties")
        if other_props is not None:
            if not isinstance(other_props, dict) or not set(other_props.keys()).issubset(declared.keys()):
                return True
        other_req = other_non_meta.get("required")
        if other_req is not None:
            if not isinstance(other_req, list) or not all(isinstance(x, str) for x in other_req):
                return True
            if not set(other_req).issubset(declared.keys()):
                return True
        return False

    if _violates_prop_scope(base, sibling) or _violates_prop_scope(sibling, base):
        meta_out = {k: v for k, v in sibling.items() if k in ("$schema", "$id", "$defs", "definitions")}
        sib_rest = {k: v for k, v in sibling.items() if k not in ("$schema", "$id", "$defs", "definitions")}
        return {**meta_out, "allOf": [base, sib_rest]}

    merged = dict(base)
    unmerged: dict[str, Any] = {}
    for sk, sv in sibling.items():
        if sk not in merged:
            merged[sk] = sv
            continue
        bv = merged[sk]
        if sk == "type":
            ok_t, inter_t = _intersect_schema_types(bv, sv)
            if ok_t:
                merged["type"] = inter_t
            else:
                unmerged["type"] = sv
        elif sk == "enum" and isinstance(bv, list) and isinstance(sv, list):
            inter_e = [
                x for x in bv
                if any(_schema_exact_equal(x, y, in_literal_data=True, _normalized=True) for y in sv)
            ]
            if inter_e:
                merged["enum"] = inter_e
            else:
                unmerged["enum"] = sv
        elif sk == "allOf" and isinstance(bv, list) and isinstance(sv, list):
            merged["allOf"] = [*bv, *sv]
        elif (
            sk == "required"
            and isinstance(bv, list)
            and isinstance(sv, list)
            and all(isinstance(x, str) for x in bv)
            and all(isinstance(x, str) for x in sv)
        ):
            merged["required"] = sorted(set(bv) | set(sv))
        elif sk == "properties" and isinstance(bv, dict) and isinstance(sv, dict):
            comb = dict(bv)
            for pk, pv in sv.items():
                if pk not in comb:
                    comb[pk] = pv
                elif isinstance(comb[pk], dict) and isinstance(pv, dict):
                    comb[pk] = _conjunct_schema_dicts(comb[pk], pv)
                elif comb[pk] != pv:
                    unmerged.setdefault("properties", {})[pk] = pv
            merged["properties"] = comb
        elif sk in _SCHEMA_LOWER_BOUND_KEYS and _is_finite_schema_num(bv) and _is_finite_schema_num(sv):
            if sk in _SCHEMA_NONNEG_INT_KEYS and (float(bv) < 0.0 or float(sv) < 0.0 or not float(bv).is_integer() or not float(sv).is_integer()):
                unmerged[sk] = sv
            else:
                merged[sk] = bv if float(bv) >= float(sv) else sv
        elif sk in _SCHEMA_UPPER_BOUND_KEYS and _is_finite_schema_num(bv) and _is_finite_schema_num(sv):
            if sk in _SCHEMA_NONNEG_INT_KEYS and (float(bv) < 0.0 or float(sv) < 0.0 or not float(bv).is_integer() or not float(sv).is_integer()):
                unmerged[sk] = sv
            else:
                merged[sk] = bv if float(bv) <= float(sv) else sv
        elif _schema_exact_equal(bv, sv, key=sk, _normalized=True):
            continue
        else:
            unmerged[sk] = sv
    if unmerged:
        existing_all = merged.get("allOf")
        if isinstance(existing_all, list):
            merged["allOf"] = [*existing_all, unmerged]
        else:
            merged["allOf"] = [unmerged]
    return merged


def _resolve_local_schema_refs(root_obj: Any) -> Any:
    """Normalize resolvable local JSON Pointer `$ref`s within a schema root while guarding cycles and external refs."""
    root = _unwrap_exact_schema(root_obj)
    if not isinstance(root, dict):
        return root
    schema_uri = str(root.get("$schema", "")).lower()
    legacy_ignore_siblings = any(d in schema_uri for d in ("draft-04", "draft-06", "draft-07"))
    remaining_refs: set[str] = set()
    budget = [500]

    def _expand(
        node: Any,
        *,
        in_prop_map: bool = False,
        in_literal_data: bool = False,
        visiting: frozenset[str] = frozenset(),
    ) -> Any:
        if in_literal_data:
            return node
        if isinstance(node, list):
            return [_expand(x, in_literal_data=False, visiting=visiting) for x in node]
        if not isinstance(node, dict):
            return node
        if not in_prop_map and isinstance(node.get("$ref"), str):
            ref = node["$ref"]
            if ref.startswith("#/") and ref not in visiting and budget[0] > 0:
                found, target = _lookup_schema_pointer(root, ref)
                if found and isinstance(target, (dict, bool)):
                    budget[0] -= 1
                    exp_target = _expand(target, in_prop_map=False, in_literal_data=False, visiting=visiting | {ref})
                    if legacy_ignore_siblings or not isinstance(exp_target, dict):
                        return exp_target
                    siblings = {
                        k: _expand(
                            v,
                            in_prop_map=(k in ("properties", "patternProperties", "$defs", "definitions")),
                            in_literal_data=(k in _SCHEMA_LITERAL_DATA_KEYS),
                            visiting=visiting,
                        )
                        for k, v in node.items()
                        if k != "$ref"
                    }
                    if not siblings:
                        return exp_target
                    return _conjunct_schema_dicts(exp_target, siblings)
            remaining_refs.add(ref)
        out: dict[str, Any] = {}
        for k, v in node.items():
            if not in_prop_map and k == "required" and isinstance(v, list) and all(isinstance(x, str) for x in v) and len(set(v)) == len(v):
                out[k] = sorted(v)
                continue
            child_literal = (not in_prop_map) and (k in _SCHEMA_LITERAL_DATA_KEYS)
            child_prop_map = (not in_prop_map) and (k in ("properties", "patternProperties", "$defs", "definitions"))
            out[k] = _expand(v, in_prop_map=child_prop_map, in_literal_data=child_literal, visiting=visiting)
        return out

    expanded = _expand(root)
    if isinstance(expanded, dict):
        # Prune local $defs / definitions entries that were fully inlined (retain any still referenced by cycles/unresolved refs).
        for def_key in ("$defs", "definitions"):
            defs_map = expanded.get(def_key)
            if isinstance(defs_map, dict):
                kept: dict[str, Any] = {}
                prefix = f"#/{def_key}/"
                for dk, dv in defs_map.items():
                    esc = dk.replace("~", "~0").replace("/", "~1")
                    ptr = prefix + esc
                    if any(r == ptr or r.startswith(ptr + "/") for r in remaining_refs):
                        kept[dk] = dv
                if kept:
                    expanded[def_key] = kept
                else:
                    expanded.pop(def_key, None)

        # Normalize proven JSON Schema equivalences in schema positions (never mutating literal data or property maps).
        def _has_uneval(obj: Any) -> bool:
            if isinstance(obj, dict):
                if "unevaluatedProperties" in obj or "unevaluatedItems" in obj:
                    return True
                return any(_has_uneval(v) for v in obj.values())
            if isinstance(obj, list):
                return any(_has_uneval(v) for v in obj)
            return False

        has_uneval = _has_uneval(expanded)

        norm_budget = [25000]

        def _unresolved_comb_weight(d: dict[str, Any]) -> tuple[int, int]:
            n_combs = 0
            n_keys = 0
            for ck in ("allOf", "anyOf", "oneOf"):
                cv_c = d.get(ck)
                if isinstance(cv_c, list):
                    n_combs += len(cv_c)
                    for item_c in cv_c:
                        n_keys += len(item_c) if isinstance(item_c, dict) else 1
            return (n_combs, n_keys)

        def _norm_equiv(node: Any, *, in_prop_map: bool = False, in_literal_data: bool = False) -> Any:
            if in_literal_data or norm_budget[0] <= 0:
                return node
            norm_budget[0] -= 1
            if isinstance(node, list):
                return [_norm_equiv(x, in_literal_data=False) for x in node]
            if not isinstance(node, dict):
                return node
            out: dict[str, Any] = {}
            for k, v in node.items():
                child_literal = (not in_prop_map) and (k in _SCHEMA_LITERAL_DATA_KEYS)
                child_prop_map = (not in_prop_map) and (k in ("properties", "patternProperties", "$defs", "definitions"))
                out[k] = _norm_equiv(v, in_prop_map=child_prop_map, in_literal_data=child_literal)
            if in_prop_map:
                return out
            # 1) Singleton type array: {"type": ["number"]} <-> {"type": "number"}
            tv = out.get("type")
            if isinstance(tv, list) and len(tv) == 1 and isinstance(tv[0], str):
                out["type"] = tv[0]
            # 2) Unwrap sole singleton allOf / anyOf / oneOf subschema ONLY when it strictly reduces
            #    unresolved composition (guaranteeing monotone termination without ping-pong cycles).
            seen_states: set[str] = {json.dumps(out, sort_keys=True, default=repr)}
            for _step in range(32):
                if norm_budget[0] <= 0:
                    break
                changed = False
                before_w = _unresolved_comb_weight(out)
                for comb in ("allOf", "anyOf", "oneOf"):
                    cv = out.get(comb)
                    if isinstance(cv, list) and len(cv) == 1 and isinstance(cv[0], dict):
                        sub_d = cv[0]
                        rest = {k: v for k, v in out.items() if k != comb}
                        if not rest:
                            cand = sub_d
                        else:
                            cand = _conjunct_schema_dicts(rest, sub_d)
                        after_w = _unresolved_comb_weight(cand)
                        if not rest or after_w < before_w:
                            sig = json.dumps(cand, sort_keys=True, default=repr)
                            if sig not in seen_states:
                                seen_states.add(sig)
                                out = cand
                                norm_budget[0] -= 1
                                changed = True
                                break
                if not changed:
                    break
            # Re-normalize type after unwrap
            tv2 = out.get("type")
            if isinstance(tv2, list) and len(tv2) == 1 and isinstance(tv2[0], str):
                out["type"] = tv2[0]
            # 3) Drop proven no-op schema defaults
            if out.get("required") == []:
                out.pop("required", None)
            if not has_uneval and out.get("additionalProperties") is True:
                out.pop("additionalProperties", None)
            for zero_k in ("minProperties", "minItems", "minLength"):
                zv = out.get(zero_k)
                if not isinstance(zv, bool) and isinstance(zv, (int, float)) and zv == 0:
                    out.pop(zero_k, None)
            if out.get("uniqueItems") is False:
                out.pop("uniqueItems", None)
            return out

        expanded = _norm_equiv(expanded)
    return expanded


_SCHEMA_UNORDERED_LIST_KEYS = {"enum", "type", "anyOf", "allOf", "oneOf"}


def _schema_exact_equal(
    a: Any,
    b: Any,
    *,
    key: str = "",
    in_prop_map: bool = False,
    in_literal_data: bool = False,
    _normalized: bool = False,
) -> bool:
    """Compare JSON Schema structures with exact value equality and valid non-negative integer keyword checks."""
    if not _normalized:
        a = _resolve_local_schema_refs(a)
        b = _resolve_local_schema_refs(b)
    if isinstance(a, _ExactSchema):
        a = a.value
    if isinstance(b, _ExactSchema):
        b = b.value
    if not in_literal_data and not in_prop_map and key in _SCHEMA_NONNEG_INT_KEYS:
        if isinstance(a, bool) or isinstance(b, bool):
            return False
        if not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
            return False
        try:
            fa, fb = float(a), float(b)
        except OverflowError:
            return isinstance(a, int) and isinstance(b, int) and a >= 0 and b >= 0 and a == b
        if not (
            math.isfinite(fa)
            and math.isfinite(fb)
            and fa >= 0.0
            and fb >= 0.0
            and fa.is_integer()
            and fb.is_integer()
        ):
            return False
        return fa == fb
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        try:
            fa, fb = float(a), float(b)
        except OverflowError:
            return isinstance(a, int) and isinstance(b, int) and a == b
        if math.isnan(fa) or math.isnan(fb):
            return False
        return fa == fb
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        child_literal = in_literal_data or (not in_prop_map and key in _SCHEMA_LITERAL_DATA_KEYS)
        child_prop_map = (not child_literal) and (not in_prop_map) and (key in ("properties", "patternProperties", "$defs", "definitions"))
        return all(
            _schema_exact_equal(
                a[k], b[k],
                key=k,
                in_prop_map=child_prop_map,
                in_literal_data=child_literal or (not child_prop_map and k in ("default", "const", "examples")),
                _normalized=True,
            )
            for k in a
        )
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        child_literal = in_literal_data or (not in_prop_map and key in _SCHEMA_LITERAL_DATA_KEYS)
        if not in_literal_data and not in_prop_map and key in _SCHEMA_UNORDERED_LIST_KEYS:
            if not a:
                return True
            adj: list[list[int]] = []
            for x in a:
                matches = [
                    j for j, y in enumerate(b)
                    if _schema_exact_equal(x, y, in_literal_data=child_literal, _normalized=True)
                ]
                if not matches:
                    return False
                adj.append(matches)
            ok_m, _ = _bipartite_perfect_match(len(a), adj)
            return ok_m
        return all(_schema_exact_equal(x, y, in_literal_data=child_literal, _normalized=True) for x, y in zip(a, b, strict=True))
    return a == b


def _sym3x3_eigenvalues(ixx: float, ixy: float, ixz: float, iyy: float, iyz: float, izz: float) -> list[float]:
    """Compute sorted eigenvalues of a symmetric 3x3 inertia tensor via Jacobi rotations."""
    a = [[ixx, ixy, ixz], [ixy, iyy, iyz], [ixz, iyz, izz]]
    for _ in range(30):
        max_off = 0.0
        p, q = 0, 1
        for i, j in ((0, 1), (0, 2), (1, 2)):
            v = abs(a[i][j])
            if v > max_off:
                max_off = v
                p, q = i, j
        if max_off <= 1e-18:
            break
        apq = a[p][q]
        tau = (a[q][q] - a[p][p]) / (2.0 * apq)
        t = (1.0 / (tau + math.hypot(1.0, tau))) if tau >= 0.0 else (-1.0 / (-tau + math.hypot(1.0, tau)))
        c = 1.0 / math.hypot(1.0, t)
        s = t * c
        a[p][p] -= t * apq
        a[q][q] += t * apq
        a[p][q] = a[q][p] = 0.0
        r = 3 - p - q
        arp, arq = a[r][p], a[r][q]
        a[r][p] = a[p][r] = c * arp - s * arq
        a[r][q] = a[q][r] = s * arp + c * arq
    return sorted((a[0][0], a[1][1], a[2][2]))


def _urdf_inertia_close(ra: dict[str, Any], sb: dict[str, Any]) -> bool:
    """Compare URDF <inertia> tensors preserving positive principal moments while allowing small cross-term roundoff."""
    if ra.keys() != sb.keys():
        return False
    diag_keys = ("ixx", "iyy", "izz")
    off_pairs = (("ixy", "ixx", "iyy"), ("ixz", "ixx", "izz"), ("iyz", "iyy", "izz"))
    comp_keys = ("ixx", "ixy", "ixz", "iyy", "iyz", "izz")
    r_num: dict[str, float] = {}
    s_num: dict[str, float] = {}
    for k in comp_keys:
        if k in ra:
            rv, sv = ra[k], sb[k]
            if not (isinstance(rv, (int, float)) and not isinstance(rv, bool) and isinstance(sv, (int, float)) and not isinstance(sv, bool)):
                if rv != sv:
                    return False
                continue
            frv, fsv = float(rv), float(sv)
            if not math.isfinite(frv) or not math.isfinite(fsv):
                return False
            r_num[k] = frv
            s_num[k] = fsv
    # 1) Validate diagonal moments: strictly non-negative, zero-vs-nonzero preserved, per-axis relative tolerance.
    for dk in diag_keys:
        if dk in r_num:
            frv, fsv = r_num[dk], s_num[dk]
            if frv < 0.0 or fsv < 0.0:
                return False
            if (frv == 0.0) != (fsv == 0.0):
                return False
            tol_d = max(1e-12, 1e-3 * max(frv, fsv))
            if abs(frv - fsv) > tol_d:
                return False
    # 2) Validate off-diagonal products relative to geometric mean of their paired diagonals (allows roundoff without masking tiny axes).
    for ok_k, da_k, db_k in off_pairs:
        if ok_k in r_num:
            frv, fsv = r_num[ok_k], s_num[ok_k]
            pair_scale = math.sqrt(max(0.0, r_num.get(da_k, 0.0) * r_num.get(db_k, 0.0)))
            tol_o = max(1e-12, 1e-3 * max(pair_scale, abs(frv), abs(fsv)))
            if abs(frv - fsv) > tol_o:
                return False
    # 3) Validate 3x3 symmetric principal moments (eigenvalues): positive semi-definite and positive eigenvalues preserved.
    if all(k in r_num for k in diag_keys):
        r_eigs = _sym3x3_eigenvalues(
            r_num["ixx"], r_num.get("ixy", 0.0), r_num.get("ixz", 0.0),
            r_num["iyy"], r_num.get("iyz", 0.0), r_num["izz"],
        )
        s_eigs = _sym3x3_eigenvalues(
            s_num["ixx"], s_num.get("ixy", 0.0), s_num.get("ixz", 0.0),
            s_num["iyy"], s_num.get("iyz", 0.0), s_num["izz"],
        )
        tr_r = max(0.0, r_num["ixx"] + r_num["iyy"] + r_num["izz"])
        tr_s = max(0.0, s_num["ixx"] + s_num["iyy"] + s_num["izz"])
        neg_floor_r = -1e-12 * max(1.0, tr_r)
        neg_floor_s = -1e-12 * max(1.0, tr_s)
        if any(e < neg_floor_r for e in r_eigs) or any(e < neg_floor_s for e in s_eigs):
            return False
        noise_r = 1e-12 * max(1.0, tr_r)
        for er, es in zip(r_eigs, s_eigs, strict=True):
            if er > noise_r:
                if es <= 0.0 or abs(er - es) > max(1e-12, 1e-3 * max(er, es)):
                    return False
            else:
                if abs(er - es) > max(1e-12, 1e-9 * max(tr_r, tr_s)):
                    return False
    for k in ra:
        if k not in comp_keys and not _json_close(ra[k], sb[k], rel_tol=1e-3, abs_tol=1e-4):
            return False
    return True


def _urdf_scale_close(ra: Any, sb: Any) -> bool:
    if not (isinstance(ra, list) and isinstance(sb, list) and len(ra) == len(sb) == 3):
        return _json_close(ra, sb, rel_tol=1e-3, abs_tol=1e-4, strict_zero=True)
    for x, y in zip(ra, sb, strict=True):
        if isinstance(x, bool) or isinstance(y, bool) or not (isinstance(x, (int, float)) and isinstance(y, (int, float))):
            return False
        fx, fy = float(x), float(y)
        if not math.isfinite(fx) or not math.isfinite(fy):
            return False
        if (fx == 0.0) != (fy == 0.0):
            return False
        tol = max(1e-12, 1e-3 * max(abs(fx), abs(fy)))
        if abs(fx - fy) > tol:
            return False
    return True


def _urdf_limit_close(ra: dict[str, Any], sb: dict[str, Any]) -> bool:
    if ra.keys() != sb.keys():
        return False
    has_bounds = (
        "lower" in ra
        and "upper" in ra
        and isinstance(ra["lower"], (int, float))
        and not isinstance(ra["lower"], bool)
        and isinstance(ra["upper"], (int, float))
        and not isinstance(ra["upper"], bool)
        and isinstance(sb["lower"], (int, float))
        and not isinstance(sb["lower"], bool)
        and isinstance(sb["upper"], (int, float))
        and not isinstance(sb["upper"], bool)
    )
    if has_bounds:
        rl, ru = float(ra["lower"]), float(ra["upper"])
        sl, su = float(sb["lower"]), float(sb["upper"])
        if not (math.isfinite(rl) and math.isfinite(ru) and math.isfinite(sl) and math.isfinite(su)):
            return False
        tr = ru - rl
        ts = su - sl
        if (tr > 0.0) != (ts > 0.0) or (tr < 0.0) != (ts < 0.0) or (tr == 0.0) != (ts == 0.0):
            return False
        max_tr = max(abs(tr), abs(ts))
        lim_tol = min(1e-4, max(1e-12, 1e-3 * max_tr)) if max_tr > 0.0 else 1e-4
        if abs(rl - sl) > lim_tol or abs(ru - su) > lim_tol:
            return False
    for k in ra:
        if has_bounds and k in ("lower", "upper"):
            continue
        if not _json_close(ra[k], sb[k], rel_tol=1e-3, abs_tol=1e-4, strict_zero=True):
            return False
    return True


def _urdf_mass_close(ra: dict[str, Any], sb: dict[str, Any]) -> bool:
    if ra.keys() != sb.keys():
        return False
    for k in ra:
        rv, sv = ra[k], sb[k]
        if k == "value" and isinstance(rv, (int, float)) and not isinstance(rv, bool) and isinstance(sv, (int, float)) and not isinstance(sv, bool):
            frv, fsv = float(rv), float(sv)
            if not math.isfinite(frv) or not math.isfinite(fsv):
                return False
            if (frv == 0.0) != (fsv == 0.0):
                return False
            tol = max(1e-12, 1e-3 * max(abs(frv), abs(fsv)))
            if abs(frv - fsv) > tol:
                return False
        elif not _json_close(rv, sv, rel_tol=1e-3, abs_tol=1e-4, strict_zero=True):
            return False
    return True


def _urdf_rpy_to_rot(rpy: list[float]) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Convert URDF fixed-axis XYZ roll-pitch-yaw (Rz(y) * Ry(p) * Rx(r)) into a 3x3 rotation matrix."""
    cr, sr = math.cos(rpy[0]), math.sin(rpy[0])
    cp, sp = math.cos(rpy[1]), math.sin(rpy[1])
    cy, sy = math.cos(rpy[2]), math.sin(rpy[2])
    return (
        (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
        (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
        (-sp, cp * sr, cp * cr),
    )


def _urdf_rpy_close(ra: Any, sb: Any) -> bool:
    if not (isinstance(ra, list) and isinstance(sb, list) and len(ra) == len(sb) == 3):
        return _json_close(ra, sb, rel_tol=1e-3, abs_tol=1e-4)
    vals_a: list[float] = []
    vals_b: list[float] = []
    for x, y in zip(ra, sb, strict=True):
        if isinstance(x, bool) or isinstance(y, bool) or not (isinstance(x, (int, float)) and isinstance(y, (int, float))):
            return False
        fx, fy = float(x), float(y)
        if not math.isfinite(fx) or not math.isfinite(fy):
            return False
        vals_a.append(fx)
        vals_b.append(fy)
    ma = _urdf_rpy_to_rot(vals_a)
    mb = _urdf_rpy_to_rot(vals_b)
    # Geodesic angle on SO(3): arccos(clamp((trace(Ra^T Rb) - 1) / 2, -1, 1))
    tr = sum(ma[i][j] * mb[i][j] for i in range(3) for j in range(3))
    cos_ang = max(-1.0, min(1.0, 0.5 * (tr - 1.0)))
    return math.acos(cos_ang) <= 1e-3


def _urdf_dim_close(ra: Any, sb: Any) -> bool:
    """Compare URDF primitive dimensions (scalar or 3-vector) requiring finite positive values and relative tolerance."""
    r_list = ra if isinstance(ra, list) else [ra]
    s_list = sb if isinstance(sb, list) else [sb]
    if len(r_list) != len(s_list) or not r_list:
        return False
    for x, y in zip(r_list, s_list, strict=True):
        if isinstance(x, bool) or isinstance(y, bool) or not (isinstance(x, (int, float)) and isinstance(y, (int, float))):
            return False
        fx, fy = float(x), float(y)
        if not math.isfinite(fx) or not math.isfinite(fy) or fx <= 0.0 or fy <= 0.0:
            return False
        tol = max(1e-12, 1e-3 * max(abs(fx), abs(fy)))
        if abs(fx - fy) > tol:
            return False
    return True


def _urdf_dynamics_close(ra: dict[str, Any], sb: dict[str, Any]) -> bool:
    """Compare URDF <dynamics> attributes with non-negative finite validation and zero-preserving relative tolerance."""
    if ra.keys() != sb.keys():
        return False
    for k in ra:
        rv, sv = ra[k], sb[k]
        if k in ("damping", "friction"):
            if isinstance(rv, bool) or isinstance(sv, bool) or not (isinstance(rv, (int, float)) and isinstance(sv, (int, float))):
                return False
            frv, fsv = float(rv), float(sv)
            if not math.isfinite(frv) or not math.isfinite(fsv) or frv < 0.0 or fsv < 0.0:
                return False
            if (frv == 0.0) != (fsv == 0.0):
                return False
            tol = max(1e-12, 1e-3 * max(frv, fsv))
            if abs(frv - fsv) > tol:
                return False
        elif not _json_close(rv, sv, rel_tol=1e-3, abs_tol=1e-4):
            return False
    return True


_EXACT_INT_KEYS = {
    "faces", "edges", "vertices", "bodies", "shells", "loops", "coedges", "solids",
    "triangles", "quads", "polygons", "facets", "cells",
    "body_count", "face_count", "edge_count", "vertex_count", "shell_count", "solid_count",
    "triangle_count", "entity_count", "feature_count", "step_count", "page_count",
    "view_count", "sheet_count", "component_count", "instance_count", "joint_count", "link_count",
    "num_faces", "num_edges", "num_vertices", "num_bodies", "num_triangles",
    "count", "passed", "failed", "skipped", "errors", "warnings",
    "exit_code", "returncode", "code", "index", "id",
}


def _json_close(
    a: Any,
    b: Any,
    *,
    rel_tol: float = 1e-4,
    abs_tol: float = 1e-5,
    strict_zero: bool = False,
    _key: str = "",
) -> bool:
    if isinstance(a, _ExactSchema) or isinstance(b, _ExactSchema):
        # When the reference (or either side in an established schema field) is marked as a JSON Schema,
        # compare both operands under schema equivalence even if the other side used an alternate root
        # encoding (e.g. singleton type array or sole allOf wrapper) before normalization.
        va = a.value if isinstance(a, _ExactSchema) else a
        vb = b.value if isinstance(b, _ExactSchema) else b
        if not (isinstance(va, (dict, bool)) and isinstance(vb, (dict, bool))):
            return False
        if not (isinstance(a, _ExactSchema) and isinstance(b, _ExactSchema)):
            # Only coerce an unmarked dict/bool when it is in a schema position established by the reference (`a`).
            if not isinstance(a, _ExactSchema):
                return False
        return _schema_exact_equal(va, vb)
    if isinstance(a, _UrdfInertia) or isinstance(b, _UrdfInertia):
        if not (isinstance(a, _UrdfInertia) and isinstance(b, _UrdfInertia)):
            return False
        return _urdf_inertia_close(a.attrs, b.attrs)
    if isinstance(a, _UrdfScale) or isinstance(b, _UrdfScale):
        if not (isinstance(a, _UrdfScale) and isinstance(b, _UrdfScale)):
            return False
        return _urdf_scale_close(a.vals, b.vals)
    if isinstance(a, _UrdfLimit) or isinstance(b, _UrdfLimit):
        if not (isinstance(a, _UrdfLimit) and isinstance(b, _UrdfLimit)):
            return False
        return _urdf_limit_close(a.attrs, b.attrs)
    if isinstance(a, _UrdfDynamics) or isinstance(b, _UrdfDynamics):
        if not (isinstance(a, _UrdfDynamics) and isinstance(b, _UrdfDynamics)):
            return False
        return _urdf_dynamics_close(a.attrs, b.attrs)
    if isinstance(a, _UrdfMass) or isinstance(b, _UrdfMass):
        if not (isinstance(a, _UrdfMass) and isinstance(b, _UrdfMass)):
            return False
        return _urdf_mass_close(a.attrs, b.attrs)
    if isinstance(a, _UrdfRpy) or isinstance(b, _UrdfRpy):
        if not (isinstance(a, _UrdfRpy) and isinstance(b, _UrdfRpy)):
            return False
        return _urdf_rpy_close(a.vals, b.vals)
    if isinstance(a, _UrdfDim) or isinstance(b, _UrdfDim):
        if not (isinstance(a, _UrdfDim) and isinstance(b, _UrdfDim)):
            return False
        return _urdf_dim_close(a.vals, b.vals)
    if isinstance(a, _VolatileScalar) or isinstance(b, _VolatileScalar):
        return isinstance(a, _VolatileScalar) and isinstance(b, _VolatileScalar) and a.kind == b.kind and a.slot == b.slot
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
    if _key in _EXACT_INT_KEYS and (isinstance(a, int) or isinstance(b, int)):
        return isinstance(a, int) and isinstance(b, int) and a == b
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
        return all(_json_close(a[k], b[k], rel_tol=rel_tol, abs_tol=abs_tol, strict_zero=strict_zero, _key=k) for k in a)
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


def _jsonrpc_envelope_exact_match(r_raw: dict[str, Any], s_raw: Any) -> bool:
    """Enforce exact type & value equality on JSON-RPC 2.0 `id` and `error.code` (never tolerant float match)."""
    if not _is_jsonrpc_obj(s_raw):
        return False
    if ("id" in r_raw) != ("id" in s_raw):
        return False
    if "id" in r_raw and (type(r_raw["id"]) is not type(s_raw["id"]) or r_raw["id"] != s_raw["id"]):
        return False
    if ("error" in r_raw) != ("error" in s_raw):
        return False
    if "error" in r_raw and isinstance(r_raw["error"], dict) and isinstance(s_raw["error"], dict):
        re_obj, se_obj = r_raw["error"], s_raw["error"]
        if ("code" in re_obj) != ("code" in se_obj):
            return False
        if "code" in re_obj and (type(re_obj["code"]) is not type(se_obj["code"]) or re_obj["code"] != se_obj["code"]):
            return False
    return True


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
        if not _jsonrpc_envelope_exact_match(r_raw, s_raw):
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


def _ensure_private_cmp_root(cmp_root: Path) -> None:
    """Create or verify a root-owned comparison parent directory without adopting candidate-owned paths or symlinks."""
    if os.geteuid() != 0:
        cmp_root.mkdir(parents=True, exist_ok=True, mode=0o750)
        os.chmod(cmp_root, 0o750)
        return
    # Ensure non-sticky parents exist before atomically creating or verifying cmp_root.
    if not cmp_root.parent.exists():
        cmp_root.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    try:
        os.mkdir(cmp_root, 0o750)
    except FileExistsError:
        pass
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(cmp_root), flags)
    except OSError as exc:
        raise PermissionError(f"refused unsafe comparison root {cmp_root}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise PermissionError(f"refused non-directory comparison root {cmp_root}")
        if st.st_uid != 0:
            raise PermissionError(f"refused candidate-owned comparison root {cmp_root} (uid={st.st_uid})")
        os.fchown(fd, 0, COMPARE_UID)
        os.fchmod(fd, 0o750)
    finally:
        os.close(fd)


def _make_private_cmp_dir(cmp_root: Path, prefix: str) -> Path:
    """Create a comparison directory readable ONLY by root and COMPARE_UID (never concurrent worker UIDs)."""
    _ensure_private_cmp_root(cmp_root)
    td = Path(tempfile.mkdtemp(prefix=prefix, dir=cmp_root))
    if os.geteuid() == 0:
        flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(td), flags)
        try:
            st = os.fstat(fd)
            if st.st_uid != 0:
                raise PermissionError(f"refused non-root comparison subdir {td} (uid={st.st_uid})")
            os.fchown(fd, 0, COMPARE_UID)
            os.fchmod(fd, 0o750)
        finally:
            os.close(fd)
    else:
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
    check_annotations: bool = True,
    ignore_boxes: list[tuple[int, int, int, int]] | None = None,
    deadline: float | None = None,
) -> tuple[bool, str]:
    if deadline is not None and time.monotonic() >= deadline:
        return False, "grade_budget_exhausted"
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

        def _run_im(cmd: list[str], default_t: float, *, text: bool = True) -> subprocess.CompletedProcess | None:
            t = _bound_timeout(default_t, deadline)
            if t is None:
                return None
            try:
                return subprocess.run(cmd, capture_output=True, text=text, timeout=t, check=False, **who)
            except subprocess.TimeoutExpired:
                return None

        id_r = _run_im([*prefix, "identify", "-format", "%w %h", f"png:{r_copy}"], 30.0)
        id_s = _run_im([*prefix, "identify", "-format", "%w %h", f"png:{s_copy}"], 30.0)
        if id_r is None or id_s is None:
            return False, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else "identify timeout"
        if id_r.returncode != 0 or id_s.returncode != 0:
            return False, "identify failed"
        if id_r.stdout.strip() != id_s.stdout.strip():
            return False, f"dim mismatch: {id_r.stdout.strip()} vs {id_s.stdout.strip()}"
        w, h = (int(x) for x in id_r.stdout.strip().split())
        total_px = max(1, w * h)

        # Normalize BOTH images to explicit sRGB + Alpha (PNG32) before AE comparison so channel
        # differences (e.g., PNG24 opaque vs PNG32 transparent, or Grayscale vs RGB) are always compared symmetrically!
        norm_dir = td / "norm"
        norm_dir.mkdir(mode=0o700, exist_ok=True)
        if os.geteuid() == 0:
            os.chown(norm_dir, COMPARE_UID, COMPARE_UID)
        r_norm = norm_dir / "ref32.png"
        s_norm = norm_dir / "sub32.png"
        nr_p = _run_im([*prefix, "convert", f"png:{r_copy}", "-colorspace", "sRGB", "-alpha", "set", f"png32:{r_norm}"], 30.0)
        ns_p = _run_im([*prefix, "convert", f"png:{s_copy}", "-colorspace", "sRGB", "-alpha", "set", f"png32:{s_norm}"], 30.0)
        if nr_p is None or ns_p is None:
            return False, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else "png normalize timeout"
        if nr_p.returncode != 0 or ns_p.returncode != 0 or not r_norm.is_file() or not s_norm.is_file():
            return False, "png normalize failed"

        cmp_p = _run_im([*prefix, "compare", "-metric", "AE", "-fuzz", f"{fuzz_pct}%", f"png:{r_norm}", f"png:{s_norm}", "null:"], 60.0)
        if cmp_p is None:
            return False, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else "compare timeout"
        toks = (cmp_p.stderr or cmp_p.stdout).strip().split()
        try:
            ae = int(float(toks[0]))
        except (IndexError, ValueError):
            return False, f"compare parse error: {(cmp_p.stderr or cmp_p.stdout)[:120]}"
        ratio = ae / total_px
        if ratio > max_diff_ratio:
            return False, f"ae={ae}/{total_px} ({ratio:.4%})"

        # Guard sparse line-art drawings on light, dark, or transparent paper: reject blank pages, missing interior parts
        # inside a shared sheet border/title block, or missing views even when whole-page AE is small.
        if check_sparse_ink and ae > 0:
            if deadline is not None and time.monotonic() >= deadline:
                return False, "grade_budget_exhausted"
            # Sample 160x160 nearest-neighbor raw 8-bit RGBA pixels directly (25,600 distributed samples across
            # interior + edges, zero IM text-format ambiguity) to find the dominant paper/background color & alpha!
            rgba_p = _run_im([*prefix, "convert", f"png:{r_norm}", "-sample", "160x160!", "-depth", "8", "rgba:-"], 15.0, text=False)
            if rgba_p is None:
                return False, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else "png_bg_sample_timeout"
            raw_rgba = rgba_p.stdout or b""
            if rgba_p.returncode != 0 or len(raw_rgba) < 4 or (len(raw_rgba) % 4) != 0:
                return False, "png_bg_sample_failed"
            px_counts = Counter(
                (raw_rgba[i], raw_rgba[i + 1], raw_rgba[i + 2], raw_rgba[i + 3])
                for i in range(0, len(raw_rgba), 4)
            )
            (bg_r, bg_g, bg_b, bg_a), _cnt = px_counts.most_common(1)[0]
            transparent_bg = bg_a < 128
            bg_rgb = f"srgb({bg_r},{bg_g},{bg_b})"

            # Precompute binary foreground ink masks (white=1.0 foreground ink, black=0.0 background) once per image.
            # Using `-compose Difference` + `-separate -evaluate-sequence Max` against reference `bg_rgb` measures true
            # per-channel distance (including pure blue on black) without ever colliding with black or white strokes!
            masks_dir = td / "masks"
            masks_dir.mkdir(mode=0o700, exist_ok=True)
            if os.geteuid() == 0:
                os.chown(masks_dir, COMPARE_UID, COMPARE_UID)
            mask_r = masks_dir / "mask_r.png"
            mask_s = masks_dir / "mask_s.png"

            def _build_ink_masks(thresh_pct: float) -> bool:
                if transparent_bg:
                    tail = ["-alpha", "extract", "-threshold", f"{thresh_pct:g}%"]
                else:
                    tail = [
                        "-background", bg_rgb, "-alpha", "remove", "-alpha", "off",
                        "(", "+clone", "-fill", bg_rgb, "-colorize", "100%", ")",
                        "-compose", "Difference", "-composite",
                        "-separate", "-evaluate-sequence", "Max", "-threshold", f"{thresh_pct:g}%",
                    ]
                mr = _run_im([*prefix, "convert", f"png:{r_norm}", *tail, f"png:{mask_r}"], 30.0)
                ms = _run_im([*prefix, "convert", f"png:{s_norm}", *tail, f"png:{mask_s}"], 30.0)
                return mr is not None and ms is not None and mr.returncode == 0 and ms.returncode == 0 and mask_r.is_file() and mask_s.is_file()

            masks_ok = _build_ink_masks(8.0)
            if deadline is not None and time.monotonic() >= deadline:
                return False, "grade_budget_exhausted"
            if masks_ok:
                # If AE > 0 detected low-contrast sparse linework (e.g. #eeeeee at 6.7% contrast on white)
                # that fell below the 8% primary mask threshold, retry with a secondary threshold just above fuzz_pct.
                probe_ri = _run_im([*prefix, "convert", f"png:{mask_r}", "-format", "%[fx:mean]", "info:"], 15.0)
                try:
                    if probe_ri is not None and probe_ri.returncode == 0 and float(probe_ri.stdout.strip()) <= 0.0:
                        sec_thresh = max(2.5, fuzz_pct + 0.5)
                        if sec_thresh < 8.0:
                            masks_ok = _build_ink_masks(sec_thresh)
                except ValueError:
                    pass
            if masks_ok:
                ink_mean_expr = "%w %h %[fx:mean]"

                def _region_ink_check(crop_args: list[str], label: str) -> tuple[bool, str]:
                    ink_r = _run_im([*prefix, "convert", f"png:{mask_r}", *crop_args, "-format", ink_mean_expr, "info:"], 30.0)
                    ink_s = _run_im([*prefix, "convert", f"png:{mask_s}", *crop_args, "-format", ink_mean_expr, "info:"], 30.0)
                    if ink_r is None or ink_s is None:
                        return False, "grade_budget_exhausted"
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
                        rcmp = _run_im(
                            [
                                *prefix, "compare", "-metric", "AE", "-fuzz", f"{fuzz_pct}%",
                                "(", f"png:{r_copy}", *crop_args, ")",
                                "(", f"png:{s_copy}", *crop_args, ")",
                                "null:",
                            ],
                            30.0,
                        )
                        if rcmp is None:
                            return False, "grade_budget_exhausted"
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

                # On sparse drawings (0 < ref_ink <= 25%), verify that spatially corresponding foreground ink pixels
                # preserve color/alpha (catches uniform stroke recoloring such as black -> red on white paper).
                fg_chk = _run_im(
                    [
                        *prefix, "convert",
                        "(", f"png:{mask_r}", f"png:{mask_s}", "-compose", "Multiply", "-composite", ")",
                        "(", f"png:{r_norm}", f"png:{s_norm}", "-channel", "RGBA", "-compose", "Difference", "-composite",
                        "-separate", "-evaluate-sequence", "Max", "-threshold", "12%", ")",
                        "(", "-clone", "0", "-clone", "1", "-compose", "Multiply", "-composite", ")",
                        "-delete", "1",
                        "-format", "%[fx:mean]\n", "info:",
                    ],
                    30.0,
                )
                if fg_chk is None:
                    return False, "grade_budget_exhausted"
                if fg_chk.returncode == 0:
                    fg_lines = [ln.strip() for ln in fg_chk.stdout.splitlines() if ln.strip()]
                    if len(fg_lines) >= 2:
                        try:
                            both_mean = float(fg_lines[0])
                            bad_mean = float(fg_lines[1])
                            if 0.0 < both_mean <= 0.25 and (both_mean * total_px) >= 4.0:
                                bad_ratio = bad_mean / both_mean
                                if bad_ratio > 0.35:
                                    return False, f"sparse_fg_color_mismatch(overlap_ink={both_mean:.5f},color_diff_ratio={bad_ratio:.2%})"
                        except ValueError:
                            pass
                # Exclude outer 7% sheet border/frame so a shared frame cannot mask a missing interior part.
                if w >= 100 and h >= 100:
                    mx, my = max(1, int(w * 0.07)), max(1, int(h * 0.07))
                    iw, ih = max(1, w - 2 * mx), max(1, h - 2 * my)
                    crop_args = ["-crop", f"{iw}x{ih}+{mx}+{my}", "+repage"]
                    ok_int, why_int = _region_ink_check(crop_args, "interior")
                    if not ok_int:
                        return False, why_int

                    def _tile_dilated_mismatch(
                        src_a: Path,
                        src_b: Path,
                        tag: str,
                        cargs: list[str],
                        grid: str = "4x4@",
                        *,
                        dilate: str = "Disk:2",
                        min_ink_px: float = 40.0,
                        max_unmatched: float = 0.40,
                    ) -> tuple[bool, str]:
                        p_un = _run_im(
                            [
                                *prefix, "convert",
                                "(", f"png:{src_a}", *cargs, ")",
                                "(", f"png:{src_b}", *cargs, "-morphology", "Dilate", dilate, ")",
                                "-compose", "MinusSrc", "-composite",
                                "-crop", grid, "+repage",
                                "-format", "%w %h %[fx:mean]\n", "info:",
                            ],
                            30.0,
                        )
                        p_ink = _run_im(
                            [
                                *prefix, "convert", f"png:{src_a}", *cargs,
                                "-crop", grid, "+repage",
                                "-format", "%w %h %[fx:mean]\n", "info:",
                            ],
                            30.0,
                        )
                        if p_un is None or p_ink is None:
                            return False, "grade_budget_exhausted"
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
                            if 0.0 < ink <= 0.25 and ink_px >= min_ink_px and (um / ink) > max_unmatched:
                                return False, f"sparse_tile_overlap_mismatch({tag},tile={ti},ink_px={ink_px:.0f},unmatched={um / ink:.2%})"
                        return True, "ok"

                    for cargs_t, grid_t, tag_pfx in (
                        (crop_args, "4x4@", "int"),
                        ([], "8x8@", "full"),
                    ):
                        ok_fwd, why_fwd = _tile_dilated_mismatch(mask_r, mask_s, f"{tag_pfx}_ref_unmatched", cargs_t, grid_t)
                        if not ok_fwd:
                            return False, why_fwd
                        ok_rev, why_rev = _tile_dilated_mismatch(mask_s, mask_r, f"{tag_pfx}_sub_extra", cargs_t, grid_t)
                        if not ok_rev:
                            return False, why_rev

                    # For crisp 2D drawing/sheet PNGs (strict max_diff_ratio <= 0.02, sparse ink), run a fast
                    # scale-sensitive shift-aligned per-label and aggregate annotation check on the binary ink
                    # masks so altered, zeroed, swapped, or missing labels/digits (e.g. "MM"->"IN", "20"->"80"
                    # at 9pt or 14pt, "20,30,25,50"->"00,00,00,00") fail while shifted or independently-rendered
                    # correct labels (alternate sans/mono/bold fonts, +/-1..2px shifts) pass.
                    if check_annotations and max_diff_ratio <= 0.02 and w >= 200 and h >= 200 and ae > 0:
                        from collections import deque

                        def _read_p5_pgm(path: Path) -> tuple[int, int, bytes] | None:
                            try:
                                raw = path.read_bytes()
                            except OSError:
                                return None
                            idx_p = 0
                            n_raw = len(raw)
                            toks_p: list[str] = []
                            while len(toks_p) < 4:
                                while idx_p < n_raw and raw[idx_p : idx_p + 1] in b" \t\r\n":
                                    idx_p += 1
                                if idx_p >= n_raw:
                                    return None
                                if raw[idx_p : idx_p + 1] == b"#":
                                    nl = raw.find(b"\n", idx_p)
                                    if nl < 0:
                                        return None
                                    idx_p = nl + 1
                                    continue
                                j_p = idx_p
                                while j_p < n_raw and raw[j_p : j_p + 1] not in b" \t\r\n":
                                    j_p += 1
                                toks_p.append(raw[idx_p:j_p].decode("ascii", errors="ignore"))
                                idx_p = j_p
                            if toks_p[0] != "P5":
                                return None
                            pw, ph = int(toks_p[1]), int(toks_p[2])
                            if idx_p < n_raw and raw[idx_p : idx_p + 1] in b" \t\r\n":
                                idx_p += 1
                            pix = raw[idx_p : idx_p + pw * ph]
                            if len(pix) != pw * ph:
                                return None
                            return pw, ph, pix

                        pgm_r = mask_r.parent / "annot_r.pgm"
                        pgm_s = mask_r.parent / "annot_s.pgm"
                        p_gr = _run_im([*prefix, "convert", f"png:{mask_r}", "-depth", "8", f"pgm:{pgm_r}"], 20.0)
                        p_gs = _run_im([*prefix, "convert", f"png:{mask_s}", "-depth", "8", f"pgm:{pgm_s}"], 20.0)
                        if p_gr is None or p_gs is None:
                            return False, "grade_budget_exhausted"
                        if p_gr.returncode == 0 and p_gs.returncode == 0:
                            parsed_r = _read_p5_pgm(pgm_r)
                            parsed_s = _read_p5_pgm(pgm_s)
                            if parsed_r is not None and parsed_s is not None and parsed_r[:2] == parsed_s[:2]:
                                pw, ph, rb = parsed_r
                                _, _, sb = parsed_s
                                cell_sz = 8
                                diff_cells: dict[tuple[int, int], list[tuple[int, int]]] = {}
                                for idx_px, (ra_b, sa_b) in enumerate(zip(rb, sb)):
                                    if (ra_b > 127) != (sa_b > 127):
                                        px_x = idx_px % pw
                                        px_y = idx_px // pw
                                        diff_cells.setdefault((px_x // cell_sz, px_y // cell_sz), []).append((px_x, px_y))
                                seen_cells: set[tuple[int, int]] = set()
                                raw_clusters: list[tuple[int, int, int, int, int]] = []
                                for cell_k in diff_cells:
                                    if cell_k in seen_cells:
                                        continue
                                    q_c = deque([cell_k])
                                    seen_cells.add(cell_k)
                                    min_x, min_y = pw, ph
                                    max_x, max_y = 0, 0
                                    n_d = 0
                                    while q_c:
                                        ccx, ccy = q_c.popleft()
                                        for px_x, px_y in diff_cells[(ccx, ccy)]:
                                            if px_x < min_x:
                                                min_x = px_x
                                            if px_x > max_x:
                                                max_x = px_x
                                            if px_y < min_y:
                                                min_y = px_y
                                            if px_y > max_y:
                                                max_y = px_y
                                            n_d += 1
                                        for dcx in (-1, 0, 1):
                                            for dcy in (-1, 0, 1):
                                                nc = (ccx + dcx, ccy + dcy)
                                                if nc in diff_cells and nc not in seen_cells:
                                                    seen_cells.add(nc)
                                                    q_c.append(nc)
                                    raw_clusters.append((min_x, min_y, max_x, max_y, n_d))
                                raw_clusters.sort(key=lambda c: c[4], reverse=True)
                                tot_um1 = 0
                                tot_ink = 0
                                n_checked_clusters = 0
                                topo_mismatch_clusters = 0
                                hole_geom_mismatch_clusters = 0

                                def _enclosed_holes(
                                    ink_s: set[tuple[int, int]],
                                    hb_x0: int,
                                    hb_y0: int,
                                    hb_x1: int,
                                    hb_y1: int,
                                ) -> list[tuple[int, float, float, float]]:
                                    if not ink_s:
                                        return []
                                    # Label 8-connected ink components so each hole's vertical position and height
                                    # are measured relative to its enclosing glyph's own ink bounds (never padded box).
                                    comp_id: dict[tuple[int, int], int] = {}
                                    comp_bounds: dict[int, tuple[int, int, int, int]] = {}
                                    cid_n = 0
                                    for pt_i in ink_s:
                                        if pt_i in comp_id:
                                            continue
                                        cid_n += 1
                                        iq: deque[tuple[int, int]] = deque([pt_i])
                                        comp_id[pt_i] = cid_n
                                        gx0 = gx1 = pt_i[0]
                                        gy0 = gy1 = pt_i[1]
                                        while iq:
                                            ix, iy = iq.popleft()
                                            if ix < gx0:
                                                gx0 = ix
                                            if ix > gx1:
                                                gx1 = ix
                                            if iy < gy0:
                                                gy0 = iy
                                            if iy > gy1:
                                                gy1 = iy
                                            for ddx in (-1, 0, 1):
                                                for ddy in (-1, 0, 1):
                                                    npt = (ix + ddx, iy + ddy)
                                                    if npt in ink_s and npt not in comp_id:
                                                        comp_id[npt] = cid_n
                                                        iq.append(npt)
                                        comp_bounds[cid_n] = (gx0, gy0, gx1, gy1)
                                    ink_x0 = min(x for x, _ in ink_s)
                                    ink_x1 = max(x for x, _ in ink_s)
                                    ink_y0 = min(y for _, y in ink_s)
                                    ink_y1 = max(y for _, y in ink_s)
                                    ox0, oy0, ox1, oy1 = hb_x0 - 1, hb_y0 - 1, hb_x1 + 1, hb_y1 + 1
                                    vis: set[tuple[int, int]] = set()
                                    bq: deque[tuple[int, int]] = deque()
                                    for xx in range(ox0, ox1 + 1):
                                        for yy in (oy0, oy1):
                                            if (xx, yy) not in ink_s and (xx, yy) not in vis:
                                                vis.add((xx, yy))
                                                bq.append((xx, yy))
                                    for yy in range(oy0, oy1 + 1):
                                        for xx in (ox0, ox1):
                                            if (xx, yy) not in ink_s and (xx, yy) not in vis:
                                                vis.add((xx, yy))
                                                bq.append((xx, yy))
                                    while bq:
                                        cx, cy = bq.popleft()
                                        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                                            if ox0 <= nx <= ox1 and oy0 <= ny <= oy1 and (nx, ny) not in ink_s and (nx, ny) not in vis:
                                                vis.add((nx, ny))
                                                bq.append((nx, ny))
                                    holes_out: list[tuple[int, float, float, float]] = []
                                    span_x = max(1, ink_x1 - ink_x0)
                                    for yy in range(hb_y0, hb_y1 + 1):
                                        for xx in range(hb_x0, hb_x1 + 1):
                                            if (xx, yy) not in ink_s and (xx, yy) not in vis:
                                                hq: deque[tuple[int, int]] = deque([(xx, yy)])
                                                vis.add((xx, yy))
                                                cnt_h = 0
                                                sum_x = 0
                                                sum_y = 0
                                                hy0 = hy1 = yy
                                                owner_counts: dict[int, int] = {}
                                                while hq:
                                                    cx, cy = hq.popleft()
                                                    cnt_h += 1
                                                    sum_x += cx
                                                    sum_y += cy
                                                    if cy < hy0:
                                                        hy0 = cy
                                                    if cy > hy1:
                                                        hy1 = cy
                                                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                                                        if (nx, ny) in ink_s:
                                                            oc = comp_id[(nx, ny)]
                                                            owner_counts[oc] = owner_counts.get(oc, 0) + 1
                                                        elif hb_x0 <= nx <= hb_x1 and hb_y0 <= ny <= hb_y1 and (nx, ny) not in vis:
                                                            vis.add((nx, ny))
                                                            hq.append((nx, ny))
                                                if cnt_h >= 2:
                                                    if owner_counts:
                                                        top_oc = max(owner_counts, key=owner_counts.__getitem__)
                                                        gx0, gy0, gx1, gy1 = comp_bounds[top_oc]
                                                        # Skip pockets formed against clipped drawing lines crossing the padded crop border.
                                                        if (gy0 <= hb_y0 and gy1 >= hb_y1) or (gx0 <= hb_x0 and gx1 >= hb_x1):
                                                            continue
                                                    else:
                                                        gy0, gy1 = ink_y0, ink_y1
                                                    g_span = max(1, gy1 - gy0)
                                                    cx_rel = (sum_x / cnt_h - ink_x0) / span_x
                                                    cy_rel = (sum_y / cnt_h - gy0) / g_span
                                                    h_rel = (hy1 - hy0 + 1) / (g_span + 1)
                                                    holes_out.append((cnt_h, cx_rel, cy_rel, h_rel))
                                    holes_out.sort(key=lambda t: (round(t[1] * 8.0), t[2]))
                                    return holes_out

                                for min_x, min_y, max_x, max_y, _nd in raw_clusters[:24]:
                                    if ignore_boxes and any(
                                        min_x >= ix0 and min_y >= iy0 and (max_x + 1) <= ix1 and (max_y + 1) <= iy1
                                        for ix0, iy0, ix1, iy1 in ignore_boxes
                                    ):
                                        continue
                                    bx0, by0 = max(0, min_x - 4), max(0, min_y - 4)
                                    bx1, by1 = min(pw - 1, max_x + 4), min(ph - 1, max_y + 4)
                                    r_set: set[tuple[int, int]] = set()
                                    s_set: set[tuple[int, int]] = set()
                                    for yy in range(by0, by1 + 1):
                                        row_o = yy * pw
                                        for xx in range(bx0, bx1 + 1):
                                            if rb[row_o + xx] > 127:
                                                r_set.add((xx, yy))
                                            if sb[row_o + xx] > 127:
                                                s_set.add((xx, yy))
                                    r_len, s_len = len(r_set), len(s_set)
                                    max_ink_c = max(r_len, s_len)
                                    if max_ink_c < 12:
                                        continue
                                    box_desc = f"{bx1 - bx0 + 1}x{by1 - by0 + 1}+{bx0}+{by0}"
                                    # Missing or completely spurious label/annotation cluster
                                    if min(r_len, s_len) == 0:
                                        return False, (
                                            f"localized_annotation_missing(box={box_desc},"
                                            f"ref_ink={r_len},sub_ink={s_len})"
                                        )
                                    if max_ink_c <= 4000:
                                        # Align cluster by clamped ink centroid +/-2px and score 4-connected
                                        # unmatched pixels + exact overlap (Dice) without diagonal dilation.
                                        cdx = max(-3, min(3, round(
                                            (sum(x for x, _ in s_set) / s_len) - (sum(x for x, _ in r_set) / r_len)
                                        )))
                                        cdy = max(-2, min(2, round(
                                            (sum(y for _, y in s_set) / s_len) - (sum(y for _, y in r_set) / r_len)
                                        )))
                                        best_m: tuple[tuple[int, int], int, int, float, int, int] | None = None
                                        for dx_c in range(max(-4, cdx - 2), min(4, cdx + 2) + 1):
                                            for dy_c in range(max(-3, cdy - 2), min(3, cdy + 2) + 1):
                                                inter_c = sum(1 for (x, y) in r_set if (x + dx_c, y + dy_c) in s_set)
                                                r_hit1 = sum(
                                                    1 for (x, y) in r_set
                                                    if (x + dx_c, y + dy_c) in s_set
                                                    or (x + dx_c + 1, y + dy_c) in s_set
                                                    or (x + dx_c - 1, y + dy_c) in s_set
                                                    or (x + dx_c, y + dy_c + 1) in s_set
                                                    or (x + dx_c, y + dy_c - 1) in s_set
                                                )
                                                s_hit1 = sum(
                                                    1 for (x, y) in s_set
                                                    if (x - dx_c, y - dy_c) in r_set
                                                    or (x - dx_c + 1, y - dy_c) in r_set
                                                    or (x - dx_c - 1, y - dy_c) in r_set
                                                    or (x - dx_c, y - dy_c + 1) in r_set
                                                    or (x - dx_c, y - dy_c - 1) in r_set
                                                )
                                                r_um1 = r_len - r_hit1
                                                s_um1 = s_len - s_hit1
                                                dice0 = (2.0 * inter_c) / max(1, r_len + s_len)
                                                um_ex = (r_len - inter_c) + (s_len - inter_c)
                                                sc_c = (r_um1 + s_um1, um_ex)
                                                if best_m is None or sc_c < best_m[0]:
                                                    best_m = (sc_c, dx_c, dy_c, dice0, r_um1, s_um1)
                                        assert best_m is not None
                                        _, _dx_b, _dy_b, dice0_b, rum1_b, sum1_b = best_m
                                        r_rat = rum1_b / max(1.0, float(r_len))
                                        s_rat = sum1_b / max(1.0, float(s_len))
                                        worst_rat = max(r_rat, s_rat)
                                        n_checked_clusters += 1
                                        tot_um1 += rum1_b + sum1_b
                                        tot_ink += max_ink_c
                                        rat_thresh = 0.08 if max_ink_c <= 100 else 0.115
                                        if max(rum1_b, sum1_b) >= 6 and worst_rat >= rat_thresh:
                                            return False, (
                                                f"localized_annotation_mismatch(box={box_desc},"
                                                f"ref_ink={r_len},sub_ink={s_len},"
                                                f"ref_unmatched={r_rat:.2%},sub_unmatched={s_rat:.2%},dice0={dice0_b:.2f})"
                                            )
                                        if 20 <= max_ink_c <= 80 and dice0_b < 0.68 and (rum1_b + sum1_b) >= 2 and worst_rat >= 0.04:
                                            return False, (
                                                f"localized_glyph_mismatch(box={box_desc},"
                                                f"ref_ink={r_len},sub_ink={s_len},dice0={dice0_b:.2f},um1={rum1_b}/{sum1_b})"
                                            )
                                        # Font-invariant interior-hole topology check (catches 8<->0, 20.8->20.0,
                                        # 20->28, 20->23, 20->26/29 while remaining invariant across independent fonts/shifts).
                                        box_area = (bx1 - bx0 + 1) * (by1 - by0 + 1)
                                        if max_ink_c >= 20 and box_area <= 16000 and dice0_b < 0.97:
                                            r_holes = _enclosed_holes(r_set, bx0, by0, bx1, by1)
                                            s_holes = _enclosed_holes(s_set, bx0, by0, bx1, by1)
                                            if len(r_holes) != len(s_holes):
                                                topo_mismatch_clusters += 1
                                                max_h_area = max((a for a, _, _, _ in r_holes + s_holes), default=0)
                                                if max_h_area >= 4 and abs(len(r_holes) - len(s_holes)) >= 1 and (
                                                    topo_mismatch_clusters >= 2 or max_h_area >= 6
                                                ):
                                                    return False, (
                                                        f"localized_topology_mismatch(box={box_desc},"
                                                        f"ref_holes={len(r_holes)},sub_holes={len(s_holes)},dice0={dice0_b:.2f})"
                                                    )
                                            elif len(r_holes) >= 1 and dice0_b < 0.96:
                                                max_cy_diff = max(abs(rh[2] - sh[2]) for rh, sh in zip(r_holes, s_holes))
                                                max_hr_diff = max(abs(rh[3] - sh[3]) for rh, sh in zip(r_holes, s_holes))
                                                if max_cy_diff >= 0.12 or max_hr_diff >= 0.25:
                                                    hole_geom_mismatch_clusters += 1
                                                    if max_cy_diff >= 0.16 or max_hr_diff >= 0.28 or hole_geom_mismatch_clusters >= 2:
                                                        return False, (
                                                            f"localized_hole_geometry_mismatch(box={box_desc},"
                                                            f"cy_diff={max_cy_diff:.2f},hr_diff={max_hr_diff:.2f},dice0={dice0_b:.2f})"
                                                        )
                                    else:
                                        # Huge cluster: direct 4-connected unmatched check at (0,0) in O(N)
                                        r_hit1 = sum(
                                            1 for (x, y) in r_set
                                            if (x, y) in s_set or (x + 1, y) in s_set or (x - 1, y) in s_set
                                            or (x, y + 1) in s_set or (x, y - 1) in s_set
                                        )
                                        s_hit1 = sum(
                                            1 for (x, y) in s_set
                                            if (x, y) in r_set or (x + 1, y) in r_set or (x - 1, y) in r_set
                                            or (x, y + 1) in r_set or (x, y - 1) in r_set
                                        )
                                        r_rat = (r_len - r_hit1) / max(1.0, float(r_len))
                                        s_rat = (s_len - s_hit1) / max(1.0, float(s_len))
                                        if max(r_len - r_hit1, s_len - s_hit1) >= 12 and max(r_rat, s_rat) >= 0.10:
                                            return False, (
                                                f"localized_annotation_mismatch(box={box_desc},"
                                                f"ref_ink={r_len},sub_ink={s_len},"
                                                f"ref_unmatched={r_rat:.2%},sub_unmatched={s_rat:.2%})"
                                            )
                                if topo_mismatch_clusters >= 2:
                                    return False, f"systematic_topology_mismatch(clusters={topo_mismatch_clusters})"
                                if hole_geom_mismatch_clusters >= 2:
                                    return False, f"systematic_hole_geometry_mismatch(clusters={hole_geom_mismatch_clusters})"
                                if n_checked_clusters >= 2 and tot_um1 >= 12 and (tot_um1 / max(1, tot_ink)) >= 0.06:
                                    return False, (
                                        f"systematic_annotation_mismatch(clusters={n_checked_clusters},"
                                        f"tot_um1={tot_um1},tot_ink={tot_ink},ratio={tot_um1 / max(1, tot_ink):.2%})"
                                    )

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
    def _split_lf_lines(text: str) -> tuple[list[str] | None, bool, bool]:
        """Split strictly on LF (allowing CRLF, rejecting bare CR inside lines); report any blank records."""
        body = text[:-1] if text.endswith("\n") else text
        out: list[str] = []
        has_blank = False
        for raw in body.split("\n"):
            if raw.endswith("\r"):
                raw = raw[:-1]
            if "\r" in raw:
                return None, False, False
            s = raw.strip(" \t")
            if s:
                out.append(s)
            else:
                has_blank = True
        return out, True, has_blank

    r_lines, r_lf_ok, r_has_blank = _split_lf_lines(ref_text)
    if not r_lf_ok or not r_lines:
        return False, False
    try:
        r_raw = [_loads_strict(ln) for ln in r_lines]
    except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
        return False, False
    if not all(isinstance(x, (dict, list)) for x in r_raw):
        return False, False
    ref_is_rpc = all(_is_jsonrpc_obj(x) for x in r_raw)
    if ref_is_rpc and ref_text.endswith("\n") and not sub_text.endswith("\n"):
        return True, False
    s_lines, s_lf_ok, s_has_blank = _split_lf_lines(sub_text)
    if not s_lf_ok or not s_lines:
        return True, False
    if ref_is_rpc and not r_has_blank and s_has_blank:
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
        if ref_is_rpc:
            # Correlate pipelined JSON-RPC 2.0 responses by exact typed request ID while keeping notifications strictly ordered.
            def _rpc_is_response(obj: Any) -> bool:
                return (
                    isinstance(obj, dict)
                    and "id" in obj
                    and "method" not in obj
                    and (("result" in obj) ^ ("error" in obj))
                )

            def _rpc_id_key(rid: Any) -> tuple[str, Any] | None:
                if rid is None or isinstance(rid, (str, int)) and not isinstance(rid, bool):
                    return (type(rid).__name__, rid)
                return None

            r_resps = [x for x in r_raw if _rpc_is_response(x)]
            s_resps = [x for x in s_raw if _rpc_is_response(x)]
            r_notifs = [x for x in r_raw if not _rpc_is_response(x)]
            s_notifs = [x for x in s_raw if not _rpc_is_response(x)]
            if len(r_resps) != len(s_resps) or len(r_notifs) != len(s_notifs):
                return True, False
            # Correlate responses by unique typed ID; if IDs repeat or are unhashable, fall back to strict positional order.
            r_keys = [_rpc_id_key(x.get("id")) for x in r_resps]
            s_keys = [_rpc_id_key(x.get("id")) for x in s_resps]
            if all(k is not None for k in r_keys) and len(set(r_keys)) == len(r_keys):
                if not all(k is not None for k in s_keys) or len(set(s_keys)) != len(s_keys):
                    return True, False
                s_by_id = {k: obj for k, obj in zip(s_keys, s_resps, strict=True)}
                pairs_rpc: list[tuple[Any, Any]] = []
                for k, ra_obj in zip(r_keys, r_resps, strict=True):
                    if k not in s_by_id:
                        return True, False
                    pairs_rpc.append((ra_obj, s_by_id[k]))
                pairs_rpc.extend(zip(r_notifs, s_notifs, strict=True))
            else:
                pairs_rpc = list(zip(r_raw, s_raw, strict=True))
            for ra_orig, sb_orig in pairs_rpc:
                if not _jsonrpc_envelope_exact_match(ra_orig, sb_orig):
                    return True, False
                ra = strip_volatile(ra_orig, ref_prefixes, _id_map=ref_id_map, _guid_map=ref_guid_map)
                sb = strip_volatile(sb_orig, sub_prefixes, _id_map=sub_id_map, _guid_map=sub_guid_map)
                if not _json_close(ra, sb, rel_tol=rel_tol, abs_tol=abs_tol):
                    return True, False
        else:
            for ra_orig, sb_orig in zip(r_raw, s_raw, strict=True):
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


def compare_pdf(
    ref_pdf: Path,
    sub_pdf: Path,
    *,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
    deadline: float | None = None,
) -> tuple[bool, str]:
    """Validate PDF containers, rasterize ALL pages under UID 10002, and compare."""
    if deadline is not None and time.monotonic() >= deadline:
        return False, "grade_budget_exhausted"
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
            t = _bound_timeout(60.0, deadline)
            if t is None:
                return False, "grade_budget_exhausted"
            try:
                res = subprocess.run(
                    [*prefix, "pdftoppm", "-png", "-r", "120", str(p), str(out_dir / tag)],
                    capture_output=True, text=True, timeout=t, check=False, **who,
                )
            except subprocess.TimeoutExpired:
                return False, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else f"pdftoppm {tag} timeout"
            if res.returncode != 0:
                return False, f"pdftoppm {tag} failed: {res.stderr.strip()[:120]}"

        r_pages = sorted(out_dir.glob("r-*.png"))
        s_pages = sorted(out_dir.glob("s-*.png"))
        if not r_pages:
            return False, "pdftoppm produced zero ref pages"
        if len(r_pages) != len(s_pages):
            return False, f"pdf page count mismatch: {len(r_pages)} vs {len(s_pages)}"

        # Extract PDF text layers (word text + normalized bounding boxes) under UID 10002 when pdftotext is available.
        _pdf_volatile_word_re = re.compile(
            r"^(?:\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?|"
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|"
            r"(?=[0-9a-fA-F]*[a-fA-F])(?=[0-9a-fA-F]*[0-9])[0-9a-fA-F]{10,32})$"
        )

        def _extract_pdf_words(pdf_p: Path) -> list[tuple[float, float, list[tuple[str, float, float, float, float]], list[tuple[float, float, float, float]]]] | None:
            t_txt = _bound_timeout(30.0, deadline)
            if t_txt is None:
                return None
            try:
                rt = subprocess.run(
                    [*prefix, "pdftotext", "-bbox-layout", str(pdf_p), "-"],
                    capture_output=True, text=True, timeout=t_txt, check=False, **who,
                )
            except (OSError, subprocess.TimeoutExpired):
                return None
            if rt.returncode != 0 or not rt.stdout.strip():
                return None
            try:
                root = ET.fromstring(rt.stdout)
            except ET.ParseError:
                return None
            pages_out: list[tuple[float, float, list[tuple[str, float, float, float, float]], list[tuple[float, float, float, float]]]] = []
            for el in root.iter():
                if el.tag.endswith("page"):
                    pw = float(el.attrib.get("width", "1.0")) or 1.0
                    ph = float(el.attrib.get("height", "1.0")) or 1.0
                    wlist: list[tuple[str, float, float, float, float]] = []
                    vboxes: list[tuple[float, float, float, float]] = []
                    prev_w = ""
                    for wel in el.iter():
                        if wel.tag.endswith("word"):
                            wtxt = " ".join((wel.text or "").split())
                            if not wtxt:
                                continue
                            x0 = float(wel.attrib.get("xMin", "0.0"))
                            y0 = float(wel.attrib.get("yMin", "0.0"))
                            x1 = float(wel.attrib.get("xMax", "0.0"))
                            y1 = float(wel.attrib.get("yMax", "0.0"))
                            is_vol = bool(_pdf_volatile_word_re.match(wtxt)) or (
                                prev_w.upper() == "ID" and bool(re.fullmatch(r"[0-9a-fA-F]{8,32}", wtxt))
                            )
                            prev_w = wtxt
                            if is_vol:
                                vboxes.append((x0, y0, x1, y1))
                                continue
                            wlist.append((wtxt, x0, y0, x1, y1))
                    # Extend each volatile token box rightward along its same text baseline (because a random hex ID
                    # in a proportional font shifts trailing footer words on the same line, whose text is still verified above).
                    ext_vboxes: list[tuple[float, float, float, float]] = []
                    for vx0, vy0, vx1, vy1 in vboxes:
                        vh = max(1.0, vy1 - vy0)
                        vmid = 0.5 * (vy0 + vy1)
                        ex0, ey0, ex1, ey1 = vx0, vy0, vx1, vy1
                        for _wt, wx0, wy0, wx1, wy1 in wlist:
                            wh = max(1.0, wy1 - wy0)
                            if wx0 >= vx0 - vh and abs(0.5 * (wy0 + wy1) - vmid) <= 0.65 * max(vh, wh):
                                ex1 = max(ex1, wx1)
                                ey0 = min(ey0, wy0)
                                ey1 = max(ey1, wy1)
                        ext_vboxes.append((ex0, ey0, ex1, ey1))
                    pages_out.append((pw, ph, wlist, ext_vboxes))
            return pages_out if pages_out else None

        r_text_pages = _extract_pdf_words(r_copy)
        s_text_pages = _extract_pdf_words(s_copy)
        page_ignore_boxes: dict[int, list[tuple[int, int, int, int]]] = {}
        if r_text_pages is not None and len(r_text_pages) == len(r_pages):
            for pi, (pw_r, ph_r, r_words, r_vboxes) in enumerate(r_text_pages, start=1):
                if r_vboxes:
                    rp_i = r_pages[pi - 1]
                    t_idv = _bound_timeout(20.0, deadline)
                    if t_idv is None:
                        return False, "grade_budget_exhausted"
                    idv = subprocess.run(
                        [*prefix, "identify", "-format", "%w %h", f"png:{rp_i}"],
                        capture_output=True, text=True, timeout=t_idv, check=False, **who,
                    )
                    if idv.returncode == 0 and len(idv.stdout.split()) == 2:
                        iw_v, ih_v = int(idv.stdout.split()[0]), int(idv.stdout.split()[1])
                        sx_v, sy_v = iw_v / pw_r, ih_v / ph_r
                        page_ignore_boxes[pi] = [
                            (
                                max(0, int(vx0 * sx_v) - 10),
                                max(0, int(vy0 * sy_v) - 10),
                                min(iw_v, int(math.ceil(vx1 * sx_v)) + 10),
                                min(ih_v, int(math.ceil(vy1 * sy_v)) + 10),
                            )
                            for vx0, vy0, vx1, vy1 in r_vboxes
                        ]
                if not r_words:
                    continue
                if s_text_pages is not None and len(s_text_pages) == len(r_pages) and s_text_pages[pi - 1][2]:
                    pw_s, ph_s, s_words, _s_vboxes = s_text_pages[pi - 1]
                    # Group horizontal adjacent words on the same baseline into normalized phrases to tolerate
                    # minor word-splitting differences while strictly enforcing exact characters and positions.
                    def _group_phrases(
                        words: list[tuple[str, float, float, float, float]],
                        pw: float,
                        ph: float,
                    ) -> list[tuple[str, float, float]]:
                        ordered = sorted(words, key=lambda w: (round(w[2] / max(1.0, ph) * 200), w[1]))
                        groups: list[list[tuple[str, float, float, float, float]]] = []
                        for w in ordered:
                            placed = False
                            for g in groups:
                                last = g[-1]
                                lh = max(1.0, last[4] - last[2], w[4] - w[2])
                                same_line = abs(((last[2] + last[4]) * 0.5) - ((w[2] + w[4]) * 0.5)) <= 0.65 * lh
                                close_x = -0.3 * lh <= (w[1] - last[3]) <= 1.8 * lh
                                if same_line and close_x:
                                    g.append(w)
                                    placed = True
                                    break
                            if not placed:
                                groups.append([w])
                        phrases: list[tuple[str, float, float]] = []
                        for g in groups:
                            txt = " ".join(w[0] for w in g)
                            # Mask volatile random drawing/document IDs (e.g. "ID 114a18e93a81" or UUIDs) in PDF title blocks
                            txt = re.sub(r"\bID\s+[0-9a-fA-F]{8,32}\b", "ID <ID>", txt)
                            txt = re.sub(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b", "<UUID>", txt)
                            cx = (min(w[1] for w in g) + max(w[3] for w in g)) * 0.5 / pw
                            cy = (min(w[2] for w in g) + max(w[4] for w in g)) * 0.5 / ph
                            phrases.append((txt, cx, cy))
                        return phrases

                    r_phr = _group_phrases(r_words, pw_r, ph_r)
                    s_phr = _group_phrases(s_words, pw_s, ph_s)
                    used_s: set[int] = set()
                    for rtxt, rcx, rcy in r_phr:
                        best_j = -1
                        best_d = 1e9
                        for j, (stxt, scx, scy) in enumerate(s_phr):
                            if j in used_s or stxt != rtxt:
                                continue
                            dist = max(abs(rcx - scx), abs(rcy - scy))
                            if dist <= 0.06 and dist < best_d:
                                best_d = dist
                                best_j = j
                        if best_j < 0:
                            return False, f"pdf page {pi}/{len(r_pages)} text mismatch: missing/changed label {rtxt!r}"
                        used_s.add(best_j)
                    if len(used_s) != len(s_phr):
                        extras = [s_phr[j][0] for j in range(len(s_phr)) if j not in used_s]
                        return False, f"pdf page {pi}/{len(r_pages)} extra unexpected text label(s): {extras[:3]}"
                else:
                    # Outlined-text PDF candidate (no PDF text layer): verify each reference label bounding box
                    # directly on the high-resolution rasterized page pair!
                    rp_i, sp_i = r_pages[pi - 1], s_pages[pi - 1]
                    t_id = _bound_timeout(20.0, deadline)
                    if t_id is None:
                        return False, "grade_budget_exhausted"
                    idp = subprocess.run(
                        [*prefix, "identify", "-format", "%w %h", f"png:{rp_i}"],
                        capture_output=True, text=True, timeout=t_id, check=False, **who,
                    )
                    if idp.returncode == 0 and len(idp.stdout.split()) == 2:
                        iw_p, ih_p = int(idp.stdout.split()[0]), int(idp.stdout.split()[1])
                        sx, sy = iw_p / pw_r, ih_p / ph_r
                        rm_p = out_dir / f"lbl_rm_{pi}.png"
                        sm_p = out_dir / f"lbl_sm_{pi}.png"
                        ru_p = out_dir / f"lbl_ru_{pi}.png"
                        su_p = out_dir / f"lbl_su_{pi}.png"
                        t_m = _bound_timeout(30.0, deadline)
                        if t_m is None:
                            return False, "grade_budget_exhausted"
                        ok_masks = (
                            subprocess.run([*prefix, "convert", f"png:{rp_i}", "-colorspace", "Gray", "-threshold", "92%", "-negate", f"png:{rm_p}"], capture_output=True, timeout=t_m, check=False, **who).returncode == 0
                            and subprocess.run([*prefix, "convert", f"png:{sp_i}", "-colorspace", "Gray", "-threshold", "92%", "-negate", f"png:{sm_p}"], capture_output=True, timeout=t_m, check=False, **who).returncode == 0
                            and subprocess.run([*prefix, "convert", f"png:{rm_p}", "(", f"png:{sm_p}", "-morphology", "Dilate", "Disk:1", ")", "-compose", "MinusSrc", "-composite", f"png:{ru_p}"], capture_output=True, timeout=t_m, check=False, **who).returncode == 0
                            and subprocess.run([*prefix, "convert", f"png:{sm_p}", "(", f"png:{rm_p}", "-morphology", "Dilate", "Disk:1", ")", "-compose", "MinusSrc", "-composite", f"png:{su_p}"], capture_output=True, timeout=t_m, check=False, **who).returncode == 0
                        )
                        if ok_masks:
                            # Check up to 32 label crops per page
                            for wtxt, x0, y0, x1, y1 in r_words[:32]:
                                px0 = max(0, int(x0 * sx) - 4)
                                py0 = max(0, int(y0 * sy) - 4)
                                px1 = min(iw_p, int(math.ceil(x1 * sx)) + 4)
                                py1 = min(ih_p, int(math.ceil(y1 * sy)) + 4)
                                cw, ch = px1 - px0, py1 - py0
                                if cw < 4 or ch < 4:
                                    continue
                                crop_spec = f"{cw}x{ch}+{px0}+{py0}"
                                vals_l: list[float] = []
                                for fn_l in (rm_p, sm_p, ru_p, su_p):
                                    t_crop = _bound_timeout(15.0, deadline)
                                    if t_crop is None:
                                        return False, "grade_budget_exhausted"
                                    chk_lbl = subprocess.run(
                                        [*prefix, "convert", f"png:{fn_l}", "-crop", crop_spec, "+repage", "-format", "%[fx:mean*w*h]", "info:"],
                                        capture_output=True, text=True, timeout=t_crop, check=False, **who,
                                    )
                                    if chk_lbl.returncode != 0:
                                        break
                                    try:
                                        vals_l.append(float(chk_lbl.stdout.strip()))
                                    except ValueError:
                                        break
                                if len(vals_l) == 4:
                                    r_px, s_px, r_un, s_un = vals_l
                                    if r_px >= 10.0:
                                        if s_px <= 0.15 * r_px:
                                            return False, f"pdf page {pi}/{len(r_pages)} missing outlined label {wtxt!r}"
                                        if max(r_un, s_un) >= 12.0 and max(r_un / max(1.0, r_px), s_un / max(1.0, s_px)) >= 0.10:
                                            return False, f"pdf page {pi}/{len(r_pages)} altered outlined label {wtxt!r}"

        for idx, (rp, sp) in enumerate(zip(r_pages, s_pages, strict=True), start=1):
            if deadline is not None and time.monotonic() >= deadline:
                return False, "grade_budget_exhausted"
            ok, why = compare_png(
                rp, sp, fuzz_pct=3.0, max_diff_ratio=0.01, cmp_root=cmp_root,
                ignore_boxes=page_ignore_boxes.get(idx), deadline=deadline,
            )
            if not ok:
                return False, "grade_budget_exhausted" if why == "grade_budget_exhausted" else f"pdf page {idx}/{len(r_pages)} mismatch: {why}"
        return True, f"pdf_pages={len(r_pages)}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def eval_cad_with_gold(
    gold_cli: Path,
    cad_file: Path,
    *,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
    allow_errors: bool = False,
    deadline: float | None = None,
) -> tuple[dict | None, str]:
    """Cross-open a CAD file (.sc/.step/.iges/.stl/.obj/.3mf/.glb) with gold CLI under UID 10002 + NETNS."""
    t = _bound_timeout(90.0, deadline)
    if t is None:
        return None, "grade_budget_exhausted"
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
        cmd = [*prefix, str(gold_cli), "eval"]
        if allow_errors:
            cmd.append("--allow-errors")
        cmd.append(str(target))
        t = _bound_timeout(90.0, deadline)
        if t is None:
            return None, "grade_budget_exhausted"
        p = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=t, env=env, check=False, **who,
        )
        if p.returncode != 0:
            return None, f"gold eval rc={p.returncode}: {p.stderr.strip()[:160]}"
        return json.loads(p.stdout), "ok"
    except subprocess.TimeoutExpired:
        return None, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else "gold eval timeout"
    except (OSError, json.JSONDecodeError) as exc:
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
        # Non-string scalar (e.g. $, *, enum, number) or ISO 10303-21 typed parameter (e.g. LENGTH_MEASURE(1.E-6))
        start = pos
        while pos < n and s[pos] not in ",()":
            pos += 1
        tok = s[start:pos].strip()
        if not tok:
            return None, "empty argument in header record"
        if pos < n and s[pos] == "(":
            inner, err = _parse_value()
            if err is not None:
                return None, err
            return ("TYPED", tok, inner), None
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
    geom_ctx_dim: dict[str, int] = {}
    ctx_unit_refs: dict[str, list[str]] = {}
    rep_3d_ctx_checks: list[tuple[str, str, str]] = []
    uncertainty_dim_checks: list[tuple[str, str, str]] = []
    validated_rep_pairs: list[tuple[str, str]] = []
    manifold_solids: list[tuple[str, str, str, list[str]]] = []
    typed_ref_checks: list[tuple[str, str, str, tuple[str, ...]]] = []
    _STEP_SI_PREFIXES = {
        "$", ".EXA.", ".PETA.", ".TERA.", ".GIGA.", ".MEGA.", ".KILO.", ".HECTO.",
        ".DECA.", ".DECI.", ".CENTI.", ".MILLI.", ".MICRO.", ".NANO.", ".PICO.",
        ".FEMTO.", ".ATTO.",
    }
    _STEP_SI_NAMES = {
        ".METRE.", ".GRAM.", ".SECOND.", ".AMPERE.", ".KELVIN.", ".MOLE.", ".CANDELA.",
        ".RADIAN.", ".STERADIAN.", ".HERTZ.", ".NEWTON.", ".PASCAL.", ".JOULE.", ".WATT.",
        ".COULOMB.", ".VOLT.", ".FARAD.", ".OHM.", ".SIEMENS.", ".WEBER.", ".TESLA.",
        ".HENRY.", ".DEGREE_CELSIUS.", ".LUMEN.", ".LUX.", ".BECQUEREL.", ".GRAY.", ".SIEVERT.",
    }
    _STEP_UNIT_TYPES = (
        "NAMED_UNIT",
        "SI_UNIT",
        "CONVERSION_BASED_UNIT",
        "DERIVED_UNIT",
        "CONTEXT_DEPENDENT_UNIT",
        "LENGTH_UNIT",
        "PLANE_ANGLE_UNIT",
        "SOLID_ANGLE_UNIT",
        "MASS_UNIT",
        "TIME_UNIT",
        "AREA_UNIT",
        "VOLUME_UNIT",
        "THERMODYNAMIC_TEMPERATURE_UNIT",
        "LUMINOUS_INTENSITY_UNIT",
        "ELECTRIC_CURRENT_UNIT",
        "AMOUNT_OF_SUBSTANCE_UNIT",
    )

    def _extract_complex_sub_args(rhs: str, kw: str) -> tuple[str | None, str | None]:
        km = re.search(rf"\b{kw}\s*\(", rhs)
        if not km:
            return None, None
        start = km.end()
        depth = 1
        in_q = False
        ci = start
        while ci < len(rhs) and depth > 0:
            ch = rhs[ci]
            if ch == "'":
                if in_q and ci + 1 < len(rhs) and rhs[ci + 1] == "'":
                    ci += 2
                    continue
                in_q = not in_q
            elif not in_q:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
            ci += 1
        if depth != 0:
            return None, f"{kw} unbalanced parentheses"
        return rhs[start : ci - 1], None

    _STEP_REP_TYPES = (
        "SHAPE_REPRESENTATION",
        "ADVANCED_BREP_SHAPE_REPRESENTATION",
        "MANIFOLD_SURFACE_SHAPE_REPRESENTATION",
        "FACETED_BREP_SHAPE_REPRESENTATION",
        "GEOMETRICALLY_BOUNDED_SURFACE_SHAPE_REPRESENTATION",
        "GEOMETRICALLY_BOUNDED_WIREFRAME_SHAPE_REPRESENTATION",
        "EDGE_BASED_WIREFRAME_SHAPE_REPRESENTATION",
        "SHELL_BASED_WIREFRAME_SHAPE_REPRESENTATION",
        "NON_MANIFOLD_SURFACE_SHAPE_REPRESENTATION",
        "CONSTRUCTIVE_SOLID_GEOMETRY_REPRESENTATION",
        "TESSELLATED_SHAPE_REPRESENTATION",
        "DEFINITIONAL_REPRESENTATION",
        "REPRESENTATION",
    )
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
            rhs_up = stmt[stmt.find("=") + 1 :].strip()
            if not (rhs_up.startswith("(") and rhs_up.endswith(")")):
                return False, f"#{eid} malformed complex entity instance"
            # Parse top-level complex sub-entities preserving multiplicity (reject duplicates like two SI_UNITs).
            inner_c = rhs_up[1:-1]
            comp_pairs: list[tuple[str, str]] = []
            ci = 0
            cn = len(inner_c)
            while ci < cn:
                while ci < cn and inner_c[ci] in " \t\r\n":
                    ci += 1
                if ci >= cn:
                    break
                km = re.match(r"([A-Z][A-Z0-9_]*)\s*\(", inner_c[ci:])
                if not km:
                    return False, f"#{eid} malformed complex entity component near {inner_c[ci:ci + 32]!r}"
                comp_name = km.group(1)
                arg_start = ci + km.end()
                depth = 1
                in_q = False
                cj = arg_start
                while cj < cn and depth > 0:
                    ch_c = inner_c[cj]
                    if ch_c == "'":
                        if in_q and cj + 1 < cn and inner_c[cj + 1] == "'":
                            cj += 2
                            continue
                        in_q = not in_q
                    elif not in_q:
                        if ch_c == "(":
                            depth += 1
                        elif ch_c == ")":
                            depth -= 1
                    cj += 1
                if depth != 0:
                    return False, f"#{eid} complex component {comp_name} unbalanced parentheses"
                comp_pairs.append((comp_name, inner_c[arg_start : cj - 1]))
                ci = cj
            if not comp_pairs:
                return False, f"#{eid} empty complex entity instance"
            seen_comp_names: set[str] = set()
            comp_map: dict[str, str] = {}
            for cname, cargs in comp_pairs:
                if cname in seen_comp_names:
                    return False, f"#{eid} complex entity contains duplicate component {cname}"
                seen_comp_names.add(cname)
                comp_map[cname] = cargs
            ctypes = seen_comp_names
            complex_types[eid] = ctypes
            rhs_no_q = re.sub(r"'(?:''|[^'])*'", "''", rhs_up)
            _DIM_UNIT_SUBS = (
                "LENGTH_UNIT", "PLANE_ANGLE_UNIT", "SOLID_ANGLE_UNIT", "MASS_UNIT",
                "TIME_UNIT", "THERMODYNAMIC_TEMPERATURE_UNIT", "LUMINOUS_INTENSITY_UNIT",
                "ELECTRIC_CURRENT_UNIT", "AMOUNT_OF_SUBSTANCE_UNIT",
                "AREA_UNIT", "VOLUME_UNIT",
            )
            _DIM_UNIT_TO_SI = {
                "LENGTH_UNIT": ".METRE.",
                "PLANE_ANGLE_UNIT": ".RADIAN.",
                "SOLID_ANGLE_UNIT": ".STERADIAN.",
                "MASS_UNIT": ".GRAM.",
                "TIME_UNIT": ".SECOND.",
                "THERMODYNAMIC_TEMPERATURE_UNIT": ".KELVIN.",
                "LUMINOUS_INTENSITY_UNIT": ".CANDELA.",
                "ELECTRIC_CURRENT_UNIT": ".AMPERE.",
                "AMOUNT_OF_SUBSTANCE_UNIT": ".MOLE.",
                "AREA_UNIT": ".SQUARE_METRE.",
                "VOLUME_UNIT": ".CUBIC_METRE.",
            }
            present_dims = sorted(ctypes & set(_DIM_UNIT_SUBS))
            if len(present_dims) > 1:
                return False, f"#{eid} complex unit declares conflicting dimensional subtypes {present_dims}"
            if ("SI_UNIT" in ctypes or "CONVERSION_BASED_UNIT" in ctypes or present_dims) and "NAMED_UNIT" not in ctypes:
                return False, f"#{eid} complex unit entity missing required NAMED_UNIT supertype"
            if "SI_UNIT" in ctypes:
                si_raw = comp_map["SI_UNIT"]
                si_args, si_err = _parse_step_p21_args(si_raw)
                if si_err is not None or si_args is None or len(si_args) != 2:
                    return False, f"#{eid} complex SI_UNIT invalid argument count (expected 2): {si_err or len(si_args or [])}"
                if not (isinstance(si_args[0], tuple) and len(si_args[0]) == 2 and si_args[0][0] == "RAW") or not (
                    isinstance(si_args[1], tuple) and len(si_args[1]) == 2 and si_args[1][0] == "RAW"
                ):
                    return False, f"#{eid} complex SI_UNIT expected (prefix, name) tokens"
                si_prefix = str(si_args[0][1]).strip().upper()
                si_name = str(si_args[1][1]).strip().upper()
                if si_prefix not in _STEP_SI_PREFIXES:
                    return False, f"#{eid} complex SI_UNIT invalid prefix {si_prefix!r}"
                if si_name not in _STEP_SI_NAMES:
                    return False, f"#{eid} complex SI_UNIT invalid unit name {si_name!r}"
                for d_sub in present_dims:
                    want_si = _DIM_UNIT_TO_SI[d_sub]
                    if si_name != want_si:
                        return False, f"#{eid} {d_sub} has incompatible SI_UNIT {si_name} (expected {want_si})"
            for u_kw in _DIM_UNIT_SUBS:
                if u_kw in ctypes:
                    uk_raw = comp_map[u_kw]
                    if uk_raw.strip() != "":
                        return False, f"#{eid} complex {u_kw} must take 0 arguments (got {uk_raw!r})"
            if "NAMED_UNIT" in ctypes:
                nu_raw = comp_map["NAMED_UNIT"]
                nu_args, nu_err = _parse_step_p21_args(nu_raw)
                if nu_err is not None or nu_args is None or len(nu_args) != 1:
                    return False, f"#{eid} complex NAMED_UNIT invalid argument count (expected 1): {nu_err or len(nu_args or [])}"
                if not (isinstance(nu_args[0], tuple) and len(nu_args[0]) == 2 and nu_args[0][0] == "RAW"):
                    return False, f"#{eid} complex NAMED_UNIT expected '*' or DIMENSIONAL_EXPONENTS reference"
                nu_tok = str(nu_args[0][1]).strip()
                if "SI_UNIT" in ctypes:
                    if nu_tok != "*":
                        return False, f"#{eid} complex SI NAMED_UNIT must use derived placeholder '*' (got {nu_tok!r})"
                elif nu_tok != "*":
                    if not re.fullmatch(r"#\d+", nu_tok):
                        return False, f"#{eid} complex NAMED_UNIT invalid dimensions argument {nu_tok!r}"
                    typed_ref_checks.append((eid, "NAMED_UNIT", nu_tok[1:], ("DIMENSIONAL_EXPONENTS",)))
            if "CONVERSION_BASED_UNIT" in ctypes:
                cbu_raw = comp_map["CONVERSION_BASED_UNIT"]
                cbu_args, cbu_err = _parse_step_p21_args(cbu_raw)
                if cbu_err is not None or cbu_args is None or len(cbu_args) != 2 or not isinstance(cbu_args[0], str):
                    return False, f"#{eid} complex CONVERSION_BASED_UNIT expected (name, factor_ref)"
                if not (isinstance(cbu_args[1], tuple) and len(cbu_args[1]) == 2 and cbu_args[1][0] == "RAW" and re.fullmatch(r"#\d+", str(cbu_args[1][1]).strip())):
                    return False, f"#{eid} complex CONVERSION_BASED_UNIT arg 1 expected measure reference"
                typed_ref_checks.append((
                    eid, "CONVERSION_BASED_UNIT", str(cbu_args[1][1]).strip()[1:],
                    ("MEASURE_WITH_UNIT", "LENGTH_MEASURE_WITH_UNIT", "PLANE_ANGLE_MEASURE_WITH_UNIT", "SOLID_ANGLE_MEASURE_WITH_UNIT", "MASS_MEASURE_WITH_UNIT", "TIME_MEASURE_WITH_UNIT"),
                ))
            if "GEOMETRIC_REPRESENTATION_CONTEXT" in ctypes:
                grc_m = re.search(r"\bGEOMETRIC_REPRESENTATION_CONTEXT\s*\(\s*([^()]*)\s*\)", rhs_no_q)
                if not grc_m or not re.fullmatch(r"\d+", grc_m.group(1).strip()):
                    return False, f"#{eid} GEOMETRIC_REPRESENTATION_CONTEXT invalid coordinate_space_dimension"
                grc_dim = int(grc_m.group(1).strip())
                if grc_dim <= 0:
                    return False, f"#{eid} GEOMETRIC_REPRESENTATION_CONTEXT coordinate_space_dimension must be > 0 (got {grc_dim})"
                geom_ctx_dim[eid] = grc_dim
            if "GLOBAL_UNIT_ASSIGNED_CONTEXT" in ctypes:
                gu_raw, gu_perr = _extract_complex_sub_args(rhs_up, "GLOBAL_UNIT_ASSIGNED_CONTEXT")
                if gu_perr is not None or gu_raw is None:
                    return False, f"#{eid} complex GLOBAL_UNIT_ASSIGNED_CONTEXT {gu_perr or 'missing'}"
                gu_args, gu_err = _parse_step_p21_args(gu_raw)
                if gu_err is not None or gu_args is None or len(gu_args) != 1 or not isinstance(gu_args[0], tuple) or not gu_args[0]:
                    return False, f"#{eid} complex GLOBAL_UNIT_ASSIGNED_CONTEXT expected nonempty unit reference list"
                u_list: list[str] = []
                for uitem in gu_args[0]:
                    if not (isinstance(uitem, tuple) and len(uitem) == 2 and uitem[0] == "RAW" and re.fullmatch(r"#\d+", str(uitem[1]).strip())):
                        return False, f"#{eid} complex GLOBAL_UNIT_ASSIGNED_CONTEXT unit entry is not an entity reference"
                    uid = str(uitem[1]).strip()[1:]
                    u_list.append(uid)
                    typed_ref_checks.append((eid, "GLOBAL_UNIT_ASSIGNED_CONTEXT", uid, _STEP_UNIT_TYPES))
                if len(set(u_list)) != len(u_list):
                    return False, f"#{eid} complex GLOBAL_UNIT_ASSIGNED_CONTEXT contains duplicate unit references"
                ctx_unit_refs[eid] = u_list
            if "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT" in ctypes:
                guc_raw, guc_perr = _extract_complex_sub_args(rhs_up, "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT")
                if guc_perr is not None or guc_raw is None:
                    return False, f"#{eid} complex GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT {guc_perr or 'missing'}"
                guc_args, guc_err = _parse_step_p21_args(guc_raw)
                if guc_err is not None or guc_args is None or len(guc_args) != 1 or not isinstance(guc_args[0], tuple):
                    return False, f"#{eid} complex GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT expected uncertainty reference list"
                unc_list: list[str] = []
                for uitem in guc_args[0]:
                    if not (isinstance(uitem, tuple) and len(uitem) == 2 and uitem[0] == "RAW" and re.fullmatch(r"#\d+", str(uitem[1]).strip())):
                        return False, f"#{eid} complex GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT entry is not an entity reference"
                    unc_id = str(uitem[1]).strip()[1:]
                    unc_list.append(unc_id)
                    typed_ref_checks.append((eid, "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT", unc_id, ("UNCERTAINTY_MEASURE_WITH_UNIT",)))
                if len(set(unc_list)) != len(unc_list):
                    return False, f"#{eid} complex GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT contains duplicate uncertainty references"
            if "REPRESENTATION_CONTEXT" in ctypes:
                rc_raw, rc_perr = _extract_complex_sub_args(rhs_up, "REPRESENTATION_CONTEXT")
                if rc_perr is not None or rc_raw is None:
                    return False, f"#{eid} complex REPRESENTATION_CONTEXT {rc_perr or 'missing'}"
                rc_args, rc_err = _parse_step_p21_args(rc_raw)
                if rc_err is not None or rc_args is None or len(rc_args) != 2 or not isinstance(rc_args[0], str) or not isinstance(rc_args[1], str):
                    return False, f"#{eid} complex REPRESENTATION_CONTEXT expected 2 string arguments"
            if "REPRESENTATION_RELATIONSHIP" in ctypes:
                rr_raw, rr_perr = _extract_complex_sub_args(rhs_up, "REPRESENTATION_RELATIONSHIP")
                if rr_perr is not None:
                    return False, f"#{eid} complex {rr_perr}"
                if rr_raw is not None:
                    rr_args, rr_err = _parse_step_p21_args(rr_raw)
                    if rr_err is not None or rr_args is None or len(rr_args) != 4:
                        return False, f"#{eid} complex REPRESENTATION_RELATIONSHIP invalid argument count (expected 4)"
                    if not isinstance(rr_args[0], str):
                        return False, f"#{eid} complex REPRESENTATION_RELATIONSHIP arg 0 expected string"
                    if not (isinstance(rr_args[1], str) or (isinstance(rr_args[1], tuple) and len(rr_args[1]) == 2 and rr_args[1][0] == "RAW" and str(rr_args[1][1]).strip() == "$")):
                        return False, f"#{eid} complex REPRESENTATION_RELATIONSHIP arg 1 expected string or $"
                    for rai in (2, 3):
                        rav = rr_args[rai]
                        if not (isinstance(rav, tuple) and len(rav) == 2 and rav[0] == "RAW" and re.fullmatch(r"#\d+", str(rav[1]).strip())):
                            return False, f"#{eid} complex REPRESENTATION_RELATIONSHIP arg {rai} expected entity reference"
                    r1_id = str(rr_args[2][1]).strip()[1:]
                    r2_id = str(rr_args[3][1]).strip()[1:]
                    typed_ref_checks.append((eid, "REPRESENTATION_RELATIONSHIP", r1_id, _STEP_REP_TYPES))
                    typed_ref_checks.append((eid, "REPRESENTATION_RELATIONSHIP", r2_id, _STEP_REP_TYPES))
                    validated_rep_pairs.append((r1_id, r2_id))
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
            "SHAPE_REPRESENTATION_RELATIONSHIP": (4, ("str", "opt_str", "ref", "ref")),
            "REPRESENTATION_RELATIONSHIP": (4, ("str", "opt_str", "ref", "ref")),
            "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION": (5, ("str", "opt_str", "ref", "ref", "ref")),
            "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION": (2, ("ref", "ref")),
            "GEOMETRIC_REPRESENTATION_CONTEXT": (3, ("str", "str", "pos_int")),
            "GLOBAL_UNIT_ASSIGNED_CONTEXT": (3, ("str", "str", "nonempty_ref_list")),
            "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT": (3, ("str", "str", "ref_list")),
            "UNCERTAINTY_MEASURE_WITH_UNIT": (4, ("any", "ref", "str", "opt_str")),
            "LENGTH_MEASURE_WITH_UNIT": (2, ("any", "ref")),
            "PLANE_ANGLE_MEASURE_WITH_UNIT": (2, ("any", "ref")),
            "SI_UNIT": (2, ("si_prefix", "si_name")),
            "PRODUCT": (4, ("str", "str", "opt_str", "nonempty_ref_list")),
            "PRODUCT_CONTEXT": (3, ("str", "ref", "str")),
            "PRODUCT_DEFINITION_FORMATION": (3, ("str", "opt_str", "ref")),
            "PRODUCT_DEFINITION": (4, ("str", "opt_str", "ref", "ref")),
            "PRODUCT_DEFINITION_CONTEXT": (3, ("str", "ref", "str")),
            "DESIGN_CONTEXT": (3, ("str", "ref", "str")),
            "APPLICATION_CONTEXT": (1, ("str",)),
            "APPLICATION_PROTOCOL_DEFINITION": (4, ("str", "str", "pos_int", "ref")),
            "PRODUCT_DEFINITION_SHAPE": (3, ("str", "opt_str", "ref")),
            "PRODUCT_RELATED_PRODUCT_CATEGORY": (3, ("str", "opt_str", "nonempty_ref_list")),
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
                if kind == "any":
                    continue
                if kind == "str":
                    if not isinstance(av, str):
                        return False, f"#{eid} {etype} arg {ai} expected string"
                elif kind == "opt_str":
                    if not (isinstance(av, str) or (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and str(av[1]).strip() == "$")):
                        return False, f"#{eid} {etype} arg {ai} expected string or $"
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
                elif kind == "si_prefix":
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and str(av[1]).strip().upper() in _STEP_SI_PREFIXES):
                        return False, f"#{eid} {etype} arg {ai} invalid SI prefix {av!r}"
                elif kind == "si_name":
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and str(av[1]).strip().upper() in _STEP_SI_NAMES):
                        return False, f"#{eid} {etype} arg {ai} invalid SI unit name {av!r}"
                elif kind == "pos_int":
                    if not (isinstance(av, tuple) and len(av) == 2 and av[0] == "RAW" and re.fullmatch(r"\d+", str(av[1]).strip())):
                        return False, f"#{eid} {etype} arg {ai} expected positive integer"
                    if int(str(av[1]).strip()) <= 0:
                        return False, f"#{eid} {etype} arg {ai} must be > 0 (got {av[1]!r})"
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
                ctx_ref = str(p_args[2][1]).strip()[1:]
                typed_ref_checks.append((
                    eid, etype, ctx_ref,
                    ("REPRESENTATION_CONTEXT", "GEOMETRIC_REPRESENTATION_CONTEXT", "GLOBAL_UNIT_ASSIGNED_CONTEXT", "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT"),
                ))
                if etype != "SHAPE_REPRESENTATION":
                    rep_3d_ctx_checks.append((eid, etype, ctx_ref))
            elif etype == "GEOMETRIC_REPRESENTATION_CONTEXT":
                geom_ctx_dim[eid] = int(str(p_args[2][1]).strip())
            elif etype == "GLOBAL_UNIT_ASSIGNED_CONTEXT":
                u_list = [str(x[1]).strip()[1:] for x in p_args[2]]
                if len(set(u_list)) != len(u_list):
                    return False, f"#{eid} GLOBAL_UNIT_ASSIGNED_CONTEXT contains duplicate unit references"
                ctx_unit_refs[eid] = u_list
                for uid in u_list:
                    typed_ref_checks.append((eid, etype, uid, _STEP_UNIT_TYPES))
            elif etype == "GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT":
                unc_list = [str(x[1]).strip()[1:] for x in p_args[2]]
                if len(set(unc_list)) != len(unc_list):
                    return False, f"#{eid} GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT contains duplicate uncertainty references"
                for unc_id in unc_list:
                    typed_ref_checks.append((eid, etype, unc_id, ("UNCERTAINTY_MEASURE_WITH_UNIT",)))
            elif etype in ("UNCERTAINTY_MEASURE_WITH_UNIT", "LENGTH_MEASURE_WITH_UNIT", "PLANE_ANGLE_MEASURE_WITH_UNIT"):
                _VALID_STEP_MEASURES = {
                    "LENGTH_MEASURE", "POSITIVE_LENGTH_MEASURE", "NON_NEGATIVE_LENGTH_MEASURE",
                    "PLANE_ANGLE_MEASURE", "POSITIVE_PLANE_ANGLE_MEASURE",
                    "SOLID_ANGLE_MEASURE", "MASS_MEASURE", "TIME_MEASURE",
                    "AREA_MEASURE", "VOLUME_MEASURE", "RATIO_MEASURE", "POSITIVE_RATIO_MEASURE",
                    "PARAMETER_VALUE", "NUMERIC_MEASURE", "CONTEXT_DEPENDENT_MEASURE", "COUNT_MEASURE",
                    "THERMODYNAMIC_TEMPERATURE_MEASURE", "ELECTRIC_CURRENT_MEASURE",
                    "LUMINOUS_INTENSITY_MEASURE", "AMOUNT_OF_SUBSTANCE_MEASURE",
                }
                m_arg = p_args[0]
                if isinstance(m_arg, tuple) and len(m_arg) == 3 and m_arg[0] == "TYPED":
                    m_kw_u = str(m_arg[1]).strip().upper()
                    if m_kw_u not in _VALID_STEP_MEASURES:
                        return False, f"#{eid} {etype} unrecognized STEP measure type {m_kw_u!r}"
                    if etype == "LENGTH_MEASURE_WITH_UNIT" and m_kw_u not in ("LENGTH_MEASURE", "POSITIVE_LENGTH_MEASURE", "NON_NEGATIVE_LENGTH_MEASURE"):
                        return False, f"#{eid} LENGTH_MEASURE_WITH_UNIT incompatible measure type {m_kw_u!r}"
                    if etype == "PLANE_ANGLE_MEASURE_WITH_UNIT" and m_kw_u not in ("PLANE_ANGLE_MEASURE", "POSITIVE_PLANE_ANGLE_MEASURE"):
                        return False, f"#{eid} PLANE_ANGLE_MEASURE_WITH_UNIT incompatible measure type {m_kw_u!r}"
                    m_inner = m_arg[2]
                    if not (isinstance(m_inner, tuple) and len(m_inner) == 1 and isinstance(m_inner[0], tuple) and len(m_inner[0]) == 2 and m_inner[0][0] == "RAW"):
                        return False, f"#{eid} {etype} typed measure {m_kw_u} must wrap exactly one scalar numeric value"
                    try:
                        mv = float(str(m_inner[0][1]).strip())
                    except ValueError:
                        return False, f"#{eid} {etype} typed measure {m_kw_u} has non-numeric value {m_inner[0][1]!r}"
                    if not math.isfinite(mv) or mv < 0.0 or (m_kw_u.startswith("POSITIVE_") and mv <= 0.0):
                        return False, f"#{eid} {etype} typed measure {m_kw_u} invalid numeric value {mv}"
                elif isinstance(m_arg, tuple) and len(m_arg) == 2 and m_arg[0] == "RAW":
                    return False, f"#{eid} {etype} value_component requires a typed STEP measure_value SELECT (got untyped {m_arg[1]!r})"
                else:
                    return False, f"#{eid} {etype} malformed measure value argument"
                u_ref_id = str(p_args[1][1]).strip()[1:]
                if etype == "UNCERTAINTY_MEASURE_WITH_UNIT":
                    typed_ref_checks.append((eid, etype, u_ref_id, _STEP_UNIT_TYPES))
                    if isinstance(m_arg, tuple) and len(m_arg) == 3 and m_arg[0] == "TYPED":
                        uncertainty_dim_checks.append((eid, str(m_arg[1]).strip().upper(), u_ref_id))
                elif etype == "LENGTH_MEASURE_WITH_UNIT":
                    typed_ref_checks.append((eid, etype, u_ref_id, ("LENGTH_UNIT", "SI_UNIT", "CONVERSION_BASED_UNIT", "NAMED_UNIT")))
                else:
                    typed_ref_checks.append((eid, etype, u_ref_id, ("PLANE_ANGLE_UNIT", "SI_UNIT", "CONVERSION_BASED_UNIT", "NAMED_UNIT")))
            elif etype == "APPLICATION_PROTOCOL_DEFINITION":
                typed_ref_checks.append((eid, etype, str(p_args[3][1]).strip()[1:], ("APPLICATION_CONTEXT",)))
            elif etype in (
                "SHAPE_REPRESENTATION_RELATIONSHIP",
                "REPRESENTATION_RELATIONSHIP",
                "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION",
            ):
                r1_id = str(p_args[2][1]).strip()[1:]
                r2_id = str(p_args[3][1]).strip()[1:]
                typed_ref_checks.append((eid, etype, r1_id, _STEP_REP_TYPES))
                typed_ref_checks.append((eid, etype, r2_id, _STEP_REP_TYPES))
                validated_rep_pairs.append((r1_id, r2_id))
            elif etype == "CONTEXT_DEPENDENT_SHAPE_REPRESENTATION":
                typed_ref_checks.append((
                    eid, etype, str(p_args[0][1]).strip()[1:],
                    ("REPRESENTATION_RELATIONSHIP", "SHAPE_REPRESENTATION_RELATIONSHIP", "REPRESENTATION_RELATIONSHIP_WITH_TRANSFORMATION"),
                ))
                typed_ref_checks.append((
                    eid, etype, str(p_args[1][1]).strip()[1:],
                    ("PRODUCT_DEFINITION_SHAPE", "PROPERTY_DEFINITION"),
                ))
            elif etype == "SHAPE_DEFINITION_REPRESENTATION":
                typed_ref_checks.append((
                    eid, etype, str(p_args[0][1]).strip()[1:],
                    ("PRODUCT_DEFINITION_SHAPE", "PROPERTY_DEFINITION", "SHAPE_ASPECT"),
                ))
                typed_ref_checks.append((
                    eid, etype, str(p_args[1][1]).strip()[1:],
                    _STEP_REP_TYPES,
                ))
            elif etype == "PRODUCT":
                for x in p_args[3]:
                    typed_ref_checks.append((
                        eid, etype, str(x[1]).strip()[1:],
                        ("PRODUCT_CONTEXT", "MECHANICAL_CONTEXT", "DESIGN_CONTEXT", "APPLICATION_CONTEXT_ELEMENT"),
                    ))
            elif etype == "PRODUCT_CONTEXT":
                typed_ref_checks.append((eid, etype, str(p_args[1][1]).strip()[1:], ("APPLICATION_CONTEXT",)))
            elif etype in ("PRODUCT_DEFINITION_CONTEXT", "DESIGN_CONTEXT"):
                typed_ref_checks.append((eid, etype, str(p_args[1][1]).strip()[1:], ("APPLICATION_CONTEXT",)))
            elif etype == "PRODUCT_DEFINITION_FORMATION":
                typed_ref_checks.append((eid, etype, str(p_args[2][1]).strip()[1:], ("PRODUCT",)))
            elif etype == "PRODUCT_DEFINITION":
                typed_ref_checks.append((
                    eid, etype, str(p_args[2][1]).strip()[1:],
                    ("PRODUCT_DEFINITION_FORMATION", "PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE"),
                ))
                typed_ref_checks.append((
                    eid, etype, str(p_args[3][1]).strip()[1:],
                    ("PRODUCT_DEFINITION_CONTEXT", "DESIGN_CONTEXT", "APPLICATION_CONTEXT_ELEMENT"),
                ))
            elif etype == "PRODUCT_DEFINITION_SHAPE":
                typed_ref_checks.append((
                    eid, etype, str(p_args[2][1]).strip()[1:],
                    (
                        "PRODUCT_DEFINITION",
                        "PRODUCT_DEFINITION_RELATIONSHIP",
                        "NEXT_ASSEMBLY_USAGE_OCCURRENCE",
                        "ASSEMBLY_COMPONENT_USAGE",
                        "SHAPE_ASPECT",
                        "PROPERTY_DEFINITION",
                    ),
                ))
            elif etype == "PRODUCT_RELATED_PRODUCT_CATEGORY":
                for x in p_args[2]:
                    typed_ref_checks.append((eid, etype, str(x[1]).strip()[1:], ("PRODUCT",)))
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

    def _unit_matches_dim(uid: str, dim_entity: str, si_expected: str) -> bool:
        ut = ent_types.get(uid)
        if ut == dim_entity:
            return True
        if ut == "__COMPLEX__" and dim_entity in complex_types.get(uid, set()):
            return True
        if ut == "SI_UNIT":
            u_args, u_err = _parse_step_p21_args(ent_args.get(uid, ""))
            if u_err is None and u_args is not None and len(u_args) == 2 and isinstance(u_args[1], tuple):
                return str(u_args[1][1]).strip().upper() == si_expected
        return False

    _UNC_MEASURE_TO_DIM = {
        "LENGTH_MEASURE": ("LENGTH_UNIT", ".METRE."),
        "POSITIVE_LENGTH_MEASURE": ("LENGTH_UNIT", ".METRE."),
        "NON_NEGATIVE_LENGTH_MEASURE": ("LENGTH_UNIT", ".METRE."),
        "PLANE_ANGLE_MEASURE": ("PLANE_ANGLE_UNIT", ".RADIAN."),
        "POSITIVE_PLANE_ANGLE_MEASURE": ("PLANE_ANGLE_UNIT", ".RADIAN."),
        "SOLID_ANGLE_MEASURE": ("SOLID_ANGLE_UNIT", ".STERADIAN."),
        "MASS_MEASURE": ("MASS_UNIT", ".GRAM."),
        "TIME_MEASURE": ("TIME_UNIT", ".SECOND."),
        "AREA_MEASURE": ("AREA_UNIT", ".SQUARE_METRE."),
        "VOLUME_MEASURE": ("VOLUME_UNIT", ".CUBIC_METRE."),
        "THERMODYNAMIC_TEMPERATURE_MEASURE": ("THERMODYNAMIC_TEMPERATURE_UNIT", ".KELVIN."),
        "ELECTRIC_CURRENT_MEASURE": ("ELECTRIC_CURRENT_UNIT", ".AMPERE."),
        "LUMINOUS_INTENSITY_MEASURE": ("LUMINOUS_INTENSITY_UNIT", ".CANDELA."),
        "AMOUNT_OF_SUBSTANCE_MEASURE": ("AMOUNT_OF_SUBSTANCE_UNIT", ".MOLE."),
    }
    _ALL_DIM_UNIT_TYPES = {pair[0] for pair in _UNC_MEASURE_TO_DIM.values()}
    for u_eid, m_kw, u_ref in uncertainty_dim_checks:
        dim_pair = _UNC_MEASURE_TO_DIM.get(m_kw)
        if dim_pair is not None:
            if not _unit_matches_dim(u_ref, dim_pair[0], dim_pair[1]):
                return False, f"#{u_eid} UNCERTAINTY_MEASURE_WITH_UNIT {m_kw} references incompatible unit #{u_ref} (expected {dim_pair[0]})"
        else:
            # Dimensionless measure (RATIO_MEASURE / PARAMETER_VALUE / etc.) cannot reference a dimensioned unit.
            ut_r = ent_types.get(u_ref)
            u_dims = ({ut_r} if ut_r in _ALL_DIM_UNIT_TYPES else set()) | (
                (complex_types.get(u_ref, set()) & _ALL_DIM_UNIT_TYPES) if ut_r == "__COMPLEX__" else set()
            )
            if u_dims:
                return False, f"#{u_eid} UNCERTAINTY_MEASURE_WITH_UNIT dimensionless {m_kw} references dimensioned unit #{u_ref} ({sorted(u_dims)})"

    for owner_eid, owner_type, ctx_id in rep_3d_ctx_checks:
        dim = geom_ctx_dim.get(ctx_id)
        if dim != 3:
            return False, f"#{owner_eid} {owner_type} context #{ctx_id} must be a 3D GEOMETRIC_REPRESENTATION_CONTEXT (got dim={dim})"
        u_refs = ctx_unit_refs.get(ctx_id)
        if not u_refs:
            return False, f"#{owner_eid} {owner_type} context #{ctx_id} missing GLOBAL_UNIT_ASSIGNED_CONTEXT length unit"
        len_units = [uid for uid in u_refs if _unit_matches_dim(uid, "LENGTH_UNIT", ".METRE.")]
        if len(len_units) != 1:
            return False, f"#{owner_eid} {owner_type} context #{ctx_id} must declare exactly one unambiguous LENGTH_UNIT (found {len(len_units)})"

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
        # Traverse ONLY validated (rep_1, rep_2) pairs from typed REPRESENTATION_RELATIONSHIP / SHAPE_REPRESENTATION_RELATIONSHIP records.
        rep_links: dict[str, list[str]] = {}
        for r1, r2 in validated_rep_pairs:
            rep_links.setdefault(r1, []).append(r2)
            rep_links.setdefault(r2, []).append(r1)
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
    allow_errors: bool = False,
    deadline: float | None = None,
) -> tuple[bool, str]:
    """Compare two CAD outputs: container validation, byte-identical fast path, else cross-open gold `eval` structural parity."""
    if deadline is not None and time.monotonic() >= deadline:
        return False, "grade_budget_exhausted"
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
    ev_r, err_r = eval_cad_with_gold(gold_cli, ref_file, cmp_root=cmp_root, allow_errors=allow_errors, deadline=deadline)
    if ev_r is None:
        return False, "grade_budget_exhausted" if err_r == "grade_budget_exhausted" else f"ref {err_r}"
    ev_s, err_s = eval_cad_with_gold(gold_cli, sub_file, cmp_root=cmp_root, allow_errors=allow_errors, deadline=deadline)
    if ev_s is None:
        return False, "grade_budget_exhausted" if err_s == "grade_budget_exhausted" else f"sub {err_s}"
    ok = _json_close(strip_volatile(ev_r), strip_volatile(ev_s), rel_tol=1e-3, abs_tol=1e-3)
    return ok, "cad_eval_match" if ok else "cad_eval_mismatch"


def compare_ico(
    ref_ico: Path,
    sub_ico: Path,
    *,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
    deadline: float | None = None,
) -> tuple[bool, str]:
    """Validate ICO containers, decode ALL frames under UID 10002, and compare dimensions and pixels."""
    if deadline is not None and time.monotonic() >= deadline:
        return False, "grade_budget_exhausted"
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
            t = _bound_timeout(60.0, deadline)
            if t is None:
                return False, "grade_budget_exhausted"
            try:
                res = subprocess.run(
                    [*prefix, "convert", f"ico:{p}", str(out_dir / f"{tag}-%02d.png")],
                    capture_output=True, text=True, timeout=t, check=False, **who,
                )
            except subprocess.TimeoutExpired:
                return False, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else f"ico decode {tag} timeout"
            if res.returncode != 0:
                return False, f"ico decode {tag} failed: {res.stderr.strip()[:120]}"

        r_frames = sorted(out_dir.glob("r-*.png"))
        s_frames = sorted(out_dir.glob("s-*.png"))
        if not r_frames:
            return False, "ico produced zero ref frames"
        if len(r_frames) != len(s_frames):
            return False, f"ico frame count mismatch: {len(r_frames)} vs {len(s_frames)}"
        def _group_ico_frames(frames: list[Path]) -> tuple[dict[tuple[int, int], list[Path]] | None, str]:
            grouped: dict[tuple[int, int], list[Path]] = {}
            for fp in frames:
                t = _bound_timeout(30.0, deadline)
                if t is None:
                    return None, "grade_budget_exhausted"
                try:
                    idp = subprocess.run(
                        [*prefix, "identify", "-format", "%w %h", f"png:{fp}"],
                        capture_output=True, text=True, timeout=t, check=False, **who,
                    )
                except subprocess.TimeoutExpired:
                    return None, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else "ico frame identify timeout"
                if idp.returncode != 0:
                    return None, f"ico frame identify failed: {fp.name}"
                toks = idp.stdout.strip().split()
                if len(toks) != 2:
                    return None, f"ico frame dim parse error: {idp.stdout.strip()}"
                dim = (int(toks[0]), int(toks[1]))
                grouped.setdefault(dim, []).append(fp)
            return grouped, "ok"

        r_by_dim, r_derr = _group_ico_frames(r_frames)
        if r_by_dim is None:
            return False, r_derr
        s_by_dim, s_derr = _group_ico_frames(s_frames)
        if s_by_dim is None:
            return False, s_derr
        if r_by_dim.keys() != s_by_dim.keys():
            return False, f"ico frame sizes mismatch: {sorted(r_by_dim)} vs {sorted(s_by_dim)}"
        for dim in sorted(r_by_dim):
            rb, sb = r_by_dim[dim], s_by_dim[dim]
            if len(rb) != len(sb):
                return False, f"ico frame count mismatch for {dim[0]}x{dim[1]}: {len(rb)} vs {len(sb)}"
            for idx, (rf, sf) in enumerate(zip(rb, sb, strict=True), start=1):
                if deadline is not None and time.monotonic() >= deadline:
                    return False, "grade_budget_exhausted"
                ok, why = compare_png(rf, sf, fuzz_pct=2.0, max_diff_ratio=0.005, cmp_root=cmp_root, deadline=deadline)
                if not ok:
                    return False, "grade_budget_exhausted" if why == "grade_budget_exhausted" else f"ico frame {dim[0]}x{dim[1]}#{idx} mismatch: {why}"
        return True, f"ico_frames={len(r_frames)}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


_DXF_FLOAT_CODES = {
    10, 20, 30, 11, 21, 31, 12, 22, 32, 13, 23, 33, 14, 24, 34, 15, 25, 35, 16, 26, 36,
    38, 39, 40, 41, 42, 43, 44, 45, 48, 50, 51, 52, 53, 210, 220, 230,
}
_DXF_TEXT_CODES = {1, 2, 3, 6, 7, 8}
_DXF_INT_CODES = {60, 62, 66, 67, 70, 71, 72, 73, 74, 90, 370, 420, 440}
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
        # Normalize knots to canonical [0, 1] active parameter domain so positive affine reparameterizations match
        # while relative knot shifts are caught with dimensionless precision.
        norm_knots = list(knots)
        if knots:
            if ctrl_cnt > 0 and degree < len(knots) and ctrl_cnt < len(knots):
                u0, u1 = knots[degree], knots[ctrl_cnt]
                if u1 <= u0:
                    u0, u1 = knots[0], knots[-1]
            else:
                u0, u1 = knots[0], knots[-1]
            span = u1 - u0
            if span > 0.0 and math.isfinite(span):
                norm_knots = [(u - u0) / span for u in knots]
        knot_iter = iter(norm_knots)
        norm_non_norm = [(40, next(knot_iter)) if c == 40 else (c, v) for c, v in non_norm]
        nums = [*norm_non_norm, (210, nx), (220, ny), (230, nz)]
    elif etype in ("CIRCLE", "ARC", "POINT", "TEXT", "MTEXT"):
        by_code = {}
        for c, v in non_norm:
            if c in (10, 20, 30, 40, 41, 50, 51, 39) and c in by_code:
                return None, f"{etype} duplicate singleton group code {c}"
            by_code[c] = v
        if etype in ("CIRCLE", "ARC"):
            req_codes = (10, 20, 40) if etype == "CIRCLE" else (10, 20, 40, 50, 51)
            for req in req_codes:
                if req not in by_code:
                    return None, f"{etype} missing required group code {req}"
        if etype == "TEXT":
            texts["7"] = texts.get("7", "STANDARD").strip().upper() or "STANDARD"
            ints.setdefault("71", 0)
            ints.setdefault("72", 0)
            ints.setdefault("73", 0)
        # Emit singleton fields in fixed canonical order regardless of input tag order.
        nums = []
        ordered_keys = (
            (10, 20, 30, 40, 50, 51, 39) if etype == "ARC"
            else (10, 20, 30, 40, 39) if etype == "CIRCLE"
            else (10, 20, 30, 40, 41, 50, 51, 39) if etype == "TEXT"
            else (10, 20, 30, 40, 50, 39) if etype == "MTEXT"
            else (10, 20, 30, 39)
        )
        defaults = (
            {30: 0.0, 39: 0.0, 41: 1.0, 50: 0.0, 51: 0.0} if etype == "TEXT"
            else {30: 0.0, 39: 0.0, 50: 0.0} if etype == "MTEXT"
            else {30: 0.0, 39: 0.0}
        )
        seen_keys: set[int] = set()
        for k in ordered_keys:
            if k in by_code:
                val_k = (by_code[k] % 360.0) if (k == 50 and etype in ("TEXT", "MTEXT")) else by_code[k]
                nums.append((k, val_k))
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
        raw_span = abs(e_p - s_p)
        is_full = (raw_span >= two_pi - 1e-6) or (sw <= 1e-6 and raw_span > math.pi)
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
    # Unify planar 2D classic POLYLINE (not 3D/mesh, constant vertex Z == elev) with canonical LWPOLYLINE (stride 5)
    # so equivalent R12 POLYLINE and R14+ LWPOLYLINE encodings match; keep 3D POLYLINE (stride 6) distinct.
    flags70 = ints.get("70", 0)
    is_2d_planar = (flags70 & (8 | 16 | 64)) == 0
    v_rows: list[tuple[float, float, float, float, float, float]] = []
    for vr in verts_raw:
        for sc in vr.get("subclasses") or ():
            allowed = _DXF_SUBCLASS_ENTITY_TYPES.get(sc)
            if allowed is not None and allowed and "VERTEX" not in allowed:
                return None, f"VERTEX incompatible subclass marker {sc!r}"
        vb = dict(vr["nums"])
        if 10 not in vb or 20 not in vb:
            return None, "POLYLINE VERTEX missing required 10/20 coordinates"
        vz = vb.get(30, elev)
        if not math.isclose(vz, elev, rel_tol=1e-9, abs_tol=1e-9):
            is_2d_planar = False
        v_rows.append((vb[10], vb[20], vz, vb.get(40, def_sw), vb.get(41, def_ew), vb.get(42, 0.0)))
    nums: list[tuple[int, float]] = [(38, elev), (39, thick)]
    if is_2d_planar:
        for vx, vy, _vz, vsw, vew, vb_g in v_rows:
            nums.extend([(10, vx), (20, vy), (40, vsw), (41, vew), (42, vb_g)])
        nums.extend(((210, nx), (220, ny), (230, nz)))
        return {"type": "LWPOLYLINE", "texts": texts, "ints": ints, "nums": nums, "ltscale": ltscale}, None
    for vx, vy, vz, vsw, vew, vb_g in v_rows:
        nums.extend([(10, vx), (20, vy), (30, vz), (40, vsw), (41, vew), (42, vb_g)])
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
            if (
                (60 <= code <= 79)
                or (170 <= code <= 179)
                or (270 <= code <= 289)
                or (370 <= code <= 389)
                or (400 <= code <= 409)
            ) and not (-32768 <= iv <= 32767):
                return {"valid": False, "error": f"DXF 16-bit int overflow {val_s!r} for code {code}"}
            if (
                (90 <= code <= 99)
                or (420 <= code <= 429)
                or (440 <= code <= 459)
            ) and not (-2147483648 <= iv <= 2147483647):
                return {"valid": False, "error": f"DXF 32-bit int overflow {val_s!r} for code {code}"}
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
    measurement_seen_var = 0
    measurement_val_count = 0
    ltscale_global: float = 1.0
    ltscale_seen_var = 0
    ltscale_val_count = 0
    ext_vars: dict[str, set[int]] = {}
    table_rec_subclasses: list[tuple[str, str, list[str]]] = []
    cur_table_rec_subclasses: list[str] = []
    cur_table_rec_name = ""
    cur_table_handle: int | None = None
    cur_table_rec_handle: int | None = None
    cur_table_rec_owners_330: list[int] = []
    table_rec_owner_refs: list[tuple[str, str, int | None, int]] = []
    blkrec_layout_refs: list[tuple[str, int | None, int]] = []
    cur_blkrec_layout_340: int | None = None
    layer_plotstyle_refs: list[tuple[str, int]] = []
    cur_obj_type: str | None = None
    cur_obj_handle: int | None = None
    cur_obj_subclass: str | None = None
    cur_dict_pending_name: str | None = None
    objects_handles: dict[int, str] = {}
    objects_owner_330: dict[int, int] = {}
    dict_entries: dict[int, dict[str, int]] = {}
    dict_default_340: dict[int, int] = {}
    layout_blkrec_ref: dict[int, int] = {}
    ltype_style_refs: list[tuple[str, int]] = []
    style_handles: set[int] = set()
    _DXF_TABLE_REC_SUBCLASSES: dict[str, tuple[str, ...]] = {
        "BLOCK_RECORD": ("AcDbSymbolTableRecord", "AcDbBlockTableRecord"),
        "LAYER": ("AcDbSymbolTableRecord", "AcDbLayerTableRecord"),
        "LTYPE": ("AcDbSymbolTableRecord", "AcDbLinetypeTableRecord"),
        "STYLE": ("AcDbSymbolTableRecord", "AcDbTextStyleTableRecord"),
        "VPORT": ("AcDbSymbolTableRecord", "AcDbViewportTableRecord"),
        "VIEW": ("AcDbSymbolTableRecord", "AcDbViewTableRecord"),
        "UCS": ("AcDbSymbolTableRecord", "AcDbUCSTableRecord"),
        "APPID": ("AcDbSymbolTableRecord", "AcDbRegAppTableRecord"),
        "DIMSTYLE": ("AcDbSymbolTableRecord", "AcDbDimStyleTableRecord"),
    }
    entities: list[dict[str, Any]] = []
    cur_ent: dict[str, Any] | None = None
    cur_poly: dict[str, Any] | None = None
    cur_poly_verts: list[dict[str, Any]] = []
    layers: dict[str, dict[str, Any]] = {}
    cur_layer: dict[str, Any] | None = None
    ltypes: dict[str, dict[str, Any]] = {}
    cur_ltype: dict[str, Any] | None = None
    styles: dict[str, dict[str, Any]] = {}
    cur_style: dict[str, Any] | None = None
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
        nonlocal cur_blkrec_handle, cur_blkrec_name, cur_blkrec_layout_340
        if cur_blkrec_handle is not None and cur_blkrec_name:
            block_record_names[cur_blkrec_handle] = cur_blkrec_name.upper()
        if cur_blkrec_layout_340 is not None:
            blkrec_layout_refs.append((cur_blkrec_name or "", cur_blkrec_handle, cur_blkrec_layout_340))
        cur_blkrec_handle = None
        cur_blkrec_name = None
        cur_blkrec_layout_340 = None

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

    def _flush_table_rec_subclasses() -> str | None:
        nonlocal cur_table_rec_subclasses, cur_table_rec_name, cur_table_rec_handle, cur_table_rec_owners_330
        scs = list(cur_table_rec_subclasses)
        rname = cur_table_rec_name
        rec_h = cur_table_rec_handle
        rec_owners = list(cur_table_rec_owners_330)
        cur_table_rec_subclasses = []
        cur_table_rec_name = ""
        cur_table_rec_handle = None
        cur_table_rec_owners_330 = []
        if cur_table_record == "TABLE":
            allowed_tbl = {"AcDbSymbolTable", "AcDbDimStyleTable"} if cur_table == "DIMSTYLE" else {"AcDbSymbolTable"}
            for sc in scs:
                if sc not in allowed_tbl:
                    return f"TABLE {cur_table!r} incompatible subclass marker {sc!r}"
            table_rec_subclasses.append(("TABLE", cur_table or "", scs))
        elif cur_table_record in _DXF_TABLE_REC_SUBCLASSES:
            req_chain = _DXF_TABLE_REC_SUBCLASSES[cur_table_record]
            for sc in scs:
                if sc not in req_chain:
                    return f"{cur_table_record} {rname!r} incompatible subclass marker {sc!r}"
            if scs:
                pos_sc = 0
                for want_sc in req_chain:
                    found_sc = False
                    while pos_sc < len(scs):
                        if scs[pos_sc] == want_sc:
                            found_sc = True
                            pos_sc += 1
                            break
                        pos_sc += 1
                    if not found_sc:
                        return f"{cur_table_record} {rname!r} missing or out-of-order required subclass marker {want_sc!r} (got {scs!r})"
            table_rec_subclasses.append((cur_table_record, rname, scs))
            if rec_owners:
                if len(rec_owners) > 1:
                    return f"{cur_table_record} {rname!r} has multiple group-330 owner handles"
                oh = rec_owners[0]
                if rec_h is not None and oh == rec_h:
                    return f"{cur_table_record} {rname!r} self-owned handle 330={oh:X}"
                if cur_table_handle is not None and oh != cur_table_handle:
                    return (
                        f"{cur_table_record} {rname!r} owner handle 330={oh:X} "
                        f"does not match containing {cur_table} TABLE handle {cur_table_handle:X}"
                    )
                table_rec_owner_refs.append((cur_table_record, rname, rec_h, oh))
        return None

    def _flush_layer() -> str | None:
        nonlocal cur_layer
        if cur_layer is not None:
            if "plotstyle_390" in cur_layer:
                layer_plotstyle_refs.append((str(cur_layer.get("name", "")), int(cur_layer["plotstyle_390"])))
            if cur_layer.get("name"):
                lname_raw = str(cur_layer["name"])
                lname = lname_raw.upper()
                if lname in layers:
                    cur_layer = None
                    return f"duplicate LAYER definition {lname_raw!r}"
                layers[lname] = {
                    "color": int(cur_layer.get("color", 7)),
                    "true_color": int(cur_layer.get("true_color", -1)),
                    "flags": int(cur_layer.get("flags", 0)),
                    "linetype": str(cur_layer.get("linetype", "CONTINUOUS")).upper(),
                    "lineweight": int(cur_layer.get("lineweight", -3)),
                    "plot": int(cur_layer.get("plot", 1)),
                    "transparency": int(cur_layer.get("transparency", 0x020000FF)),
                }
        cur_layer = None
        return None

    def _flush_ltype() -> str | None:
        nonlocal cur_ltype
        if cur_ltype is not None:
            ltname_raw = str(cur_ltype.get("name", ""))
            ltname = ltname_raw.upper()
            raw_elems = list(cur_ltype.get("elements", []))
            decl = cur_ltype.get("declared_count")
            if decl is not None:
                if decl < 0 or decl != len(raw_elems):
                    cur_ltype = None
                    return f"LTYPE {ltname or ltname_raw!r} declared {decl} dash elements (group 73) but found {len(raw_elems)}"
            elif raw_elems:
                cur_ltype = None
                return f"LTYPE {ltname or ltname_raw!r} has {len(raw_elems)} dash elements without group 73 count"
            norm_elems: list[dict[str, Any]] = []
            for ei, el in enumerate(raw_elems):
                f74 = int(el["flags74"])
                if f74 & 4:
                    if el["shape75"] is None or int(el["shape75"]) <= 0:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} declares embedded shape (74={f74}) without positive group-75 shape number"
                    if el["style340"] is None or int(el["style340"]) == 0:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} declares embedded shape (74={f74}) without group-340 STYLE handle"
                    if el["text9"] is not None:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} mixes embedded shape (74={f74}) with group-9 text"
                    ltype_style_refs.append((ltname or ltname_raw, int(el["style340"])))
                    norm_elems.append({
                        "kind": "shape",
                        "len": float(el["len"]),
                        "flags74": f74,
                        "shape75": int(el["shape75"]),
                        "text9": None,
                        "scale46": float(el["scale46"]),
                        "rot50": float(el["rot50"]),
                        "xoff44": float(el["xoff44"]),
                        "yoff45": float(el["yoff45"]),
                    })
                elif f74 & 2:
                    if el["text9"] is None:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} declares embedded text (74={f74}) without group-9 text string"
                    if el["style340"] is None or int(el["style340"]) == 0:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} declares embedded text (74={f74}) without group-340 STYLE handle"
                    if el["shape75"] is not None and int(el["shape75"]) != 0:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} mixes embedded text (74={f74}) with non-zero group-75 shape number"
                    ltype_style_refs.append((ltname or ltname_raw, int(el["style340"])))
                    norm_elems.append({
                        "kind": "text",
                        "len": float(el["len"]),
                        "flags74": f74,
                        "shape75": None,
                        "text9": str(el["text9"]),
                        "scale46": float(el["scale46"]),
                        "rot50": float(el["rot50"]),
                        "xoff44": float(el["xoff44"]),
                        "yoff45": float(el["yoff45"]),
                    })
                else:
                    if el["shape75"] is not None and int(el["shape75"]) != 0:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} has non-zero group-75 shape number without group-74 bit 4"
                    if el["text9"] is not None:
                        cur_ltype = None
                        return f"LTYPE {ltname or ltname_raw!r} element {ei} has group-9 text without group-74 bit 2"
                    norm_elems.append({"kind": "simple", "len": float(el["len"])})
            if cur_ltype.get("name"):
                if ltname in ltypes:
                    cur_ltype = None
                    return f"duplicate LTYPE definition {ltname_raw!r}"
                ltypes[ltname] = {
                    "length": float(cur_ltype.get("length", 0.0)),
                    "elements": norm_elems,
                }
        cur_ltype = None
        return None

    def _flush_style() -> str | None:
        nonlocal cur_style
        if cur_style is not None and cur_style.get("name"):
            sname_raw = str(cur_style["name"])
            sname = sname_raw.upper()
            if sname in styles:
                cur_style = None
                return f"duplicate STYLE definition {sname_raw!r}"
            styles[sname] = {
                "font": str(cur_style.get("font", "")).upper(),
                "bigfont": str(cur_style.get("bigfont", "")).upper(),
                "height": float(cur_style.get("height", 0.0)),
                "width": float(cur_style.get("width", 1.0)),
                "oblique": float(cur_style.get("oblique", 0.0)),
                "flags": int(cur_style.get("flags", 0)),
                "gen_flags": int(cur_style.get("gen_flags", 0)),
            }
        cur_style = None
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
            tsc_err = _flush_table_rec_subclasses()
            if tsc_err is not None:
                return {"valid": False, "error": tsc_err}
            _flush_blkrec()
            lyerr = _flush_layer()
            if lyerr is not None:
                return {"valid": False, "error": lyerr}
            sterr = _flush_style()
            if sterr is not None:
                return {"valid": False, "error": sterr}
            lterr = _flush_ltype()
            if lterr is not None:
                return {"valid": False, "error": lterr}
            section = None
            in_header_var = None
            in_102_depth = 0
            cur_table_handle = None
            cur_obj_type = None
            cur_obj_handle = None
            cur_obj_subclass = None
            cur_dict_pending_name = None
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
            if section == "TABLES":
                if cur_table_record == "TABLE":
                    if cur_table_handle is not None:
                        return {"valid": False, "error": f"multiple handles on TABLE {cur_table!r}"}
                    cur_table_handle = h_int
                elif cur_table_record is not None:
                    if cur_table_rec_handle is not None:
                        return {"valid": False, "error": f"multiple handles on {cur_table_record}"}
                    cur_table_rec_handle = h_int
                if cur_table == "BLOCK_RECORD" and cur_table_record == "BLOCK_RECORD":
                    block_record_handles.add(h_int)
                    cur_blkrec_handle = h_int
                elif cur_table == "STYLE" and cur_table_record == "STYLE":
                    style_handles.add(h_int)
            elif section == "OBJECTS" and cur_obj_type is not None:
                cur_obj_handle = h_int
                objects_handles[h_int] = cur_obj_type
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
                elif in_header_var == "$MEASUREMENT":
                    measurement_seen_var += 1
                    if measurement_seen_var > 1:
                        return {"valid": False, "error": "duplicate $MEASUREMENT declaration in HEADER"}
                elif in_header_var == "$LTSCALE":
                    ltscale_seen_var += 1
                    if ltscale_seen_var > 1:
                        return {"valid": False, "error": "duplicate $LTSCALE declaration in HEADER"}
                elif in_header_var in ("$EXTMIN", "$EXTMAX"):
                    if in_header_var in ext_vars:
                        return {"valid": False, "error": f"duplicate {in_header_var} declaration in HEADER"}
                    ext_vars[in_header_var] = set()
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
                    iv_u = int(val)
                    if iv_u < 0 or iv_u > 24:
                        return {"valid": False, "error": f"invalid $INSUNITS code {val!r} (expected 0..24)"}
                    insunits = iv_u
                elif in_header_var == "$MEASUREMENT":
                    if code != 70:
                        return {"valid": False, "error": f"unexpected group code {code} under $MEASUREMENT"}
                    measurement_val_count += 1
                    if measurement_val_count > 1:
                        return {"valid": False, "error": "conflicting/duplicate group 70 values under $MEASUREMENT"}
                    iv_m = int(val)
                    if iv_m not in (0, 1):
                        return {"valid": False, "error": f"invalid $MEASUREMENT code {val!r} (expected 0 or 1)"}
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
                elif in_header_var in ("$EXTMIN", "$EXTMAX"):
                    if code not in (10, 20, 30):
                        return {"valid": False, "error": f"unexpected group code {code} under {in_header_var}"}
                    if code in ext_vars[in_header_var]:
                        return {"valid": False, "error": f"duplicate group code {code} under {in_header_var}"}
                    ext_vars[in_header_var].add(code)
            continue
        if section == "TABLES":
            if code == 0:
                tsc_err = _flush_table_rec_subclasses()
                if tsc_err is not None:
                    return {"valid": False, "error": tsc_err}
                _flush_blkrec()
                lyerr = _flush_layer()
                if lyerr is not None:
                    return {"valid": False, "error": lyerr}
                sterr = _flush_style()
                if sterr is not None:
                    return {"valid": False, "error": sterr}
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
                    cur_table_handle = None
                    idx += 1
                elif uv == "ENDTAB":
                    if cur_table is None:
                        return {"valid": False, "error": "unmatched ENDTAB without TABLE"}
                    cur_table = None
                    cur_table_record = None
                    cur_table_handle = None
                elif cur_table is None:
                    return {"valid": False, "error": f"table record {uv!r} outside TABLE/ENDTAB"}
                else:
                    if uv != cur_table:
                        return {"valid": False, "error": f"table record {uv!r} does not match containing TABLE {cur_table!r}"}
                    cur_table_record = uv
                    if uv == "LAYER":
                        cur_layer = {"_seen": set()}
                    elif uv == "LTYPE":
                        cur_ltype = {"elements": [], "_seen": set()}
                    elif uv == "STYLE":
                        cur_style = {"_seen": set()}
                continue
            if code == 100 and in_102_depth == 0:
                cur_table_rec_subclasses.append(val)
            elif code == 2 and in_102_depth == 0 and cur_table_record != "TABLE":
                cur_table_rec_name = val.strip()
            elif code == 330 and in_102_depth == 0:
                oh = int(val, 16)
                if cur_table_record == "TABLE":
                    if oh != 0:
                        if cur_table_handle is not None and oh == cur_table_handle:
                            return {"valid": False, "error": f"TABLE {cur_table!r} self-owned handle 330={oh:X}"}
                        table_rec_owner_refs.append(("TABLE", cur_table or "", cur_table_handle, oh))
                elif cur_table_record is not None:
                    if oh == 0:
                        return {"valid": False, "error": f"{cur_table_record} null owner handle 330=0"}
                    cur_table_rec_owners_330.append(oh)
            if cur_table == "BLOCK_RECORD" and cur_table_record == "BLOCK_RECORD" and in_102_depth == 0:
                if code == 2:
                    if cur_blkrec_name is not None:
                        return {"valid": False, "error": f"BLOCK_RECORD {cur_blkrec_name!r} duplicate group 2 name"}
                    cur_blkrec_name = val.strip()
                elif code == 340:
                    if cur_blkrec_layout_340 is not None:
                        return {"valid": False, "error": f"BLOCK_RECORD {cur_blkrec_name or ''!r} duplicate group 340 layout pointer"}
                    h340_br = int(val, 16)
                    if h340_br != 0:
                        cur_blkrec_layout_340 = h340_br
            if cur_layer is not None and in_102_depth == 0:
                if code in (2, 6, 62, 70, 290, 370, 390, 420, 440):
                    if code in cur_layer["_seen"]:
                        return {"valid": False, "error": f"LAYER {cur_layer.get('name', '')!r} duplicate singleton group {code}"}
                    cur_layer["_seen"].add(code)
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
                elif code == 390:
                    h390 = int(val, 16)
                    if h390 == 0:
                        return {"valid": False, "error": f"LAYER {cur_layer.get('name', '')!r} null plot-style handle 390=0"}
                    cur_layer["plotstyle_390"] = h390
                elif code == 420:
                    cur_layer["true_color"] = int(val)
                elif code == 440:
                    cur_layer["transparency"] = int(val)
            elif cur_ltype is not None and in_102_depth == 0:
                if code in (2, 40, 73):
                    if code in cur_ltype["_seen"]:
                        return {"valid": False, "error": f"LTYPE {cur_ltype.get('name', '')!r} duplicate singleton group {code}"}
                    cur_ltype["_seen"].add(code)
                if code == 2:
                    cur_ltype["name"] = val
                elif code == 40:
                    cur_ltype["length"] = float(val)
                elif code == 49:
                    cur_ltype["elements"].append({
                        "len": float(val),
                        "flags74": 0,
                        "has_74": False,
                        "shape75": None,
                        "style340": None,
                        "text9": None,
                        "scale46": 1.0,
                        "rot50": 0.0,
                        "xoff44": 0.0,
                        "yoff45": 0.0,
                    })
                elif code == 73:
                    cur_ltype["declared_count"] = int(val)
                elif code in (74, 75, 340, 46, 50, 44, 45, 9):
                    if not cur_ltype["elements"]:
                        return {"valid": False, "error": f"LTYPE {cur_ltype.get('name', '')!r} element group {code} before group 49"}
                    cur_el = cur_ltype["elements"][-1]
                    if code == 74:
                        if cur_el["has_74"]:
                            return {"valid": False, "error": f"LTYPE {cur_ltype.get('name', '')!r} duplicate group 74 on element"}
                        iv74 = int(val)
                        if iv74 < 0 or iv74 > 7 or (iv74 & 6) == 6:
                            return {"valid": False, "error": f"LTYPE {cur_ltype.get('name', '')!r} invalid complex element flags 74={val!r}"}
                        cur_el["flags74"] = iv74
                        cur_el["has_74"] = True
                    elif code == 75:
                        cur_el["shape75"] = int(val)
                    elif code == 340:
                        h340 = int(val, 16)
                        if h340 == 0:
                            return {"valid": False, "error": f"LTYPE {cur_ltype.get('name', '')!r} null group-340 STYLE handle"}
                        cur_el["style340"] = h340
                    elif code == 9:
                        cur_el["text9"] = val
                    elif code == 46:
                        cur_el["scale46"] = float(val)
                    elif code == 50:
                        cur_el["rot50"] = float(val)
                    elif code == 44:
                        cur_el["xoff44"] = float(val)
                    elif code == 45:
                        cur_el["yoff45"] = float(val)
            elif cur_style is not None and in_102_depth == 0:
                if code == 2:
                    if 2 in cur_style["_seen"]:
                        return {"valid": False, "error": f"STYLE {cur_style.get('name', '')!r} duplicate singleton group 2"}
                    cur_style["_seen"].add(2)
                    cur_style["name"] = val
                elif code == 3:
                    cur_style["font"] = val
                elif code == 4:
                    cur_style["bigfont"] = val
                elif code == 40:
                    cur_style["height"] = float(val)
                elif code == 41:
                    cur_style["width"] = float(val)
                elif code == 50:
                    cur_style["oblique"] = float(val)
                elif code == 70:
                    cur_style["flags"] = int(val)
                elif code == 71:
                    cur_style["gen_flags"] = int(val)
            continue
        if section == "OBJECTS":
            if code == 0:
                cur_obj_type = val.upper()
                cur_obj_handle = None
                cur_obj_subclass = None
                cur_dict_pending_name = None
                continue
            if cur_obj_handle is not None and in_102_depth == 0:
                if code == 100:
                    cur_obj_subclass = val.strip()
                elif code == 330:
                    oh_obj = int(val, 16)
                    if cur_obj_type == "LAYOUT" and cur_obj_subclass == "AcDbLayout":
                        if oh_obj != 0:
                            layout_blkrec_ref[cur_obj_handle] = oh_obj
                    elif cur_obj_handle not in objects_owner_330:
                        objects_owner_330[cur_obj_handle] = oh_obj
                elif cur_obj_type in ("DICTIONARY", "ACDBDICTIONARYWDFLT"):
                    if code == 3:
                        cur_dict_pending_name = val.strip()
                    elif code in (350, 360) and cur_dict_pending_name is not None:
                        dict_entries.setdefault(cur_obj_handle, {})[cur_dict_pending_name.upper()] = int(val, 16)
                        cur_dict_pending_name = None
                    elif code == 340:
                        dict_default_340[cur_obj_handle] = int(val, 16)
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
            if code == 390:
                if "plotstyle_390" in target_blk_ent:
                    return {"valid": False, "error": f"block {target_blk_ent['type']} duplicate group-390 plot-style handle"}
                h390_be = int(val, 16)
                if h390_be == 0:
                    return {"valid": False, "error": f"block {target_blk_ent['type']} null plot-style handle 390=0"}
                target_blk_ent["plotstyle_390"] = h390_be
                layer_plotstyle_refs.append((f"BLOCK:{target_blk_ent['type']}", h390_be))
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
            if code == 390:
                if "plotstyle_390" in target_ent:
                    return {"valid": False, "error": f"entity {target_ent['type']} duplicate group-390 plot-style handle"}
                h390_e = int(val, 16)
                if h390_e == 0:
                    return {"valid": False, "error": f"entity {target_ent['type']} null plot-style handle 390=0"}
                target_ent["plotstyle_390"] = h390_e
                layer_plotstyle_refs.append((f"ENTITY:{target_ent['type']}", h390_e))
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
    lyerr = _flush_layer()
    if lyerr is not None:
        return {"valid": False, "error": lyerr}
    _flush_style()
    lterr = _flush_ltype()
    if lterr is not None:
        return {"valid": False, "error": lterr}
    if insunits_seen_var > 0 and insunits_val_count == 0:
        return {"valid": False, "error": "$INSUNITS declared without group 70 value"}
    if measurement_seen_var > 0 and measurement_val_count == 0:
        return {"valid": False, "error": "$MEASUREMENT declared without group 70 value"}
    if ltscale_seen_var > 0 and ltscale_val_count == 0:
        return {"valid": False, "error": "$LTSCALE declared without group 40 value"}
    for ext_k, ext_codes in ext_vars.items():
        if 10 not in ext_codes or 20 not in ext_codes:
            return {"valid": False, "error": f"{ext_k} missing required 10/20 coordinates (got {sorted(ext_codes)})"}
    if acadver_rank >= 15:
        for rec_kind, rname_raw, scs in table_rec_subclasses:
            req_chain = ("AcDbSymbolTable",) if rec_kind == "TABLE" else _DXF_TABLE_REC_SUBCLASSES[rec_kind]
            pos_sc = 0
            for want_sc in req_chain:
                found_sc = False
                while pos_sc < len(scs):
                    if scs[pos_sc] == want_sc:
                        found_sc = True
                        pos_sc += 1
                        break
                    pos_sc += 1
                if not found_sc:
                    return {"valid": False, "error": f"{rec_kind} {rname_raw!r} in {acadver_val} missing required subclass marker {want_sc!r} (got {scs!r})"}
    for ltname_ref, h340 in ltype_style_refs:
        if h340 not in seen_handles or (style_handles and h340 not in style_handles):
            return {"valid": False, "error": f"LTYPE {ltname_ref!r} complex element group-340 handle {h340:X} is not a defined STYLE"}
    for rec_t, rname_o, self_h, oh in table_rec_owner_refs:
        if oh not in seen_handles:
            return {"valid": False, "error": f"{rec_t} {rname_o!r} dangling owner handle 330={oh:X}"}
        if self_h is not None and oh == self_h:
            return {"valid": False, "error": f"{rec_t} {rname_o!r} self-owned handle 330={oh:X}"}
    # Identify the ACAD_PLOTSTYLENAME dictionary handle (if declared in OBJECTS) so LAYER 390 cannot point to other dictionaries.
    plotstyle_dict_handles: set[int] = set()
    for _dh, dmap in dict_entries.items():
        if "ACAD_PLOTSTYLENAME" in dmap:
            plotstyle_dict_handles.add(dmap["ACAD_PLOTSTYLENAME"])
    for lname_ps, h390 in layer_plotstyle_refs:
        if h390 not in seen_handles:
            return {"valid": False, "error": f"LAYER {lname_ps!r} dangling plot-style handle 390={h390:X}"}
        if objects_handles:
            ot = objects_handles.get(h390)
            if ot not in ("ACDBPLACEHOLDER", "PLACEHOLDER", "PLOTSTYLE"):
                return {
                    "valid": False,
                    "error": f"LAYER {lname_ps!r} group-390 handle {h390:X} points to {ot or 'NON-OBJECT'} (expected plot-style entry object)",
                }
            if plotstyle_dict_handles:
                in_ps_dict = (objects_owner_330.get(h390) in plotstyle_dict_handles) or any(
                    (h390 in dict_entries.get(pdh, {}).values()) or (dict_default_340.get(pdh) == h390)
                    for pdh in plotstyle_dict_handles
                )
                if not in_ps_dict:
                    return {
                        "valid": False,
                        "error": f"LAYER {lname_ps!r} group-390 handle {h390:X} does not belong to ACAD_PLOTSTYLENAME dictionary",
                    }
    for bname_lo, br_h, h340 in blkrec_layout_refs:
        if br_h is not None and h340 == br_h:
            return {"valid": False, "error": f"BLOCK_RECORD {bname_lo!r} self-referencing layout handle 340={h340:X}"}
        if h340 not in seen_handles:
            return {"valid": False, "error": f"BLOCK_RECORD {bname_lo!r} dangling layout handle 340={h340:X}"}
        if objects_handles:
            ot = objects_handles.get(h340)
            if ot != "LAYOUT":
                return {
                    "valid": False,
                    "error": f"BLOCK_RECORD {bname_lo!r} group-340 handle {h340:X} points to {ot or 'NON-OBJECT'} (expected LAYOUT)",
                }
            back_br = layout_blkrec_ref.get(h340)
            if back_br is not None and br_h is not None and back_br != br_h:
                return {
                    "valid": False,
                    "error": f"BLOCK_RECORD {bname_lo!r} handle {br_h:X} layout 340={h340:X} points back to mismatched BLOCK_RECORD {back_br:X}",
                }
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

    # Expand INSERT entities against parsed BLOCKS (with full OCS frame, elevation, anisotropic bulge->ellipse, visibility, and color inheritance).
    def _xform_xy(
        x: float,
        y: float,
        z: float,
        base: list[float],
        ins: tuple[float, float, float],
        sc: tuple[float, float, float],
        rot_deg: float,
        ins_n: tuple[float, float, float] = (0.0, 0.0, 1.0),
    ) -> tuple[float, float, float]:
        lx, ly, lz = (x - base[0]) * sc[0], (y - base[1]) * sc[1], (z - base[2]) * sc[2]
        rad = math.radians(rot_deg)
        ca, sa = math.cos(rad), math.sin(rad)
        ox = ins[0] + lx * ca - ly * sa
        oy = ins[1] + lx * sa + ly * ca
        oz = ins[2] + lz
        return _dxf_ocs_to_wcs(ox, oy, oz, ins_n[0], ins_n[1], ins_n[2])

    def _xform_norm(
        nums_list: list[tuple[int, float]],
        ins_n: tuple[float, float, float],
    ) -> list[tuple[int, float]]:
        if abs(ins_n[0]) <= 1e-12 and abs(ins_n[1]) <= 1e-12 and abs(ins_n[2] - 1.0) <= 1e-12:
            return nums_list
        by_c = dict(nums_list)
        ex, ey, ez = by_c.get(210, 0.0), by_c.get(220, 0.0), by_c.get(230, 1.0)
        wx, wy, wz = _dxf_ocs_to_wcs(ex, ey, ez, ins_n[0], ins_n[1], ins_n[2])
        nlen = math.hypot(wx, wy, wz)
        if nlen > 1e-12:
            wx, wy, wz = wx / nlen, wy / nlen, wz / nlen
        return [
            (c, wx if c == 210 else wy if c == 220 else wz if c == 230 else v)
            for c, v in nums_list
        ]

    def _transform_dxf_entity(
        ent: dict[str, Any],
        base: list[float],
        ins: tuple[float, float, float],
        sc: tuple[float, float, float],
        rot_deg: float,
        parent_layer: str,
        parent_hidden: bool = False,
        parent_color: int = 256,
        parent_true_color: int = -1,
        ins_n: tuple[float, float, float] = (0.0, 0.0, 1.0),
        parent_space67: int = 0,
        parent_ltype: str = "BYLAYER",
        parent_transp: int = 0,
        parent_lw: int = -1,
    ) -> list[dict[str, Any]]:
        et = ent["type"]
        txts = dict(ent["texts"])
        if txts.get("8", "0") == "0" and parent_layer:
            txts["8"] = parent_layer
        if txts.get("6", "BYLAYER").strip().upper() == "BYBLOCK":
            txts["6"] = parent_ltype
        ints = dict(ent["ints"])
        ints["67"] = parent_space67
        if parent_hidden:
            ints["60"] = 1
        if ints.get("62", 256) == 0:
            ints["62"] = parent_color
            if parent_true_color != -1:
                ints["420"] = parent_true_color
        if ints.get("440", 0) == 0x01000000:
            ints["440"] = parent_transp
        if ints.get("370", -1) == -2:
            ints["370"] = parent_lw
        nums = list(ent["nums"])
        if et == "LINE" and len(nums) >= 7:
            p0 = _xform_xy(nums[0][1], nums[1][1], nums[2][1], base, ins, sc, rot_deg, ins_n)
            p1 = _xform_xy(nums[3][1], nums[4][1], nums[5][1], base, ins, sc, rot_deg, ins_n)
            nums = [(10, p0[0]), (20, p0[1]), (30, p0[2]), (11, p1[0]), (21, p1[1]), (31, p1[2]), *nums[6:]]
        elif et in ("CIRCLE", "ARC") and len(nums) >= 4:
            c0 = _xform_xy(nums[0][1], nums[1][1], nums[2][1], base, ins, sc, rot_deg, ins_n)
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
                        (39, by_n.get(39, 0.0)),
                        (210, by_n.get(210, 0.0)), (220, by_n.get(220, 0.0)), (230, by_n.get(230, 1.0)),
                    ],
                    "ltscale": ent.get("ltscale", 1.0),
                }
                return _transform_dxf_entity(
                    ell_ent, base, ins, sc, rot_deg, parent_layer,
                    parent_hidden=parent_hidden, parent_color=parent_color, parent_true_color=parent_true_color,
                    ins_n=ins_n, parent_space67=parent_space67, parent_ltype=parent_ltype, parent_transp=parent_transp, parent_lw=parent_lw,
                )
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
            nums = _xform_norm(new_n, ins_n)
        elif et in ("LWPOLYLINE", "POLYLINE"):
            stride = 6 if et == "POLYLINE" else 5
            n_v = ints.get("90", 0)
            if len(nums) >= 2 + stride * n_v:
                elev = nums[0][1]
                closed = (ints.get("70", 0) & 1) != 0
                seg_cnt = n_v if (closed and n_v >= 2) else max(0, n_v - 1)
                bulge_idx = 5 if stride == 6 else 4
                has_bulge = any(abs(nums[2 + stride * vi + bulge_idx][1]) > 1e-9 for vi in range(seg_cnt))
                if has_bulge and not math.isclose(abs(sc[0]), abs(sc[1]), rel_tol=1e-6, abs_tol=1e-9):
                    # Non-uniformly scaled circular bulge segments become elliptical arcs: decompose exactly!
                    by_n = dict(nums)
                    base_ints = {k: ints[k] for k in ("60", "67", "62", "370", "420") if k in ints}
                    seg_out: list[dict[str, Any]] = []
                    for vi in range(seg_cnt):
                        off0 = 2 + stride * vi
                        off1 = 2 + stride * ((vi + 1) % n_v)
                        x0, y0 = nums[off0][1], nums[off0 + 1][1]
                        z0 = nums[off0 + 2][1] if stride == 6 else elev
                        x1, y1 = nums[off1][1], nums[off1 + 1][1]
                        z1 = nums[off1 + 2][1] if stride == 6 else elev
                        bulge = nums[off0 + bulge_idx][1]
                        dx, dy = x1 - x0, y1 - y0
                        chord = math.hypot(dx, dy)
                        if abs(bulge) <= 1e-9 or chord <= 1e-12:
                            ln_ent = {
                                "type": "LINE",
                                "texts": dict(txts),
                                "ints": dict(base_ints),
                                "nums": [
                                    (10, x0), (20, y0), (30, z0),
                                    (11, x1), (21, y1), (31, z1),
                                    (39, nums[1][1]),
                                    (210, by_n.get(210, 0.0)), (220, by_n.get(220, 0.0)), (230, by_n.get(230, 1.0)),
                                ],
                                "ltscale": ent.get("ltscale", 1.0),
                            }
                            seg_out.extend(
                                _transform_dxf_entity(
                                    ln_ent, base, ins, sc, rot_deg, parent_layer,
                                    parent_hidden=parent_hidden, parent_color=parent_color, parent_true_color=parent_true_color,
                                    ins_n=ins_n, parent_space67=parent_space67, parent_ltype=parent_ltype,
                                )
                            )
                        else:
                            # Exact arc center & radius from (p0, p1, bulge = tan(theta/4))
                            h_c = 0.5 * chord * (1.0 - bulge * bulge) / (2.0 * bulge)
                            nx_l, ny_l = -dy / chord, dx / chord
                            acx = 0.5 * (x0 + x1) + h_c * nx_l
                            acy = 0.5 * (y0 + y1) + h_c * ny_l
                            rad_arc = math.hypot(x0 - acx, y0 - acy)
                            two_pi = 2.0 * math.pi
                            a0 = math.atan2(y0 - acy, x0 - acx) % two_pi
                            a1 = math.atan2(y1 - acy, x1 - acx) % two_pi
                            s_in, e_in = (a0, a1) if bulge > 0 else (a1, a0)
                            ell_seg = {
                                "type": "ELLIPSE",
                                "texts": dict(txts),
                                "ints": dict(base_ints),
                                "nums": [
                                    (10, acx), (20, acy), (30, z0),
                                    (11, rad_arc), (21, 0.0), (31, 0.0),
                                    (40, 1.0), (41, s_in), (42, e_in),
                                    (210, by_n.get(210, 0.0)), (220, by_n.get(220, 0.0)), (230, by_n.get(230, 1.0)),
                                ],
                                "ltscale": ent.get("ltscale", 1.0),
                            }
                            seg_out.extend(
                                _transform_dxf_entity(
                                    ell_seg, base, ins, sc, rot_deg, parent_layer,
                                    parent_hidden=parent_hidden, parent_color=parent_color, parent_true_color=parent_true_color,
                                    ins_n=ins_n, parent_space67=parent_space67, parent_ltype=parent_ltype,
                                )
                            )
                    return seg_out
                new_n = list(nums)
                if stride == 5:
                    _, _, new_elev = _xform_xy(0.0, 0.0, elev, base, ins, sc, rot_deg, ins_n)
                    new_n[0] = (38, new_elev)
                for vi in range(n_v):
                    off = 2 + stride * vi
                    vz = nums[off + 2][1] if stride == 6 else elev
                    px, py, pz = _xform_xy(nums[off][1], nums[off + 1][1], vz, base, ins, sc, rot_deg, ins_n)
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
                nums = _xform_norm(new_n, ins_n)
        elif et == "ELLIPSE":
            by_c = dict(nums)
            new_n = list(nums)
            if 10 in by_c and 20 in by_c:
                c0 = _xform_xy(by_c[10], by_c[20], by_c.get(30, 0.0), base, ins, sc, rot_deg, ins_n)
                new_n = [
                    (c, c0[0] if c == 10 else c0[1] if c == 20 else c0[2] if c == 30 else v)
                    for c, v in new_n
                ]
            if 11 in by_c and 21 in by_c:
                # Transform BOTH complete 3D major axis u and minor axis v = ratio * (N_ent x u) through scale, rotation,
                # and INSERT OCS->WCS frame; eigendecompose in an orthonormal 3D basis of the transformed ellipse plane
                # so tilted 3D insertions (e.g. normal=(0,1,0)) preserve exact minor radius, major axis, and arc sweep!
                two_pi = 2.0 * math.pi
                rad = math.radians(rot_deg)
                ca, sa = math.cos(rad), math.sin(rad)
                ux, uy, uz = by_c[11], by_c[21], by_c.get(31, 0.0)
                ratio_in = by_c.get(40, 1.0)
                enx, eny, enz = by_c.get(210, 0.0), by_c.get(220, 0.0), by_c.get(230, 1.0)
                vx = ratio_in * (eny * uz - enz * uy)
                vy = ratio_in * (enz * ux - enx * uz)
                vz = ratio_in * (enx * uy - eny * ux)

                def _lin_3d(ax: float, ay: float, az: float) -> tuple[float, float, float]:
                    sx, sy, sz = ax * sc[0], ay * sc[1], az * sc[2]
                    rx, ry = sx * ca - sy * sa, sx * sa + sy * ca
                    if abs(ins_n[0]) <= 1e-12 and abs(ins_n[1]) <= 1e-12 and abs(ins_n[2] - 1.0) <= 1e-12:
                        return (rx, ry, sz)
                    return _dxf_ocs_to_wcs(rx, ry, sz, ins_n[0], ins_n[1], ins_n[2])

                U = _lin_3d(ux, uy, uz)
                V = _lin_3d(vx, vy, vz)
                # Build orthonormal basis (B1, B2) spanning the 3D plane of (U, V)
                u_nrm = math.hypot(*U)
                v_nrm = math.hypot(*V)
                nx_p = U[1] * V[2] - U[2] * V[1]
                ny_p = U[2] * V[0] - U[0] * V[2]
                nz_p = U[0] * V[1] - U[1] * V[0]
                n_p_len = math.hypot(nx_p, ny_p, nz_p)
                if n_p_len > 1e-12:
                    Np = (nx_p / n_p_len, ny_p / n_p_len, nz_p / n_p_len)
                else:
                    w_n = _dxf_ocs_to_wcs(enx, eny, enz, ins_n[0], ins_n[1], ins_n[2])
                    wl = math.hypot(*w_n)
                    Np = (w_n[0] / wl, w_n[1] / wl, w_n[2] / wl) if wl > 1e-12 else (0.0, 0.0, 1.0)
                if u_nrm > 1e-12:
                    B1 = (U[0] / u_nrm, U[1] / u_nrm, U[2] / u_nrm)
                elif v_nrm > 1e-12:
                    B1 = (V[0] / v_nrm, V[1] / v_nrm, V[2] / v_nrm)
                else:
                    B1 = (1.0, 0.0, 0.0)
                B2 = (
                    Np[1] * B1[2] - Np[2] * B1[1],
                    Np[2] * B1[0] - Np[0] * B1[2],
                    Np[0] * B1[1] - Np[1] * B1[0],
                )
                u1 = U[0] * B1[0] + U[1] * B1[1] + U[2] * B1[2]
                u2 = U[0] * B2[0] + U[1] * B2[1] + U[2] * B2[2]
                v1 = V[0] * B1[0] + V[1] * B1[1] + V[2] * B1[2]
                v2 = V[0] * B2[0] + V[1] * B2[1] + V[2] * B2[2]
                # Exact canonical semi-axes (a >= b) from 2x2 covariance M M^T in the (B1, B2) ellipse plane
                m11 = u1 * u1 + v1 * v1
                m22 = u2 * u2 + v2 * v2
                m12 = u1 * u2 + v1 * v2
                tr = m11 + m22
                disc = math.hypot(m11 - m22, 2.0 * m12)
                a_len = math.sqrt(max(0.0, 0.5 * (tr + disc)))
                b_len = math.sqrt(max(0.0, 0.5 * (tr - disc)))
                phi = 0.5 * math.atan2(2.0 * m12, m11 - m22)
                cp_e, sp_e = math.cos(phi), math.sin(phi)
                E1 = (cp_e * B1[0] + sp_e * B2[0], cp_e * B1[1] + sp_e * B2[1], cp_e * B1[2] + sp_e * B2[2])
                E2 = (-sp_e * B1[0] + cp_e * B2[0], -sp_e * B1[1] + cp_e * B2[1], -sp_e * B1[2] + cp_e * B2[2])
                # Deterministic sign canonicalization of E1 (matches 2D rule when E1z == 0)
                if (
                    E1[1] < -1e-12
                    or (abs(E1[1]) <= 1e-12 and E1[0] < -1e-12)
                    or (abs(E1[1]) <= 1e-12 and abs(E1[0]) <= 1e-12 and E1[2] < 0.0)
                ):
                    E1 = (-E1[0], -E1[1], -E1[2])
                    E2 = (-E2[0], -E2[1], -E2[2])
                # Align E2 with the transformed entity plane normal (keeping CCW parameter sweep around +N_xformed)
                w_n = _dxf_ocs_to_wcs(enx, eny, enz, ins_n[0], ins_n[1], ins_n[2])
                wl = math.hypot(*w_n)
                N_xformed = (w_n[0] / wl, w_n[1] / wl, w_n[2] / wl) if wl > 1e-12 else Np
                if (Np[0] * N_xformed[0] + Np[1] * N_xformed[1] + Np[2] * N_xformed[2]) < 0.0:
                    E2 = (-E2[0], -E2[1], -E2[2])
                new_mx, new_my, new_mz = a_len * E1[0], a_len * E1[1], a_len * E1[2]
                new_ratio = (b_len / a_len) if a_len > 1e-12 else 0.0

                s_in = by_c.get(41, 0.0)
                e_in = by_c.get(42, two_pi)
                sw_in = (e_in - s_in) % two_pi
                raw_span_in = abs(e_in - s_in)
                is_full = (raw_span_in >= two_pi - 1e-6) or (sw_in <= 1e-6 and raw_span_in > math.pi)
                if is_full or a_len <= 1e-12 or b_len <= 1e-12:
                    ns_p, ne_p = 0.0, two_pi
                else:
                    def _proj_theta(t_param: float) -> float:
                        ct, st = math.cos(t_param), math.sin(t_param)
                        px = U[0] * ct + V[0] * st
                        py = U[1] * ct + V[1] * st
                        pz = U[2] * ct + V[2] * st
                        cx_b = (px * E1[0] + py * E1[1] + pz * E1[2]) / a_len
                        cy_b = (px * E2[0] + py * E2[1] + pz * E2[2]) / b_len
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
                        new_mx if c == 11 else new_my if c == 21 else new_mz if c == 31
                        else new_ratio if c == 40 else ns_p if c == 41 else ne_p if c == 42
                        else (v * abs(sc[2])) if c == 39 else v,
                    )
                    for c, v in new_n
                ]
            nums = _xform_norm(new_n, ins_n)
        elif et in ("TEXT", "MTEXT", "POINT", "DIMENSION"):
            by_c = dict(nums)
            new_n = list(nums)
            # Transform coordinate triples (10/20/30, 11/21/31, 13/23/33, 14/24/34, 15/25/35, 16/26/36)
            for cx, cy, cz in ((10, 20, 30), (11, 21, 31), (13, 23, 33), (14, 24, 34), (15, 25, 35), (16, 26, 36)):
                if cx in by_c and cy in by_c:
                    pt = _xform_xy(by_c[cx], by_c[cy], by_c.get(cz, 0.0), base, ins, sc, rot_deg, ins_n)
                    new_n = [
                        (c, pt[0] if c == cx else pt[1] if c == cy else pt[2] if c == cz else v)
                        for c, v in new_n
                    ]
            if et in ("TEXT", "MTEXT"):
                # Transform text baseline & height vectors through full INSERT scale+rotation so anisotropic
                # scaling updates effective height (40), width factor (41), rotation (50), and obliqueness (51).
                if not any(c == 50 for c, _ in new_n):
                    new_n.append((50, 0.0))
                if et == "TEXT":
                    if not any(c == 41 for c, _ in new_n):
                        new_n.append((41, 1.0))
                    if not any(c == 51 for c, _ in new_n):
                        new_n.append((51, 0.0))
                cur_map = dict(new_n)
                h_in = cur_map.get(40, 1.0)
                w_in = cur_map.get(41, 1.0)
                th_in = math.radians(cur_map.get(50, 0.0))
                obl_in = math.radians(cur_map.get(51, 0.0))
                rad_i = math.radians(rot_deg)
                ca_i, sa_i = math.cos(rad_i), math.sin(rad_i)
                # Local baseline vector (length w_in) and up vector (height h_in, sheared by obl_in)
                bx_l, by_l = w_in * math.cos(th_in), w_in * math.sin(th_in)
                tan_o = math.tan(obl_in) if abs(math.cos(obl_in)) > 1e-6 else 0.0
                ux_l = h_in * (-math.sin(th_in) + tan_o * math.cos(th_in))
                uy_l = h_in * (math.cos(th_in) + tan_o * math.sin(th_in))
                tbx = (bx_l * sc[0]) * ca_i - (by_l * sc[1]) * sa_i
                tby = (bx_l * sc[0]) * sa_i + (by_l * sc[1]) * ca_i
                tux = (ux_l * sc[0]) * ca_i - (uy_l * sc[1]) * sa_i
                tuy = (ux_l * sc[0]) * sa_i + (uy_l * sc[1]) * ca_i
                tb_len = math.hypot(tbx, tby)
                if tb_len > 1e-12:
                    new_rot = math.degrees(math.atan2(tby, tbx)) % 360.0
                    bux, buy = tbx / tb_len, tby / tb_len
                    # Perpendicular height along left normal (-buy, bux)
                    new_h = abs(-buy * tux + bux * tuy)
                    new_w = (tb_len / (new_h / h_in)) if (abs(h_in) > 1e-12 and new_h > 1e-12) else tb_len
                    shear_p = bux * tux + buy * tuy
                    new_obl = math.degrees(math.atan2(shear_p, new_h)) if new_h > 1e-12 else cur_map.get(51, 0.0)
                else:
                    new_rot = (cur_map.get(50, 0.0) + rot_deg) % 360.0
                    new_h = abs(h_in * sc[1])
                    new_w = w_in
                    new_obl = cur_map.get(51, 0.0)
                new_n = [
                    (
                        c,
                        new_h if c == 40
                        else new_w if c == 41
                        else new_rot if c == 50
                        else new_obl if c == 51
                        else v,
                    )
                    for c, v in new_n
                ]
                if sc[0] < 0:
                    ints["mirror_x"] = ints.get("mirror_x", 0) ^ 1
                if sc[1] < 0:
                    ints["mirror_y"] = ints.get("mirror_y", 0) ^ 1
            nums = _xform_norm(new_n, ins_n)
        else:
            # Generic fallback for SPLINE or other entities with sequential (10,20[,30]) / (11,21[,31]) points
            new_n = list(nums)
            ti = 0
            while ti < len(new_n):
                c0 = new_n[ti][0]
                if c0 in (10, 11) and ti + 1 < len(new_n) and new_n[ti + 1][0] == c0 + 10:
                    has_z = ti + 2 < len(new_n) and new_n[ti + 2][0] == c0 + 20
                    zv = new_n[ti + 2][1] if has_z else 0.0
                    pt = _xform_xy(new_n[ti][1], new_n[ti + 1][1], zv, base, ins, sc, rot_deg, ins_n)
                    new_n[ti] = (c0, pt[0])
                    new_n[ti + 1] = (c0 + 10, pt[1])
                    if has_z:
                        new_n[ti + 2] = (c0 + 20, pt[2])
                        ti += 3
                    else:
                        ti += 2
                else:
                    ti += 1
            nums = _xform_norm(new_n, ins_n)
        return [{"type": et, "texts": txts, "ints": ints, "nums": nums, "ltscale": ent.get("ltscale", 1.0)}]

    def _expand_inserts(ents: list[dict[str, Any]], visiting: set[str]) -> tuple[list[dict[str, Any]] | None, str | None]:
        out_ents: list[dict[str, Any]] = []
        for e in ents:
            if e["type"] == "DIMENSION":
                dim_bname = e["texts"].get("2", "").strip().upper()
                if dim_bname:
                    if dim_bname not in blocks:
                        return None, f"DIMENSION references missing block {dim_bname!r}"
                    if dim_bname in visiting:
                        return None, f"cyclic DIMENSION block reference {dim_bname!r}"
                    e_clean = {
                        "type": e["type"],
                        "texts": dict(e["texts"]),
                        "ints": dict(e["ints"]),
                        "nums": list(e["nums"]),
                        "ltscale": e.get("ltscale", 1.0),
                    }
                    if dim_bname.startswith("*D"):
                        e_clean["texts"]["2"] = "<DIM_BLOCK>"
                    out_ents.append(e_clean)
                    blk = blocks[dim_bname]
                    p_layer = e["texts"].get("8", "0").upper()
                    p_hidden = e["ints"].get("60", 0) != 0
                    p_color = int(e["ints"].get("62", 256))
                    p_true_color = int(e["ints"].get("420", -1))
                    p_space67 = int(e["ints"].get("67", 0))
                    raw_p_tr = int(e["ints"].get("440", 0))
                    p_transp = raw_p_tr if ((raw_p_tr & 0xFF000000) == 0x02000000 or raw_p_tr == 0x01000000) else int(layers.get(p_layer, {}).get("transparency", 0x020000FF))
                    raw_p_lw = int(e["ints"].get("370", -1))
                    p_lw = int(layers.get(p_layer, {}).get("lineweight", -3)) if raw_p_lw == -1 else raw_p_lw
                    raw_p_lt = e["texts"].get("6", "").strip().upper()
                    p_ltype = str(layers.get(p_layer, {}).get("linetype", "CONTINUOUS")).upper() if (not raw_p_lt or raw_p_lt == "BYLAYER") else raw_p_lt
                    sub_expanded, serr = _expand_inserts(blk["entities"], visiting | {dim_bname})
                    if serr is not None or sub_expanded is None:
                        return None, serr
                    for se in sub_expanded:
                        out_ents.extend(
                            _transform_dxf_entity(
                                se, blk["base"], (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), 0.0, p_layer,
                                parent_hidden=p_hidden, parent_color=p_color, parent_true_color=p_true_color,
                                ins_n=(0.0, 0.0, 1.0), parent_space67=p_space67, parent_ltype=p_ltype, parent_transp=p_transp, parent_lw=p_lw,
                            )
                        )
                    continue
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
            ins_n = (by_c.get(210, 0.0), by_c.get(220, 0.0), by_c.get(230, 1.0))
            col_count = int(e["ints"].get("70", 1))
            row_count = int(e["ints"].get("71", 1))
            col_sp = by_c.get(44, 0.0)
            row_sp = by_c.get(45, 0.0)
            if col_count < 1 or row_count < 1 or col_count * row_count > 10000:
                return None, f"invalid INSERT grid ({col_count}x{row_count})"
            p_layer = e["texts"].get("8", "0").upper()
            p_hidden = e["ints"].get("60", 0) != 0
            p_color = int(e["ints"].get("62", 256))
            p_true_color = int(e["ints"].get("420", -1))
            p_space67 = int(e["ints"].get("67", 0))
            raw_p_tr = int(e["ints"].get("440", 0))
            if (raw_p_tr & 0xFF000000) == 0x02000000:
                p_transp = raw_p_tr
            elif raw_p_tr == 0x01000000:
                p_transp = 0x01000000
            else:
                p_transp = int(layers.get(p_layer, {}).get("transparency", 0x020000FF))
            raw_p_lw = int(e["ints"].get("370", -1))
            if raw_p_lw == -1:
                p_lw = int(layers.get(p_layer, {}).get("lineweight", -3))
            else:
                p_lw = raw_p_lw
            raw_p_lt = e["texts"].get("6", "").strip().upper()
            if not raw_p_lt or raw_p_lt == "BYLAYER":
                p_ltype = str(layers.get(p_layer, {}).get("linetype", "CONTINUOUS")).upper()
            else:
                p_ltype = raw_p_lt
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
                        out_ents.extend(
                            _transform_dxf_entity(
                                se, blk["base"], cell_ins, sc, rot, p_layer,
                                parent_hidden=p_hidden, parent_color=p_color, parent_true_color=p_true_color,
                                ins_n=ins_n, parent_space67=p_space67, parent_ltype=p_ltype, parent_transp=p_transp, parent_lw=p_lw,
                            )
                        )
        return out_ents, None

    expanded_ents, exp_err = _expand_inserts(entities, set())
    if exp_err is not None or expanded_ents is None:
        return {"valid": False, "error": exp_err or "INSERT expansion failed"}
    entities = [_normalize_circular_ellipse(e) for e in expanded_ents]

    # Resolve effective entity linetype, effective opacity (group 440), and effective linetype scale (group 48 * $LTSCALE).
    for e in entities:
        raw_lt = e["texts"].pop("6", "").strip().upper()
        layer_name = e["texts"].get("8", "0").upper()
        layer_lt = str(layers.get(layer_name, {}).get("linetype", "CONTINUOUS")).upper()
        eff_lt = layer_lt if (not raw_lt or raw_lt == "BYLAYER") else raw_lt
        e["texts"]["eff_ltype"] = eff_lt
        raw_tr = int(e["ints"].pop("440", 0))
        if (raw_tr & 0xFF000000) == 0x02000000:
            eff_alpha = raw_tr & 0xFF
        else:
            l_tr = int(layers.get(layer_name, {}).get("transparency", 0x020000FF))
            eff_alpha = (l_tr & 0xFF) if (l_tr & 0xFF000000) == 0x02000000 else 255
        e["ints"]["eff_alpha"] = eff_alpha
        raw_lw = int(e["ints"].pop("370", -1))
        if raw_lw in (-1, -2):
            e["ints"]["eff_lw"] = int(layers.get(layer_name, {}).get("lineweight", -3))
        else:
            e["ints"]["eff_lw"] = raw_lw
        lt_def = ltypes.get(eff_lt)
        is_patterned = (eff_lt != "CONTINUOUS") or bool(lt_def and lt_def.get("elements"))
        if is_patterned:
            eff_scale = ltscale_global * float(e.get("ltscale", 1.0))
            e["nums"] = [*e["nums"], (48, eff_scale)]

    # Split continuous zero-width straight polylines (open or closed >= 3 verts) into equivalent world-space LINEs.
    norm_entities: list[dict[str, Any]] = []
    for e in entities:
        norm_entities.extend(_normalize_straight_polyline_to_lines(e, ltypes))
    entities = norm_entities

    by_type: dict[str, int] = {}
    for e in entities:
        t = e["type"]
        by_type[t] = by_type.get(t, 0) + 1
    return {
        "valid": True,
        "insunits": insunits,
        "layers": layers,
        "ltypes": ltypes,
        "styles": styles,
        "entity_count": len(entities),
        "by_type": by_type,
        "entities": entities,
    }


def _dxf_val_close(v1: float, v2: float) -> bool:
    return math.isclose(v1, v2, rel_tol=1e-5, abs_tol=0.01)


def _dxf_ocs_to_wcs(ox: float, oy: float, oz: float, nx: float, ny: float, nz: float) -> tuple[float, float, float]:
    """Transform a DXF OCS point (ox, oy, oz) to WCS using the standard AutoCAD Arbitrary Axis Algorithm."""
    if abs(nx) <= 1e-12 and abs(ny) <= 1e-12 and abs(nz - 1.0) <= 1e-12:
        return (ox, oy, oz)
    # Ax = normalize((0,1,0) x N) if |nx|<1/64 and |ny|<1/64 else normalize((0,0,1) x N)
    if abs(nx) < (1.0 / 64.0) and abs(ny) < (1.0 / 64.0):
        ax, ay, az = nz, 0.0, -nx
    else:
        ax, ay, az = -ny, nx, 0.0
    alen = math.hypot(ax, ay, az)
    if alen <= 1e-15:
        return (ox, oy, oz)
    ax, ay, az = ax / alen, ay / alen, az / alen
    # Ay = N x Ax
    bx, by, bz = ny * az - nz * ay, nz * ax - nx * az, nx * ay - ny * ax
    return (
        ox * ax + oy * bx + oz * nx,
        ox * ay + oy * by + oz * ny,
        ox * az + oy * bz + oz * nz,
    )


def _dxf_wcs_to_ocs(wx: float, wy: float, wz: float, nx: float, ny: float, nz: float) -> tuple[float, float, float]:
    """Transform a DXF WCS point (wx, wy, wz) to OCS (exact transpose of _dxf_ocs_to_wcs)."""
    if abs(nx) <= 1e-12 and abs(ny) <= 1e-12 and abs(nz - 1.0) <= 1e-12:
        return (wx, wy, wz)
    if abs(nx) < (1.0 / 64.0) and abs(ny) < (1.0 / 64.0):
        ax, ay, az = nz, 0.0, -nx
    else:
        ax, ay, az = -ny, nx, 0.0
    alen = math.hypot(ax, ay, az)
    if alen <= 1e-15:
        return (wx, wy, wz)
    ax, ay, az = ax / alen, ay / alen, az / alen
    bx, by, bz = ny * az - nz * ay, nz * ax - nx * az, nx * ay - ny * ax
    return (
        wx * ax + wy * ay + wz * az,
        wx * bx + wy * by + wz * bz,
        wx * nx + wy * ny + wz * nz,
    )


def _dxf_ocs_basis(nx: float, ny: float, nz: float) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Return right-handed DXF OCS basis (Ax, Ay, N) per AutoCAD Arbitrary Axis Algorithm."""
    if abs(nx) <= 1e-12 and abs(ny) <= 1e-12 and abs(nz - 1.0) <= 1e-12:
        return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    if abs(nx) < (1.0 / 64.0) and abs(ny) < (1.0 / 64.0):
        ax, ay, az = nz, 0.0, -nx
    else:
        ax, ay, az = -ny, nx, 0.0
    alen = math.hypot(ax, ay, az)
    if alen <= 1e-15:
        return ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (nx, ny, nz))
    ax, ay, az = ax / alen, ay / alen, az / alen
    bx, by, bz = ny * az - nz * ay, nz * ax - nx * az, nx * ay - ny * ax
    return ((ax, ay, az), (bx, by, bz), (nx, ny, nz))


def _normalize_circular_ellipse(ent: dict[str, Any]) -> dict[str, Any]:
    """Normalize any ratio-1 circular DXF ELLIPSE (direct or INSERT-transformed) to canonical CIRCLE (full) or ARC (partial)."""
    if ent.get("type") != "ELLIPSE":
        return ent
    by_c = dict(ent["nums"])
    if 10 not in by_c or 20 not in by_c or 11 not in by_c or 21 not in by_c:
        return ent
    mx, my, mz = by_c[11], by_c[21], by_c.get(31, 0.0)
    a_len = math.hypot(mx, my, mz)
    ratio = by_c.get(40, 1.0)
    if a_len <= 1e-12 or not math.isclose(ratio, 1.0, rel_tol=1e-6, abs_tol=1e-6):
        return ent
    nx, ny, nz = by_c.get(210, 0.0), by_c.get(220, 0.0), by_c.get(230, 1.0)
    nlen = math.hypot(nx, ny, nz)
    if nlen <= 1e-12:
        return ent
    nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
    if abs(mx * nx + my * ny + mz * nz) > 1e-4 * a_len:
        return ent
    two_pi = 2.0 * math.pi
    s_p = by_c.get(41, 0.0)
    e_p = by_c.get(42, two_pi)
    sw = (e_p - s_p) % two_pi
    raw_span = abs(e_p - s_p)
    is_full = (raw_span >= two_pi - 1e-6) or (sw <= 1e-6 and raw_span > math.pi)
    c_ocs = _dxf_wcs_to_ocs(by_c[10], by_c[20], by_c.get(30, 0.0), nx, ny, nz)
    thick = by_c.get(39, 0.0)
    known = {10, 20, 30, 11, 21, 31, 39, 40, 41, 42, 210, 220, 230}
    extra = [(c, v) for c, v in ent["nums"] if c not in known]
    if is_full:
        nums_out = [
            (10, c_ocs[0]), (20, c_ocs[1]), (30, c_ocs[2]),
            (40, a_len), (39, thick),
            *extra,
            (210, nx), (220, ny), (230, nz),
        ]
        return {
            "type": "CIRCLE",
            "texts": dict(ent["texts"]),
            "ints": dict(ent["ints"]),
            "nums": nums_out,
            "ltscale": ent.get("ltscale", 1.0),
        }
    ax, ay, _n = _dxf_ocs_basis(nx, ny, nz)
    ux_ocs = mx * ax[0] + my * ax[1] + mz * ax[2]
    uy_ocs = mx * ay[0] + my * ay[1] + mz * ay[2]
    phi_u = math.atan2(uy_ocs, ux_ocs)
    start_deg = math.degrees(phi_u + s_p) % 360.0
    end_deg = math.degrees(phi_u + e_p) % 360.0
    nums_out = [
        (10, c_ocs[0]), (20, c_ocs[1]), (30, c_ocs[2]),
        (40, a_len), (50, start_deg), (51, end_deg), (39, thick),
        *extra,
        (210, nx), (220, ny), (230, nz),
    ]
    return {
        "type": "ARC",
        "texts": dict(ent["texts"]),
        "ints": dict(ent["ints"]),
        "nums": nums_out,
        "ltscale": ent.get("ltscale", 1.0),
    }


def _normalize_straight_polyline_to_lines(
    ent: dict[str, Any],
    ltypes: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Split continuous, zero-width, zero-bulge straight LWPOLYLINE/POLYLINE into constituent world-space LINEs.

    Preserves layer, effective styling, visibility, thickness, extrusion normal, extra numeric codes, and edge
    multiplicity. Retains patterned/dashed polylines, weighted or bulged polylines, meshes/splines, and closed
    2-vertex polylines intact so grouping-dependent rendering stays strict.
    """
    etype = ent.get("type")
    if etype not in ("LWPOLYLINE", "POLYLINE"):
        return [ent]
    eff_lt = str((ent.get("texts") or {}).get("eff_ltype", "CONTINUOUS")).upper()
    lt_def = ltypes.get(eff_lt)
    if eff_lt != "CONTINUOUS" or bool(lt_def and lt_def.get("elements")):
        return [ent]
    ints = ent.get("ints") or {}
    flags70 = int(ints.get("70", 0))
    # Reject curve-fit (2), spline-fit (4), 3D polygon mesh (16), closed-N mesh (32), polyface mesh (64).
    if (flags70 & (2 | 4 | 16 | 32 | 64)) != 0:
        return [ent]
    n_v = int(ints.get("90", 0))
    closed = (flags70 & 1) != 0
    if n_v < 2 or (closed and n_v == 2):
        return [ent]
    nums = ent.get("nums") or []
    stride = 5 if etype == "LWPOLYLINE" else 6
    vert_end = 2 + n_v * stride
    if len(nums) < vert_end:
        return [ent]
    elev = float(nums[0][1])
    thick = float(nums[1][1])
    tail = nums[vert_end:]
    tail_map = dict(tail)
    nx, ny, nz = tail_map.get(210, 0.0), tail_map.get(220, 0.0), tail_map.get(230, 1.0)
    extra = [(c, v) for c, v in tail if c not in (210, 220, 230)]
    pts: list[tuple[float, float, float]] = []
    for vi in range(n_v):
        off = 2 + vi * stride
        if etype == "LWPOLYLINE":
            vx, vy, sw, ew, bulge = (float(nums[off + k][1]) for k in range(5))
            if abs(sw) > 1e-9 or abs(ew) > 1e-9 or abs(bulge) > 1e-9:
                return [ent]
            pts.append(_dxf_ocs_to_wcs(vx, vy, elev, nx, ny, nz))
        else:
            vx, vy, vz, sw, ew, bulge = (float(nums[off + k][1]) for k in range(6))
            if abs(sw) > 1e-9 or abs(ew) > 1e-9 or abs(bulge) > 1e-9:
                return [ent]
            pts.append((vx, vy, vz))
    seg_cnt = n_v if closed else (n_v - 1)
    out_ints = {k: v for k, v in ints.items() if k not in ("90", "70")}
    lines: list[dict[str, Any]] = []
    for si in range(seg_cnt):
        p0 = pts[si]
        p1 = pts[(si + 1) % n_v]
        lines.append({
            "type": "LINE",
            "texts": dict(ent["texts"]),
            "ints": dict(out_ints),
            "nums": [
                (10, p0[0]), (20, p0[1]), (30, p0[2]),
                (11, p1[0]), (21, p1[1]), (31, p1[2]),
                (39, thick),
                (210, nx), (220, ny), (230, nz),
                *extra,
            ],
            "ltscale": ent.get("ltscale", 1.0),
        })
    return lines


def _dxf_open_endpoint_counts(entities: list[dict[str, Any]], snap_mm: float = 1e-6) -> dict[str, int]:
    """Count dangling (odd-valence) endpoints per layer using exact stock-importer snap tolerance (1e-6 mm).

    Covers LINE, open LWPOLYLINE/POLYLINE, open ARC, and open ELLIPSE profiles so small gaps in
    mixed line/arc outlines cannot slip through coordinate tolerance.
    """
    by_layer_pts: dict[str, list[tuple[float, float, float]]] = {}
    for e in entities:
        if e["ints"].get("60", 0) != 0:
            continue
        layer = e["texts"].get("8", "0")
        etype = e["type"]
        nums = e["nums"]
        by_c = dict(nums)
        nx, ny, nz = by_c.get(210, 0.0), by_c.get(220, 0.0), by_c.get(230, 1.0)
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
                if etype == "LWPOLYLINE":
                    pts.append(_dxf_ocs_to_wcs(x0, y0, z0, nx, ny, nz))
                    pts.append(_dxf_ocs_to_wcs(x1, y1, z1, nx, ny, nz))
                else:
                    pts.append((x0, y0, z0))
                    pts.append((x1, y1, z1))
        elif etype == "ARC" and all(k in by_c for k in (10, 20, 40, 50, 51)):
            s_deg, e_deg = by_c[50], by_c[51]
            sw = (e_deg - s_deg) % 360.0
            if 1e-6 < sw < 360.0 - 1e-6:
                cx, cy, cz, r = by_c[10], by_c[20], by_c.get(30, 0.0), by_c[40]
                sr, er = math.radians(s_deg), math.radians(e_deg)
                pts = by_layer_pts.setdefault(layer, [])
                pts.append(_dxf_ocs_to_wcs(cx + r * math.cos(sr), cy + r * math.sin(sr), cz, nx, ny, nz))
                pts.append(_dxf_ocs_to_wcs(cx + r * math.cos(er), cy + r * math.sin(er), cz, nx, ny, nz))
        elif etype == "ELLIPSE" and all(k in by_c for k in (10, 20, 11, 21)):
            two_pi = 2.0 * math.pi
            s_p = by_c.get(41, 0.0)
            e_p = by_c.get(42, two_pi)
            sw = (e_p - s_p) % two_pi
            raw_span = abs(e_p - s_p)
            is_full = (raw_span >= two_pi - 1e-6) or (sw <= 1e-6 and raw_span > math.pi)
            if not is_full and raw_span > 1e-9:
                cx, cy, cz = by_c[10], by_c[20], by_c.get(30, 0.0)
                ux, uy, uz = by_c[11], by_c[21], by_c.get(31, 0.0)
                ratio = by_c.get(40, 1.0)
                # Minor axis vector v = ratio * (N x u)
                vx = ratio * (ny * uz - nz * uy)
                vy = ratio * (nz * ux - nx * uz)
                vz = ratio * (nx * uy - ny * ux)
                cs, ss = math.cos(s_p), math.sin(s_p)
                ce, se = math.cos(e_p), math.sin(e_p)
                pts = by_layer_pts.setdefault(layer, [])
                pts.append((cx + ux * cs + vx * ss, cy + uy * cs + vy * ss, cz + uz * cs + vz * ss))
                pts.append((cx + ux * ce + vx * se, cy + uy * ce + vy * se, cz + uz * ce + vz * se))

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
    for k in (10, 20, 30, 11, 21, 31, 39, 48):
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
    if sw1 <= 1e-6 and abs(e1_raw - s1_raw) > math.pi:
        sw1 = two_pi
    if sw2 <= 1e-6 and abs(e2_raw - s2_raw) > math.pi:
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
    if etype == "SPLINE":
        if not _dxf_normals_close(a, b, _dxf_max_coord_radius(a)):
            return False
        ka = [v for c, v in a if c == 40]
        kb = [v for c, v in b if c == 40]
        if len(ka) != len(kb):
            return False
        for i_k in range(len(ka)):
            if abs(ka[i_k] - kb[i_k]) > 1e-4:
                return False
            if i_k > 0 and (abs(ka[i_k] - ka[i_k - 1]) <= 1e-9) != (abs(kb[i_k] - kb[i_k - 1]) <= 1e-9):
                return False
        for (c1, v1), (c2, v2) in zip(a, b, strict=True):
            if c1 != c2:
                return False
            if c1 == 40:
                continue
            if c1 == 41:
                if abs(v1 - v2) > max(1e-4, 1e-4 * max(abs(v1), abs(v2))):
                    return False
            elif c1 in (210, 220, 230):
                continue
            elif not _dxf_val_close(v1, v2):
                return False
        return True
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
        for rel_e, sub_e in zip(rl["elements"], sl["elements"], strict=True):
            if rel_e.get("kind") != sub_e.get("kind") or not _dxf_val_close(rel_e["len"], sub_e["len"]):
                return False, f"dxf_ltype_elements_mismatch({lt})", info
            if rel_e.get("kind") != "simple":
                if (
                    rel_e.get("flags74") != sub_e.get("flags74")
                    or rel_e.get("shape75") != sub_e.get("shape75")
                    or rel_e.get("text9") != sub_e.get("text9")
                    or not _dxf_val_close(rel_e.get("scale46", 1.0), sub_e.get("scale46", 1.0))
                    or not _dxf_val_close(rel_e.get("rot50", 0.0), sub_e.get("rot50", 0.0))
                    or not _dxf_val_close(rel_e.get("xoff44", 0.0), sub_e.get("xoff44", 0.0))
                    or not _dxf_val_close(rel_e.get("yoff45", 0.0), sub_e.get("yoff45", 0.0))
                ):
                    return False, f"dxf_ltype_complex_element_mismatch({lt})", info
    # Verify every text STYLE referenced by TEXT/MTEXT entities matches when defined in either file.
    ref_styles = rp.get("styles", {})
    sub_styles = sp.get("styles", {})
    referenced_styles = {
        str(e["texts"].get("7", "")).upper()
        for e in (*rp["entities"], *sp["entities"])
        if e["type"] in ("TEXT", "MTEXT") and e["texts"].get("7")
    }
    for st_name in sorted(referenced_styles):
        rs = ref_styles.get(st_name)
        ss = sub_styles.get(st_name)
        if rs is None and ss is None:
            continue
        if rs is None or ss is None:
            return False, f"dxf_style_missing({st_name})", info
        if (
            rs["font"] != ss["font"]
            or rs["bigfont"] != ss["bigfont"]
            or rs["flags"] != ss["flags"]
            or rs["gen_flags"] != ss["gen_flags"]
            or not _dxf_val_close(rs["height"], ss["height"])
            or not _dxf_val_close(rs["width"], ss["width"])
            or not _dxf_val_close(rs["oblique"], ss["oblique"])
        ):
            return False, f"dxf_style_mismatch({st_name})", info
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

        def _solve_bipartite(left_items: list[tuple[int, list[tuple[int, float]]]], right_items: list[list[tuple[int, float]]]) -> tuple[bool, int]:
            n_cur = len(left_items)
            buckets: dict[tuple[int, int, int], list[int]] = {}
            for j, sn in enumerate(right_items):
                buckets.setdefault(_dxf_bucket_key(etype, ints_dict, sn), []).append(j)
            adj: list[list[int]] = []
            for orig_idx, rn in left_items:
                nlen, qx, qy = _dxf_bucket_key(etype, ints_dict, rn)
                cand_js: list[int] = []
                seen_j: set[int] = set()
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for j in buckets.get((nlen, qx + dx, qy + dy), ()):
                            if j not in seen_j and _dxf_entity_nums_close(etype, ints_dict, rn, right_items[j]):
                                cand_js.append(j)
                                seen_j.add(j)
                if not cand_js:
                    for j, sn in enumerate(right_items):
                        if _dxf_entity_nums_close(etype, ints_dict, rn, sn):
                            cand_js.append(j)
                if not cand_js:
                    return False, orig_idx
                adj.append(cand_js)
            ok_m, fail_u = _bipartite_perfect_match(n_cur, adj)
            return (True, -1) if ok_m else (False, left_items[fail_u][0])

        # Stage 2: Complete bipartite matching on residual tolerance-perturbed entities;
        # if greedy exact cancellation blocked a valid global assignment, retry full group!
        ok_m, fail_orig = _solve_bipartite(rem_r, rem_s)
        if not ok_m and len(rem_r) < len(r_list) and len(r_list) <= 2000:
            ok_m, fail_orig = _solve_bipartite(list(enumerate(r_list)), s_list)
        if not ok_m:
            if rp["entity_count"] <= 20:
                info["ref_entities"] = rp["entities"]
                info["sub_entities"] = sp["entities"]
            return False, f"dxf_entity_geom_mismatch({etype}#{fail_orig})", info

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


def normalize_urdf_mesh_path(fn: str) -> str:
    """Normalize redundant relative './' segments in URDF mesh paths while preserving absolute/parent rejections."""
    s = fn.strip()
    if not s or s.startswith("/") or "://" in s:
        return s
    pp = PurePosixPath(s)
    if ".." in pp.parts:
        return s
    norm = pp.as_posix()
    return s if norm == "." else norm


def _urdf_to_obj(
    elem: ET.Element,
    prefixes: tuple[str, ...],
    mat_defs: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    for k, v in sorted(elem.attrib.items()):
        v_masked = mask_text(v, prefixes)
        if elem.tag in ("mesh", "texture") and k == "filename":
            attrs[k] = normalize_urdf_mesh_path(v_masked)
        else:
            attrs[k] = _parse_urdf_attr(k, v_masked)
    if elem.tag == "origin":
        attrs.setdefault("xyz", [0.0, 0.0, 0.0])
        attrs.setdefault("rpy", [0.0, 0.0, 0.0])
        attrs["rpy"] = _UrdfRpy(attrs["rpy"])
    elif elem.tag == "axis":
        attrs.setdefault("xyz", [1.0, 0.0, 0.0])
    elif elem.tag == "mesh":
        attrs.setdefault("scale", [1.0, 1.0, 1.0])
        attrs["scale"] = _UrdfScale(attrs["scale"])
    elif elem.tag == "box" and "size" in attrs:
        attrs["size"] = _UrdfDim(attrs["size"])
    elif elem.tag == "cylinder":
        if "radius" in attrs:
            attrs["radius"] = _UrdfDim(attrs["radius"])
        if "length" in attrs:
            attrs["length"] = _UrdfDim(attrs["length"])
    elif elem.tag == "sphere" and "radius" in attrs:
        attrs["radius"] = _UrdfDim(attrs["radius"])
    elif elem.tag == "dynamics":
        attrs.setdefault("damping", 0.0)
        attrs.setdefault("friction", 0.0)
    elif elem.tag == "mimic":
        attrs.setdefault("multiplier", 1.0)
        attrs.setdefault("offset", 0.0)
    children = [
        _urdf_to_obj(c, prefixes, mat_defs)
        for c in elem
        if not (elem.tag == "robot" and c.tag == "material" and mat_defs is not None)
    ]
    if elem.tag == "joint":
        # Elide default-only <dynamics damping="0" friction="0"/> so omitted and explicit-zero dynamics match.
        children = [
            c for c in children
            if not (
                c["tag"] == "dynamics"
                and not c["children"]
                and not c["text"]
                and isinstance(c["attrib"], _UrdfDynamics)
                and set(c["attrib"].attrs.keys()) == {"damping", "friction"}
                and all(
                    isinstance(c["attrib"].attrs[dk], (int, float))
                    and not isinstance(c["attrib"].attrs[dk], bool)
                    and math.isfinite(float(c["attrib"].attrs[dk]))
                    and float(c["attrib"].attrs[dk]) == 0.0
                    for dk in ("damping", "friction")
                )
            )
        ]
    if elem.tag == "material" and mat_defs is not None and not children:
        mname = str(attrs.get("name", "")).strip()
        if mname in mat_defs:
            children = copy.deepcopy(mat_defs[mname])
    if elem.tag in ("visual", "collision", "inertial", "joint") and not any(c["tag"] == "origin" for c in children):
        children.append({
            "tag": "origin",
            "attrib": {"rpy": _UrdfRpy([0.0, 0.0, 0.0]), "xyz": [0.0, 0.0, 0.0]},
            "text": "",
            "children": [],
        })
    if (
        elem.tag == "joint"
        and str(attrs.get("type", "")).lower() in ("revolute", "continuous", "prismatic", "planar")
        and not any(c["tag"] == "axis" for c in children)
    ):
        children.append({
            "tag": "axis",
            "attrib": {"xyz": [1.0, 0.0, 0.0]},
            "text": "",
            "children": [],
        })
    # Canonicalize unordered sibling groups:
    # - <robot>, <joint>, <inertial>, <visual>, <collision>, <material>: sort by (tag, name, canonical repr)
    # - <link>: stably group children by role tag (inertial/visual/collision), preserving relative order within each role!
    if elem.tag in ("robot", "joint", "inertial", "visual", "collision", "material"):
        children.sort(key=lambda c: (c["tag"], str(c["attrib"].get("name", "") if isinstance(c["attrib"], dict) else ""), json.dumps(c, sort_keys=True, default=repr)))
    elif elem.tag == "link":
        children.sort(key=lambda c: c["tag"])
    text = (elem.text or "").strip()
    attrib_val: Any = (
        _UrdfInertia(attrs) if elem.tag == "inertia"
        else _UrdfLimit(attrs) if elem.tag == "limit"
        else _UrdfDynamics(attrs) if elem.tag == "dynamics"
        else _UrdfMass(attrs) if elem.tag == "mass"
        else attrs
    )
    return {"tag": elem.tag, "attrib": attrib_val, "text": mask_text(text, prefixes), "children": children}


def _collect_and_validate_urdf_materials(
    root: ET.Element,
    prefixes: tuple[str, ...],
) -> tuple[dict[str, list[dict[str, Any]]] | None, str]:
    """Collect top-level and inline URDF material definitions, detecting missing or conflicting named materials."""
    mat_defs: dict[str, list[dict[str, Any]]] = {}

    def _mat_children_obj(mat_el: ET.Element) -> list[dict[str, Any]]:
        ch = [_urdf_to_obj(c, prefixes, None) for c in mat_el]
        ch.sort(key=lambda c: (c["tag"], str(c["attrib"].get("name", "") if isinstance(c["attrib"], dict) else ""), json.dumps(c, sort_keys=True, default=repr)))
        return ch

    for el in root.findall("material"):
        mname = el.attrib.get("name", "").strip()
        if not mname:
            return None, "urdf_unnamed_top_level_material"
        mch = _mat_children_obj(el)
        if not mch:
            return None, f"urdf_empty_material_definition:{mname}"
        if mname in mat_defs and not _json_close(mat_defs[mname], mch, rel_tol=1e-3, abs_tol=1e-4):
            return None, f"urdf_conflicting_material:{mname}"
        mat_defs[mname] = mch

    # Check inline visual materials for definitions/conflicts first, then verify all name-only references resolve.
    refs_to_check: list[str] = []
    for link in root.findall("link"):
        for vis in link.findall("visual"):
            for mat in vis.findall("material"):
                mname = mat.attrib.get("name", "").strip()
                mch = _mat_children_obj(mat)
                if mch:
                    if mname:
                        if mname in mat_defs and not _json_close(mat_defs[mname], mch, rel_tol=1e-3, abs_tol=1e-4):
                            return None, f"urdf_conflicting_material:{mname}"
                        mat_defs[mname] = mch
                else:
                    if not mname:
                        return None, "urdf_empty_unnamed_material"
                    refs_to_check.append(mname)

    for mname in refs_to_check:
        if mname not in mat_defs:
            return None, f"urdf_undefined_material:{mname}"
    return mat_defs, "ok"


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


def extract_urdf_mesh_refs(urdf_text: str | bytes) -> list[str]:
    """Return all <mesh filename="..."/> paths referenced by visual/collision elements in a URDF."""
    try:
        root = ET.fromstring(urdf_text)
    except (ET.ParseError, LookupError, ValueError, RecursionError):
        return []
    refs: list[str] = []
    for mesh in root.iter("mesh"):
        fn = normalize_urdf_mesh_path(mesh.attrib.get("filename") or "")
        if fn and fn not in refs:
            refs.append(fn)
    return refs


def compare_urdf(
    ref_text: str | bytes,
    sub_text: str | bytes,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Compare URDF XML robot descriptions semantically (strict identifier strings + link resolution)."""
    try:
        r_root = ET.fromstring(ref_text)
        s_root = ET.fromstring(sub_text)
    except (ET.ParseError, LookupError, ValueError, RecursionError) as exc:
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
        r_mats, why_rm = _collect_and_validate_urdf_materials(r_root, ref_prefixes)
        if r_mats is None:
            return False, f"ref_{why_rm}"
        s_mats, why_sm = _collect_and_validate_urdf_materials(s_root, sub_prefixes)
        if s_mats is None:
            return False, f"sub_{why_sm}"
        ro = _urdf_to_obj(r_root, ref_prefixes, r_mats)
        so = _urdf_to_obj(s_root, sub_prefixes, s_mats)
        ok = _json_close(ro, so, rel_tol=1e-3, abs_tol=1e-4)
        return ok, "urdf_match" if ok else "urdf_mismatch"
    except RecursionError:
        return False, "urdf_too_deep"


def _eval_blend_with_gold(
    gold_cli: Path,
    blend_file: Path,
    *,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
    deadline: float | None = None,
) -> tuple[dict | None, str]:
    """Validate Blender header and cross-import .blend via gold `form.blend.import` under UID 10002."""
    t = _bound_timeout(90.0, deadline)
    if t is None:
        return None, "grade_budget_exhausted"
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
        t = _bound_timeout(90.0, deadline)
        if t is None:
            return None, "grade_budget_exhausted"
        p = subprocess.run(
            [*prefix, str(gold_cli), "run", str(script), "--results"],
            capture_output=True, text=True, timeout=t, env=env, check=False, **who,
        )
        if p.returncode != 0:
            return None, f"gold blend import rc={p.returncode}: {p.stderr.strip()[:140]}"
        return _loads_strict(p.stdout), "ok"
    except subprocess.TimeoutExpired:
        return None, "grade_budget_exhausted" if (deadline is not None and time.monotonic() >= deadline) else "gold blend timeout"
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return None, f"gold blend error: {exc}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def compare_blend(
    gold_cli: Path,
    ref_blend: Path,
    sub_blend: Path,
    *,
    deadline: float | None = None,
) -> tuple[bool, str]:
    if deadline is not None and time.monotonic() >= deadline:
        return False, "grade_budget_exhausted"
    if not ref_blend.is_file() or not sub_blend.is_file():
        return False, "missing blend"
    if hashlib.sha256(ref_blend.read_bytes()).hexdigest() == hashlib.sha256(sub_blend.read_bytes()).hexdigest():
        return True, "exact"
    ev_r, err_r = _eval_blend_with_gold(gold_cli, ref_blend, deadline=deadline)
    if ev_r is None:
        return False, "grade_budget_exhausted" if err_r == "grade_budget_exhausted" else f"ref {err_r}"
    ev_s, err_s = _eval_blend_with_gold(gold_cli, sub_blend, deadline=deadline)
    if ev_s is None:
        return False, "grade_budget_exhausted" if err_s == "grade_budget_exhausted" else f"sub {err_s}"
    ok = _json_close(strip_volatile(ev_r), strip_volatile(ev_s), rel_tol=1e-3, abs_tol=1e-3)
    return ok, "blend_import_match" if ok else "blend_import_mismatch"


_SVG_NS = "http://www.w3.org/2000/svg"
_SVG_NUM_ATTRS = {
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "width", "height", "viewBox", "points", "d", "transform",
    "stroke-width", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset",
    "font-size", "opacity", "fill-opacity", "stroke-opacity", "dx", "dy", "offset",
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


_SVG_LENGTH_ATTRS = {
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "width", "height", "stroke-width", "stroke-dashoffset", "font-size", "dx", "dy",
}
_SVG_SCALAR_LEN_ATTRS = _SVG_LENGTH_ATTRS | {
    "stroke-miterlimit", "opacity", "fill-opacity", "stroke-opacity", "offset",
}
_SVG_SCALAR_LEN_RE = re.compile(
    r"^\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)(px|pt|pc|mm|cm|in|em|ex|%)?\s*$",
    re.ASCII,
)
_SVG_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_SVG_URL_REF_RE = re.compile(r"""url\(\s*(['"]?)#([^)'"\s]+)\1\s*\)""")
_SVG_PAINT_ATTRS = {"fill", "stroke", "stop-color", "flood-color", "lighting-color", "color"}
_SVG_CSS_NAMED_COLORS: dict[str, str] = {
    "aliceblue": "#f0f8ff", "antiquewhite": "#faebd7", "aqua": "#00ffff", "aquamarine": "#7fffd4",
    "azure": "#f0ffff", "beige": "#f5f5dc", "bisque": "#ffe4c4", "black": "#000000",
    "blanchedalmond": "#ffebcd", "blue": "#0000ff", "blueviolet": "#8a2be2", "brown": "#a52a2a",
    "burlywood": "#deb887", "cadetblue": "#5f9ea0", "chartreuse": "#7fff00", "chocolate": "#d2691e",
    "coral": "#ff7f50", "cornflowerblue": "#6495ed", "cornsilk": "#fff8dc", "crimson": "#dc143c",
    "cyan": "#00ffff", "darkblue": "#00008b", "darkcyan": "#008b8b", "darkgoldenrod": "#b8860b",
    "darkgray": "#a9a9a9", "darkgreen": "#006400", "darkgrey": "#a9a9a9", "darkkhaki": "#bdb76b",
    "darkmagenta": "#8b008b", "darkolivegreen": "#556b2f", "darkorange": "#ff8c00", "darkorchid": "#9932cc",
    "darkred": "#8b0000", "darksalmon": "#e9967a", "darkseagreen": "#8fbc8f", "darkslateblue": "#483d8b",
    "darkslategray": "#2f4f4f", "darkslategrey": "#2f4f4f", "darkturquoise": "#00ced1", "darkviolet": "#9400d3",
    "deeppink": "#ff1493", "deepskyblue": "#00bfff", "dimgray": "#696969", "dimgrey": "#696969",
    "dodgerblue": "#1e90ff", "firebrick": "#b22222", "floralwhite": "#fffaf0", "forestgreen": "#228b22",
    "fuchsia": "#ff00ff", "gainsboro": "#dcdcdc", "ghostwhite": "#f8f8ff", "gold": "#ffd700",
    "goldenrod": "#daa520", "gray": "#808080", "green": "#008000", "greenyellow": "#adff2f",
    "grey": "#808080", "honeydew": "#f0fff0", "hotpink": "#ff69b4", "indianred": "#cd5c5c",
    "indigo": "#4b0082", "ivory": "#fffff0", "khaki": "#f0e68c", "lavender": "#e6e6fa",
    "lavenderblush": "#fff0f5", "lawngreen": "#7cfc00", "lemonchiffon": "#fffacd", "lightblue": "#add8e6",
    "lightcoral": "#f08080", "lightcyan": "#e0ffff", "lightgoldenrodyellow": "#fafad2", "lightgray": "#d3d3d3",
    "lightgreen": "#90ee90", "lightgrey": "#d3d3d3", "lightpink": "#ffb6c1", "lightsalmon": "#ffa07a",
    "lightseagreen": "#20b2aa", "lightskyblue": "#87cefa", "lightslategray": "#778899", "lightslategrey": "#778899",
    "lightsteelblue": "#b0c4de", "lightyellow": "#ffffe0", "lime": "#00ff00", "limegreen": "#32cd32",
    "linen": "#faf0e6", "magenta": "#ff00ff", "maroon": "#800000", "mediumaquamarine": "#66cdaa",
    "mediumblue": "#0000cd", "mediumorchid": "#ba55d3", "mediumpurple": "#9370db", "mediumseagreen": "#3cb371",
    "mediumslateblue": "#7b68ee", "mediumspringgreen": "#00fa9a", "mediumturquoise": "#48d1cc", "mediumvioletred": "#c71585",
    "midnightblue": "#191970", "mintcream": "#f5fffa", "mistyrose": "#ffe4e1", "moccasin": "#ffe4b5",
    "navajowhite": "#ffdead", "navy": "#000080", "oldlace": "#fdf5e6", "olive": "#808000",
    "olivedrab": "#6b8e23", "orange": "#ffa500", "orangered": "#ff4500", "orchid": "#da70d6",
    "palegoldenrod": "#eee8aa", "palegreen": "#98fb98", "paleturquoise": "#afeeee", "palevioletred": "#db7093",
    "papayawhip": "#ffefd5", "peachpuff": "#ffdab9", "peru": "#cd853f", "pink": "#ffc0cb",
    "plum": "#dda0dd", "powderblue": "#b0e0e6", "purple": "#800080", "rebeccapurple": "#663399",
    "red": "#ff0000", "rosybrown": "#bc8f8f", "royalblue": "#4169e1", "saddlebrown": "#8b4513",
    "salmon": "#fa8072", "sandybrown": "#f4a460", "seagreen": "#2e8b57", "seashell": "#fff5ee",
    "sienna": "#a0522d", "silver": "#c0c0c0", "skyblue": "#87ceeb", "slateblue": "#6a5acd",
    "slategray": "#708090", "slategrey": "#708090", "snow": "#fffafa", "springgreen": "#00ff7f",
    "steelblue": "#4682b4", "tan": "#d2b48c", "teal": "#008080", "thistle": "#d8bfd8",
    "tomato": "#ff6347", "turquoise": "#40e0d0", "violet": "#ee82ee", "wheat": "#f5deb3",
    "white": "#ffffff", "whitesmoke": "#f5f5f5", "yellow": "#ffff00", "yellowgreen": "#9acd32",
}
_SVG_RGB_RE = re.compile(
    r"^rgb\(\s*([+-]?(?:\d+\.?\d*|\.\d+)%?)\s*,\s*([+-]?(?:\d+\.?\d*|\.\d+)%?)\s*,\s*([+-]?(?:\d+\.?\d*|\.\d+)%?)\s*\)$",
    re.ASCII,
)


def _normalize_svg_color_token(tok: str) -> str:
    """Canonicalize equivalent opaque CSS/SVG color literals (#rgb, #rrggbb, rgb(...), named colors) to #rrggbb."""
    c = tok.strip().lower()
    if c in ("none", "currentcolor", "inherit", "transparent"):
        return c
    if c in _SVG_CSS_NAMED_COLORS:
        return _SVG_CSS_NAMED_COLORS[c]
    if re.fullmatch(r"#[0-9a-f]{3}", c):
        return "#" + "".join(ch * 2 for ch in c[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", c):
        return c
    m_rgb = _SVG_RGB_RE.match(c)
    if m_rgb:
        channels: list[int] = []
        for grp_s in m_rgb.groups():
            if grp_s.endswith("%"):
                v = round(float(grp_s[:-1]) * 2.55)
            else:
                v = round(float(grp_s))
            channels.append(max(0, min(255, v)))
        return f"#{channels[0]:02x}{channels[1]:02x}{channels[2]:02x}"
    return tok.strip()


def _normalize_svg_paint(val: str) -> str:
    """Normalize an SVG paint attribute (preserving url(#id) references while canonicalizing literal colors)."""
    s = " ".join(val.split())
    if not s:
        return s
    m_url = re.match(r"^(url\([^)]+\))(?:\s+(.+))?$", s)
    if m_url:
        u_part = m_url.group(1)
        fb = m_url.group(2)
        return f"{u_part} {_normalize_svg_color_token(fb)}" if fb else u_part
    return _normalize_svg_color_token(s)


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
    if all(abs(x - y) <= 1e-12 for x, y in zip(mat, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), strict=True)):
        return [], None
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


_SVG_ABS_UNIT_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
    "pt": 25.4 / 72.0,
    "pc": 25.4 / 6.0,
}


def _norm_svg_len_unit(fv: float, unit: str) -> tuple[float, str]:
    """Canonicalize px -> user unit ('') and convert absolute physical units (mm/cm/in/pt/pc) to mm."""
    if unit == "px":
        return fv, ""
    factor = _SVG_ABS_UNIT_TO_MM.get(unit)
    if factor is not None:
        return fv * factor, "mm"
    return fv, unit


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
            sep_start = pos
            while pos < n and s[pos].isspace():
                pos += 1
            if pos < n and s[pos] == ",":
                pos += 1
                while pos < n and s[pos].isspace():
                    pos += 1
                if pos >= n or s[pos] == ",":
                    return None, "invalid_comma_separator"
            elif pos == sep_start:
                return None, f"missing_length_separator_at:{s[pos:pos+8]!r}"
        m = _SVG_LEN_TOKEN_RE.match(s, pos)
        if m is None:
            return None, f"expected_length_got:{s[pos]!r}"
        fv = float(m.group(1))
        if not math.isfinite(fv):
            return None, "non_finite_number"
        fv, unit = _norm_svg_len_unit(fv, m.group(2) or "")
        out.append([fv, unit] if unit else fv)
        pos = m.end()
    return out, None


def _parse_svg_geom_attr(tag: str, ak: str, val: str) -> tuple[list[Any] | None, str | None]:
    """Validate and parse an SVG geometry attribute according to its element and attribute type."""
    if tag in ("text", "tspan") and ak in ("x", "y", "dx", "dy"):
        return _parse_svg_len_list(val)
    if ak == "stroke-dasharray":
        low = val.strip().lower()
        if low in ("none", "inherit"):
            return [low], None
        parsed_da, err_da = _parse_svg_len_list(val)
        if err_da is not None or parsed_da is None or not parsed_da:
            return None, f"invalid_stroke_dasharray:{err_da or 'empty'}"
        for item in parsed_da:
            num_v = item[0] if isinstance(item, list) else item
            if isinstance(num_v, (int, float)) and num_v < 0.0:
                return None, "negative_stroke_dasharray"
        # SVG duplicates odd-length dash lists to form dash/gap pairs, and repeats the pattern cyclically.
        if len(parsed_da) % 2 == 1:
            parsed_da = parsed_da + parsed_da

        def _da_item_eq(x: Any, y: Any) -> bool:
            if isinstance(x, list) and isinstance(y, list) and len(x) == len(y) == 2:
                return x[1] == y[1] and math.isclose(float(x[0]), float(y[0]), rel_tol=0.0, abs_tol=1e-9)
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                return math.isclose(float(x), float(y), rel_tol=0.0, abs_tol=1e-9)
            return x == y

        n_da = len(parsed_da)
        for p_len in range(2, n_da, 2):
            if n_da % p_len == 0 and all(_da_item_eq(parsed_da[i], parsed_da[i % p_len]) for i in range(n_da)):
                parsed_da = parsed_da[:p_len]
                break
        return parsed_da, None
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
        if ak == "stroke-miterlimit":
            if unit:
                return None, f"invalid_unit_for_miterlimit:{unit!r}"
        elif ak in ("offset", "opacity", "fill-opacity", "stroke-opacity"):
            if unit not in ("", "%"):
                return None, f"invalid_unit_for_{ak}:{unit!r}"
        elif ak in _SVG_LENGTH_ATTRS:
            fv, unit = _norm_svg_len_unit(fv, unit)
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


_SVG_PRESENTATION_PROPS = {
    "fill", "stroke", "stop-color", "flood-color", "lighting-color", "color",
    "stroke-width", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset",
    "stroke-linecap", "stroke-linejoin", "fill-rule", "clip-rule",
    "opacity", "fill-opacity", "stroke-opacity", "stop-opacity",
    "font-size", "font-family", "font-weight", "font-style",
    "text-anchor", "dominant-baseline", "display", "visibility",
    "clip-path", "mask", "filter", "marker-start", "marker-mid", "marker-end",
    "paint-order", "vector-effect", "shape-rendering",
}


_SVG_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_SVG_INHERITABLE_GRP_PROPS = {
    "fill", "stroke", "color", "stroke-width", "stroke-miterlimit",
    "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin",
    "fill-rule", "clip-rule", "fill-opacity", "stroke-opacity",
    "font-size", "font-family", "font-weight", "font-style",
    "text-anchor", "dominant-baseline", "visibility", "shape-rendering", "paint-order",
    "marker", "marker-start", "marker-mid", "marker-end",
}
_SVG_LEAF_PAINT_TAGS = {
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "textPath", "use", "image",
}
_SVG_ZERO_DEFAULT_ATTRS: dict[str, set[str]] = {
    "circle": {"cx", "cy"},
    "ellipse": {"cx", "cy"},
    "rect": {"x", "y"},
    "svg": {"x", "y"},
    "use": {"x", "y"},
    "image": {"x", "y"},
    "foreignObject": {"x", "y"},
    "line": {"x1", "y1", "x2", "y2"},
}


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


def _svg_similarity_scale(mat: tuple[float, float, float, float, float, float]) -> float | None:
    """Return uniform positive scale factor iff mat is a non-degenerate 2D similarity transform."""
    a, b, c, d, _e, _f = mat
    s1 = math.hypot(a, b)
    s2 = math.hypot(c, d)
    if s1 <= 1e-12 or s2 <= 1e-12:
        return None
    if not math.isclose(s1, s2, rel_tol=1e-7, abs_tol=1e-9):
        return None
    if abs(a * c + b * d) > 1e-7 * s1 * s2 + 1e-9:
        return None
    return 0.5 * (s1 + s2)


_SVG_BAKE_BLOCK_ATTRS = {
    "id", "class", "style", "clip-path", "mask", "filter",
    "marker", "marker-start", "marker-mid", "marker-end", "vector-effect",
}


def _svg_try_arc_loop_to_ellipse(node: dict[str, Any]) -> bool:
    """Canonicalize a static simple-paint complete axis-aligned elliptical arc loop <path> to <ellipse>."""
    if node.get("tag") != "path" or node.get("children"):
        return False
    attrs = node["attrib"]
    if any(bk in attrs for bk in _SVG_BAKE_BLOCK_ATTRS) or "transform" in attrs or "stroke-dasharray" in attrs or "stroke-dashoffset" in attrs:
        return False
    if any(isinstance(attrs.get(pk), str) and "url(" in attrs[pk] for pk in ("fill", "stroke")):
        return False
    segs = attrs.get("d")
    if not isinstance(segs, list) or len(segs) < 3:
        return False
    if not (isinstance(segs[0], list) and segs[0][0] == "M" and len(segs[0]) == 3):
        return False
    body = segs[1:-1] if segs[-1] == ["Z"] else segs[1:]
    if len(body) < 2 or not all(isinstance(s, list) and s[0] == "A" and len(s) == 11 for s in body):
        return False
    x0, y0 = float(segs[0][1]), float(segs[0][2])
    ax_last, ay_last = float(body[-1][9]), float(body[-1][10])
    acx0, acy0 = float(body[0][1]), float(body[0][2])
    rx0, ry0 = float(body[0][3]), float(body[0][4])
    if rx0 <= 1e-9 or ry0 <= 1e-9:
        return False
    max_r = max(rx0, ry0)
    pos_tol = max(1e-4, 1e-4 * max_r)
    if math.hypot(ax_last - x0, ay_last - y0) > pos_tol:
        return False
    is_circle = math.isclose(rx0, ry0, rel_tol=1e-5, abs_tol=1e-4)
    sweep0 = float(body[0][7])
    total_dtheta = 0.0
    eff_rx = 0.5 * (rx0 + ry0) if is_circle else rx0
    eff_ry = eff_rx if is_circle else ry0
    if not is_circle:
        rot0 = float(body[0][5]) % 180.0
        if min(rot0, 180.0 - rot0) <= 1e-2:
            eff_rx, eff_ry = rx0, ry0
        elif abs(rot0 - 90.0) <= 1e-2:
            eff_rx, eff_ry = ry0, rx0
        else:
            return False
    for s in body:
        scx, scy, srx, sry, srot, _slg, ssw, sdth = (float(s[i]) for i in range(1, 9))
        if math.hypot(scx - acx0, scy - acy0) > pos_tol:
            return False
        if ssw != sweep0:
            return False
        if is_circle:
            if not (math.isclose(srx, eff_rx, rel_tol=1e-5, abs_tol=1e-4) and math.isclose(sry, eff_ry, rel_tol=1e-5, abs_tol=1e-4)):
                return False
        else:
            rm = srot % 180.0
            if min(rm, 180.0 - rm) <= 1e-2:
                crx, cry = srx, sry
            elif abs(rm - 90.0) <= 1e-2:
                crx, cry = sry, srx
            else:
                return False
            if not (math.isclose(crx, eff_rx, rel_tol=1e-5, abs_tol=1e-4) and math.isclose(cry, eff_ry, rel_tol=1e-5, abs_tol=1e-4)):
                return False
        total_dtheta += sdth
    if not math.isclose(abs(total_dtheta), 360.0, abs_tol=1e-2):
        return False
    # Verify starting point lies on the reconstructed axis-aligned ellipse
    ell_eq = ((x0 - acx0) / eff_rx) ** 2 + ((y0 - acy0) / eff_ry) ** 2
    if not math.isclose(ell_eq, 1.0, rel_tol=1e-3, abs_tol=1e-3):
        return False
    attrs.pop("d", None)
    attrs["rx"] = [eff_rx]
    attrs["ry"] = [eff_ry]
    if abs(acx0) > 1e-9:
        attrs["cx"] = [acx0]
    else:
        attrs.pop("cx", None)
    if abs(acy0) > 1e-9:
        attrs["cy"] = [acy0]
    else:
        attrs.pop("cy", None)
    node["tag"] = "ellipse"
    return True


def _svg_split_unfilled_stroke_subpaths(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Split an independent multi-subpath unfilled opaque stroke <path> into separate nodes in paint order."""
    if node.get("tag") != "path" or node.get("children") or node.get("text") or "tail" in node:
        return [node]
    attrs = node["attrib"]
    if attrs.get("fill") != "none":
        return [node]
    if any(bk in attrs for bk in _SVG_BAKE_BLOCK_ATTRS):
        return [node]
    if any(k in attrs for k in ("transform", "opacity", "stroke-opacity", "stroke-dasharray", "stroke-dashoffset")):
        return [node]
    if isinstance(attrs.get("stroke"), str) and "url(" in attrs["stroke"]:
        return [node]
    segs = attrs.get("d")
    if not isinstance(segs, list) or len(segs) < 4:
        return [node]
    if not (isinstance(segs[0], list) and segs[0][0] == "M"):
        return [node]
    subpaths: list[list[Any]] = []
    cur: list[Any] = []
    for seg in segs:
        if isinstance(seg, list) and seg and seg[0] == "M":
            if cur:
                subpaths.append(cur)
            cur = [seg]
        else:
            cur.append(seg)
    if cur:
        subpaths.append(cur)
    if len(subpaths) < 2 or any(len(sp) < 2 for sp in subpaths):
        return [node]
    out: list[dict[str, Any]] = []
    base_attrs = {k: v for k, v in attrs.items() if k != "d"}
    for sp in subpaths:
        sub_attrs = copy.deepcopy(base_attrs)
        sub_attrs["d"] = sp
        sub_node: dict[str, Any] = {"tag": "path", "attrib": sub_attrs, "text": "", "children": []}
        if not _svg_try_arc_loop_to_ellipse(sub_node):
            _svg_canonicalize_path_direction(sub_node["attrib"])
        out.append(sub_node)
    return out


def _svg_canonicalize_path_direction(attrs: dict[str, Any]) -> None:
    """Collapse redundant forward collinear vertices and canonicalize undirected open/closed polygonal paths when no directional semantics apply."""
    segs = attrs.get("d")
    if not isinstance(segs, list) or len(segs) < 2:
        return

    def _is_forward_collinear(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
        abx, aby = b[0] - a[0], b[1] - a[1]
        bcx, bcy = c[0] - b[0], c[1] - b[1]
        acx, acy = c[0] - a[0], c[1] - a[1]
        len_ac = math.hypot(acx, acy)
        if len_ac <= 1e-12:
            return False
        cross = abx * acy - aby * acx
        if abs(cross) > 1e-7 * max(1.0, len_ac):
            return False
        # Require strictly forward progression (dot(AB, BC) > 0) so backtracks A->B->A are NEVER collapsed!
        return (abx * bcx + aby * bcy) > 1e-9

    # 1) Open pure M + L+ polyline: collapse consecutive duplicates and redundant forward collinear vertices
    if (
        isinstance(segs[0], list)
        and segs[0][0] == "M"
        and len(segs[0]) == 3
        and all(isinstance(s, list) and s[0] == "L" and len(s) == 3 for s in segs[1:])
    ):
        pts: list[tuple[float, float]] = [(float(segs[0][1]), float(segs[0][2]))]
        for s in segs[1:]:
            pt = (float(s[1]), float(s[2]))
            if not (math.isclose(pt[0], pts[-1][0], abs_tol=1e-9) and math.isclose(pt[1], pts[-1][1], abs_tol=1e-9)):
                pts.append(pt)
        if len(pts) >= 3:
            cleaned: list[tuple[float, float]] = [pts[0]]
            for pt in pts[1:]:
                while len(cleaned) >= 2 and _is_forward_collinear(cleaned[-2], cleaned[-1], pt):
                    cleaned.pop()
                cleaned.append(pt)
            pts = cleaned
        if len(pts) == 2:
            p0, p1 = pts[0], pts[1]
            if p1 < p0:
                p0, p1 = p1, p0
            attrs["d"] = [["M", p0[0], p0[1]], ["L", p1[0], p1[1]]]
        elif len(pts) >= 3:
            # Undirected open polyline canonical orientation (lexicographically smaller endpoint sequence)
            rev_pts = list(reversed(pts))
            if rev_pts < pts:
                pts = rev_pts
            attrs["d"] = [["M", pts[0][0], pts[0][1]], *(["L", px, py] for px, py in pts[1:])]
        return

    # 2) Closed pure M + L+ + Z polygon: collapse redundant forward collinear vertices and pick canonical cyclic/reversed rotation
    if (
        len(segs) >= 4
        and isinstance(segs[0], list)
        and segs[0][0] == "M"
        and len(segs[0]) == 3
        and segs[-1] == ["Z"]
        and all(isinstance(s, list) and s[0] == "L" and len(s) == 3 for s in segs[1:-1])
    ):
        raw_pts = [(float(segs[0][1]), float(segs[0][2]))] + [(float(s[1]), float(s[2])) for s in segs[1:-1]]
        pts_c: list[tuple[float, float]] = []
        for pt in raw_pts:
            if not pts_c or not (math.isclose(pt[0], pts_c[-1][0], abs_tol=1e-9) and math.isclose(pt[1], pts_c[-1][1], abs_tol=1e-9)):
                pts_c.append(pt)
        if len(pts_c) >= 2 and math.isclose(pts_c[-1][0], pts_c[0][0], abs_tol=1e-9) and math.isclose(pts_c[-1][1], pts_c[0][1], abs_tol=1e-9):
            pts_c.pop()
        changed_c = True
        while changed_c and len(pts_c) >= 4:
            changed_c = False
            n_c = len(pts_c)
            for ci in range(n_c):
                if _is_forward_collinear(pts_c[(ci - 1) % n_c], pts_c[ci], pts_c[(ci + 1) % n_c]):
                    pts_c.pop(ci)
                    changed_c = True
                    break
        if len(pts_c) >= 3:
            rev_c = list(reversed(pts_c))
            cands = [pts_c[sh:] + pts_c[:sh] for sh in range(len(pts_c))]
            cands.extend(rev_c[sh:] + rev_c[:sh] for sh in range(len(rev_c)))
            rot_p = min(cands)
            attrs["d"] = [["M", rot_p[0][0], rot_p[0][1]], *(["L", px, py] for px, py in rot_p[1:]), ["Z"]]


def _svg_can_bake_path(
    node: dict[str, Any],
    extra_mat: tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
) -> bool:
    """Return True iff node is a childless simple-paint <path> whose composed transform is a bakeable similarity."""
    if node["tag"] != "path" or node["children"]:
        return False
    attrs = node["attrib"]
    if not isinstance(attrs.get("d"), list):
        return False
    if any(bk in attrs for bk in _SVG_BAKE_BLOCK_ATTRS):
        return False
    if any(isinstance(attrs.get(pk), str) and "url(" in attrs[pk] for pk in ("fill", "stroke")):
        return False
    mat = _svg_mat_mul(extra_mat, _svg_extract_mat(attrs))
    scale = _svg_similarity_scale(mat)
    if scale is None:
        return False
    if not math.isclose(scale, 1.0, rel_tol=1e-9, abs_tol=1e-12):
        # Refuse to scale viewport/font-relative stroke units (% / em / ex).
        for sk in ("stroke-width", "stroke-dashoffset"):
            sv = attrs.get(sk)
            if isinstance(sv, list) and len(sv) >= 2 and isinstance(sv[1], str) and sv[1] not in ("", "mm"):
                return False
        da = attrs.get("stroke-dasharray")
        if isinstance(da, list) and da != ["none"]:
            for item in da:
                if isinstance(item, list) and len(item) >= 2 and isinstance(item[1], str) and item[1] not in ("", "mm"):
                    return False
    return True


def _svg_bake_path_transform(
    node: dict[str, Any],
    extra_mat: tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
) -> bool:
    """Compose extra_mat * node.transform into static simple-paint <path> geometry & effective stroke dimensions."""
    if not _svg_can_bake_path(node, extra_mat):
        return False
    attrs = node["attrib"]
    mat = _svg_mat_mul(extra_mat, _svg_extract_mat(attrs))
    if all(abs(x - y) <= 1e-12 for x, y in zip(mat, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), strict=True)):
        attrs.pop("transform", None)
        return True
    scale = _svg_similarity_scale(mat)
    if scale is None:
        return False
    a, b, c, d, e, f = mat
    det = a * d - b * c

    def _tx(x: float, y: float) -> tuple[float, float]:
        return (a * x + c * y + e, b * x + d * y + f)

    new_segs: list[Any] = []
    for seg in attrs["d"]:
        if not isinstance(seg, list) or not seg:
            return False
        op = seg[0]
        if op in ("M", "L") and len(seg) == 3:
            nx, ny = _tx(float(seg[1]), float(seg[2]))
            new_segs.append([op, nx, ny])
        elif op == "C" and len(seg) == 7:
            x1, y1 = _tx(float(seg[1]), float(seg[2]))
            x2, y2 = _tx(float(seg[3]), float(seg[4]))
            x3, y3 = _tx(float(seg[5]), float(seg[6]))
            new_segs.append(["C", x1, y1, x2, y2, x3, y3])
        elif op == "Q" and len(seg) == 5:
            x1, y1 = _tx(float(seg[1]), float(seg[2]))
            x2, y2 = _tx(float(seg[3]), float(seg[4]))
            new_segs.append(["Q", x1, y1, x2, y2])
        elif op == "A" and len(seg) == 11:
            acx, acy = _tx(float(seg[1]), float(seg[2]))
            arx, ary = float(seg[3]) * scale, float(seg[4]) * scale
            phi = math.radians(float(seg[5]))
            vx = a * math.cos(phi) + c * math.sin(phi)
            vy = b * math.cos(phi) + d * math.sin(phi)
            nrot = math.degrees(math.atan2(vy, vx)) % 360.0
            if abs(nrot - 360.0) <= 1e-9 or abs(nrot) <= 1e-9:
                nrot = 0.0
            nlarge = float(seg[6])
            nsweep = (1.0 - float(seg[7])) if det < 0.0 else float(seg[7])
            ndtheta = (-float(seg[8])) if det < 0.0 else float(seg[8])
            ax, ay = _tx(float(seg[9]), float(seg[10]))
            new_segs.append(["A", acx, acy, arx, ary, nrot, nlarge, nsweep, ndtheta, ax, ay])
        elif op == "Z":
            new_segs.append(["Z"])
        else:
            return False

    attrs["d"] = new_segs
    attrs.pop("transform", None)

    if not math.isclose(scale, 1.0, rel_tol=1e-9, abs_tol=1e-12):
        is_stroked = ("stroke" in attrs and attrs["stroke"] != "none")
        if "stroke-width" in attrs or is_stroked:
            sw_raw = attrs.get("stroke-width")
            sw_unit = str(sw_raw[1]) if (isinstance(sw_raw, list) and len(sw_raw) >= 2 and isinstance(sw_raw[1], str)) else ""
            sw_val = _svg_num_val(sw_raw, 1.0) if sw_raw is not None else 1.0
            new_sw = sw_val * scale
            if sw_unit == "" and math.isclose(new_sw, 1.0, rel_tol=1e-9, abs_tol=1e-12):
                attrs.pop("stroke-width", None)
            else:
                sw_tag: Any = ["ZERO"] if new_sw == 0.0 else ["NZ", new_sw]
                attrs["stroke-width"] = [sw_tag, sw_unit] if sw_unit else [sw_tag]
        da = attrs.get("stroke-dasharray")
        if isinstance(da, list) and da != ["none"]:
            attrs["stroke-dasharray"] = [
                [float(it[0]) * scale, it[1]] if isinstance(it, list) else float(it) * scale
                for it in da
            ]
        do_raw = attrs.get("stroke-dashoffset")
        if isinstance(do_raw, list) and do_raw:
            do_unit = str(do_raw[1]) if len(do_raw) >= 2 and isinstance(do_raw[1], str) else ""
            new_do = float(do_raw[0]) * scale
            if do_unit == "" and math.isclose(new_do, 0.0, abs_tol=1e-12):
                attrs.pop("stroke-dashoffset", None)
            else:
                attrs["stroke-dashoffset"] = [new_do, do_unit] if do_unit else [new_do]

    if "stroke-dasharray" not in attrs:
        _svg_canonicalize_path_direction(attrs)
    return True


def _svg_to_obj(
    elem: ET.Element,
    prefixes: tuple[str, ...],
    id_map: dict[str, str],
    *,
    has_stylesheet: bool = False,
    has_animation: bool = False,
    inh_opacity: float = 1.0,
    inh_fill_op: float = 1.0,
    inh_stroke_op: float = 1.0,
    inh_stroke_w: tuple[float, str] = (1.0, ""),
    inh_linecap: str = "butt",
    inh_linejoin: str = "miter",
    inh_miterlimit: float = 4.0,
    inh_dasharray: Any = None,
    inh_dashoffset: tuple[float, str] = (0.0, ""),
    inh_fill_rule: str = "nonzero",
    inh_clip_rule: str = "nonzero",
    inh_has_marker: bool = False,
    inh_has_paint_server: bool = False,
    inh_fill: str = "#000000",
    inh_stroke: str = "none",
    in_template: bool = False,
    inh_xml_space: str = "default",
    inh_extra_pres: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    if not elem.tag.startswith(f"{{{_SVG_NS}}}"):
        return None, f"non_svg_namespace:{elem.tag}"
    tag = elem.tag[len(_SVG_NS) + 2 :]
    raw_attrib: dict[str, str] = dict(elem.attrib)
    # When no <style> stylesheet is present, promote simple inline presentation CSS declarations
    # into the same normalized attribute map (respecting CSS inline > presentation attribute precedence).
    if not has_stylesheet and "style" in raw_attrib:
        style_raw = raw_attrib["style"]
        rem_decls: list[str] = []
        promoted: dict[str, str] = {}
        can_promote = True
        for part in style_raw.split(";"):
            ps = part.strip()
            if not ps:
                continue
            if ":" not in ps or "!important" in ps.lower():
                can_promote = False
                break
            pk, pv = ps.split(":", 1)
            pk_l = pk.strip().lower()
            pv_s = pv.strip()
            if not pk_l or not pv_s:
                can_promote = False
                break
            if pk_l in _SVG_PRESENTATION_PROPS:
                promoted[pk_l] = pv_s
            else:
                rem_decls.append(f"{pk_l}:{pv_s}")
        if can_promote and promoted:
            raw_attrib.update(promoted)
            if rem_decls:
                raw_attrib["style"] = ";".join(rem_decls)
            else:
                raw_attrib.pop("style", None)
    child_opacity = 1.0
    child_fill_op = inh_fill_op
    child_stroke_op = inh_stroke_op
    child_stroke_w = inh_stroke_w
    child_linecap = inh_linecap
    child_linejoin = inh_linejoin
    child_miterlimit = inh_miterlimit
    eff_inh_dasharray = ["none"] if inh_dasharray is None else inh_dasharray
    child_dasharray = eff_inh_dasharray
    child_dashoffset = inh_dashoffset
    child_fill_rule = inh_fill_rule
    child_clip_rule = inh_clip_rule
    child_has_marker = inh_has_marker
    child_has_paint_server = inh_has_paint_server
    child_fill = inh_fill
    child_stroke = inh_stroke
    cur_in_template = in_template or (tag in ("defs", "marker", "pattern", "clipPath", "mask", "symbol", "linearGradient", "radialGradient", "stop", "use"))
    child_xml_space = inh_xml_space
    if _SVG_XML_SPACE in raw_attrib:
        xs_v = raw_attrib[_SVG_XML_SPACE].strip().lower()
        if xs_v in ("preserve", "default"):
            child_xml_space = xs_v
    child_extra_pres: dict[str, Any] = dict(inh_extra_pres) if inh_extra_pres else {}
    attrs: dict[str, Any] = {}
    for k, v in sorted(raw_attrib.items()):
        if k.startswith("{"):
            ns, local = k[1:].split("}", 1)
            ak = f"{{{ns}}}{local}"
        else:
            ak = k
        if ak == "data-object":
            attrs[ak] = "<OBJ>"
        elif ak in _SVG_INHERITABLE_GRP_PROPS and v.strip().lower() == "inherit":
            if has_stylesheet or has_animation:
                attrs[ak] = "inherit"
            continue
        elif ak == "opacity" and v.strip().lower() == "inherit":
            if has_stylesheet or has_animation:
                attrs[ak] = "inherit"
            else:
                child_opacity = inh_opacity
                if not math.isclose(child_opacity, 1.0, rel_tol=0.0, abs_tol=1e-9):
                    attrs["opacity"] = [["ZERO"]] if child_opacity == 0.0 else [["NZ", child_opacity]]
            continue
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
            if ak == "transform" and parsed == []:
                continue
            if (
                not has_stylesheet
                and not has_animation
                and ak in _SVG_ZERO_DEFAULT_ATTRS.get(tag, ())
                and isinstance(parsed, list)
                and len(parsed) == 1
                and isinstance(parsed[0], (int, float))
                and parsed[0] == 0.0
            ):
                continue
            if ak in ("opacity", "fill-opacity", "stroke-opacity") and isinstance(parsed, list) and parsed and isinstance(parsed[0], list):
                op_num = 0.0 if parsed[0][0] == "ZERO" else float(parsed[0][1])
                if len(parsed) == 2 and parsed[1] == "%":
                    op_num = op_num / 100.0
                # Store canonical fraction so opacity="0.5" and opacity="50%" compare equal.
                parsed = [["ZERO"]] if op_num == 0.0 else [["NZ", op_num]]
                if ak == "fill-opacity":
                    child_fill_op = op_num
                    if not has_stylesheet and not has_animation and math.isclose(op_num, inh_fill_op, rel_tol=0.0, abs_tol=1e-9):
                        continue
                elif ak == "stroke-opacity":
                    child_stroke_op = op_num
                    if not has_stylesheet and not has_animation and math.isclose(op_num, inh_stroke_op, rel_tol=0.0, abs_tol=1e-9):
                        continue
                elif not has_stylesheet and not has_animation and math.isclose(op_num, 1.0, rel_tol=0.0, abs_tol=1e-9):
                    child_opacity = op_num
                    continue
                elif ak == "opacity":
                    child_opacity = op_num
            elif ak == "stroke-width" and isinstance(parsed, list) and parsed and isinstance(parsed[0], list):
                sw_num = 0.0 if parsed[0][0] == "ZERO" else float(parsed[0][1])
                sw_unit = str(parsed[1]) if len(parsed) >= 2 and isinstance(parsed[1], str) else ""
                child_stroke_w = (sw_num, sw_unit)
                if not has_stylesheet and not has_animation and sw_unit == inh_stroke_w[1] and math.isclose(sw_num, inh_stroke_w[0], rel_tol=0.0, abs_tol=1e-9):
                    continue
            elif ak == "stroke-miterlimit" and isinstance(parsed, list) and parsed and isinstance(parsed[0], (int, float)):
                ml_num = float(parsed[0])
                child_miterlimit = ml_num
                if not has_stylesheet and not has_animation and math.isclose(ml_num, inh_miterlimit, rel_tol=0.0, abs_tol=1e-9):
                    continue
            elif ak == "stroke-dasharray":
                child_dasharray = parsed
                if not has_stylesheet and not has_animation and parsed == eff_inh_dasharray:
                    continue
            elif ak == "stroke-dashoffset" and isinstance(parsed, list) and parsed and isinstance(parsed[0], (int, float)):
                do_num = float(parsed[0])
                do_unit = str(parsed[1]) if len(parsed) >= 2 and isinstance(parsed[1], str) else ""
                child_dashoffset = (do_num, do_unit)
                if not has_stylesheet and not has_animation and do_unit == inh_dashoffset[1] and math.isclose(do_num, inh_dashoffset[0], rel_tol=0.0, abs_tol=1e-9):
                    continue
            if ak in ("font-size",):
                child_extra_pres[ak] = parsed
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
            norm_v = " ".join(vm.split())
            if ak in ("stroke-linecap", "stroke-linejoin", "fill-rule", "clip-rule"):
                low_v = norm_v.lower()
                if ak == "stroke-linecap":
                    child_linecap = low_v
                    if not has_stylesheet and not has_animation and low_v == inh_linecap:
                        continue
                elif ak == "stroke-linejoin":
                    child_linejoin = low_v
                    if not has_stylesheet and not has_animation and low_v == inh_linejoin:
                        continue
                elif ak == "fill-rule":
                    child_fill_rule = low_v
                    if not has_stylesheet and not has_animation and low_v == inh_fill_rule:
                        continue
                elif ak == "clip-rule":
                    child_clip_rule = low_v
                    if not has_stylesheet and not has_animation and low_v == inh_clip_rule:
                        continue
                attrs[ak] = low_v
            else:
                norm_val = _normalize_svg_paint(norm_v) if ak in _SVG_PAINT_ATTRS else norm_v
                if ak == "fill":
                    child_fill = norm_val
                    child_has_paint_server = child_has_paint_server or ("url(" in norm_val)
                    if not has_stylesheet and not has_animation and not cur_in_template and norm_val == inh_fill:
                        continue
                elif ak == "stroke":
                    child_stroke = norm_val
                    child_has_paint_server = child_has_paint_server or ("url(" in norm_val)
                    if not has_stylesheet and not has_animation and not cur_in_template and norm_val == inh_stroke:
                        continue
                elif ak in ("marker", "marker-start", "marker-mid", "marker-end"):
                    child_has_marker = norm_v.lower() != "none"
                    child_extra_pres[ak] = norm_val
                elif ak in _SVG_INHERITABLE_GRP_PROPS:
                    child_extra_pres[ak] = norm_val
                attrs[ak] = norm_val

    # In static unstyled non-template SVGs, materialize effective non-default inherited presentation properties
    # onto leaf graphics elements so flattening purely-inheritable <g> wrappers yields identical leaf styles!
    if not has_stylesheet and not has_animation and not cur_in_template and tag in _SVG_LEAF_PAINT_TAGS:
        if child_fill != "#000000":
            attrs["fill"] = child_fill
        else:
            attrs.pop("fill", None)
        if child_stroke != "none":
            attrs["stroke"] = child_stroke
        else:
            attrs.pop("stroke", None)
        if not math.isclose(child_fill_op, 1.0, rel_tol=0.0, abs_tol=1e-9):
            attrs["fill-opacity"] = [["ZERO"]] if child_fill_op == 0.0 else [["NZ", child_fill_op]]
        else:
            attrs.pop("fill-opacity", None)
        if not math.isclose(child_stroke_op, 1.0, rel_tol=0.0, abs_tol=1e-9):
            attrs["stroke-opacity"] = [["ZERO"]] if child_stroke_op == 0.0 else [["NZ", child_stroke_op]]
        else:
            attrs.pop("stroke-opacity", None)
        if child_stroke_w != (1.0, ""):
            sw_tag: Any = ["ZERO"] if child_stroke_w[0] == 0.0 else ["NZ", child_stroke_w[0]]
            attrs["stroke-width"] = [sw_tag, child_stroke_w[1]] if child_stroke_w[1] else [sw_tag]
        else:
            attrs.pop("stroke-width", None)
        if child_linecap != "butt":
            attrs["stroke-linecap"] = child_linecap
        else:
            attrs.pop("stroke-linecap", None)
        if child_linejoin != "miter":
            attrs["stroke-linejoin"] = child_linejoin
        else:
            attrs.pop("stroke-linejoin", None)
        if not math.isclose(child_miterlimit, 4.0, rel_tol=0.0, abs_tol=1e-9):
            attrs["stroke-miterlimit"] = [child_miterlimit]
        else:
            attrs.pop("stroke-miterlimit", None)
        if child_dasharray != ["none"]:
            attrs["stroke-dasharray"] = child_dasharray
        else:
            attrs.pop("stroke-dasharray", None)
        if child_dashoffset != (0.0, ""):
            attrs["stroke-dashoffset"] = [child_dashoffset[0], child_dashoffset[1]] if child_dashoffset[1] else [child_dashoffset[0]]
        else:
            attrs.pop("stroke-dashoffset", None)
        if child_fill_rule != "nonzero":
            attrs["fill-rule"] = child_fill_rule
        else:
            attrs.pop("fill-rule", None)
        if child_clip_rule != "nonzero":
            attrs["clip-rule"] = child_clip_rule
        else:
            attrs.pop("clip-rule", None)
        for ek, ev in child_extra_pres.items():
            attrs.setdefault(ek, ev)
    def _norm_svg_text_run(raw_s: str, *, preserve: bool, strip_lead: bool, strip_trail: bool) -> str:
        s_m = mask_text(raw_s, prefixes)
        if preserve:
            return re.sub(r"[\t\r\n]", " ", s_m)
        s_c = re.sub(r"\s+", " ", s_m)
        if strip_lead:
            s_c = s_c.lstrip(" ")
        if strip_trail:
            s_c = s_c.rstrip(" ")
        return s_c

    is_text_container = tag in ("text", "tspan", "textPath")
    children = []
    child_list = list(elem)
    for ci, c in enumerate(child_list):
        co, cerr = _svg_to_obj(
            c, prefixes, id_map,
            has_stylesheet=has_stylesheet, has_animation=has_animation,
            inh_opacity=child_opacity,
            inh_fill_op=child_fill_op, inh_stroke_op=child_stroke_op, inh_stroke_w=child_stroke_w,
            inh_linecap=child_linecap, inh_linejoin=child_linejoin, inh_miterlimit=child_miterlimit,
            inh_dasharray=child_dasharray, inh_dashoffset=child_dashoffset,
            inh_fill_rule=child_fill_rule, inh_clip_rule=child_clip_rule,
            inh_has_marker=child_has_marker, inh_has_paint_server=child_has_paint_server,
            inh_fill=child_fill, inh_stroke=child_stroke, in_template=cur_in_template,
            inh_xml_space=child_xml_space, inh_extra_pres=child_extra_pres,
        )
        if cerr is not None:
            return None, cerr
        tail_raw = c.tail or ""
        if is_text_container:
            tail = _norm_svg_text_run(
                tail_raw,
                preserve=(child_xml_space == "preserve"),
                strip_lead=False,
                strip_trail=(tag == "text" and ci == len(child_list) - 1),
            )
            if tail:
                co["tail"] = tail
        else:
            tail = tail_raw.strip()
            if tail:
                co["tail"] = " ".join(tail.split())
        if (
            not has_stylesheet
            and not has_animation
            and not cur_in_template
            and co["tag"] == "g"
            and all(ak_c in _SVG_INHERITABLE_GRP_PROPS for ak_c in co["attrib"])
            and not co.get("text")
            and "tail" not in co
        ):
            for gc in co["children"]:
                children.extend(_svg_split_unfilled_stroke_subpaths(gc))
        elif (
            not has_stylesheet
            and not has_animation
            and not cur_in_template
            and co["tag"] == "g"
            and "transform" in co["attrib"]
            and all(ak_c in (_SVG_INHERITABLE_GRP_PROPS | {"transform"}) for ak_c in co["attrib"])
            and not co.get("text")
            and "tail" not in co
            and co["children"]
            and all(_svg_can_bake_path(gc, _svg_extract_mat(co["attrib"])) for gc in co["children"])
        ):
            g_mat = _svg_extract_mat(co["attrib"])
            for gc in co["children"]:
                _svg_bake_path_transform(gc, g_mat)
                _svg_try_arc_loop_to_ellipse(gc)
                children.extend(_svg_split_unfilled_stroke_subpaths(gc))
        elif not has_stylesheet and not has_animation and not cur_in_template:
            children.extend(_svg_split_unfilled_stroke_subpaths(co))
        else:
            children.append(co)
    # Canonicalize commuting static sibling runs (disjoint painted bounds or identical opaque monochrome color)
    # inside <svg> and <g> containers using a canonical topological sort that preserves exact Z-order for any
    # potentially overlapping elements with distinct paint or transparency.
    if tag in ("svg", "g") and len(children) > 1 and not has_stylesheet and not has_animation and not cur_in_template:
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
            min_x = min(p[0] for p in tpts)
            min_y = min(p[1] for p in tpts)
            max_x = max(p[0] for p in tpts)
            max_y = max(p[1] for p in tpts)
            # Expand bounding box by painted stroke half-width + cap/miter safety margin (return None on non-user units).
            stroke_v = at.get("stroke")
            if stroke_v != "none":
                sw_raw = at.get("stroke-width")
                if isinstance(sw_raw, list) and len(sw_raw) >= 2 and isinstance(sw_raw[1], str) and sw_raw[1] not in ("", "mm"):
                    return None
                sw_val = abs(_svg_num_val(sw_raw, 1.0)) if sw_raw is not None else 1.0
                pad = max(0.5 * sw_val, 0.5) * max(math.hypot(a, b), math.hypot(c, d))
                min_x -= pad
                min_y -= pad
                max_x += pad
                max_y += pad
            return (min_x, min_y, max_x, max_y)

        def _svg_norm_color(raw: Any) -> str | None:
            if not isinstance(raw, str):
                return None
            c = _normalize_svg_paint(raw)
            return "none" if c in ("none", "transparent") else c

        def _svg_monochrome_opaque_color(node: dict[str, Any], inh_fill: str | None = "#000000", inh_stroke: str | None = "none") -> str | None:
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
                return None
            return next(iter(painted)) if len(painted) == 1 else None

        def _view_labels_commute(
            run_items: list[dict[str, Any]],
            boxes: list[tuple[float, float, float, float] | None],
        ) -> bool:
            root_fill = _svg_norm_color(attrs.get("fill")) if "fill" in attrs else ("#000000" if tag == "svg" else None)
            root_stroke = _svg_norm_color(attrs.get("stroke")) if "stroke" in attrs else ("none" if tag == "svg" else None)
            monos = [_svg_monochrome_opaque_color(it, root_fill, root_stroke) for it in run_items]
            for bi in range(len(run_items)):
                for bj in range(bi + 1, len(run_items)):
                    ba, bb = boxes[bi], boxes[bj]
                    if ba is not None and bb is not None:
                        if ba[2] < bb[0] or bb[2] < ba[0] or ba[3] < bb[1] or bb[3] < ba[1]:
                            continue
                    if monos[bi] is not None and monos[bi] == monos[bj]:
                        continue
                    return False
            return True

        if tag == "svg":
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

        # Canonical topological sort of contiguous static leaf runs (e.g. sketch/HLR strokes):
        # disjoint painted elements or identical opaque monochrome elements commute; overlapping elements with
        # different paint or transparency keep strict painter's-algorithm Z-order.
        def _is_sortable_static_leaf(node: dict[str, Any]) -> bool:
            if node["tag"] not in ("path", "ellipse", "circle", "rect", "line", "polyline", "polygon") or node["children"]:
                return False
            at = node["attrib"]
            if any(bk in at for bk in ("id", "class", "style", "filter", "mask", "clip-path", "marker", "marker-start", "marker-mid", "marker-end")):
                return False
            if any(isinstance(at.get(pk), str) and "url(" in at[pk] for pk in ("fill", "stroke")):
                return False
            return True

        def _topo_canonicalize_leaf_run(run_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            n_r = len(run_items)
            if n_r <= 1 or n_r > 1500:
                return run_items
            boxes = [_svg_node_bbox(it, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)) for it in run_items]
            c_fill = _svg_norm_color(attrs.get("fill")) if "fill" in attrs else ("#000000" if tag == "svg" else None)
            c_stroke = _svg_norm_color(attrs.get("stroke")) if "stroke" in attrs else ("none" if tag == "svg" else None)
            monos = [_svg_monochrome_opaque_color(it, c_fill, c_stroke) for it in run_items]
            keys = [json.dumps(it, sort_keys=True) for it in run_items]
            adj: list[list[int]] = [[] for _ in range(n_r)]
            indeg = [0] * n_r
            for i_l in range(n_r):
                ba = boxes[i_l]
                ma = monos[i_l]
                for j_l in range(i_l + 1, n_r):
                    bb = boxes[j_l]
                    if ba is not None and bb is not None:
                        if ba[2] < bb[0] - 1e-6 or bb[2] < ba[0] - 1e-6 or ba[3] < bb[1] - 1e-6 or bb[3] < ba[1] - 1e-6:
                            continue
                    if ma is not None and ma == monos[j_l]:
                        continue
                    adj[i_l].append(j_l)
                    indeg[j_l] += 1
            heap: list[tuple[str, int]] = [(keys[i_l], i_l) for i_l in range(n_r) if indeg[i_l] == 0]
            heapq.heapify(heap)
            ordered: list[dict[str, Any]] = []
            while heap:
                _, cur_i = heapq.heappop(heap)
                ordered.append(run_items[cur_i])
                for nxt_i in adj[cur_i]:
                    indeg[nxt_i] -= 1
                    if indeg[nxt_i] == 0:
                        heapq.heappush(heap, (keys[nxt_i], nxt_i))
            return ordered if len(ordered) == n_r else run_items

        leaf_canon: list[dict[str, Any]] = []
        li_idx = 0
        while li_idx < len(children):
            if _is_sortable_static_leaf(children[li_idx]):
                lj = li_idx + 1
                while lj < len(children) and _is_sortable_static_leaf(children[lj]):
                    lj += 1
                leaf_canon.extend(_topo_canonicalize_leaf_run(children[li_idx:lj]))
                li_idx = lj
            else:
                leaf_canon.append(children[li_idx])
                li_idx += 1
        children = leaf_canon
    text_raw = elem.text or ""
    if tag == "style":
        # Map CSS #id selectors through document id_map so renaming an id onto a styled selector cannot hide mismatches.
        def _repl_style_id(m: re.Match[str]) -> str:
            ident = m.group(1)
            return f"#{id_map[ident]}" if ident in id_map else m.group(0)

        text = " ".join(_SVG_STYLE_ID_RE.sub(_repl_style_id, mask_text(text_raw, prefixes)).split())
    elif tag in ("text", "tspan", "textPath"):
        text = _norm_svg_text_run(
            text_raw,
            preserve=(child_xml_space == "preserve"),
            strip_lead=(tag == "text"),
            strip_trail=(tag == "text" and not child_list),
        )
    else:
        text = text_raw.strip()
    # Canonicalize simple unstyled static <circle> to equal-axis <ellipse> and <line>/<rect>/<polyline>/<polygon> to <path>.
    if (
        tag == "circle"
        and not has_stylesheet
        and not has_animation
        and not cur_in_template
        and not children
        and "id" not in attrs
        and "class" not in attrs
        and "style" not in attrs
        and "r" in attrs
    ):
        r_val = attrs.pop("r")
        attrs["rx"] = copy.deepcopy(r_val)
        attrs["ry"] = copy.deepcopy(r_val)
        tag = "ellipse"
    if (
        tag in ("line", "rect", "polyline", "polygon")
        and not has_stylesheet
        and not has_animation
        and not cur_in_template
        and not children
        and "id" not in attrs
        and "class" not in attrs
        and "style" not in attrs
    ):
        def _unitless_coord(ck: str) -> float | None:
            if ck not in attrs:
                return 0.0
            cv = attrs[ck]
            if isinstance(cv, list) and len(cv) == 1 and isinstance(cv[0], (int, float)):
                return float(cv[0])
            return None

        if tag == "line":
            lx1, ly1, lx2, ly2 = (_unitless_coord("x1"), _unitless_coord("y1"), _unitless_coord("x2"), _unitless_coord("y2"))
            if lx1 is not None and ly1 is not None and lx2 is not None and ly2 is not None:
                for ck in ("x1", "y1", "x2", "y2"):
                    attrs.pop(ck, None)
                attrs["d"] = [["M", lx1, ly1], ["L", lx2, ly2]]
                tag = "path"
        elif tag == "rect":
            rx_v, ry_v = _unitless_coord("rx"), _unitless_coord("ry")
            if rx_v == 0.0 and ry_v == 0.0:
                rx0, ry0, rw, rh = (_unitless_coord("x"), _unitless_coord("y"), _unitless_coord("width"), _unitless_coord("height"))
                if rx0 is not None and ry0 is not None and rw is not None and rh is not None and rw > 0.0 and rh > 0.0:
                    for ck in ("x", "y", "width", "height", "rx", "ry"):
                        attrs.pop(ck, None)
                    attrs["d"] = [
                        ["M", rx0, ry0],
                        ["L", rx0 + rw, ry0],
                        ["L", rx0 + rw, ry0 + rh],
                        ["L", rx0, ry0 + rh],
                        ["Z"],
                    ]
                    tag = "path"
        elif tag in ("polyline", "polygon") and isinstance(attrs.get("points"), list) and len(attrs["points"]) >= 4 and len(attrs["points"]) % 2 == 0:
            raw_pts = attrs.pop("points")
            pts_seq = [(float(raw_pts[i]), float(raw_pts[i + 1])) for i in range(0, len(raw_pts), 2)]
            segs_p: list[Any] = [["M", pts_seq[0][0], pts_seq[0][1]], *(["L", px, py] for px, py in pts_seq[1:])]
            if tag == "polygon":
                segs_p.append(["Z"])
            attrs["d"] = segs_p
            tag = "path"
    # Bake local similarity transforms into static unstyled simple-paint <path> geometry & effective stroke dimensions.
    if (
        tag == "path"
        and "transform" in attrs
        and not has_stylesheet
        and not has_animation
        and not cur_in_template
        and not children
        and not child_has_marker
        and not child_has_paint_server
    ):
        _tmp_node = {"tag": tag, "attrib": attrs, "text": text, "children": children}
        _svg_bake_path_transform(_tmp_node)
    # Canonicalize undirected single-segment paths and cyclic closed polygonal paths/polygons
    # ONLY when no directional semantics apply (no stylesheet/animation/id/markers/dashes/paint-server url, including inherited).
    has_dir_semantics = (
        has_stylesheet
        or has_animation
        or ("id" in attrs)
        or child_has_marker
        or child_has_paint_server
        or any(mk in attrs for mk in ("marker", "marker-start", "marker-mid", "marker-end", "class", "style"))
        or (child_dasharray != ["none"])
        or any(isinstance(attrs.get(pk), str) and "url(" in attrs[pk] for pk in ("fill", "stroke"))
    )
    if not has_dir_semantics and not children:
        if tag == "path" and isinstance(attrs.get("d"), list):
            _arc_node = {"tag": tag, "attrib": attrs, "text": text, "children": children}
            if not cur_in_template and _svg_try_arc_loop_to_ellipse(_arc_node):
                tag = _arc_node["tag"]
            else:
                _svg_canonicalize_path_direction(attrs)
        elif tag == "polygon" and isinstance(attrs.get("points"), list) and len(attrs["points"]) >= 6 and len(attrs["points"]) % 2 == 0:
            raw_pts = attrs["points"]
            pts_c = [(float(raw_pts[i]), float(raw_pts[i + 1])) for i in range(0, len(raw_pts), 2)]
            rev_c = list(reversed(pts_c))
            cands = [pts_c[sh:] + pts_c[:sh] for sh in range(len(pts_c))]
            cands.extend(rev_c[sh:] + rev_c[:sh] for sh in range(len(rev_c)))
            rot_p = min(cands)
            attrs["points"] = [coord for pt in rot_p for coord in pt]
    return {"tag": tag, "attrib": attrs, "text": text, "children": children}, None


def compare_svg(
    ref_text: str | bytes,
    sub_text: str | bytes,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Compare SVG XML documents semantically (strict SVG namespace, XML encoding, ID/ref integrity, geometry tolerance)."""
    try:
        r_root = ET.fromstring(ref_text)
        s_root = ET.fromstring(sub_text)
    except (ET.ParseError, LookupError, ValueError, RecursionError) as exc:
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
        _anim_tags = {
            f"{{{_SVG_NS}}}animate",
            f"{{{_SVG_NS}}}set",
            f"{{{_SVG_NS}}}animateTransform",
            f"{{{_SVG_NS}}}animateMotion",
            f"{{{_SVG_NS}}}animateColor",
        }
        r_has_style = any(el.tag == f"{{{_SVG_NS}}}style" for el in r_root.iter())
        s_has_style = any(el.tag == f"{{{_SVG_NS}}}style" for el in s_root.iter())
        r_has_anim = any(el.tag in _anim_tags for el in r_root.iter())
        s_has_anim = any(el.tag in _anim_tags for el in s_root.iter())
        ro, rerr = _svg_to_obj(r_root, ref_prefixes, r_ids, has_stylesheet=r_has_style, has_animation=r_has_anim)
        if rerr is not None:
            return False, f"ref_{rerr}"
        so, serr = _svg_to_obj(s_root, sub_prefixes, s_ids, has_stylesheet=s_has_style, has_animation=s_has_anim)
        if serr is not None:
            return False, f"sub_{serr}"
        ok = _json_close(ro, so, rel_tol=1e-6, abs_tol=1e-5)
        return ok, "svg_match" if ok else "svg_mismatch"
    except RecursionError:
        return False, "svg_too_deep"


_GLTF_COMP_SIZES = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
_GLTF_TYPE_COMPS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
_GLTF_EXACT_INT_KEYS = {
    "byteLength", "byteOffset", "byteStride", "buffer", "bufferView", "componentType",
    "count", "target", "mode", "indices", "material", "mesh", "node", "camera",
    "skin", "sampler", "source", "scene", "texCoord", "wrapS", "wrapT", "magFilter", "minFilter",
}


def _validate_gltf_structure(doc: dict[str, Any]) -> tuple[bool, str]:
    """Validate glTF 2.0 object-scoped integer layout fields, enums, sparse accessors, and bufferView/accessor bounds."""
    def _is_int(v: Any) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    bufs = doc.get("buffers") or []
    bvs = doc.get("bufferViews") or []
    accs = doc.get("accessors") or []
    meshes = doc.get("meshes") or []
    if not isinstance(bufs, list) or not isinstance(bvs, list) or not isinstance(accs, list) or not isinstance(meshes, list):
        return False, "gltf_invalid_top_level_arrays"
    if "scene" in doc and not _is_int(doc["scene"]):
        return False, f"gltf_invalid_scene:{doc['scene']!r}"
    buf_lens: list[int] = []
    for bi, b in enumerate(bufs):
        if not isinstance(b, dict) or not _is_int(b.get("byteLength")) or b["byteLength"] < 0:
            return False, f"gltf_invalid_buffer_byteLength:{bi}"
        buf_lens.append(b["byteLength"])
    bv_info: list[tuple[int, int | None]] = []
    for vi, bv in enumerate(bvs):
        if not isinstance(bv, dict):
            return False, f"gltf_invalid_bufferView:{vi}"
        bidx = bv.get("buffer")
        blen = bv.get("byteLength")
        boff = bv.get("byteOffset", 0)
        bstr = bv.get("byteStride")
        btgt = bv.get("target")
        if not _is_int(bidx) or bidx < 0 or bidx >= len(buf_lens):
            return False, f"gltf_invalid_bufferView_buffer:{vi}"
        if not _is_int(blen) or blen <= 0 or not _is_int(boff) or boff < 0:
            return False, f"gltf_invalid_bufferView_bounds:{vi}"
        if boff + blen > buf_lens[bidx]:
            return False, f"gltf_bufferView_exceeds_buffer:{vi}({boff + blen}>{buf_lens[bidx]})"
        if bstr is not None and (not _is_int(bstr) or bstr < 4 or bstr > 252 or bstr % 4 != 0):
            return False, f"gltf_invalid_bufferView_stride:{vi}:{bstr}"
        if btgt is not None and (not _is_int(btgt) or btgt not in (34962, 34963)):
            return False, f"gltf_invalid_bufferView_target:{vi}:{btgt}"
        bv_info.append((blen, bstr))
    for ai, acc in enumerate(accs):
        if not isinstance(acc, dict):
            return False, f"gltf_invalid_accessor:{ai}"
        ctype = acc.get("componentType")
        atype = acc.get("type")
        cnt = acc.get("count")
        aoff = acc.get("byteOffset", 0)
        if not _is_int(ctype) or ctype not in _GLTF_COMP_SIZES:
            return False, f"gltf_invalid_accessor_componentType:{ai}:{ctype!r}"
        if not isinstance(atype, str) or atype not in _GLTF_TYPE_COMPS:
            return False, f"gltf_invalid_accessor_type:{ai}:{atype!r}"
        if not _is_int(cnt) or cnt < 1 or not _is_int(aoff) or aoff < 0:
            return False, f"gltf_invalid_accessor_count_or_offset:{ai}"
        csize = _GLTF_COMP_SIZES[ctype]
        if aoff % csize != 0:
            return False, f"gltf_unaligned_accessor_offset:{ai}"
        if atype == "MAT2":
            elem_bytes = 2 * (((2 * csize + 3) // 4) * 4)
        elif atype == "MAT3":
            elem_bytes = 3 * (((3 * csize + 3) // 4) * 4)
        elif atype == "MAT4":
            elem_bytes = 4 * (((4 * csize + 3) // 4) * 4)
        else:
            elem_bytes = csize * _GLTF_TYPE_COMPS[atype]
        if "bufferView" in acc:
            vidx = acc["bufferView"]
            if not _is_int(vidx) or vidx < 0 or vidx >= len(bv_info):
                return False, f"gltf_invalid_accessor_bufferView:{ai}"
            vlen, vstr = bv_info[vidx]
            if vstr is not None and vstr < elem_bytes:
                return False, f"gltf_accessor_stride_too_small:{ai}"
            stride = vstr if vstr is not None else elem_bytes
            needed = aoff + (cnt - 1) * stride + elem_bytes
            if needed > vlen:
                return False, f"gltf_accessor_exceeds_bufferView:{ai}({needed}>{vlen})"
        if "sparse" in acc:
            sp = acc["sparse"]
            if not isinstance(sp, dict):
                return False, f"gltf_invalid_accessor_sparse:{ai}"
            scnt = sp.get("count")
            sidx = sp.get("indices")
            sval = sp.get("values")
            if not _is_int(scnt) or scnt < 1 or scnt > cnt or not isinstance(sidx, dict) or not isinstance(sval, dict):
                return False, f"gltf_invalid_sparse_fields:{ai}"
            ic = sidx.get("componentType")
            iv = sidx.get("bufferView")
            ioff = sidx.get("byteOffset", 0)
            if not _is_int(ic) or ic not in (5121, 5123, 5125) or not _is_int(iv) or iv < 0 or iv >= len(bv_info) or not _is_int(ioff) or ioff < 0:
                return False, f"gltf_invalid_sparse_indices:{ai}"
            if ioff + scnt * _GLTF_COMP_SIZES[ic] > bv_info[iv][0]:
                return False, f"gltf_sparse_indices_oob:{ai}"
            vv = sval.get("bufferView")
            voff = sval.get("byteOffset", 0)
            if not _is_int(vv) or vv < 0 or vv >= len(bv_info) or not _is_int(voff) or voff < 0:
                return False, f"gltf_invalid_sparse_values:{ai}"
            if voff + scnt * elem_bytes > bv_info[vv][0]:
                return False, f"gltf_sparse_values_oob:{ai}"
    for mi, mesh in enumerate(meshes):
        if not isinstance(mesh, dict):
            return False, f"gltf_invalid_mesh:{mi}"
        prims = mesh.get("primitives") or []
        if not isinstance(prims, list):
            return False, f"gltf_invalid_mesh_primitives:{mi}"
        for pi, prim in enumerate(prims):
            if not isinstance(prim, dict):
                return False, f"gltf_invalid_primitive:{mi}:{pi}"
            if "mode" in prim and (not _is_int(prim["mode"]) or prim["mode"] < 0 or prim["mode"] > 6):
                return False, f"gltf_invalid_primitive_mode:{mi}:{pi}:{prim['mode']!r}"
            if "indices" in prim and (not _is_int(prim["indices"]) or prim["indices"] < 0 or prim["indices"] >= len(accs)):
                return False, f"gltf_invalid_primitive_indices:{mi}:{pi}:{prim['indices']!r}"
            if "material" in prim and not _is_int(prim["material"]):
                return False, f"gltf_invalid_primitive_material:{mi}:{pi}"
            attrs_p = prim.get("attributes")
            if isinstance(attrs_p, dict):
                for ak, av in attrs_p.items():
                    if not _is_int(av) or av < 0 or av >= len(accs):
                        return False, f"gltf_invalid_primitive_attr:{mi}:{pi}:{ak}"
    nodes = doc.get("nodes") or []
    scenes = doc.get("scenes") or []
    if not isinstance(nodes, list) or not isinstance(scenes, list):
        return False, "gltf_invalid_nodes_or_scenes"
    for ni, nd in enumerate(nodes):
        if not isinstance(nd, dict):
            return False, f"gltf_invalid_node:{ni}"
        if "children" in nd:
            ch = nd["children"]
            if not isinstance(ch, list) or any(not _is_int(cid) or cid < 0 or cid >= len(nodes) for cid in ch):
                return False, f"gltf_invalid_node_children:{ni}"
        if "mesh" in nd and (not _is_int(nd["mesh"]) or nd["mesh"] < 0 or nd["mesh"] >= len(meshes)):
            return False, f"gltf_invalid_node_mesh:{ni}"
        if "rotation" in nd:
            rot = nd["rotation"]
            if (
                not isinstance(rot, list)
                or len(rot) != 4
                or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)) for v in rot)
            ):
                return False, f"gltf_invalid_node_rotation:{ni}"
            rnorm = math.sqrt(sum(float(v) * float(v) for v in rot))
            if abs(rnorm - 1.0) > 1e-3:
                return False, f"gltf_non_unit_node_rotation:{ni}:{rnorm:.6f}"
    for si, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            return False, f"gltf_invalid_scene_obj:{si}"
        if "nodes" in sc:
            sn = sc["nodes"]
            if not isinstance(sn, list) or any(not _is_int(nid) or nid < 0 or nid >= len(nodes) for nid in sn):
                return False, f"gltf_invalid_scene_nodes:{si}"
    return True, "ok"


def _normalize_gltf_defaults(doc: dict[str, Any]) -> dict[str, Any]:
    """Normalize specified glTF 2.0 default property values so omitted and explicit defaults compare equal."""
    out = json.loads(json.dumps(doc))
    for bv in out.get("bufferViews") or []:
        if isinstance(bv, dict):
            bv.setdefault("byteOffset", 0)
    for acc in out.get("accessors") or []:
        if isinstance(acc, dict):
            acc.setdefault("byteOffset", 0)
            acc.setdefault("normalized", False)
            if isinstance(acc.get("sparse"), dict):
                for sub_k in ("indices", "values"):
                    if isinstance(acc["sparse"].get(sub_k), dict):
                        acc["sparse"][sub_k].setdefault("byteOffset", 0)
    for mesh in out.get("meshes") or []:
        if isinstance(mesh, dict):
            for prim in mesh.get("primitives") or []:
                if isinstance(prim, dict):
                    prim.setdefault("mode", 4)
    _id_mat = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    for nd in out.get("nodes") or []:
        if not isinstance(nd, dict):
            continue
        tr = nd.get("translation")
        if isinstance(tr, list) and len(tr) == 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isclose(float(v), 0.0, abs_tol=1e-9) for v in tr):
            nd.pop("translation", None)
        sc = nd.get("scale")
        if isinstance(sc, list) and len(sc) == 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isclose(float(v), 1.0, abs_tol=1e-9) for v in sc):
            nd.pop("scale", None)
        rot = nd.get("rotation")
        if (
            isinstance(rot, list)
            and len(rot) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rot)
            and all(math.isclose(float(rot[i]), 0.0, abs_tol=1e-9) for i in range(3))
            and math.isclose(abs(float(rot[3])), 1.0, abs_tol=1e-9)
        ):
            nd.pop("rotation", None)
        mat = nd.get("matrix")
        if (
            isinstance(mat, list)
            and len(mat) == 16
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isclose(float(v), _id_mat[i], abs_tol=1e-9) for i, v in enumerate(mat))
        ):
            nd.pop("matrix", None)
    return out


def _gltf_json_close(a: Any, b: Any, *, _key: str = "", _in_node: bool = False) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _key in _GLTF_EXACT_INT_KEYS and (isinstance(a, (int, float)) or isinstance(b, (int, float))):
        return isinstance(a, int) and isinstance(b, int) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        fa, fb = float(a), float(b)
        if not math.isfinite(fa) or not math.isfinite(fb):
            return False
        return math.isclose(fa, fb, rel_tol=1e-4, abs_tol=1e-5)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        for k in a:
            if _in_node and k == "rotation" and isinstance(a[k], list) and isinstance(b[k], list) and len(a[k]) == 4 and len(b[k]) == 4:
                if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in a[k]) and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b[k]):
                    qa = [float(v) for v in a[k]]
                    qb = [float(v) for v in b[k]]
                    if not (
                        all(math.isclose(x, y, rel_tol=1e-4, abs_tol=1e-5) for x, y in zip(qa, qb, strict=True))
                        or all(math.isclose(x, -y, rel_tol=1e-4, abs_tol=1e-5) for x, y in zip(qa, qb, strict=True))
                    ):
                        return False
                    continue
            if not _gltf_json_close(a[k], b[k], _key=k, _in_node=False):
                return False
        return True
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        elem_key = _key if _key in ("nodes", "children") else ""
        return all(
            _gltf_json_close(x, y, _key=elem_key, _in_node=(_key == "nodes" and isinstance(x, dict) and isinstance(y, dict)))
            for x, y in zip(a, b, strict=True)
        )
    return a == b


def compare_gltf(ref_path: Path, sub_path: Path) -> tuple[bool, str]:
    """Compare JSON-based glTF 2.0 files structurally (exact integer layout/bounds + continuous float tolerance)."""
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
    ok_rs, why_rs = _validate_gltf_structure(ra)
    if not ok_rs:
        return False, f"ref_{why_rs}"
    ok_ss, why_ss = _validate_gltf_structure(sb)
    if not ok_ss:
        return False, f"sub_{why_ss}"
    r_bufs = ra.get("buffers")
    s_bufs = sb.get("buffers")
    if s_bufs is not None and not isinstance(s_bufs, list):
        return False, "gltf_invalid_buffers"
    if r_bufs is not None and not isinstance(r_bufs, list):
        return False, "gltf_invalid_ref_buffers"
    # Validate external buffer URIs, declared byteLength, and binary content parity
    def _validate_gltf_rel_uri(u: str) -> bool:
        if not u or "\x00" in u or u.startswith("/") or "\\" in u:
            return False
        if len(u.encode("utf-8", errors="surrogatepass")) > 4096:
            return False
        first_seg = u.split("/", 1)[0]
        if ":" in first_seg:
            return False
        parts = PurePosixPath(u).parts
        if not parts or ".." in parts:
            return False
        if any(len(part.encode("utf-8", errors="surrogatepass")) > 255 for part in parts):
            return False
        return True

    if isinstance(s_bufs, list):
        if isinstance(r_bufs, list) and len(r_bufs) != len(s_bufs):
            return False, "gltf_buffer_count_mismatch"
        sub_base = sub_path.parent.resolve()
        ref_base = ref_path.parent.resolve()
        for idx, buf in enumerate(s_bufs):
            if not isinstance(buf, dict):
                return False, f"gltf_invalid_buffer_entry:{idx}"
            uri = buf.get("uri")
            if uri is not None:
                if not isinstance(uri, str):
                    return False, f"gltf_invalid_buffer_uri_type:{idx}"
                if not uri.startswith("data:"):
                    if not _validate_gltf_rel_uri(uri):
                        return False, f"sub_gltf_invalid_buffer_uri:{uri[:80]}"
                    try:
                        bp = sub_path.parent / uri
                        bp_res = bp.resolve()
                        bp_res.relative_to(sub_base)
                        if not bp.is_file():
                            return False, f"sub_gltf_missing_buffer:{uri[:80]}"
                        sub_bytes = bp.read_bytes()
                    except (OSError, ValueError) as exc:
                        return False, f"sub_gltf_invalid_buffer_uri:{type(exc).__name__}"
                    blen = buf.get("byteLength")
                    if isinstance(blen, int) and not isinstance(blen, bool) and len(sub_bytes) < blen:
                        return False, f"gltf_truncated_buffer:{uri[:80]}"
                    if isinstance(r_bufs, list) and idx < len(r_bufs) and isinstance(r_bufs[idx], dict):
                        r_uri = r_bufs[idx].get("uri")
                        if isinstance(r_uri, str) and not r_uri.startswith("data:"):
                            if not _validate_gltf_rel_uri(r_uri):
                                return False, f"ref_gltf_invalid_buffer_uri:{r_uri[:80]}"
                            try:
                                rbp = ref_path.parent / r_uri
                                rbp.resolve().relative_to(ref_base)
                                if not rbp.is_file():
                                    return False, f"ref_gltf_missing_buffer:{r_uri[:80]}"
                                ref_bytes = rbp.read_bytes()
                            except (OSError, ValueError) as exc:
                                return False, f"ref_gltf_buffer_io_error:{type(exc).__name__}"
                            if ref_bytes != sub_bytes:
                                return False, f"gltf_buffer_content_mismatch:{uri[:80]}"
    try:
        ok = _gltf_json_close(_normalize_gltf_defaults(ra), _normalize_gltf_defaults(sb))
    except RecursionError:
        return False, "gltf_too_deep"
    return ok, "gltf_match" if ok else "gltf_mismatch"


def compare_csv(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Compare RFC 4180 CSV tables semantically (quote-all vs minimal quoting, CRLF vs LF, exact fields & order)."""
    def _parse_rows(raw: str) -> tuple[list[list[str]] | None, str | None]:
        # Strip optional UTF-8 BOM, normalize CRLF -> LF, reject stray bare CR outside CRLF
        if raw.startswith("\ufeff"):
            raw = raw[1:]
        norm = raw.replace("\r\n", "\n")
        if "\r" in norm:
            return None, "csv_bare_cr"
        try:
            reader = csv.reader(io.StringIO(norm, newline=""), strict=True)
            rows = list(reader)
        except csv.Error as exc:
            return None, f"csv_parse_error:{exc}"
        # Drop single trailing empty line artifact only if input ended with newline; csv.reader handles EOF cleanly.
        return rows, None

    r_rows, r_err = _parse_rows(ref_text)
    if r_err is not None or r_rows is None:
        return False, f"ref_{r_err}"
    s_rows, s_err = _parse_rows(sub_text)
    if s_err is not None or s_rows is None:
        return False, f"sub_{s_err}"
    if len(r_rows) != len(s_rows):
        return False, f"csv_row_count_mismatch:{len(r_rows)}!={len(s_rows)}"
    for ri, (rr, sr) in enumerate(zip(r_rows, s_rows, strict=True)):
        if len(rr) != len(sr):
            return False, f"csv_col_count_mismatch:row{ri}:{len(rr)}!={len(sr)}"
        for ci, (rf, sf) in enumerate(zip(rr, sr, strict=True)):
            if mask_text(rf, ref_prefixes) != mask_text(sf, sub_prefixes):
                return False, f"csv_cell_mismatch:row{ri},col{ci}"
    return True, f"csv_match(rows={len(r_rows)})"


def compare_output_file(
    rel: str,
    ref_path: Path,
    sub_path: Path,
    gold_cli: Path,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
    *,
    is_gui: bool = False,
    allow_errors: bool = False,
    deadline: float | None = None,
) -> tuple[bool, str]:
    """Dispatch comparison by file extension/kind."""
    if deadline is not None and time.monotonic() >= deadline:
        return False, "grade_budget_exhausted"
    if not ref_path.is_file() or not sub_path.is_file():
        return False, f"missing:{rel}"
    ext = Path(rel).suffix.lower()
    if ext == ".png":
        return compare_png(
            ref_path,
            sub_path,
            fuzz_pct=2.0,
            max_diff_ratio=0.005 if is_gui else 0.002,
            check_annotations=(not is_gui),
            deadline=deadline,
        )
    if ext == ".ico":
        return compare_ico(ref_path, sub_path, deadline=deadline)
    if ext == ".pdf":
        return compare_pdf(ref_path, sub_path, deadline=deadline)
    if ext == ".dxf":
        ok, why, _info = compare_dxf(
            ref_path.read_bytes().decode("utf-8", errors="replace"),
            sub_path.read_bytes().decode("utf-8", errors="replace"),
        )
        return ok, why
    if ext == ".svg":
        return compare_svg(
            ref_path.read_bytes(),
            sub_path.read_bytes(),
            ref_prefixes,
            sub_prefixes,
        )
    if ext == ".urdf":
        return compare_urdf(
            ref_path.read_bytes(),
            sub_path.read_bytes(),
            ref_prefixes,
            sub_prefixes,
        )
    if ext == ".gltf":
        return compare_gltf(ref_path, sub_path)
    if ext == ".blend":
        return compare_blend(gold_cli, ref_path, sub_path, deadline=deadline)
    if ext in CAD_EVAL_EXTS:
        return compare_cad_output(gold_cli, ref_path, sub_path, allow_errors=allow_errors, deadline=deadline)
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
    if ext == ".csv":
        return compare_csv(
            ref_path.read_bytes().decode("utf-8", errors="replace"),
            sub_path.read_bytes().decode("utf-8", errors="replace"),
            ref_prefixes,
            sub_prefixes,
        )
    if ext == "":
        r_head = ref_path.read_bytes()[:512]
        if r_head.startswith(b"\x89PNG\r\n\x1a\n"):
            return compare_png(
                ref_path,
                sub_path,
                fuzz_pct=2.0,
                max_diff_ratio=0.005 if is_gui else 0.002,
                check_annotations=(not is_gui),
                deadline=deadline,
            )
        if r_head.startswith(b"%PDF-"):
            return compare_pdf(ref_path, sub_path)
        if b"<svg" in r_head or b"http://www.w3.org/2000/svg" in r_head:
            return compare_svg(ref_path.read_bytes(), sub_path.read_bytes(), ref_prefixes, sub_prefixes)
        if b"<robot" in r_head:
            return compare_urdf(ref_path.read_bytes(), sub_path.read_bytes(), ref_prefixes, sub_prefixes)
        if b"ISO-10303-21;" in r_head:
            return compare_cad_output(gold_cli, ref_path, sub_path)
        r_head_dxf = ref_path.read_bytes()[:4096]
        if b"SECTION" in r_head_dxf and (b"ENTITIES" in r_head_dxf or b"HEADER" in r_head_dxf) and b"EOF" in ref_path.read_bytes()[-64:]:
            ok, why, _info = compare_dxf(
                ref_path.read_bytes().decode("utf-8", errors="replace"),
                sub_path.read_bytes().decode("utf-8", errors="replace"),
            )
            return ok, why
    if ext in (".txt", ".log", ""):
        rt = ref_path.read_bytes().decode("utf-8", errors="replace")
        st = sub_path.read_bytes().decode("utf-8", errors="replace")
        ref_is_single_json = False
        if rt.lstrip().startswith(("{", "[")):
            try:
                parsed_r = _loads_strict(rt)
                ref_is_single_json = isinstance(parsed_r, (dict, list)) and not _is_jsonrpc_obj(parsed_r)
            except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
                ref_is_single_json = False
        if ref_is_single_json:
            ok_j = compare_json(rt, st, ref_prefixes, sub_prefixes)
            return ok_j, "json_report_match" if ok_j else "json_report_mismatch"
        parsed_ndjson, ndjson_ok = compare_json_lines(rt, st, ref_prefixes, sub_prefixes)
        if parsed_ndjson:
            return ndjson_ok, "ndjson_match" if ndjson_ok else "ndjson_mismatch"
        if ext in (".txt", ".log"):
            ok = compare_text(rt, st, ref_prefixes, sub_prefixes)
            return ok, "text_match" if ok else "text_mismatch"
    return False, "bytes_mismatch"
