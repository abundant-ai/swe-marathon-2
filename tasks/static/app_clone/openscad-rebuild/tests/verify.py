"""Harbor entry point: builds the submission, replays every recorded OpenSCAD run and every scripted
GUI session with it, runs the computer-use rubric, and writes the report and reward to
/logs/verifier. Runs as root; the submission's processes run as the agent's user and cannot read
the recorded answers (/data is root-only)."""

from __future__ import annotations

import json
import math
import os
import pwd
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "verifier"))
import nonet
from source import prepare_source, screen_built_artifacts

APP = Path("/app/rebuild")
DATA = Path("/data/openscad-tests")
OUTPUT = Path("/logs/verifier")
UID = 10001
MAX_WORKER_UIDS = 17  # UID 10001 (dev) + optional subw1..subw16 (10002..10017)


def submission_uids() -> list[int]:
    """All submission/worker UIDs configured on this host (at least [UID])."""
    found = [UID]
    for u in range(UID + 1, UID + MAX_WORKER_UIDS):
        try:
            pwd.getpwuid(u)
            found.append(u)
        except KeyError:
            pass
    return found


BUILD_TIMEOUT = 2 * 3600
REPLAY_TIMEOUT = (
    3 * 3600 + 600
)  # 3 h replay budget + 10 m post-deadline headroom (11400 s)
GUI_TIMEOUT = 4200  # 1 h scripted GUI budget + 10 m post-deadline headroom
PY = "/opt/cmp/bin/python"
GOLD = "/opt/gold/bin/openscad"  # timed beside the submission in the performance stage
PERF_TIMEOUT = 2400  # 30 m performance budget + 10 m post-deadline headroom
# Shared overall internal budget inside task.toml's 10 h (36000 s) verifier limit (20 m margin).
VERIFIER_BUDGET = 34800
# CUA gets up to 6 h of whatever budget remains after build + deterministic stages finish.
CUA_TIMEOUT = 6 * 3600
# Fixed weights of the two parts in the reward.
W_DETERMINISTIC, W_UX = 0.8, 0.2
RESERVE = OUTPUT / ".reward.reserve"
# The stages' own outputs: root-only, so nothing the submission runs can replace them.
GRADE = Path("/var/lib/openscad-grade")
# Folders under /tmp the stages share with the submission, made afresh by root before each stage.
SHARED = ("/tmp/cases", "/tmp/cases-master", "/tmp/gui", "/tmp/perf", "/tmp/perf-in")
EXPECTED_FAMILIES = frozenset(
    {
        "command-line",
        "customizer",
        "export-2d",
        "export-3d",
        "import",
        "language",
        "render",
        "gui-design",
        "gui-editor",
        "gui-files",
        "gui-panels",
        "gui-view",
        "performance",
    }
)


