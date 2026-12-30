"""Live A/B gold vs submission case grader for Godot 4.8-stable."""
from __future__ import annotations

import concurrent.futures
import json
import os
import pwd
import queue
import shutil
import stat
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .compare import compare_file, compare_text, mask_terminal
from .contracts import EvaluationError
from .harness import NETNS, kill_user, netns_works, reset_shared_paths, setarch_prefix

MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
UNSTABLE_LIMIT = 0.05
SUB_WORKER_UIDS = (10001, 10003, 10004, 10005)
SUB_WORK_ROOT = Path("/work")
SUB_HOME_ROOT = Path("/tmp/case-homes")


@dataclass
class RunOutput:
    rc: int
    stdout: str
    stderr: str
    files: dict[str, Path]  # relative path -> private copy inside out_dir
    elapsed: float
    timed_out: bool = False
    pre_elapsed: float = 0.0
    main_elapsed: float = 0.0


def _copy_regular_nofollow(src: Path, dst: Path) -> bool:
    """Copy a regular file without following symlinks, without blocking on FIFOs, enforcing MAX_FILE_BYTES."""
    try:
        if not stat.S_ISREG(src.lstat().st_mode):
            return False
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
            os.close(fd)
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(fd, "rb") as rf, dst.open("wb") as wf:
            fd = -1
            shutil.copyfileobj(rf, wf, 1024 * 1024)
        return True
    except OSError:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        return False


def _collect_new_files(
    work: Path,
    initial: set[str],
    dest: Path,
    *,
    family: str,
    mode: str,
    grade_av: bool = False,
) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for root, dirs, fnames in os.walk(work, followlinks=False):
        dirs[:] = [d for d in dirs if d != ".godot"]
        for fn in fnames:
            p = Path(root) / fn
            rel = str(p.relative_to(work))
            if rel in initial:
                continue
            suf = p.suffix.lower()
            # Skip auto-generated random .uid sidecars
            if suf == ".uid":
                continue
            # Prevent blank movie PNGs from diluting audio_dsp, and silent WAVs from diluting visual-only movie cases,
            # while paired audiovisual cases (grade_av=True) grade both PNG and WAV simultaneously.
            if mode.startswith("movie_") and not grade_av:
                if family == "audio_dsp" and suf != ".wav":
                    continue
                if family != "audio_dsp" and suf == ".wav":
                    continue
            dst = dest / rel
            if _copy_regular_nofollow(p, dst):
                found[rel] = dst
    return found


def _stage_case(case: dict, work: Path, data: Path) -> tuple[list[str], set[str]]:
    work.mkdir(parents=True, exist_ok=True)
    initial: set[str] = set()
    if case["mode"] == "gdsuite":
        shutil.copytree(data / "gdsuite", work, dirs_exist_ok=True)
        for p in work.rglob("*"):
            if p.is_file():
                initial.add(str(p.relative_to(work)))
        args = [
            "--headless", "--quit", "--path", str(work),
            "--script", "res://runner.gd", "--", f"res://scripts/{case['script_rel']}",
        ]
        return args, initial

    for rel, content in case.get("files", {}).items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        initial.add(rel)
    args = [a.replace("{WORK}", str(work)) for a in case["args"]]
    return args, initial


def _read_capped(stream, limit: int, out_buf: list[bytes]) -> None:
    total = 0
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        if total < limit:
            take = chunk[: limit - total]
            out_buf.append(take)
            total += len(take)


