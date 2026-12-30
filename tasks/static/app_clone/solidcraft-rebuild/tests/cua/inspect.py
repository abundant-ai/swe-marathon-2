#!/usr/bin/env python3
"""Safe file inspection tool for SolidCraft CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular file inside /cua/sub and /cua/ref without following symlinks or blocking on FIFOs.
For CAD files (.sc, .step, .iges, .stl, .obj, .3mf, .glb), stages immutable copies and evaluates
both with gold `solidcraft-cli eval` to print exact volume/area/bbox/body-count comparisons.
"""
from __future__ import annotations

import grp
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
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
)
from verifier.harness import NETNS, netns_works

SUB_ROOT = Path("/cua/sub")
REF_ROOT = Path("/cua/ref")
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


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: /cua/bin/inspect <relative-path>")
        return 2
    rel = sys.argv[1]
    sub_b, sub_err = _read_safe_bytes(SUB_ROOT, rel)
    ref_b, ref_err = _read_safe_bytes(REF_ROOT, rel)
    print(f"FILE: {rel}")
    if ref_err is not None:
        print(f"REF_ERROR: {ref_err}")
    if sub_err is not None:
        print(f"SUB_ERROR: {sub_err}")

    ext = Path(rel).suffix.lower()
    if ext in CAD_EVAL_EXTS and ref_b is not None and sub_b is not None:
        td = Path(tempfile.mkdtemp(prefix="cua_eval_"))
        try:
            rf = td / f"ref{ext}"
            sf = td / f"sub{ext}"
            rf.write_bytes(ref_b)
            sf.write_bytes(sub_b)
            ev_r, err_r = eval_cad_with_gold(GOLD_CLI, rf)
            ev_s, err_s = eval_cad_with_gold(GOLD_CLI, sf)
            if ev_r is None or ev_s is None:
                print(f"MATCH: DIFFERENT (ref={err_r}, sub={err_s})")
            else:
                same = compare_json(json.dumps(ev_r), json.dumps(ev_s), rel_tol=1e-3, abs_tol=1e-3)
                if ext == ".sc":
                    sr, serr_r = _script_sc_with_gold(rf)
                    ss, serr_s = _script_sc_with_gold(sf)
                    script_same = (
                        sr is not None
                        and ss is not None
                        and compare_json(json.dumps(sr), json.dumps(ss), rel_tol=1e-3, abs_tol=1e-3)
                    )
                    print(f"TIMELINE_MATCH: {'SAME' if script_same else 'DIFFERENT'} (ref={serr_r}, sub={serr_s})")
                    same = same and script_same
                print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
                print("--- REFERENCE EVAL ---")
                print(json.dumps(strip_volatile(ev_r), indent=2)[:2000])
                print("--- SUBMISSION EVAL ---")
                print(json.dumps(strip_volatile(ev_s), indent=2)[:2000])
        finally:
            shutil.rmtree(td, ignore_errors=True)
        return 0

    if ext == ".dxf" and sub_b is not None and ref_b is not None:
        ref_txt = ref_b.decode("utf-8", errors="replace")
        sub_txt = sub_b.decode("utf-8", errors="replace")
        same, why, info = compare_dxf(ref_txt, sub_txt)
        print(f"DXF_VALID: ref={info['ref_valid']} sub={info['sub_valid']}")
        print(f"DXF_UNITS: ref={info['ref_units']} sub={info['sub_units']}")
        print(f"DXF_ENTITIES_REF: {json.dumps(info['ref_counts'], sort_keys=True)}")
        print(f"DXF_ENTITIES_SUB: {json.dumps(info['sub_counts'], sort_keys=True)}")
        print(f"DXF_DETAIL: {why}")
        print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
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
