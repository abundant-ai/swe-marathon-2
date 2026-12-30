#!/usr/bin/env python3
"""Live-gold differential grader for blender-rebuild.

Runs every case with:
  1. Gold A (root, setarch -R when sandbox allows personality(2), --threads 1)
  2. Gold B (root, ASLR on, --threads 1) to filter unstable outputs live
  3. Submission (unprivileged uid 10001, --netns when enabled, setarch -R when enabled)

Outputs per-case results to OUT/results.jsonl and family aggregate to OUT/summary.json.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import queue
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import GoldComparisonError, same_file

WORK = Path("/work")
HOMES = Path("/tmp/case-homes")
GOLD_TIMEOUT = 300
CRASH_RCS = {124, 134, 137, 139, -9, -6, -11}
MAX_UNSTABLE = 0.03
MAX_DROPPED = 0.05
MIN_CASES_PER_FAMILY = 3
EXPECTED_FAMILIES = frozenset(
    {
        "anim_rig",
        "blend_io",
        "bmesh_edit",
        "cli",
        "comp_vse",
        "curves_gp",
        "geo_nodes",
        "gui_scripted",
        "io_3d",
        "io_media",
        "modifiers_def",
        "modifiers_gen",
        "mutate",
        "physics",
        "pyapi",
        "render_cycles",
        "render_gl",
        "shader_nodes",
        "upstream",
        "upstream_comp",
        "upstream_gn",
        "upstream_render",
        "upstream_vse",
    }
)
CAND_FSIZE = 2 * 2**30
NETNS = ["unshare", "--user", "--map-current-user", "--net", "--"]
DISPLAY_BASE = 110


class GradingError(Exception):
    pass


def probe_setarch(uid: int | None = None, prefix: list[str] | None = None) -> list[str]:
    cmd = ["setarch", platform.machine(), "-R"]
    who = {"user": uid, "group": uid, "extra_groups": []} if uid is not None else {}
    try:
        r = subprocess.run([*(prefix or []), *cmd, "true"], check=False, capture_output=True, timeout=10, **who)
        return cmd if r.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        return []


def probe_netns_wrap(uid: int) -> list[str]:
    """Select the strongest supported user+net(+pid) unshare wrapper for isolated candidate cases."""
    who = {"user": uid, "group": uid, "extra_groups": []} if os.geteuid() == 0 else {}
    for candidate in (
        ["unshare", "--user", "--map-current-user", "--net", "--pid", "--fork", "--mount-proc", "--"],
        ["unshare", "--user", "--map-current-user", "--net", "--pid", "--fork", "--"],
        NETNS,
    ):
        try:
            r = subprocess.run([*candidate, "true"], check=False, capture_output=True, timeout=10, **who)
            if r.returncode == 0:
                return candidate
        except (OSError, subprocess.SubprocessError):
            continue
    return NETNS


def list_cases(root: Path) -> list[Path]:
    return sorted(
        p
        for fam in sorted(root.iterdir())
        if fam.is_dir()
        for p in sorted(fam.iterdir())
        if (p / "cmd").is_file()
    )


def case_id(c: Path) -> str:
    return f"{c.parent.name}__{c.name}"


def start_displays(n: int) -> list[subprocess.Popen]:
    subprocess.run(["pkill", "-x", "Xvfb"], check=False)
    time.sleep(0.5)
    procs: list[subprocess.Popen] = []
    for i in range(n):
        d = DISPLAY_BASE + i
        Path(f"/tmp/.X{d}-lock").unlink(missing_ok=True)
        procs.append(
            subprocess.Popen(
                ["Xvfb", f":{d}", "-screen", "0", "1280x800x24", "-nolisten", "tcp", "-ac"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
    deadline = time.monotonic() + 60
    for i, p in enumerate(procs):
        d = DISPLAY_BASE + i
        while True:
            if p.poll() is not None:
                stop_displays(procs)
                raise GradingError(f"Xvfb :{d} exited with {p.returncode}")
            if (
                Path(f"/tmp/.X11-unix/X{d}").exists()
                and subprocess.run(
                    ["xdpyinfo", "-display", f":{d}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                    check=False,
                ).returncode
                == 0
            ):
                break
            if time.monotonic() > deadline:
                stop_displays(procs)
                raise GradingError(f"Xvfb :{d} did not respond within 60 s")
            time.sleep(0.25)
    return procs


def stop_displays(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        p.kill()
    for p in procs:
        p.wait()


def chown_tree(root: Path, uid: int) -> None:
    for _, dirs, files, dfd in os.fwalk(root, topdown=False, follow_symlinks=False):
        for name in dirs + files:
            os.chown(name, uid, uid, dir_fd=dfd, follow_symlinks=False)
    os.chown(root, uid, uid, follow_symlinks=False)


def collect_outputs(work_dir: Path, dst_files: Path, marker_mtime: float) -> None:
    """Safely copy regular output files created after marker via dir_fd without following symlinks."""
    dst_files.mkdir(parents=True, exist_ok=True)
    for dp, dirnames, fns, dfd in os.fwalk(work_dir, follow_symlinks=False):
        dirnames[:] = [d for d in dirnames if d not in {"_src", "_testdata"}]
        for fn in sorted(fns):
            if fn.endswith((".gcda", ".blend1")):
                continue
            try:
                fd = os.open(fn, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            except OSError:
                continue
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_mtime < marker_mtime or st.st_size > CAND_FSIZE:
                    continue
                rel = (Path(dp) / fn).relative_to(work_dir)
                out_p = dst_files / rel
                out_p.parent.mkdir(parents=True, exist_ok=True)
                with os.fdopen(fd, "rb") as src, out_p.open("wb") as dst:
                    fd = -1
                    shutil.copyfileobj(src, dst)
            except OSError:
                pass
            finally:
                if fd >= 0:
                    os.close(fd)


def _stage_readonly(wdir: Path, cmd_text: str, src_dir: Path, testdata_dir: Path) -> tuple[Path, Path]:
    """Copy only the upstream inputs referenced by cmd_text into root-owned read-only subdirs of wdir."""
    staged_src = src_dir
    staged_td = testdata_dir
    if "$SRC" in cmd_text and (src_dir / "tests/python").is_dir():
        dst = wdir / "_src/tests/python"
        shutil.copytree(src_dir / "tests/python", dst, symlinks=False)
        subprocess.run(["chmod", "-R", "a+rX,go-w", str(wdir / "_src")], check=True)
        staged_src = wdir / "_src"
    if "$TESTDATA" in cmd_text:
        refs = sorted(set(re.findall(r"\$TESTDATA/([^\s\"']+)", cmd_text)))
        if refs:
            td_root = wdir / "_testdata"
            td_root.mkdir(parents=True, exist_ok=True)
            copied: set[Path] = set()
            for rel in refs:
                p = testdata_dir / rel
                src_sub = p if p.is_dir() else p.parent
                if not src_sub.is_dir():
                    continue
                sub_rel = src_sub.relative_to(testdata_dir)
                if sub_rel not in copied:
                    shutil.copytree(src_sub, td_root / sub_rel, symlinks=False, dirs_exist_ok=True)
                    copied.add(sub_rel)
                if sub_rel.parts:
                    top = sub_rel.parts[0]
                    top_dir = testdata_dir / top
                    for shared_name in ("images", "textures", "lib", "media", "footage", "fonts"):
                        shared_dir = top_dir / shared_name
                        shared_rel = Path(top) / shared_name
                        if shared_dir.is_dir() and shared_rel not in copied:
                            shutil.copytree(shared_dir, td_root / shared_rel, symlinks=False, dirs_exist_ok=True)
                            copied.add(shared_rel)
                    root_marker = Path(top) / "__root_assets__"
                    if top_dir.is_dir() and root_marker not in copied:
                        (td_root / top).mkdir(parents=True, exist_ok=True)
                        for item in top_dir.iterdir():
                            if item.is_file() and item.suffix.lower() != ".blend":
                                shutil.copy2(item, td_root / top / item.name)
                        copied.add(root_marker)
            subprocess.run(["chmod", "-R", "a+rX,go-w", str(td_root)], check=True)
            staged_td = td_root
    return staged_src, staged_td


def run_one(
    case_dir: Path,
    out_dir: Path,
    blender_bin: Path,
    *,
    src_dir: Path,
    testdata_dir: Path,
    uid: int | None,
    timeout_s: float,
    wrap: list[str],
    disp_pool: queue.Queue[int],
) -> tuple[int, float]:
    cid = case_id(case_dir)
    dst = out_dir / cid
    dst.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_hex(8)
    case_in = WORK / f"{cid}.{tok}.in"
    wdir = WORK / f"{cid}.{tok}.out"
    hdir = HOMES / f"{cid}.{tok}"
    shutil.rmtree(case_in, ignore_errors=True)
    shutil.rmtree(wdir, ignore_errors=True)
    shutil.rmtree(hdir, ignore_errors=True)

    kind = (case_dir / "kind").read_text(encoding="utf-8").strip()
    cmd_text = (case_dir / "cmd").read_text(encoding="utf-8").strip()

    # Stage case scripts and fixtures in a root-owned read-only directory ($CASE_IN) separate from
    # the candidate's writable output workdir (wdir), so submission processes cannot alter them.
    shutil.copytree(case_dir, case_in, symlinks=False)
    (case_in / "kind").unlink()
    (case_in / "cmd").unlink()
    wdir.mkdir(parents=True, exist_ok=True)
    hdir.mkdir(parents=True, exist_ok=True)

    if uid is not None:
        subprocess.run(["chmod", "-R", "a+rX,go-w", str(case_in)], check=True)
        os.chmod(wdir, 0o700)
        os.chmod(hdir, 0o700)
        chown_tree(wdir, uid)
        chown_tree(hdir, uid)
        eff_src, eff_td = _stage_readonly(case_in, cmd_text, src_dir, testdata_dir)
    else:
        eff_src, eff_td = src_dir, testdata_dir

    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(hdir),
        "TMPDIR": str(hdir),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "OMP_NUM_THREADS": "1",
        "LP_NUM_THREADS": "1",
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "BLENDER": str(blender_bin),
        "CASE_IN": str(case_in),
        "SRC": str(eff_src),
        "TESTDATA": str(eff_td),
    }

    disp: int | None = None
    if kind in {"gl", "gui"}:
        disp = disp_pool.get()
        env["DISPLAY"] = f":{disp}"

    marker_mtime = time.time() - 0.5
    t0 = time.monotonic()
    try:
        argv = [*wrap, "bash", "-c", cmd_text]
        who = {"user": uid, "group": uid, "extra_groups": []} if uid is not None else {}
        with (dst / "log").open("wb") as lf:
            try:
                proc = subprocess.run(
                    argv,
                    check=False,
                    cwd=wdir,
                    env=env,
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    timeout=timeout_s,
                    **who,
                )
                rc = proc.returncode
            except subprocess.TimeoutExpired:
                rc = 124
    finally:
        if disp is not None:
            disp_pool.put(disp)

    elapsed = time.monotonic() - t0
    (dst / "rc").write_text(f"{rc}\n", encoding="utf-8")
    (dst / "time").write_text(f"{elapsed:.3f}\n", encoding="utf-8")
    collect_outputs(wdir, dst / "files", marker_mtime)
    shutil.rmtree(case_in, ignore_errors=True)
    shutil.rmtree(wdir, ignore_errors=True)
    shutil.rmtree(hdir, ignore_errors=True)
    return rc, elapsed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", type=Path)
    ap.add_argument("src", type=Path)
    ap.add_argument("testdata", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--cand", type=Path, required=True)
    ap.add_argument("--gold", type=Path, required=True)
    ap.add_argument("--uid", type=int, default=10001)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--excluded", type=Path, required=True)
    ap.add_argument("--netns", action="store_true")
    args = ap.parse_args()

    excluded = json.loads(args.excluded.read_text(encoding="utf-8")) if args.excluded.is_file() else {}
    excl_cases = set(excluded.get("cases", []))
    excl_files = excluded.get("files", {})

    all_cases = [c for c in list_cases(args.cases) if case_id(c) not in excl_cases]
    if not all_cases:
        raise GradingError("no gradable cases found")
    fam_counts: dict[str, int] = defaultdict(int)
    for c in all_cases:
        fam_counts[c.parent.name] += 1
    missing_fams = sorted(EXPECTED_FAMILIES - set(fam_counts))
    if missing_fams:
        raise GradingError(f"missing expected case families: {missing_fams}")
    thin_fams = sorted(f for f in EXPECTED_FAMILIES if fam_counts[f] < MIN_CASES_PER_FAMILY)
    if thin_fams:
        raise GradingError(f"case families below minimum ({MIN_CASES_PER_FAMILY}): {thin_fams}")

    setarch_cmd = probe_setarch()
    print(f"grade.py: {len(all_cases)} cases, jobs={args.jobs}, setarch={bool(setarch_cmd)}, netns={args.netns}", flush=True)

    WORK.mkdir(parents=True, exist_ok=True)
    HOMES.mkdir(parents=True, exist_ok=True)
    os.chmod(WORK, 0o711)
    os.chmod(HOMES, 0o711)
    args.out.mkdir(parents=True, exist_ok=True)

    displays = start_displays(args.jobs)
    disp_pool: queue.Queue[int] = queue.Queue()
    for i in range(args.jobs):
        disp_pool.put(DISPLAY_BASE + i)

    gold_bin = args.gold / "blender"
    cand_bin = args.cand / "bin/blender"
    if not gold_bin.is_file():
        stop_displays(displays)
        raise GradingError(f"gold binary missing: {gold_bin}")

    try:
        # Phase 1: Gold A (setarch -R)
        out_a, out_b, out_s = args.out / "gold_A", args.out / "gold_B", args.out / "sub"
        gold_times: dict[str, float] = {}
        gold_a_rc: dict[str, int] = {}

        def _run_a(c: Path) -> tuple[str, int, float]:
            rc, dt = run_one(c, out_a, gold_bin, src_dir=args.src, testdata_dir=args.testdata, uid=None, timeout_s=GOLD_TIMEOUT, wrap=setarch_cmd, disp_pool=disp_pool)
            return case_id(c), rc, dt

        with ThreadPoolExecutor(max_workers=args.jobs) as ex:
            for cid, rc, dt in ex.map(_run_a, all_cases):
                gold_a_rc[cid] = rc
                gold_times[cid] = dt

        live_cases = [c for c in all_cases if gold_a_rc[case_id(c)] not in CRASH_RCS]

        # Phase 2: Gold B (ASLR enabled)
        gold_b_rc: dict[str, int] = {}

        def _run_b(c: Path) -> tuple[str, int]:
            rc, _ = run_one(c, out_b, gold_bin, src_dir=args.src, testdata_dir=args.testdata, uid=None, timeout_s=GOLD_TIMEOUT, wrap=[], disp_pool=disp_pool)
            return case_id(c), rc

        with ThreadPoolExecutor(max_workers=args.jobs) as ex:
            for cid, rc in ex.map(_run_b, live_cases):
                gold_b_rc[cid] = rc

        stable_cases = [c for c in live_cases if gold_b_rc[case_id(c)] == gold_a_rc[case_id(c)]]

        # Phase 3: Submission (uid 10001, prlimit + NETNS/PIDNS + setarch -R when allowed)
        ns_wrap = probe_netns_wrap(args.uid) if args.netns else []
        sub_prefix = ["/usr/bin/prlimit", f"--fsize={CAND_FSIZE}", "--core=0", "--"] + ns_wrap
        sub_setarch = probe_setarch(uid=args.uid, prefix=sub_prefix)
        sub_wrap = sub_prefix + sub_setarch
        sub_rc: dict[str, int] = {}

        def _run_s(c: Path) -> tuple[str, int]:
            cid = case_id(c)
            tmo = min(1800.0, max(60.0, 20.0 * gold_times.get(cid, 5.0)))
            rc, _ = run_one(c, out_s, cand_bin, src_dir=args.src, testdata_dir=args.testdata, uid=args.uid, timeout_s=tmo, wrap=sub_wrap, disp_pool=disp_pool)
            return cid, rc

        with ThreadPoolExecutor(max_workers=args.jobs) as ex:
            for cid, rc in ex.map(_run_s, stable_cases):
                sub_rc[cid] = rc
    finally:
        stop_displays(displays)

    # Phase 4: Compare outputs
    fam_scores: dict[str, list[float]] = defaultdict(list)
    fam_total: dict[str, int] = defaultdict(int)
    fam_dropped: dict[str, int] = defaultdict(int)
    total_components = 0
    unstable_components = 0
    diffs_lines: list[str] = []

    with (args.out / "results.jsonl").open("w", encoding="utf-8") as rfile:
        for c in all_cases:
            cid = case_id(c)
            fam = c.parent.name
            fam_total[fam] += 1
            if cid not in sub_rc:
                fam_dropped[fam] += 1
                rfile.write(json.dumps({"case": cid, "family": fam, "dropped": "gold_unstable_or_crash"}) + "\n")
                continue

            da, db, ds = out_a / cid, out_b / cid, out_s / cid
            fa = {p.relative_to(da / "files").as_posix() for p in (da / "files").rglob("*") if p.is_file()} if (da / "files").exists() else set()
            skip_set = set(excl_files.get(cid, []))
            candidates = sorted(fa - skip_set)
            wrote_files = bool(candidates)

            graded_comps: list[str] = []
            for rel in candidates:
                total_components += 1
                try:
                    ok_ab, _why_ab = same_file(
                        da / "files" / rel,
                        db / "files" / rel,
                        rel_name=rel,
                        family=fam,
                        gold_blender=gold_bin,
                        strict_gold=True,
                    )
                except GoldComparisonError as exc:
                    raise GradingError(f"gold comparison error on {cid}::{rel}: {exc}") from exc
                if ok_ab:
                    graded_comps.append(rel)
                else:
                    unstable_components += 1

            if wrote_files and not graded_comps:
                fam_dropped[fam] += 1
                rfile.write(json.dumps({"case": cid, "family": fam, "dropped": "all_files_unstable"}) + "\n")
                continue

            if not wrote_files:
                # Grade terminal log when no files were produced (e.g. CLI/upstream unittest/mutate)
                total_components += 1
                try:
                    ok_ab, _ = same_file(
                        da / "log",
                        db / "log",
                        rel_name="log",
                        family=fam,
                        gold_blender=gold_bin,
                        strict_gold=True,
                    )
                except GoldComparisonError as exc:
                    raise GradingError(f"gold log comparison error on {cid}: {exc}") from exc
                if ok_ab:
                    graded_comps.append("__log__")
                else:
                    unstable_components += 1
                    fam_dropped[fam] += 1
                    rfile.write(json.dumps({"case": cid, "family": fam, "dropped": "log_unstable"}) + "\n")
                    continue

            if sub_rc[cid] != gold_a_rc[cid]:
                score = 0.0
                passed_c = 0
                tail = (ds / "log").read_text(encoding="utf-8", errors="replace")[-300:].replace("\n", " | ") if (ds / "log").is_file() else ""
                diffs_lines.append(f"{cid}: rc mismatch sub={sub_rc[cid]} gold={gold_a_rc[cid]} :: {tail}")
            else:
                passed_c = 0
                for comp in graded_comps:
                    if comp == "__log__":
                        ok_a, why = same_file(da / "log", ds / "log", rel_name="log", family=fam, gold_blender=gold_bin)
                        ok_b = ok_a or same_file(db / "log", ds / "log", rel_name="log", family=fam, gold_blender=gold_bin)[0]
                    else:
                        ok_a, why = same_file(da / "files" / comp, ds / "files" / comp, rel_name=comp, family=fam, gold_blender=gold_bin)
                        ok_b = ok_a or same_file(db / "files" / comp, ds / "files" / comp, rel_name=comp, family=fam, gold_blender=gold_bin)[0]
                    if ok_b:
                        passed_c += 1
                    else:
                        diffs_lines.append(f"{cid}::{comp}: {why}")
                score = passed_c / len(graded_comps)

            fam_scores[fam].append(score)
            rfile.write(
                json.dumps(
                    {
                        "case": cid,
                        "family": fam,
                        "score": score,
                        "passed": passed_c,
                        "graded": len(graded_comps),
                        "rc_gold": gold_a_rc[cid],
                        "rc_sub": sub_rc[cid],
                    }
                )
                + "\n"
            )

    if total_components > 0 and (unstable_components / total_components) > MAX_UNSTABLE:
        raise GradingError(f"too many unstable gold components: {unstable_components}/{total_components}")

    families_out = {}
    for fam in sorted(fam_total):
        scores = fam_scores[fam]
        if not scores:
            raise GradingError(f"family {fam} has zero gradable cases")
        if fam_dropped[fam] / max(1, fam_total[fam]) > MAX_DROPPED:
            raise GradingError(f"family {fam} dropped too many cases live: {fam_dropped[fam]}/{fam_total[fam]}")
        families_out[fam] = {
            "graded": len(scores),
            "dropped": fam_dropped[fam],
            "share": sum(scores) / len(scores),
        }

    det_score = sum(f["share"] for f in families_out.values()) / len(families_out)
    summary = {
        "score": det_score,
        "components": total_components,
        "unstable_components": unstable_components,
        "families": families_out,
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True))
    if diffs_lines:
        (args.out / "diffs.txt").write_text("\n".join(diffs_lines[:500]) + "\n")
    print(f"grade.py done: deterministic={det_score:.4f} over {len(families_out)} families", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