def _run_one(
    binary: Path,
    case: dict,
    data: Path,
    work: Path,
    home: Path,
    out_dir: Path,
    *,
    uid: int | None,
    use_netns: bool,
    wrap_setarch: list[str],
    display: str | None,
    timeout: float,
    pre_timeout: float | None = None,
) -> RunOutput:
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(out_dir, ignore_errors=True)
    home.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    args, initial = _stage_case(case, work, data)
    if uid is not None:
        subprocess.run(["chown", "-R", f"{uid}:{uid}", str(work), str(home)], check=True)
        os.chmod(work, 0o700)
        os.chmod(home, 0o700)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "OMP_NUM_THREADS": "1",
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "GALLIUM_DRIVER": "llvmpipe",
        "LP_NUM_THREADS": "1",
        "VK_LOADER_DRIVERS_SELECT": "*lvp*",
    }
    if display:
        env["DISPLAY"] = display

    cmd_prefix: list[str] = []
    if uid is not None and use_netns:
        cmd_prefix.extend(NETNS)
    cmd_prefix.extend(wrap_setarch)
    cmd_prefix.append(str(binary))

    who = {"user": uid, "group": uid, "extra_groups": []} if uid is not None else {}

    def _exec_step(step_args: list[str], step_timeout: float) -> tuple[int, bytes, bytes, bool]:
        timed_out = [False]
        proc = subprocess.Popen(
            [*cmd_prefix, *step_args], cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **who,
        )
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        assert proc.stdout is not None and proc.stderr is not None
        t_out = threading.Thread(target=_read_capped, args=(proc.stdout, MAX_OUTPUT_BYTES, out_chunks), daemon=True)
        t_err = threading.Thread(target=_read_capped, args=(proc.stderr, MAX_OUTPUT_BYTES, err_chunks), daemon=True)
        t_out.start()
        t_err.start()

        def _on_timeout() -> None:
            timed_out[0] = True
            try:
                proc.kill()
            except OSError:
                pass
            if uid is not None:
                kill_user(uid)

        timer = threading.Timer(max(1.0, step_timeout), _on_timeout)
        timer.start()
        try:
            step_rc = proc.wait()
        finally:
            timer.cancel()
            t_out.join(timeout=5)
            t_err.join(timeout=5)
        if uid is not None:
            kill_user(uid)
        return step_rc, b"".join(out_chunks), b"".join(err_chunks), timed_out[0]

    t0 = time.monotonic()
    pre_elapsed = 0.0
    pre_args = [a.replace("{WORK}", str(work)) for a in case.get("pre_args", [])]
    grade_av = bool(case.get("grade_av", False))
    if pre_args:
        t_pre = time.monotonic()
        pre_lim = pre_timeout if pre_timeout is not None else timeout
        pre_rc, pre_out, pre_err, pre_to = _exec_step(pre_args, pre_lim)
        pre_elapsed = time.monotonic() - t_pre
        if pre_to:
            return RunOutput(-1, "", "", {}, time.monotonic() - t0, True, pre_elapsed=pre_elapsed, main_elapsed=0.0)
        if pre_rc != 0:
            files = _collect_new_files(
                work, initial, out_dir, family=case["family"], mode=case["mode"], grade_av=grade_av
            )
            return RunOutput(
                pre_rc,
                pre_out.decode("utf-8", errors="replace"),
                pre_err.decode("utf-8", errors="replace"),
                files,
                time.monotonic() - t0,
                False,
                pre_elapsed=pre_elapsed,
                main_elapsed=0.0,
            )

    t_main = time.monotonic()
    rc, out_b, err_b, step_to = _exec_step(args, timeout)
    main_elapsed = time.monotonic() - t_main
    elapsed = time.monotonic() - t0
    if step_to:
        return RunOutput(-1, "", "", {}, elapsed, True, pre_elapsed=pre_elapsed, main_elapsed=main_elapsed)
    files = _collect_new_files(work, initial, out_dir, family=case["family"], mode=case["mode"], grade_av=grade_av)
    return RunOutput(
        rc,
        out_b.decode("utf-8", errors="replace"),
        err_b.decode("utf-8", errors="replace"),
        files,
        elapsed,
        False,
        pre_elapsed=pre_elapsed,
        main_elapsed=main_elapsed,
    )