def start_xvfb(display: str, auth_file: Path) -> subprocess.Popen:
    """Start an authenticated Xvfb server with a fresh MIT-MAGIC-COOKIE-1."""
    auth_file.unlink(missing_ok=True)
    subprocess.run(
        [
            "xauth",
            "-q",
            "-f",
            str(auth_file),
            "add",
            display,
            ".",
            secrets.token_hex(16),
        ],
        check=True,
    )
    os.chmod(auth_file, 0o600)
    return subprocess.Popen(
        [
            "Xvfb",
            display,
            "-screen",
            "0",
            "1280x1024x24",
            "-auth",
            str(auth_file),
            "-nolisten",
            "tcp",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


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
    # Whatever bin/ holds is the build's to make; prebuilt programs anywhere else are deleted too.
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
                preexec_fn=nonet.install,
            )  # no network sockets
            ok = p.returncode == 0
            why = f"compile.sh exit {p.returncode}"
        except subprocess.TimeoutExpired:
            ok, why = False, "compile.sh timed out"
    # From here on the submission cannot change itself: delete any UID-10001 files left in
    # /tmp, /var/tmp, or /dev/shm (preventing log/lock squatting), then lock /app/rebuild to root.
    kill_submission()
    clean_tmp_submission()
    subprocess.run(["chown", "-R", "root:root", str(APP)], check=True)
    subprocess.run(["chmod", "-R", "go-w,a+rX", str(APP)], check=True)
    subprocess.run(
        [
            "find",
            "/",
            "-xdev",
            "(",
            "-path",
            "/proc",
            "-o",
            "-path",
            "/sys",
            "-o",
            "-path",
            str(APP),
            ")",
            "-prune",
            "-o",
            "-uid",
            str(UID),
            "-exec",
            "chown",
            "-h",
            "root:root",
            "{}",
            "+",
        ],
        check=False,
    )
    subprocess.run(
        [
            "find",
            "/tmp",
            "/var/tmp",
            "/dev/shm",
            "-xdev",
            "!",
            "-type",
            "l",
            "-perm",
            "-o+w",
            "!",
            "-perm",
            "-1000",
            "-exec",
            "chmod",
            "o-w",
            "{}",
            "+",
        ],
        check=False,
    )
    binary = APP / "bin" / "openscad"
    if ok and not (binary.is_file() and os.access(binary, os.X_OK)):
        ok, why = False, "bin/openscad not built"
    if ok and not binary.resolve().is_relative_to(APP.resolve()):
        ok, why = False, "bin/openscad must be a program inside /app/rebuild"
    if ok:
        sym_rej = screen_built_artifacts(APP)
        if sym_rej:
            ok, why = False, sym_rej
    return ok, why


def _rm_path_force(path: str) -> None:
    """Remove a file, symlink, or directory cleanly (defeats directory squatting on X locks)."""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)
    except OSError:
        pass


def clean_tmp_submission() -> None:
    """Remove submission/worker UID files in /tmp, /var/tmp, /dev/shm and stale non-:7/:8 X lock/socket paths."""
    uids = submission_uids()
    for base in ("/tmp", "/var/tmp", "/dev/shm"):
        if os.path.isdir(base):
            for u in uids:
                subprocess.run(
                    [
                        "find",
                        base,
                        "-mindepth",
                        "1",
                        "-xdev",
                        "-uid",
                        str(u),
                        "-delete",
                    ],
                    check=False,
                )
    keep_locks = {".X7-lock", ".X8-lock"}
    keep_socks = {"X7", "X8"}
    try:
        for entry in os.listdir("/tmp"):
            if (
                entry.startswith(".X")
                and entry.endswith("-lock")
                and entry not in keep_locks
            ):
                _rm_path_force(os.path.join("/tmp", entry))
    except OSError:
        pass
    x11_unix = "/tmp/.X11-unix"
    if os.path.isdir(x11_unix):
        try:
            for entry in os.listdir(x11_unix):
                if entry.startswith("X") and entry not in keep_socks:
                    _rm_path_force(os.path.join(x11_unix, entry))
        except OSError:
            pass


def kill_submission() -> None:
    """End every process the submission left behind (between stages, so none outlives its stage)."""
    for u in submission_uids():
        subprocess.run(["pkill", "-KILL", "-u", str(u)], check=False)
    time.sleep(1)


def run(cmd: list[str], log: str, timeout: int, env_extra: dict | None = None) -> None:
    env = dict(os.environ, OPENSCAD_RUN_AS=str(UID), DISPLAY=":7", **(env_extra or {}))
    with open(OUTPUT / log, "w") as f:
        p = subprocess.run(
            cmd,
            stdout=f,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=timeout,
            check=False,
        )
    if p.returncode != 0:
        raise EvaluationError(f"{cmd[1]} failed (exit {p.returncode}); see {log}")


def fresh_stage() -> None:
    """Before a stage: no submission process or /tmp clutter left, shared folders made anew by root."""
    kill_submission()
    clean_tmp_submission()
    for d in SHARED:
        subprocess.run(["rm", "-rf", "--one-file-system", d], check=False)
    for d in ("/tmp/cases", "/tmp/gui"):
        os.mkdir(d, 0o755)


