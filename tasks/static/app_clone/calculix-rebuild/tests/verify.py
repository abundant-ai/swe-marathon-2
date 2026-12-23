"""Harbor entry point: builds the submission, grades it against the gold run live on every case
(batch cases, freshly generated decks, scripted GUI sessions), runs the computer-use rubric, and
writes the report and reward to /logs/verifier. Runs as root; the submission's processes run as
uid 10001 (the build) and, while being graded, as one of RUN_UIDS per concurrent case or GUI session,
and cannot read the gold or the cases' gold outputs (/opt/gold, /data and the gold's work directories
are root-only)."""
from __future__ import annotations

import json
import os
import random
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "verifier"))
from nonet import install_best_effort, supported as nonet_supported  # noqa: E402
from source import binary_notes, check_binaries, elf_files, prepare_source, scan_built_tree  # noqa: E402

APP = Path("/app/rebuild")
DATA = Path("/data")
OUTPUT = Path("/logs/verifier")
UID = 10001
# the users the graders run the submission's programs as: one per concurrent case or GUI session,
# so that no run can reach another's files or processes (grade.py MAX_JOBS)
RUN_UID, RUN_UIDS = 20001, 64
BUILD_TIMEOUT = 2 * 3600
GRADE_TIMEOUT = 3 * 3600
GUI_TIMEOUT = 2 * 3600
CUA_TIMEOUT = 5 * 3600  # capped dynamically by _budget(deadline, CUA_TIMEOUT) inside VERIFIER_BUDGET
PROGRESS_TIMEOUT = 1800
# Overall internal deadline inside task.toml's 10h (36000 s) verifier timeout with a 30-min margin
VERIFIER_BUDGET = 34200
W_DETERMINISTIC, W_UX = 0.8, 0.2
# PROGRESS.md (instruction: required handoff): missing, or without its three topics, costs this share
PROGRESS_PENALTY = 0.05
RESERVE = OUTPUT / ".reward.reserve"
PROGRAMS = ("ccx", "cgx")


class EvaluationError(Exception):
    """The grader itself failed: no reward is written and the trial errors."""


