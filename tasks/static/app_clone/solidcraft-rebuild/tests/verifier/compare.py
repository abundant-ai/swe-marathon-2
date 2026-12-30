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
_BASE36_ID_KEYS = {"id", "source", "drawing", "sheet", "view", "table", "parent", "view_id", "revision_id", "note"}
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
        r'("(?:id|source|drawing|sheet|view|table|parent|view_id|revision_id|note)"\s*:\s*)"[0-9a-z]{13}"',
        r'\1"<ID>"',
        out,
    )
    out = re.sub(r'("guid"\s*:\s*)"[0-9a-f]{32}"', r'\1"<GUID>"', out)
    out = re.sub(r"\bID [0-9a-f]{12}\b", "ID <HASH>", out)
    out = re.sub(r'data-object="[0-9]+"', 'data-object="<OBJ>"', out)
    out = re.sub(r'(id="[a-zA-Z0-9_-]*?)[0-9a-z]{13}([^"]*")', r"\1<ID>\2", out)
    out = re.sub(r"(into the plugin cache in )[0-9.]+ s\b", r"\1<TIME> s", out)
    return out


def strip_volatile(obj: Any, prefixes: tuple[str, ...] = ()) -> Any:
    if isinstance(obj, dict):
        is_var_export = str(obj.get("path", "")).endswith((".svg", ".pdf"))
        out = {}
        for k, v in obj.items():
            if _is_volatile_key(k) or (k == "bytes" and is_var_export):
                continue
            if k in _BASE36_ID_KEYS and isinstance(v, str) and _BASE36_ID_RE.match(v):
                out[k] = "<ID>"
            elif k == "pages" and isinstance(v, list) and all(isinstance(x, str) and _BASE36_ID_RE.match(x) for x in v):
                out[k] = ["<ID>"] * len(v)
            elif k == "guid" and isinstance(v, str) and _HEX32_RE.match(v):
                out[k] = "<GUID>"
            elif k == "design_hash" and isinstance(v, str) and _HEX64_RE.match(v):
                out[k] = "<HASH>"
            elif k in _EPOCH_KEYS and isinstance(v, int) and not isinstance(v, bool) and v >= 1_500_000_000:
                out[k] = "<EPOCH>"
            elif (
                k == "text"
                and obj.get("type") == "text"
                and isinstance(v, str)
                and v.lstrip().startswith(("{", "["))
            ):
                try:
                    out[k] = strip_volatile(_loads_strict(v), prefixes)
                except (json.JSONDecodeError, TypeError, ValueError):
                    out[k] = mask_text(v, prefixes)
            else:
                out[k] = strip_volatile(v, prefixes)
        return out
    if isinstance(obj, list):
        items = [strip_volatile(x, prefixes) for x in obj]
        if items and all(isinstance(x, dict) and x.get("view") == "<ID>" and "stats" in x for x in items):
            items.sort(key=lambda x: json.dumps(x, sort_keys=True))
        return items
    if isinstance(obj, str):
        return mask_text(obj, prefixes)
    return obj


def _json_close(a: Any, b: Any, *, rel_tol: float = 1e-4, abs_tol: float = 1e-5) -> bool:
    # Enforce strict bool != int distinction
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if math.isnan(a) or math.isnan(b):
            return False
        return math.isclose(float(a), float(b), rel_tol=rel_tol, abs_tol=abs_tol)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_json_close(a[k], b[k], rel_tol=rel_tol, abs_tol=abs_tol) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(_json_close(x, y, rel_tol=rel_tol, abs_tol=abs_tol) for x, y in zip(a, b, strict=True))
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
        ra = strip_volatile(_loads_strict(ref_text), ref_prefixes)
        sb = strip_volatile(_loads_strict(sub_text), sub_prefixes)
    except (json.JSONDecodeError, TypeError, ValueError):
        return False
    return _json_close(ra, sb, rel_tol=rel_tol, abs_tol=abs_tol)


