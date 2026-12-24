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
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath

from . import models, render
from .contracts import EvaluationError
from .normalise import (
    _ACTUAL,
    _ID,
    _NIL_UUID,
    _REPORT_TEXT_ITEM,
    BRIDGE_VIOLATIONS,
    LOCK_WARNING,
    NET_VIOLATIONS,
    PROGRESS,
    _count_own_uuids,
    _has_placeholder_token,
    _is_finite_number,
    _iter_members_lists,
    _mask_teardrop_priority,
    _masked,
    _normalise_report_items,
    _normalise_report_text_items,
    _own_id,
    _resolve_group_digests,
    _strict_top_items,
    _text_violation_type,
    build_report_context,
    canonical,
    creepage_group_sites_consistent,
    creepage_measurements_match,
    creepage_pair_matches,
    item_matches_report_context,
    normalise,
    solder_mask_bridge_matches,
    unconnected_components_match,
    uuid_conflicts_with_board,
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
    return isinstance(x, (int, float, Decimal)) and not isinstance(x, bool)


def _is_finite_json_num(x) -> bool:
    if isinstance(x, Decimal):
        return x.is_finite()
    if isinstance(x, float):
        return math.isfinite(x)
    return isinstance(x, int) and not isinstance(x, bool)


def _fmt_json_val(v) -> str:
    if isinstance(v, Decimal):
        return str(v)[:80]
    return json.dumps(v, default=str)[:80]


def _json_sort_key(obj: object) -> tuple:
    """Type-aware recursive sort key using a common exact numeric representation for equal
    integers, floats, and Decimals while keeping booleans distinct from numbers."""
    if obj is None:
        return (0,)
    if isinstance(obj, bool):
        return (1, obj)
    if isinstance(obj, (int, float, Decimal)):
        if isinstance(obj, int):
            return (2, 0, Decimal(obj))
        d = obj if isinstance(obj, Decimal) else Decimal(str(obj))
        if d.is_nan():
            return (2, 2, str(d))
        if d.is_infinite():
            return (2, -1 if d.is_signed() else 1, Decimal(0))
        return (2, 0, d)
    if isinstance(obj, str):
        return (3, obj)
    if isinstance(obj, list):
        return (4, tuple(_json_sort_key(x) for x in obj))
    if isinstance(obj, dict):
        return (5, tuple((k, _json_sort_key(v)) for k, v in sorted(obj.items())))
    return (6, str(obj))


def _tree_diff(a, b, path="") -> str | None:
    if _number(a) and _number(b):
        if not (_is_finite_json_num(a) and _is_finite_json_num(b) and a == b):
            return f"{path or '/'}: expected {_fmt_json_val(a)}, got {_fmt_json_val(b)}"
        return None
    if type(a) is not type(b):
        return f"{path or '/'}: expected {_fmt_json_val(a)}, got {_fmt_json_val(b)}"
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
        return f"{path or '/'}: expected {_fmt_json_val(a)}, got {_fmt_json_val(b)}"
    return None


def _unique(pairs):
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")
    return dict(pairs)


def compare_json(expected: str, got: str) -> str | None:
    try:
        b = json.loads(
            got,
            parse_float=Decimal,
            parse_constant=_reject,
            object_pairs_hook=_unique,
        )
    except (ValueError, InvalidOperation, RecursionError):
        return "not valid JSON (or a key given twice)"
    try:
        a = json.loads(expected, parse_float=Decimal)
        return _tree_diff(a, b)
    except RecursionError:
        return "JSON nesting depth exceeded"


_UNIT_TO_MM = {
    "": 1.0,
    "mm": 1.0,
    "mil": 0.0254,
    "mils": 0.0254,
    "in": 25.4,
    "um": 0.001,
    "cm": 10.0,
}
_NON_DET_VIOLATIONS = frozenset(NET_VIOLATIONS) | frozenset(BRIDGE_VIOLATIONS)


def _is_drc_erc_json_obj(j: object) -> bool:
    if not isinstance(j, dict):
        return False
    schema = j.get("$schema")
    report = isinstance(schema, str) and ("drc.v1" in schema or "erc.v1" in schema)
    return (report or "violations" in j) and ("violations" in j or "sheets" in j)


def _is_drc_erc_text(text: str) -> bool:
    head = text[:400]
    return "** Drc report for" in head or "ERC report (" in head


def _load_report_context_from_dir(root: str | None):
    """Lazily build a `ReportContext` from trusted `.kicad_pcb`/`.kicad_sch` files in `root`."""
    if not root or not os.path.isdir(root):
        return None
    boards: list[tuple[str, str]] = []
    schematics: list[str] = []
    try:
        for d, dirs, files in os.walk(root, followlinks=False):
            dirs.sort()
            for f in sorted(files):
                low = f.lower()
                if not low.endswith((".kicad_pcb", ".kicad_sch")):
                    continue
                p = os.path.join(d, f)
                try:
                    st = os.lstat(p)
                    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
                        continue
                    raw = Path(p).read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if low.endswith(".kicad_pcb"):
                    boards.append((os.path.relpath(p, root), raw))
                else:
                    schematics.append(raw)
    except OSError:
        return None
    if not boards and not schematics:
        return None
    return build_report_context(boards=boards, schematics=schematics)


def _make_context_getter(exp_root: str | None, report_context_loader=None):
    cache: list = []

    def _get():
        if not cache:
            if report_context_loader is not None:
                cache.append(report_context_loader())
            else:
                cache.append(_load_report_context_from_dir(exp_root))
        return cache[0]

    return _get


def _json_item_intact_info(
    item: object,
) -> tuple[tuple, float | None, float | None, str | None, str | None]:
    """Return `(intact_key, x_val, y_val, non_nil_uuid, raw_desc)` for a JSON report item."""
    if not isinstance(item, dict):
        return (_json_sort_key(item),), None, None, None, None
    pos = item.get("pos")
    x_val: float | None = None
    y_val: float | None = None
    if (
        isinstance(pos, dict)
        and "x" in pos
        and "y" in pos
        and all(isinstance(ck, str) and _is_finite_number(cv) for ck, cv in pos.items())
    ):
        x_val = float(pos["x"]) + 0.0
        y_val = float(pos["y"]) + 0.0
        pos_key: object = tuple(
            sorted((ck, _json_sort_key(cv)) for ck, cv in pos.items())
        )
    else:
        pos_key = _json_sort_key(pos) if "pos" in item else None
    raw_desc = item.get("description")
    desc = raw_desc.strip() if isinstance(raw_desc, str) else None
    raw_uid = item.get("uuid")
    non_nil_uid: str | None = None
    if isinstance(raw_uid, str):
        if _ID.fullmatch(raw_uid):
            if raw_uid.lower() == _NIL_UUID:
                uid_kind: object = "<NIL_UUID>"
            else:
                non_nil_uid = raw_uid.lower()
                uid_kind = "<UUID>"
        else:
            uid_kind = raw_uid
    else:
        uid_kind = _json_sort_key(raw_uid) if "uuid" in item else None
    extra = _json_sort_key(
        {k: v for k, v in item.items() if k not in ("pos", "description", "uuid")}
    )
    return (
        (
            "pos" in item,
            pos_key,
            "description" in item,
            desc if desc is not None else _json_sort_key(raw_desc),
            "uuid" in item,
            uid_kind,
            extra,
        ),
        x_val,
        y_val,
        non_nil_uid,
        desc,
    )


def _json_violation_skeleton(v: dict) -> tuple:
    """Canonical schema/net/mask/degeneracy skeleton for grouping nondeterministic JSON
    violations before intact-tuple or board-context item matching."""
    vtype = v["type"]
    kind = "net" if vtype in NET_VIOLATIONS else "bridge"
    head = {}
    for k, val in v.items():
        if k == "items":
            continue
        if k == "description" and vtype == "creepage" and isinstance(val, str):
            head[k] = _ACTUAL.sub(")", val)
        else:
            head[k] = val
    norm_items = _normalise_report_items(v["items"], kind, vtype)
    norm_items.sort(key=_json_sort_key)
    head["items"] = norm_items
    return _json_sort_key(head)


def _json_violation_intact_key(v: dict) -> tuple:
    return tuple(sorted(_json_item_intact_info(it)[0] for it in v["items"]))


def _json_violation_items_mm(
    v: dict, unit_scale: float
) -> list[tuple[str, float, float, str | None]] | None:
    items = v.get("items")
    if not isinstance(items, list) or not items:
        return None
    out: list[tuple[str, float, float, str | None]] = []
    for it in items:
        _, x_val, y_val, uid, desc = _json_item_intact_info(it)
        if x_val is None or y_val is None or desc is None:
            return None
        out.append((desc, x_val * unit_scale, y_val * unit_scale, uid))
    return out


def _json_group_uuids_consistent(
    evs: list[dict],
    gvs: list[dict],
    unit_scale: float = 1.0,
    get_ctx=None,
    source_name: str | None = None,
) -> bool:
    """Verify that any non-nil JSON UUID shared between `evs` and `gvs` remains bound to
    the exact same `(pos, description)` item, and that any changed UUID does not steal a
    different known board item's UUID from the trusted source context."""
    exp_by_uid: dict[str, set[tuple]] = collections.defaultdict(set)
    exp_uids_by_key: dict[tuple, set[str]] = collections.defaultdict(set)
    for ev in evs:
        for it in ev.get("items", []):
            key_t, _, _, uid, _ = _json_item_intact_info(it)
            if uid is not None:
                exp_by_uid[uid].add(key_t)
                exp_uids_by_key[key_t].add(uid)
    ctx = None
    ctx_loaded = False
    vtype = evs[0].get("type", "") if evs else ""
    for gv in gvs:
        for it in gv.get("items", []):
            key_t, x_val, y_val, uid, desc = _json_item_intact_info(it)
            if uid is None:
                continue
            if uid in exp_by_uid and key_t not in exp_by_uid[uid]:
                return False
            if (
                get_ctx is not None
                and uid not in exp_uids_by_key.get(key_t, ())
                and x_val is not None
                and y_val is not None
                and desc is not None
            ):
                if not ctx_loaded:
                    ctx = get_ctx()
                    ctx_loaded = True
                if (
                    ctx is not None
                    and not ctx.is_empty()
                    and uuid_conflicts_with_board(
                        desc,
                        x_val * unit_scale,
                        y_val * unit_scale,
                        uid,
                        vtype,
                        ctx,
                        source_name=source_name,
                    )
                ):
                    return False
    return True


def _json_violation_matches(
    ve: dict,
    vg: dict,
    unit_scale: float,
    get_ctx,
    source_name: str | None = None,
) -> bool:
    vtype = ve["type"]
    ve_desc = ve.get("description") if isinstance(ve.get("description"), str) else ""
    vg_desc = vg.get("description") if isinstance(vg.get("description"), str) else ""
    if vtype == "creepage" and not creepage_measurements_match(ve_desc, vg_desc):
        return False
    e_info = [_json_item_intact_info(it) for it in ve["items"]]
    g_info = [_json_item_intact_info(it) for it in vg["items"]]
    exp_by_uid: dict[str, tuple] = {}
    exp_uids_by_key: dict[tuple, set[str]] = collections.defaultdict(set)
    for key_t, _, _, uid, _ in e_info:
        if uid is not None:
            exp_by_uid[uid] = key_t
            exp_uids_by_key[key_t].add(uid)
    for key_t, _, _, uid, _ in g_info:
        if uid is not None and uid in exp_by_uid and exp_by_uid[uid] != key_t:
            return False
    e_keys = sorted(info[0] for info in e_info)
    g_keys = sorted(info[0] for info in g_info)
    if e_keys == g_keys:
        ctx = None
        ctx_loaded = False
        for key_t, x_val, y_val, uid, desc in g_info:
            if (
                uid is not None
                and uid not in exp_uids_by_key.get(key_t, ())
                and x_val is not None
                and y_val is not None
                and desc is not None
            ):
                if not ctx_loaded:
                    ctx = get_ctx()
                    ctx_loaded = True
                if (
                    ctx is not None
                    and not ctx.is_empty()
                    and uuid_conflicts_with_board(
                        desc,
                        x_val * unit_scale,
                        y_val * unit_scale,
                        uid,
                        vtype,
                        ctx,
                        source_name=source_name,
                    )
                ):
                    return False
        return True
    ctx = get_ctx()
    if ctx is None or ctx.is_empty():
        return False
    e_key_set = set(e_keys)
    for key_t, x_val, y_val, uid, desc in g_info:
        if key_t in e_key_set:
            if (
                uid is not None
                and uid not in exp_uids_by_key.get(key_t, ())
                and x_val is not None
                and y_val is not None
                and desc is not None
                and uuid_conflicts_with_board(
                    desc,
                    x_val * unit_scale,
                    y_val * unit_scale,
                    uid,
                    vtype,
                    ctx,
                    source_name=source_name,
                )
            ):
                return False
            continue
        if x_val is None or y_val is None or desc is None:
            return False
        if not item_matches_report_context(
            desc,
            x_val * unit_scale,
            y_val * unit_scale,
            uid,
            vtype,
            ctx,
            source_name=source_name,
        ):
            return False
    if vtype == "creepage":
        e_items = _json_violation_items_mm(ve, unit_scale)
        g_items = _json_violation_items_mm(vg, unit_scale)
        if e_items is None or g_items is None:
            return False
        if not creepage_pair_matches(
            e_items, g_items, ve_desc, vg_desc, ctx, source_name=source_name
        ):
            return False
    if vtype in BRIDGE_VIOLATIONS:
        e_items = _json_violation_items_mm(ve, unit_scale)
        g_items = _json_violation_items_mm(vg, unit_scale)
        if e_items is None or g_items is None:
            return False
        if not solder_mask_bridge_matches(
            e_items, g_items, ve_desc, ctx, source_name=source_name
        ):
            return False
    return True


def _json_unconnected_pair(
    v: dict, unit_scale: float
) -> (
    tuple[tuple[str, float, float, str | None], tuple[str, float, float, str | None]]
    | None
):
    items = v.get("items")
    if not isinstance(items, list) or len(items) != 2:
        return None
    out: list[tuple[str, float, float, str | None]] = []
    for it in items:
        _, x_val, y_val, uid, desc = _json_item_intact_info(it)
        if x_val is None or y_val is None or desc is None:
            return None
        out.append((desc, x_val * unit_scale, y_val * unit_scale, uid))
    return out[0], out[1]


def _canonical_det_json_violation(v: object) -> object:
    if isinstance(v, dict) and isinstance(v.get("items"), list):
        out = dict(v)
        out["items"] = sorted(v["items"], key=_json_sort_key)
        return out
    return v


def _compare_json_violation_list(
    exp_list: list,
    got_list: list,
    unit_scale: float,
    get_ctx,
    path: str,
    source_name: str | None = None,
) -> str | None:
    if len(exp_list) != len(got_list):
        return f"{path}: {len(exp_list)} items expected, got {len(got_list)}"
    exp_det: list = []
    got_det: list = []
    exp_nd: dict[tuple, list[dict]] = collections.defaultdict(list)
    got_nd: dict[tuple, list[dict]] = collections.defaultdict(list)
    for v in exp_list:
        if (
            isinstance(v, dict)
            and isinstance(v.get("items"), list)
            and isinstance(v.get("type"), str)
            and v["type"] in _NON_DET_VIOLATIONS
        ):
            exp_nd[_json_violation_skeleton(v)].append(v)
        else:
            exp_det.append(_canonical_det_json_violation(v))
    for v in got_list:
        if (
            isinstance(v, dict)
            and isinstance(v.get("items"), list)
            and isinstance(v.get("type"), str)
            and v["type"] in _NON_DET_VIOLATIONS
        ):
            got_nd[_json_violation_skeleton(v)].append(v)
        else:
            got_det.append(_canonical_det_json_violation(v))
    if len(exp_det) != len(got_det):
        return f"{path}: {len(exp_det)} deterministic violations expected, got {len(got_det)}"
    exp_det.sort(key=_json_sort_key)
    got_det.sort(key=_json_sort_key)
    for i, (ev, gv) in enumerate(zip(exp_det, got_det)):
        d = _tree_diff(ev, gv, f"{path}[{i}]")
        if d:
            return d
    if exp_nd.keys() != got_nd.keys():
        return f"{path}: nondeterministic violations differ"
    for sk in sorted(exp_nd):
        evs, gvs = exp_nd[sk], got_nd[sk]
        if len(evs) != len(gvs):
            return f"{path}: {len(evs)} violations expected, got {len(gvs)}"
        vtype = evs[0].get("type", "")
        if sorted(
            (
                _json_violation_intact_key(v),
                str(v.get("description", "")) if vtype == "creepage" else "",
            )
            for v in evs
        ) == sorted(
            (
                _json_violation_intact_key(v),
                str(v.get("description", "")) if vtype == "creepage" else "",
            )
            for v in gvs
        ) and _json_group_uuids_consistent(
            evs, gvs, unit_scale, get_ctx, source_name=source_name
        ):
            continue
        if len(evs) == 1:
            if not _json_violation_matches(
                evs[0], gvs[0], unit_scale, get_ctx, source_name=source_name
            ):
                return f"{path}: violation items differ in position or identity"
        else:
            if len(evs) > _MAX_BIPARTITE_MATCH_SIZE:
                return f"{path}: violation items differ in position or identity"
            adj = [
                [
                    j
                    for j, gv in enumerate(gvs)
                    if _json_violation_matches(
                        ev, gv, unit_scale, get_ctx, source_name=source_name
                    )
                ]
                for ev in evs
            ]
            if not _bipartite_match(adj, len(gvs)):
                return f"{path}: violation items differ in position or identity"
        if vtype == "creepage" and len(evs) > 1:
            ctx = get_ctx()
            if ctx is None or ctx.is_empty():
                return f"{path}: violation items differ in position or identity"
            exp_lists = [_json_violation_items_mm(v, unit_scale) for v in evs]
            got_lists = [_json_violation_items_mm(v, unit_scale) for v in gvs]
            if (
                any(x is None for x in exp_lists)
                or any(x is None for x in got_lists)
                or not creepage_group_sites_consistent(
                    exp_lists,  # type: ignore[arg-type]
                    got_lists,  # type: ignore[arg-type]
                    ctx,
                    source_name=source_name,
                )
            ):
                return f"{path}: creepage violations collapse distinct physical sites"
        if evs[0].get("type") == "unconnected_items":
            ctx = get_ctx()
            if ctx is None or ctx.is_empty():
                return f"{path}: violation items differ in position or identity"
            exp_pairs = [_json_unconnected_pair(v, unit_scale) for v in evs]
            got_pairs = [_json_unconnected_pair(v, unit_scale) for v in gvs]
            if (
                all(p is not None for p in exp_pairs)
                and all(p is not None for p in got_pairs)
                and not unconnected_components_match(
                    exp_pairs,  # type: ignore[arg-type]
                    got_pairs,  # type: ignore[arg-type]
                    ctx,
                    source_name=source_name,
                )
            ):
                return f"{path}: unconnected items do not connect the expected disconnected copper islands"
    return None


def compare_drc_erc_json(
    ej: dict, gj: object, *, exp_root: str | None = None, report_context_loader=None
) -> str | None:
    """Compare DRC/ERC JSON reports pairwise: deterministic violations match exact
    (unordered), while nondeterministic violations (`NET_VIOLATIONS`/`BRIDGE_VIOLATIONS`)
    require intact unordered `(pos, description)` matches unless a trusted board/schematic
    `ReportContext` validates alternative real endpoints."""
    if not isinstance(gj, dict):
        return f"/: expected object, got {type(gj).__name__}"
    if ej.keys() != gj.keys():
        return f"/: keys {sorted(ej)[:8]} expected, got {sorted(gj)[:8]}"
    unit_name = str(ej.get("coordinate_units", "mm")).strip().lower()
    unit_scale = _UNIT_TO_MM.get(unit_name, 1.0)
    source_name = ej.get("source") if isinstance(ej.get("source"), str) else None
    get_ctx = _make_context_getter(exp_root, report_context_loader)
    for k in sorted(ej):
        if k in ("violations", "unconnected_items", "schematic_parity"):
            if isinstance(ej[k], list) and isinstance(gj[k], list):
                d = _compare_json_violation_list(
                    ej[k],
                    gj[k],
                    unit_scale,
                    get_ctx,
                    f"/{k}",
                    source_name=source_name,
                )
            else:
                d = _tree_diff(ej[k], gj[k], f"/{k}")
            if d:
                return d
        elif k == "sheets":
            if isinstance(ej[k], list) and isinstance(gj[k], list):
                if len(ej[k]) != len(gj[k]):
                    return f"/sheets: {len(ej[k])} items expected, got {len(gj[k])}"
                for idx, (es, gs) in enumerate(zip(ej[k], gj[k])):
                    if isinstance(es, dict) and isinstance(gs, dict):
                        if es.keys() != gs.keys():
                            return f"/sheets[{idx}]: keys {sorted(es)[:8]} expected, got {sorted(gs)[:8]}"
                        for sk in sorted(es):
                            if (
                                sk == "violations"
                                and isinstance(es[sk], list)
                                and isinstance(gs[sk], list)
                            ):
                                d = _compare_json_violation_list(
                                    es[sk],
                                    gs[sk],
                                    unit_scale,
                                    get_ctx,
                                    f"/sheets[{idx}]/violations",
                                    source_name=source_name,
                                )
                            else:
                                d = _tree_diff(es[sk], gs[sk], f"/sheets[{idx}]/{sk}")
                            if d:
                                return d
                    else:
                        d = _tree_diff(es, gs, f"/sheets[{idx}]")
                        if d:
                            return d
            else:
                d = _tree_diff(ej[k], gj[k], "/sheets")
                if d:
                    return d
        else:
            d = _tree_diff(ej[k], gj[k], f"/{k}")
            if d:
                return d
    return None


def _parse_text_report_segments(
    text: str,
) -> list[tuple[str, object]]:
    """Split a DRC/ERC `.rpt` text report into alternating `('line', str)` and
    `('blocks', list[tuple[list[str], list[str]]])` segments."""
    lines = text.split("\n")
    segs: list[tuple[str, object]] = []
    blocks: list[tuple[list[str], list[str]]] = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("["):
            j = i + 1
            while j < len(lines) and lines[j].startswith((" ", "\t")):
                j += 1
            head = [line for line in lines[i:j] if not line.lstrip().startswith("@(")]
            items = [line for line in lines[i:j] if line.lstrip().startswith("@(")]
            blocks.append((head, items))
            i = j
        else:
            if blocks:
                segs.append(("blocks", blocks))
                blocks = []
            segs.append(("line", lines[i]))
            i += 1
    if blocks:
        segs.append(("blocks", blocks))
    return segs


def _parse_text_item_intact(
    line: str,
) -> tuple[tuple, float | None, float | None, str, str, str | None]:
    m = _REPORT_TEXT_ITEM.match(line)
    if not m:
        return (line,), None, None, "", "", None
    indent, xs, u1, ys, u2, desc = m.groups()
    try:
        x, y = float(xs) + 0.0, float(ys) + 0.0
    except ValueError:
        return (line,), None, None, "", "", None
    if not (math.isfinite(x) and math.isfinite(y)):
        return (line,), None, None, "", "", None
    u1n, u2n = u1.strip(), u2.strip()
    dn = desc.strip()
    return (indent, x, u1n, y, u2n, dn), x, y, u1n, u2n, dn


def _text_block_skeleton(head: list[str], items: list[str], vtype: str) -> tuple:
    kind = "net" if vtype in NET_VIOLATIONS else "bridge"
    h = list(head)
    if vtype == "creepage":
        h[0] = _ACTUAL.sub(")", h[0])
    norm = tuple(sorted(_normalise_report_text_items(items, kind, vtype)))
    return tuple(h), norm


def _text_block_intact_key(items: list[str]) -> tuple:
    return tuple(sorted(_parse_text_item_intact(line)[0] for line in items))


_TEXT_DRC_SOURCE_RE = re.compile(r"\*\*\s*Drc report for\s+(.+?)\s*\*\*")


def _extract_text_drc_source(text: str) -> str | None:
    m = _TEXT_DRC_SOURCE_RE.search(text[:400])
    return m.group(1).strip() if m else None


def _text_block_unconnected_pair(
    items: list[str],
) -> (
    tuple[tuple[str, float, float, str | None], tuple[str, float, float, str | None]]
    | None
):
    if len(items) != 2:
        return None
    out: list[tuple[str, float, float, str | None]] = []
    for line in items:
        _, x_val, y_val, u1, u2, desc = _parse_text_item_intact(line)
        if x_val is None or y_val is None or desc is None:
            return None
        sx = _UNIT_TO_MM.get(u1.lower(), 1.0)
        sy = _UNIT_TO_MM.get(u2.lower(), 1.0)
        out.append((desc, x_val * sx, y_val * sy, None))
    return out[0], out[1]


def _text_block_items_mm(
    items: list[str],
) -> list[tuple[str, float, float, str | None]] | None:
    if not items:
        return None
    out: list[tuple[str, float, float, str | None]] = []
    for line in items:
        _, x_val, y_val, u1, u2, desc = _parse_text_item_intact(line)
        if x_val is None or y_val is None or desc is None:
            return None
        sx = _UNIT_TO_MM.get(u1.lower(), 1.0)
        sy = _UNIT_TO_MM.get(u2.lower(), 1.0)
        out.append((desc, x_val * sx, y_val * sy, None))
    return out


def _text_block_matches(
    be: tuple[list[str], list[str]],
    bg: tuple[list[str], list[str]],
    vtype: str,
    get_ctx,
    source_name: str | None = None,
) -> bool:
    e_head = be[0][0] if be[0] else ""
    g_head = bg[0][0] if bg[0] else ""
    if vtype == "creepage" and not creepage_measurements_match(e_head, g_head):
        return False
    e_info = [_parse_text_item_intact(line) for line in be[1]]
    g_info = [_parse_text_item_intact(line) for line in bg[1]]
    e_keys = sorted(info[0] for info in e_info)
    g_keys = sorted(info[0] for info in g_info)
    if e_keys == g_keys:
        return True
    ctx = get_ctx()
    if ctx is None or ctx.is_empty():
        return False
    e_key_set = set(e_keys)
    for key_t, x_val, y_val, u1, u2, desc in g_info:
        if key_t in e_key_set:
            continue
        if x_val is None or y_val is None or desc is None:
            return False
        sx = _UNIT_TO_MM.get(u1.lower(), 1.0)
        sy = _UNIT_TO_MM.get(u2.lower(), 1.0)
        if not item_matches_report_context(
            desc, x_val * sx, y_val * sy, None, vtype, ctx, source_name=source_name
        ):
            return False
    if vtype == "creepage":
        e_items = _text_block_items_mm(be[1])
        g_items = _text_block_items_mm(bg[1])
        if e_items is None or g_items is None:
            return False
        if not creepage_pair_matches(
            e_items, g_items, e_head, g_head, ctx, source_name=source_name
        ):
            return False
    if vtype in BRIDGE_VIOLATIONS:
        e_items = _text_block_items_mm(be[1])
        g_items = _text_block_items_mm(bg[1])
        if e_items is None or g_items is None:
            return False
        if not solder_mask_bridge_matches(
            e_items, g_items, e_head, ctx, source_name=source_name
        ):
            return False
    return True


def compare_drc_erc_text(
    expected: str,
    got: str,
    *,
    exp_root: str | None = None,
    report_context_loader=None,
) -> str | None:
    """Compare DRC/ERC `.rpt` text reports pairwise: non-violation lines match verbatim,
    deterministic violation blocks match exact (unordered), and nondeterministic violation
    blocks require intact unordered `(pos, description)` matches unless a trusted
    board/schematic `ReportContext` validates alternative real endpoints."""
    esegs = _parse_text_report_segments(expected)
    gsegs = _parse_text_report_segments(got)
    source_name = _extract_text_drc_source(expected)
    get_ctx = _make_context_getter(exp_root, report_context_loader)
    line_no = 1
    for (ekind, eval_), (gkind, gval) in zip(esegs, gsegs):
        if ekind != gkind:
            return f"line {line_no}: report structure differs"
        if ekind == "line":
            if eval_ != gval:
                return f"line {line_no}: expected {str(eval_)[:120]!r}, got {str(gval)[:120]!r}"
            line_no += 1
            continue
        eblocks: list[tuple[list[str], list[str]]] = eval_  # type: ignore[assignment]
        gblocks: list[tuple[list[str], list[str]]] = gval  # type: ignore[assignment]
        exp_det: list[tuple[str, ...]] = []
        got_det: list[tuple[str, ...]] = []
        exp_nd: dict[tuple, list[tuple[list[str], list[str]]]] = (
            collections.defaultdict(list)
        )
        got_nd: dict[tuple, list[tuple[list[str], list[str]]]] = (
            collections.defaultdict(list)
        )
        for head, items in eblocks:
            vtype = _text_violation_type(head[0])
            if vtype in _NON_DET_VIOLATIONS:
                exp_nd[(vtype, _text_block_skeleton(head, items, vtype))].append(
                    (head, items)
                )
            else:
                exp_det.append(tuple(head + sorted(items)))
        for head, items in gblocks:
            vtype = _text_violation_type(head[0])
            if vtype in _NON_DET_VIOLATIONS:
                got_nd[(vtype, _text_block_skeleton(head, items, vtype))].append(
                    (head, items)
                )
            else:
                got_det.append(tuple(head + sorted(items)))
        if sorted(exp_det) != sorted(got_det):
            return f"line {line_no}: deterministic report violations differ"
        if exp_nd.keys() != got_nd.keys():
            return f"line {line_no}: report violations differ"
        for key in sorted(exp_nd):
            vtype = key[0]
            ebs, gbs = exp_nd[key], got_nd[key]
            if len(ebs) != len(gbs):
                return f"line {line_no}: {len(ebs)} violations expected, got {len(gbs)}"
            if sorted(
                (
                    _text_block_intact_key(b[1]),
                    tuple(b[0]) if vtype == "creepage" else (),
                )
                for b in ebs
            ) == sorted(
                (
                    _text_block_intact_key(b[1]),
                    tuple(b[0]) if vtype == "creepage" else (),
                )
                for b in gbs
            ):
                continue
            if len(ebs) == 1:
                if not _text_block_matches(
                    ebs[0], gbs[0], vtype, get_ctx, source_name=source_name
                ):
                    return f"line {line_no}: violation items differ in position or identity"
            else:
                if len(ebs) > _MAX_BIPARTITE_MATCH_SIZE:
                    return f"line {line_no}: violation items differ in position or identity"
                adj = [
                    [
                        j
                        for j, gb in enumerate(gbs)
                        if _text_block_matches(
                            eb, gb, vtype, get_ctx, source_name=source_name
                        )
                    ]
                    for eb in ebs
                ]
                if not _bipartite_match(adj, len(gbs)):
                    return f"line {line_no}: violation items differ in position or identity"
            if vtype == "creepage" and len(ebs) > 1:
                ctx = get_ctx()
                if ctx is None or ctx.is_empty():
                    return f"line {line_no}: violation items differ in position or identity"
                exp_lists = [_text_block_items_mm(b[1]) for b in ebs]
                got_lists = [_text_block_items_mm(b[1]) for b in gbs]
                if (
                    any(x is None for x in exp_lists)
                    or any(x is None for x in got_lists)
                    or not creepage_group_sites_consistent(
                        exp_lists,  # type: ignore[arg-type]
                        got_lists,  # type: ignore[arg-type]
                        ctx,
                        source_name=source_name,
                    )
                ):
                    return f"line {line_no}: creepage violations collapse distinct physical sites"
            if vtype == "unconnected_items":
                ctx = get_ctx()
                if ctx is None or ctx.is_empty():
                    return f"line {line_no}: violation items differ in position or identity"
                exp_pairs = [_text_block_unconnected_pair(b[1]) for b in ebs]
                got_pairs = [_text_block_unconnected_pair(b[1]) for b in gbs]
                if (
                    all(p is not None for p in exp_pairs)
                    and all(p is not None for p in got_pairs)
                    and not unconnected_components_match(
                        exp_pairs,  # type: ignore[arg-type]
                        got_pairs,  # type: ignore[arg-type]
                        ctx,
                        source_name=source_name,
                    )
                ):
                    return f"line {line_no}: unconnected items do not connect the expected disconnected copper islands"
        line_no += sum(len(h) + len(it) for h, it in eblocks)
    if len(esegs) != len(gsegs):
        return f"line {line_no}: report length differs"
    return None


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
    return canonical(
        rel,
        normalise(t, root, home, is_stream=False, ext=_ext(rel)),
        shared_ids=shared_ids,
    )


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
    report_context_loader=None,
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
    ext = _ext(rel)
    enorm = normalise(edec, exp_root, exp_home, is_stream=False, ext=ext)
    gnorm = normalise(gdec, got_root, got_home, is_stream=False, ext=ext)
    if enorm.lstrip().startswith("{"):
        try:
            ej_raw = json.loads(enorm, parse_float=Decimal)
        except (ValueError, InvalidOperation):
            ej_raw = None
        if _is_drc_erc_json_obj(ej_raw):
            try:
                json.loads(
                    gdec,
                    parse_float=Decimal,
                    parse_constant=_reject,
                    object_pairs_hook=_unique,
                )
                gj_raw = json.loads(
                    gnorm,
                    parse_float=Decimal,
                    parse_constant=_reject,
                    object_pairs_hook=_unique,
                )
            except (ValueError, InvalidOperation, RecursionError):
                return "not valid JSON (or a key given twice)"
            return compare_drc_erc_json(
                ej_raw,
                gj_raw,
                exp_root=exp_root,
                report_context_loader=report_context_loader,
            )
    if _is_drc_erc_text(enorm):
        return compare_drc_erc_text(
            enorm,
            gnorm,
            exp_root=exp_root,
            report_context_loader=report_context_loader,
        )
    et = canonical(rel, enorm, shared_ids=exp_ids)
    gt = canonical(rel, gnorm, shared_ids=got_ids)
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
    report_context_loader=None,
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
    return _compare_bytes(
        eb,
        gb,
        rel,
        *roots,
        exp_ids=exp_ids,
        got_ids=got_ids,
        report_context_loader=report_context_loader,
    )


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
            if raw_tar is None or len(raw_tar) < 1024 or len(raw_tar) % 512 != 0:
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
                    if len(chunk) > remaining or len(chunk) != m.size:
                        return None
                    remaining -= len(chunk)
                    out[m.name] = chunk
                end_offset = t.offset
            # Verify complete tar stream consumption: the region after the final member must
            # contain at least the two mandatory 512-byte zero end-of-archive blocks and zero
            # padding only (rejecting corrupt nonzero headers or trailing nonzero garbage).
            tail = raw_tar[end_offset:]
            if len(tail) < 1024 or tail.strip(b"\x00"):
                return None
        return out
    except (zipfile.BadZipFile, tarfile.TarError, OSError, EOFError):
        return None


MAX_ARCHIVE_DEPTH = 3


def _compare_zip(
    eb: bytes,
    gb: bytes,
    roots,
    rel: str = ".zip",
    report_context_loader=None,
    *,
    _depth: int = 0,
    _exp_budget: list[int] | None = None,
    _got_budget: list[int] | None = None,
) -> str | None:
    """Archives (zip, .tgz) match if they hold the same members and each member matches
    using the same typed dispatch as standalone files (3D PDF, renders, 3D meshes, flat
    plots, native KiCad files, DRC/ERC reports, and bounded nested archives)."""
    if _exp_budget is None:
        _exp_budget = [MAX_ARCHIVE_BYTES]
    if _got_budget is None:
        _got_budget = [MAX_ARCHIVE_BYTES]
    e = _members(eb, rel, max_bytes=_exp_budget[0])
    g = _members(gb, rel, max_bytes=_got_budget[0])
    if g is None:
        return (
            "not a zip archive"
            if rel.lower().endswith(".zip")
            else "not a .tgz archive"
        )
    if e is None:
        return "content differs" if eb != gb else None
    _exp_budget[0] = max(0, _exp_budget[0] - sum(len(v) for v in e.values()))
    _got_budget[0] = max(0, _got_budget[0] - sum(len(v) for v in g.values()))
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
        share = use_shared and kinds[name] is not None
        if e[name] == g[name] and not share:
            continue
        if _is_archive(name):
            if _depth >= MAX_ARCHIVE_DEPTH:
                diff: str | None = "archive nesting depth exceeded"
            else:
                diff = _compare_zip(
                    e[name],
                    g[name],
                    roots,
                    name,
                    report_context_loader=report_context_loader,
                    _depth=_depth + 1,
                    _exp_budget=_exp_budget,
                    _got_budget=_got_budget,
                )
        elif _ext(name) == ".pdf" and models.is_3d_pdf(e[name]):
            diff = models.compare_3d_pdf(e[name], g[name])
        elif plot_kind(name):
            kind = plot_kind(name)
            with tempfile.TemporaryDirectory() as d:
                pe, pg = (
                    os.path.join(d, "e" + _ext(name)),
                    os.path.join(d, "g" + _ext(name)),
                )
                Path(pe).write_bytes(e[name])
                Path(pg).write_bytes(g[name])
                try:  # the recorded plot failing to render is the verifier's fault
                    want = (
                        render.pages(pe, kind, preserve_alpha=True)
                        if kind == "svg"
                        else render.pages(pe, kind)
                    )
                except Exception as err:
                    raise EvaluationError(
                        f"recorded plot {name} could not be rendered"
                    ) from err
                diff = render.compare_pages(want, pg, kind)
        else:
            diff = _binary(
                e[name],
                g[name],
                name,
                roots,
                exp_ids=exp_ids if share else None,
                got_ids=got_ids if share else None,
                report_context_loader=report_context_loader,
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
    report_context_loader=None,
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
        return _compare_zip(
            expected, gb, roots, rel, report_context_loader=report_context_loader
        )
    return _binary(
        expected,
        gb,
        rel,
        roots,
        exp_ids=exp_ids,
        got_ids=got_ids,
        report_context_loader=report_context_loader,
    )


def compare_stream(
    expected: str,
    got: str,
    exp_root: str,
    got_root: str,
    exp_home: str | None = None,
    got_home: str | None = None,
    *,
    stream: str = "stdout",
    allow_progress: bool | None = None,
    allow_lock_warning: bool | None = None,
    argv: Sequence[str] | None = None,
) -> str | None:
    """Standard output or error.

    Transient lock-file warnings (`Warning: Invalid lock file '...'`) are stripped only on
    `stderr` when the reference stream itself contains a lock warning (or `allow_lock_warning`
    is explicitly True). Ray-tracer progress lines (`Rendering: 0..100 %`) are stripped only
    when the reference stream itself contains a progress line (or `allow_progress` is
    explicitly True)."""
    _ = argv
    e_norm = normalise(expected, exp_root, exp_home)
    g_norm = normalise(got, got_root, got_home)
    strip_lock = (
        allow_lock_warning
        if allow_lock_warning is not None
        else (stream == "stderr" and bool(LOCK_WARNING.search(e_norm)))
    )
    if strip_lock and stream == "stderr":
        e_norm = LOCK_WARNING.sub("", e_norm)
        g_norm = LOCK_WARNING.sub("", g_norm)
    strip_progress = (
        allow_progress if allow_progress is not None else bool(PROGRESS.search(e_norm))
    )
    if strip_progress:
        e_norm = PROGRESS.sub("", e_norm)
        g_norm = PROGRESS.sub("", g_norm)
    return compare_text(e_norm, g_norm)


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


_EASYEDA_OUTLINE_SNAP_TOL = 0.1  # mm tolerance for KiCad EasyEDA Edge.Cuts seam healing


def _snap_edge_cuts_arc_seams(
    vecs: list[tuple[float, ...]],
    other_edge_pts: tuple[tuple[float, float], ...] = (),
) -> list[tuple[float, ...]]:
    """Canonically close open mutual-nearest-neighbor `Edge.Cuts` arc seams within
    `_EASYEDA_OUTLINE_SNAP_TOL` to their pairwise midpoint, matching KiCad's
    order-dependent EasyEDA board-outline gap-closing pass without relaxing arc
    geometry tolerances. Already-closed arc-to-arc junctions are never snapped, and
    a candidate pair is eligible only if at least one of its two endpoints is genuinely
    open (does not already touch another `Edge.Cuts` graphic in `other_edge_pts`)."""
    n = len(vecs)
    if n < 2:
        return vecs
    endpoints = [
        (i, slot, vecs[i][slot], vecs[i][slot + 1]) for i in range(n) for slot in (0, 4)
    ]
    cand_eps: list[int] = []
    touches_other: dict[int, bool] = {}
    for idx, (ai, _, ax, ay) in enumerate(endpoints):
        arc_closed = any(
            bi != ai and _pt_close(ax, ay, bx, by, _EASYEDA_ARC_TOL)
            for bi, _, bx, by in endpoints
        )
        if not arc_closed:
            cand_eps.append(idx)
            touches_other[idx] = any(
                _pt_close(ax, ay, ox, oy, _EASYEDA_ARC_TOL) for ox, oy in other_edge_pts
            )
    if len(cand_eps) < 2:
        return vecs
    # Greedily pair endpoints from different arcs within _EASYEDA_OUTLINE_SNAP_TOL by
    # shortest distance whenever at least one endpoint is genuinely unconnected.
    pairs: list[tuple[float, int, int]] = []
    for a_i, idx in enumerate(cand_eps):
        ai, _, ax, ay = endpoints[idx]
        for jdx in cand_eps[a_i + 1 :]:
            bi, _, bx, by = endpoints[jdx]
            if bi == ai or (touches_other[idx] and touches_other[jdx]):
                continue
            d = math.hypot(ax - bx, ay - by)
            if d <= _EASYEDA_OUTLINE_SNAP_TOL:
                pairs.append((d, idx, jdx))
    if not pairs:
        return vecs
    pairs.sort()
    mutable = [list(v) for v in vecs]
    snapped: set[int] = set()
    changed = False
    for _, idx, jdx in pairs:
        if idx in snapped or jdx in snapped:
            continue
        ai, aslot, ax, ay = endpoints[idx]
        bi, bslot, bx, by = endpoints[jdx]
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        mutable[ai][aslot], mutable[ai][aslot + 1] = mx, my
        mutable[bi][bslot], mutable[bi][bslot + 1] = mx, my
        snapped.add(idx)
        snapped.add(jdx)
        changed = True
    return [tuple(v) for v in mutable] if changed else vecs


def _match_arc_vectors_direct(
    exp_vecs: list[tuple[float, ...]], got_vecs: list[tuple[float, ...]]
) -> bool:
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


def _match_arc_vectors(
    exp_vecs: list[tuple[float, ...]],
    got_vecs: list[tuple[float, ...]],
    *,
    is_edge_cuts: bool = False,
    exp_other_edge_pts: tuple[tuple[float, float], ...] = (),
    got_other_edge_pts: tuple[tuple[float, float], ...] = (),
) -> bool:
    """True iff `exp_vecs` and `got_vecs` can be paired 1-to-1 as geometrically
    equivalent circular arcs within `_EASYEDA_ARC_TOL`."""
    if len(exp_vecs) != len(got_vecs):
        return False
    if not exp_vecs:
        return True
    if any(len(v) != 6 for v in exp_vecs) or any(len(v) != 6 for v in got_vecs):
        return _match_coord_vectors(exp_vecs, got_vecs)
    if _match_arc_vectors_direct(exp_vecs, got_vecs):
        return True
    if is_edge_cuts and len(exp_vecs) >= 2:
        snapped_exp = _snap_edge_cuts_arc_seams(exp_vecs, exp_other_edge_pts)
        snapped_got = _snap_edge_cuts_arc_seams(got_vecs, got_other_edge_pts)
        if snapped_exp != exp_vecs or snapped_got != got_vecs:
            return _match_arc_vectors_direct(snapped_exp, snapped_got)
    return False


def _resolve_footprint_for_invariants(
    raw_fp: str,
    uuid_counts,
    shared_ids: dict[str, str] | None,
    group_budget: list[int],
) -> (
    tuple[
        str,
        tuple[tuple[float, ...], dict[str, list]],
        list[tuple[str, str, str, object]],
    ]
    | None
):
    """Build a coordinate-jitter-independent key and per-child-skeleton payload map for a
    footprint, resolving footprint-local `(group ... (members ...))` references (including
    nested groups and member coordinates) before masking IDs.

    Returns `(fp_key, fp_data, sub_entries)` where `sub_entries` lists
    `(sub_uuid, sub_digest, member_desc_key, member_desc_payload)` for each child item of
    the footprint that has an own UUID (used if a board-level group references it), or None
    if malformed or over group expansion budget."""
    sub_spans = _strict_top_items(raw_fp, allow_head_atoms=True)
    if sub_spans is None:
        return None
    if not sub_spans:
        skel, coords = _extract_coord_skeleton(_masked(raw_fp, uuid_counts, shared_ids))
        return skel, (coords, {}), []

    raw_subs = [raw_fp[sa:sb] for sa, sb in sub_spans]
    resolved_subs = list(raw_subs)
    fp_names: dict[str, str] = {}
    fp_member_descs: dict[str, tuple[str, object]] = {}
    non_group_skels: dict[int, tuple[str, tuple[float, ...]]] = {}
    for idx, sub in enumerate(raw_subs):
        if sub.startswith("(group"):
            continue
        s_skel, s_coords = _extract_coord_skeleton(
            _masked(sub, uuid_counts, shared_ids)
        )
        non_group_skels[idx] = (s_skel, s_coords)
        sid = _own_id(sub)
        if sid:
            fp_names[sid] = hashlib.sha1(s_skel.encode()).hexdigest()[:12]
            fp_member_descs[sid] = (s_skel, s_coords)

    fp_groups = [(i, sub) for i, sub in enumerate(raw_subs) if sub.startswith("(group")]
    if fp_groups:
        _resolve_group_digests(
            fp_groups,
            resolved_subs,
            fp_names,
            lambda resolved: hashlib.sha1(
                _extract_coord_skeleton(_masked(resolved, uuid_counts, shared_ids))[
                    0
                ].encode()
            ).hexdigest()[:12],
        )

    fp_group_by_id: dict[str, tuple[str, str, tuple[float, ...]]] = {}
    fp_group_info_by_idx: dict[int, tuple[str, tuple[float, ...], str | None]] = {}
    for gidx, graw in fp_groups:
        g_skel, g_coords = _extract_coord_skeleton(
            _masked(resolved_subs[gidx], uuid_counts, shared_ids)
        )
        gid = _own_id(graw)
        fp_group_info_by_idx[gidx] = (g_skel, g_coords, gid)
        if gid:
            fp_group_by_id[gid] = (graw, g_skel, g_coords)

    def _fp_group_members(
        group_raw: str, ancestors: frozenset[str], depth: int = 0
    ) -> dict[str, list[object]] | None:
        if depth > _MAX_GROUP_DEPTH:
            return None
        mg: dict[str, list[object]] = collections.defaultdict(list)
        for member_args in _iter_members_lists(group_raw):
            for raw_id in re.findall(r'"([^"]*)"', member_args):
                group_budget[0] -= 1
                if group_budget[0] < 0:
                    return None
                mid = raw_id.lower()
                if mid in fp_group_by_id:
                    if mid in ancestors:
                        mg["cycle"].append(())
                    else:
                        child_raw, child_skel, child_coords = fp_group_by_id[mid]
                        child_mg = _fp_group_members(
                            child_raw, ancestors | {mid}, depth + 1
                        )
                        if child_mg is None:
                            return None
                        mg["group:" + child_skel].append((child_coords, child_mg))
                elif mid in fp_member_descs:
                    mskel, mpayload = fp_member_descs[mid]
                    mg[mskel].append(mpayload)
                else:
                    mg["?"].append(())
        return dict(mg)

    head_skel, head_coords = _extract_coord_skeleton(
        _masked(raw_fp[: sub_spans[0][0]], uuid_counts, shared_ids)
    )
    tail_skel, tail_coords = _extract_coord_skeleton(
        _masked(raw_fp[sub_spans[-1][1] :], uuid_counts, shared_ids)
    )
    child_groups: dict[str, list] = collections.defaultdict(list)
    child_skels: list[str] = []
    group_payloads: dict[
        int, tuple[str, tuple[tuple[float, ...], dict[str, list]]]
    ] = {}
    for idx in range(len(raw_subs)):
        if idx in fp_group_info_by_idx:
            g_skel, g_coords, gid = fp_group_info_by_idx[idx]
            anc = frozenset({gid}) if gid else frozenset()
            mg = _fp_group_members(raw_subs[idx], anc)
            if mg is None:
                return None
            g_key = "group:" + g_skel
            child_skels.append(g_key)
            child_groups[g_key].append((g_coords, mg))
            group_payloads[idx] = (g_key, (g_coords, mg))
        else:
            s_skel, s_coords = non_group_skels[idx]
            child_skels.append(s_skel)
            child_groups[s_skel].append(s_coords)

    fp_key = head_skel + "\n".join(sorted(child_skels)) + tail_skel
    fp_data = (head_coords + tail_coords, dict(child_groups))
    fp_at = tuple(
        coord
        for cskel in sorted(fp_data[1])
        if cskel.startswith("(at") and len(cskel) > 3 and cskel[3].isspace()
        for cvec in sorted(fp_data[1][cskel])
        for coord in cvec
    )
    parent_coords = fp_data[0] + fp_at

    sub_entries: list[tuple[str, str, str, object]] = []
    for idx, sub in enumerate(raw_subs):
        sid = _own_id(sub)
        if not sid:
            continue
        if idx in group_payloads:
            g_key, g_payload = group_payloads[idx]
            sub_entries.append((sid, fp_names[sid], g_key, g_payload))
        else:
            s_skel, s_coords = non_group_skels[idx]
            sub_tag = "sub_arc:" if _is_arc_skeleton(s_skel) else "sub:"
            sub_entries.append(
                (
                    sid,
                    fp_names[sid],
                    f"{sub_tag}{fp_key}|{s_skel}",
                    (parent_coords, s_coords),
                )
            )
    return fp_key, fp_data, sub_entries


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
    # board/footprint item UUID (including footprint-local groups) so `(group ...)` member
    # hashes never flip on coordinate jitter while group matching still enforces member
    # coordinates within tolerance.
    group_budget = [_MAX_GROUP_EXPANSION_NODES]
    names: dict[str, str] = {}
    member_descs: dict[str, tuple[str, object]] = {}
    resolved_fps: dict[int, tuple[str, tuple[tuple[float, ...], dict[str, list]]]] = {}
    for idx, r in enumerate(raw_items):
        if r.startswith(_FP_PREFIXES):
            fp_res = _resolve_footprint_for_invariants(
                r, uuid_counts, shared_ids, group_budget
            )
            if fp_res is None:
                return None
            fp_key, fp_data, sub_entries = fp_res
            resolved_fps[idx] = (fp_key, fp_data)
            fid = _own_id(r)
            if fid:
                names[fid] = hashlib.sha1(fp_key.encode()).hexdigest()[:12]
                member_descs[fid] = ("fp:" + fp_key, fp_data)
            for sid, sdigest, mkey, mpayload in sub_entries:
                names[sid] = sdigest
                member_descs[sid] = (mkey, mpayload)
        elif not r.startswith("(group"):
            iid = _own_id(r)
            if iid:
                item_r = (
                    _mask_teardrop_priority(r)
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

    def _group_member_groups(
        group_raw: str, ancestors: frozenset[str], depth: int = 0
    ) -> dict[str, list[object]] | None:
        if depth > _MAX_GROUP_DEPTH:
            return None
        mg: dict[str, list[object]] = collections.defaultdict(list)
        for member_args in _iter_members_lists(group_raw):
            for raw_id in re.findall(r'"([^"]*)"', member_args):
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
        if idx in resolved_fps:
            fp_key, fp_data = resolved_fps[idx]
            out.append(("fp:" + fp_key, fp_data))
            continue
        if k.startswith("(zone") and "(teardrop" in k:
            k = _mask_teardrop_priority(k)
        masked = _masked(k, uuid_counts, shared_ids)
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
    efp: tuple[tuple[float, ...], dict[str, list]],
    gfp: tuple[tuple[float, ...], dict[str, list]],
) -> bool:
    ec, eg = efp
    gc, gg = gfp
    if len(ec) != len(gc) or any(
        abs(x - y) > _EASYEDA_COORD_TOL for x, y in zip(ec, gc)
    ):
        return False
    if eg.keys() != gg.keys():
        return False
    for k in eg:
        if k.startswith("group:"):
            if not _match_groups(eg[k], gg[k]):
                return False
        elif _is_arc_skeleton(k):
            if not _match_arc_vectors(eg[k], gg[k]):
                return False
        elif not _match_coord_vectors(eg[k], gg[k]):
            return False
    return True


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


def _collect_other_edge_cuts_pts(
    groups: dict[str, list], exclude_skel: str
) -> tuple[tuple[float, float], ...]:
    """Collect endpoint/vertex coordinates of all other `Edge.Cuts` graphic items
    (`gr_line`, `gr_rect`, `gr_poly`, `gr_arc`, `gr_curve`) in `groups` excluding
    `exclude_skel`, so arc endpoints already joined to other outline graphics are
    recognized as closed."""
    pts: list[tuple[float, float]] = []
    for sk, payloads in groups.items():
        if (
            sk == exclude_skel
            or '(layer "Edge.Cuts")' not in sk
            or not sk.startswith("item:")
        ):
            continue
        raw = sk.removeprefix("item:")
        if raw.startswith("(gr_arc"):
            for vec in payloads:
                if isinstance(vec, tuple) and len(vec) == 6:
                    pts.append((vec[0], vec[1]))
                    pts.append((vec[4], vec[5]))
        elif raw.startswith("(gr_rect"):
            for vec in payloads:
                if isinstance(vec, tuple) and len(vec) == 4:
                    x1, y1, x2, y2 = vec
                    pts.extend(((x1, y1), (x2, y1), (x2, y2), (x1, y2)))
        elif raw.startswith(("(gr_line", "(gr_poly", "(gr_curve")):
            for vec in payloads:
                if isinstance(vec, tuple) and len(vec) >= 2 and len(vec) % 2 == 0:
                    for i in range(0, len(vec), 2):
                        pts.append((vec[i], vec[i + 1]))
    return tuple(pts)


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
            is_edge_cuts = '(layer "Edge.Cuts")' in skel
            exp_other = (
                _collect_other_edge_cuts_pts(exp_groups, skel) if is_edge_cuts else ()
            )
            got_other = (
                _collect_other_edge_cuts_pts(got_groups, skel) if is_edge_cuts else ()
            )
            if not _match_arc_vectors(
                exp_groups[skel],
                got_groups[skel],
                is_edge_cuts=is_edge_cuts,
                exp_other_edge_pts=exp_other,
                got_other_edge_pts=got_other,
            ):
                return f"board item coordinates differ beyond {_EASYEDA_ARC_TOL} mm for {skel[:100]!r}"
        elif not _match_coord_vectors(exp_groups[skel], got_groups[skel]):
            return f"board item coordinates differ beyond {_EASYEDA_COORD_TOL} mm for {skel[:100]!r}"
    return None


_EASYEDA_STR_COORD_RE = re.compile(
    r"(?<![A-Za-z0-9_.])"
    r"([-+]?\d+\.\d{4,})(\s*(?:mm|in|mils?|um|cm)?\s*,\s*)"
    r"([-+]?\d+\.\d{4,})(\s*(?:mm|in|mils?|um|cm)?)"
    r"(?![A-Za-z0-9_.])"
)


def _compare_report_string(a: str, b: str) -> bool:
    """Exact string equality except 4+-decimal coordinate pairs (`x, y` / `(x mm, y mm)`)
    may differ within `_EASYEDA_COORD_TOL`."""
    if a == b:
        return True
    ma = list(_EASYEDA_STR_COORD_RE.finditer(a))
    mb = list(_EASYEDA_STR_COORD_RE.finditer(b))
    if not ma or len(ma) != len(mb):
        return False
    pa, pb = 0, 0
    for xa, xb in zip(ma, mb):
        if a[pa : xa.start()] != b[pb : xb.start()]:
            return False
        if xa.group(2) != xb.group(2) or xa.group(4) != xb.group(4):
            return False
        if (
            abs(float(xa.group(1)) - float(xb.group(1))) > _EASYEDA_COORD_TOL
            or abs(float(xa.group(3)) - float(xb.group(3))) > _EASYEDA_COORD_TOL
        ):
            return False
        pa, pb = xa.end(), xb.end()
    return a[pa:] == b[pb:]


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
            masked = _EASYEDA_STR_COORD_RE.sub(r"<F>\2<F>\4", cur)
            parts.append(json.dumps(masked))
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
        if isinstance(a, int):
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
    ext = _ext(rel)
    try:
        et = normalise(
            expected.decode("utf-8"), exp_root, exp_home, is_stream=False, ext=ext
        )
    except UnicodeDecodeError:
        return None if expected == gb else "content differs"
    try:
        gt = normalise(gb.decode("utf-8"), got_root, got_home, is_stream=False, ext=ext)
    except UnicodeDecodeError:
        return "not text"
    if ext == ".kicad_pcb" or et.lstrip().startswith("(kicad_pcb"):
        return compare_board_invariants(et, gt, exp_ids=exp_ids, got_ids=got_ids)
    if ext == ".json":
        return compare_report_invariants(et, gt)
    return compare_text(et, gt)