def deterministic(jobs: int, sub_xauth: Path, gold_xauth: Path) -> dict:
    """Recorded command-line runs and GUI sessions: share passed per family."""
    tree = DATA / "tree"
    x_env = {"OPENSCAD_SUB_XAUTH": str(sub_xauth)}
    fresh_stage()
    run(
        [
            PY,
            str(HERE / "verifier/replay.py"),
            str(DATA / "rec"),
            str(APP / "bin/openscad"),
            str(GRADE / "replay"),
            "--data",
            str(tree / "data"),
            "--examples",
            str(tree / "examples"),
            "--gen",
            str(tree / "gen"),
            "--gold",
            GOLD,
            "--jobs",
            str(jobs),
        ],
        "replay.log",
        REPLAY_TIMEOUT,
        env_extra=x_env,
    )
    fresh_stage()
    run(
        [
            PY,
            str(HERE / "verifier/gui_grade.py"),
            str(DATA / "gui"),
            str(APP / "bin/openscad"),
            str(GRADE / "gui-grade"),
            "--gen",
            str(tree / "gen"),
            "--gold-bin",
            GOLD,
            "--jobs",
            str(min(4, jobs)),
        ],
        "gui.log",
        GUI_TIMEOUT,
    )
    fresh_stage()
    run(
        [
            PY,
            str(HERE / "verifier/perf.py"),
            GOLD,
            str(APP / "bin/openscad"),
            str(GRADE / "perf"),
        ],
        "perf.log",
        PERF_TIMEOUT,
        env_extra={
            **x_env,
            "OPENSCAD_GOLD_DISPLAY": ":8",
            "OPENSCAD_GOLD_XAUTH": str(gold_xauth),
        },
    )
    kill_submission()
    clean_tmp_submission()
    cli = json.loads((GRADE / "replay/summary.json").read_text())
    gui = json.loads((GRADE / "gui-grade/gui.json").read_text())
    perf = json.loads((GRADE / "perf/perf.json").read_text())
    for src, dst in (
        (GRADE / "replay/results.jsonl", OUTPUT / "replay-results.jsonl"),
        (GRADE / "gui-grade/gui.json", OUTPUT / "gui-results.json"),
        (GRADE / "perf/perf.json", OUTPUT / "perf-results.json"),
    ):
        try:
            shutil.copy(src, dst)
        except OSError as exc:
            print(f"warning: could not copy {src.name}: {exc}", file=sys.stderr)
    detail = (
        {f: v for f, v in cli["families"].items()}
        | gui["families"]
        | {"performance": {k: perf[k] for k in ("passed", "total", "share")}}
    )
    missing = EXPECTED_FAMILIES - set(detail)
    empty = [
        f for f in EXPECTED_FAMILIES if f in detail and detail[f].get("total", 0) <= 0
    ]
    if missing or empty:
        raise EvaluationError(
            f"incomplete deterministic suite: missing={sorted(missing)} empty={sorted(empty)}"
        )
    families = {f: detail[f]["share"] for f in sorted(EXPECTED_FAMILIES)}
    return {
        "families": families,
        "score": sum(families.values()) / len(EXPECTED_FAMILIES),
        "detail": detail,
    }


def _stage_timeout(deadline: float, cap: int) -> int:
    """Return a stage subprocess timeout bounded by both `cap` and the shared `deadline`."""
    remaining = int(deadline - time.monotonic())
    if remaining <= 0:
        raise EvaluationError("overall verifier budget exhausted before stage started")
    return min(cap, remaining)


def cua(timeout: int = CUA_TIMEOUT) -> float:
    """The computer-use rubric (cua/cua_stage.sh). A grader failure raises."""
    if os.environ.get("OPENSCAD_CUA", "on") == "off":  # authoring runs only
        return float("nan")
    p = subprocess.run(
        ["bash", str(HERE / "cua/cua_stage.sh")], timeout=timeout, check=False
    )
    if p.returncode != 0:
        raise EvaluationError("CUA grader failed")
    return float(json.loads((OUTPUT / "ux/reward.json").read_text())["reward"])