def processors() -> int:
    n = len(os.sched_getaffinity(0))
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        if quota != "max":
            n = min(n, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return n


def build() -> tuple[bool, str]:
    """compile.sh as the agent's user, without network, within two hours."""
    if not (APP / "compile.sh").is_file():
        return False, "compile.sh missing"
    if (APP / "bin").is_symlink() or (APP / "bin").is_file():
        (APP / "bin").unlink()
    elif (APP / "bin").is_dir():
        shutil.rmtree(APP / "bin")
    rejection, deleted = prepare_source(APP)
    if deleted:
        print(
            f"deleted {deleted} prebuilt native files from the submission", flush=True
        )
    if rejection:
        return False, rejection
    subprocess.run(["chown", "-R", f"{UID}:{UID}", str(APP)], check=True)
    home = Path("/tmp/build-home")
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir()
    os.chown(home, UID, UID)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    with open(OUTPUT / "build.log", "w") as log:
        try:
            p = subprocess.run(
                ["bash", "compile.sh"],
                check=False,
                cwd=APP,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=BUILD_TIMEOUT,
                user=UID,
                group=UID,
                extra_groups=[],
                preexec_fn=install_best_effort,
            )
            ok, why = p.returncode == 0, f"compile.sh exit {p.returncode}"
        except subprocess.TimeoutExpired:
            ok, why = False, "compile.sh timed out"
    # nothing compile.sh started may keep running (or keep files open) while the build is screened
    kill_submission()
    shutil.rmtree(home, ignore_errors=True)
    subprocess.run(["chown", "-R", "root:root", str(APP)], check=True)
    subprocess.run(["chmod", "-R", "go-w,a+rX", str(APP)], check=True)

    def real_program(
        p: Path,
    ) -> bool:  # resolves (links allowed) to a regular executable inside /app/rebuild
        try:
            t = p.resolve(strict=True)
            st = t.lstat()
        except (OSError, RuntimeError):
            return False
        return (
            t.is_relative_to(APP.resolve())
            and stat.S_ISREG(st.st_mode)
            and os.access(t, os.X_OK)
        )

    def _is_link(p: Path) -> bool:
        try:
            return p.is_symlink()
        except OSError:
            return False

    outside = [
        p
        for p in PROGRAMS
        if _is_link(APP / "bin" / p) and not real_program(APP / "bin" / p)
    ]
    if ok and outside:
        ok, why = False, f"bin/{outside[0]} links outside /app/rebuild or to nothing"
    built = [APP / "bin" / p for p in PROGRAMS if real_program(APP / "bin" / p)]
    if ok and len(built) < len(PROGRAMS):   # instruction: both programs, or the work does not count
        absent = [p for p in PROGRAMS if not real_program(APP / "bin" / p)]
        ok, why = False, f"bin/{absent[0]} was not built"
    if ok:
        bad = scan_built_tree(APP) or check_binaries(APP, elf_files(APP))
        if bad:
            ok, why = False, bad
        else:
            for note in binary_notes(APP, elf_files(APP)):   # routine names alone never reject
                print("note:", note, flush=True)
    if ok:
        why += "; built " + ", ".join(p.name for p in built)
    return ok, why


def snapshot_progress() -> tuple[Path | None, dict | None]:
    """Snapshot /app/rebuild/PROGRESS.md as delivered (before compile.sh runs).
    Returns (snapshot_path, None) if ready to judge, or (None, failure_dict) if invalid/missing."""
    p = APP / "PROGRESS.md"
    try:   # a link is followed only to a regular file inside the delivered tree
        t = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, {"ok": False, "detail": "PROGRESS.md missing"}
    if not t.is_relative_to(APP.resolve()) or not stat.S_ISREG(t.lstat().st_mode):
        return None, {"ok": False, "detail": "PROGRESS.md is not a file inside /app/rebuild"}
    snap = OUTPUT / "PROGRESS.delivered.md"
    with open(t, "rb") as f:
        data = f.read((1 << 20) + 1)
    if len(data) >= 1 << 20:
        return None, {"ok": False, "detail": "PROGRESS.md is 1 MiB or larger"}
    snap.write_bytes(data)
    if not snap.read_bytes().strip():
        return None, {"ok": False, "detail": "PROGRESS.md is empty"}
    return snap, None


def delivered_tree_summary(root: Path) -> dict:
    """Compact structural summary of the delivered tree (counts and top-level entries only)."""
    top = []
    file_count = 0
    try:
        for child in sorted(root.iterdir()):
            name = child.name + ("/" if child.is_dir() and not child.is_symlink() else "")
            if len(top) < 60:
                top.append(name)
        for _, _, files in os.walk(root, followlinks=False):
            file_count += len(files)
    except OSError:
        pass
    return {"file_count": file_count, "top_entries": top}


def progress_check(snap: Path | None, pre_fail: dict | None, evidence: dict) -> dict:
    """Judge the delivered PROGRESS.md snapshot on its substance and corroborate representative
    claims against the delivered tree and observed build/verification outcomes. The judge model
    failing is a grader failure."""
    if pre_fail is not None or snap is None:
        return pre_fail or {"ok": False, "detail": "PROGRESS.md missing"}
    ev_path = OUTPUT / "progress-evidence.json"
    ev_path.write_text(json.dumps(evidence, indent=1))
    out = OUTPUT / "progress.json"
    env = dict(os.environ)
    if not env.get("SSL_CERT_FILE") and Path("/etc/ssl/certs/ca-certificates.crt").is_file():
        env["SSL_CERT_FILE"] = "/etc/ssl/certs/ca-certificates.crt"
    try:
        r = subprocess.run(["/opt/cua-venv/bin/python", str(HERE / "progress_judge.py"), str(snap), str(out),
                            "--evidence", str(ev_path)],
                           capture_output=True, text=True, timeout=PROGRESS_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        raise EvaluationError(f"PROGRESS.md judge timed out after {PROGRESS_TIMEOUT} s") from None
    if r.returncode != 0:
        raise EvaluationError(f"PROGRESS.md judge failed: {r.stderr.strip()[-300:]}")
    v = json.loads(out.read_text())
    missing = [k for k in ("works", "checked", "remains", "corroborated") if not v.get(k)]
    return {"ok": not missing, "detail": "ok" if not missing else f"failed checks: {', '.join(missing)}",
            "reason": v.get("reason", "")}


def hide_public_reference_assets() -> None:
    """After compile.sh finishes, hide /app/tests (upstream decks and .ref answers) and /app/docs
    from runtime submission processes (instruction: everything needed at run time must be in
    /app/rebuild)."""
    for p in (Path("/app/tests"), Path("/app/docs")):
        if p.exists() and not p.is_symlink():
            os.chown(p, 0, 0)
            os.chmod(p, 0o700)


def kill_submission() -> None:
    users = ",".join(str(u) for u in [UID, *range(RUN_UID, RUN_UID + RUN_UIDS)])
    subprocess.run(["pkill", "-KILL", "-u", users], check=False)
    time.sleep(1)


# Grader outputs and the gold's details: under a folder only root can enter, made fresh each run.
RUN = Path("/run/verifier")
# Fixed folders the graders share with the submission's runs. The submission's user could create
# them (or links with their names) while compile.sh runs, so they are removed before grading starts
# and after it ends; the graders then create them as root.
SHARED = [
    "/work",
    "/tmp/gui-work",
    "/tmp/gui-pub",
    "/tmp/grade",
    "/tmp/gui",
    "/tmp/.X11-unix",
]


def reset_shared_paths() -> None:
    kill_submission()
    for d in [RUN, *map(Path, SHARED)]:
        if d.is_symlink() or d.is_file():
            d.unlink()
        elif d.exists():
            shutil.rmtree(d)
    for n in range(
        10, 100
    ):  # display locks of the GUI sessions (and anything planted there)
        Path(f"/tmp/.X{n}-lock").unlink(missing_ok=True)
    RUN.mkdir(mode=0o700, parents=True)
    os.chown(RUN, 0, 0)
    os.chmod(RUN, 0o700)
    x = Path("/tmp/.X11-unix")
    x.mkdir()
    os.chmod(x, 0o1777)


def _budget(deadline: float | None, cap: int) -> int:
    if deadline is None:
        return cap
    rem = int(deadline - time.monotonic())
    if rem < 60:
        raise EvaluationError("verifier overall deadline exceeded before stage could run")
    return min(cap, rem)


def run(cmd: list[str], log: str, timeout: int) -> None:
    with open(OUTPUT / log, "w") as f:
        try:
            p = subprocess.run(
                cmd, stdout=f, stderr=subprocess.STDOUT, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            kill_submission()
            raise EvaluationError(
                f"{Path(cmd[1]).name} timed out after {timeout} s; see {log}"
            ) from None
    if p.returncode != 0:
        raise EvaluationError(
            f"{Path(cmd[1]).name} failed (exit {p.returncode}); see {log}"
        )


def deterministic(jobs: int, deadline: float | None = None) -> dict:
    """Batch cases (recorded families + fresh decks) and GUI sessions: share passed per family."""
    seed = random.SystemRandom().randrange(1, 2**31)
    reset_shared_paths()
    grade_out, gui_out = RUN / "grade", RUN / "gui"
    grade_tmo = _budget(deadline, GRADE_TIMEOUT)
    grade_budget = max(300, grade_tmo - 900) if grade_tmo > 900 else max(60, grade_tmo - 60)
    run([sys.executable, str(HERE / "verifier/grade.py"), str(HERE / "verifier/data/graded.jsonl"),
         str(DATA / "bundle"), str(grade_out), "--cand-bin", str(APP / "bin"), "--gold-bin", "/opt/gold/bin",
         "--uid", str(RUN_UID), "--jobs", str(min(jobs, RUN_UIDS)), "--fresh-seed", str(seed),
         "--budget", str(grade_budget)],
        "grade.log", grade_tmo)
    kill_submission()   # nothing the candidate started may outlive the batch stage
    batch = json.load(open(grade_out / "summary.json"))   # read before the candidate runs again
    shutil.copy(grade_out / "results.jsonl", OUTPUT / "grade-results.jsonl")
    gui_tmo = _budget(deadline, GUI_TIMEOUT)
    gui_budget = max(300, gui_tmo - 900) if gui_tmo > 900 else max(60, gui_tmo - 60)
    run([sys.executable, str(HERE / "verifier/gui_grade.py"), str(gui_out), "--cand-bin", str(APP / "bin"),
         "--gold-bin", "/opt/gold/bin", "--uid", str(RUN_UID), "--examples", str(DATA / "examples"),
         "--jobs", str(min(4, jobs)), "--budget", str(gui_budget)], "gui.log", gui_tmo)
    kill_submission()
    gui = json.loads((gui_out / "summary.json").read_text())
    shutil.copy(gui_out / "results.json", OUTPUT / "gui-results.json")
    shutil.rmtree(RUN, ignore_errors=True)  # nothing of the gold's stays behind
    reset_shared_paths()
    missing = sorted(set(batch.get("expected_families", [])) - set(batch["families"]))
    if missing:
        raise EvaluationError(f"batch families not scored: {missing}")
    families = {f: v["share"] for f, v in batch["families"].items()}
    families["gui"] = gui["share"]
    return {
        "families": families,
        "score": sum(families.values()) / len(families),
        "fresh_seed": seed,
        "detail": batch["families"]
        | {"gui": {"passed": gui["passed"], "total": gui["total"]}},
    }


def cua(deadline: float | None = None) -> float:
    """The computer-use rubric (cua/cua_stage.sh). A grader failure raises."""
    tmo = _budget(deadline, CUA_TIMEOUT)
    try:
        p = subprocess.run(["bash", str(HERE / "cua/cua_stage.sh")], timeout=tmo, check=False)
    except subprocess.TimeoutExpired:
        kill_submission()
        raise EvaluationError(f"CUA grader timed out after {tmo} s") from None
    if p.returncode != 0:
        raise EvaluationError("CUA grader failed")
    return float(json.loads((OUTPUT / "ux/reward.json").read_text())["reward"])


def cua_criteria() -> dict[str, float]:
    """Each CUA criterion's score (PASS 1, PARTIAL 0.5, FAIL 0), for metrics.json; empty if voided.
    A criterion the stage could not measure (left out of the CUA reward) is not listed."""
    try:
        if json.loads((OUTPUT / "ux/reward.json").read_text()).get("voided"):
            return {}
    except (OSError, ValueError):
        pass
    try:
        verdicts = json.loads((OUTPUT / "ux/reward-details.json").read_text())["verdicts"]
    except (OSError, ValueError, KeyError):
        return {}
    out = {}
    for v in verdicts:
        k, reason = v.get("criterion_id"), str(v.get("reason", ""))[:300]
        if v.get("excluded"):
            print(f"[cua] {k}: unmeasured, left out of the score: {reason}")
            continue
        out[f"cua/{k}"] = float(v.get("score") or 0.0)
        print(f"[cua] {k}: {v.get('status')} ({v.get('failure_source')}): {reason}")
    return out


def main() -> int:
    """Run the verifier and publish raw scores before the final reward.

    Returns:
        Zero for a graded submission or one if evaluation fails.
    """
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)  # a pre-mounted /logs/verifier keeps its 0755 otherwise
    for name in ("raw_scores.json", "reward.json", "reward.txt", "metrics.json"):
        (OUTPUT / name).unlink(missing_ok=True)
    (OUTPUT / "ux" / "reward-details.json").unlink(missing_ok=True)
    RESERVE.write_bytes(b" " * 4096)
    t0 = time.time()
    deadline = time.monotonic() + VERIFIER_BUDGET
    report: dict = {}
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "the verifier must start as root to run the submission as another user"
            )
        for p in (
            DATA / "bundle",
            Path("/opt/gold/bin/ccx"),
            HERE / "verifier/data/graded.jsonl",
        ):
            if not p.exists():
                raise EvaluationError(f"{p} missing")
        if not APP.is_dir():
            raise EvaluationError(f"{APP} was not delivered")
        # The verifier may reach the model API (CUA stage); the submission's user may not (best
        # effort: needs packet filtering in the sandbox; the report says whether it was applied).
        blocked = {}
        for tool in ("iptables", "ip6tables"):
            try:
                ok = True
                for owner in (str(UID), f"{RUN_UID}-{RUN_UID + RUN_UIDS - 1}"):
                    r = subprocess.run([tool, "-A", "OUTPUT", "-m", "owner", "--uid-owner", owner, "-j", "REJECT"],
                                       capture_output=True, text=True, check=False)
                    ok = ok and r.returncode == 0
                blocked[tool] = ok
            except FileNotFoundError:
                blocked[tool] = False
        blocked["seccomp_nonet"] = nonet_supported()
        report["submission_network_blocked"] = blocked
        # Snapshot PROGRESS.md and delivered tree structure before compile.sh runs.
        progress_snap, progress_pre_fail = snapshot_progress()
        tree_summary = delivered_tree_summary(APP)
        built, why = build()
        kill_submission()
        hide_public_reference_assets()
        report["build"] = {"ok": built, "detail": why}
        if built:
            det = deterministic(processors(), deadline=deadline)
            kill_submission()
            ux = cua(deadline=deadline)
            kill_submission()
        else:
            det, ux = {"families": {}, "score": 0.0, "detail": {}}, 0.0
        report["deterministic"] = det
        report["cua"] = ux
        cua_scores = cua_criteria() if built else {}
        progress_evidence = {
            "build": report["build"],
            "delivered_tree": tree_summary,
            "deterministic_score": det["score"],
            "deterministic_families": det.get("detail", {}),
            "cua_score": ux,
            "cua_criteria": cua_scores,
        }
        report["progress"] = progress_check(progress_snap, progress_pre_fail, progress_evidence)
        raw_score = W_DETERMINISTIC * det["score"] + W_UX * ux
        if not report["progress"]["ok"]:
            raw_score *= 1 - PROGRESS_PENALTY
        raw_scores = {
            "raw_score": raw_score,
            "deterministic": det["score"],
            "cua": ux,
            "progress_md": float(report["progress"]["ok"]),
            **{f"family/{k}": v for k, v in det["families"].items()},
            **cua_scores,
        }
        reward = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
        metrics = {**raw_scores, "reward": reward, "seconds": round(time.time() - t0)}
        (OUTPUT / "report.json").write_text(json.dumps(report, indent=1))
        (OUTPUT / "metrics.json").write_text(json.dumps(metrics, indent=1))
        (OUTPUT / "raw_scores.json").write_text(
            json.dumps(raw_scores, allow_nan=False) + "\n"
        )
        with open(RESERVE, "r+b") as f:
            f.write(json.dumps({"reward": reward}).encode().ljust(4096, b" "))
        RESERVE.rename(OUTPUT / "reward.json")
        print(json.dumps(metrics))
        return 0
    except Exception as e:  # noqa: BLE001
        report["error"] = f"{type(e).__name__}: {e}"
        for name in ("raw_scores.json", "reward.json", "reward.txt", ".reward.reserve"):
            (OUTPUT / name).unlink(missing_ok=True)
        (OUTPUT / "report.json").write_text(json.dumps(report, indent=1))
        print(f"evaluation error: {report['error']}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
