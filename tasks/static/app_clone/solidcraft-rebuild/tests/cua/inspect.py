#!/usr/bin/env python3
"""Safe file inspection tool for SolidCraft CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular file inside /cua/sub and /cua/ref without following symlinks or blocking on FIFOs.
For CAD files (.sc, .step, .iges, .stl, .obj, .3mf, .glb), stages immutable copies and evaluates
both with gold `solidcraft-cli eval` to print exact volume/area/bbox/body-count comparisons.
"""
from __future__ import annotations

import grp
import hashlib
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, "/tests")
from verifier.compare import (
    CAD_EVAL_EXTS,
    COMPARE_UID,
    compare_dxf,
    compare_json,
    compare_text,
    eval_cad_with_gold,
    mask_text,
    strip_volatile,
    validate_step_file,
)
from verifier.harness import NETNS, netns_works

SUB_ROOT = Path("/cua/sub")
REF_ROOT = Path("/cua/ref")
ORIG_ROOT = Path("/cua/projects")
GOLD_CLI = Path("/opt/gold/bin/solidcraft-cli")
MAX_BYTES = 16 * 1024 * 1024


def _read_safe_bytes(root: Path, rel: str) -> tuple[bytes | None, str | None]:
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None, "invalid path"
    parts = Path(rel).parts
    if not parts:
        return None, "invalid path"
    dir_fd = -1
    fd = -1
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file"
        if st.st_size > MAX_BYTES:
            return None, "file too large"
        chunks: list[bytes] = []
        total = 0
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            total += len(b)
            if total > MAX_BYTES:
                return None, "file too large"
            chunks.append(b)
        return b"".join(chunks), None
    except OSError as e:
        if e.errno == 40:
            return None, "refused: symlink"
        return None, f"cannot open: {e.strerror}"
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _script_sc_with_gold(sc_path: Path) -> tuple[list | None, str]:
    """Extract the persisted parametric command timeline from a `.sc` file using gold `script` under UID 10002."""
    td = Path(tempfile.mkdtemp(prefix="cua_sc_"))
    os.chmod(td, 0o755)
    try:
        copy = td / sc_path.name
        shutil.copy2(sc_path, copy)
        os.chmod(copy, 0o644)
        home = td / "home"
        home.mkdir()
        who = {}
        prefix = []
        if os.geteuid() == 0:
            os.chown(home, COMPARE_UID, COMPARE_UID)
            extra = []
            try:
                extra.append(grp.getgrnam("goldcmp").gr_gid)
            except KeyError:
                pass
            who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": extra}
            if netns_works(COMPARE_UID):
                prefix = list(NETNS)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LC_ALL": "C.UTF-8"}
        p = subprocess.run(
            [*prefix, str(GOLD_CLI), "script", str(copy)],
            capture_output=True, text=True, timeout=60, env=env, check=False, **who,
        )
        if p.returncode != 0:
            return None, f"gold script rc={p.returncode}: {p.stderr.strip()[:120]}"
        return json.loads(p.stdout), "ok"
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return None, f"gold script error: {exc}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def _holes_cad_with_gold(cad_path: Path) -> tuple[list[dict] | None, str]:
    """Extract label-independent cylindrical hole geometry (center, axis, diameter, depth) via gold `inspect.holes`."""
    td = Path(tempfile.mkdtemp(prefix="cua_holes_"))
    os.chmod(td, 0o755)
    try:
        copy = td / cad_path.name
        shutil.copy2(cad_path, copy)
        os.chmod(copy, 0o644)
        home = td / "home"
        home.mkdir()
        script = td / "holes.json"
        script.write_text(
            json.dumps([
                {"command": "doc.open", "params": {"path": str(copy)}},
                {"command": "inspect.holes", "params": {}},
            ]),
            encoding="utf-8",
        )
        os.chmod(script, 0o644)
        who = {}
        prefix = []
        if os.geteuid() == 0:
            os.chown(home, COMPARE_UID, COMPARE_UID)
            extra = []
            try:
                extra.append(grp.getgrnam("goldcmp").gr_gid)
            except KeyError:
                pass
            who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": extra}
            if netns_works(COMPARE_UID):
                prefix = list(NETNS)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LC_ALL": "C.UTF-8"}
        p = subprocess.run(
            [*prefix, str(GOLD_CLI), "run", str(script), "--results"],
            capture_output=True, text=True, timeout=60, env=env, check=False, **who,
        )
        if p.returncode != 0:
            return None, f"gold holes rc={p.returncode}: {p.stderr.strip()[:120]}"
        res = json.loads(p.stdout)
        holes_raw = (res[1].get("holes") or []) if isinstance(res, list) and len(res) >= 2 and isinstance(res[1], dict) else []
        return _holes_projection(holes_raw), "ok"
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, TypeError, ValueError) as exc:
        return None, f"gold holes error: {exc}"
    finally:
        shutil.rmtree(td, ignore_errors=True)