def _start_xvfb(disp_num: int) -> subprocess.Popen:
    disp = f":{disp_num}"
    sock = Path(f"/tmp/.X11-unix/X{disp_num}")
    lock = Path(f"/tmp/.X{disp_num}-lock")
    sock.unlink(missing_ok=True)
    lock.unlink(missing_ok=True)
    proc = subprocess.Popen(
        ["Xvfb", disp, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if sock.exists():
            break
        time.sleep(0.1)
    return proc


def _stop_xvfb(proc: subprocess.Popen | None, disp_num: int) -> None:
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    Path(f"/tmp/.X{disp_num}-lock").unlink(missing_ok=True)
    Path(f"/tmp/.X11-unix/X{disp_num}").unlink(missing_ok=True)


@dataclass
class GoldSpec:
    idx: int
    case: dict
    rc: int
    work_dir: str
    components: list[tuple[str, object]]
    unstable: int
    gold_comps: int
    elapsed_max: float
    a_dir: Path
    b_dir: Path
    pre_elapsed_max: float = 0.0
    main_elapsed_max: float = 0.0


def _available_sub_uids(primary_uid: int) -> list[int]:
    uids = [primary_uid]
    for u in SUB_WORKER_UIDS:
        if u == primary_uid:
            continue
        try:
            pwd.getpwuid(u)
            uids.append(u)
        except KeyError:
            pass
    return uids


def _run_gold_case(
    idx: int,
    case: dict,
    gold_bin: Path,
    data: Path,
    run_root: Path,
    wrap_setarch: list[str],
    disp_slot: int,
) -> GoldSpec | dict:
    cid = case["id"]
    fam = case["family"]
    rel_tol = float(case.get("rel_tol", 1e-5))
    abs_tol = float(case.get("abs_tol", 1e-9))
    needs_x = case["mode"] in ("movie_gl", "movie_vk", "editor_gui")
    disp_num = 100 + disp_slot
    disp = f":{disp_num}" if needs_x else None
    xvfb = _start_xvfb(disp_num) if needs_x else None

    gold_work = run_root / "gold_work" / f"c_{idx}"
    gold_home = run_root / "gold_home" / f"c_{idx}"
    gold_a_dir = run_root / f"c_{idx}_a"
    gold_b_dir = run_root / f"c_{idx}_b"
    try:
        gold_timeout = float(case.get("timeout_s", 120.0))
        last_fail: dict | None = None
        for _attempt in range(2):
            ra = _run_one(
                gold_bin, case, data, gold_work, gold_home, gold_a_dir,
                uid=None, use_netns=False, wrap_setarch=wrap_setarch, display=disp,
                timeout=gold_timeout, pre_timeout=gold_timeout,
            )
            rb = _run_one(
                gold_bin, case, data, gold_work, gold_home, gold_b_dir,
                uid=None, use_netns=False, wrap_setarch=wrap_setarch, display=disp,
                timeout=gold_timeout, pre_timeout=gold_timeout,
            )
            if ra.timed_out or rb.timed_out or ra.rc != rb.rc:
                last_fail = {
                    "id": cid, "family": fam, "graded": False, "reason": "gold_unstable_rc",
                    "unstable": 1, "gold_comps": 1,
                }
                continue

            components: list[tuple[str, object]] = []
            unstable = 0
            total_gold_comps = 0
            if not case["mode"].startswith("movie_") and case["mode"] != "editor_gui":
                total_gold_comps += 1
                out_a = mask_terminal(ra.stdout, str(gold_work), str(gold_bin))
                out_b = mask_terminal(rb.stdout, str(gold_work), str(gold_bin))
                err_a = mask_terminal(ra.stderr, str(gold_work), str(gold_bin))
                err_b = mask_terminal(rb.stderr, str(gold_work), str(gold_bin))
                if compare_text(out_a, out_b, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                    err_a, err_b, rel_tol=rel_tol, abs_tol=abs_tol
                ):
                    components.append(("terminal", ((out_a, err_a), (out_b, err_b))))
                else:
                    unstable += 1

            for rel, pa in sorted(ra.files.items()):
                total_gold_comps += 1
                pb = rb.files.get(rel)
                if pb is not None and compare_file(
                    pa, pb, str(gold_work), str(gold_work), rel_tol=rel_tol, abs_tol=abs_tol
                ):
                    components.append(("file", (rel, pa, pb)))
                else:
                    unstable += 1

            if unstable == 0 and components:
                return GoldSpec(
                    idx=idx,
                    case=case,
                    rc=ra.rc,
                    work_dir=str(gold_work),
                    components=components,
                    unstable=0,
                    gold_comps=total_gold_comps,
                    elapsed_max=max(ra.elapsed, rb.elapsed),
                    a_dir=gold_a_dir,
                    b_dir=gold_b_dir,
                    pre_elapsed_max=max(ra.pre_elapsed, rb.pre_elapsed),
                    main_elapsed_max=max(ra.main_elapsed, rb.main_elapsed),
                )
            last_fail = {
                "id": cid, "family": fam, "graded": False,
                "reason": "gold_unstable_components" if components else "no_stable_components",
                "unstable": max(1, unstable), "gold_comps": max(1, total_gold_comps),
            }

        shutil.rmtree(gold_a_dir, ignore_errors=True)
        shutil.rmtree(gold_b_dir, ignore_errors=True)
        assert last_fail is not None
        return last_fail
    finally:
        _stop_xvfb(xvfb, disp_num)
        shutil.rmtree(gold_work, ignore_errors=True)
        shutil.rmtree(gold_home, ignore_errors=True)


def _grade_sub_case(
    spec: GoldSpec,
    sub_bin: Path,
    data: Path,
    run_root: Path,
    slot_idx: int,
    slot_uid: int,
    use_netns: bool,
    wrap_setarch: list[str],
    t_end: float,
) -> dict:
    case = spec.case
    cid = case["id"]
    fam = case["family"]
    rel_tol = float(case.get("rel_tol", 1e-5))
    abs_tol = float(case.get("abs_tol", 1e-9))
    needs_x = case["mode"] in ("movie_gl", "movie_vk", "editor_gui")
    disp_num = 140 + slot_idx
    disp = f":{disp_num}" if needs_x else None
    xvfb = _start_xvfb(disp_num) if needs_x else None

    sub_work = SUB_WORK_ROOT / f"slot_{slot_idx}"
    sub_home = SUB_HOME_ROOT / f"slot_{slot_idx}"
    sub_dir = run_root / f"c_{spec.idx}_s"
    try:
        # Give each invocation its full promised per-invocation budget without clamping to the global phase timer.
        sub_pre_timeout = min(1800.0, max(10.0, 10.0 * spec.pre_elapsed_max)) if case.get("pre_args") else None
        main_ref = spec.main_elapsed_max if spec.main_elapsed_max > 0.0 else spec.elapsed_max
        sub_timeout = min(1800.0, max(10.0, 10.0 * main_ref))
        rs = _run_one(
            sub_bin, case, data, sub_work, sub_home, sub_dir,
            uid=slot_uid, use_netns=use_netns, wrap_setarch=wrap_setarch, display=disp,
            timeout=sub_timeout, pre_timeout=sub_pre_timeout,
        )

        if rs.timed_out or rs.rc != spec.rc:
            score = 0.0
            passed = 0
        else:
            passed = 0
            for kind, ref in spec.components:
                if kind == "terminal":
                    (out_a, err_a), (out_b, err_b) = ref
                    out_s = mask_terminal(rs.stdout, str(sub_work), str(sub_bin))
                    err_s = mask_terminal(rs.stderr, str(sub_work), str(sub_bin))
                    match_a = compare_text(out_a, out_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        err_a, err_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    match_b = compare_text(out_b, out_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        err_b, err_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    if match_a or match_b:
                        passed += 1
                else:
                    rel, pa, pb = ref
                    ps = rs.files.get(rel)
                    if ps is not None and (
                        compare_file(pa, ps, spec.work_dir, str(sub_work), rel_tol=rel_tol, abs_tol=abs_tol)
                        or compare_file(pb, ps, spec.work_dir, str(sub_work), rel_tol=rel_tol, abs_tol=abs_tol)
                    ):
                        passed += 1
            score = passed / len(spec.components)

        return {
            "id": cid,
            "family": fam,
            "graded": True,
            "score": score,
            "passed": passed,
            "total": len(spec.components),
            "unstable": spec.unstable,
            "gold_comps": spec.gold_comps,
            "rc_gold": spec.rc,
            "rc_sub": rs.rc,
            "sub_timeout": rs.timed_out,
        }
    finally:
        if slot_uid is not None:
            kill_user(slot_uid)
        _stop_xvfb(xvfb, disp_num)
        for d in (sub_work, sub_home, sub_dir, spec.a_dir, spec.b_dir):
            shutil.rmtree(d, ignore_errors=True)


def run_all_cases(
    *,
    gold_bin: Path,
    sub_bin: Path,
    data: Path,
    run_root: Path,
    uid: int,
    workers: int,
    deadline_s: float,
) -> dict:
    """Grade every case in data/cases/cases.json with strict two-phase gold/submission isolation."""
    manifest = data / "cases/cases.json"
    if not manifest.is_file():
        raise EvaluationError(f"missing case manifest: {manifest}")
    cases = json.loads(manifest.read_text())["cases"]
    if not cases:
        raise EvaluationError("case manifest is empty")
    excl_path = data / "excluded.json"
    excluded = set(json.loads(excl_path.read_text()).get("cases", [])) if excl_path.is_file() else set()

    sub_uids = _available_sub_uids(uid)
    for u in sub_uids:
        kill_user(u)
    reset_shared_paths(run_root, uid)
    use_netns = all(netns_works(u) for u in sub_uids)
    wrap_setarch = setarch_prefix()

    results: list[dict] = []
    specs: list[GoldSpec] = []

    # Phase 1: Run all gold A/B pairs inside root-only 0700 /run/verifier before any submission code runs.
    gold_workers = max(1, min(workers, 6))
    gold_slots: queue.Queue[int] = queue.Queue()
    for s in range(gold_workers):
        gold_slots.put(s)

    def _gold_task(idx: int, c: dict) -> GoldSpec | dict:
        s = gold_slots.get()
        try:
            return _run_gold_case(idx, c, gold_bin, data, run_root, wrap_setarch, s)
        finally:
            gold_slots.put(s)

    with concurrent.futures.ThreadPoolExecutor(max_workers=gold_workers) as pool:
        futs = []
        for idx, c in enumerate(cases):
            if c["id"] in excluded:
                results.append({"id": c["id"], "family": c["family"], "graded": False, "reason": "excluded"})
                continue
            futs.append(pool.submit(_gold_task, idx, c))
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            if isinstance(res, GoldSpec):
                specs.append(res)
            else:
                results.append(res)

    specs.sort(key=lambda sp: sp.idx)

    # Zero silent gold-case dropping: any ungradable/unstable required case invalidates the run.
    ungradable = [r["id"] for r in results if r.get("reason") not in (None, "excluded")]
    if ungradable:
        for sp in specs:
            shutil.rmtree(sp.a_dir, ignore_errors=True)
            shutil.rmtree(sp.b_dir, ignore_errors=True)
        raise EvaluationError(
            f"gold reference ungradable/unstable on {len(ungradable)} case(s): {ungradable[:5]}"
        )

    # Phase 2: Start submission budget AFTER Phase 1 so gold setup never eats submission time.
    t_end = time.monotonic() + deadline_s
    sub_workers = max(1, min(workers, len(sub_uids)))
    sub_slots: queue.Queue[tuple[int, int]] = queue.Queue()
    for s in range(sub_workers):
        sub_slots.put((s, sub_uids[s]))

    def _sub_task(spec: GoldSpec) -> dict:
        if time.monotonic() >= t_end:
            for d in (spec.a_dir, spec.b_dir):
                shutil.rmtree(d, ignore_errors=True)
            return {
                "id": spec.case["id"], "family": spec.case["family"], "graded": False,
                "unmeasured": True, "unstable": spec.unstable, "gold_comps": spec.gold_comps, "deadline": True,
            }
        slot_idx, slot_uid = sub_slots.get()
        try:
            return _grade_sub_case(spec, sub_bin, data, run_root, slot_idx, slot_uid, use_netns, wrap_setarch, t_end)
        finally:
            sub_slots.put((slot_idx, slot_uid))

    with concurrent.futures.ThreadPoolExecutor(max_workers=sub_workers) as pool:
        futs = [pool.submit(_sub_task, sp) for sp in specs]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    for u in sub_uids:
        kill_user(u)
    unmeasured = [r["id"] for r in results if r.get("unmeasured")]
    if unmeasured:
        raise EvaluationError(
            f"deterministic grading phase budget ({deadline_s:.0f}s) expired before measuring {len(unmeasured)} case(s)"
        )
    total_gold_comps = sum(r.get("gold_comps", 0) for r in results)
    total_unstable = sum(r.get("unstable", 0) for r in results)
    if total_unstable > 0:
        raise EvaluationError(f"gold instability detected: {total_unstable}/{total_gold_comps} components")

    by_fam: dict[str, list[float]] = {}
    all_fams = sorted({c["family"] for c in cases})
    for r in results:
        if r.get("graded"):
            by_fam.setdefault(r["family"], []).append(float(r["score"]))

    family_shares: dict[str, float] = {}
    for fam in all_fams:
        scores = by_fam.get(fam, [])
        if not scores:
            raise EvaluationError(f"family {fam!r} has zero gradable cases")
        family_shares[fam] = sum(scores) / len(scores)

    det = sum(family_shares.values()) / len(family_shares)
    return {
        "deterministic": det,
        "families": family_shares,
        "graded_cases": sum(1 for r in results if r.get("graded")),
        "total_cases": len(cases),
        "unstable_components": total_unstable,
        "gold_components": total_gold_comps,
        "setarch": bool(wrap_setarch),
        "cases": results,
    }