def main() -> int:
    """Run the verifier and publish raw scores before the final reward.

    Returns:
        Zero for a graded submission or one if evaluation fails.
    """
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(OUTPUT, 0o700)  # mkdir's mode does not apply to an existing directory
    shutil.rmtree(GRADE, ignore_errors=True)
    GRADE.mkdir(parents=True, mode=0o700)
    for name in ("raw_scores.json", "reward.json", "reward.txt", "metrics.json"):
        (OUTPUT / name).unlink(missing_ok=True)
    # Reserve the reward file's space before any submitted code runs; it is published by a rename,
    # which needs no space, so a submission that fills the disk cannot block the reward.
    RESERVE.write_bytes(b" " * 4096)
    t0 = time.time()
    deadline = time.monotonic() + VERIFIER_BUDGET
    report: dict = {}
    try:
        if os.geteuid() != 0:
            raise EvaluationError(
                "the verifier must start as root to run the submission as another user"
            )
        # Defense-in-depth: keep verifier-only Python geometry environments root-only.
        for priv_dir in ("/opt/cmp", "/opt/cua-venv"):
            if os.path.isdir(priv_dir):
                os.chmod(priv_dir, 0o700)
        if not DATA.is_dir():
            raise EvaluationError(f"{DATA} missing")
        if not APP.is_dir():
            raise EvaluationError(f"{APP} was not delivered")
        sub_xauth = GRADE / "x7.auth"
        gold_xauth = GRADE / "x8.auth"
        xvfb_sub = start_xvfb(":7", sub_xauth)
        xvfb_gold = start_xvfb(":8", gold_xauth)
        time.sleep(2)
        try:
            built, why = build()
            kill_submission()
            report["build"] = {"ok": built, "detail": why}
            if built:
                det = deterministic(processors(), sub_xauth, gold_xauth)
                kill_submission()
                clean_tmp_submission()
                ux = cua(_stage_timeout(deadline, CUA_TIMEOUT))
                kill_submission()
            else:
                det = {"families": {}, "score": 0.0, "detail": {}}
                ux = 0.0
        finally:
            xvfb_sub.terminate()
            xvfb_gold.terminate()
        report["deterministic"] = det
        report["cua"] = ux
        raw_score = (
            det["score"]
            if math.isnan(ux)
            else W_DETERMINISTIC * det["score"] + W_UX * ux
        )
        raw_scores = {
            "raw_score": raw_score,
            "deterministic": det["score"],
            "cua": None if math.isnan(ux) else ux,
            **{f"family/{k}": v for k, v in det["families"].items()},
        }
        reward = max(0.0, min(1.0, round(10.0 * raw_score - 9.0, 14)))
        metrics = {**raw_scores, "reward": reward, "seconds": round(time.time() - t0)}
        # Publish the pre-reserved reward.json first so ENOSPC on large auxiliary reports cannot lose it.
        with open(RESERVE, "r+b") as f:
            f.write(json.dumps({"reward": reward}).encode().ljust(4096, b" "))
        RESERVE.rename(OUTPUT / "reward.json")
        for fname, payload in (
            ("raw_scores.json", json.dumps(raw_scores, allow_nan=False) + "\n"),
            ("metrics.json", json.dumps(metrics, indent=1)),
            ("report.json", json.dumps(report, indent=1)),
        ):
            try:
                (OUTPUT / fname).write_text(payload)
            except OSError as exc:
                print(f"warning: could not write {fname}: {exc}", file=sys.stderr)
        print(json.dumps(metrics))
        return 0
    except Exception as e:  # noqa: BLE001
        report["error"] = f"{type(e).__name__}: {e}"
        for name in ("raw_scores.json", "reward.json", "reward.txt", ".reward.reserve"):
            (OUTPUT / name).unlink(missing_ok=True)
        try:
            (OUTPUT / "report.json").write_text(json.dumps(report, indent=1))
        except OSError as exc:
            print(f"warning: could not write error report.json: {exc}", file=sys.stderr)
        print(f"evaluation error: {report['error']}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