def _holes_projection(holes_raw: list[dict]) -> list[dict]:
    """Normalize detected holes into label-independent sorted descriptors (diameter, depth, through, center, axis)."""
    out = []
    for h in holes_raw or []:
        if not isinstance(h, dict):
            continue
        ctr = [float(x) for x in (h.get("center") or [])]
        axis = [float(x) for x in (h.get("axis") or [])]
        # Canonicalize axis sign for through-holes (direction +/- along the same axis is geometrically identical)
        if bool(h.get("through", False)) and len(axis) == 3:
            for c in axis:
                if abs(c) > 1e-6:
                    if c < 0:
                        axis = [-v for v in axis]
                    break
        out.append({
            "diameter": float(h.get("diameter", 0.0)),
            "depth": float(h.get("depth", 0.0)),
            "through": bool(h.get("through", False)),
            "center": ctr,
            "axis": axis,
        })
    out.sort(
        key=lambda x: (
            round(x["diameter"], 3),
            round(x["depth"], 3),
            tuple(round(v, 2) for v in x["center"]),
        )
    )
    return out


def _geometry_projection(ev: dict) -> dict:
    """Extract label-independent geometric invariants from a gold `eval` report.

    Ignores STEP product/representation/body label strings while tightly preserving body count,
    closedness, volume (null-safe for open surfaces), surface area, bounding box, center of mass,
    and face-type counts.
    """
    bodies_out = []
    for b in ev.get("bodies", []) or []:
        if not isinstance(b, dict):
            continue
        bbox = b.get("bbox") or {}
        com = b.get("center_of_mass") or b.get("centroid")
        face_types = b.get("face_types")
        raw_vol = b.get("volume_mm3")
        vol = None if raw_vol is None else float(raw_vol)
        raw_area = b.get("area_mm2")
        area = None if raw_area is None else float(raw_area)
        bodies_out.append({
            "closed": bool(b.get("closed", True)),
            "volume_mm3": vol,
            "area_mm2": area,
            "faces": int(b.get("faces", 0)),
            "edges": int(b.get("edges", 0)),
            "vertices": int(b.get("vertices", 0)),
            "bbox": {
                "min": [float(x) for x in (bbox.get("min") or [])],
                "max": [float(x) for x in (bbox.get("max") or [])],
            },
            "center_of_mass": [float(x) for x in com] if isinstance(com, list) else None,
            "face_types": face_types if isinstance(face_types, dict) else None,
        })
    bodies_out.sort(
        key=lambda x: (
            x["closed"],
            -1.0 if x["volume_mm3"] is None else round(x["volume_mm3"], 2),
            -1.0 if x["area_mm2"] is None else round(x["area_mm2"], 2),
            tuple(round(v, 2) for v in x["bbox"]["min"]),
        )
    )
    tot = ev.get("total") or {}
    return {
        "body_count": int(ev.get("body_count", len(bodies_out))),
        "total_volume_mm3": float(tot.get("volume_mm3") or 0.0),
        "total_area_mm2": float(tot.get("area_mm2") or 0.0),
        "bodies": bodies_out,
    }


def _has_positive_solid(gp: dict) -> bool:
    return any(
        b["closed"]
        and isinstance(b["volume_mm3"], (int, float))
        and math.isfinite(b["volume_mm3"])
        and b["volume_mm3"] > 0.0
        for b in gp["bodies"]
    )