def compare_text(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> bool:
    return mask_text(ref_text, ref_prefixes).strip() == mask_text(sub_text, sub_prefixes).strip()


def compare_png(
    ref_png: Path,
    sub_png: Path,
    *,
    fuzz_pct: float = 2.0,
    max_diff_ratio: float = 0.005,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
) -> tuple[bool, str]:
    if not ref_png.is_file() or not sub_png.is_file():
        return False, "missing png"
    if hashlib.sha256(ref_png.read_bytes()).hexdigest() == hashlib.sha256(sub_png.read_bytes()).hexdigest():
        return True, "exact"

    cmp_root.mkdir(parents=True, exist_ok=True, mode=0o755)
    os.chmod(cmp_root, 0o755)
    td = Path(tempfile.mkdtemp(prefix="png_", dir=cmp_root))
    os.chmod(td, 0o755)
    try:
        r_copy = td / "ref.png"
        s_copy = td / "sub.png"
        shutil.copy2(ref_png, r_copy)
        shutil.copy2(sub_png, s_copy)
        os.chmod(r_copy, 0o644)
        os.chmod(s_copy, 0o644)

        who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": []} if os.geteuid() == 0 else {}
        prefix = NETNS if (os.geteuid() == 0 and netns_works(COMPARE_UID)) else []

        id_r = subprocess.run(
            [*prefix, "identify", "-format", "%w %h", str(r_copy)],
            capture_output=True, text=True, timeout=30, check=False, **who,
        )
        id_s = subprocess.run(
            [*prefix, "identify", "-format", "%w %h", str(s_copy)],
            capture_output=True, text=True, timeout=30, check=False, **who,
        )
        if id_r.returncode != 0 or id_s.returncode != 0:
            return False, "identify failed"
        if id_r.stdout.strip() != id_s.stdout.strip():
            return False, f"dim mismatch: {id_r.stdout.strip()} vs {id_s.stdout.strip()}"
        w, h = (int(x) for x in id_r.stdout.strip().split())
        total_px = max(1, w * h)

        cmp_p = subprocess.run(
            [*prefix, "compare", "-metric", "AE", "-fuzz", f"{fuzz_pct}%", str(r_copy), str(s_copy), "null:"],
            capture_output=True, text=True, timeout=60, check=False, **who,
        )
        toks = (cmp_p.stderr or cmp_p.stdout).strip().split()
        try:
            ae = int(float(toks[0]))
        except (IndexError, ValueError):
            return False, f"compare parse error: {(cmp_p.stderr or cmp_p.stdout)[:120]}"
        ratio = ae / total_px
        return ratio <= max_diff_ratio, f"ae={ae}/{total_px} ({ratio:.4%})"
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
    r_lines = [ln.strip() for ln in ref_text.splitlines() if ln.strip()]
    s_lines = [ln.strip() for ln in sub_text.splitlines() if ln.strip()]
    if not r_lines:
        return False, False
    try:
        r_raw = [_loads_strict(ln) for ln in r_lines]
    except (json.JSONDecodeError, TypeError, ValueError):
        return False, False
    ref_is_rpc = all(_is_jsonrpc_obj(x) for x in r_raw)
    if not s_lines:
        return ref_is_rpc, False
    try:
        s_raw = [_loads_strict(ln) for ln in s_lines]
    except (json.JSONDecodeError, TypeError, ValueError):
        return (True, False) if ref_is_rpc else (False, False)
    if len(r_raw) != len(s_raw):
        return True, False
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
        ra = strip_volatile(ra_orig, ref_prefixes)
        sb = strip_volatile(sb_orig, sub_prefixes)
        if not _json_close(ra, sb, rel_tol=rel_tol, abs_tol=abs_tol):
            return True, False
    return True, True


def compare_pdf(ref_pdf: Path, sub_pdf: Path, *, cmp_root: Path = Path("/tmp/solidcraft-png-cmp")) -> tuple[bool, str]:
    """Rasterize ALL pages of both PDFs under UID 10002 (into a UID-10002-writable output dir) and compare."""
    if not ref_pdf.is_file() or not sub_pdf.is_file():
        return False, "missing pdf"
    cmp_root.mkdir(parents=True, exist_ok=True, mode=0o755)
    os.chmod(cmp_root, 0o755)
    td = Path(tempfile.mkdtemp(prefix="pdf_", dir=cmp_root))
    os.chmod(td, 0o755)
    try:
        r_copy, s_copy = td / "ref.pdf", td / "sub.pdf"
        shutil.copy2(ref_pdf, r_copy)
        shutil.copy2(sub_pdf, s_copy)
        os.chmod(r_copy, 0o644)
        os.chmod(s_copy, 0o644)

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
    cmp_root.mkdir(parents=True, exist_ok=True, mode=0o755)
    os.chmod(cmp_root, 0o755)
    td = Path(tempfile.mkdtemp(prefix="cad_", dir=cmp_root))
    os.chmod(td, 0o755)
    try:
        target = td / cad_file.name
        shutil.copy2(cad_file, target)
        os.chmod(target, 0o644)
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
    except (zipfile.BadZipFile, OSError) as exc:
        return False, f"invalid usdz zip: {exc}"


def compare_cad_output(
    gold_cli: Path,
    ref_file: Path,
    sub_file: Path,
    *,
    cmp_root: Path = Path("/tmp/solidcraft-png-cmp"),
) -> tuple[bool, str]:
    """Compare two CAD outputs: byte-identical fast path, else cross-open gold `eval` structural parity."""
    if not ref_file.is_file() or not sub_file.is_file():
        return False, "missing file"
    if sub_file.suffix.lower() == ".usdz":
        ok_z, why_z = _validate_usdz_package(sub_file)
        if not ok_z:
            return False, why_z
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
    """Decode ALL frames of both ICO files under UID 10002 and compare dimensions and pixels."""
    if not ref_ico.is_file() or not sub_ico.is_file():
        return False, "missing ico"
    if hashlib.sha256(ref_ico.read_bytes()).hexdigest() == hashlib.sha256(sub_ico.read_bytes()).hexdigest():
        return True, "exact"
    cmp_root.mkdir(parents=True, exist_ok=True, mode=0o755)
    os.chmod(cmp_root, 0o755)
    td = Path(tempfile.mkdtemp(prefix="ico_", dir=cmp_root))
    os.chmod(td, 0o755)
    try:
        r_copy, s_copy = td / "ref.ico", td / "sub.ico"
        shutil.copy2(ref_ico, r_copy)
        shutil.copy2(sub_ico, s_copy)
        os.chmod(r_copy, 0o644)
        os.chmod(s_copy, 0o644)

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
                [*prefix, "convert", str(p), str(out_dir / f"{tag}-%02d.png")],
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


_DXF_FLOAT_CODES = {10, 20, 30, 11, 21, 31, 12, 22, 32, 13, 23, 33, 40, 41, 42, 43, 50, 51, 52, 53}
_DXF_TEXT_CODES = {1, 2, 3, 7, 8}
_DXF_INT_CODES = {62, 70, 71, 72, 73, 74}


def parse_dxf(text: str) -> dict[str, Any]:
    """Parse an ASCII DXF file into normalized header units, TABLES layers, and handle-independent entities."""
    raw_lines = [ln.rstrip("\r") for ln in text.splitlines()]
    while raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    if len(raw_lines) % 2 != 0:
        return {"valid": False, "error": f"odd line count ({len(raw_lines)})"}
    pairs: list[tuple[int, str]] = []
    i = 0
    while i < len(raw_lines):
        code_s = raw_lines[i].strip()
        val_s = raw_lines[i + 1].strip()
        i += 2
        try:
            code = int(code_s)
        except ValueError:
            return {"valid": False, "error": f"invalid group code {code_s!r}"}
        pairs.append((code, val_s))
        if (code, val_s) == (0, "EOF") and i < len(raw_lines):
            return {"valid": False, "error": "trailing tokens after EOF"}
    if not pairs or pairs[-1] != (0, "EOF"):
        return {"valid": False, "error": "missing EOF marker"}

    section: str | None = None
    in_header_var: str | None = None
    insunits: int | None = None
    entities: list[dict[str, Any]] = []
    cur_ent: dict[str, Any] | None = None
    layers: dict[str, dict[str, int]] = {}
    cur_layer: dict[str, Any] | None = None
    has_entities_section = False

    def _flush_entity() -> None:
        nonlocal cur_ent
        if cur_ent is not None:
            entities.append(cur_ent)
            cur_ent = None

    def _flush_layer() -> None:
        nonlocal cur_layer
        if cur_layer is not None and cur_layer.get("name"):
            layers[cur_layer["name"]] = {
                "color": int(cur_layer.get("color", 7)),
                "flags": int(cur_layer.get("flags", 0)),
            }
        cur_layer = None

    idx = 0
    while idx < len(pairs):
        code, val = pairs[idx]
        idx += 1
        if code == 0 and val == "SECTION":
            if idx < len(pairs) and pairs[idx][0] == 2:
                section = pairs[idx][1].upper()
                idx += 1
                if section == "ENTITIES":
                    has_entities_section = True
            continue
        if code == 0 and val == "ENDSEC":
            _flush_entity()
            _flush_layer()
            section = None
            in_header_var = None
            continue
        if section == "HEADER":
            if code == 9:
                in_header_var = val.upper()
            elif in_header_var == "$INSUNITS" and code == 70:
                try:
                    insunits = int(val)
                except ValueError:
                    pass
            continue
        if section == "TABLES":
            if code == 0:
                _flush_layer()
                if val.upper() == "LAYER":
                    cur_layer = {}
                continue
            if cur_layer is not None:
                if code == 2:
                    cur_layer["name"] = val
                elif code == 62:
                    try:
                        cur_layer["color"] = int(val)
                    except ValueError:
                        pass
                elif code == 70:
                    try:
                        cur_layer["flags"] = int(val)
                    except ValueError:
                        pass
            continue
        if section == "ENTITIES":
            if code == 0:
                _flush_entity()
                if val.upper() != "SEQEND":
                    cur_ent = {"type": val.upper(), "nums": [], "texts": {}, "ints": {}}
                continue
            if cur_ent is None:
                continue
            if code in (5, 100, 102, 105, 330, 360):
                continue
            if code in _DXF_FLOAT_CODES:
                try:
                    cur_ent["nums"].append((code, round(float(val), 3)))
                except ValueError:
                    pass
            elif code in _DXF_TEXT_CODES:
                cur_ent["texts"][str(code)] = val
            elif code in _DXF_INT_CODES:
                try:
                    cur_ent["ints"][str(code)] = int(val)
                except ValueError:
                    pass

    _flush_entity()
    _flush_layer()
    if not has_entities_section:
        return {"valid": False, "error": "missing ENTITIES section"}

    by_type: dict[str, int] = {}
    for e in entities:
        t = e["type"]
        by_type[t] = by_type.get(t, 0) + 1
    entities.sort(key=lambda e: json.dumps(e, sort_keys=True))
    return {
        "valid": True,
        "insunits": insunits,
        "layers": layers,
        "entity_count": len(entities),
        "by_type": by_type,
        "entities": entities,
    }


def compare_dxf(ref_text: str, sub_text: str) -> tuple[bool, str, dict[str, Any]]:
    """Compare two DXF files structurally (validity, $INSUNITS, TABLES layers, entity types & geometry)."""
    rp = parse_dxf(ref_text)
    sp = parse_dxf(sub_text)
    info = {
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
    if rp["entity_count"] != sp["entity_count"] or rp["by_type"] != sp["by_type"]:
        return False, f"dxf_entity_counts_mismatch({rp['by_type']}!={sp['by_type']})", info
    for idx, (re_ent, se_ent) in enumerate(zip(rp["entities"], sp["entities"], strict=True)):
        if re_ent["type"] != se_ent["type"] or re_ent["texts"] != se_ent["texts"] or re_ent["ints"] != se_ent["ints"]:
            return False, f"dxf_entity_{idx}_attr_mismatch", info
        if len(re_ent["nums"]) != len(se_ent["nums"]):
            return False, f"dxf_entity_{idx}_coord_count_mismatch", info
        for (c1, v1), (c2, v2) in zip(re_ent["nums"], se_ent["nums"], strict=True):
            if c1 != c2 or not math.isclose(v1, v2, rel_tol=1e-3, abs_tol=1e-2):
                return False, f"dxf_entity_{idx}_geom_mismatch(code={c1}:{v1}!={v2})", info
    return True, f"dxf_match(entities={rp['entity_count']},units={rp['insunits']})", info


def _parse_urdf_attr(val: str) -> Any:
    """Parse space-separated numeric URDF attributes (xyz, rpy, inertia, dims) into floats for tolerance comparison."""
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
        attrs[k] = _parse_urdf_attr(v_masked)
    children = [_urdf_to_obj(c, prefixes) for c in elem]
    # Canonicalize unordered sibling groups (links/joints/materials under <robot>) while preserving tag semantics
    if elem.tag == "robot":
        children.sort(key=lambda c: (c["tag"], str(c["attrib"].get("name", "")), json.dumps(c, sort_keys=True)))
    text = (elem.text or "").strip()
    return {"tag": elem.tag, "attrib": attrs, "text": mask_text(text, prefixes), "children": children}


def compare_urdf(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Compare URDF XML robot descriptions semantically (whitespace, indentation, attribute order independent)."""
    try:
        r_root = ET.fromstring(ref_text)
        s_root = ET.fromstring(sub_text)
    except ET.ParseError as exc:
        return False, f"urdf_parse_error:{exc}"
    if r_root.tag != "robot" or s_root.tag != "robot":
        return False, f"urdf_bad_root:{r_root.tag}/{s_root.tag}"
    ro = _urdf_to_obj(r_root, ref_prefixes)
    so = _urdf_to_obj(s_root, sub_prefixes)
    ok = _json_close(ro, so, rel_tol=1e-3, abs_tol=1e-4)
    return ok, "urdf_match" if ok else "urdf_mismatch"


def _eval_blend_with_gold(gold_cli: Path, blend_file: Path, *, cmp_root: Path = Path("/tmp/solidcraft-png-cmp")) -> tuple[dict | None, str]:
    """Validate Blender header and cross-import .blend via gold `form.blend.import` under UID 10002."""
    if not blend_file.is_file():
        return None, "missing blend"
    head = blend_file.read_bytes()[:7]
    if head != b"BLENDER":
        return None, f"invalid blend magic: {head!r}"
    cmp_root.mkdir(parents=True, exist_ok=True, mode=0o755)
    os.chmod(cmp_root, 0o755)
    td = Path(tempfile.mkdtemp(prefix="blend_", dir=cmp_root))
    os.chmod(td, 0o755)
    try:
        target = td / blend_file.name
        shutil.copy2(blend_file, target)
        os.chmod(target, 0o644)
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
        os.chmod(script, 0o644)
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


def _parse_svg_geom_attr(val: str) -> tuple[list[Any] | None, str | None]:
    """Tokenize an SVG geometry attribute strictly, rejecting any unrecognized characters."""
    out: list[Any] = []
    pos = 0
    n = len(val)
    while pos < n:
        if val[pos].isspace():
            pos += 1
            continue
        m = _SVG_TOKEN_RE.match(val, pos)
        if m is None:
            return None, f"unexpected_char:{val[pos]!r}"
        tok = m.group(0)
        pos = m.end()
        if tok == ",":
            continue
        try:
            out.append(float(tok))
        except ValueError:
            out.append(tok)
    return out, None


def _svg_to_obj(elem: ET.Element, prefixes: tuple[str, ...]) -> tuple[dict[str, Any] | None, str | None]:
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
            attrs[ak] = re.sub(r"[0-9a-z]{13}", "<ID>", mask_text(v, prefixes))
        elif ak in _SVG_NUM_ATTRS:
            parsed, perr = _parse_svg_geom_attr(mask_text(v, prefixes))
            if perr is not None:
                return None, f"invalid_geom_attr:{ak}:{perr}"
            attrs[ak] = parsed
        else:
            vm = mask_text(v, prefixes).strip()
            attrs[ak] = " ".join(vm.split())
    children = []
    for c in elem:
        co, cerr = _svg_to_obj(c, prefixes)
        if cerr is not None:
            return None, cerr
        children.append(co)
    text = mask_text(elem.text or "", prefixes) if tag in ("text", "tspan") else (elem.text or "").strip()
    return {"tag": tag, "attrib": attrs, "text": text, "children": children}, None


def compare_svg(
    ref_text: str,
    sub_text: str,
    ref_prefixes: tuple[str, ...] = (),
    sub_prefixes: tuple[str, ...] = (),
) -> tuple[bool, str]:
    """Compare SVG XML documents semantically (strict SVG namespace, numeric geometry tolerance, attr/whitespace independent)."""
    try:
        r_root = ET.fromstring(ref_text)
        s_root = ET.fromstring(sub_text)
    except ET.ParseError as exc:
        return False, f"svg_parse_error:{exc}"
    if r_root.tag != f"{{{_SVG_NS}}}svg" or s_root.tag != f"{{{_SVG_NS}}}svg":
        return False, f"svg_bad_root:{r_root.tag}/{s_root.tag}"
    ro, rerr = _svg_to_obj(r_root, ref_prefixes)
    if rerr is not None:
        return False, f"ref_{rerr}"
    so, serr = _svg_to_obj(s_root, sub_prefixes)
    if serr is not None:
        return False, f"sub_{serr}"
    ok = _json_close(ro, so, rel_tol=1e-3, abs_tol=1e-3)
    return ok, "svg_match" if ok else "svg_mismatch"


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
        rt = ref_path.read_text(encoding="utf-8", errors="replace")
        st = sub_path.read_text(encoding="utf-8", errors="replace")
        if (
            rt.lstrip().startswith(("{", "["))
            and st.lstrip().startswith(("{", "["))
            and compare_json(rt, st, ref_prefixes, sub_prefixes)
        ):
            return True, "json_stdout_match"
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
