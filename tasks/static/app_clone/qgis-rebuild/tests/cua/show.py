#!/opt/cmp/bin/python -I
"""Safe side-by-side CUA inspector (`/cua/bin/show`) for qgis-rebuild.

The ONLY command whose stdout reaches the CUA Judge. Never follows symlinks inside
candidate-owned directories (`/cua/sub`, `/cua/home-sub`); opens regular files strictly
within each side's root via `O_NOFOLLOW` and compares geospatial artifacts semantically
using `tests/verifier/compare.py`.
"""

from __future__ import annotations

import errno
import math
import os
import pwd
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, "/tests")

from verifier import compare as C
from verifier.limits import chown_tree, clean_user_temp, kill_user, run_isolated_command

SUB_DIR = Path("/cua/sub")
REF_DIR = Path("/cua/ref")
SUB_HOME = Path("/cua/home-sub")
REF_HOME = Path("/cua/home-ref")
ROOT_XAUTH = "/cua/x/root.xauth"
ROOT_TMP_DIR = Path("/var/lib/qgis-grade/tmp")
HX_WORK_DIR = Path("/var/lib/qgis-work")
SUB_PROCESS_BIN = Path("/app/rebuild/bin/qgis_process")
REF_PROCESS_BIN = Path("/opt/gold/bin/qgis_process")
SUB_UID = SUB_GID = 10001
HX_UID = HX_GID = 10100  # dedicated worker UID isolated from live GUI on SUB_UID
HX_TIMEOUT_SEC = 300.0
MAX_INSPECT_BYTES = 128 << 20
MAX_SNAPSHOT_BYTES = 256 << 20


def _safe_rel(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"unsafe relative path: {rel!r}")
    return p