def _geom_close(a: object, b: object, *, key: str = "") -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if key == "center_of_mass":
            return math.isclose(float(a), float(b), rel_tol=1e-5, abs_tol=0.001)
        if key == "center":
            return math.isclose(float(a), float(b), rel_tol=1e-5, abs_tol=0.005)
        if key == "axis":
            return math.isclose(float(a), float(b), rel_tol=1e-4, abs_tol=1e-3)
        if key in ("diameter", "depth"):
            return math.isclose(float(a), float(b), rel_tol=1e-4, abs_tol=0.005)
        if key in ("min", "max"):
            return math.isclose(float(a), float(b), rel_tol=1e-4, abs_tol=0.005)
        return math.isclose(float(a), float(b), rel_tol=1e-4, abs_tol=1e-3)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_geom_close(a[k], b[k], key=str(k)) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(_geom_close(x, y, key=key) for x, y in zip(a, b, strict=True))
    return a == b


def _read_settled_bytes(root: Path, rel: str, wait_s: float = 2.0) -> tuple[bytes | None, str | None]:
    """Read file safely, polling briefly for freshly-written files to settle."""
    deadline = time.monotonic() + wait_s
    last_b: bytes | None = None
    last_err: str | None = None
    while True:
        b, err = _read_safe_bytes(root, rel)
        if err is None and b:
            if last_b is not None and b == last_b:
                return b, None
            last_b = b
            if time.monotonic() >= deadline:
                return b, None
            time.sleep(0.15)
            continue
        last_err = err
        if time.monotonic() >= deadline:
            return b, last_err
        time.sleep(0.2)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: /cua/bin/inspect <relative-path>")
        return 2
    rel = sys.argv[1]
    sub_b, sub_err = _read_settled_bytes(SUB_ROOT, rel)
    ref_b, ref_err = _read_settled_bytes(REF_ROOT, rel)
    print(f"FILE: {rel}")
    if ref_err is not None:
        print(f"REF_ERROR: {ref_err}")
    if sub_err is not None:
        print(f"SUB_ERROR: {sub_err}")
    orig_b, orig_err = _read_safe_bytes(ORIG_ROOT, rel)
    if orig_err is None and orig_b is not None and sub_b is not None and ref_b is not None:
        orig_sha = hashlib.sha256(orig_b).hexdigest()
        sub_sha = hashlib.sha256(sub_b).hexdigest()
        ref_sha = hashlib.sha256(ref_b).hexdigest()
        sub_unch = sub_sha == orig_sha
        ref_unch = ref_sha == orig_sha
        state_orig = "SAME" if (sub_unch and ref_unch) else "MODIFIED"
        print(f"ORIGINAL_UNCHANGED: {state_orig} (sub_matches_starter={sub_unch} ref_matches_starter={ref_unch})")

    ext = Path(rel).suffix.lower()
    if ext in CAD_EVAL_EXTS and ref_b is not None and sub_b is not None:
        td = Path(tempfile.mkdtemp(prefix="cua_eval_"))
        try:
            rf = td / f"ref{ext}"
            sf = td / f"sub{ext}"
            rf.write_bytes(ref_b)
            sf.write_bytes(sub_b)
            if ext in (".step", ".stp"):
                ok_sr, why_sr = validate_step_file(rf)
                ok_ss, why_ss = validate_step_file(sf)
                print(f"STEP_VALID: ref={ok_sr} sub={ok_ss}")
                if not ok_sr or not ok_ss:
                    print(f"STEP_DETAIL: ref={why_sr} sub={why_ss}")
                    print("STATE: INVALID_STEP")
                    print("MATCH: DIFFERENT")
                    return 0
            ev_r, err_r = eval_cad_with_gold(GOLD_CLI, rf)
            ev_s, err_s = eval_cad_with_gold(GOLD_CLI, sf)
            if ev_r is None or ev_s is None:
                print(f"MATCH: DIFFERENT (ref={err_r}, sub={err_s})")
            else:
                gp_r = _geometry_projection(ev_r)
                gp_s = _geometry_projection(ev_s)
                same = _geom_close(gp_r, gp_s)
                if ext in (".step", ".stp", ".iges", ".igs", ".sc"):
                    hr, herr_r = _holes_cad_with_gold(rf)
                    hs, herr_s = _holes_cad_with_gold(sf)
                    if hr is not None and hs is not None:
                        holes_same = _geom_close(hr, hs)
                        print(f"HOLES_MATCH: {'SAME' if holes_same else 'DIFFERENT'} (ref={len(hr)}, sub={len(hs)})")
                        same = same and holes_same
                    elif hr is not None or hs is not None:
                        print(f"HOLES_MATCH: DIFFERENT (ref={herr_r}, sub={herr_s})")
                        same = False
                ref_blank = gp_r["body_count"] == 0 and gp_r["total_volume_mm3"] == 0.0
                sub_blank = gp_s["body_count"] == 0 and gp_s["total_volume_mm3"] == 0.0
                sub_has_solid = _has_positive_solid(gp_s)
                print(
                    f"GEOMETRY_SUMMARY: ref_bodies={gp_r['body_count']} ref_vol={gp_r['total_volume_mm3']:.3f} "
                    f"sub_bodies={gp_s['body_count']} sub_vol={gp_s['total_volume_mm3']:.3f}"
                )
                if ref_blank and sub_blank:
                    print("STATE: UNCHANGED_BLANK (zero bodies and zero volume on both sides)")
                elif sub_blank:
                    print("STATE: SUB_BLANK (submission has zero bodies/volume)")
                elif not sub_has_solid:
                    print("STATE: NO_SOLID (submission has no closed positive-volume solid body)")
                else:
                    print("STATE: NONEMPTY_SOLID")
                if ext == ".sc":
                    sr, serr_r = _script_sc_with_gold(rf)
                    ss, serr_s = _script_sc_with_gold(sf)
                    # Validate script envelopes and compare editable commands list (not transient internal design stem title).
                    sr_cmds = sr.get("commands") if isinstance(sr, dict) and isinstance(sr.get("commands"), list) else None
                    ss_cmds = ss.get("commands") if isinstance(ss, dict) and isinstance(ss.get("commands"), list) else None
                    script_same = (
                        sr_cmds is not None
                        and ss_cmds is not None
                        and compare_json(json.dumps(sr_cmds), json.dumps(ss_cmds), rel_tol=1e-3, abs_tol=1e-3)
                    )
                    print(f"TIMELINE_MATCH: {'SAME' if script_same else 'DIFFERENT'} (ref={serr_r}, sub={serr_s})")
                    same = same and script_same
                print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
                print("--- REFERENCE EVAL ---")
                print(json.dumps(strip_volatile(ev_r), indent=2, default=str)[:2000])
                print("--- SUBMISSION EVAL ---")
                print(json.dumps(strip_volatile(ev_s), indent=2, default=str)[:2000])
        finally:
            shutil.rmtree(td, ignore_errors=True)
        return 0

    if ext == ".dxf" and sub_b is not None and ref_b is not None:
        ref_txt = ref_b.decode("utf-8", errors="replace")
        sub_txt = sub_b.decode("utf-8", errors="replace")
        same, why, info = compare_dxf(ref_txt, sub_txt)
        # Also cross-check stock DXF sketch import (curves & closed profiles) on valid DXFs so
        # no export that stock SolidCraft fails to import or closes with fewer profiles can score SAME.
        if info["ref_valid"] and info["sub_valid"]:
            td = Path(tempfile.mkdtemp(prefix="cua_dxf_"))
            if os.geteuid() == 0:
                os.chown(td, 0, COMPARE_UID)
            os.chmod(td, 0o750)
            try:
                rf = td / "ref.dxf"
                sf = td / "sub.dxf"
                rf.write_bytes(ref_b)
                sf.write_bytes(sub_b)
                if os.geteuid() == 0:
                    os.chown(rf, 0, COMPARE_UID)
                    os.chown(sf, 0, COMPARE_UID)
                os.chmod(rf, 0o640)
                os.chmod(sf, 0o640)

                def _stock_dxf_import(dxf_p: Path) -> tuple[dict | None, str]:
                    script_p = td / f"imp_{dxf_p.stem}.json"
                    script_p.write_text(
                        json.dumps([
                            {"command": "sketch.create", "params": {"plane": "XY"}},
                            {"command": "sketch.insert_dxf", "params": {"path": str(dxf_p)}},
                            {"command": "sketch.finish", "params": {}},
                        ]),
                        encoding="utf-8",
                    )
                    home = td / f"home_{dxf_p.stem}"
                    home.mkdir(exist_ok=True)
                    who: dict = {}
                    prefix: list[str] = []
                    if os.geteuid() == 0:
                        os.chown(script_p, 0, COMPARE_UID)
                        os.chmod(script_p, 0o640)
                        os.chown(home, COMPARE_UID, COMPARE_UID)
                        extra: list[int] = []
                        try:
                            extra.append(grp.getgrnam("goldcmp").gr_gid)
                        except KeyError:
                            pass
                        who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": extra}
                        if netns_works(COMPARE_UID):
                            prefix = list(NETNS)
                    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home), "LC_ALL": "C.UTF-8"}
                    try:
                        p = subprocess.run(
                            [*prefix, str(GOLD_CLI), "run", str(script_p), "--results"],
                            capture_output=True, text=True, timeout=60, env=env, check=False, **who,
                        )
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        return None, f"error: {exc}"
                    if p.returncode != 0:
                        return None, f"rc={p.returncode}: {(p.stderr or p.stdout).strip()[:140]}"
                    try:
                        res = json.loads(p.stdout)
                        steps = res.get("results", res) if isinstance(res, dict) else res

                        def _step_field(st: object, key: str) -> int | None:
                            if not isinstance(st, dict):
                                return None
                            v = st.get(key)
                            if v is None and isinstance(st.get("result"), dict):
                                v = st["result"].get(key)
                            return v if isinstance(v, int) and not isinstance(v, bool) else None

                        curves = _step_field(steps[1], "curves") if isinstance(steps, list) and len(steps) >= 2 else None
                        profiles = _step_field(steps[2], "profiles") if isinstance(steps, list) and len(steps) >= 3 else None
                        if curves is None or profiles is None:
                            return None, f"missing numeric counts (curves={curves}, profiles={profiles})"
                        return {"curves": curves, "profiles": profiles}, "ok"
                    except (json.JSONDecodeError, TypeError, AttributeError, IndexError) as exc:
                        return None, f"parse: {exc}"

                ir, err_ir = _stock_dxf_import(rf)
                is_, err_is = _stock_dxf_import(sf)
                print(f"DXF_IMPORT: ref={ir if ir is not None else err_ir} sub={is_ if is_ is not None else err_is}")
                if ir is not None and ir["curves"] > 0:
                    if is_ is None:
                        same = False
                        why = f"sub_stock_dxf_import_failed({err_is})"
                    elif ir != is_:
                        same = False
                        why = f"stock_dxf_import_mismatch(ref={ir},sub={is_})"
            finally:
                shutil.rmtree(td, ignore_errors=True)
        print(f"DXF_VALID: ref={info['ref_valid']} sub={info['sub_valid']}")
        print(f"DXF_UNITS: ref={info['ref_units']} sub={info['sub_units']}")
        print(f"DXF_ENTITIES_REF: {json.dumps(info['ref_counts'], sort_keys=True)}")
        print(f"DXF_ENTITIES_SUB: {json.dumps(info['sub_counts'], sort_keys=True)}")
        print(f"DXF_DETAIL: {why}")
        if not same and "ref_entities" in info and "sub_entities" in info:
            print(f"DXF_SEGMENTS_REF: {json.dumps(info['ref_entities'])[:900]}")
            print(f"DXF_SEGMENTS_SUB: {json.dumps(info['sub_entities'])[:900]}")
        print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
        return 0

    if ext in CAD_EVAL_EXTS or ext == ".dxf":
        print("MATCH: DIFFERENT")
        return 0

    if sub_b is not None and ref_b is not None:
        ref_txt = ref_b.decode("utf-8", errors="replace")
        sub_txt = sub_b.decode("utf-8", errors="replace")
        if ext == ".json":
            same = compare_json(ref_txt, sub_txt, ("/cua/ref",), ("/cua/sub",))
        else:
            same = compare_text(ref_txt, sub_txt, ("/cua/ref",), ("/cua/sub",))
        print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
        print("--- REFERENCE ---")
        print(mask_text(ref_txt, ("/cua/ref",))[:2000])
        print("--- SUBMISSION ---")
        print(mask_text(sub_txt, ("/cua/sub",))[:2000])
    elif ref_b is not None:
        print("--- REFERENCE ---")
        print(mask_text(ref_b.decode("utf-8", errors="replace"), ("/cua/ref",))[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