def _copy_safe_file(base: Path, rel: Path, dst_dir: Path) -> tuple[Path | None, str | None]:
    """Safely open `base / rel` walking every component with O_NOFOLLOW and copy to `dst_dir`."""
    cur_fd = -1
    try:
        cur_fd = os.open(str(base), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        parts = rel.parts
        if not parts:
            return None, "empty path"
        for comp in parts[:-1]:
            nxt = os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt
        leaf = parts[-1]
        open_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        ffd = os.open(leaf, open_flags, dir_fd=cur_fd)
        try:
            st = os.fstat(ffd)
            if not stat.S_ISREG(st.st_mode):
                return None, f"{rel} is not a regular file"
            if st.st_size > MAX_INSPECT_BYTES:
                return None, f"{rel} exceeds inspect size cap ({st.st_size} bytes)"
            out_path = dst_dir / leaf
            copied = 0
            with os.fdopen(ffd, "rb") as src, out_path.open("wb") as dst:
                ffd = -1
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > MAX_INSPECT_BYTES:
                        dst.close()
                        out_path.unlink(missing_ok=True)
                        return None, f"{rel} grew beyond inspect size cap ({MAX_INSPECT_BYTES} bytes)"
                    dst.write(chunk)
            return out_path, None
        finally:
            if ffd >= 0:
                os.close(ffd)
    except OSError as exc:
        return None, f"{rel}: {exc.strerror or exc}"
    finally:
        if cur_fd >= 0:
            os.close(cur_fd)


_GPKG_SNAPSHOT_RETRIES = 12


def _probe_safe_file(
    base: Path, rel: Path
) -> tuple[tuple[int, int, int, int, int, bytes, bytes] | None, str | None]:
    """Safely inspect `base / rel` via O_NOFOLLOW without copying.

    Returns:
      (fingerprint, None) if regular file exists,
      (None, None) if absent (ENOENT),
      (None, error) if symlink, non-regular, oversized, or unreadable.
    """
    cur_fd = -1
    try:
        cur_fd = os.open(str(base), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        parts = rel.parts
        if not parts:
            return None, "empty path"
        for comp in parts[:-1]:
            nxt = os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt
        open_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        ffd = os.open(parts[-1], open_flags, dir_fd=cur_fd)
        try:
            st = os.fstat(ffd)
            if not stat.S_ISREG(st.st_mode):
                return None, f"{rel} is not a regular file"
            if st.st_size > MAX_INSPECT_BYTES:
                return None, f"{rel} exceeds inspect size cap ({st.st_size} bytes)"
            head = os.pread(ffd, 100, 0)
            tail = os.pread(ffd, 64, max(0, st.st_size - 64)) if st.st_size > 100 else head
            fp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, head, tail)
            return fp, None
        finally:
            os.close(ffd)
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            return None, None
        return None, f"{rel}: {exc.strerror or exc}"
    finally:
        if cur_fd >= 0:
            os.close(cur_fd)


def _checkpoint_gpkg_snapshot(gpkg_path: Path) -> None:
    """Replay and truncate any copied `-wal` journal on a private GeoPackage snapshot."""
    wal_path = gpkg_path.with_name(gpkg_path.name + "-wal")
    if not wal_path.is_file():
        return
    conn = None
    try:
        conn = sqlite3.connect(str(gpkg_path), timeout=5.0)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.commit()
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def _copy_safe_gpkg_consistent(
    base: Path, rel: Path, dst_dir: Path, *, max_attempts: int = _GPKG_SNAPSHOT_RETRIES
) -> tuple[Path | None, str | None]:
    """Copy a GeoPackage and any `-wal` journal as a consistent snapshot.

    Verifies that neither the main database nor `-wal` changed, checkpointed, or disappeared
    between the two copies; retries the entire pair until stable, then replays `-wal`.
    """
    wal_rel = rel.with_name(rel.name + "-wal")
    dst_main = dst_dir / rel.name
    dst_wal = dst_dir / wal_rel.name
    last_err: str | None = None

    for attempt in range(max_attempts):
        dst_main.unlink(missing_ok=True)
        dst_wal.unlink(missing_ok=True)

        main_before, merr = _probe_safe_file(base, rel)
        if merr is not None:
            return None, merr
        if main_before is None:
            return None, f"{rel}: No such file or directory"
        wal_before, werr = _probe_safe_file(base, wal_rel)
        if werr is not None:
            return None, werr

        main_p, cerr = _copy_safe_file(base, rel, dst_dir)
        if cerr or main_p is None:
            last_err = cerr or f"failed copying {rel}"
            time.sleep(0.02 * (attempt + 1))
            continue

        wal_p: Path | None = None
        if wal_before is not None:
            wal_p, wcerr = _copy_safe_file(base, wal_rel, dst_dir)
            if wcerr is not None or wal_p is None:
                # WAL vanished/changed mid-snapshot (e.g. concurrent checkpoint on writer close); retry.
                last_err = wcerr or f"WAL changed during snapshot of {rel}"
                time.sleep(0.02 * (attempt + 1))
                continue

        main_after, merr2 = _probe_safe_file(base, rel)
        wal_after, werr2 = _probe_safe_file(base, wal_rel)
        if merr2 is not None:
            return None, merr2
        if werr2 is not None:
            return None, werr2

        main_size_ok = main_after is not None and main_p.stat().st_size == main_after[2]
        wal_size_ok = (
            (wal_after is None and wal_p is None)
            or (wal_after is not None and wal_p is not None and wal_p.stat().st_size == wal_after[2])
        )
        if main_before == main_after and wal_before == wal_after and main_size_ok and wal_size_ok:
            if wal_p is not None:
                _checkpoint_gpkg_snapshot(main_p)
            return main_p, None

        last_err = f"concurrent SQLite write/checkpoint during snapshot of {rel}"
        time.sleep(0.02 * (attempt + 1))

    dst_main.unlink(missing_ok=True)
    dst_wal.unlink(missing_ok=True)
    return None, last_err or f"could not obtain consistent GeoPackage snapshot for {rel}"


def _copy_safe_shapefile_set(base: Path, rel: Path, dst_dir: Path) -> tuple[Path | None, str | None]:
    """Copy a vector file (Shapefile sidecars or consistent GeoPackage WAL snapshot) safely."""
    ext = rel.suffix.lower()
    if ext == ".gpkg":
        return _copy_safe_gpkg_consistent(base, rel, dst_dir)
    main_p, err = _copy_safe_file(base, rel, dst_dir)
    if err or main_p is None:
        return None, err
    if ext == ".shp":
        for side_ext in (".shx", ".dbf", ".prj", ".cpg"):
            copied_lower, _ = _copy_safe_file(base, rel.with_suffix(side_ext), dst_dir)
            if copied_lower is None:
                _copy_safe_file(base, rel.with_suffix(side_ext.upper()), dst_dir)
    return main_p, None


def _copy_safe_raster_set(base: Path, rel: Path, dst_dir: Path) -> tuple[Path | None, str | None]:
    """Copy a raster file and any external GDAL `.msk` validity-mask sidecar safely."""
    main_p, err = _copy_safe_file(base, rel, dst_dir)
    if err or main_p is None:
        return None, err
    _copy_safe_file(base, rel.with_name(rel.name + ".msk"), dst_dir)
    return main_p, None


def _snapshot_tree_safe(src_root: Path, dst_root: Path) -> None:
    """Safely snapshot regular files under `src_root` into `dst_root` via O_NOFOLLOW.

    Skips symlinks, special files, and standalone SQLite `-wal`/`-shm` sidecars; copies
    every `.gpkg` via `_copy_safe_gpkg_consistent` so committed WAL transactions are captured
    consistently without checkpoint races.
    """
    dst_root.mkdir(parents=True, exist_ok=True)
    copied_bytes = 0

    def _walk(rel_dir: Path) -> None:
        nonlocal copied_bytes
        cur = src_root if rel_dir == Path(".") else (src_root / rel_dir)
        try:
            dir_fd = os.open(str(cur), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return
        try:
            names = sorted(os.listdir(dir_fd))
            for name in names:
                if name.endswith(("-wal", "-shm")):
                    continue
                child_rel = Path(name) if rel_dir == Path(".") else (rel_dir / name)
                try:
                    st = os.lstat(name, dir_fd=dir_fd)
                except OSError:
                    continue
                if stat.S_ISLNK(st.st_mode):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    (dst_root / child_rel).mkdir(parents=True, exist_ok=True)
                    _walk(child_rel)
                elif stat.S_ISREG(st.st_mode):
                    if st.st_size > MAX_INSPECT_BYTES or copied_bytes + st.st_size > MAX_SNAPSHOT_BYTES:
                        continue
                    out_parent = dst_root / child_rel.parent
                    out_parent.mkdir(parents=True, exist_ok=True)
                    if child_rel.suffix.lower() == ".gpkg":
                        out_p, err = _copy_safe_gpkg_consistent(src_root, child_rel, out_parent)
                    else:
                        out_p, err = _copy_safe_file(src_root, child_rel, out_parent)
                    if err is None and out_p is not None:
                        try:
                            copied_bytes += out_p.stat().st_size
                        except OSError:
                            copied_bytes += st.st_size
        finally:
            os.close(dir_fd)

    _walk(Path("."))


def _cmd_titles() -> int:
    env = {"PATH": "/usr/bin:/bin", "XAUTHORITY": ROOT_XAUTH}
    for label, disp in (("SUBMISSION", ":2"), ("REFERENCE", ":3")):
        p = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--name", "."],
            env={**env, "DISPLAY": disp},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        wids = [w for w in p.stdout.split() if w.isdigit()]
        print(f"=== {label} ({disp}) windows ({len(wids)}) ===")
        for wid in wids:
            nm = subprocess.run(
                ["xdotool", "getwindowname", wid],
                env={**env, "DISPLAY": disp},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout.strip()
            geom = subprocess.run(
                ["xdotool", "getwindowgeometry", "--shell", wid],
                env={**env, "DISPLAY": disp},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            ).stdout
            kv = dict(line.split("=", 1) for line in geom.splitlines() if "=" in line)
            print(
                f"  id={wid} size={kv.get('WIDTH', '?')}x{kv.get('HEIGHT', '?')} "
                f"pos={kv.get('X', '?')},{kv.get('Y', '?')} title={nm!r}"
            )
    return 0


def _cmd_procs() -> int:
    sub_n = 0
    ref_n = 0
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            st = os.stat(f"/proc/{d}")
            cmd = Path(f"/proc/{d}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
            if st.st_uid == SUB_UID:
                sub_n += 1
            elif "/opt/gold/bin/qgis" in cmd:
                ref_n += 1
        except OSError:
            continue
    print(f"SUBMISSION_PROCS={sub_n}")
    print(f"REFERENCE_PROCS={ref_n}")
    return 0


def _cmd_ls(rel: str = ".") -> int:
    rp = _safe_rel(rel) if rel != "." else Path(".")
    for label, base in (("SUBMISSION", SUB_DIR), ("REFERENCE", REF_DIR)):
        target = base if rp == Path(".") else (base / rp)
        print(f"=== {label} ls {rel} ===")
        if not target.is_dir() or target.is_symlink():
            print("  (missing directory)")
            continue
        for entry in sorted(target.iterdir()):
            try:
                st = entry.lstat()
                kind = "LNK" if stat.S_ISLNK(st.st_mode) else ("DIR" if stat.S_ISDIR(st.st_mode) else f"{st.st_size}B")
                print(f"  {entry.name} ({kind})")
            except OSError:
                continue
    return 0


def _check_digitized_geometry(
    sg, rg, *, is_geographic: bool, target_code: str
) -> str | None:
    """Validate a manually digitized feature against the reference with screen-resolution tolerance."""
    if sg is None or sg.is_empty or not sg.is_valid:
        return f"digitized feature {target_code!r} geometry invalid or empty"
    if rg is None or rg.is_empty:
        return f"reference digitized feature {target_code!r} geometry empty"
    s_fam = C._normalize_geom_family(sg.geom_type)
    r_fam = C._normalize_geom_family(rg.geom_type)
    if s_fam != r_fam:
        return f"digitized feature {target_code!r} geometry type mismatch: sub={sg.geom_type!r} vs ref={rg.geom_type!r}"
    if rg.area > 0.0:
        if sg.area <= 0.0:
            return f"digitized feature {target_code!r} polygon has zero area"
        # Require >=4 distinct polygon exterior vertices when reference is a rectangle (>=4).
        def _ext_vert_count(g) -> int:
            poly = g.geoms[0] if hasattr(g, "geoms") else g
            coords = list(poly.exterior.coords)
            if len(coords) >= 2 and coords[0] == coords[-1]:
                coords = coords[:-1]
            return len(set(coords))

        if _ext_vert_count(rg) >= 4 and _ext_vert_count(sg) < 4:
            return f"digitized feature {target_code!r} has fewer than 4 polygon vertices ({_ext_vert_count(sg)})"
        # Check map location (centroid within 300 m / 0.003 deg — generous for 1280x800 manual clicking,
        # strictly rejecting misplaced/unrelated shapes).
        sc, rc = sg.centroid, rg.centroid
        cdist = math.hypot(sc.x - rc.x, sc.y - rc.y)
        max_cdist = 0.003 if is_geographic else 300.0
        if cdist > max_cdist:
            return f"digitized feature {target_code!r} centroid displaced by {cdist:.1f} (> {max_cdist:.1f})"
        sb, rb = sg.bounds, rg.bounds
        sw, sh = sb[2] - sb[0], sb[3] - sb[1]
        rw, rh = rb[2] - rb[0], rb[3] - rb[1]
        if rw > 0 and not (0.40 * rw <= sw <= 2.50 * rw):
            return f"digitized feature {target_code!r} width mismatch: sub={sw:.1f} vs ref={rw:.1f}"
        if rh > 0 and not (0.40 * rh <= sh <= 2.50 * rh):
            return f"digitized feature {target_code!r} height mismatch: sub={sh:.1f} vs ref={rh:.1f}"
        if not (0.35 * rg.area <= sg.area <= 2.80 * rg.area):
            return f"digitized feature {target_code!r} area mismatch: sub={sg.area:.1f} vs ref={rg.area:.1f}"
        r_rect = rg.area / max(1e-9, rw * rh)
        s_rect = sg.area / max(1e-9, sw * sh)
        if r_rect >= 0.75 and s_rect < 0.65:
            return (
                f"digitized feature {target_code!r} shape is not rectangular "
                f"(fill_ratio={s_rect:.2f} < 0.65 vs ref={r_rect:.2f})"
            )
    return None


def _load_committed_digitized_geom(base_dir: Path, target_code: str, tmp_dir: Path):
    """Load the committed `target_code` geometry from `buildings.gpkg` on disk for exact export parity."""
    gpkg_rel = Path("buildings.gpkg")
    dst = tmp_dir / "committed_check"
    dst.mkdir(parents=True, exist_ok=True)
    gp, gerr = _copy_safe_shapefile_set(base_dir, gpkg_rel, dst)
    if gerr or gp is None:
        return None
    info, lerr = C._load_vector_layer(gp, layer_name="buildings", check_format=False)
    if lerr or info is None:
        return None
    for feat in info["features"]:
        cval = next((v for k, v in feat["attrs"].items() if k.lower() == "code"), None)
        if str(cval) == target_code:
            return feat["geom"]
    return None


def _cmd_gpkg_edit(rel_s: str, layer_or_code: str, code_val: str | None = None) -> int:
    """Inspect a vector layer containing one manually digitized feature (`code == code_val`).

    Strictly verifies format, CRS, feature count, exact geometry+attributes on all pre-existing
    features, screen-resolution-aware location/size/rectangularity on the digitized feature,
    and exact serialization parity with the committed `buildings.gpkg` for exported formats.
    """
    rel = _safe_rel(rel_s)
    if code_val is None:
        layer_name: str | None = None
        target_code = layer_or_code
    else:
        layer_name = layer_or_code
        target_code = code_val
    with tempfile.TemporaryDirectory(prefix="show-vece-", dir=str(ROOT_TMP_DIR)) as td:
        sub_d = Path(td) / "sub"
        ref_d = Path(td) / "ref"
        sub_d.mkdir()
        ref_d.mkdir()
        sp, serr = _copy_safe_shapefile_set(SUB_DIR, rel, sub_d)
        rp, rerr = _copy_safe_shapefile_set(REF_DIR, rel, ref_d)
        print(f"=== VECTOR-EDIT {rel} (layer={layer_name or 'default'}, digitized={target_code!r}) ===")
        if serr or sp is None or rerr or rp is None:
            print(f"  SUBMISSION={serr or 'ok'} REFERENCE={rerr or 'ok'}")
            print("RESULT: MISMATCH (missing vector file)")
            return 0
        ref_info, r_lerr = C._load_vector_layer(rp, layer_name=layer_name, check_format=False)
        if r_lerr or ref_info is None:
            print(f"RESULT: MISMATCH (reference invalid: {r_lerr})")
            return 0
        sub_info, s_lerr = C._load_vector_layer(
            sp,
            layer_name=layer_name,
            check_format=True,
            require_prj=bool(ref_info["crs_wkt"].strip()),
        )
        if s_lerr or sub_info is None:
            print(f"RESULT: MISMATCH (submission invalid: {s_lerr})")
            return 0
        print(
            f"  SUBMISSION: driver={sub_info['driver']!r} count={len(sub_info['features'])} "
            f"geom={sub_info['geom_type']!r}"
        )
        print(
            f"  REFERENCE:  driver={ref_info['driver']!r} count={len(ref_info['features'])} "
            f"geom={ref_info['geom_type']!r}"
        )
        crs_ok, crs_msg = C.crs_equivalent(sub_info["crs_wkt"], ref_info["crs_wkt"])
        if not crs_ok:
            print(f"RESULT: MISMATCH ({crs_msg})")
            return 0
        if len(sub_info["features"]) != len(ref_info["features"]):
            print(
                f"RESULT: MISMATCH (feature count {len(sub_info['features'])} vs {len(ref_info['features'])})"
            )
            return 0

        def _split(feats: list[dict]) -> tuple[list[dict], list[dict]]:
            dig, base = [], []
            for f in feats:
                cval = next((v for k, v in f["attrs"].items() if k.lower() == "code"), None)
                if str(cval) == target_code:
                    dig.append(f)
                else:
                    base.append(f)
            return dig, base

        s_dig, s_base = _split(sub_info["features"])
        r_dig, r_base = _split(ref_info["features"])
        if len(s_dig) != 1 or len(r_dig) != 1:
            print(
                f"RESULT: MISMATCH (digitized feature {target_code!r} count sub={len(s_dig)} vs ref={len(r_dig)}, expected 1)"
            )
            return 0
        sf, rf = s_dig[0], r_dig[0]
        sg, rg = sf["geom"], rf["geom"]
        gerr = _check_digitized_geometry(
            sg, rg, is_geographic=bool(ref_info["is_geographic"]), target_code=target_code
        )
        if gerr:
            print(f"RESULT: MISMATCH ({gerr})")
            return 0
        # For exported files (GeoJSON / Shapefile), verify exact serialization parity against committed buildings.gpkg.
        if rel != Path("buildings.gpkg"):
            committed_g = _load_committed_digitized_geom(SUB_DIR, target_code, Path(td))
            if committed_g is not None:
                c_tol = 1e-4 if ref_info["is_geographic"] else 1.0
                g_ok, _, g_msg = C._geom_distance_score(sg, committed_g, coord_tol=c_tol, area_rel_tol=0.01)
                if not g_ok:
                    print(f"RESULT: MISMATCH (exported {target_code!r} differs from committed geometry: {g_msg})")
                    return 0
        sf_l = {k.lower(): v for k, v in sf["attrs"].items()}
        rf_l = {k.lower(): v for k, v in rf["attrs"].items()}
        for k, rv in rf_l.items():
            if not C._value_equal(sf_l.get(k), rv, rel_tol=1e-4, abs_tol=1e-4):
                print(
                    f"RESULT: MISMATCH (digitized feature attr {k!r}: sub={sf_l.get(k)!r} vs ref={rv!r})"
                )
                return 0
        # Verify every pre-existing feature matches reference strictly by geometry and attributes.
        if len(s_base) != len(r_base):
            print(f"RESULT: MISMATCH (base feature count {len(s_base)} vs {len(r_base)})")
            return 0
        coord_tol = 1e-4 if ref_info["is_geographic"] else 1.0
        unmatched = list(range(len(s_base)))
        for rf in r_base:
            rf_l = {k.lower(): v for k, v in rf["attrs"].items()}
            found = None
            for si in unmatched:
                sf = s_base[si]
                g_ok, _, _ = C._geom_distance_score(
                    sf["geom"], rf["geom"], coord_tol=coord_tol, area_rel_tol=0.01
                )
                if not g_ok:
                    continue
                sf_l = {k.lower(): v for k, v in sf["attrs"].items()}
                if all(C._value_equal(sf_l.get(k), v, rel_tol=1e-4, abs_tol=1e-4) for k, v in rf_l.items()):
                    found = si
                    break
            if found is None:
                print("RESULT: MISMATCH (pre-existing feature modified or lost)")
                return 0
            unmatched.remove(found)
        print(
            f"RESULT: MATCH (verified {len(r_base)} exact base features + 1 digitized "
            f"{target_code!r} polygon at bounds={tuple(round(v, 1) for v in sg.bounds)} in {sub_info['driver']})"
        )
    return 0


def _cmd_gpkg(rel_s: str, layer_name: str | None = None) -> int:
    rel = _safe_rel(rel_s)
    with tempfile.TemporaryDirectory(prefix="show-vec-", dir=str(ROOT_TMP_DIR)) as td:
        sub_d = Path(td) / "sub"
        ref_d = Path(td) / "ref"
        sub_d.mkdir()
        ref_d.mkdir()
        sp, serr = _copy_safe_shapefile_set(SUB_DIR, rel, sub_d)
        rp, rerr = _copy_safe_shapefile_set(REF_DIR, rel, ref_d)
        print(f"=== VECTOR {rel} (layer={layer_name or 'default'}) ===")
        for label, p, err in (("SUBMISSION", sp, serr), ("REFERENCE", rp, rerr)):
            if err or p is None:
                print(f"  {label}: ERROR {err}")
                continue
            info, lerr = C._load_vector_layer(p, layer_name=layer_name)
            if lerr or info is None:
                print(f"  {label}: INVALID {lerr}")
                continue
            fields = ", ".join(f"{n}:{t}" for n, t in info["fields"])
            sample_attrs = [f["attrs"] for f in info["features"][:3]]
            print(
                f"  {label}: layer={info['name']!r} geom={info['geom_type']!r} "
                f"count={len(info['features'])} fields=[{fields}]"
            )
            print(f"    sample_attrs={sample_attrs}")
        if sp is None or rp is None:
            print("RESULT: MISMATCH (missing file on one or both sides)")
            return 0
        ok, msg = C.compare_vector(
            sp, rp, layer_name=layer_name, attr_rel_tol=1e-4, attr_abs_tol=1e-4
        )
        print(f"RESULT: {'MATCH' if ok else 'MISMATCH'} ({msg})")
    return 0


def _cmd_raster(rel_s: str) -> int:
    rel = _safe_rel(rel_s)
    with tempfile.TemporaryDirectory(prefix="show-ras-", dir=str(ROOT_TMP_DIR)) as td:
        sub_d = Path(td) / "sub"
        ref_d = Path(td) / "ref"
        sub_d.mkdir()
        ref_d.mkdir()
        sp, serr = _copy_safe_raster_set(SUB_DIR, rel, sub_d)
        rp, rerr = _copy_safe_raster_set(REF_DIR, rel, ref_d)
        print(f"=== RASTER {rel} ===")
        for label, p, err in (("SUBMISSION", sp, serr), ("REFERENCE", rp, rerr)):
            if err or p is None:
                print(f"  {label}: ERROR {err}")
                continue
            info, lerr = C._load_raster(p, check_format=(label == "SUBMISSION"))
            if lerr or info is None:
                print(f"  {label}: INVALID {lerr}")
                continue
            b0 = info["bands"][0]
            mask = info["valid_masks"][0]
            vals = b0[mask]
            stats = (
                f"min={vals.min():.3f} max={vals.max():.3f} mean={vals.mean():.3f} valid={int(vals.size)}"
                if vals.size
                else "all-nodata"
            )
            print(
                f"  {label}: {info['width']}x{info['height']}x{info['count']} "
                f"gt={tuple(round(v, 4) for v in info['gt'])} {stats}"
            )
        if sp is None or rp is None:
            print("RESULT: MISMATCH (missing raster)")
            return 0
        ok, msg = C.compare_raster(
            sp,
            rp,
            mae_tol=1e-4,
            rmse_tol=2e-4,
            rel_mae_tol=1e-5,
            nodata_mismatch_tol=0.0,
            max_abs_tol=5e-4,
            max_rel_tol=1e-4,
        )
        print(f"RESULT: {'MATCH' if ok else 'MISMATCH'} ({msg})")
    return 0


def _cmd_project(rel_s: str) -> int:
    rel = _safe_rel(rel_s)
    with tempfile.TemporaryDirectory(prefix="show-prj-", dir=str(ROOT_TMP_DIR)) as td:
        sub_d = Path(td) / "sub"
        ref_d = Path(td) / "ref"
        sub_d.mkdir()
        ref_d.mkdir()
        sp, serr = _copy_safe_file(SUB_DIR, rel, sub_d)
        rp, rerr = _copy_safe_file(REF_DIR, rel, ref_d)
        print(f"=== PROJECT {rel} ===")
        for label, p, err, ws in (
            ("SUBMISSION", sp, serr, SUB_DIR),
            ("REFERENCE", rp, rerr, REF_DIR),
        ):
            if err or p is None:
                print(f"  {label}: ERROR {err}")
                continue
            root, perr = C._read_qgs_xml(p)
            if perr or root is None:
                print(f"  {label}: INVALID {perr}")
                continue
            info = C._extract_project_info(root, workspace_root=ws)
            auth = root.findtext("./projectCrs/spatialrefsys/authid") or ""
            layers = []
            for m in info["ordered_layers"]:
                st = m["style"]
                extra = []
                if st.get("width_unit_kind"):
                    extra.append(
                        f"w={st.get('width_mm', st.get('width_raw'))}/{st.get('width_unit_raw', '')}"
                    )
                if st.get("ramp_type"):
                    extra.append(
                        f"ramp={st['ramp_type']}[{st.get('class_min')}..{st.get('class_max')}]"
                    )
                if st.get("labels_enabled"):
                    extra.append(f"lab={st.get('label_field', '')}({st.get('label_font_pt', '?')}pt)")
                suffix = (":" + ":".join(extra)) if extra else ""
                layers.append(
                    f"{m['name']}({m['type']}:{m['renderer']}:src={m['datasource_file']}:vis={m['visible']}{suffix})"
                )
            layouts = [
                f"{ln}(maps={lm['maps']},legends={lm['legends']},scalebars={lm['scalebars']},labels={lm['labels']})"
                for ln, lm in info["layouts"].items()
            ]
            print(
                f"  {label}: crs={auth!r} raw_layers={len(info['maplayers_raw'])} "
                f"detached={info['detached_tree']} unbound={info['unbound_maplayers']} "
                f"draw_order={layers} layouts={layouts}"
            )
        if sp is None or rp is None:
            print("RESULT: MISMATCH (missing project)")
            return 0
        ok, msg = C.compare_project(
            sp,
            rp,
            sub_workspace=SUB_DIR,
            ref_workspace=REF_DIR,
            check_sources_exist=True,
        )
        print(f"RESULT: {'MATCH' if ok else 'MISMATCH'} ({msg})")
    return 0


def _cmd_png(rel_s: str) -> int:
    rel = _safe_rel(rel_s)
    with tempfile.TemporaryDirectory(prefix="show-png-", dir=str(ROOT_TMP_DIR)) as td:
        sub_d = Path(td) / "sub"
        ref_d = Path(td) / "ref"
        sub_d.mkdir()
        ref_d.mkdir()
        sp, serr = _copy_safe_file(SUB_DIR, rel, sub_d)
        rp, rerr = _copy_safe_file(REF_DIR, rel, ref_d)
        print(f"=== PNG {rel} ===")
        if serr or sp is None or rerr or rp is None:
            print(f"  SUBMISSION={serr or 'ok'} REFERENCE={rerr or 'ok'}")
            print("RESULT: MISMATCH (missing PNG)")
            return 0
        ok, msg = C.compare_png(sp, rp, check_header_band=True)
        print(f"RESULT: {'MATCH' if ok else 'MISMATCH'} ({msg})")
    return 0


def _cmd_pdf(rel_s: str, text_tok: str | None = None) -> int:
    rel = _safe_rel(rel_s)
    with tempfile.TemporaryDirectory(prefix="show-pdf-", dir=str(ROOT_TMP_DIR)) as td:
        sub_d = Path(td) / "sub"
        ref_d = Path(td) / "ref"
        sub_d.mkdir()
        ref_d.mkdir()
        sp, serr = _copy_safe_file(SUB_DIR, rel, sub_d)
        rp, rerr = _copy_safe_file(REF_DIR, rel, ref_d)
        print(f"=== PDF {rel} ===")
        if serr or sp is None or rerr or rp is None:
            print(f"  SUBMISSION={serr or 'ok'} REFERENCE={rerr or 'ok'}")
            print("RESULT: MISMATCH (missing PDF)")
            return 0
        req = (text_tok,) if text_tok else ()
        ok, msg = C.compare_pdf(sp, rp, required_text=req, check_header_band=True)
        print(f"RESULT: {'MATCH' if ok else 'MISMATCH'} ({msg})")
    return 0


def _resolve_hx_uid_gid() -> tuple[int, int]:
    """Return dedicated worker (uid, gid) isolated from the live GUI on SUB_UID."""
    if os.geteuid() != 0:
        return os.getuid(), os.getgid()
    try:
        pw = pwd.getpwuid(HX_UID)
        return pw.pw_uid, pw.pw_gid
    except KeyError:
        return HX_UID, HX_GID


def _cmd_headless_export(project_rel: str, layout_name: str, out_name: str) -> int:
    """Cross-surface persistence check: export a GUI-saved `.qgs`/`.qgz` layout via `qgis_process`."""
    rel = _safe_rel(project_rel)
    out_rel = _safe_rel(out_name)
    print(f"=== HEADLESS-EXPORT project={rel} layout={layout_name!r} out={out_rel} ===")
    HX_WORK_DIR.mkdir(parents=True, exist_ok=True, mode=0o711)
    os.chmod(HX_WORK_DIR, 0o711)
    hx_uid, hx_gid = _resolve_hx_uid_gid()
    is_root = os.geteuid() == 0

    with tempfile.TemporaryDirectory(prefix="show-hx-", dir=str(HX_WORK_DIR)) as td:
        td_p = Path(td)
        os.chmod(td_p, 0o711)
        sub_work = td_p / "sub_work"
        sub_home = td_p / "sub_home"
        sub_tmp = td_p / "sub_tmp"
        ref_work = td_p / "ref_work"
        ref_home = td_p / "ref_home"
        sub_work.mkdir(mode=0o700)
        sub_home.mkdir(mode=0o700)
        sub_tmp.mkdir(mode=0o700)
        ref_work.mkdir(mode=0o700)
        ref_home.mkdir(mode=0o700)

        # Snapshot both workspaces safely (with WAL checkpointing) so live GUIs on SUB_UID are untouched.
        _snapshot_tree_safe(SUB_DIR, sub_work)
        _snapshot_tree_safe(REF_DIR, ref_work)

        sub_proj = sub_work / rel
        ref_proj = ref_work / rel
        if not sub_proj.is_file() or not ref_proj.is_file():
            print(
                f"RESULT: MISMATCH (missing saved project: sub={sub_proj.is_file()} ref={ref_proj.is_file()})"
            )
            return 0

        # Verify saved project XML (including MapTitle labelText, CRS, and datasources) before PDF export.
        pok, pmsg = C.compare_project(
            sub_proj,
            ref_proj,
            sub_workspace=sub_work,
            ref_workspace=ref_work,
            check_sources_exist=True,
        )
        print(f"  PROJECT CHECK: {'OK' if pok else 'MISMATCH'} ({pmsg})")
        if not pok:
            print(f"RESULT: MISMATCH (saved project mismatch: {pmsg})")
            return 0

        sub_out = sub_work / out_rel
        ref_out = ref_work / out_rel
        sub_out.parent.mkdir(parents=True, exist_ok=True)
        ref_out.parent.mkdir(parents=True, exist_ok=True)
        sub_out.unlink(missing_ok=True)
        ref_out.unlink(missing_ok=True)

        if is_root:
            chown_tree(sub_work, hx_uid, hx_gid)
            os.chown(sub_home, hx_uid, hx_gid)
            os.chown(sub_tmp, hx_uid, hx_gid)

        # 1. Run submission's qgis_process offline as dedicated worker UID (never colliding with SUB_UID GUI).
        try:
            sub_res = run_isolated_command(
                [
                    str(SUB_PROCESS_BIN),
                    "run",
                    "native:printlayouttopdf",
                    f"--PROJECT_PATH={sub_proj}",
                    "--",
                    f"LAYOUT={layout_name}",
                    f"OUTPUT={sub_out}",
                ],
                cwd=sub_work,
                env={
                    "PATH": "/usr/bin:/bin",
                    "HOME": str(sub_home),
                    "TMPDIR": str(sub_tmp),
                    "XDG_CONFIG_HOME": str(sub_home / ".config"),
                    "XDG_CACHE_HOME": str(sub_home / ".cache"),
                    "XDG_DATA_HOME": str(sub_home / ".local" / "share"),
                    "XDG_RUNTIME_DIR": str(sub_tmp),
                    "LC_ALL": "C.UTF-8",
                    "LANG": "C.UTF-8",
                    "QT_QPA_PLATFORM": "offscreen",
                },
                uid=hx_uid,
                gid=hx_gid,
                timeout_sec=HX_TIMEOUT_SEC,
                per_run_rss_bytes=4 << 30,
                aggregate_rss_bytes=8 << 30,
                apply_nonet=is_root,
            )
        finally:
            if is_root:
                kill_user(hx_uid)
                clean_user_temp(hx_uid)

        # 2. Run reference's qgis_process on the reference snapshot.
        ref_proc = subprocess.run(
            [
                str(REF_PROCESS_BIN),
                "run",
                "native:printlayouttopdf",
                f"--PROJECT_PATH={ref_proj}",
                "--",
                f"LAYOUT={layout_name}",
                f"OUTPUT={ref_out}",
            ],
            cwd=str(ref_work),
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": str(ref_home),
                "TMPDIR": str(ref_home),
                "XDG_RUNTIME_DIR": str(ref_home),
                "LC_ALL": "C.UTF-8",
                "LANG": "C.UTF-8",
                "QT_QPA_PLATFORM": "offscreen",
            },
            capture_output=True,
            timeout=int(HX_TIMEOUT_SEC),
            check=False,
        )
        print(
            f"  SUBMISSION qgis_process exit={sub_res.exit_code} failure={sub_res.failure_reason}"
        )
        print(f"  REFERENCE  qgis_process exit={ref_proc.returncode}")
        if sub_res.failure_reason or sub_res.exit_code != 0 or ref_proc.returncode != 0:
            print("RESULT: MISMATCH (headless printlayouttopdf execution failed)")
            return 0

        sub_copy_dir = td_p / "sub_pdf"
        ref_copy_dir = td_p / "ref_pdf"
        sub_copy_dir.mkdir(mode=0o700)
        ref_copy_dir.mkdir(mode=0o700)
        sp, serr = _copy_safe_file(sub_work, out_rel, sub_copy_dir)
        rp, rerr = _copy_safe_file(ref_work, out_rel, ref_copy_dir)
        if serr or sp is None or rerr or rp is None:
            print(f"RESULT: MISMATCH (missing exported PDF: sub={serr} ref={rerr})")
            return 0
        ok, msg = C.compare_pdf(sp, rp, check_header_band=True)
        print(f"RESULT: {'MATCH' if ok else 'MISMATCH'} ({msg})")
    return 0


def _cmd_headless_query(project_rel: str, layer_name: str, code_val: str) -> int:
    """Cross-surface check: query a GUI-edited layer by name inside a saved `.qgs`/`.qgz` via CLI."""
    rel = _safe_rel(project_rel)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", code_val):
        print(f"RESULT: MISMATCH (unsafe code value: {code_val!r})")
        return 0
    print(f"=== HEADLESS-QUERY project={rel} layer={layer_name!r} code={code_val!r} ===")
    HX_WORK_DIR.mkdir(parents=True, exist_ok=True, mode=0o711)
    os.chmod(HX_WORK_DIR, 0o711)
    hx_uid, hx_gid = _resolve_hx_uid_gid()
    is_root = os.geteuid() == 0

    with tempfile.TemporaryDirectory(prefix="show-hq-", dir=str(HX_WORK_DIR)) as td:
        td_p = Path(td)
        os.chmod(td_p, 0o711)
        sub_work = td_p / "sub_work"
        sub_home = td_p / "sub_home"
        sub_tmp = td_p / "sub_tmp"
        ref_work = td_p / "ref_work"
        ref_home = td_p / "ref_home"
        for d in (sub_work, sub_home, sub_tmp, ref_work, ref_home):
            d.mkdir(mode=0o700)

        _snapshot_tree_safe(SUB_DIR, sub_work)
        _snapshot_tree_safe(REF_DIR, ref_work)

        sub_proj = sub_work / rel
        ref_proj = ref_work / rel
        if not sub_proj.is_file() or not ref_proj.is_file():
            print(
                f"RESULT: MISMATCH (missing saved project: sub={sub_proj.is_file()} ref={ref_proj.is_file()})"
            )
            return 0

        out_rel = Path("headless_query_out.gpkg")
        sub_out = sub_work / out_rel
        ref_out = ref_work / out_rel
        sub_out.unlink(missing_ok=True)
        ref_out.unlink(missing_ok=True)
        if is_root:
            chown_tree(sub_work, hx_uid, hx_gid)
            os.chown(sub_home, hx_uid, hx_gid)
            os.chown(sub_tmp, hx_uid, hx_gid)

        expr = f"\"code\" = '{code_val}'"
        try:
            sub_res = run_isolated_command(
                [
                    str(SUB_PROCESS_BIN),
                    "run",
                    "native:extractbyexpression",
                    f"--PROJECT_PATH={sub_proj}",
                    "--",
                    f"INPUT={layer_name}",
                    f"EXPRESSION={expr}",
                    f"OUTPUT={sub_out}",
                ],
                cwd=sub_work,
                env={
                    "PATH": "/usr/bin:/bin",
                    "HOME": str(sub_home),
                    "TMPDIR": str(sub_tmp),
                    "XDG_RUNTIME_DIR": str(sub_tmp),
                    "LC_ALL": "C.UTF-8",
                    "LANG": "C.UTF-8",
                    "QT_QPA_PLATFORM": "offscreen",
                },
                uid=hx_uid,
                gid=hx_gid,
                timeout_sec=120.0,
                per_run_rss_bytes=4 << 30,
                aggregate_rss_bytes=8 << 30,
                apply_nonet=is_root,
            )
        finally:
            if is_root:
                kill_user(hx_uid)
                clean_user_temp(hx_uid)

        ref_proc = subprocess.run(
            [
                str(REF_PROCESS_BIN),
                "run",
                "native:extractbyexpression",
                f"--PROJECT_PATH={ref_proj}",
                "--",
                f"INPUT={layer_name}",
                f"EXPRESSION={expr}",
                f"OUTPUT={ref_out}",
            ],
            cwd=str(ref_work),
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": str(ref_home),
                "TMPDIR": str(ref_home),
                "XDG_RUNTIME_DIR": str(ref_home),
                "LC_ALL": "C.UTF-8",
                "LANG": "C.UTF-8",
                "QT_QPA_PLATFORM": "offscreen",
            },
            capture_output=True,
            timeout=120,
            check=False,
        )
        print(
            f"  SUBMISSION qgis_process exit={sub_res.exit_code} failure={sub_res.failure_reason}"
        )
        print(f"  REFERENCE  qgis_process exit={ref_proc.returncode}")
        if sub_res.failure_reason or sub_res.exit_code != 0 or ref_proc.returncode != 0:
            print("RESULT: MISMATCH (headless named-layer query failed)")
            return 0

        sub_c = td_p / "sub_vec"
        ref_c = td_p / "ref_vec"
        sub_c.mkdir(mode=0o700)
        ref_c.mkdir(mode=0o700)
        sp, serr = _copy_safe_shapefile_set(sub_work, out_rel, sub_c)
        rp, rerr = _copy_safe_shapefile_set(ref_work, out_rel, ref_c)
        if serr or sp is None or rerr or rp is None:
            print(f"RESULT: MISMATCH (missing query output: sub={serr} ref={rerr})")
            return 0
        # Verify format, CRS, feature count >= 1, valid non-empty geometry, and exact attributes
        # (tolerating minor manual-digitizing vertex offsets for GUI-created features).
        ref_info, r_lerr = C._load_vector_layer(rp, check_format=False)
        sub_info, s_lerr = C._load_vector_layer(sp, check_format=True)
        if r_lerr or ref_info is None or s_lerr or sub_info is None:
            print(f"RESULT: MISMATCH (invalid query vector: sub={s_lerr} ref={r_lerr})")
            return 0
        crs_ok, crs_msg = C.crs_equivalent(sub_info["crs_wkt"], ref_info["crs_wkt"])
        if not crs_ok:
            print(f"RESULT: MISMATCH ({crs_msg})")
            return 0
        if len(sub_info["features"]) != len(ref_info["features"]) or len(ref_info["features"]) != 1:
            print(
                f"RESULT: MISMATCH (query count sub={len(sub_info['features'])} vs ref={len(ref_info['features'])}, expected 1)"
            )
            return 0
        sf, rf = sub_info["features"][0], ref_info["features"][0]
        sg, rg = sf["geom"], rf["geom"]
        gerr = _check_digitized_geometry(
            sg, rg, is_geographic=bool(ref_info["is_geographic"]), target_code=code_val
        )
        if gerr:
            print(f"RESULT: MISMATCH ({gerr})")
            return 0
        committed_g = _load_committed_digitized_geom(SUB_DIR, code_val, td_p)
        if committed_g is not None:
            c_tol = 1e-4 if ref_info["is_geographic"] else 1.0
            g_ok, _, g_msg = C._geom_distance_score(sg, committed_g, coord_tol=c_tol, area_rel_tol=0.01)
            if not g_ok:
                print(f"RESULT: MISMATCH (queried {code_val!r} differs from committed geometry: {g_msg})")
                return 0
        sf_l = {k.lower(): v for k, v in sf["attrs"].items()}
        rf_l = {k.lower(): v for k, v in rf["attrs"].items()}
        for k, rv in rf_l.items():
            if not C._value_equal(sf_l.get(k), rv, rel_tol=1e-4, abs_tol=1e-4):
                print(f"RESULT: MISMATCH (attr {k!r}: sub={sf_l.get(k)!r} vs ref={rv!r})")
                return 0
        print(
            f"RESULT: MATCH (headless query returned 1 valid {sg.geom_type} matching CRS, "
            f"committed geometry bounds={tuple(round(v, 1) for v in sg.bounds)}, and attributes)"
        )
    return 0


def _cmd_clip(lines: int = 40) -> int:
    env = {"PATH": "/usr/bin:/bin", "XAUTHORITY": ROOT_XAUTH}
    texts: dict[str, str | None] = {}
    for label, disp in (("SUBMISSION", ":2"), ("REFERENCE", ":3")):
        p = subprocess.run(
            ["xclip", "-o", "-selection", "clipboard"],
            env={**env, "DISPLAY": disp},
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if p.returncode != 0:
            texts[label] = None
            print(f"=== {label} CLIPBOARD: UNAVAILABLE ===")
        else:
            texts[label] = p.stdout
            preview = "\n".join(p.stdout.splitlines()[:lines])
            print(f"=== {label} CLIPBOARD ({len(p.stdout)} chars) ===\n{preview}")
    if texts["SUBMISSION"] is None or texts["REFERENCE"] is None:
        print("RESULT: UNAVAILABLE")
    elif not texts["SUBMISSION"].strip() and not texts["REFERENCE"].strip():
        print("RESULT: EMPTY")
    else:
        same = texts["SUBMISSION"].strip() == texts["REFERENCE"].strip()
        print(f"RESULT: {'MATCH' if same else 'MISMATCH'}")
    return 0


def _cmd_conf(pattern: str = "") -> int:
    candidates = (
        Path(".local/share/QGIS/QGIS3/profiles/default/QGIS/QGIS3.ini"),
        Path(".config/QGIS/QGIS3.ini"),
    )
    for label, home in (("SUBMISSION", SUB_HOME), ("REFERENCE", REF_HOME)):
        print(f"=== {label} QGIS3.ini ===")
        with tempfile.TemporaryDirectory(prefix="show-ini-", dir=str(ROOT_TMP_DIR)) as td:
            p = None
            err = None
            for ini_rel in candidates:
                p, err = _copy_safe_file(home, ini_rel, Path(td))
                if err is None and p is not None:
                    break
            if err or p is None:
                print(f"  ({err})")
                continue
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            if pattern:
                rx = re.compile(re.escape(pattern), re.IGNORECASE)
                matched = [ln for ln in lines if rx.search(ln)]
                for ln in matched[:60]:
                    print(f"  {ln}")
            else:
                print(f"  ({len(lines)} lines)")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(
            "usage: show titles|procs|ls|gpkg|raster|project|png|pdf|headless-export|headless-query|clip|conf ...",
            file=sys.stderr,
        )
        return 2
    cmd = args[0]
    try:
        if cmd == "titles":
            return _cmd_titles()
        if cmd == "procs":
            return _cmd_procs()
        if cmd == "ls":
            return _cmd_ls(args[1] if len(args) > 1 else ".")
        if cmd == "gpkg" and len(args) >= 2:
            return _cmd_gpkg(args[1], args[2] if len(args) > 2 else None)
        if cmd == "gpkg-edit" and len(args) >= 3:
            return _cmd_gpkg_edit(args[1], args[2], args[3] if len(args) > 3 else None)
        if cmd == "raster" and len(args) >= 2:
            return _cmd_raster(args[1])
        if cmd == "project" and len(args) >= 2:
            return _cmd_project(args[1])
        if cmd == "png" and len(args) >= 2:
            return _cmd_png(args[1])
        if cmd == "pdf" and len(args) >= 2:
            return _cmd_pdf(args[1], args[2] if len(args) > 2 else None)
        if cmd == "headless-export" and len(args) >= 4:
            return _cmd_headless_export(args[1], args[2], args[3])
        if cmd == "headless-query" and len(args) >= 4:
            return _cmd_headless_query(args[1], args[2], args[3])
        if cmd == "clip":
            return _cmd_clip(int(args[1]) if len(args) > 1 else 40)
        if cmd == "conf":
            return _cmd_conf(args[1] if len(args) > 1 else "")
    except Exception as exc:
        print(f"show error: {exc}", file=sys.stderr)
        return 1
    print(f"unknown or incomplete show command: {args!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
