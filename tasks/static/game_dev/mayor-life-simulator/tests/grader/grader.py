#!/usr/bin/env python3
"""Whole-game verifier with a customer-format rubric (tests/rubric.json) and an LLM judge for the Subjective criteria.

Layout (shared verifier mode, see ../test.sh):
  $TASK_DIR/cases.json        sessions (scripted real-input playthroughs) + cases (assertions over one session segment)
  $TASK_DIR/../rubric.json    criteria R01..: each lists the case ids (`checks`) it is scored from, or a `judge` spec
  $TASK_DIR/brief/            root-only copy of the design brief (judge context; the agent-writable /workspace/brief is never read)
  $TASK_DIR/plugins/GameObserve  the verifier's own GameObserve source, replaces the start project's copy
  $START_DIR / $SUBMISSION_DIR   pristine empty project / agent's project

Scoring (customer spec 6.2), nothing else (no caps, thresholds or bucket weights):
  Score = max(0, (sum_P s_i*w_i + sum_N h_j*w_j) / sum_P w_i)
  - Objective criterion: frac = passed / total over the assertions of its `checks` cases (penalty: failed / total, counting only
    assertions of sessions that actually ran). binary: s = 1 iff frac == 1 (penalty: h = 1 iff any failed); gradient: nearest of
    {0, .25, .5, .75, 1} (ties round down); with the rubric option `"level_rule": "floor"` a positive gradient criterion scores the highest
    of {0, .25, .5, .75, 1} that is <= frac (1 needs every assertion; penalties keep the nearest level). Optional `requires`: case ids
    that must fully pass, else s = 0.
  - Subjective criterion: the judge model picks one level from the criterion's anchors, given the brief excerpt and a sequence of
    screenshots captured by the sessions. Fewer than 2 non-blank captures -> s = 0 without a model call.
  - A project that fails to build (while the pristine start project builds, checked as a canary) is an agent defect: no session
    runs, every positive criterion is 0, no penalty is triggered. If the pristine project does not build either: infrastructure error.
  - Penalties need evidence: a stability assertion whose session left no summary (error count unknown) is not counted for a
    penalty (and fails for a positive criterion); a crash or timeout is evidence by itself.
The agent's code never runs as root: the project is built (UnrealBuildTool runs the agent's *.Build.cs / *.Target.cs) and every
Unreal session is played as the unprivileged `ue` user, which can neither read nor write the grader, judge, cases or tools
(tests/test.sh locks them to root) and cannot read this process's environment; screenshots the game wrote are only used if they
are regular PNG files.
Before the scored sessions, an untimed warm-up launches the built game once per distinct map the sessions use (default boot map
first), WARMUP_FRAMES simulated frames each, at most WARMUP_TOTAL_S wall seconds in total; its result is never scored and any
save game it writes (Saved/SaveGames) is deleted before the first scored session.

Outputs ($VERIFIER_OUT = /logs/verifier): reward.json {"reward": x}, reward.txt, reward-details.json, breakdown.json, report/,
judge/ (prompt, image list, raw response per Subjective criterion; mirrored to /logs/artifacts/judge/).
Infrastructure failures (grader exception, Unreal unable to start a pristine project, judge unreachable after retries, invalid
rubric) exit non-zero and write NO reward.
"""

import base64
import bisect
import copy as _audit_copy
import glob
import hashlib
import json
import math
import os
import pickle as _audit_pickle
import random
import re
import shutil
import stat as _audit_stat
import subprocess
import sys
import threading as _audit_threading
import time
from operator import is_ as _memo_is

# ---- secrets: judge credentials live only in this (root) process. They are removed from os.environ before anything is launched,
# so no child (UnrealBuildTool running the agent's Build.cs files, Unreal sessions as `ue`, ImageMagick) ever inherits them.
SECRET_VARS = [
    "OPENAI_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_API_VERSION",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "OPENAI_BASE_URL",
    "ANTHROPIC_BASE_URL",
]
SECRETS = {k: os.environ.pop(k) for k in SECRET_VARS if os.environ.get(k)}
for k in SECRET_VARS:
    os.environ.pop(k, None)

UE = os.environ.get("UE_ROOT", "/opt/unreal")
TASK = os.environ.get("TASK_DIR", "/opt/task")
SUB = os.environ.get("SUBMISSION_DIR", "/logs/artifacts/submission")
OUTD = os.environ.get("VERIFIER_OUT", "/logs/verifier")
ARTD = os.environ.get("ARTIFACTS_OUT", "/logs/artifacts")
WORK = os.environ.get("VERIFIER_WORK", "/tmp/verify")
UE_PLAYTEST = os.environ.get("UE_PLAYTEST", "/usr/local/bin/ue-playtest")
RUBRIC = os.environ.get(
    "RUBRIC", os.path.join(os.path.dirname(os.path.abspath(TASK)), "rubric.json")
)
PROJECT_NAME = "Submission"
WRITABLE = ["Content", "Source", "Config", "Plugins"]
PROTECTED_PLUGINS = ["GameObserve"]
REPORT = os.path.join(OUTD, "report")
LEVELS = ["1", "0.75", "0.5", "0.25", "0"]
WEIGHTS = {10, 7, 3, -3, -7, -10}
# Untimed warm-up before the scored sessions (first-run shader/DDC compilation); never scored, failures ignored.
WARMUP_TOTAL_S = 600  # wall-clock budget for the whole warm-up
WARMUP_LAUNCH_S = 240  # cap per launch
WARMUP_FRAMES = 300  # simulated frames per launch (10 s at the fixed 30 fps)
DIMENSIONS = {
    "Completeness",
    "Playability",
    "Requirements alignment",
    "Aesthetics and presentation quality",
    "Game design and experience",
    "Engineering and runtime quality",
}


NO_STABILITY_EVIDENCE = (
    "no session summary: error count unknown (not counted for a penalty)"
)


class InfraError(Exception):
    """Scoring could not be completed for a reason that is not the agent's: no reward may be written."""


def log(*a):
    print("[grader]", *a, flush=True)


# UnrealBuildTool on UE 5.8 under gVisor (Modal GPU sandboxes): UBA process detouring (LD_PRELOAD) can kill the sandbox right
# after the link step. bAllowUBAExecutor=false keeps the UBA executor but turns detouring off. The agent image sets the same
# variable; it is forced here too so every verifier build and Unreal launch (also via runuser) uses it.
UBT_ENV = {"UnrealBuildTool_BuildConfiguration__bAllowUBAExecutor": "false"}


def child_env():
    e = {k: v for k, v in os.environ.items() if k not in SECRET_VARS}
    e.update(UBT_ENV)
    return e


# ---------------------------------------------------------------- rubric
def load_rubric(path, case_ids):
    try:
        r = json.load(open(path))
    except Exception as e:
        raise InfraError(f"rubric unreadable: {e!r}")
    crit = r["criteria"] if isinstance(r, dict) else r
    errs, ids, pos, neg, n10 = [], set(), 0, 0, 0
    global LEVEL_RULE
    LEVEL_RULE = (r.get("level_rule") if isinstance(r, dict) else None) or "nearest"
    if LEVEL_RULE not in ("nearest", "floor"):
        errs.append(f"level_rule {LEVEL_RULE!r}")
    for i, c in enumerate(crit):
        cid = c.get("id")
        if cid != f"R{i + 1:02d}":
            errs.append(f"id {cid} out of order")
        if cid in ids:
            errs.append(f"duplicate {cid}")
        ids.add(cid)
        for k in (
            "description",
            "dimension",
            "criterion_type",
            "criterion_necessity",
            "type",
            "weight",
        ):
            if k not in c:
                errs.append(f"{cid} missing {k}")
        if c.get("dimension") not in DIMENSIONS:
            errs.append(f"{cid} dimension")
        if c.get("criterion_type") not in ("Objective", "Subjective"):
            errs.append(f"{cid} criterion_type")
        if c.get("criterion_necessity") not in ("Explicit", "Implicit"):
            errs.append(f"{cid} criterion_necessity")
        if c.get("weight") not in WEIGHTS:
            errs.append(f"{cid} weight")
        if c.get("type") == "gradient":
            if sorted((c.get("levels") or {}).keys()) != sorted(LEVELS):
                errs.append(f"{cid} levels")
        elif c.get("type") == "binary":
            if "levels" in c:
                errs.append(f"{cid} binary with levels")
        else:
            errs.append(f"{cid} type")
        if c.get("criterion_type") == "Subjective":
            if not c.get("judge") or c.get("type") != "gradient":
                errs.append(f"{cid} subjective needs judge + gradient")
        else:
            for x in c.get("checks", []) + c.get("requires", []):
                if x not in case_ids:
                    errs.append(f"{cid} unknown check {x}")
            if not c.get("checks"):
                errs.append(f"{cid} no checks")
        w = c.get("weight", 0)
        if w > 0:
            pos += w
        else:
            neg += -w
        if w == 10:
            n10 += 1
    if n10 < 2:
        errs.append("fewer than 2 core +10 criteria")
    if neg == 0:
        errs.append("no penalty criterion")
    if not neg < 0.5 * pos:
        errs.append(f"penalty sum {neg} >= 50% of {pos}")
    if any(c.get("criterion_type") == "Subjective" for c in crit):
        import judge as J  # reference images of the original game for the judged criteria (judge.require_refs)

        errs += J.validate_refs(crit, TASK, log)
    if errs:
        raise InfraError("invalid rubric: " + "; ".join(errs))
    return crit


def nearest_level(f):
    return math.floor(f * 4 + 0.5 - 1e-9) / 4.0


# Optional top-level rubric option "level_rule": "nearest" (default) | "floor". With "floor" a POSITIVE gradient Objective criterion
# scores the highest level of {0, .25, .5, .75, 1} that is <= its fraction of passed assertions (1.0 only when every assertion passes);
# penalty criteria keep the nearest level of their fraction of failed assertions; Subjective criteria are unaffected. Set by load_rubric.
LEVEL_RULE = "nearest"


def floor_level(f):
    return math.floor(f * 4 + 1e-9) / 4.0


# ---------------------------------------------------------------- project
SUBMISSION_TOTAL_CAP = (
    192 * 1024**3
)  # v29.3.1 (was 20 GiB in v29.2): bytes copied from the submission's writable paths (then stop; scored as delivered)
SUBMISSION_DISK_RESERVE = (
    40 * 1024**3
)  # v29.3.1: free disk kept after the copy for the build, engine caches (DDC, Zen, ~/.config) and sessions
SUBMISSION_DISK_FLOOR = (
    8 * 1024**3
)  # v29.3.1: the disk limit never goes below this (a small project is always copied; disk-full is still caught)
SUBMISSION_FILE_CAP = 4 * 1024**3  # v29.2: a larger single file is skipped


def assemble(sub_dir, work):
    """Fresh copy of the start project + the submission's writable paths (clean replay)."""
    if os.path.exists(work):
        shutil.rmtree(work)
    dst = os.path.join(work, PROJECT_NAME)
    start = os.environ.get("START_DIR", os.path.join(TASK, "start", PROJECT_NAME))
    os.makedirs(work, exist_ok=True)
    subprocess.run(["cp", "-al", start, dst], check=True)
    for p in PROTECTED_PLUGINS:
        own = os.path.join(TASK, "plugins", p)
        if os.path.isdir(own):
            shutil.rmtree(os.path.join(dst, "Plugins", p), ignore_errors=True)
            shutil.copytree(own, os.path.join(dst, "Plugins", p))
    if sub_dir is None:
        return os.path.join(dst, f"{PROJECT_NAME}.uproject")
    sub = (
        sub_dir
        if os.path.isdir(os.path.join(sub_dir, "Content"))
        else os.path.join(sub_dir, PROJECT_NAME)
    )
    copied = 0
    capped = False  # v29.2: regular files only (a FIFO/socket/device would block or fail copy2), byte caps
    # v29.3.1: never copy more than the verifier disk can hold next to the build: limit = min(total cap, max(floor, free - reserve))
    limit = SUBMISSION_TOTAL_CAP
    limit_reason = f"the {SUBMISSION_TOTAL_CAP} byte total copy cap"
    try:
        free = shutil.disk_usage(work).free
    except OSError:
        free = None
    if (
        free is not None
        and max(SUBMISSION_DISK_FLOOR, free - SUBMISSION_DISK_RESERVE) < limit
    ):
        limit = max(SUBMISSION_DISK_FLOOR, free - SUBMISSION_DISK_RESERVE)
        limit_reason = f"the verifier disk ({free} bytes free, {SUBMISSION_DISK_RESERVE} kept for the build and sessions)"
    log(
        f"submission copy: {free} bytes free on the verifier disk, copy limit {limit} bytes"
    )
    for d in WRITABLE:
        s = os.path.join(sub, d)
        if capped or not os.path.isdir(s):
            continue
        for root, dirs, files in os.walk(s):
            if capped:
                break
            dirs[:] = [
                x
                for x in dirs
                if x not in ("Binaries", "Intermediate", "Saved", "DerivedDataCache")
            ]
            rel = os.path.relpath(root, sub)
            if d == "Plugins" and any(
                rel.startswith(f"Plugins/{p}") for p in PROTECTED_PLUGINS
            ):
                continue
            for f in files:
                if f.endswith((".so", ".dll", ".exe", ".pak", ".dylib")):
                    continue
                sp = os.path.join(root, f)
                if os.path.islink(sp):
                    continue
                st = os.lstat(sp)
                if not _audit_stat.S_ISREG(st.st_mode):
                    log(
                        f"AGENT DEFECT: skipped non-regular file {os.path.join(rel, f)}"
                    )
                    continue
                if st.st_size > SUBMISSION_FILE_CAP:
                    log(
                        f"AGENT DEFECT: skipped file over the {SUBMISSION_FILE_CAP} byte per-file cap {os.path.join(rel, f)} ({st.st_size} bytes)"
                    )
                    continue
                if copied + st.st_size > limit:
                    log(
                        f"AGENT DEFECT: submission exceeds {limit_reason} at {os.path.join(rel, f)}; no further files copied"
                    )
                    capped = True
                    break
                copied += st.st_size
                os.makedirs(os.path.join(dst, rel), exist_ok=True)
                tp = os.path.join(dst, rel, f)
                if os.path.lexists(tp):
                    os.remove(tp)
                try:
                    shutil.copy2(sp, tp)
                except OSError as e:  # v29.3.1: disk full while copying: stop cleanly, scored as delivered (agent defect), never a crash
                    if e.errno != 28:
                        raise
                    try:
                        os.remove(tp)
                    except OSError:
                        pass
                    log(
                        f"AGENT DEFECT: the verifier disk is full at {os.path.join(rel, f)} after {copied - st.st_size} bytes; no further files copied"
                    )
                    capped = True
                    break
    up = os.path.join(sub, f"{PROJECT_NAME}.uproject")
    if os.path.isfile(up):
        try:
            j = json.load(open(up))
        except Exception:
            j = None
            log(
                "AGENT DEFECT: submission .uproject is not valid JSON; the start project's is used"
            )
        if isinstance(j, dict):
            base = json.load(open(os.path.join(dst, f"{PROJECT_NAME}.uproject")))
            base["Modules"] = j.get("Modules", base.get("Modules", []))
            names = {p.get("Name") for p in j.get("Plugins", []) if isinstance(p, dict)}
            base["Plugins"] = [
                p for p in j.get("Plugins", []) if isinstance(p, dict)
            ] + [
                p
                for p in base.get("Plugins", [])
                if p["Name"] in PROTECTED_PLUGINS and p["Name"] not in names
            ]
            for p in base["Plugins"]:
                if p.get("Name") in PROTECTED_PLUGINS:
                    p["Enabled"] = True
            up_dst = os.path.join(dst, f"{PROJECT_NAME}.uproject")
            os.remove(up_dst)
            json.dump(base, open(up_dst, "w"), indent="\t")
    return os.path.join(dst, f"{PROJECT_NAME}.uproject")


GAME_USER = "ue"  # default unchanged; scheduler worker sets a dedicated identity
LANE_ENGINE_ARGS = ()  # opt-in filesystem DDC isolation arguments


def as_game_user(cmd):
    """Run `cmd` as GAME_USER when the grader is root (HOME set to that user's home; the rest of child_env() is kept, including
    TMPDIR and the UBA variable)."""
    if os.geteuid() != 0:
        return cmd
    return [
        "runuser",
        "-u",
        GAME_USER,
        "--",
        "env",
        f"HOME={os.path.expanduser('~' + GAME_USER)}",
    ] + cmd


def build(uproject, logname="build.log"):
    """Builds the editor target as GAME_USER: UnrealBuildTool compiles and runs the agent's *.Build.cs / *.Target.cs, so the build
    must not run as root (it could otherwise rewrite the grader, judge or tools, or read the judge credentials)."""
    script = f"{UE}/Engine/Build/BatchFiles/Linux/Build.sh"
    if not os.path.isfile(script):
        raise InfraError(f"engine build script missing: {script}")
    src = os.path.join(os.path.dirname(uproject), "Source")
    targets = [
        f[:-10]
        for f in (os.listdir(src) if os.path.isdir(src) else [])
        if f.endswith("Editor.Target.cs")
    ]
    target = targets[0] if targets else "UnrealEditor"
    if (
        os.geteuid() == 0
    ):  # the work dir (project + its build outputs) belongs to the game user
        subprocess.run(
            [
                "chown",
                "-R",
                f"{GAME_USER}:{GAME_USER}",
                os.path.dirname(os.path.dirname(uproject)),
            ],
            capture_output=True,
        )
    cmd = as_game_user(
        [
            "bash",
            script,
            target,
            "Linux",
            "Development",
            f"-Project={uproject}",
            "-WaitMutex",
        ]
    )
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=5400, env=child_env()
        )
        out, rc = p.stdout[-200000:] + p.stderr[-50000:], p.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (
            f"build timed out after 5400 s\n{(e.stdout or '')[-100000:] if isinstance(e.stdout, str) else ''}",
            -9,
        )
    kill_ue()  # nothing the build started keeps running
    open(os.path.join(REPORT, logname), "w").write(out)
    return rc == 0


def _asset_not_ready_policy(owner):
    value = (owner or {}).get("asset_not_ready_policy", "infra")
    if type(value) is not str or value not in ("infra", "missing_capture"):
        raise InfraError("asset_not_ready_policy must be 'infra' or 'missing_capture'")
    return value


def _configure_asset_policies(cases):
    """Resolve session > case binding > execution; absent/default adds no fields."""
    if "asset_not_ready_policy" in cases:
        raise InfraError(
            "asset_not_ready_policy belongs on a session/case or execution"
        )
    default = _asset_not_ready_policy(cases.get("execution"))
    sessions = {"gate": cases.get("gate", {})}
    sessions.update({s["id"]: s for s in cases.get("sessions", [])})
    bindings = {}
    for case in cases.get("cases", []):
        _asset_not_ready_policy(case)
        if "asset_not_ready_policy" in case:
            sid = case.get("session")
            if sid not in sessions:
                raise InfraError("asset_not_ready_policy case needs a declared session")
            bindings.setdefault(sid, set()).add(case["asset_not_ready_policy"])
    for sid, session in sessions.items():
        _asset_not_ready_policy(session)
        for part in session.get("segments", []):
            _asset_not_ready_policy(part)
        choices = bindings.get(sid, set())
        if "asset_not_ready_policy" in session:
            policy = session["asset_not_ready_policy"]
        elif len(choices) > 1:
            raise InfraError(
                "conflicting case asset_not_ready_policy values require an explicit session policy"
            )
        else:
            policy = next(iter(choices), default)
        if policy == "missing_capture":
            session["asset_not_ready_policy"] = policy
    return cases


def _asset_capture_failure(row):
    """Only the native photograph-readiness failure shape, never a report claim."""
    name = row.get("name") if isinstance(row, dict) else None
    return (
        isinstance(row, dict)
        and row.get("t") == "probe"
        and row.get("src") == "bot"
        and row.get("step") == "capture_failure"
        and row.get("reason") == "asset_not_ready"
        and row.get("ok") is False
        and not row.get("probe")
        and type(row.get("frame")) is int
        and row["frame"] >= 0
        and isinstance(name, str)
        and bool(name)
        and not os.path.isabs(name)
        and ".." not in name.split("/")
        and "\\" not in name
        and "\x00" not in name
        and (
            "ms" not in row
            or _num(row["ms"])
            and math.isfinite(row["ms"])
            and row["ms"] >= 0
        )
    )


def _asset_observer_unavailable(summ):
    failures = summ.get("observer_failures")
    if summ.get("asset_not_ready_policy") != "missing_capture":
        return bool(failures)
    return bool(failures) and (
        not isinstance(failures, list)
        or any(not _asset_capture_failure(r) for r in failures)
    )


def _apply_asset_capture_policy(case, rows, summ, outdir):
    """Retain raw failures, remove failed PNGs, and leave all other faults fatal."""
    if _asset_not_ready_policy(case) != "missing_capture":
        # A native summary cannot opt a session into hidden grading policy.
        summ.pop("asset_not_ready_policy", None)
        return
    summ["asset_not_ready_policy"] = "missing_capture"
    failures = [
        r for r in rows if r.get("t") == "probe" and r.get("step") == "capture_failure"
    ]
    if any(
        not _asset_capture_failure(r) for r in failures
    ) or _asset_observer_unavailable(summ):
        raise InfraError(
            "observer capture failure outside asset_not_ready missing-capture policy"
        )
    previous = summ.get("missing_captures", [])
    if not isinstance(previous, list) or any(
        not isinstance(record, dict) for record in previous
    ):
        raise InfraError("invalid missing-capture summary")
    records = list(previous)
    removed = False
    for row in failures:
        record = {
            "shot": row["name"],
            "frame": row["frame"],
            "reason": "asset_not_ready",
        }
        if "ms" in row:
            record["ms"] = row["ms"]
        if not any(
            all(existing.get(k) == record.get(k) for k in ("shot", "frame", "ms"))
            for existing in records
        ):
            records.append(record)
        root = os.path.join(outdir, "shots")
        current = root
        if os.path.islink(root):
            raise InfraError("missing capture shots directory is a symlink")
        for part in row["name"].split("/")[:-1]:
            current = os.path.join(current, part)
            if os.path.islink(current):
                raise InfraError("missing capture parent directory is a symlink")
        path = os.path.join(root, row["name"] + ".png")
        if os.path.lexists(path):
            if os.path.isdir(path) and not os.path.islink(path):
                raise InfraError("missing capture PNG is a directory")
            os.unlink(path)
            removed = True
    summ["missing_captures"] = records
    if summ.get("failure_attribution") == {
        "kind": "bot_failed",
        "reason": "observer asset readiness budget exhausted",
    }:
        summ.pop("failure_attribution")
    if removed:
        lock_evidence(outdir)


def playtest(uproject, case, outdir, nullrhi):
    """One rendered session; a session that crashes is re-run once from scratch (absorbs rare engine/driver crashes; a game that
    crashes deterministically still crashes twice)."""
    start = _retry_save_checkpoint(uproject) if _RETRY_RESTORES_SAVES else None
    rows, summ = _playtest_once(uproject, case, outdir, nullrhi)
    if summ.get("crashed") or not summ:
        log(
            "session crashed, retrying once:",
            case.get("id"),
            (summ.get("first_errors") or [""])[0][:160],
        )
        if os.path.isdir(outdir):
            shutil.move(outdir, outdir + "_crash1")
        _budget_build_loss("crash_retry_relaunch", outdir)
        restored = _retry_restore_saves(uproject, start) if start is not None else None
        rows, summ = _playtest_once(uproject, case, outdir, nullrhi)
        summ["retried_after_crash"] = True
        if restored is not None:
            summ["retry_save_restore"] = restored
    return rows, summ


# v29.2 opt-in (execution.retry_restores_saves): verifier-only state, never placed in native arguments.
_RETRY_RESTORES_SAVES = False


def _retry_restores_saves(execution):
    if execution is None or "retry_restores_saves" not in execution:
        return False
    if type(execution["retry_restores_saves"]) is not bool:
        raise InfraError("execution.retry_restores_saves must be a boolean")
    return execution["retry_restores_saves"]


def _execution_session_report(summary):
    """reward-details .execution.sessions.<sid> (reporting only, no score effect). With execution.retry_restores_saves true,
    every session also reports whether playtest() relaunched it after a crash (or an empty summary) and the crashed attempts
    before that retry (0/1), plus retry_save_restore when present. Absent or false: exactly the v29.1 keys."""
    report = {
        key: value
        for key, value in summary.items()
        if key
        in (
            "execution_unavailable",
            "budget_timeout",
            "budget_cap",
            "failure_attribution",
        )
    }
    if _RETRY_RESTORES_SAVES:
        retried = summary.get("retried_after_crash") is True
        report.update(retried_after_crash=retried, crash_attempts=1 if retried else 0)
        if "retry_save_restore" in summary:
            report["retry_save_restore"] = summary["retry_save_restore"]
    return report


def _retry_save_checkpoint(uproject):
    """Root-side copy of the SaveGames state a session's first attempt starts from (absent, cleared or a baseline)."""
    saved = _save_root(uproject)
    try:
        if os.path.islink(os.path.dirname(saved)):
            raise ValueError("Saved directory is a symlink")
        if not os.path.lexists(saved):
            return {"absent": True}
        checkpoint = os.path.join(
            OUTD, "retry-save-checkpoints", _sched_uuid.uuid4().hex
        )
        os.makedirs(os.path.dirname(checkpoint), mode=0o700, exist_ok=True)
        manifest = _checkpoint_saves(uproject, checkpoint)
        mtimes = {
            rel: v[1]
            for rel, v in snapshot_savegames(uproject).items()
            if rel in manifest
        }
        return {"checkpoint": checkpoint, "manifest": manifest, "mtimes": mtimes}
    except (OSError, ValueError) as e:
        return {"error": str(e)}


def _retry_restore_saves(uproject, start):
    """Before a crash retry: put SaveGames back to exactly the first attempt's start state (bytes and mtimes)."""
    saved = _save_root(uproject)
    try:
        if start.get("error"):
            raise ValueError(start["error"])
        if os.path.islink(os.path.dirname(saved)):
            raise ValueError("Saved directory is a symlink")
        if start.get("absent"):
            _clear(saved)
            return {"restored": True, "files": 0, "absent": True}
        _restore_saves(uproject, start["checkpoint"], start["manifest"])
        for rel, mtime in start["mtimes"].items():
            os.utime(os.path.join(saved, rel), (mtime, mtime), follow_symlinks=False)
        return {"restored": True, "files": len(start["manifest"])}
    except (OSError, ValueError) as e:
        log("crash retry save restore failed:", e)
        return {"restored": False, "reason": str(e)}


def kill_ue():
    """Stop every process of the game user: freeze then kill, in rounds, so a forking process cannot outlive the sweep."""
    for _ in range(5):
        if (
            subprocess.run(["pgrep", "-u", GAME_USER], capture_output=True).returncode
            != 0
        ):
            return
        subprocess.run(["pkill", "-STOP", "-u", GAME_USER], capture_output=True)
        subprocess.run(["pkill", "-9", "-u", GAME_USER], capture_output=True)
        time.sleep(0.5)


def lock_evidence(outdir):
    """After a session's game processes are gone: the session output (observe.jsonl, summary.json, shots/) becomes root-owned and
    read-only for everyone else, so no later game process (a later session, the build, a leftover helper) can rewrite it, and a
    sha256 manifest of what was read is kept beside it. It cannot protect against the game's own process forging its live output
    while it runs (GameObserve and the screenshots are produced inside that process)."""
    if os.geteuid() != 0 or not os.path.isdir(outdir):
        return
    subprocess.run(["chown", "-R", "-h", "root:root", outdir], capture_output=True)
    subprocess.run(["chmod", "-R", "go-w", outdir], capture_output=True)
    man = {}
    for d, _, fs in os.walk(outdir):
        for f in fs:
            p = os.path.join(d, f)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                for b in iter(lambda: fh.read(1 << 20), b""):
                    h.update(b)
            man[os.path.relpath(p, outdir)] = h.hexdigest()
    _atomic_json(os.path.join(outdir, "evidence.sha256.json"), man)


def snapshot_savegames(uproject):
    """{relative path: [size, mtime, sha256]} of every file under the project's Saved/SaveGames (grader-side, outside the game)."""
    d = os.path.join(os.path.dirname(uproject), "Saved", "SaveGames")
    out = {}
    for root, _, files in os.walk(d):
        for f in files:
            p = os.path.join(root, f)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            try:
                st = os.stat(p)
                h = hashlib.sha256()
                with open(p, "rb") as fh:
                    for b in iter(lambda: fh.read(1 << 20), b""):
                        h.update(b)
                out[os.path.relpath(p, d)] = [st.st_size, st.st_mtime, h.hexdigest()]
            except OSError:
                pass
    return out


def classify_session_exit(summ, rows, returncode, hard_timeout=False):
    """A clean harness exit requires an end row; timeouts retain their own attribution."""
    summ = dict(summ)
    if hard_timeout:
        summ.update(timed_out=True, hard_timeout=True)
    reasons = []
    if not summ.get("timed_out"):
        for label, code in (("playtest", returncode), ("game", summ.get("exit_code"))):
            if code is not None and code != 0:
                reasons.append(f"{label} exit code {code}")
        if not any(r.get("t") == "end" for r in rows):
            reasons.append("missing observe end row")
    if reasons:
        summ["crashed"] = True
        summ["crash_reasons"] = reasons
        summ["first_errors"] = list(summ.get("first_errors") or []) + reasons
    return summ


def _playtest_once(uproject, case, outdir, nullrhi):
    _asset_not_ready_policy(case)
    trace = os.path.join(outdir, "trace.json")
    os.makedirs(outdir, exist_ok=True)
    work = os.path.dirname(os.path.dirname(uproject))
    saves_before = snapshot_savegames(uproject)
    if os.geteuid() == 0:
        subprocess.run(
            ["chown", "-R"]
            + (["-h"] if LANE_ENGINE_ARGS else [])
            + [f"{GAME_USER}:{GAME_USER}", outdir, work],
            capture_output=True,
        )
    steps = case["trace"]
    if case.get("completion_audit") or case.get("completion"):
        steps = [{"completion": True}] + list(steps)
    json.dump(steps, open(trace, "w"))
    cmd = [
        UE_PLAYTEST,
        "--project",
        uproject,
        "--trace",
        trace,
        "--out",
        outdir,
        "--max-seconds",
        str(case.get("max_seconds", 900)),
    ]
    if case.get("map"):
        cmd += ["--map", case["map"]]
    # Generic plugin source has no game-specific watch defaults. Preserve the old bit ordering explicitly.
    tags = [
        "Enemy",
        "Ally",
        "Kaiju",
        "Passenger",
        "Taxi",
        "TaxiDestination",
        "Base",
        "Captive",
    ]
    for tag in case.get("observe_tags", []):
        if tag not in tags:
            tags.append(tag)
    extra = ["-GameObserveTags=" + ",".join(tags)]
    extra.extend(LANE_ENGINE_ARGS)
    if "asset_wait_budget_s" in case:
        limit = case["asset_wait_budget_s"]
        if not _num(limit) or not math.isfinite(limit) or limit <= 0:
            raise InfraError("invalid asset wait budget")
        extra.append(f"-GameAssetWaitBudget={limit}")
    if "asset_settle_frames" in case:
        frames = case["asset_settle_frames"]
        if type(frames) is not int or not 0 <= frames <= 300:
            raise InfraError("invalid asset settle frames: expected integer 0..300")
        extra.append(f"-GameAssetSettleFrames={frames}")
    if case.get("scenario"):
        sp = os.path.join(outdir, "scenario.json")
        json.dump(case["scenario"], open(sp, "w"))
        extra.append(f"-GameScenario={sp}")
    cmd += ["--extra=" + " ".join(extra)]
    if nullrhi:
        cmd.append("--nullrhi")
    cmd = as_game_user(cmd)
    completion = bool(
        case.get("completion_audit")
        or case.get("completion")
        or any(st.get("completion") for st in steps if isinstance(st, dict))
    )
    watcher = (
        RootSaveWatcher(uproject, **case.get("save_watch_options", {}))
        if completion and case.get("save_watch", True)
        else None
    )
    if watcher:
        watcher.__enter__()
    timed_out_hard = False
    returncode = None
    budget_stop = None
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=case.get("max_seconds", 900) + 120,
            env=child_env(),
        )
        returncode = result.returncode
    except subprocess.TimeoutExpired:
        timed_out_hard = True
    except VerifierBudgetUnavailable as e:
        budget_stop = e
    finally:
        kill_ue()
        if watcher:
            watcher.__exit__(None, None, None)
    save_witnesses = watcher.result() if watcher else None
    if save_witnesses is not None:
        _atomic_json(os.path.join(outdir, "save_witnesses.json"), save_witnesses)
    save_snap = {"before": saves_before, "after": snapshot_savegames(uproject)}
    try:
        _atomic_json(os.path.join(outdir, "save_snapshot.json"), save_snap)
    except OSError:
        pass
    lock_evidence(outdir)
    rows = []
    p = os.path.join(outdir, "observe.jsonl")
    if os.path.exists(p):
        for line in open(p, errors="replace"):
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    sp = os.path.join(outdir, "summary.json")
    summ = {}
    if os.path.exists(sp):
        try:
            summ = json.load(open(sp))
        except Exception:
            summ = {}
    budget_limited = budget_stop is not None or (
        case.get("_budget_cap_applied") and (timed_out_hard or summ.get("timed_out"))
    )
    if budget_limited:
        summ = dict(
            summ,
            execution_unavailable=True,
            budget_timeout=True,
            failure_attribution={
                "kind": "bot_failed",
                "reason": "verifier global wall budget stopped session",
            },
        )
        summ.pop("timed_out", None)
        summ.pop("hard_timeout", None)
    else:
        summ = classify_session_exit(summ, rows, returncode, timed_out_hard)
        if summ.get("timed_out"):
            _budget_build_loss("own_session_limit", outdir)
    if summ:
        summ["save_snapshot"] = save_snap
    if save_witnesses is not None:
        summ["save_witnesses"] = save_witnesses
    if _asset_not_ready_policy(case) == "missing_capture":
        summ.pop("missing_captures", None)
        summ.pop("asset_not_ready_policy", None)
    observer_failures = [
        r
        for r in rows
        if r.get("t") == "probe"
        and r.get("step") == "capture_failure"
        and r.get("reason") == "asset_not_ready"
    ]
    if observer_failures:
        if _asset_not_ready_policy(case) == "missing_capture" and summ.get(
            "observer_failures"
        ):
            if not isinstance(summ["observer_failures"], list):
                raise InfraError("invalid native observer failures")
            observer_failures = summ["observer_failures"] + [
                r for r in observer_failures if r not in summ["observer_failures"]
            ]
        summ["observer_failures"] = observer_failures
        if _asset_not_ready_policy(case) == "infra":
            summ["failure_attribution"] = {
                "kind": "bot_failed",
                "reason": "observer asset readiness budget exhausted",
            }
    _apply_asset_capture_policy(case, rows, summ, outdir)
    _atomic_json(os.path.join(outdir, "grader_summary.json"), summ)
    if case.get("_budget_cap_applied"):
        summ["budget_cap"] = {
            "requested_max_seconds": case.get("_requested_max_seconds"),
            "effective_max_seconds": case["max_seconds"],
        }
        _atomic_json(os.path.join(outdir, "grader_summary.json"), summ)
    if budget_stop is not None:
        budget_stop.rows, budget_stop.summary = rows, summ
        raise budget_stop
    return rows, summ


# ---------- assertions over the observation log ----------
def _obs(rows):
    return [r for r in rows if r.get("t") == "obs"]


def _get(d, path):
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def segment(rows, start, end):
    if not start and not end:
        return rows
    f0, f1 = 0, 10**12
    for r in rows:
        if r.get("t") == "mark" and r.get("name") == start:
            f0 = r["frame"]
        if r.get("t") == "mark" and r.get("name") == end:
            f1 = r["frame"]
    if (
        start
        and f0 == 0
        and not any(r.get("t") == "mark" and r.get("name") == start for r in rows)
    ):
        return []
    return [
        r
        for r in rows
        if f0 <= r.get("frame", 0) <= f1 or r.get("t") in ("start", "end")
    ]


def _shown_number(v):
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def _image_stats(f):
    if not _is_png(f):
        return None
    p = subprocess.run(
        [
            "convert",
            "png:" + f,
            "-colorspace",
            "Gray",
            "-format",
            "%[fx:mean] %[fx:standard_deviation]",
            "info:",
        ],
        capture_output=True,
        text=True,
        env=child_env(),
    )
    try:
        return tuple(map(float, p.stdout.split()))
    except Exception:
        return None


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _is_png(f):
    """A screenshot is used only if it is a regular file (not a symlink) that starts with the PNG signature."""
    try:
        if os.path.islink(f) or not os.path.isfile(f):
            return False
        with open(f, "rb") as h:
            return h.read(8) == PNG_MAGIC
    except OSError:
        return False


def sanitize_shots(report_root):
    """Drop every file under */shots/ that is not a regular PNG (the game, i.e. the agent's code, wrote these directories)."""
    dropped = 0
    for d, dirs, files in os.walk(report_root):
        if os.path.basename(d) != "shots":
            continue
        for f in files:
            p = os.path.join(d, f)
            if not _is_png(p):
                try:
                    os.remove(p)
                    dropped += 1
                except OSError:
                    pass
    if dropped:
        log("removed", dropped, "screenshot file(s) that are not regular PNG files")


_SCREEN_TEXT_METADATA_ASSERTIONS = {
    "screen_text",
    "screen_text_absent",
    "screen_text_changes",
    "text_toggles",
    "consistency",
    "facade",
    "agrees",
    "agrees_samples",
    "reported_shown",
    "text_count",
    "input_before_engine",
}


def _screen_text_metadata_mode(spec):
    mode = spec.get("screen_text_metadata", "legacy")
    if type(mode) is not str or mode not in ("legacy", "suffix"):
        raise InfraError("screen_text_metadata must be legacy or suffix")
    return mode


def _screen_text_parts(value, spec):
    """Default is exactly the legacy split; suffix mode requires a complete numeric metadata suffix."""
    if _screen_text_metadata_mode(spec) == "legacy":
        return (value.split("|") + ["0", "0x0"])[:3]
    if not isinstance(value, str):
        raise ValueError("screen text must be string")
    parts = value.rsplit("|", 2)
    if (
        len(parts) != 3
        or not re.fullmatch(r"[0-9]+", parts[1])
        or not re.fullmatch(r"[0-9]+x[0-9]+", parts[2])
    ):
        raise ValueError("malformed screen-text suffix")
    return parts


def check(a, rows, summ, outdir):
    t = a["type"]
    if "screen_text_metadata" in a:
        mode = _screen_text_metadata_mode(a)
        if t not in _SCREEN_TEXT_METADATA_ASSERTIONS:
            raise InfraError(
                "screen_text_metadata is unsupported for "
                + t
                + "; set it on text assertions individually"
            )
        if isinstance(a.get("engine"), dict) and "screen_text_metadata" in a["engine"]:
            raise InfraError(
                "set screen_text_metadata on the assertion, not nested engine quantity"
            )
        if mode == "suffix":
            try:
                for o in _obs(rows):
                    values = o.get("screen_text", [])
                    if not isinstance(values, list):
                        raise ValueError("screen_text must be list")
                    for value in values:
                        _screen_text_parts(value, a)
            except ValueError:
                return (
                    (True, "unproven: malformed screen-text suffix")
                    if t == "facade"
                    else (False, "malformed screen-text suffix")
                )
    if t == "input_dispatch":
        return _check_input_dispatch(a, rows, summ, outdir)
    if t == "contact_damage":
        return _check_contact_damage(a, rows, summ, outdir)
    if t == "input_projectile_outcome":
        return _check_input_projectile_outcome(a, rows, summ, outdir)
    if t == "input_before_observed":
        return _check_input_before_observed(a, rows, summ, outdir)
    if t == "input_before_engine":
        return _check_input_before_engine(a, rows, summ, outdir)
    if t == "actor_motion":
        return _check_actor_motion(a, rows, summ, outdir)
    if t == "milestone_chain":
        return _check_milestone_chain(a, rows, summ, outdir)
    if t == "segment_milestone":
        return _check_segment_milestone(a, rows, summ, outdir)
    if t == "any":
        if set(a) - {"type", "asserts"} or not isinstance(a.get("asserts"), list):
            raise InfraError("any requires only an asserts list")
        if not a["asserts"]:
            return False, "any: no alternatives"
        if any(
            not isinstance(sub, dict)
            or not isinstance(sub.get("type"), str)
            or not sub["type"]
            for sub in a["asserts"]
        ):
            raise InfraError("any children must be assertion objects with a type")
        # Each alternative uses the existing all child's exact scope/dispatch path.
        # Evaluate every alternative, including after a pass, so errors propagate.
        results = [
            check({"type": "all", "asserts": [sub]}, rows, summ, outdir)
            for sub in a["asserts"]
        ]
        passed = sum(bool(ok) for ok, _ in results)
        return passed > 0, f"any: {passed}/{len(results)} alternatives passed"
    if (
        t == "all"
    ):  # composite: passes only when every sub-assertion passes, each on its own segment (start/end marks) of the rows,
        for k, sub in enumerate(
            a["asserts"]
        ):  # e.g. milestone k of a playthrough = milestones 1..k all reached (ordered gradient)
            seg = segment(rows, sub.get("start"), sub.get("end"))
            if _contains_input_dispatch(sub):
                seg = _input_dispatch_segment(rows, sub.get("start"), sub.get("end"))
            if sub.get("type") == "input_before_observed":
                seg = _input_observed_segment(rows, sub.get("start"), sub.get("end"))
            if not seg:
                return False, f"{sub.get('label', sub['type'])}: segment missing"
            ok, d = check(
                {x: v for x, v in sub.items() if x not in ("start", "end", "label")},
                seg,
                summ,
                outdir,
            )
            if not ok:
                return False, f"{sub.get('label', sub['type'])}: {d}"
        return True, f"all {len(a['asserts'])} passed" + (
            f" ({a['asserts'][-1].get('label')})"
            if a["asserts"] and a["asserts"][-1].get("label")
            else ""
        )
    obs = _obs(rows)
    if t == "event":
        n = sum(1 for r in rows if r.get("t") == "event" and r.get("name") == a["name"])
        return a.get("min_count", 1) <= n <= a.get(
            "max_count", 10**9
        ), f"{a['name']} x{n}"
    if t == "no_event":
        n = sum(1 for r in rows if r.get("t") == "event" and r.get("name") == a["name"])
        return n == 0, f"{a['name']} x{n}"
    if t == "event_order":
        seq = [r["name"] for r in rows if r.get("t") == "event"]
        i = 0
        for name in seq:
            if i < len(a["names"]) and name == a["names"][i]:
                i += 1
        return i == len(a["names"]), f"matched {i}/{len(a['names'])}"
    if t == "reported_delta":
        vals = [_get(o, f"reported.{a['key']}") for o in obs]
        vals = [v for v in vals if isinstance(v, (int, float))]
        if len(vals) < 2:
            return False, "no values"
        d = vals[-1] - vals[0]
        return a.get("min", -1e18) <= d <= a.get("max", 1e18), f"delta {d:.3f}"
    if t == "reported_final":
        vals = [_get(o, f"reported.{a['key']}") for o in obs]
        vals = [v for v in vals if v is not None]
        if not vals:
            return False, "missing"
        v = vals[-1]
        if "equals" in a:
            return v == a["equals"], f"{v}"
        if not isinstance(v, (int, float)):
            return False, f"{v!r} not a number"
        return a.get("min", -1e18) <= v <= a.get("max", 1e18), f"{v}"
    if t == "observed_any":
        for o in obs:
            v = _get(o, a["path"])
            if v is None:
                continue
            if "contains" in a and a["contains"].lower() in json.dumps(v).lower():
                return True, f"{a['path']} ok"
            if "min" in a and isinstance(v, (int, float)) and v >= a["min"]:
                return True, f"{a['path']}={v}"
        return False, f"{a['path']} never satisfied"
    if t == "screen_text":
        rx = re.compile(a["regex"], re.IGNORECASE)
        min_font = a.get("min_font", 10)
        for o in obs:
            for s in o.get("screen_text", []):
                text, font, size = _screen_text_parts(s, a)
                try:
                    fs = int(font or 0)
                except ValueError:
                    fs = 0
                if rx.search(text) and fs >= min_font:
                    return True, text[:60]
        return False, "not found/legible"
    if t == "consistency":
        for o in obs:
            v = _get(o, f"reported.{a['key']}")
            if v is None:
                continue
            shown = " ".join(
                _screen_text_parts(x, a)[0] for x in o.get("screen_text", [])
            )
            if re.search(
                r"(?<![\d.])" + re.escape(_shown_number(v)), shown.replace(",", "")
            ):
                return True, f"{v} shown"
        return False, "reported value never visible"
    if t == "facade":
        # Penalty evidence (ok=False means PROVEN contradiction): over the observations in which the HUD element for `key` is on
        # screen (label_regex visible) and the game reports a numeric `key`, the reported value (of that observation or an adjacent
        # one, allowing a one-sample HUD refresh lag) is never displayed. Needs >= min_samples such observations; otherwise the
        # contradiction is unproven and ok=True.
        # Optional `value_regex` (with the placeholder {v}): the value must be displayed in that form inside one on-screen text
        # line (e.g. "^World Tier: {v}$"), so that a number shown elsewhere on screen does not count as the HUD element's value.
        rx = re.compile(a["label_regex"], re.IGNORECASE)
        vals = [_get(o, f"reported.{a['key']}") for o in obs]
        cand, matched = 0, 0
        for i, o in enumerate(obs):
            texts = [_screen_text_parts(x, a)[0] for x in o.get("screen_text", [])]
            if not isinstance(vals[i], (int, float)) or not any(
                rx.search(tx) for tx in texts
            ):
                continue
            cand += 1
            near = {
                _shown_number(v)
                for v in vals[max(0, i - 1) : i + 2]
                if isinstance(v, (int, float))
            }
            if a.get("value_regex"):
                lines = [
                    ln.strip().replace(",", "")
                    for tx in texts
                    for ln in tx.splitlines()
                ]
                if any(
                    re.search(
                        a["value_regex"].replace("{v}", re.escape(s)), ln, re.IGNORECASE
                    )
                    for s in near
                    for ln in lines
                ):
                    matched += 1
                continue
            shown = " ".join(texts).replace(",", "")
            if any(
                re.search(r"(?<![\d.])" + re.escape(s) + r"(?![\d])", shown)
                for s in near
            ):
                matched += 1
        if cand < a.get("min_samples", 3):
            return True, f"unproven ({cand} samples with the HUD element)"
        return (
            matched > 0,
            f"reported value displayed in {matched}/{cand} samples with the HUD element",
        )
    if t == "animated":
        ok = sum(
            1
            for o in obs
            if (_get(o, "pawn.skel_animated") or 0) > 0
            and (_get(o, "pawn.speed") or 0) > 10
        )
        return ok >= a.get("min", 3), f"{ok} animated moving samples"
    if t == "npcs_moving":
        k = a.get(
            "key", "pawns_moving"
        )  # or `vehicles_displaced` (vehicle-sized pawns that moved between observations)
        ks = (
            k if isinstance(k, list) else [k]
        )  # a list: per observation the highest of these counts (e.g. velocity-moving or displaced)
        best = max([max((o.get(x) or 0) for x in ks) for o in obs] or [0])
        return best >= a.get("min", 3), f"max {'/'.join(ks)} {best}"
    if t == "audio":
        best = max([o.get("audio_playing", 0) for o in obs] or [0])
        return best >= a.get("min", 1), f"max {best}"
    if t == "perf":
        if a.get("segment"):
            w = [
                o
                for o in obs
                if isinstance(o.get("real_ms_p95"), (int, float))
                and isinstance(o.get("real_ms_p50"), (int, float))
                and o.get("sim", 0) > 10
            ]
            if len(w) < a.get("min_samples", 5):
                return False, f"{len(w)} perf windows"
            p95s = sorted(o["real_ms_p95"] for o in w)
            p50s = sorted(o["real_ms_p50"] for o in w)
            q = p95s[min(len(p95s) - 1, int(len(p95s) * a.get("pct", 95) / 100))]
            med = p50s[len(p50s) // 2]
            return (
                q <= a.get("max_p95_ms", 50) and med <= a.get("max_p50_ms", 1e9),
                f"windows {len(w)}: p{a.get('pct', 95)} of window p95 {q:.0f} ms, median window p50 {med:.0f} ms",
            )
        p95 = summ.get("real_frame_ms_p95")
        return p95 is not None and p95 <= a.get("max_p95_ms", 50), f"p95 {p95}"
    if t == "stable":
        if (
            summ.get("execution_unavailable")
            and not summ.get("crashed")
            and not (
                isinstance(summ.get("error_lines"), (int, float))
                and summ["error_lines"] > a.get("max_errors", 0)
            )
        ):
            return False, NO_STABILITY_EVIDENCE
        if (
            not summ.get("crashed")
            and not summ.get("timed_out")
            and not isinstance(summ.get("error_lines"), (int, float))
        ):
            return (
                False,
                NO_STABILITY_EVIDENCE,
            )  # error count unknown: not proof of instability (see evaluate_cases)
        return (
            (not summ.get("crashed"))
            and (not summ.get("timed_out"))
            and summ["error_lines"] <= a.get("max_errors", 0),
            f"crash={summ.get('crashed')} timeout={summ.get('timed_out')} errors={summ.get('error_lines')}",
        )
    if t == "shot_nontrivial":
        f = os.path.join(outdir, "shots", a["shot"] + ".png")
        if not os.path.exists(f):
            return False, "missing"
        st = _image_stats(f)
        if not st:
            return False, "unreadable"
        mean, sd = st
        return mean > a.get("min_mean", 0.02) and sd > a.get(
            "min_sd", 0.06
        ), f"mean {mean:.2f} sd {sd:.2f}"
    if t == "screen_text_absent":
        rx = re.compile(a["regex"], re.IGNORECASE)
        for o in obs:
            for x in o.get("screen_text", []):
                if rx.search(_screen_text_parts(x, a)[0]):
                    return False, "still shown: " + _screen_text_parts(x, a)[0][:40]
        return bool(obs), "absent"
    if t == "reported_rate":
        pts = [(o.get("sim", 0), _get(o, f"reported.{a['key']}")) for o in obs]
        pts = [(s_, v) for s_, v in pts if isinstance(v, (int, float))]
        if len(pts) < 2 or pts[-1][0] - pts[0][0] < 1:
            return False, "too few samples"
        r = (pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0])
        return a.get("min", -1e18) <= r <= a.get("max", 1e18), f"rate {r:.4f}/s"
    if t == "screen_text_changes":
        rx = re.compile(a["regex"])
        vals = set()
        for o in obs:
            for x in o.get("screen_text", []):
                tx = _screen_text_parts(x, a)[0]
                if rx.fullmatch(tx):
                    vals.add(tx)
        if (
            "max_distinct" in a
        ):  # the display must be on screen and hold still (e.g. a clock or countdown while paused)
            return 1 <= len(vals) <= a[
                "max_distinct"
            ], f"{len(vals)} distinct: {sorted(vals)[:4]}"
        return len(vals) >= a.get("min_distinct", 2), f"{len(vals)} distinct"
    if t == "text_toggles":
        rx = re.compile(a["regex"], re.IGNORECASE)
        if len(obs) < 2:
            return False, "too few samples"
        has = lambda o: any(
            rx.search(_screen_text_parts(x, a)[0]) for x in o.get("screen_text", [])
        )
        return has(obs[0]) != has(obs[-1]), f"before={has(obs[0])} after={has(obs[-1])}"
    if t == "map_is":
        return any(a["contains"] in (o.get("map") or "") for o in obs), "map seen"
    if t == "pawn_at":
        # the player pawn's first observed location in the segment is within `radius` (horizontal) of (x, y) and, if given,
        # its height is within [z_min, z_max] (e.g. a scenario start point: standing on the ground below it)
        locs = [_get(o, "pawn.loc") for o in obs if _get(o, "pawn.loc")]
        if not locs:
            return False, "no pawn"
        l = locs[-1] if a.get("at") == "last" else locs[0]
        d = ((l[0] - a["x"]) ** 2 + (l[1] - a["y"]) ** 2) ** 0.5
        zok = a.get("z_min", -1e18) <= l[2] <= a.get("z_max", 1e18)
        return (
            d <= a.get("radius", 150) and zok,
            f"pawn at ({l[0]:.0f}, {l[1]:.0f}, {l[2]:.0f}), {d:.0f} from ({a['x']}, {a['y']})",
        )
    if t == "moved":
        locs = [_get(o, "pawn.loc") for o in obs if _get(o, "pawn.loc")]
        if len(locs) < 2:
            return False, "no pawn"
        d = sum((locs[-1][i] - locs[0][i]) ** 2 for i in range(2)) ** 0.5
        if "max" in a:  # held in place (e.g. movement input while the game is paused)
            return d <= a["max"], f"moved {d:.0f}"
        return d >= a.get("min", 100), f"moved {d:.0f}"
    if t == "pawns_still":
        # engine-measured: in every observation of the segment at most `max` other pawns changed location since the previous
        # observation (GameObserve `pawns_displaced`); needs `min_samples` observations and at least one other pawn in the world
        w = [o for o in obs if isinstance(o.get("pawns_displaced"), (int, float))]
        if len(w) < a.get("min_samples", 3):
            return False, f"{len(w)} samples"
        if max(o.get("pawns", 0) for o in w) < 2:
            return False, "no other pawns in the world"
        worst = max(o["pawns_displaced"] for o in w)
        return worst <= a.get(
            "max", 0
        ), f"max {worst} pawns moved between observations ({len(w)} samples)"
    if t == "pawn_blocked_by":
        # the player was pressed against another pawn (GameObserve `nearest_pawn`, horizontal centre distance) and never passed
        # into it: some observation has a pawn within `near` cm and none has one closer than `min` cm
        d = [_get(o, "nearest_pawn.dist") for o in obs]
        d = [x for x in d if isinstance(x, (int, float))]
        if not d or min(d) > a.get("near", 300):
            return False, f"no pawn within {a.get('near', 300)} cm" + (
                f" (closest {min(d):.0f})" if d else ""
            )
        return min(d) >= a["min"], f"closest pawn {min(d):.0f} cm (limit {a['min']})"
    if t == "pawn_never_in_box":
        # the player pawn is observed (>= 2 samples) and never inside the horizontal box (e.g. the far side of a solid obstacle)
        locs = [_get(o, "pawn.loc") for o in obs if _get(o, "pawn.loc")]
        if len(locs) < 2:
            return False, "no pawn"
        bad = [
            l
            for l in locs
            if a["x_min"] <= l[0] <= a["x_max"] and a["y_min"] <= l[1] <= a["y_max"]
        ]
        return not bad, (
            f"inside at ({bad[0][0]:.0f}, {bad[0][1]:.0f})"
            if bad
            else f"never inside ({len(locs)} samples)"
        )
    if t == "observed_final":
        vals = [_get(o, a["path"]) for o in obs]
        vals = [v for v in vals if isinstance(v, (int, float))]
        if not vals:
            return False, "missing"
        return a.get("min", -1e18) <= vals[-1] <= a.get(
            "max", 1e18
        ), f"{a['path']}={vals[-1]:.1f}"
    if t in PROBE_CHECKS:
        return PROBE_CHECKS[t](a, rows, summ, outdir)
    raise InfraError(f"unknown assertion type {t}")


# ---------- engine-probe assertions (rows written by GameObserve's engine probe: engine_event, track, census, probe) ----------
def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _wmatch(row, where):
    """`where` filter on an engine_event row: string = case-insensitive regex search (on any element of a list field such as tags),
    bool = truthiness, number = equality, {"min","max"} = numeric range. A missing field fails every condition but `false`.
    loc_near: [x, y, r] = the row's loc lies within r cm horizontally of (x, y)."""
    for k, cond in (where or {}).items():
        if k == "loc_near":
            l = row.get("loc")
            if not (
                isinstance(l, list)
                and len(l) >= 2
                and math.hypot(l[0] - cond[0], l[1] - cond[1]) <= cond[2]
            ):
                return False
            continue
        v = row.get(k)
        if isinstance(cond, bool):
            if bool(v) != cond:
                return False
        elif isinstance(cond, dict):
            if not _num(v) or v < cond.get("min", -1e18) or v > cond.get("max", 1e18):
                return False
        elif _num(cond):
            if not _num(v) or v != cond:
                return False
        elif isinstance(cond, str):
            vals = v if isinstance(v, list) else [v]
            if not any(
                isinstance(x, str) and re.search(cond, x, re.IGNORECASE) for x in vals
            ):
                return False
        elif isinstance(cond, list):  # any of the listed values
            if v not in cond:
                return False
    return True


def _events(rows, spec):
    """engine_event rows matching {"name": ..., "where": {...}} (name may be a regex alternative, e.g. "spawn|destroy")."""
    name = spec.get("name")
    out = [
        r
        for r in rows
        if r.get("t") == "engine_event"
        and (not name or re.fullmatch(name, r.get("name", "")))
        and _wmatch(r, spec.get("where"))
    ]
    return sorted(out, key=lambda r: (r.get("frame", 0), r.get("ms", 0)))


def _seg_t0_ms(rows):
    obs = _obs(rows)
    return obs[0].get("sim", 0) * 1000.0 if obs else 0.0


def _track(rows):
    """Per-frame player samples (dicts keyed by the track `cols`) inside the segment, ordered by frame."""
    framed = [
        r.get("frame", 0) for r in rows if r.get("t") not in ("track", "start", "end")
    ]
    lo = min(framed) if framed else -1
    out, seen = [], set()
    for r in rows:
        if r.get("t") != "track":
            continue
        cols = r.get("cols") or []
        for v in r.get("rows") or []:
            if not isinstance(v, list) or len(v) != len(cols):
                continue
            d = dict(zip(cols, v))
            if d.get("f", 0) < lo or d.get("f") in seen:
                continue
            seen.add(d.get("f"))
            out.append(d)
    return sorted(out, key=lambda d: d.get("f", 0))


def _census_value(o, a):
    c = o.get("census")
    if not isinstance(c, dict):
        return None
    if a.get("tag") and a.get("scope") == "all":
        return (c.get("tags_all") or {}).get(a["tag"], 0)  # watched tags, all actors
    if a.get("tag") and a.get("scope") == "live":
        return (c.get("by_tag_live") or {}).get(a["tag"], 0)
    if a.get("tag"):
        return (c.get("by_tag") or {}).get(a["tag"], 0)
    if a.get("class"):
        return sum(
            n
            for k, n in (c.get("by_class") or {}).items()
            if re.search(a["class"], k, re.IGNORECASE)
        )
    return c.get("n")


def _check_engine_event(a, rows, summ, outdir):
    t0 = _seg_t0_ms(rows)
    ev = _events(rows, a)
    if "after_s" in a or "before_s" in a:
        ev = [
            r
            for r in ev
            if a.get("after_s", -1e18) * 1000
            <= r.get("ms", 0) - t0
            <= a.get("before_s", 1e18) * 1000
        ]
    notes = [f"{len(ev)} x {a.get('name') or 'any'}"]
    ok = a.get("min", 1) <= len(ev) <= a.get("max", 10**9)
    if ev and ("amount_min" in a or "amount_max" in a):
        bad = [
            r.get("amount")
            for r in ev
            if not _num(r.get("amount"))
            or not a.get("amount_min", -1e18)
            <= r["amount"]
            <= a.get("amount_max", 1e18)
        ]
        amts = sorted(r.get("amount") for r in ev if _num(r.get("amount")))
        notes.append(f"amount {amts[0]:.1f}..{amts[-1]:.1f}" if amts else "no amounts")
        if len(bad) > a.get("amount_outliers", 0):
            ok = False
            notes.append(f"{len(bad)} outside range")
    if "spacing_min_s" in a or "spacing_max_s" in a:
        ts = [r.get("ms", 0) / 1000.0 for r in ev]
        gaps = sorted(y - x for x, y in zip(ts, ts[1:]))
        if not gaps:
            ok = False
            notes.append("spacing: < 2 events")
        else:
            med = gaps[len(gaps) // 2]
            notes.append(f"median spacing {med:.3f} s")
            if not a.get("spacing_min_s", -1e18) <= med <= a.get("spacing_max_s", 1e18):
                ok = False
    if a.get("order"):
        allev = [r for r in rows if r.get("t") == "engine_event"]
        i = 0
        allev.sort(key=lambda r: (r.get("frame", 0), r.get("ms", 0)))
        for r in allev:
            if (
                i < len(a["order"])
                and (
                    not a["order"][i].get("name")
                    or re.fullmatch(a["order"][i]["name"], r.get("name", ""))
                )
                and _wmatch(r, a["order"][i].get("where"))
            ):
                i += 1
        notes.append(f"order {i}/{len(a['order'])}")
        ok = ok and i == len(a["order"])
    return ok, "; ".join(notes)


def _check_census(a, rows, summ, outdir):
    vals = [v for v in (_census_value(o, a) for o in _obs(rows)) if v is not None]
    if not vals:
        return False, "no census samples"

    def sat(v):
        return (
            (v == a["equals"])
            if "equals" in a
            else (a.get("min", -1e18) <= v <= a.get("max", 1e18))
        )

    at = a.get("at", "final")
    sel = {"final": [vals[-1]], "first": [vals[0]]}.get(at, vals)
    ok = all(map(sat, sel)) if at in ("all", "final", "first") else any(map(sat, sel))
    return (
        ok,
        f"{a.get('tag') or a.get('class') or 'pawns'}: first {vals[0]} final {vals[-1]} min {min(vals)} max {max(vals)} ({len(vals)} samples)",
    )


def _kin_series(tr, max_teleport):
    """(dt s, horizontal speed, vertical speed, sample) between consecutive track samples; teleport-sized steps dropped."""
    out = []
    for p, q in zip(tr, tr[1:]):
        dt = (q.get("ms", 0) - p.get("ms", 0)) / 1000.0
        if dt <= 0 or q.get("f", 0) - p.get("f", 0) > 3:
            continue
        hs = math.hypot(q["x"] - p["x"], q["y"] - p["y"]) / dt
        vs = (q["z"] - p["z"]) / dt
        if hs > max_teleport or abs(vs) > max_teleport:
            continue
        out.append((dt, hs, vs, q))
    return out


def _check_kinematics(a, rows, summ, outdir):
    tr = _track(rows)
    if "windows" in a:
        # Pose deltas are independent per-sample measurements: never bridge excluded walks.
        # Other metrics need explicit interval aggregation semantics before accepting windows.
        if a.get("metric") != "pose_d_sum":
            raise InfraError("kinematics windows currently support pose_d_sum only")
        windows = a["windows"]
        if not isinstance(windows, list) or not windows:
            return False, "no kinematics windows"
        ranges = []
        for window in windows:
            if (
                not isinstance(window, dict)
                or not window.get("start")
                or not window.get("end")
            ):
                return False, "invalid kinematics window"
            starts = [
                r.get("frame")
                for r in rows
                if r.get("t") == "mark" and r.get("name") == window["start"]
            ]
            ends = [
                r.get("frame")
                for r in rows
                if r.get("t") == "mark" and r.get("name") == window["end"]
            ]
            if (
                len(starts) != 1
                or len(ends) != 1
                or not _num(starts[0])
                or not _num(ends[0])
                or ends[0] < starts[0]
            ):
                return (
                    False,
                    f"missing, ambiguous or reversed kinematics marks: {window['start']}..{window['end']}",
                )
            ranges.append((starts[0], ends[0]))
        # Strict lower boundary excludes motion accumulated before the start mark.
        tr = [
            sample
            for sample in tr
            if any(lo < sample.get("f", -1) <= hi for lo, hi in ranges)
        ]
    if len(tr) < 3:
        return False, f"{len(tr)} track samples"
    m = a["metric"]
    ser = _kin_series(tr, a.get("max_teleport", 3000))
    if m in ("max_hspeed", "median_hspeed"):
        hs = [h for _, h, _, _ in ser if h >= a.get("moving_min", 10)]
        if a.get("ground_only"):
            hs = [
                h
                for _, h, _, q in ser
                if q.get("ground") == 1 and h >= a.get("moving_min", 10)
            ]
        if not hs:
            return False, "never moving"
        v = max(hs) if m == "max_hspeed" else sorted(hs)[len(hs) // 2]
    elif m == "distance":
        v = sum(h * dt for dt, h, _, _ in ser)
    elif m == "max_fw":  # forward speed (velocity . actor forward), vehicles
        fws = [s_.get("fw") for s_ in tr if _num(s_.get("fw"))]
        if not fws:
            return False, "no fw column"
        v = max(fws)
    elif m == "final_speed":
        if not ser:
            return False, "no motion samples"
        v = ser[-1][1]
    elif (
        m == "aim_error"
    ):  # |control yaw - bearing to the nearest actor with `tag`| (deg), median or `pct` percentile
        obs = sorted(_obs(rows), key=lambda o: o.get("frame", 0))
        errs = []
        j = -1
        for s_ in tr:
            while j + 1 < len(obs) and obs[j + 1].get("frame", 0) <= s_.get("f", 0):
                j += 1
            if j < 0:
                continue
            c = obs[j].get("census") or {}
            locs = [
                e.get("loc")
                for e in (c.get("list") or [])
                if a["tag"] in (e.get("tags") or [])
            ]
            locs += [
                e.get("loc") for e in ((c.get("tagged") or {}).get(a["tag"]) or [])
            ]
            locs = [
                l
                for l in locs
                if isinstance(l, list)
                and len(l) >= 2
                and (l[0], l[1]) != (s_["x"], s_["y"])
            ]
            if not locs:
                continue
            l = min(locs, key=lambda q: (q[0] - s_["x"]) ** 2 + (q[1] - s_["y"]) ** 2)
            bearing = math.degrees(math.atan2(l[1] - s_["y"], l[0] - s_["x"]))
            errs.append(abs((s_.get("yaw", 0) - bearing + 180) % 360 - 180))
        if not errs:
            return False, f"no {a['tag']} actor near the track samples"
        errs.sort()
        v = errs[min(len(errs) - 1, int(len(errs) * a.get("pct", 50) / 100))]
    elif m == "stopped_s":  # time spent below stop_speed (horizontal)
        v = sum(dt for dt, h, _, _ in ser if h < a.get("stop_speed", 5))
    elif m == "apex":
        if not any(s.get("ground") in (0, 1) for s in tr):
            return False, "no ground data (not a CharacterMovement pawn)"
        apexes, z0, peak, tp = [], None, None, a.get("max_teleport", 3000)
        for p, q in zip(tr, tr[1:]):
            dt = max(1e-3, (q.get("ms", 0) - p.get("ms", 0)) / 1000.0)
            if (
                abs(q["z"] - p["z"]) / dt > tp
                or math.hypot(q["x"] - p["x"], q["y"] - p["y"]) / dt > tp
            ):
                z0 = None
                continue  # teleport
            if p.get("ground") == 1 and q.get("ground") == 0:
                z0, peak = p["z"], q["z"]
            elif q.get("ground") == 0 and z0 is not None:
                peak = max(peak, q["z"])
            if z0 is not None and q.get("ground") == 1:
                apexes.append(peak - z0)
                z0 = None
        if z0 is not None:
            apexes.append(peak - z0)
        if not apexes:
            return False, "no airborne phase"
        v = max(apexes)
    elif m in ("descent_rate", "max_descent"):
        ds = [-vs for _, _, vs, q in ser if q.get("ground") != 1 and vs < -1]
        if not ds:
            return False, "no descent"
        v = sorted(ds)[len(ds) // 2] if m == "descent_rate" else max(ds)
    elif m == "displacement":  # straight-line horizontal distance first -> last sample
        v = math.hypot(tr[-1]["x"] - tr[0]["x"], tr[-1]["y"] - tr[0]["y"])
    elif (
        m == "min_hspeed"
    ):  # slowest horizontal speed over the segment (e.g. "still moving the whole time")
        if not ser:
            return False, "no motion samples"
        v = min(h for _, h, _, _ in ser)
    elif (
        m == "z_drop"
    ):  # how far the pawn's location sinks below its height at the start of the segment (e.g. a crouch lowers the capsule)
        v = tr[0]["z"] - min(s_["z"] for s_ in tr)
    elif (
        m == "pose_d_sum"
    ):  # summed per-frame bone motion of the player's skeleton (cm; frames without a pose value ignored), e.g. an
        v = (
            sum(
                s_["pose_d_mm"]
                for s_ in tr
                if _num(s_.get("pose_d_mm")) and s_["pose_d_mm"] >= 0
            )
            / 10.0
        )  # attack pose while standing
    elif (
        m == "anim_distinct"
    ):  # distinct non-empty animation names of the segment's track `anims` entries plus the one active at its start
        lo = tr[0]["f"]
        ent = sorted(
            (
                e
                for r in rows
                if r.get("t") == "track"
                for e in (r.get("anims") or [])
                if isinstance(e, list) and len(e) == 2
            ),
            key=lambda e: e[0],
        )
        before = [e[1] for e in ent if e[0] < lo]
        names = {e[1] for e in ent if e[0] >= lo and e[1]}
        if before and before[-1]:
            names.add(before[-1])
        v = len(names)
    elif m in (
        "coord_max",
        "coord_min",
    ):  # largest / smallest pawn coordinate on axis x|y|z (e.g. never past a wall)
        xs = [s_[a.get("axis", "x")] for s_ in tr]
        v = max(xs) if m == "coord_max" else min(xs)
    else:
        raise InfraError(f"unknown kinematics metric {m}")
    return a.get("min", -1e18) <= v <= a.get("max", 1e18), f"{m} {v:.1f}"


def _engine_quantity(e, rows, screen_spec=None):
    if "screen_text_metadata" in e:
        raise InfraError(
            "set screen_text_metadata on the assertion, not nested engine quantity"
        )
    if "count" in e:
        return float(len(_events(rows, e["count"])))
    if "sum" in e:
        return float(
            sum(
                r.get(e.get("field", "amount"), 0)
                for r in _events(rows, e["sum"])
                if _num(r.get(e.get("field", "amount")))
            )
        )
    if "census_delta" in e or "census_final" in e:
        spec = e.get("census_delta", e.get("census_final"))
        spec = {"tag": spec} if isinstance(spec, str) else spec
        vals = [
            v for v in (_census_value(o, spec) for o in _obs(rows)) if v is not None
        ]
        if not vals:
            return None
        return float(vals[-1] - vals[0]) if "census_delta" in e else float(vals[-1])
    if e.get("distance"):
        return sum(h * dt for dt, h, _, _ in _kin_series(_track(rows), 3000))
    if (
        "probe" in e
    ):  # a field of the verifier's own probe result rows, e.g. the nav_path length
        p = e["probe"]
        vals = [r.get(p.get("field", "length")) for r in _probes(rows, p)]
        vals = [v for v in vals if _num(v)]
        if not vals:
            return None
        return float(
            {"first": vals[0], "sum": sum(vals)}.get(p.get("pick", "last"), vals[-1])
        )
    if (
        "lifetime" in e
    ):  # seconds from the first appearance of an actor with the tag to its first disappearance
        return _tag_lifetime(rows, e["lifetime"])
    if (
        "screen" in e
    ):  # a number shown on screen in the segment: group 1 of the regex over each observation's screen texts
        rx = re.compile(e["screen"], re.IGNORECASE)
        vals = []
        for o in _obs(rows):
            for x in o.get("screen_text", []):
                mm = rx.search(
                    _screen_text_parts(
                        x, screen_spec if screen_spec is not None else e
                    )[0].replace(",", "")
                )
                if mm:
                    try:
                        vals.append(float(mm.group(1)))
                    except (IndexError, ValueError, TypeError):
                        pass
        if not vals:
            return None
        return {"first": vals[0], "last": vals[-1], "max": max(vals), "min": min(vals)}[
            e.get("pick", "last")
        ]
    raise InfraError(f"unknown engine quantity {e}")


def _tag_lifetime(rows, tag):
    rx = "^" + re.escape(tag) + "$"
    on = _events(rows, {"name": "spawn", "where": {"tags": rx}}) + _events(
        rows, {"name": "tag_gained", "where": {"tag": rx}}
    )
    if not on:
        return None
    t_on = min(r.get("ms", 0) for r in on)
    off = [
        r
        for r in _events(rows, {"name": "destroy", "where": {"tags": rx}})
        + _events(rows, {"name": "tag_lost", "where": {"tag": rx}})
        if r.get("ms", 0) >= t_on
    ]
    return (min(r.get("ms", 0) for r in off) - t_on) / 1000.0 if off else None


def _probes(rows, spec):
    return [
        r
        for r in rows
        if r.get("t") == "probe"
        and (not spec.get("step") or r.get("step") == spec["step"])
        and _wmatch(r, spec.get("where"))
    ]


def _check_probe(a, rows, summ, outdir):
    """Result rows of the verifier's own probe steps (damage, goto_actor, look_at_actor, sweep, nav_path, capture)."""
    hit = _probes(rows, a)
    allp = _probes(rows, {"step": a.get("step")})
    return a.get("min", 1) <= len(hit) <= a.get(
        "max", 10**9
    ), f"{len(hit)}/{len(allp)} {a.get('step') or 'probe'} rows match" + (
        f"; last {json.dumps({k: v for k, v in allp[-1].items() if k not in ('t', 'applied')})[:160]}"
        if allp
        else ""
    )


def _check_agrees(a, rows, summ, outdir):
    obs = _obs(rows)
    if "reported_delta" in a or "reported_final" in a or "reported_max" in a:
        k = a.get("reported_delta") or a.get("reported_final") or a.get("reported_max")
        vals = [v for v in (_get(o, f"reported.{k}") for o in obs) if _num(v)]
        if not vals:
            return False, f"{k} not reported"
        left = (
            vals[-1] - vals[0]
            if "reported_delta" in a
            else max(vals)
            if "reported_max" in a
            else vals[-1]
        )
        lname = k
    elif "screen_final" in a:
        rx = re.compile(a["screen_final"], re.IGNORECASE)
        left = None
        for o in obs:
            for x in o.get("screen_text", []):
                mm = rx.search(_screen_text_parts(x, a)[0].replace(",", ""))
                if mm:
                    try:
                        left = float(mm.group(1))
                    except (IndexError, ValueError, TypeError):
                        pass
        if left is None:
            return False, "number never on screen"
        lname = "screen"
    elif "lifetime" in a:  # left side: lifetime (s) of the actor with this tag
        left = _tag_lifetime(rows, a["lifetime"])
        lname = f"lifetime {a['lifetime']}"
        if left is None:
            return False, f"no appearance+disappearance of {a['lifetime']}"
    else:
        raise InfraError(
            "agrees needs reported_delta, reported_final, reported_max, screen_final or lifetime"
        )
    r = _engine_quantity(a["engine"], rows, a)
    if r is None:
        return False, "engine quantity unavailable"
    want = a.get("scale", 1.0) * r + a.get("offset", 0.0)
    if a.get("round"):
        want = float(round(want))  # e.g. fare = round(path length x 0.005)
    tol = max(a.get("tol", 0.0), a.get("rtol", 0.0) * abs(want))
    if (
        a.get("cmp") == "le"
    ):  # one-sided: left <= expected + tol (e.g. a ride ends before its time limit)
        return left <= want + tol + 1e-9 and abs(r) >= a.get(
            "min_engine", 1
        ), f"{lname} {left:g} <= engine {r:g} (limit {want:g} + {tol:g})"
    ok = abs(left - want) <= tol + 1e-9 and abs(r) >= a.get("min_engine", 1)
    return ok, f"{lname} {left:g} vs engine {r:g} (expected {want:g} +- {tol:g})"


def _check_possessed(a, rows, summ, outdir):
    pos = _events(rows, {"name": "possess"})
    changes = [r for r in pos if not r.get("initial") and r.get("new")]
    if "vehicle" in a:
        changes = [r for r in changes if bool(r.get("vehicle")) == bool(a["vehicle"])]
    notes = [f"{len(changes)} possession changes"]
    ok = len(changes) >= a.get(
        "min_changes", 1 if "class_regex" in a or not a.get("final_regex") else 0
    )
    if "max_changes" in a:
        ok = ok and len(changes) <= a["max_changes"]
    if a.get("class_regex"):
        hit = [
            r["new_class"]
            for r in changes
            if re.search(a["class_regex"], r.get("new_class", ""), re.IGNORECASE)
        ]
        ok = ok and bool(hit)
        notes.append(f"matching {hit[:2]}")
    if a.get("final_regex"):
        final = pos[-1].get("new_class") if pos else None
        if final is None:
            cls = [_get(o, "pawn.class") for o in _obs(rows) if _get(o, "pawn.class")]
            final = cls[-1] if cls else ""
        ok = ok and bool(re.search(a["final_regex"], final or "", re.IGNORECASE))
        notes.append(f"final {final}")
    if (
        "final_vehicle" in a
    ):  # the pawn possessed at the end of the segment is (not) a vehicle (obs.pawn.vehicle)
        fv = [
            _get(o, "pawn.vehicle") for o in _obs(rows) if _get(o, "pawn") is not None
        ]
        ok = ok and bool(fv) and bool(fv[-1]) == bool(a["final_vehicle"])
        notes.append(f"final vehicle {fv[-1] if fv else None}")
    return ok, "; ".join(notes)


def _check_save_written(a, rows, summ, outdir):
    rx = re.compile(a.get("file_regex", "."), re.IGNORECASE)
    files = {
        r.get("file")
        for r in _events(
            rows, {"name": "save_file", "where": {"change": "created|modified"}}
        )
        if rx.search(r.get("file") or "")
    }
    disk = set()
    snap = summ.get("save_snapshot") if isinstance(summ, dict) else None
    if a.get("use_disk", True) and isinstance(snap, dict):
        b, f = snap.get("before") or {}, snap.get("after") or {}
        disk = {k for k, v in f.items() if rx.search(k) and (k not in b or b[k] != v)}
    n = len(files | {os.path.basename(x) for x in disk})
    if a.get("require_disk"):
        n = len(disk)
    return a.get("min_files", 1) <= n <= a.get(
        "max_files", 10**9
    ), f"save files written: engine {sorted(files)[:3]}, disk {sorted(disk)[:3]}"


def _check_ragdoll(a, rows, summ, outdir):
    win, min_pose, max_move = (
        a.get("window_frames", 150),
        a.get("min_pose_cm", 30.0),
        a.get("max_move", 150.0),
    )
    tgt = a.get("target", "player")
    aft = a.get("after") or {"probe": "damage"}

    def trigger_frames():
        if "key" in aft:
            for o in _obs(rows):
                v = _get(o, f"reported.{aft['key']}")
                if _num(v) and (
                    ("min" in aft and v >= aft["min"])
                    or ("max" in aft and v <= aft["max"])
                ):
                    return [o["frame"]]
            return []
        if "mark" in aft:
            return [
                r["frame"]
                for r in rows
                if r.get("t") == "mark" and r.get("name") == aft["mark"]
            ][:1]
        return [
            r["frame"]
            for r in rows
            if r.get("t") == "probe"
            and r.get("step") == aft.get("probe", "damage")
            and r.get("ok")
        ]

    tf = trigger_frames()
    if not tf:
        return False, "trigger never happened"
    if tgt == "player":
        f0 = tf[0]
        tr = [s for s in _track(rows) if f0 <= s.get("f", 0) <= f0 + win]
        if len(tr) < 5:
            return False, f"{len(tr)} track samples after the trigger"
        if any(s.get("phys") == 1 for s in tr):
            return True, "player mesh simulating physics"
        pose = sum(max(0, s.get("pose_d_mm", 0)) for s in tr) / 10.0
        move = math.hypot(tr[-1]["x"] - tr[0]["x"], tr[-1]["y"] - tr[0]["y"])
        return (
            pose >= min_pose and move <= max_move,
            f"pose change {pose:.0f} cm, moved {move:.0f} cm over {len(tr)} frames",
        )
    spec = tgt if isinstance(tgt, dict) else {}
    victims = []
    for r in rows:
        if r.get("t") == "probe" and r.get("step") == "damage" and r.get("ok"):
            for v in r.get("applied") or []:
                if spec.get("class") and not re.search(
                    spec["class"], v.get("class", ""), re.IGNORECASE
                ):
                    continue
                victims.append((r["frame"], v.get("name")))
    if spec.get("tag"):  # tagged victims: from the engine's damage rows
        victims = [
            (r["frame"], r.get("victim"))
            for r in _events(
                rows, {"name": "damage", "where": {"victim_tags": f"^{spec['tag']}$"}}
            )
        ]
        victims = list({n: (f, n) for f, n in reversed(victims)}.values())
    victims = victims[
        : a.get("victims_max", 10**9)
    ]  # e.g. 1: only the first (aimed, on-screen) victim
    if not victims:
        return False, "no damaged target"
    passed, notes = 0, []
    for f0, name in victims:
        smp = [
            (o["frame"], e)
            for o in _obs(rows)
            if f0 <= o.get("frame", 0) <= f0 + win
            for e in (_get(o, "census.list") or [])
            if e.get("id") == name
        ]
        if any(e.get("phys") for _, e in smp):
            passed += 1
            notes.append(f"{name}: physics")
            continue
        if len(smp) < 2:
            notes.append(f"{name}: {len(smp)} samples (removed?)")
            continue
        pose = sum(max(0, e.get("pose_d_mm", 0)) for _, e in smp[1:]) / 10.0
        l0, l1 = smp[0][1].get("loc") or [0, 0, 0], smp[-1][1].get("loc") or [0, 0, 0]
        move = math.hypot(l1[0] - l0[0], l1[1] - l0[1])
        good = pose >= a.get("min_pose_cm_census", 10.0) and move <= max_move
        passed += good
        notes.append(f"{name}: pose {pose:.0f} cm moved {move:.0f}")
    need = math.ceil(a.get("min_fraction", 1.0) * len(victims) - 1e-9)
    return passed >= need, f"{passed}/{len(victims)} reacted; " + "; ".join(notes[:4])


def _check_timing(a, rows, summ, outdir):
    """Seconds from the segment start to the first moment a condition holds: a reported number (`key`) or a census tag count
    (`census_tag`, optional `scope`) reaching min/max, or the first engine event matching `event` ({name, where})."""
    t0 = _seg_t0_ms(rows) / 1000.0
    t = None
    if a.get("event"):
        ev = _events(rows, a["event"])
        if ev:
            t = ev[0].get("ms", 0) / 1000.0 - t0
    else:
        for o in _obs(rows):
            v = (
                _get(o, f"reported.{a['key']}")
                if a.get("key")
                else _census_value(
                    o, {"tag": a.get("census_tag"), "scope": a.get("scope")}
                )
            )
            if (
                _num(v)
                and ("min" not in a or v >= a["min"])
                and ("max" not in a or v <= a["max"])
            ):
                t = o.get("sim", 0) - t0
                break
    if t is None:
        return False, "never"
    return a.get("after_s_min", -1e18) <= t <= a.get(
        "after_s_max", 1e18
    ), f"at {t:.1f} s"


def _check_agrees_samples(a, rows, summ, outdir):
    """Per observation: an on-screen number (group 1 of screen_regex) equals scale * |engine path| (e.g. speedometer vs pawn.fw),
    within tol; the previous/next sample's engine value also counts (`lag`, default 1). Needs min_samples samples showing the number.
    Options: `min_font` (ignore smaller texts); `pick` "first" (default: the first matching text) or "closest" (every matching text is a
    candidate and the one closest to the expected value is used, so other numbers on screen do not hide the right one); `engine_min`
    (only samples whose expected value scale * |engine| is at least this count, e.g. ignore near-standstill samples)."""
    rx = re.compile(a["screen_regex"], re.IGNORECASE)
    obs = _obs(rows)
    lag = a.get("lag", 1)
    eng = [_get(o, a.get("engine", "pawn.speed")) for o in obs]
    f = (lambda e: abs(e)) if a.get("abs", True) else (lambda e: e)
    sc = a.get("scale", 1.0)
    closest = a.get("pick", "first") == "closest"
    n = ok = 0
    for i, o in enumerate(obs):
        cands = []
        for x in o.get("screen_text", []):
            parts = _screen_text_parts(x, a)[:2]
            try:
                fsz = int(parts[1] or 0)
            except ValueError:
                fsz = 0
            if fsz < a.get("min_font", 0):
                continue  # e.g. the large speedometer digits, not other HUD numbers
            mm = rx.search(parts[0].replace(",", ""))
            if mm:
                try:
                    cands.append(float(mm.group(1)))
                except (IndexError, ValueError, TypeError):
                    continue
                if not closest:
                    break
        if not cands:
            continue
        near = [e for e in eng[max(0, i - lag) : i + lag + 1] if _num(e)]
        if not near:
            continue
        if "engine_min" in a and max(sc * f(e) for e in near) < a["engine_min"]:
            continue
        n += 1
        ok += any(abs(c - sc * f(e)) <= a.get("tol", 1.0) for c in cands for e in near)
    if n < a.get("min_samples", 5):
        return False, f"{n} samples with the number on screen"
    return ok / n >= a.get("min_fraction", 0.9), f"{ok}/{n} samples agree"


def _check_traffic_stop_go(a, rows, summ, outdir):
    """Other vehicles (census.vehicles) that move, stop for >= stop_samples observations, and move again."""
    by = {}
    for o in _obs(rows):
        for v in _get(o, "census.vehicles") or []:
            if isinstance(v, list) and len(v) >= 2:
                by.setdefault(v[0], []).append(v[1])
    mv, st, need = (
        a.get("moving_speed", 200),
        a.get("stop_speed", 20),
        a.get("stop_samples", 2),
    )
    good = 0
    for sp in by.values():
        state, run = 0, 0  # 0 nothing, 1 moved, 2 stopped long enough after moving
        for x in sp:
            if state == 0 and x >= mv:
                state = 1
            elif state == 1:
                run = run + 1 if x <= st else 0
                state = 2 if run >= need else 1
            elif state == 2 and x >= mv:
                good += 1
                break
    return good >= a.get(
        "min_vehicles", 1
    ), f"{good} of {len(by)} vehicles stopped and went on"


# ---- further assertion types over the same rows ----
def _tagged(o, tag):
    return ((o.get("census") or {}).get("tagged") or {}).get(tag) or []


def _check_boarded(a, rows, summ, outdir):
    """An actor with  (e.g. a passenger) moves toward the nearest  actor by >= approach_min cm and then leaves the
    world as a separate actor (destroyed, tag lost, hidden or attached) within board_dist cm of it."""
    vt = a.get("vehicle_tag", "Taxi")
    d = []
    for o in _obs(rows):
        ps, vs = _tagged(o, a["tag"]), _tagged(o, vt)
        if ps and vs:
            v0 = vs[0]["loc"]
            p = min(
                ps, key=lambda x: math.hypot(x["loc"][0] - v0[0], x["loc"][1] - v0[1])
            )
            d.append(
                (
                    o.get("frame", 0),
                    math.hypot(p["loc"][0] - v0[0], p["loc"][1] - v0[1]),
                    p,
                    v0,
                )
            )
    if not d:
        return False, f"{a['tag']} and {vt} never observed together"
    rx = "^" + re.escape(a["tag"]) + "$"
    gone = _events(rows, {"name": "destroy", "where": {"tags": rx}}) + _events(
        rows, {"name": "tag_lost", "where": {"tag": rx}}
    )
    last_d, state = (
        d[-1][1],
        (
            "attached"
            if d[-1][2].get("attached_to")
            else "hidden"
            if d[-1][2].get("hidden")
            else "present"
        ),
    )
    if gone:
        g = min(gone, key=lambda r: r.get("frame", 0))
        state = "gone"
        if isinstance(g.get("loc"), list):
            prev = [x for x in d if x[0] <= g.get("frame", 0)] or d
            v0 = prev[-1][3]
            last_d = math.hypot(g["loc"][0] - v0[0], g["loc"][1] - v0[1])
    approach = max(x[1] for x in d) - last_d
    ok = (
        state != "present"
        and last_d <= a.get("board_dist", 400)
        and approach >= a.get("approach_min", 150)
    )
    return (
        ok,
        f"{a['tag']} approached {approach:.0f} cm, {state} at {last_d:.0f} cm from {vt}",
    )


def _check_near_tag(a, rows, summ, outdir):
    """Player pawn within [min, max] cm (horizontal) of the nearest actor with the tag, at the end of the segment (or any sample)."""
    w = []
    for o in _obs(rows):
        pl = _get(o, "pawn.loc")
        ts = [x for x in _tagged(o, a["tag"]) if not x.get("ctl")]
        if pl and ts:
            w.append(
                min(math.hypot(x["loc"][0] - pl[0], x["loc"][1] - pl[1]) for x in ts)
            )
    if not w:
        return False, f"player and {a['tag']} never observed together"
    good = lambda x: a.get("min", 0) <= x <= a.get("max", 1e18)
    ok = good(w[-1]) if a.get("at", "final") == "final" else any(map(good, w))
    return ok, f"distance to {a['tag']}: final {w[-1]:.0f} cm, min {min(w):.0f}"


def _check_census_near(a, rows, summ, outdir):
    """Number of actors with the watched tag within r cm (horizontal) of (x, y) (census.tagged); at final|first|all|any."""
    x0, y0, r0 = a["near"]
    ns = []
    for o in _obs(rows):
        if not isinstance(o.get("census"), dict):
            continue
        ns.append(
            sum(
                1
                for t in _tagged(o, a["tag"])
                if not (a.get("visible") and t.get("hidden"))
                and math.hypot(t["loc"][0] - x0, t["loc"][1] - y0) <= r0
            )
        )
    if not ns:
        return False, "no census samples"
    sat = lambda n: a.get("min", 1) <= n <= a.get("max", 10**9)
    at = a.get("at", "any")
    ok = (
        sat(ns[-1])
        if at == "final"
        else sat(ns[0])
        if at == "first"
        else all(map(sat, ns))
        if at == "all"
        else any(map(sat, ns))
    )
    return (
        ok,
        f"{a['tag']} within {r0} cm of ({x0}, {y0}): final {ns[-1]}, max {max(ns)} ({len(ns)} samples)",
    )


def _check_reported_shown(a, rows, summ, outdir):
    """A reported number satisfies the rule AND is shown on screen: the final value (equals / min / max) or the change
    over the segment (delta_min / delta_max), and the final value appears in the on-screen text of one of the last "window" observations
    (default 6; commas removed, whole-number match). Reported-only values do not pass."""
    obs = _obs(rows)
    vals = [
        (i, v)
        for i, v in ((i, _get(o, f"reported.{a['key']}")) for i, o in enumerate(obs))
        if _num(v)
    ]
    if not vals:
        return False, f"{a['key']} not reported"
    v = vals[-1][1]
    ok = True
    if "equals" in a:
        ok = v == a["equals"]
    if "min" in a or "max" in a:
        ok = ok and a.get("min", -1e18) <= v <= a.get("max", 1e18)
    if "delta_min" in a or "delta_max" in a:
        d = v - vals[0][1]
        ok = ok and a.get("delta_min", -1e18) <= d <= a.get("delta_max", 1e18)
    sv = _shown_number(v)
    shown = False
    for o in obs[max(0, len(obs) - a.get("window", 6)) :]:
        txt = " ".join(
            _screen_text_parts(x, a)[0] for x in o.get("screen_text", [])
        ).replace(",", "")
        if re.search(r"(?<![\d.])" + re.escape(sv) + r"(?![\d])", txt):
            shown = True
            break
    return (
        ok and shown,
        f"{a['key']} {v} ({'shown' if shown else 'NOT shown'} on screen)",
    )


def _check_text_count(a, rows, summ, outdir):
    """Distinct on-screen texts: count in the last observation of the segment minus the count in the first (delta_min / delta_max),
    e.g. a UI panel opening (+N texts) or closing (-N texts)."""
    obs = [o for o in _obs(rows) if isinstance(o.get("screen_text"), list)]
    if len(obs) < 2:
        return False, "too few samples"
    cnt = lambda o: len(
        {
            _screen_text_parts(x, a)[0]
            for x in o["screen_text"]
            if _screen_text_parts(x, a)[0].strip()
        }
    )
    d = cnt(obs[-1]) - cnt(obs[0])
    return a.get("delta_min", -(10**9)) <= d <= a.get(
        "delta_max", 10**9
    ), f"on-screen texts {cnt(obs[0])} -> {cnt(obs[-1])} ({d:+d})"


def _check_probe_match(a, rows, summ, outdir):
    """Per-sample expectations on the verifier's own probe rows, matched by step name: `expect` is a list of {"name": N, then any of
    "field" + "min"/"max" (numeric field of the row; "at_x"/"at_y"/"at_z" = a coordinate of `at`), "blocked"/"ok"/"water": bool}.
    The last row of that name counts; a missing row fails its sample. Passes when matched / listed >= min_fraction (default 1)."""
    last = {}
    for r in rows:
        if (
            r.get("t") == "probe"
            and r.get("step") == a.get("step", r.get("step"))
            and isinstance(r.get("name"), str)
        ):
            last[r["name"]] = r
    ok = 0
    for e in a.get("expect") or []:
        r = last.get(e.get("name"))
        if r is None:
            continue
        good = True
        if "field" in e:
            f = e["field"]
            v = (
                r["at"][("at_x", "at_y", "at_z").index(f)]
                if f in ("at_x", "at_y", "at_z")
                and isinstance(r.get("at"), list)
                and len(r["at"]) == 3
                else r.get(f)
            )
            good = _num(v) and e.get("min", -1e18) <= v <= e.get("max", 1e18)
        for k in ("blocked", "ok", "water"):
            if k in e and bool(r.get(k)) != bool(e[k]):
                good = False
        ok += bool(good)
    n = len(a.get("expect") or [])
    if not n:
        raise InfraError("probe_match needs a non-empty expect list")
    return ok / n >= a.get("min_fraction", 1.0) - 1e-9, f"{ok}/{n} matched"


def _leg_sample(L, a):
    """Checks of one leg-pose sample (plugin `legs`: joints in the actor frame, x forward, y right, z up). Returns (ok, reason)."""
    import math

    g = lambda k: L.get(k) if isinstance(L.get(k), list) and len(L[k]) == 3 else None
    pel = g("pelvis")
    if not pel:
        return False, "no pelvis"
    sub = lambda u, v: [u[0] - v[0], u[1] - v[1], u[2] - v[2]]
    ln = lambda u: math.sqrt(sum(x * x for x in u))
    legs = []
    for sd in ("l", "r"):
        t, c, f, b = g("thigh_" + sd), g("calf_" + sd), g("foot_" + sd), g("ball_" + sd)
        if not (t and c and f):
            return False, f"no {sd} leg"
        legs.append((t, c, f, b))
    hh = L.get("hh")
    for sd, (t, c, f, b) in zip("lr", legs):
        th, sh = ln(sub(c, t)), ln(sub(f, c))
        leg = th + sh
        if sh < 1 or not (
            a.get("thigh_shin_min", 0.6) <= th / sh <= a.get("thigh_shin_max", 1.7)
        ):
            return False, f"{sd} thigh/shin {th:.0f}/{sh:.0f}"
        if (
            _num(hh)
            and hh > 0
            and not (a.get("leg_hh_min", 0.6) <= leg / hh <= a.get("leg_hh_max", 1.4))
        ):
            return False, f"{sd} leg {leg:.0f} vs capsule half height {hh:.0f}"
        if not f[2] < pel[2] - a.get("foot_below_frac", 0.5) * leg:
            return False, f"{sd} foot not below the pelvis"
        hf = sub(f, t)
        n2 = sum(x * x for x in hf) or 1.0
        k = sum(x * y for x, y in zip(sub(c, t), hf)) / n2
        perp = [
            c[i] - (t[i] + k * hf[i]) for i in range(3)
        ]  # knee offset from the hip-ankle line; must not point backwards
        if perp[0] < -a.get("knee_back_tol", 4.0):
            return False, f"{sd} knee bent backwards ({perp[0]:.0f} cm)"
        if b:
            fd = sub(b, f)
            hl = math.hypot(fd[0], fd[1])
            # (skipped while the foot is steeply pitched, e.g. at toe-off, where its horizontal direction is undefined)
            if hl > max(1.0, 0.5 * ln(fd)) and fd[0] / hl < a.get(
                "toe_forward_min", 0.3
            ):
                return (
                    False,
                    f"{sd} foot points {math.degrees(math.atan2(fd[1], fd[0])):.0f} deg off forward",
                )
    (tl, _, fl, _), (tr, _, fr, _) = legs
    if not tl[1] < tr[1]:
        return False, "left/right legs swapped"
    if _num(hh) and hh > 0:
        low = min(fl[2], fr[2]) + hh
        if not (a.get("foot_ground_min", -25) <= low <= a.get("foot_ground_max", 30)):
            return False, f"lower foot {low:.0f} cm from the capsule bottom"
    return True, "ok"


def _check_leg_pose(a, rows, summ, outdir):
    """Natural leg pose of the player (`source` "player", pawn.legs of each observation) or of census pawns (`source` "census", list
    entries with `legs`, optional tag / class filter): every sample (idle: speed <= max_speed, or moving: speed >= min_speed) must have
    the feet below the pelvis and the lower foot at the capsule bottom, knees not bent backwards, toes pointing forward, left leg on the
    left, and thigh/shin and leg/capsule proportions in range (see _leg_sample). A skeleton without recognisable leg bones gives no
    samples and fails ("not measurable"). Passes when ok / samples >= min_fraction with >= min_samples samples."""
    samp = []
    for o in _obs(rows):
        if a.get("source", "player") == "player":
            p = o.get("pawn") if isinstance(o.get("pawn"), dict) else {}
            if p.get("vehicle"):
                continue
            samp.append((p.get("speed") or 0, p.get("legs")))
        else:
            c = o.get("census") if isinstance(o.get("census"), dict) else {}
            for e in c.get("list") or []:
                if a.get("tag") and a["tag"] not in (e.get("tags") or []):
                    continue
                if a.get("class") and not re.search(
                    a["class"], e.get("class", ""), re.IGNORECASE
                ):
                    continue
                if e.get("character") is False or e.get("phys"):
                    continue
                samp.append((e.get("speed") or 0, e.get("legs")))
    samp = [
        (sp, L)
        for sp, L in samp
        if (sp <= a["max_speed"] if "max_speed" in a else sp >= a.get("min_speed", 0))
    ]
    # a mesh whose pelvis is far from its actor (> 100 cm horizontally) is ragdolling / knocked over (e.g. hit by a car): not a stance sample
    meas = [
        L
        for _, L in samp
        if isinstance(L, dict)
        and not (
            isinstance(L.get("pelvis"), list)
            and len(L["pelvis"]) == 3
            and math.hypot(L["pelvis"][0], L["pelvis"][1])
            > a.get("max_pelvis_offset", 100)
        )
    ]
    if not meas:
        return False, f"not measurable ({len(samp)} samples, no recognisable leg bones)"
    if len(meas) < a.get("min_samples", 5):
        return False, f"{len(meas)} measurable samples"
    res = [_leg_sample(L, a) for L in meas]
    ok = sum(r for r, _ in res)
    bad = [d for r, d in res if not r]
    return ok / len(meas) >= a.get(
        "min_fraction", 0.9
    ), f"{ok}/{len(meas)} natural leg poses" + (f"; e.g. {bad[0]}" if bad else "")


def _check_census_animated(a, rows, summ, outdir):
    """Characters are animated while they move: over the census lists of the segment, every sample of a pawn (not its first) that moves
    at >= min_speed, is character-sized (census `size` <= max_size, if reported), is a Character pawn (census `character`, when reported and
    characters_only, default true), is on screen (`rendered`, when rendered_only) and
    matches the optional tag / class filter counts (with rendered_only, it must also have been on screen at its previous
    observation, so the pose delta spans evaluated poses only; a sample fewer than min_gap_frames (8) after the pawn's previous one is skipped); it is animated when it has a skeletal mesh whose bones moved >= min_pose_mm since the
    previous observation. Passes when animated / counted >= min_fraction with >= min_samples counted samples."""
    seen, n, ok, prev_r, prev_f = set(), 0, 0, {}, {}
    for o in _obs(rows):
        c = o.get("census") if isinstance(o.get("census"), dict) else {}
        veh = {v[0] for v in c.get("vehicles") or [] if isinstance(v, list) and v}
        for e in c.get("list") or []:
            i = e.get("id")
            first = i not in seen
            seen.add(i)
            was_r = prev_r.get(i, True)
            prev_r[i] = e.get("rendered") is not False
            gap = (o.get("frame") or 0) - prev_f.get(i, -(10**9))
            prev_f[i] = o.get("frame") or 0
            if gap < a.get("min_gap_frames", 8):
                continue  # an extra obs row (e.g. at a trace mark) only frames after the previous one
            if first or i in veh:
                continue
            if (
                "max_speed" in a
            ):  # idle mode: pawns standing (speed <= max_speed) must still animate (an idle cycle, not a frozen pose)
                if e.get("speed", 0) > a["max_speed"]:
                    continue
            elif e.get("speed", 0) < a.get("min_speed", 50):
                continue
            if _num(e.get("size")) and e["size"] > a.get("max_size", 250):
                continue
            if a.get("characters_only", True) and e.get("character") is False:
                continue  # census from VERSION 7 plugins: ACharacter pawns only
            # rendered_only: on screen now and at the previous observation (the pose delta spans only evaluated poses)
            if a.get("rendered_only", True) and (
                e.get("rendered") is False or not was_r
            ):
                continue
            if a.get("tag") and a["tag"] not in (e.get("tags") or []):
                continue
            if a.get("class") and not re.search(
                a["class"], e.get("class", ""), re.IGNORECASE
            ):
                continue
            n += 1
            ok += bool(e.get("skel")) and (e.get("pose_d_mm") or 0) >= a.get(
                "min_pose_mm", 5
            )
    word = "standing" if "max_speed" in a else "moving"
    if n < a.get("min_samples", 10):
        return False, f"{n} {word} character samples"
    return ok / n >= a.get(
        "min_fraction", 0.8
    ), f"{ok}/{n} {word} character samples animated"


def _check_track_animated(a, rows, summ, outdir):
    """The player's skeleton animates while the pawn moves: over the track frames of the segment moving faster than moving_min (cm/s,
    from position differences), the fraction with pose_d_mm >= min_pose_mm (mean bone displacement per frame) is >= min_fraction.
    Idle mode (`moving_max` given): the frames at or below moving_max cm/s instead; optional `min_dev_mm`: a counted frame also needs
    pose_dev_mm (mean bone distance from the reference pose) >= min_dev_mm, so a frozen bind / T-pose does not pass."""
    tr = _track(rows)
    ser = _kin_series(tr, a.get("max_teleport", 3000))
    idle = (
        "moving_max" in a
    )  # idle mode: frames standing still (<= moving_max cm/s) must show an idle cycle, not a frozen pose
    mv = [
        q
        for _, h, _, q in ser
        if (h <= a["moving_max"] if idle else h >= a.get("moving_min", 50))
    ]
    word = "standing" if idle else "moving"
    if len(mv) < a.get("min_samples", 10):
        return False, f"{len(mv)} {word} frames"
    dev = a.get(
        "min_dev_mm"
    )  # optional: mean bone distance from the reference (bind) pose, e.g. not a T/A-pose
    an = sum(
        1
        for q in mv
        if (q.get("pose_d_mm") or 0) >= a.get("min_pose_mm", 3)
        and (dev is None or (q.get("pose_dev_mm") or 0) >= dev)
    )
    return an / len(mv) >= a.get(
        "min_fraction", 0.8
    ), f"{an}/{len(mv)} {word} frames animated" + (
        f" (and >= {dev} mm from the bind pose)" if dev is not None else ""
    )


def _check_reported_first(a, rows, summ, outdir):
    vals = [v for v in (_get(o, f"reported.{a['key']}") for o in _obs(rows)) if _num(v)]
    if not vals:
        return False, "missing"
    return a.get("min", -1e18) <= vals[0] <= a.get("max", 1e18), f"first {vals[0]}"


def _check_reported_changes(a, rows, summ, outdir):
    """How often a reported number goes up (direction up) or down between observations in the segment."""
    vals = [v for v in (_get(o, f"reported.{a['key']}") for o in _obs(rows)) if _num(v)]
    n = sum(
        1
        for x, y in zip(vals, vals[1:])
        if (y > x if a.get("direction", "up") == "up" else y < x)
    )
    return a.get("min", 0) <= n <= a.get(
        "max", 10**9
    ), f"{n} {a.get('direction', 'up')} steps"


PROBE_CHECKS = {
    "engine_event": _check_engine_event,
    "census": _check_census,
    "kinematics": _check_kinematics,
    "agrees": _check_agrees,
    "possessed": _check_possessed,
    "save_written": _check_save_written,
    "ragdoll": _check_ragdoll,
    "probe": _check_probe,
    "timing": _check_timing,
    "agrees_samples": _check_agrees_samples,
    "traffic_stop_go": _check_traffic_stop_go,
    "boarded": _check_boarded,
    "census_near": _check_census_near,
    "near_tag": _check_near_tag,
    "reported_first": _check_reported_first,
    "reported_changes": _check_reported_changes,
    "reported_shown": _check_reported_shown,
    "text_count": _check_text_count,
    "leg_pose": _check_leg_pose,
    "probe_match": _check_probe_match,
    "census_animated": _check_census_animated,
    "track_animated": _check_track_animated,
}


# ---------------------------------------------------------------- outputs
def _clear(path):
    """Remove whatever is at path (file, symlink or a planted directory) so os.replace can put the output there."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


def _atomic_json(path, obj):
    tmp = path + ".tmp"
    _clear(tmp)
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    _clear(path)
    os.replace(tmp, path)


def write_outputs(score, details, breakdown):
    os.makedirs(OUTD, exist_ok=True)
    _atomic_json(os.path.join(OUTD, "breakdown.json"), breakdown)
    _atomic_json(os.path.join(OUTD, "reward-details.json"), details)
    try:
        os.makedirs(ARTD, exist_ok=True)
        _clear(os.path.join(ARTD, "reward-details.json"))
        shutil.copy2(
            os.path.join(OUTD, "reward-details.json"),
            os.path.join(ARTD, "reward-details.json"),
        )
        jd = os.path.join(OUTD, "judge")
        if os.path.isdir(jd):
            shutil.rmtree(os.path.join(ARTD, "judge"), ignore_errors=True)
            shutil.copytree(jd, os.path.join(ARTD, "judge"))
    except Exception as e:
        log("warning: could not mirror judge/details to", ARTD, repr(e))
    # the reward files are written last, and only here
    _clear(os.path.join(OUTD, "reward.txt.tmp"))
    with open(os.path.join(OUTD, "reward.txt.tmp"), "w") as f:
        f.write(f"{score:.4f}\n")
    _clear(os.path.join(OUTD, "reward.txt"))
    os.replace(os.path.join(OUTD, "reward.txt.tmp"), os.path.join(OUTD, "reward.txt"))
    _atomic_json(os.path.join(OUTD, "reward.json"), {"reward": round(score, 4)})
    log("REWARD", f"{score:.4f}")


# ---------- root-side, opt-in save witness collection ----------
# Integrate at module scope. Uses only Python's standard library; no game-side claims or decode are trusted here.
import ctypes as _save_ctypes
import stat as _save_stat
import struct as _save_struct
import threading as _save_threading


class RootSaveWatcher:
    """Poll regular save bytes outside the game process; preserve hashes of intermediate overwritten saves.

    with RootSaveWatcher(uproject) as watcher:
        launch_game_and_wait()
        stop_game_processes()
    summary['save_witnesses'] = watcher.result()

    Never instantiate for legacy sessions. Baselines are not eligible changed-save evidence.
    Budgets cap bytes actually read, retained hashes, directory entries per scan and elapsed wall time.
    """

    def __init__(
        self,
        uproject,
        poll_s=0.25,
        max_file_bytes=16 * 1024 * 1024,
        max_total_bytes=64 * 1024 * 1024 * 1024,
        max_records=4096,
        max_scan_entries=4096,
        max_wall_s=10800,
        shutdown_s=2,
    ):
        if poll_s <= 0 or any(
            x <= 0
            for x in (
                max_file_bytes,
                max_total_bytes,
                max_records,
                max_scan_entries,
                max_wall_s,
                shutdown_s,
            )
        ):
            raise ValueError("save witness budgets must be positive")
        self.root = os.path.abspath(
            os.path.join(os.path.dirname(uproject), "Saved", "SaveGames")
        )
        self.poll_s, self.max_file_bytes, self.max_total_bytes = (
            poll_s,
            max_file_bytes,
            max_total_bytes,
        )
        self.max_records, self.max_scan_entries, self.max_wall_s = (
            max_records,
            max_scan_entries,
            max_wall_s,
        )
        self.shutdown_s = shutdown_s
        self._stop = _save_threading.Event()
        self._finish = _save_threading.Event()
        self._lock = _save_threading.Lock()
        self._thread = None
        self._records = []
        self._errors = []
        self._last = {}
        self._metadata = {}
        self._bytes = 0
        self._truncated = False
        self._started = None
        self._stopped = None
        self._unsafe = False
        self._notify_fd = None
        self._notify_lib = None
        self._notify_dirs = {}
        self._pending_writes = set()

    def _error(self, reason, unsafe=False):
        with self._lock:
            if reason not in self._errors and len(self._errors) < 32:
                self._errors.append(reason)
            self._unsafe = self._unsafe or unsafe

    def _budget(self, reason):
        with self._lock:
            self._truncated = True
        self._error(reason)
        self._stop.set()

    def _start_notifications(self):
        # Linux close-write notifications also witness identical-byte rewrites within one timestamp tick.
        try:
            lib = _save_ctypes.CDLL(None, use_errno=True)
            lib.inotify_init1.argtypes = [_save_ctypes.c_int]
            lib.inotify_init1.restype = _save_ctypes.c_int
            lib.inotify_add_watch.argtypes = [
                _save_ctypes.c_int,
                _save_ctypes.c_char_p,
                _save_ctypes.c_uint32,
            ]
            lib.inotify_add_watch.restype = _save_ctypes.c_int
            fd = lib.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if fd < 0:
                raise OSError(_save_ctypes.get_errno(), "inotify unavailable")
            self._notify_lib, self._notify_fd = lib, fd
        except (AttributeError, OSError):
            self._error(
                "save write notifications unavailable; metadata/hash observation only"
            )

    def _watch_directory(self, directory_fd, prefix):
        if self._notify_fd is None:
            return False
        # /proc/self/fd refers to our already securely opened directory, not a game-controlled symlink.
        wd = self._notify_lib.inotify_add_watch(
            self._notify_fd,
            os.fsencode(f"/proc/self/fd/{directory_fd}"),
            0x8 | 0x4 | 0x80 | 0x2,
        )
        if wd < 0:
            self._error("save directory notifications unavailable")
            return False
        self._notify_dirs[wd] = prefix
        return True

    def _drain_notifications(self):
        if self._notify_fd is None:
            return
        read_bytes = 0
        while read_bytes < 4 * 1024 * 1024:
            try:
                data = os.read(self._notify_fd, 65536)
            except BlockingIOError:
                return
            if not data:
                return
            read_bytes += len(data)
            offset = 0
            while offset + 16 <= len(data):
                wd, mask, _, size = _save_struct.unpack_from("iIII", data, offset)
                name = os.fsdecode(
                    data[offset + 16 : offset + 16 + size].split(b"\0", 1)[0]
                )
                offset += 16 + size
                if mask & 0x4000:
                    self._error("save notification queue overflow", unsafe=True)
                    return
                if mask & 0x8000:
                    self._notify_dirs.pop(wd, None)
                    continue
                if name and not mask & 0x40000000 and wd in self._notify_dirs:
                    self._pending_writes.add(self._notify_dirs[wd] + name)
                    if len(self._pending_writes) > self.max_scan_entries:
                        self._budget("save notification entry budget exceeded")
                        return
        self._budget("save notification read budget exceeded")

    def _close_notifications(self):
        if self._notify_fd is not None:
            os.close(self._notify_fd)
            self._notify_fd = None

    def _open_root(self):
        # O_NOFOLLOW on every component, with openat relative to an already opened parent, closes path replacement races.
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(os.path.sep, flags)
        try:
            for component in self.root.split(os.path.sep):
                if not component:
                    continue
                nxt = os.open(component, flags, dir_fd=fd)
                os.close(fd)
                fd = nxt
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _read_file(self, parent_fd, name, relative, initial, watched=False):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(name, flags, dir_fd=parent_fd)
        try:
            before = os.fstat(fd)
            if not _save_stat.S_ISREG(before.st_mode):
                self._error("non-regular save file rejected", unsafe=True)
                return
            if before.st_size > self.max_file_bytes:
                self._budget("save file size budget exceeded")
                return
            identity = (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
                before.st_ctime_ns,
            )
            # Successful directory notifications detect even writes hidden by timestamp resolution.
            if (
                watched
                and not initial
                and relative not in self._pending_writes
                and self._metadata.get(relative) == identity
            ):
                return
            # Without notifications, hash every poll rather than trusting coarse metadata alone.
            if before.st_size > self.max_total_bytes - self._bytes:
                self._budget("save read-byte budget exceeded")
                return
            h, size = hashlib.sha256(), 0
            while not self._stop.is_set():
                if size == before.st_size:
                    break
                remaining = min(
                    before.st_size - size,
                    self.max_file_bytes - size,
                    self.max_total_bytes - self._bytes,
                )
                if remaining <= 0:
                    self._budget("save read-byte budget exceeded")
                    return
                data = os.read(fd, min(1 << 20, remaining))
                self._bytes += len(data)
                size += len(data)
                if size > self.max_file_bytes or self._bytes > self.max_total_bytes:
                    self._budget("save read-byte budget exceeded")
                    return
                if not data:
                    break
                h.update(data)
            if self._stop.is_set():
                return
            after = os.fstat(fd)
            after_identity = (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            )
            if identity != after_identity or size != after.st_size:
                return  # file was being written; retry on the next poll, never witness torn bytes
            digest = h.hexdigest()
            content = (size, digest)
            previous_content, previous_identity = (
                self._last.get(relative),
                self._metadata.get(relative),
            )
            self._metadata[relative] = identity
            write_event = relative in self._pending_writes
            if (
                previous_content == content
                and previous_identity == identity
                and not write_event
            ):
                return
            self._pending_writes.discard(relative)
            self._last[relative] = content
            record = {
                "file": relative,
                "size": size,
                "sha256": digest,
                "wall_monotonic_s": time.monotonic(),
                "changed": not initial,
                "content_changed": previous_content != content,
                "write_identity": list(identity),
                "write_event": write_event,
            }
            with self._lock:
                if len(self._records) >= self.max_records:
                    self._truncated = True
                    self._stop.set()
                    return
                self._records.append(record)
        finally:
            os.close(fd)

    def _scan(self, initial=False):
        root_fd = None
        self._drain_notifications()
        entries_seen, present = 0, set()

        def walk(fd, prefix="", depth=0):
            nonlocal entries_seen
            if depth > 32:
                self._budget("save directory depth budget exceeded")
                return
            watched = self._watch_directory(fd, prefix)
            with os.scandir(fd) as entries:
                for entry in entries:
                    if self._stop.is_set():
                        return
                    entries_seen += 1
                    if entries_seen > self.max_scan_entries:
                        self._budget("save directory entry budget exceeded")
                        return
                    name = entry.name
                    relative = prefix + name
                    try:
                        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                        if _save_stat.S_ISLNK(info.st_mode):
                            self._error("symlink save path rejected", unsafe=True)
                            continue
                        if _save_stat.S_ISDIR(info.st_mode):
                            child = os.open(
                                name,
                                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=fd,
                            )
                            try:
                                walk(child, relative + "/", depth + 1)
                            finally:
                                os.close(child)
                        elif _save_stat.S_ISREG(info.st_mode):
                            present.add(relative)
                            self._read_file(fd, name, relative, initial, watched)
                        else:
                            self._error("non-regular save path rejected", unsafe=True)
                    except FileNotFoundError:
                        pass  # ordinary atomic replacement/removal
                    except OSError:
                        self._error(
                            "save entry could not be opened safely", unsafe=True
                        )

        try:
            root_fd = self._open_root()
            walk(root_fd)
            # Deletion followed by recreation of identical bytes is still a new save lifecycle.
            for relative in set(self._metadata) - present:
                self._metadata.pop(relative, None)
                self._last.pop(relative, None)
        except FileNotFoundError:
            self._metadata.clear()
            self._last.clear()  # games create Saved/SaveGames on their first save
        except OSError:
            self._error("save root could not be opened safely", unsafe=True)
        finally:
            if root_fd is not None:
                os.close(root_fd)

    def _run(self):
        try:
            while not self._stop.is_set() and not self._finish.wait(self.poll_s):
                if time.monotonic() - self._started > self.max_wall_s:
                    self._budget("save watcher wall budget exceeded")
                    break
                self._scan()
            if not self._stop.is_set():
                self._scan()  # stable final state, after caller stopped the game
        except Exception:
            self._error("save watcher failed", unsafe=True)
        finally:
            self._close_notifications()

    def __enter__(self):
        if self._started is not None:
            raise RuntimeError("save watcher cannot be reused")
        self._started = time.monotonic()
        self._start_notifications()
        self._scan(initial=True)
        self._thread = _save_threading.Thread(
            target=self._run, name="root-save-witness", daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        # Only the worker scans after startup, avoiding concurrent readers and imposing a bounded exit wait.
        self._finish.set()
        if self._thread:
            self._thread.join(self.shutdown_s)
        if self._thread and self._thread.is_alive():
            self._stop.set()
            self._error("save watcher shutdown budget exceeded", unsafe=True)
        self._stopped = time.monotonic()
        return False

    def result(self):
        with self._lock:
            return {
                "version": 1,
                "records": [dict(r) for r in self._records],
                "errors": list(self._errors),
                "truncated": self._truncated,
                "unsafe": self._unsafe,
                "bytes_read": self._bytes,
                "started_wall_monotonic_s": self._started,
                "stopped_wall_monotonic_s": self._stopped,
            }


def _audit_decoded_save(spec, rows, summ):
    """Bind decoded engine content to root-witnessed bytes or the existing final disk snapshot.

    Witnesses prove intermediate content existed on disk; separate milestone map/order/play evidence remains mandatory.
    Polling may miss extremely short-lived saves: fail closed, report a bot/infrastructure diagnostic, never invent a witness.
    """
    snap = summ.get("save_snapshot") or {}
    before, after = snap.get("before") or {}, snap.get("after") or {}
    changed = {
        k: v
        for k, v in after.items()
        if k not in before or [v[0], v[2]] != [before[k][0], before[k][2]]
    }
    collection = summ.get("save_witnesses") or {}
    # A rejected symlink/root/worker state cannot provide valid witnesses. Safe final-disk evidence remains available.
    witnessed = (
        []
        if collection.get("unsafe")
        else [r for r in collection.get("records", []) if r.get("changed")]
    )
    written = {
        r.get("file")
        for r in _events(
            rows, {"name": "save_file", "where": {"change": "created|modified"}}
        )
    }
    for r in _events(rows, {"name": "save_decoded"}):
        filename = r.get("file", "")
        if filename not in written or not re.search(
            spec.get("file_regex", "."), filename, re.IGNORECASE
        ):
            continue
        encoded = r.get("content_base64")
        if (
            not isinstance(encoded, str)
            or len(encoded) > spec.get("max_bytes", 64 * 1024 * 1024) * 4 / 3 + 4
        ):
            continue
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            continue
        digest = hashlib.sha256(data).hexdigest()

        def same_file(path):
            return os.path.normpath(path) == os.path.normpath(filename)

        final_bound = any(
            same_file(path) and v[0] == len(data) and v[2] == digest
            for path, v in changed.items()
        )
        witness_bound = any(
            same_file(w.get("file", ""))
            and w.get("size") == len(data)
            and w.get("sha256") == digest
            for w in witnessed
        )
        if not (final_bound or witness_bound):
            continue
        fields = r.get("fields") or {}
        if all(
            not (_num(_get(fields, key)) and not math.isfinite(_get(fields, key)))
            and _wmatch({key: _get(fields, key)}, {key: value})
            for key, value in spec.get("fields", {}).items()
        ):
            source = (
                "root intermediate witness"
                if witness_bound
                else "changed final disk bytes"
            )
            return True, f"decoded save bound to {source}: {filename} sha256={digest}"
    detail = "no decoded save matching root-witnessed disk bytes and required fields"
    if collection.get("truncated") or collection.get("unsafe"):
        detail += "; watcher evidence unavailable: " + ", ".join(
            collection.get("errors", [])
        )
    return False, detail


# ---------- opt-in completion audit and save-chained sessions ----------
def _audit_time(row):
    """Simulation seconds; engine rows use ms, observations use sim. Never use wall time for play evidence."""
    if _num(row.get("ms")):
        return row["ms"] / 1000.0
    if _num(row.get("sim")):
        return row["sim"]
    return row.get("frame", 0) / 30.0


def _audit_live_role_counts(rows, spec):
    """Opt-in public live-role ledger; raw callback rows are never rewritten.

    This witnesses a declared live-role terminal after real permitted damage, not
    a universal numeric-health/death inference. Unobserved roles fail closed.
    """
    cfg = spec.get("live_role_join")
    if not isinstance(cfg, dict):
        raise InfraError("live_role_join must be an object")
    allowed = {
        "max_prior_role_age_frames",
        "max_damage_to_loss_frames",
        "max_identities",
        "max_frame_rows",
        "health_guard",
    }
    if set(cfg) - allowed:
        raise InfraError("unknown live_role_join field")

    def bound(name, default, low, high):
        value = cfg.get(name, default)
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not low <= value <= high
        ):
            raise InfraError("invalid live-role bound: " + name)
        return value

    role_age = bound("max_prior_role_age_frames", 300, 1, 18000)
    scan_age = bound("max_damage_to_loss_frames", 2, 0, 120)
    max_ids = bound("max_identities", 4096, 1, 65536)
    max_frame = bound("max_frame_rows", 4096, 1, 65536)
    role, mode = spec.get("tag", "Enemy"), spec.get("death_mode", "terminal_health")
    if not isinstance(role, str) or not role or spec.get("death_tag", role) != role:
        raise InfraError("live-role join requires one exact public tag/death_tag")
    if mode not in ("tag_lost", "either"):
        raise InfraError("live-role join requires tag_lost or either mode")
    damage_age_s = spec.get("max_damage_age_s")
    if damage_age_s is not None and (
        not _num(damage_age_s) or not math.isfinite(damage_age_s) or damage_age_s < 0
    ):
        raise InfraError("invalid explicit live-role damage age")
    guard = cfg.get("health_guard")
    if guard is not None and (
        not isinstance(guard, dict)
        or set(guard) != {"field", "max"}
        or not isinstance(guard["field"], str)
        or not guard["field"]
        or not _num(guard["max"])
        or not math.isfinite(guard["max"])
    ):
        raise InfraError("invalid explicit live-role health guard")
    input_keys = spec.get("input_keys", [])
    input_age = spec.get("max_input_age_frames", 150)
    if (
        not isinstance(input_keys, list)
        or len(input_keys) > 64
        or any(not isinstance(k, str) or not k for k in input_keys)
        or not isinstance(input_age, int)
        or isinstance(input_age, bool)
        or not 0 <= input_age <= 18000
    ):
        raise InfraError("invalid live-role input contract")
    health_limit = spec.get("terminal_health_max", 0)
    if not _num(health_limit) or not math.isfinite(health_limit):
        raise InfraError("invalid terminal health maximum")
    health_limit = min(0, health_limit)

    def frame_of(row):
        value = row.get("frame")
        return (
            int(value)
            if _num(value)
            and math.isfinite(value)
            and value >= 0
            and int(value) == value
            else None
        )

    def world_ok(value):
        return (
            isinstance(value, str)
            and bool(value)
            or _num(value)
            and math.isfinite(value)
            and value > 0
        )

    def name_ok(value):
        return isinstance(value, str) and bool(value)

    def tags_have(value):
        return isinstance(value, list) and role in value

    def event(row):
        return (
            row.get("t") == "engine_event"
            and row.get("src") == "engine"
            and not row.get("probe")
        )

    def health_ok(row):
        value = _get(row, spec.get("health_field", "health"))
        return _num(value) and math.isfinite(value) and value <= health_limit

    # Epoch assignment uses raw map-load order, BEFORE chronological frame sorting.
    # A deferred spawn row can legitimately carry the preceding frame number.
    epochs, current, world = [], [], None
    for index, row in enumerate(rows):
        if event(row) and row.get("name") == "map_loaded":
            if current:
                epochs.append((world, current))
            world = row.get("world_id") if world_ok(row.get("world_id")) else None
            current = []
        if world is not None:
            current.append((index, row))
    if current:
        epochs.append((world, current))
    total_damage = total_kills = live_joins = health_joins = unavailable = ambiguous = (
        overflow
    ) = 0
    for epoch_world, raw in epochs:
        ordered = sorted(
            ((frame_of(r), i, r) for i, r in raw if frame_of(r) is not None),
            key=lambda p: (p[0], p[1]),
        )
        actors, lives, recent_keys, held = {}, [], {}, set()
        bad_epoch = False

        def state_for(actor):
            nonlocal bad_epoch
            if actor not in actors:
                if len(lives) >= max_ids:
                    bad_epoch = True
                    return None
                actors[actor] = {
                    "actor": actor,
                    "generation": 0,
                    "spawn": False,
                    "dead": False,
                    "invalid": False,
                    "pawn": False,
                    "role": None,
                    "role_live": False,
                    "loss": None,
                    "hit": None,
                    "terminal": None,
                    "damage": 0,
                    "kill": None,
                }
                lives.append(actors[actor])
            return actors[actor]

        def witness(actor, pawn, point):
            if not name_ok(actor) or pawn is not True:
                return
            state = state_for(actor)
            if state is None or state["invalid"] or state["dead"]:
                return
            # A freshly observed live role after a purported terminal invalidates
            # that pending role loss; no corpse-to-live inference or duplicate kill.
            if state["loss"] is not None and point > state["loss"]["point"]:
                if point[0] - state["loss"]["point"][0] <= scan_age:
                    if state["kill"] == "live":
                        state["kill"] = None
                state["loss"] = None
            state.update(pawn=True, role=point, role_live=True)

        def eligible_role(point, before):
            return (
                point is not None
                and point < before
                and point[1] < before[1]
                and 0 <= before[0] - point[0] <= role_age
            )

        def try_join(state, destroyed_this_frame):
            if state is None or state["invalid"] or state["kill"] or not state["hit"]:
                return
            hit = state["hit"]
            terminal = state["terminal"]
            if mode == "either" and terminal is not None:
                dt = terminal["point"][0] - hit["point"][0]
                # Callback reversal is permitted only in the SAME completed frame.
                if 0 <= dt and (damage_age_s is None or dt / 30.0 <= damage_age_s):
                    if hit["native_role"] or (
                        eligible_role(hit["role"], hit["point"])
                        and eligible_role(hit["role"], terminal["point"])
                    ):
                        state["kill"] = "health"
                        return
            loss = state["loss"]
            if loss is None or destroyed_this_frame:
                return
            dt = loss["point"][0] - hit["point"][0]
            if (
                dt < 0
                or dt > scan_age
                or damage_age_s is not None
                and dt / 30.0 > damage_age_s
            ):
                return
            if not (
                eligible_role(hit["role"], hit["point"])
                and eligible_role(hit["role"], loss["point"])
            ):
                return
            if guard is not None:
                value = _get(loss["row"], guard["field"])
                if not (_num(value) and math.isfinite(value) and value <= guard["max"]):
                    return
            state["kill"] = "live"

        position = 0
        while position < len(ordered) and not bad_epoch:
            end = position + 1
            f = ordered[position][0]
            while end < len(ordered) and ordered[end][0] == f:
                end += 1
            group = ordered[position:end]
            if len(group) > max_frame:
                bad_epoch = True
                break
            native = [
                r
                for _, _, r in group
                if event(r)
                and world_ok(r.get("world_id"))
                and r.get("world_id") == epoch_world
            ]
            spawn_counts, destroy_counts = {}, {}
            for row in native:
                if row.get("name") in ("spawn", "destroy") and name_ok(
                    row.get("actor")
                ):
                    counts = spawn_counts if row["name"] == "spawn" else destroy_counts
                    counts[row["actor"]] = counts.get(row["actor"], 0) + 1
            bad_names = {
                a
                for a in set(spawn_counts) | set(destroy_counts)
                if spawn_counts.get(a, 0) > 1
                or destroy_counts.get(a, 0) > 1
                or spawn_counts.get(a, 0)
                and destroy_counts.get(a, 0)
            }
            for actor in bad_names:
                relevant = actor in actors or any(
                    (
                        r.get("actor") == actor
                        and (tags_have(r.get("tags")) or r.get("tag") == role)
                    )
                    or r.get("victim") == actor
                    for r in native
                )
                if not relevant:
                    continue
                state = state_for(actor)
                if state is not None:
                    state["invalid"] = True
                    ambiguous += 1
            seen_damage = set()
            for _, index, row in group:
                point = (f, index)
                if (
                    row.get("t") in ("bot_input", "hold_key", "slate_key")
                    and row.get("src") == "bot"
                ):
                    if (
                        row.get("probe")
                        or row.get("ok") is False
                        or row.get("t") == "slate_key"
                        and row.get("handled") is False
                    ):
                        continue
                    key, action = row.get("key"), row.get("event")
                    if action in ("press", "slate_tap") and name_ok(key):
                        recent_keys[key] = point
                        if action == "press":
                            held.add(key)
                    elif action == "release":
                        held.discard(key)
                    continue
                if (
                    row.get("t") == "obs"
                    and row.get("src") in (None, "engine")
                    and not row.get("probe")
                    and world_ok(row.get("engine_world_id"))
                    and row.get("engine_world_id") == epoch_world
                ):
                    census = row.get("census")
                    if not isinstance(census, dict):
                        continue
                    entries = census.get("list", [])
                    if not isinstance(entries, list) or len(entries) > max_ids:
                        bad_epoch = True
                        break
                    counts = {}
                    relevant = set(actors)
                    for item in entries:
                        if not isinstance(item, dict) or not name_ok(item.get("id")):
                            continue
                        name = item["id"]
                        counts[name] = counts.get(name, 0) + 1
                        if tags_have(item.get("tags")):
                            relevant.add(name)
                    for name in relevant:
                        if counts.get(name, 0) > 1:
                            state = state_for(name)
                            if state is not None:
                                state["invalid"] = True
                                ambiguous += 1
                    for item in entries:
                        if isinstance(item, dict) and tags_have(item.get("tags")):
                            witness(item.get("id"), True, point)
                    continue
                if (
                    not event(row)
                    or not world_ok(row.get("world_id"))
                    or row.get("world_id") != epoch_world
                ):
                    continue
                kind, actor = row.get("name"), row.get("actor")
                if kind in ("spawn", "tag_gained", "tag_lost", "destroy") and name_ok(
                    actor
                ):
                    # Do not spend identity budget on unrelated decorated actors.
                    # A later independent role witness may establish a fresh identity,
                    # but cannot backfill any earlier damage.
                    if actor not in actors and (
                        kind == "destroy"
                        and not (mode == "either" and health_ok(row))
                        or kind in ("tag_gained", "tag_lost")
                        and row.get("tag") != role
                        or kind == "spawn"
                        and not tags_have(row.get("tags"))
                    ):
                        continue
                    state = state_for(actor)
                    if state is None or state["invalid"]:
                        continue
                    if kind == "spawn":
                        if state["dead"]:
                            if len(lives) >= max_ids:
                                bad_epoch = True
                                break
                            generation = state["generation"] + 1
                            state = {
                                "actor": actor,
                                "generation": generation,
                                "spawn": True,
                                "dead": False,
                                "invalid": False,
                                "pawn": row.get("pawn") is True,
                                "role": None,
                                "role_live": False,
                                "loss": None,
                                "hit": None,
                                "terminal": None,
                                "damage": 0,
                                "kill": None,
                            }
                            actors[actor] = state
                            lives.append(state)
                        elif (
                            state["spawn"]
                            or state["role"] is not None
                            or state["damage"]
                            or state["terminal"] is not None
                        ):
                            state["invalid"] = True
                            ambiguous += 1
                            continue
                        else:
                            state["spawn"] = True
                            state["pawn"] = row.get("pawn") is True
                        if tags_have(row.get("tags")):
                            witness(actor, row.get("pawn"), point)
                    elif kind == "tag_gained" and row.get("tag") == role:
                        witness(actor, row.get("pawn"), point)
                    elif kind == "tag_lost" and row.get("tag") == role:
                        # Synthetic destroy notifications are never live-role terminals.
                        prior = state["role"]
                        if (
                            row.get("destroyed") is False
                            and row.get("pawn") is True
                            and state["role_live"]
                            and not state["dead"]
                        ):
                            state["loss"] = {"point": point, "role": prior, "row": row}
                            try_join(state, actor in destroy_counts)
                        state["role_live"] = False
                    elif kind == "destroy":
                        if health_ok(row):
                            state["terminal"] = {"point": point, "row": row}
                            try_join(state, True)
                        elif (
                            state["kill"] == "live"
                            and state["loss"]
                            and state["loss"]["point"][0] == f
                        ):
                            state["kill"] = None
                        state["dead"] = True
                        state["role_live"] = False
                    continue
                if kind != "damage" or not name_ok(row.get("victim")):
                    continue
                amount = row.get("amount")
                if not (
                    _num(amount)
                    and math.isfinite(amount)
                    and amount > 0
                    and row.get("victim_pawn") is True
                ):
                    continue
                native_role = tags_have(row.get("victim_tags"))
                state = actors.get(row["victim"])
                if state is None and mode == "either" and native_role:
                    state = state_for(row["victim"])
                if state is None or state["invalid"]:
                    unavailable += 1
                    continue
                role_point = state["role"]
                if not eligible_role(role_point, point):
                    unavailable += 1
                    if not (mode == "either" and native_role):
                        continue
                same_loss = state["loss"] is not None and state["loss"]["point"][0] == f
                same_death = (
                    state["terminal"] is not None and state["terminal"]["point"][0] == f
                )
                if (
                    not state["role_live"]
                    and not same_loss
                    and not same_death
                    and not (mode == "either" and native_role)
                ):
                    continue
                if state["dead"] and not same_death:
                    continue
                player = any(
                    row.get(k) is True
                    for k in ("by_player", "instigator_is_player", "causer_is_player")
                )
                ally = False
                for config, field in (
                    ("allow_causer_tags", "causer_tags"),
                    ("allow_instigator_tags", "instigator_tags"),
                ):
                    values = row.get(field, [])
                    if spec.get(config) and isinstance(values, list):
                        ally = ally or any(
                            isinstance(t, str) and re.fullmatch(spec[config], t)
                            for t in values
                        )
                input_ok = not input_keys or any(
                    k in recent_keys
                    and recent_keys[k][1] < index
                    and (k in held or 0 <= f - recent_keys[k][0] <= input_age)
                    for k in input_keys
                )
                if not (ally or player and input_ok) or not _wmatch(
                    row, spec.get("damage_where")
                ):
                    continue
                # Duplicate serialized callback rows cannot inflate the optional ledger.
                signature = json.dumps(
                    row, sort_keys=True, separators=(",", ":"), allow_nan=True
                )
                if signature in seen_damage:
                    continue
                seen_damage.add(signature)
                state["damage"] += 1
                state["hit"] = {
                    "point": point,
                    "role": role_point,
                    "native_role": native_role,
                }
                try_join(state, state["actor"] in destroy_counts)
            position = end
        if bad_epoch:
            overflow += 1
            continue
        for state in lives:
            if state["invalid"]:
                continue
            total_damage += state["damage"]
            if state["kill"]:
                total_kills += 1
            if state["kill"] == "live":
                live_joins += 1
            if state["kill"] == "health":
                health_joins += 1
    return {
        "damage": total_damage,
        "kills": total_kills,
        "live_role_joins": live_joins,
        "terminal_health_joins": health_joins,
        "live_role_unavailable": unavailable,
        "live_role_ambiguous_lifecycles": ambiguous,
        "live_role_overflow_epochs": overflow,
    }


def _exclude_player_victims(rows):
    # Assign native map epochs in raw order, then resolve spawn generations by
    # native frame within each epoch/world/actor. Deferred spawn discovery must
    # not split a life after its first actual hit. Preserve returned raw order.
    epoch, actors, keys, tainted = 0, {}, {}, set()

    def frame(r):
        f = r.get("frame")
        return f if _num(f) and math.isfinite(f) and f >= 0 and int(f) == f else None

    def player_hit(r):
        amount = r.get("amount")
        return (
            _num(amount)
            and math.isfinite(amount)
            and amount > 0
            and any(
                r.get(k) is True
                for k in ("by_player", "causer_is_player", "instigator_is_player")
            )
        )

    for index, r in enumerate(rows):
        if (
            r.get("t") != "engine_event"
            or r.get("src") not in (None, "engine")
            or r.get("probe")
        ):
            continue
        kind = r.get("name")
        if kind == "map_loaded":
            epoch += 1
        if kind not in ("spawn", "destroy", "damage"):
            continue
        actor = r.get("victim" if kind == "damage" else "actor")
        identity = (epoch, r.get("world_id"), actor)
        actors.setdefault(identity, []).append((index, r))
    for identity, events in actors.items():
        # Unordered/missing native frames cannot safely distinguish lives.
        # A player hit in such an identity conservatively excludes its damage.
        if any(frame(r) is None for _, r in events):
            if any(r.get("name") == "damage" and player_hit(r) for _, r in events):
                for index, r in events:
                    if r.get("name") == "damage":
                        keys[index] = {identity + (0,)}
                tainted.add(identity + (0,))
            continue
        frames = {}
        for index, r in events:
            frames.setdefault(frame(r), []).append((index, r))
        generation = 0
        for f in sorted(frames):
            group = frames[f]
            spawns = sum(r.get("name") == "spawn" for _, r in group)
            # The completed frame cannot order damage against same-frame spawn
            # or destroy/respawn boundaries. Bind it to all adjacent generations;
            # a player hit taints every possible life instead of washing it away.
            candidates = {
                identity + (g,) for g in range(generation, generation + spawns + 1)
            }
            for index, r in group:
                if r.get("name") != "damage":
                    continue
                keys[index] = candidates
                if player_hit(r):
                    tainted.update(candidates)
            generation += spawns
    return [r for i, r in enumerate(rows) if not (keys.get(i, set()) & tainted)]


def _audit_combat_counts(rows, spec):
    """Correlate role-bearing real damage with a declared terminal signal in one map epoch.

    tag_lost is an opt-in PUBLIC live-role contract, never destruction's synthetic tag loss.
    Health projection remains available only where the brief declares a generic numeric observation.
    """
    if "exclude_victims_damaged_by_player" in spec:
        if type(spec["exclude_victims_damaged_by_player"]) is not bool:
            raise InfraError("invalid player-victim exclusion")
        if spec["exclude_victims_damaged_by_player"]:
            rows = _exclude_player_victims(rows)
    if "live_role_join" in spec:
        return _audit_live_role_counts(rows, spec)
    mode = spec.get("death_mode", "terminal_health")
    if mode not in ("terminal_health", "tag_lost", "either"):
        raise InfraError("unknown death evidence mode")
    role = spec.get("tag", "Enemy")
    death_tag = spec.get("death_tag", role)
    hit, killed, damage_count, recent_keys, held_keys = {}, 0, 0, {}, set()
    forward = bool(spec.get("allow_same_frame_terminal", False))
    bound = spec.get("max_same_frame_terminals", 4096)
    if forward and (
        not isinstance(bound, int) or isinstance(bound, bool) or not 1 <= bound <= 65536
    ):
        raise InfraError("invalid same-frame terminal audit bound")
    ordered = sorted(rows, key=lambda x: (x.get("frame", 0), _audit_time(x)))
    pending, lifecycle, counted, auth_keys, auth_held, epoch_maps = (
        {},
        {},
        set(),
        {},
        set(),
        {},
    )
    epoch, frame_seen, joins, overflow_frames = 0, object(), 0, 0

    def identity(row, actor, current_epoch):
        frame, world = row.get("frame"), row.get("world_id")
        if not (
            isinstance(actor, str)
            and actor
            and _num(frame)
            and math.isfinite(frame)
            and frame >= 0
            and int(frame) == frame
        ):
            return None
        if world is None:
            observed = epoch_maps.get(current_epoch)
            # Legacy engine rows have no world id. Only an established, uninterrupted engine map epoch can bind them.
            if not observed or not observed[0] or observed[1] is not None:
                return None
            world = ("map_epoch", current_epoch)
        elif not (
            isinstance(world, str) and world or _num(world) and math.isfinite(world)
        ):
            return None
        return current_epoch, world, frame, actor

    for index, r in enumerate(ordered):
        if forward and r.get("frame") != frame_seen:
            frame_seen = r.get("frame")
            pending.clear()
            lifecycle.clear()
            counted.clear()
            epoch_maps = {epoch: epoch_maps[epoch]} if epoch in epoch_maps else {}
            peek_epoch, scan, overflow, stored = epoch, index, False, 0
            # Inspect the COMPLETED frame for reuse before joining a later callback. Raw rows retain their original order.
            while scan < len(ordered) and ordered[scan].get("frame") == frame_seen:
                item = ordered[scan]
                if item.get("t") == "engine_event" and item.get("src") in (
                    None,
                    "engine",
                ):
                    if item.get("name") == "map_loaded":
                        peek_epoch += 1
                        epoch_maps[peek_epoch] = (
                            item.get("map")
                            if isinstance(item.get("map"), str)
                            else None,
                            item.get("world_id"),
                        )
                    if item.get("name") in ("spawn", "destroy"):
                        key = identity(item, item.get("actor"), peek_epoch)
                        if key is not None:
                            if stored >= bound:
                                overflow = True
                            else:
                                events = lifecycle.setdefault(
                                    key, {"spawn": [], "destroy": []}
                                )
                                events[item["name"]].append(scan)
                                stored += 1
                scan += 1
            if overflow:
                lifecycle.clear()
                overflow_frames += 1
        if (
            r.get("t") in ("bot_input", "hold_key", "slate_key")
            and r.get("src") == "bot"
        ):
            if r.get("ok") is False:
                continue
            key, event = r.get("key"), r.get("event")
            if forward and r.get("ok") is not False:
                if event in ("press", "slate_tap"):
                    auth_keys[key] = r.get("frame", 0)
                    if event == "press":
                        auth_held.add(key)
                elif event == "release":
                    auth_held.discard(key)
            if event in ("press", "slate_tap"):
                recent_keys[key] = r.get("frame", 0)
                if event == "press":
                    held_keys.add(key)
            elif event == "release":
                held_keys.discard(key)
            continue
        if r.get("t") != "engine_event":
            continue
        if forward and r.get("src") not in (None, "engine"):
            continue
        if r.get("name") == "map_loaded":
            hit.clear()
            recent_keys.clear()
            held_keys.clear()
            if forward:
                epoch += 1
                pending.clear()
                auth_keys.clear()
                auth_held.clear()
            continue
        if (
            r.get("name") == "damage"
            and not r.get("probe")
            and _num(r.get("amount"))
            and math.isfinite(r["amount"])
            and r["amount"] > 0
        ):
            player = (
                r.get("by_player")
                or r.get("instigator_is_player")
                or r.get("causer_is_player")
            )
            ally = False
            for config, field in (
                ("allow_causer_tags", "causer_tags"),
                ("allow_instigator_tags", "instigator_tags"),
            ):
                if spec.get(config):
                    ally = ally or any(
                        re.fullmatch(spec[config], t) for t in r.get(field, [])
                    )
            input_ok = True
            if spec.get("input_keys"):
                limit = spec.get("max_input_age_frames", 150)
                input_ok = any(
                    key in recent_keys
                    and (
                        key in held_keys
                        or 0 <= r.get("frame", 0) - recent_keys[key] <= limit
                    )
                    for key in spec["input_keys"]
                )
            permitted = ally or player and input_ok
            if (
                permitted
                and _wmatch(r, {"victim_tags": role})
                and _wmatch(r, spec.get("damage_where"))
                and r.get("victim")
            ):
                hit[r["victim"]] = _audit_time(r)
                damage_count += 1
                if forward:
                    key = identity(r, r["victim"], epoch)
                    strict_input = (
                        ally
                        or not spec.get("input_keys")
                        or any(
                            k in auth_keys
                            and (
                                k in auth_held
                                or 0
                                <= r.get("frame", 0) - auth_keys[k]
                                <= spec.get("max_input_age_frames", 150)
                            )
                            for k in spec["input_keys"]
                        )
                    )
                    if (
                        key is not None
                        and key in pending
                        and key not in counted
                        and strict_input
                    ):
                        killed += 1
                        joins += 1
                        hit.pop(r["victim"], None)
                        pending.pop(key, None)
                        counted.add(key)
        actor = r.get("actor")
        terminal = False
        if (
            mode in ("tag_lost", "either")
            and r.get("name") == "tag_lost"
            and r.get("tag") == death_tag
            and r.get("destroyed") is False
        ):
            terminal = True
        if mode in ("terminal_health", "either") and r.get("name") == "destroy":
            health = _get(r, spec.get("health_field", "health"))
            terminal = (
                _num(health)
                and math.isfinite(health)
                and health <= spec.get("terminal_health_max", 0)
            )
        consumed = False
        if terminal and actor in hit:
            dt = _audit_time(r) - hit[actor]
            if 0 <= dt <= spec.get("max_damage_age_s", float("inf")):
                killed += 1
                hit.pop(actor, None)
                consumed = True
                if forward:
                    key = identity(r, actor, epoch)
                    if key is not None:
                        counted.add(key)
        if (
            forward
            and terminal
            and r.get("name") == "destroy"
            and mode in ("terminal_health", "either")
            and not consumed
        ):
            health = _get(r, spec.get("health_field", "health"))
            key = identity(r, actor, epoch)
            life = lifecycle.get(key, {})
            if (
                key is not None
                and key not in counted
                and _num(health)
                and math.isfinite(health)
                and health <= 0
                and len(life.get("destroy", [])) == 1
                and not any(pos > index for pos in life.get("spawn", []))
            ):
                pending[key] = index
    result = {"damage": damage_count, "kills": killed}
    if forward:
        result.update(
            same_frame_terminal_joins=joins,
            same_frame_terminal_overflow_frames=overflow_frames,
        )
    return result


def _audit_kills(rows, spec):
    return _audit_combat_counts(rows, spec)["kills"]


def _contains_input_dispatch(a):
    return a.get("type") == "input_dispatch" or (
        a.get("type") in ("all", "any")
        and any(_contains_input_dispatch(s) for s in a.get("asserts", []))
    )


def _input_dispatch_segment(rows, start, end):
    """Raw mark bounds; borrow only native load context, never earlier dispatches."""
    if not start and not end:
        return rows
    lower = (
        next(
            (
                i
                for i, r in enumerate(rows)
                if r.get("t") == "mark"
                and r.get("name") == start
                and not r.get("probe")
            ),
            None,
        )
        if start
        else 0
    )
    if lower is None:
        return []
    upper = (
        next(
            (
                i
                for i in range(lower, len(rows))
                if rows[i].get("t") == "mark"
                and rows[i].get("name") == end
                and not rows[i].get("probe")
            ),
            None,
        )
        if end
        else len(rows) - 1
    )
    if upper is None:
        return []
    boundary = next(
        (
            r
            for r in reversed(rows[:lower])
            if r.get("t") == "engine_event"
            and r.get("name") == "map_loaded"
            and r.get("src") == "engine"
            and not r.get("probe")
        ),
        None,
    )
    selected = rows[lower : upper + 1]
    return [boundary] + selected if boundary is not None else selected


def _check_input_dispatch(a, rows, summ, outdir):
    """Opt-in attempted dispatch only; compose with independent outcome assertions.

    Schema/filter mirror input_before_observed. Missing legacy key/tooltip flags
    remain valid; explicit failed flags never do. This does not prove acceptance.
    """
    if set(a) - {"type", "input", "min", "max", "source_map", "start", "end"}:
        raise InfraError("unknown input_dispatch option")
    for k in ("start", "end"):
        if k in a and (not isinstance(a[k], str) or not a[k]):
            raise InfraError("invalid input_dispatch mark")
    low, high = a.get("min", 1), a.get("max", 10000000)
    if (
        type(low) is not int
        or not 1 <= low <= 10000000
        or type(high) is not int
        or not low <= high <= 10000000
    ):
        raise InfraError("invalid input_dispatch count bounds")
    try:
        if "source_map" in a and (
            not isinstance(a["source_map"], str) or not a["source_map"]
        ):
            raise ValueError()
        source = (
            re.compile(a["source_map"], re.IGNORECASE) if "source_map" in a else None
        )
    except (ValueError, re.error):
        raise InfraError("invalid source_map regex")
    inp = a.get("input")
    if not isinstance(inp, dict) or set(inp) - {
        "kind",
        "key",
        "requested_pattern",
        "matched_text",
        "button",
    }:
        raise InfraError("invalid input specification")
    kind = inp.get("kind")
    if kind not in (
        "key",
        "slate_key",
        "click_text",
        "tooltip_click",
        "button_region_click",
        "drag",
    ):
        raise InfraError("input kind required")
    requested = inp.get("requested_pattern")
    requested = requested if isinstance(requested, list) else [requested]
    if kind in ("key", "slate_key"):
        if (
            not isinstance(inp.get("key"), str)
            or not inp["key"]
            or set(inp) - {"kind", "key"}
        ):
            raise InfraError("key input needs only a literal key")
    elif kind == "drag":
        if set(inp) - {"kind", "button"}:
            raise InfraError("drag accepts only an optional literal button")
        if "button" in inp and (
            not isinstance(inp["button"], str) or not inp["button"]
        ):
            raise InfraError("invalid button")
    elif kind == "button_region_click":
        if set(inp) - {"kind", "button"}:
            raise InfraError(
                "button_region_click accepts only an optional literal button"
            )
        if "button" in inp and (
            not isinstance(inp["button"], str) or not inp["button"]
        ):
            raise InfraError("invalid button")
    else:
        if not requested or not all(isinstance(x, str) and x for x in requested):
            raise InfraError("requested_pattern required")
        if "key" in inp:
            raise InfraError("key not valid for pointer input")
        if "button" in inp and (
            not isinstance(inp["button"], str) or not inp["button"]
        ):
            raise InfraError("invalid button")
    try:
        hit = (
            re.compile(inp["matched_text"], re.IGNORECASE)
            if isinstance(inp.get("matched_text"), str) and inp["matched_text"]
            else None
        )
        if kind == "click_text" and hit is None:
            raise ValueError()
        if kind == "tooltip_click" and "matched_text" in inp:
            raise ValueError()
        if kind in ("click_text", "tooltip_click"):
            for pattern in requested:
                re.compile(pattern, re.IGNORECASE)
    except (ValueError, TypeError, re.error):
        raise InfraError("invalid pointer pattern/matched_text")

    def frame(r):
        f = r.get("frame")
        return f if type(f) is int and f >= 0 else None

    def native(r):
        return (
            r.get("t") == "engine_event"
            and r.get("src") == "engine"
            and not r.get("probe")
            and frame(r) is not None
        )

    def dispatch(r):
        # Same canonical producer rows and dispatch failure filters as input_before_observed.
        if (
            r.get("src") != "bot"
            or r.get("probe")
            or frame(r) is None
            or ("ok" in r and r["ok"] is not True)
            or ("handled" in r and r["handled"] is not True)
            or r.get("success") is False
            or r.get("failed")
            or r.get("outcome") in ("failed", "blocked", "timeout")
            or r.get("reason") in ("invalid_key", "unhandled", "blocked", "failed")
        ):
            return False
        if (
            r.get("unhandled")
            or r.get("invalid")
            or r.get("event") in ("release", "released")
        ):
            return False
        if "mouse_route" in r and r["mouse_route"] not in ("slate", "player"):
            return False
        if kind == "key":
            return (
                r.get("t") == "bot_input"
                and r.get("event") == "press"
                and r.get("key") == inp["key"]
            )
        if kind == "slate_key":
            return (
                r.get("t") == "slate_key"
                and r.get("event") == "press"
                and r.get("key") == inp["key"]
                and r.get("handled") is True
            )
        if kind == "button_region_click":
            return (
                r.get("t") == "bot_ui"
                and r.get("action") == "button_region_click"
                and r.get("ok") is True
                and r.get("mouse_route") in ("slate", "player")
                and r.get("space", "screen") == "screen"
                and all(
                    isinstance(r.get(k), str) and bool(r[k].strip())
                    for k in ("widget_path", "button")
                )
                and all(
                    type(r.get(k)) in (int, float) and math.isfinite(r[k]) and r[k] >= 0
                    for k in ("x", "y")
                )
                and ("button" not in inp or r.get("button") == inp["button"])
            )
        if kind == "click_text":
            if (
                not (
                    r.get("t") == "click_text"
                    or r.get("t") == "bot_ui"
                    and r.get("action") == "click_text"
                )
                or r.get("ok") is not True
                or r.get("pattern") not in requested
                or not isinstance(r.get("hit"), str)
                or not hit.fullmatch(r["hit"])
            ):
                return False
            try:
                if not re.search(r["pattern"], r["hit"], re.IGNORECASE):
                    return False
            except re.error:
                return False
        elif (
            r.get("t") != "bot_ui"
            or r.get("action") != "tooltip_click"
            or r.get("mouse_route") not in ("slate", "player")
            or r.get("item_text") not in requested
        ):
            return False
        return "button" not in inp or r.get("button") == inp["button"]

    def context_ok(load, latest, r):
        active_map, active_world = None, None
        for row in (load, latest, r):
            if row is None:
                continue
            if frame(row) is None or frame(row) > frame(r):
                return False
            if "map" in row:
                value = row["map"]
                if (
                    not isinstance(value, str)
                    or not value
                    or active_map is not None
                    and value != active_map
                ):
                    return False
                active_map = value
            world_key = "engine_world_id" if row.get("t") == "obs" else "world_id"
            if world_key in row:
                value = row[world_key]
                if not (
                    (type(value) is int and value > 0)
                    or (isinstance(value, str) and value)
                ):
                    return False
                if active_world is not None and (
                    type(value) is not type(active_world) or value != active_world
                ):
                    return False
                active_world = value
        return (
            source is None
            or active_map is not None
            and source.search(active_map) is not None
        )

    rows = _input_dispatch_segment(rows, a.get("start"), a.get("end"))
    if _asset_observer_unavailable(summ) or any(
        r.get("t") == "probe"
        and r.get("step") == "capture_failure"
        and not (
            summ.get("asset_not_ready_policy") == "missing_capture"
            and _asset_capture_failure(r)
        )
        for r in rows
    ):
        return False, "input dispatch unavailable: observer failure"
    if kind == "drag":

        def drag_endpoint(r):
            if (
                r.get("t") != "drag"
                or r.get("src") != "bot"
                or r.get("probe")
                or frame(r) is None
                or r.get("handled") is not True
            ):
                return False
            if (
                ("ok" in r and r["ok"] is not True)
                or r.get("success") is False
                or r.get("failed")
                or r.get("unhandled")
                or r.get("invalid")
                or r.get("outcome") in ("failed", "blocked", "timeout")
                or r.get("reason") in ("invalid_key", "unhandled", "blocked", "failed")
            ):
                return False
            if "mouse_route" in r and r["mouse_route"] not in ("slate", "player"):
                return False
            return (
                isinstance(r.get("button"), str)
                and bool(r["button"])
                and ("button" not in inp or r["button"] == inp["button"])
                and all(
                    type(r.get(k)) in (int, float) and math.isfinite(r[k])
                    for k in ("x", "y")
                )
            )

        def drag_context(load, latest, r):
            if not context_ok(load, latest, r):
                return None
            world, active_map = None, None
            # Native context supplies the world; a bot row cannot invent it by itself.
            for row in (load, latest):
                if row is None:
                    continue
                key = "engine_world_id" if row.get("t") == "obs" else "world_id"
                if key in row:
                    world = row[key]
                if "map" in row:
                    active_map = row["map"]
            if not (
                (type(world) is int and world > 0)
                or isinstance(world, str)
                and bool(world)
            ):
                return None
            return (type(world), world, active_map)

        load, latest, current, pending, count = None, None, None, {}, 0
        for r in rows:
            if native(r) and r.get("name") == "map_loaded":
                load, latest = r, None
                pending.clear()
                current = drag_context(load, latest, r)
                continue
            if (
                r.get("t") == "obs"
                and r.get("src") in (None, "engine")
                and not r.get("probe")
            ):
                latest = r
                observed = drag_context(load, latest, r)
                if (
                    observed is None
                    or current is not None
                    and (
                        observed[:2] != current[:2]
                        or observed[2] is not None
                        and current[2] is not None
                        and observed[2] != current[2]
                    )
                ):
                    pending.clear()
                current = observed
                continue
            if r.get("t") != "drag":
                continue
            phase, button = r.get("phase"), r.get("button")
            if phase == "move":
                continue  # Actual move rows may be unhandled; only genuine endpoints establish the gesture.
            if not isinstance(button, str) or not button:
                if phase in ("press", "release", "cancelled"):
                    pending.clear()
                continue
            if phase == "cancelled":
                pending.pop(button, None)
                continue
            if phase not in ("press", "release"):
                continue
            previous = pending.pop(button, None)
            if not drag_endpoint(r):
                continue
            context = drag_context(load, latest, r)
            if context is None:
                continue
            if phase == "press":
                pending[button] = (frame(r), context)
                continue
            if previous is not None:
                pressed, initial = previous
                if (
                    frame(r) >= pressed
                    and context[:2] == initial[:2]
                    and (
                        context[2] is None
                        or initial[2] is None
                        or context[2] == initial[2]
                    )
                ):
                    count += 1
        return low <= count <= high, f"actual drag dispatches: {count}"

    load, latest, matches = None, None, []
    for r in rows:
        if native(r) and r.get("name") == "map_loaded":
            load, latest = r, None
            continue
        if (
            r.get("t") == "obs"
            and r.get("src") in (None, "engine")
            and not r.get("probe")
        ):
            latest = r
            continue
        if dispatch(r) and context_ok(load, latest, r):
            matches.append(frame(r))
    n = len(matches)
    return low <= n <= high, f"actual {kind} dispatches: {n}"


def _audit_input_projectile_outcome(a, rows):
    """Public input/debit/projectile/terminal join; ordinary damage is optional.

    This establishes a bounded outcome with competing observed damage excluded,
    not an unobserved final-blow attribution. Raw evidence is never modified.
    """
    allowed = {
        "type",
        "after_mark",
        "input_key",
        "counter_key",
        "debit",
        "projectile_tag",
        "victim_tag",
        "unchanged_keys",
        "forbidden_keys",
        "max_before_age_frames",
        "throw_window_frames",
        "death_window_frames",
        "death_mode",
        "health_field",
        "min_throws",
        "min_deaths",
    }
    if set(a) - allowed:
        raise InfraError("unknown input_projectile_outcome option")

    def finite(v):
        return type(v) in (int, float) and math.isfinite(v)

    def frame(r):
        f = r.get("frame")
        return f if type(f) is int and f >= 0 else None

    for key in (
        "after_mark",
        "input_key",
        "counter_key",
        "projectile_tag",
        "victim_tag",
    ):
        if not isinstance(a.get(key), str) or not a[key]:
            raise InfraError("missing nonempty " + key)
    debit = a.get("debit", 1)
    if not finite(debit) or debit <= 0:
        raise InfraError("debit must be positive finite")
    limits = {}
    for key, default, lower in [
        ("max_before_age_frames", 45, 0),
        ("throw_window_frames", 90, 0),
        ("death_window_frames", 240, 0),
        ("min_throws", 1, 1),
        ("min_deaths", 0, 0),
    ]:
        v = a.get(key, default)
        if type(v) is not int or not lower <= v <= 10000000:
            raise InfraError("invalid " + key)
        limits[key] = v
    if limits["death_window_frames"] < limits["throw_window_frames"]:
        raise InfraError("death window precedes throw window")
    for key in ("unchanged_keys", "forbidden_keys"):
        v = a.get(key, [])
        if (
            not isinstance(v, list)
            or any(not isinstance(k, str) or not k for k in v)
            or len(set(v)) != len(v)
        ):
            raise InfraError(key + " must be a list of distinct nonempty strings")
    mode = a.get("death_mode", "either")
    if mode not in ("tag_lost", "terminal_health", "either"):
        raise InfraError("invalid death_mode")
    health = a.get("health_field", "numeric.Health")
    if not isinstance(health, str) or not health:
        raise InfraError("invalid health_field")

    def native(r):
        return (
            r.get("t") == "engine_event"
            and r.get("src") == "engine"
            and not r.get("probe")
            and frame(r) is not None
        )

    def observed(r):
        return (
            r.get("t") == "obs"
            and r.get("src") in (None, "engine")
            and not r.get("probe")
            and frame(r) is not None
        )

    def input_row(r, keys):
        return (
            r.get("t") == "bot_input"
            and r.get("src") == "bot"
            and not r.get("probe")
            and frame(r) is not None
            and r.get("event") == "press"
            and r.get("key") in keys
            and all(r.get(k, True) is True for k in ("ok", "handled"))
            and not any(r.get(k) for k in ("failed", "unhandled", "invalid"))
        )

    def identity(r, key="actor"):
        v = r.get(key)
        return v if isinstance(v, str) and v else None

    def compatible(r, token):
        v = r.get("engine_world_id") if r.get("t") == "obs" else r.get("world_id")
        return token is None or v is None or (type(v) is type(token) and v == token)

    def bind_world(token, *participants):
        for participant in participants:
            value = (
                participant.get("engine_world_id")
                if participant.get("t") == "obs"
                else participant.get("world_id")
            )
            if value is None:
                continue
            if token is not None and (type(value) is not type(token) or value != token):
                return False, token
            token = value
        return True, token

    mark = next(
        (
            i
            for i, r in enumerate(rows)
            if r.get("t") == "mark"
            and r.get("name") == a["after_mark"]
            and not r.get("probe")
        ),
        None,
    )
    if mark is None:
        return {"throws": [], "deaths": []}
    rows = rows[mark + 1 :]
    epochs, current = [], []
    for r in rows:
        if native(r) and r.get("name") == "map_loaded":
            if current:
                epochs.append(current)
            current = []
        current.append(r)
    if current:
        epochs.append(current)
    throws, deaths = [], []
    for rs in epochs:
        start = -1
        load = next((r for r in rs if native(r) and r.get("name") == "map_loaded"), {})
        token = load.get("world_id")
        obs = [(i, r) for i, r in enumerate(rs) if i > start and observed(r)]
        used_projectiles, used_victims, used_debits = set(), set(), set()
        last_debit_index = -1
        for i, r in enumerate(rs):
            if (
                i <= start
                or not input_row(r, [a["input_key"]])
                or not compatible(r, token)
            ):
                continue
            f = frame(r)
            prior = [(j, o) for j, o in obs if j < i]
            if not prior:
                continue
            bi, before = prior[-1]
            if bi < last_debit_index:
                continue
            if not 0 <= f - frame(before) <= limits["max_before_age_frames"]:
                continue
            b = before.get("reported", {})
            keys = [a["counter_key"]] + a.get("unchanged_keys", [])
            if not isinstance(b, dict) or not all(finite(b.get(k)) for k in keys):
                continue
            # A world token, when supplied by any participant, binds the whole attempt.
            consistent, attempt_token = bind_world(token, before, r)
            if not consistent:
                continue
            window = [
                (j, x)
                for j, x in enumerate(rs)
                if j > i
                and frame(x) is not None
                and 0 <= frame(x) - f <= limits["death_window_frames"]
            ]
            snapshots = [
                (j, x)
                for j, x in window
                if observed(x) and compatible(x, attempt_token)
            ]
            debits = [
                (j, x)
                for j, x in snapshots
                if j not in used_debits
                and frame(x) - f <= limits["throw_window_frames"]
                and finite(x.get("reported", {}).get(a["counter_key"]))
                and x["reported"][a["counter_key"]] == b[a["counter_key"]] - debit
            ]
            projectiles = [
                (j, x)
                for j, x in window
                if native(x)
                and compatible(x, attempt_token)
                and frame(x) - f <= limits["throw_window_frames"]
                and identity(x)
                and identity(x) not in used_projectiles
                and (
                    (
                        x.get("name") == "spawn"
                        and a["projectile_tag"] in x.get("tags", [])
                    )
                    or (
                        x.get("name") == "tag_gained"
                        and x.get("tag") == a["projectile_tag"]
                    )
                )
            ]
            if not debits or not projectiles:
                continue
            pair = next(
                (
                    (di, pi, projectile, pair_token)
                    for di, snapshot in debits
                    for pi, projectile in projectiles
                    for consistent, pair_token in [
                        bind_world(attempt_token, snapshot, projectile)
                    ]
                    if consistent
                ),
                None,
            )
            if pair is None:
                continue
            di, pi, projectile, attempt_token = pair
            used_debits.add(di)
            used_projectiles.add(identity(projectile))
            last_debit_index = di
            throws.append(
                {
                    "input_frame": f,
                    "projectile": identity(projectile),
                    "counter_before": b[a["counter_key"]],
                }
            )
            for j, x in window:
                if (
                    not native(x)
                    or not compatible(x, attempt_token)
                    or j <= pi
                    or frame(x) < frame(projectile)
                ):
                    continue
                victim = identity(x)
                if not victim or victim in used_victims:
                    continue
                tag_terminal = (
                    x.get("name") == "tag_lost"
                    and x.get("tag") == a["victim_tag"]
                    and x.get("destroyed") is False
                    and x.get("pawn") is True
                )
                hp = _get(x, health)
                hp_terminal = x.get("name") == "destroy" and finite(hp) and hp <= 0
                if not (
                    (mode in ("tag_lost", "either") and tag_terminal)
                    or (mode in ("terminal_health", "either") and hp_terminal)
                ):
                    continue
                # Prior current-life native role, never report-only or post-terminal backfill.
                live, role_seen = False, False
                for k, v in enumerate(rs[:j]):
                    if (
                        k <= start
                        or frame(v) is None
                        or not f - limits["max_before_age_frames"]
                        <= frame(v)
                        <= frame(x)
                        or not compatible(v, attempt_token)
                    ):
                        continue
                    if native(v) and identity(v) == victim:
                        if v.get("name") in ("spawn", "destroy"):
                            live, role_seen = False, False
                        if (
                            v.get("name") == "tag_lost"
                            and v.get("tag") == a["victim_tag"]
                        ):
                            live = False
                            # A real role death before the throw is not this throw's outcome.
                            if v.get("destroyed") is False and k < i:
                                role_seen = False
                        if (
                            v.get("name") == "spawn"
                            and a["victim_tag"] in v.get("tags", [])
                            and v.get("pawn") is True
                        ) or (
                            v.get("name") == "tag_gained"
                            and v.get("tag") == a["victim_tag"]
                            and v.get("pawn") is True
                        ):
                            live, role_seen = True, True
                    if observed(v):
                        for actor in v.get("census", {}).get("list", []):
                            if actor.get("id") == victim:
                                live = live or a["victim_tag"] in actor.get("tags", [])
                                role_seen = role_seen or live
                if not (
                    (mode in ("tag_lost", "either") and tag_terminal and live)
                    or (
                        mode in ("terminal_health", "either")
                        and hp_terminal
                        and role_seen
                    )
                ):
                    continue
                relevant = [v for _, v in window if frame(v) <= frame(x)]
                if any(input_row(v, a.get("forbidden_keys", [])) for v in relevant):
                    continue
                if any(
                    observed(v)
                    and (
                        not compatible(v, attempt_token)
                        or any(
                            not finite(v.get("reported", {}).get(k))
                            or v["reported"][k] != b[k]
                            for k in a.get("unchanged_keys", [])
                        )
                    )
                    for v in relevant
                ):
                    continue
                if any(
                    native(v)
                    and compatible(v, attempt_token)
                    and v.get("name") == "damage"
                    and identity(v, "victim") == victim
                    and finite(v.get("amount"))
                    and v["amount"] > 0
                    and v.get("by_player") is not True
                    for v in relevant
                ):
                    continue
                used_victims.add(victim)
                deaths.append(
                    {"input_frame": f, "death_frame": frame(x), "victim": victim}
                )
    return {"throws": throws, "deaths": deaths}


def _check_input_projectile_outcome(a, rows, summ, outdir):
    result = _audit_input_projectile_outcome(a, rows)
    nt, nd = len(result["throws"]), len(result["deaths"])
    return (
        nt >= a.get("min_throws", 1) and nd >= a.get("min_deaths", 0),
        f"input/projectile outcomes: throws {nt}, deaths {nd}",
    )


def _check_input_before_observed(a, rows, summ, outdir):
    """Opt-in raw-serialized input/report transition joined to native world evidence.

    A dispatch is an attempt, not acceptance. Current-census corroboration does not prove
    that this input caused the report; the public report/role contract remains required.
    """
    allowed = {
        "type",
        "source_map",
        "input",
        "before",
        "after",
        "deltas",
        "native",
        "accepted",
        "max_before_age_frames",
        "min_transition_frames",
        "max_transition_frames",
        "allow_same_frame_spawn_before_input",
        "prior_text",
        "after_text",
    }
    if set(a) - allowed:
        raise InfraError("unknown input_before_observed option")

    def frame(r):
        f = r.get("frame")
        return f if type(f) is int and f >= 0 else None

    def finite(v):
        return _num(v) and math.isfinite(v)

    def world(v):
        return (type(v) is int and v > 0) or (isinstance(v, str) and bool(v))

    def same_world(value, load):
        return type(value) is type(load["world_id"]) and value == load["world_id"]

    def trusted(r, kind):
        return (
            r.get("t") == kind
            and r.get("src") in (None, "engine")
            and not r.get("probe")
            and frame(r) is not None
        )

    def native(r):
        return trusted(r, "engine_event") and r.get("src") == "engine"

    def bounds(config, required=True):
        if not isinstance(config, dict) or (required and not config):
            raise InfraError("numeric maps must be nonempty objects")
        for k, v in config.items():
            if (
                not isinstance(k, str)
                or not k
                or not isinstance(v, dict)
                or not v
                or set(v) - {"min", "max", "equals"}
                or not all(finite(n) for n in v.values())
            ):
                raise InfraError("invalid finite numeric bounds")
            if v.get("min", -math.inf) > v.get("max", math.inf):
                raise InfraError("reversed numeric bounds")
        return config

    def matches(values, config):
        return all(
            finite(values.get(k))
            and ("equals" not in b or values[k] == b["equals"])
            and b.get("min", -math.inf) <= values[k] <= b.get("max", math.inf)
            for k, b in config.items()
        )

    before, after, delta = [bounds(a.get(k)) for k in ("before", "after", "deltas")]
    accepted = bounds(a["accepted"]) if "accepted" in a else None
    keys = set(before) | set(after) | set(delta) | set(accepted or {})
    limits = {}
    for key, default in [
        ("max_before_age_frames", 150),
        ("min_transition_frames", 0),
        ("max_transition_frames", 150),
    ]:
        value = a.get(key, default)
        if type(value) is not int or not 0 <= value <= 10000000:
            raise InfraError("invalid frame bound")
        limits[key] = value
    if limits["min_transition_frames"] > limits["max_transition_frames"]:
        raise InfraError("reversed transition bounds")
    reverse = a.get("allow_same_frame_spawn_before_input", False)
    if type(reverse) is not bool:
        raise InfraError("same-frame policy must be boolean")
    try:
        if not isinstance(a.get("source_map"), str) or not a["source_map"]:
            raise ValueError()
        source = re.compile(a["source_map"], re.IGNORECASE)
        texts = {
            k: re.compile(a[k], re.IGNORECASE)
            for k in ("prior_text", "after_text")
            if k in a and isinstance(a[k], str) and a[k]
        }
        if any(k in a and k not in texts for k in ("prior_text", "after_text")):
            raise ValueError()
    except (ValueError, re.error):
        raise InfraError("invalid source/text regex")
    inp = a.get("input")
    if not isinstance(inp, dict) or set(inp) - {
        "kind",
        "key",
        "requested_pattern",
        "matched_text",
        "button",
    }:
        raise InfraError("invalid input specification")
    kind = inp.get("kind")
    if kind not in (
        "key",
        "slate_key",
        "click_text",
        "tooltip_click",
        "button_region_click",
    ):
        raise InfraError("input kind required")
    requested = inp.get("requested_pattern")
    requested = requested if isinstance(requested, list) else [requested]
    if kind in ("key", "slate_key"):
        if (
            not isinstance(inp.get("key"), str)
            or not inp["key"]
            or set(inp) - {"kind", "key"}
        ):
            raise InfraError("key input needs only a literal key")
    elif kind == "button_region_click":
        if set(inp) - {"kind", "button"}:
            raise InfraError(
                "button_region_click accepts only an optional literal button"
            )
        if "button" in inp and (
            not isinstance(inp["button"], str) or not inp["button"]
        ):
            raise InfraError("invalid button")
    else:
        if not requested or not all(isinstance(x, str) and x for x in requested):
            raise InfraError("requested_pattern required")
        if "key" in inp:
            raise InfraError("key not valid for pointer input")
        if "button" in inp and (
            not isinstance(inp["button"], str) or not inp["button"]
        ):
            raise InfraError("invalid button")
    try:
        hit = (
            re.compile(inp["matched_text"], re.IGNORECASE)
            if isinstance(inp.get("matched_text"), str) and inp["matched_text"]
            else None
        )
        if kind == "click_text" and hit is None:
            raise ValueError()
        if kind == "tooltip_click" and hit is not None:
            raise ValueError()  # legacy tooltip has no actual hit caption
    except (ValueError, TypeError, re.error):
        raise InfraError("matched_text required only for click_text")
    specs = a.get("native")
    if not isinstance(specs, list) or not specs:
        raise InfraError("native corroboration required")
    for s in specs:
        if (
            not isinstance(s, dict)
            or set(s) - {"tag", "mode", "min_count"}
            or not isinstance(s.get("tag"), str)
            or not s["tag"]
            or s.get("mode") not in ("new_spawn", "current_census")
            or type(s.get("min_count", 1)) is not int
            or not 1 <= s.get("min_count", 1) <= 10000
        ):
            raise InfraError("invalid native corroboration")

    def text_ok(o, key):
        return (
            key not in texts
            or isinstance(o.get("screen_text"), list)
            and any(
                isinstance(v, str) and texts[key].search(_screen_text_parts(v, {})[0])
                for v in o["screen_text"]
            )
        )

    def ids(o, tag):
        census = o.get("census")
        if (
            not isinstance(census, dict)
            or not isinstance(census.get("tagged"), dict)
            or not isinstance(census.get("tags_all"), dict)
        ):
            return set()
        entries = census["tagged"].get(tag)
        count = census["tags_all"].get(tag)
        if (
            not isinstance(entries, list)
            or len(entries) > 10000
            or type(count) is not int
            or count < len(entries)
        ):
            return set()
        values = [x.get("id") for x in entries if isinstance(x, dict)]
        if (
            len(values) != len(entries)
            or any(not isinstance(x, str) or not x for x in values)
            or len(set(values)) != len(values)
        ):
            return set()
        return set(values)

    def snapshot(o, load):
        if (
            not trusted(o, "obs")
            or not same_world(o.get("engine_world_id"), load)
            or o.get("map") != load.get("map")
            or frame(o) < frame(load)
        ):
            return False
        values = o.get("reported")
        metadata = o.get("reported_meta")
        if not isinstance(values, dict) or not isinstance(metadata, dict):
            return False
        for k in keys:
            m = metadata.get(k)
            if (
                not finite(values.get(k))
                or not isinstance(m, dict)
                or frame(m) is None
                or not frame(load) <= frame(m) <= frame(o)
                or not same_world(m.get("world_id"), load)
                or m.get("map") != load.get("map")
            ):
                return False
        return True

    def dispatch(r, load):
        if (
            r.get("src") != "bot"
            or r.get("probe")
            or frame(r) is None
            or ("ok" in r and r["ok"] is not True)
            or ("handled" in r and r["handled"] is not True)
            or r.get("success") is False
            or r.get("failed")
            or r.get("outcome") in ("failed", "blocked", "timeout")
            or r.get("reason") in ("invalid_key", "unhandled", "blocked", "failed")
        ):
            return False
        if "world_id" in r and not same_world(r["world_id"], load):
            return False
        if "mouse_route" in r and r["mouse_route"] not in ("slate", "player"):
            return False
        if kind == "key":
            return (
                r.get("t") == "bot_input"
                and r.get("event") == "press"
                and r.get("key") == inp["key"]
            )
        if kind == "slate_key":
            return (
                r.get("t") == "slate_key"
                and r.get("event") == "press"
                and r.get("key") == inp["key"]
                and r.get("handled") is True
            )
        if kind == "button_region_click":
            return _check_input_dispatch(
                {"type": "input_dispatch", "input": inp, "min": 1},
                [load, r],
                {},
                outdir,
            )[0]
        if kind == "click_text":
            if (
                not (
                    r.get("t") == "click_text"
                    or r.get("t") == "bot_ui"
                    and r.get("action") == "click_text"
                )
                or r.get("ok") is not True
                or r.get("pattern") not in requested
                or not isinstance(r.get("hit"), str)
                or not hit.fullmatch(r["hit"])
            ):
                return False
            try:
                if not re.search(r["pattern"], r["hit"], re.IGNORECASE):
                    return False
            except re.error:
                return False
        elif (
            r.get("t") != "bot_ui"
            or r.get("action") != "tooltip_click"
            or r.get("mouse_route") not in ("slate", "player")
            or r.get("item_text") not in requested
        ):
            return False
        return "button" not in inp or r.get("button") == inp["button"]

    load = None
    latest = None
    epoch_start = 0
    for i, r in enumerate(rows):
        if r.get("t") == "engine_event" and r.get("name") == "map_loaded":
            load = (
                r
                if native(r)
                and world(r.get("world_id"))
                and isinstance(r.get("map"), str)
                and source.search(r["map"])
                else None
            )
            latest = None
            epoch_start = i
            continue
        if not load:
            continue
        if r.get("t") == "obs":
            # Never skip an invalid/latest snapshot to borrow an older satisfying one.
            latest = (i, r)
            continue
        if not dispatch(r, load) or not latest:
            continue
        bi, b = latest
        f = frame(r)
        if (
            not snapshot(b, load)
            or not 0 <= f - frame(b) <= limits["max_before_age_frames"]
            or not matches(b["reported"], before)
            or not text_ok(b, "prior_text")
        ):
            continue
        accepted_frame = None
        for j in range(i + 1, len(rows)):
            o = rows[j]
            if o.get("t") == "engine_event" and o.get("name") == "map_loaded":
                break
            if o.get("t") != "obs":
                continue
            if not snapshot(o, load) or frame(o) < f:
                continue
            elapsed = frame(o) - f
            if elapsed > limits["max_transition_frames"]:
                break
            values = o["reported"]
            differences = {k: values[k] - b["reported"][k] for k in keys}
            changed = {k for k in keys if values[k] != b["reported"][k]}
            # At least one report changes; all changed values originate no earlier than dispatch.
            if not changed or any(frame(o["reported_meta"][k]) < f for k in changed):
                continue
            if (
                accepted
                and accepted_frame is None
                and matches(values, accepted)
                and matches(differences, delta)
            ):
                accepted_frame = frame(o)
            anchor = accepted_frame if accepted else f
            if (
                anchor is None
                or frame(o) - anchor < limits["min_transition_frames"]
                or not matches(values, after)
                or not matches(differences, delta)
                or not text_ok(o, "after_text")
            ):
                continue
            corroborated = True
            for s in specs:
                current = ids(o, s["tag"])
                prior = ids(b, s["tag"])
                if s["mode"] == "current_census":
                    candidates = current & prior
                    # An intervening destruction/re-spawn is not the same current actor generation.
                    candidates = {
                        actor
                        for actor in candidates
                        if not any(
                            native(e)
                            and same_world(e.get("world_id"), load)
                            and e.get("actor") == actor
                            and e.get("name") in ("destroy", "spawn")
                            for e in rows[bi + 1 : j]
                        )
                    }
                else:
                    candidates = set()
                    for si in range(bi + 1, j):
                        e = rows[si]
                        if (
                            not native(e)
                            or e.get("name") != "spawn"
                            or not same_world(e.get("world_id"), load)
                            or e.get("actor") not in current
                            or not isinstance(e.get("tags"), list)
                            or s["tag"] not in e["tags"]
                        ):
                            continue
                        if frame(e) < f or (si < i and not (reverse and frame(e) == f)):
                            continue
                        actor = e["actor"]
                        # Duplicate live spawn / prior census identity needs an explicit intervening destroy.
                        previous = [
                            (k, x)
                            for k, x in enumerate(rows[epoch_start:si], epoch_start)
                            if native(x)
                            and same_world(x.get("world_id"), load)
                            and x.get("actor") == actor
                            and x.get("name") in ("spawn", "destroy")
                        ]
                        lifecycle_frames = [frame(x) for _, x in previous] + [frame(e)]
                        if any(
                            y < x
                            for x, y in zip(lifecycle_frames, lifecycle_frames[1:])
                        ):
                            continue
                        if previous and previous[-1][1]["name"] == "spawn":
                            continue
                        if actor in prior and not any(
                            x.get("name") == "destroy" and k > bi for k, x in previous
                        ):
                            continue
                        if any(
                            native(x)
                            and same_world(x.get("world_id"), load)
                            and x.get("actor") == actor
                            and x.get("name") in ("spawn", "destroy")
                            for x in rows[si + 1 : j]
                        ):
                            continue
                        if not f <= frame(e) <= frame(o):
                            continue
                        candidates.add(actor)
                if len(candidates) < s.get("min_count", 1):
                    corroborated = False
                    break
            if corroborated:
                return (
                    True,
                    f"actual {kind} frame {f}; before {frame(b)}, after {frame(o)}; current native corroboration",
                )
    return (
        False,
        "no bounded same-epoch actual input/report transition with fresh native corroboration",
    )


def _input_observed_context(full_rows, selected, lower=None):
    """Borrow only a serialized earlier map boundary; never prior play/state evidence."""
    if not selected or any(
        r.get("t") == "engine_event" and r.get("name") == "map_loaded" for r in selected
    ):
        return selected
    if lower is None:
        lower = next(
            (
                i
                for i, r in enumerate(full_rows)
                if any(r is x for x in selected if x.get("t") not in ("start", "end"))
            ),
            0,
        )
    boundary = next(
        (
            r
            for r in reversed(full_rows[:lower])
            if r.get("t") == "engine_event" and r.get("name") == "map_loaded"
        ),
        None,
    )
    return [boundary] + selected if boundary is not None else selected


def _input_observed_segment(rows, start, end):
    if not start and not end:
        return rows
    lower = (
        next(
            (
                i
                for i, r in enumerate(rows)
                if r.get("t") == "mark" and r.get("name") == start
            ),
            None,
        )
        if start
        else 0
    )
    if lower is None:
        return []
    upper = (
        next(
            (
                i
                for i in range(lower, len(rows))
                if rows[i].get("t") == "mark" and rows[i].get("name") == end
            ),
            None,
        )
        if end
        else len(rows) - 1
    )
    if upper is None:
        return []
    return _input_observed_context(rows, rows[lower : upper + 1], lower)


def _check_input_before_engine(a, rows, summ, outdir):
    """Joint actual visible-text click dispatch + menu context + subsequent genuine map load.

    Dispatch ok means input was attempted. It never proves that the game accepted it without the engine outcome.
    """
    spec = a.get("input") or {}
    requested = spec.get("requested_pattern")
    requested = requested if isinstance(requested, list) else [requested]
    if not requested or not all(isinstance(v, str) and v for v in requested):
        raise InfraError("input_before_engine needs requested_pattern string/list")
    if (
        not isinstance(spec.get("matched_text"), str)
        or not spec["matched_text"]
        or not a.get("source_map")
        or not a.get("prior_text")
    ):
        raise InfraError(
            "joint input evidence needs matched_text/source_map/prior_text"
        )
    engine = a.get("engine") or {}
    if engine.get("name") != "map_loaded" or not (engine.get("where") or {}).get("map"):
        raise InfraError(
            "joint input evidence requires a targeted engine map_loaded outcome"
        )
    max_frames = a.get("max_transition_frames", float("inf"))
    if max_frames != float("inf") and (
        not _num(max_frames) or not math.isfinite(max_frames) or max_frames < 0
    ):
        raise InfraError("invalid input transition frame budget")
    source_rx, label_rx, prior_rx = (
        re.compile(a["source_map"], re.IGNORECASE),
        re.compile(spec["matched_text"], re.IGNORECASE),
        re.compile(a["prior_text"], re.IGNORECASE),
    )
    current_load, menu_seen = None, False
    for index, row in enumerate(rows):
        if (
            row.get("t") == "engine_event"
            and row.get("name") == "map_loaded"
            and row.get("src") in (None, "engine")
        ):
            current_load, menu_seen = row, False
            continue
        if not current_load or not source_rx.search(current_load.get("map", "")):
            continue
        world = current_load.get("world_id")
        if row.get("t") == "obs":
            if (
                world is not None
                and row.get("engine_world_id") is not None
                and row["engine_world_id"] != world
            ):
                continue
            menu_seen = menu_seen or any(
                isinstance(text, str)
                and prior_rx.search(_screen_text_parts(text, a)[0])
                for text in row.get("screen_text", [])
            )
            continue
        actual = (
            row.get("t") == "click_text"
            or row.get("t") == "bot_ui"
            and row.get("action") == "click_text"
        )
        if (
            not actual
            or row.get("src") != "bot"
            or row.get("ok") is not True
            or not menu_seen
        ):
            continue
        if (
            world is not None
            and row.get("world_id") is not None
            and row["world_id"] != world
        ):
            continue
        pattern, hit = row.get("pattern"), row.get("hit")
        if (
            pattern not in requested
            or not isinstance(hit, str)
            or not label_rx.fullmatch(hit)
        ):
            continue
        try:
            if not re.search(pattern, hit, re.IGNORECASE):
                continue
        except re.error:
            continue
        if "button" in spec and row.get("button") != spec["button"]:
            continue
        if not _num(row.get("frame")) or not math.isfinite(row["frame"]):
            continue
        for outcome in rows[index + 1 :]:
            if (
                outcome.get("t") != "engine_event"
                or outcome.get("name") != "map_loaded"
                or outcome.get("src") not in (None, "engine")
            ):
                continue
            if not _num(outcome.get("frame")) or not math.isfinite(outcome["frame"]):
                break
            elapsed = outcome["frame"] - row["frame"]
            if elapsed < 0 or elapsed > max_frames:
                break
            if _wmatch(outcome, engine.get("where")):
                return (
                    True,
                    f"actual text click {hit!r} at frame {row['frame']} in {current_load.get('map')} then engine {outcome.get('map')} at frame {outcome['frame']}",
                )
            if not any(
                re.fullmatch(rx, outcome.get("map", ""), re.IGNORECASE)
                for rx in a.get("allowed_intermediate_maps", [])
            ):
                break
    return (
        False,
        "no matching actual dispatch with current-menu snapshot and subsequent engine transition",
    )


def _audit_evidence(spec, rows, summ, outdir):
    kind = spec.get("type")
    if kind == "input_before_observed":
        return _check_input_before_observed(spec, rows, summ, outdir)
    if kind == "save_decoded":
        return _audit_decoded_save(spec, rows, summ)
    if kind in ("player_kills", "played_damage"):
        counts = _audit_combat_counts(rows, spec)
        n = counts["kills" if kind == "player_kills" else "damage"]
        return spec.get("min", 1) <= n <= spec.get(
            "max", float("inf")
        ), f"source/input-correlated {kind}: {n}" + (
            f"; same-frame joins {counts['same_frame_terminal_joins']}, overflow frames {counts['same_frame_terminal_overflow_frames']}"
            if "same_frame_terminal_joins" in counts
            else ""
        ) + (
            f"; live-role joins {counts['live_role_joins']}, unavailable {counts['live_role_unavailable']}, ambiguous {counts['live_role_ambiguous_lifecycles']}, overflow epochs {counts['live_role_overflow_epochs']}"
            if "live_role_joins" in counts
            else ""
        )
    if kind == "map_loaded":
        ev = _events(rows, {"name": "map_loaded", "where": {"map": spec["regex"]}})
        return len(ev) >= spec.get("min", 1), f"map loads {len(ev)}"
    # A reported key, custom game event or bot milestone can never count as independent evidence.
    allowed = {
        "input_before_engine",
        "engine_event",
        "screen_text",
        "save_written",
        "near_tag",
        "pawn_at",
        "actor_motion",
        "kinematics",
        "possessed",
        "boarded",
        "census",
    }
    if kind not in allowed:
        raise InfraError(f"non-independent completion evidence type {kind!r}")
    clean = [r for r in rows if not (r.get("t") == "probe" or r.get("probe"))]
    if kind == "save_written":
        # File bytes were hashed outside the game process; a save_file claim alone is insufficient.
        spec = dict(spec, require_disk=True)
        writes = {
            r.get("file")
            for r in _events(
                clean, {"name": "save_file", "where": {"change": "created|modified"}}
            )
        }
        snap = summ.get("save_snapshot") or {}
        before, after = snap.get("before") or {}, snap.get("after") or {}
        bound_after = {
            k: v
            for k, v in after.items()
            if os.path.basename(k) in writes
            and (k not in before or [v[0], v[2]] != [before[k][0], before[k][2]])
        }
        if not bound_after:
            return False, "no matching changed disk save in milestone window"
        summ = dict(summ, save_snapshot={"before": before, "after": bound_after})
    return check(spec, clean, summ, outdir)


def completion_attribution(rows, summ, audit=None):
    """Conservative failure attribution. A timeout alone never proves a game defect."""
    if _asset_observer_unavailable(summ):
        return {
            "kind": "bot_failed",
            "reason": "observer asset readiness budget exhausted",
        }
    if summ.get("crashed"):
        return {"kind": "game_blocked", "reason": "session crashed"}
    if audit and audit.get("violation"):
        return {"kind": "game_blocked", "reason": audit["violation"]}
    if summ.get("timed_out"):
        return {"kind": "bot_failed", "reason": "session wall budget exhausted"}
    if audit and audit.get("complete"):
        return {"kind": "passed", "reason": "audited chain complete"}
    for r in reversed(rows):
        if r.get("t") in ("goal_result", "goal") and r.get("outcome") in (
            "failed",
            "timeout",
            "blocked",
        ):
            reason = r.get("reason", "goal failed")
            # These codes require direct engine/input evidence from the interpreter.
            if reason in (
                "input_unresponsive",
                "required_tag_missing",
                "no_clickable_contract_label",
            ):
                return {"kind": "game_blocked", "reason": reason}
            return {"kind": "bot_failed", "reason": reason}
    return {
        "kind": "bot_failed",
        "reason": "chain incomplete; no conclusive game defect evidence",
    }


def _check_actor_motion(a, rows, summ, outdir):
    histories, best, epoch = {}, {}, 0
    for row in sorted(rows, key=lambda r: (r.get("frame", 0), _audit_time(r))):
        if row.get("t") == "engine_event":
            if row.get("name") == "map_loaded":
                epoch += 1
                histories.clear()
            elif row.get("name") in ("spawn", "destroy"):
                histories.pop((epoch, row.get("actor")), None)
            continue
        if row.get("t") != "obs":
            continue
        census = row.get("census") or {}
        entries = list((census.get("tagged") or {}).get(a["tag"], []))
        entries += [e for e in census.get("list", []) if a["tag"] in e.get("tags", [])]
        seen = set()
        for entry in entries:
            identity, loc = entry.get("id"), entry.get("loc")
            if (
                not identity
                or identity in seen
                or a.get("visible_only", False)
                and entry.get("hidden")
            ):
                continue
            seen.add(identity)
            if (
                not isinstance(loc, list)
                or len(loc) != 3
                or not all(_num(v) and math.isfinite(v) for v in loc)
            ):
                continue
            key, now = (epoch, identity), _audit_time(row)
            if key not in histories:
                histories[key] = (list(loc), list(loc), now, now, 0.0)
                continue
            first, previous, started, previous_t, distance = histories[key]
            step = math.dist(previous, loc)
            if a.get("max_step_cm") is not None and step > a["max_step_cm"]:
                histories[key] = (list(loc), list(loc), now, now, 0.0)
                continue
            distance += step
            histories[key] = (first, list(loc), started, now, distance)
            value = (
                distance
                if a.get("metric", "displacement") == "path"
                else math.dist(first, loc)
            )
            if now - started >= a.get("min_elapsed_s", 0):
                best[key] = max(best.get(key, 0), value)
    count = sum(v >= a.get("min_distance_cm", 1) for v in best.values())
    return (
        a.get("min_count", 1) <= count <= a.get("max_count", float("inf")),
        f"{a['tag']} moving actors {count}; max distance {max(best.values(), default=0):.1f} cm",
    )


def _audit_epoch_agrees(spec, rows, summ, outdir):
    if not spec:
        return True
    loads = [
        i
        for i, r in enumerate(rows)
        if r.get("t") == "engine_event" and r.get("name") == "map_loaded"
    ]
    if not loads:
        return False
    start = loads[-1]
    active = rows[start].get("map", "")
    if spec.get("fresh_keys"):
        world = rows[start].get("world_id")
        if world is None or rows[-1].get("engine_world_id") != world:
            return False
        for key in spec["fresh_keys"]:
            origin = _get(rows[-1], "reported_meta." + key)
            if not isinstance(origin, dict) or origin.get("world_id") != world:
                return False
    if spec.get("map") and not re.search(spec["map"], active, re.IGNORECASE):
        return False

    def reported_agrees(row):
        if "reported_key" not in spec:
            return True
        if row.get("t") != "obs":
            return False
        value = _get(row, "reported." + spec["reported_key"])
        if "equals" in spec and value != spec["equals"]:
            return False
        if "regex" in spec and (
            not isinstance(value, str)
            or not re.fullmatch(spec["regex"], value, re.IGNORECASE)
        ):
            return False
        return value is not None

    if not reported_agrees(rows[-1]):
        return False
    if spec.get("ready"):
        return any(
            reported_agrees(r) and _audit_condition(spec["ready"], r, summ, outdir)
            for r in rows[start + 1 :]
        )
    return True


def _audit_condition_never(spec):
    """A cheap row test that is true only where _audit_condition(spec, row, ...) is False without raising (rows of a type the
    unchanged condition code never reads), or None. Rows it does not rule out are evaluated exactly as before."""
    if not isinstance(spec, dict) or "screen_text_metadata" in spec:
        return None
    kind = spec.get("type")
    if kind == "all":
        subs = spec.get("asserts")
        return (
            _audit_condition_never(subs[0]) if type(subs) is list and subs else None
        )  # all() stops at the first False
    if kind == "observed_any" and "path" not in spec:
        return None
    if kind == "screen_text":
        if type(spec.get("regex")) is not str:
            return None
        try:
            re.compile(spec["regex"], re.IGNORECASE)
        except Exception:
            return None
    if kind in ("observed_any", "reported_final", "observed_final", "screen_text"):
        return lambda row: row.get("t") != "obs"
    if kind == "engine_event":
        low = spec.get("min", 1)
        if (
            "order" in spec
            and type(spec["order"]) is not list
            or type(low) not in (int, float)
            or not low > 0
        ):
            return None
        return lambda row: row.get("t") not in ("engine_event", "obs")
    return None


def _audit_condition(spec, row, summ, outdir):
    # Milestone claims are instantaneous. History belongs in independent evidence, not self-reported completion claims.
    if spec.get("type") == "all":
        return all(_audit_condition(x, row, summ, outdir) for x in spec["asserts"])
    if spec.get("type") == "map_loaded":
        return (
            row.get("t") == "engine_event"
            and row.get("name") == "map_loaded"
            and bool(re.search(spec["regex"], row.get("map", ""), re.IGNORECASE))
        )
    if spec.get("type") not in {
        "reported_final",
        "observed_any",
        "observed_final",
        "screen_text",
        "engine_event",
    }:
        raise InfraError(
            "milestone condition must be a snapshot assertion or map_loaded"
        )
    return check(spec, [row], summ, outdir)[0]


class _CompletionAuditIndex:
    """Per-call indexes over the unchanged completion ordering; never shared across evidence sets."""

    def __init__(self, rows, enabled=True):
        self.enabled = enabled
        self.rows, self.loads, self.clean_engine, self.clean_obs, self.clean_locs = (
            rows,
            [],
            [],
            [],
            [],
        )
        self.latest_load, self.ready = [], {}
        if not enabled:
            return
        latest = -1
        for index, row in enumerate(rows):
            kind = row.get("t")
            if kind == "engine_event" and row.get("name") == "map_loaded":
                self.loads.append(index)
                latest = index
            self.latest_load.append(latest)
            if not row.get("probe"):
                if kind == "engine_event":
                    self.clean_engine.append(index)
                if kind == "obs":
                    self.clean_obs.append(index)
                    if _get(row, "pawn.loc"):
                        self.clean_locs.append(index)

    @staticmethod
    def _reported_agrees(spec, row):
        if "reported_key" not in spec:
            return True
        if row.get("t") != "obs":
            return False
        value = _get(row, "reported." + spec["reported_key"])
        if "equals" in spec and value != spec["equals"]:
            return False
        if "regex" in spec and (
            not isinstance(value, str)
            or not re.fullmatch(spec["regex"], value, re.IGNORECASE)
        ):
            return False
        return value is not None

    def epoch_agrees(self, spec, end, summ, outdir):
        if not self.enabled:
            return _audit_epoch_agrees(spec, self.rows[: end + 1], summ, outdir)
        if not spec:
            return True
        start = self.latest_load[end]
        if start < 0:
            return False
        row, load = self.rows[end], self.rows[start]
        if spec.get("fresh_keys"):
            world = load.get("world_id")
            if world is None or row.get("engine_world_id") != world:
                return False
            for key in spec["fresh_keys"]:
                origin = _get(row, "reported_meta." + key)
                if not isinstance(origin, dict) or origin.get("world_id") != world:
                    return False
        if spec.get("map") and not re.search(
            spec["map"], load.get("map", ""), re.IGNORECASE
        ):
            return False
        if not self._reported_agrees(spec, row):
            return False
        if spec.get("ready"):
            key = id(spec)
            epoch, scanned, found = self.ready.get(key, (start, start, False))
            if epoch != start or scanned > end:
                epoch, scanned, found = start, start, False
            if not found:
                for index in range(scanned + 1, end + 1):
                    item = self.rows[index]
                    if self._reported_agrees(spec, item) and _audit_condition(
                        spec["ready"], item, summ, outdir
                    ):
                        found = True
                        break
            self.ready[key] = (start, end, found)
            return found
        return True

    @staticmethod
    def _span(indices, start, end):
        return indices[
            bisect.bisect_left(indices, start) : bisect.bisect_right(indices, end)
        ]

    def boundary(self, previous, end, include):
        if not include or previous < 0:
            return None
        if not self.enabled:
            if any(
                r.get("t") == "engine_event" and r.get("name") == "map_loaded"
                for r in self.rows[previous + 1 : end + 1]
            ):
                return None
            return next(
                (
                    i
                    for i in range(previous, -1, -1)
                    if self.rows[i].get("t") == "engine_event"
                    and self.rows[i].get("name") == "map_loaded"
                ),
                None,
            )
        if bisect.bisect_right(self.loads, end) > bisect.bisect_right(
            self.loads, previous
        ):
            return None
        result = self.latest_load[previous]
        return result if result >= 0 else None

    def evidence_rows(self, spec, start, end, boundary):
        """Project only fields/row types the unchanged helper actually reads; otherwise use its full window."""
        if not self.enabled:
            return None
        kind = spec.get("type")
        if kind == "map_loaded":
            positions = self._span(self.loads, start, end)
            if boundary is not None:
                positions.insert(0, boundary)
        elif kind == "pawn_at" and "screen_text_metadata" not in spec:
            low, high = (
                bisect.bisect_left(self.clean_locs, start),
                bisect.bisect_right(self.clean_locs, end),
            )
            positions = (
                [self.clean_locs[high - 1 if spec.get("at") == "last" else low]]
                if low < high
                else []
            )
        elif kind == "engine_event" and "screen_text_metadata" not in spec:
            positions = self._span(self.clean_engine, start, end)
            if boundary is not None and not self.rows[boundary].get("probe"):
                positions.insert(0, boundary)
            low = bisect.bisect_left(self.clean_obs, start)
            if low < len(self.clean_obs) and self.clean_obs[low] <= end:
                positions.append(self.clean_obs[low])
                positions.sort()
        else:
            return None
        return [self.rows[index] for index in positions]


class _AuditGrowUnsupported(Exception):
    """Internal: a row or spec shape the incremental evaluator does not replicate; the unchanged evaluator is used instead."""


class _GrowingEvidence:
    """Exact incremental evaluation of one milestone evidence (census, kinematics distance, screen_text) for the candidate loop.

    For a fixed cursor the loop re-evaluates the evidence on rows[cursor + 1:i + 1] (led by one fixed boundary row, if any) for
    each candidate i in increasing order, so each evaluation re-scanned the whole window (quadratic on logs with many rows).
    This keeps the state of the previous window and feeds it only the rows appended since. It returns exactly what
    _audit_evidence returns for that window. A spec shape it does not cover gets no evaluator; any row it does not replicate
    (unexpected type, missing field, exception) permanently hands this evidence back to _audit_evidence on the materialised window.
    Per-call only: never shared across evidence sets."""

    _NUMBER = (int, float)

    @classmethod
    def make(cls, spec, rows, shared):
        kind = spec.get("type")
        projected = _ProjectedEvidence.make(spec, rows, shared)
        if projected is not None:
            return projected
        number = lambda key: key not in spec or type(spec[key]) in cls._NUMBER
        if kind == "census":
            if set(spec) - {
                "type",
                "tag",
                "scope",
                "at",
                "min",
                "max",
                "equals",
                "class",
            }:
                return None
            if any(
                key in spec and type(spec[key]) is not str
                for key in ("tag", "class", "at")
            ):
                return None
            if "equals" not in spec and not (number("min") and number("max")):
                return None
        elif kind == "kinematics":
            if (
                set(spec) - {"type", "metric", "min", "max", "max_teleport"}
                or spec.get("metric") != "distance"
            ):
                return None
            if not (number("min") and number("max") and number("max_teleport")):
                return None
        elif kind == "screen_text":
            if (
                set(spec) - {"type", "regex", "min_font"}
                or type(spec.get("regex")) is not str
                or not number("min_font")
            ):
                return None
            try:
                re.compile(spec["regex"], re.IGNORECASE)
            except (re.error, TypeError, ValueError, OverflowError, RecursionError):
                return None
        else:
            return None
        return cls(spec, rows, kind)

    def __init__(self, spec, rows, kind):
        self.spec, self.rows, self.kind, self.broken, self.base, self.upto = (
            spec,
            rows,
            kind,
            False,
            None,
            -1,
        )
        if kind == "screen_text":
            self.rx, self.min_font = (
                re.compile(spec["regex"], re.IGNORECASE),
                spec.get("min_font", 10),
            )

    def evaluate(self, start, end, boundary, window, summ, outdir):
        if not self.broken:
            try:
                if self.base != (start, boundary) or end < self.upto:
                    self.base, self.upto = (start, boundary), start - 1
                    getattr(self, "_reset_" + self.kind)()
                    if boundary is not None:
                        self._feed(self.rows[boundary])
                for index in range(self.upto + 1, end + 1):
                    self._feed(self.rows[index])
                    self.upto = index
                return getattr(self, "_result_" + self.kind)()
            except Exception:
                self.broken = True
        return _audit_evidence(self.spec, window(), summ, outdir)

    def _feed(self, row):
        if row.get("t") == "probe" or row.get("probe"):
            return  # _audit_evidence's clean rows
        getattr(self, "_feed_" + self.kind)(row)

    # census: _check_census over the window's observations
    def _reset_census(self):
        (
            self.count,
            self.first,
            self.last,
            self.low,
            self.high,
            self.any_sat,
            self.all_sat,
        ) = 0, None, None, None, None, False, True

    def _census_sat(self, value):
        a = self.spec
        return (
            (value == a["equals"])
            if "equals" in a
            else (a.get("min", -1e18) <= value <= a.get("max", 1e18))
        )

    def _feed_census(self, row):
        if row.get("t") != "obs":
            return
        value = _census_value(row, self.spec)
        if value is None:
            return
        if type(value) not in self._NUMBER:
            raise _AuditGrowUnsupported()
        if self.count == 0:
            self.first = self.low = self.high = value
        else:
            self.low = min(
                self.low, value
            )  # builtin min()/max() update rule: the first extreme is kept
            self.high = max(self.high, value)
        self.count += 1
        self.last = value
        sat = bool(self._census_sat(value))
        self.any_sat = self.any_sat or sat
        self.all_sat = self.all_sat and sat

    def _result_census(self):
        a = self.spec
        if not self.count:
            return False, "no census samples"
        at = a.get("at", "final")
        if at == "final":
            ok = bool(self._census_sat(self.last))
        elif at == "first":
            ok = bool(self._census_sat(self.first))
        elif at == "all":
            ok = self.all_sat
        else:
            ok = self.any_sat
        return (
            ok,
            f"{a.get('tag') or a.get('class') or 'pawns'}: first {self.first} final {self.last} min {self.low} max {self.high} ({self.count} samples)",
        )

    # kinematics distance: _track + _kin_series + sum over the window's track samples
    def _reset_kinematics(self):
        self.lo, self.track_rows = None, []
        self._reset_samples()

    def _reset_samples(self):
        self.frames, self.samples, self.seen, self.terms, self.dirty = (
            [],
            [],
            set(),
            [],
            False,
        )

    def _term(self, p, q):
        dt = (q[1] - p[1]) / 1000.0
        if dt <= 0 or q[0] - p[0] > 3:
            return None
        limit = self.spec.get("max_teleport", 3000)
        hs = math.hypot(q[2] - p[2], q[3] - p[3]) / dt
        vs = (q[4] - p[4]) / dt
        if hs > limit or abs(vs) > limit:
            return None
        return hs * dt

    def _admit(self, row):
        cols = row.get("cols") or []
        values = row.get("rows") or []
        if (
            type(cols) is not list
            or type(values) is not list
            or any(type(c) is not str for c in cols)
        ):
            raise _AuditGrowUnsupported()
        lo = -1 if self.lo is None else self.lo
        for v in values:
            if not isinstance(v, list) or len(v) != len(cols):
                continue
            d = dict(zip(cols, v))
            f = d.get("f")
            if type(f) is not int:
                raise _AuditGrowUnsupported()
            if f < lo or f in self.seen:
                continue
            self.seen.add(f)
            if any(type(d.get(k)) not in self._NUMBER for k in ("x", "y", "z")) or (
                "ms" in d and type(d["ms"]) not in self._NUMBER
            ):
                raise _AuditGrowUnsupported()
            sample = (f, d.get("ms", 0), d["x"], d["y"], d["z"])
            at = bisect.bisect_left(self.frames, f)
            if at == len(self.frames):
                if self.samples and not self.dirty:
                    term = self._term(self.samples[-1], sample)
                    if term is not None:
                        self.terms.append(term)
                self.frames.append(f)
                self.samples.append(sample)
            else:
                self.frames.insert(at, f)
                self.samples.insert(at, sample)
                self.dirty = True

    def _feed_kinematics(self, row):
        kind = row.get("t")
        if kind == "track":
            self.track_rows.append(row)
            self._admit(row)
        elif kind not in ("start", "end"):
            frame = row.get("frame", 0)
            if type(frame) is not int:
                raise _AuditGrowUnsupported()
            if self.lo is None:
                # _track's lo is min(frame) of the window's other rows: the first one, as audit rows are frame-ordered.
                self.lo = frame
                self._reset_samples()
                for track in self.track_rows:
                    self._admit(track)
            elif frame < self.lo:
                raise _AuditGrowUnsupported()

    def _result_kinematics(self):
        a = self.spec
        if len(self.samples) < 3:
            return False, f"{len(self.samples)} track samples"
        if self.dirty:
            self.terms = [
                t
                for t in (
                    self._term(p, q) for p, q in zip(self.samples, self.samples[1:])
                )
                if t is not None
            ]
            self.dirty = False
        v = sum(self.terms)
        return a.get("min", -1e18) <= v <= a.get("max", 1e18), f"distance {v:.1f}"

    # screen_text: the window's first legible match never changes once found
    def _reset_screen_text(self):
        self.found = None

    def _feed_screen_text(self, row):
        if self.found is not None or row.get("t") != "obs":
            return
        for s in row.get("screen_text", []):
            text, font, size = _screen_text_parts(s, self.spec)
            try:
                fs = int(font or 0)
            except ValueError:
                fs = 0
            if self.rx.search(text) and fs >= self.min_font:
                self.found = text[:60]
                return

    def _result_screen_text(self):
        return (
            (True, self.found)
            if self.found is not None
            else (False, "not found/legible")
        )


class _ProjectedEvidence:
    """Exact projection of one milestone evidence's growing window onto the row types its unchanged helper reads.

    played_damage / player_kills (without live_role_join): _audit_combat_counts reads only engine_event and bot input rows. Any other
    row only moves the forward-join frame cursor; dropping it is exact unless it sits, in frame order, between two rows of one other
    frame. That needs a row without an int frame next to it, so rows without an int frame, and every row whose frame equals one of
    theirs, are kept as well (frames must be int, float or absent, else no projection).
    input_before_engine: _check_input_before_engine reads only engine_event, obs, click_text and bot_ui rows; any other row is a
    no-op once every map_loaded row's map is a string. The unchanged _audit_evidence runs on the projected window, and its result
    is reused while the projected window is unchanged (same base, no new kept row)."""

    KINDS = {
        "played_damage": ("engine_event", "bot_input", "hold_key", "slate_key"),
        "player_kills": ("engine_event", "bot_input", "hold_key", "slate_key"),
        "input_before_engine": ("engine_event", "obs", "click_text", "bot_ui"),
    }

    @classmethod
    def make(cls, spec, rows, shared):
        kind = spec.get("type")
        if kind not in cls.KINDS or "live_role_join" in spec:
            return None
        kept = cls.KINDS[kind]
        if kind == "input_before_engine":
            if "maps_are_text" not in shared:
                shared["maps_are_text"] = all(
                    type(r.get("map", "")) is str
                    for r in rows
                    if r.get("t") == "engine_event" and r.get("name") == "map_loaded"
                )
            if not shared["maps_are_text"]:
                return None
            if kept not in shared:
                shared[kept] = [
                    index for index, r in enumerate(rows) if r.get("t") in kept
                ]
        elif kept not in shared:
            shared[kept] = None
            if all("frame" not in r or type(r["frame"]) in (int, float) for r in rows):
                odd = {
                    r.get("frame", 0) for r in rows if type(r.get("frame")) is not int
                }
                shared[kept] = [
                    index
                    for index, r in enumerate(rows)
                    if r.get("t") in kept
                    or type(r.get("frame")) is not int
                    or r.get("frame", 0) in odd
                ]
        if shared[kept] is None:
            return None
        return cls(spec, rows, shared[kept])

    def __init__(self, spec, rows, positions):
        self.spec, self.rows, self.positions, self.key, self.result = (
            spec,
            rows,
            positions,
            None,
            None,
        )

    def evaluate(self, start, end, boundary, window, summ, outdir):
        low, high = (
            bisect.bisect_left(self.positions, start),
            bisect.bisect_right(self.positions, end),
        )
        key = (start, boundary, low, high)
        if key != self.key:
            at = (
                bisect.bisect_left(self.positions, boundary)
                if boundary is not None
                else len(self.positions)
            )
            lead = (
                [self.rows[boundary]]
                if at < len(self.positions) and self.positions[at] == boundary
                else []
            )
            self.key, self.result = None, None
            self.result = _audit_evidence(
                self.spec,
                lead + [self.rows[index] for index in self.positions[low:high]],
                summ,
                outdir,
            )
            self.key = key
        return self.result


def _audit_milestones_uncached(chain, rows, summ=None, outdir="", _index_enabled=True):
    """Audit an ordered prefix using independent engine evidence, never bot milestone claims.

    Each milestone declares id, condition (an existing assertion), nonempty evidence, optional min_elapsed_s/max_elapsed_s.
    Additional plausibility: monotone_keys, supported_deltas and max_speed_cm_s. All limits are task-owned hidden config.
    """
    summ = summ or {}
    milestones = chain.get("milestones", [])
    ids = [m.get("id") for m in milestones]
    if not milestones or any(not x for x in ids) or len(set(ids)) != len(ids):
        raise InfraError("completion chain needs nonempty uniquely named milestones")
    for m in milestones:
        if not m.get("condition") or not m.get("evidence"):
            raise InfraError(
                f"milestone {m.get('id')} needs condition AND independent evidence"
            )
    # Preserve serialized causality within each native frame; mixed ms/sim precision is not an ordering clock.
    original_rows = list(rows)
    ordered = sorted(
        enumerate(original_rows), key=lambda p: (p[1].get("frame", 0), p[0])
    )
    original_indices = [index for index, _ in ordered]
    rows = [r for _, r in ordered]

    def live_role_window(previous, current, milestone):
        # Only the opt-in ledger needs original serialization AND the observed condition's causal prefix.
        # Indices are sidecars: aliased row objects remain distinct serialized entries and rows are never mutated.
        lower = original_indices[previous] if previous >= 0 else -1
        upper = original_indices[current]
        if upper <= lower:
            return []
        selected = {
            index
            for index in original_indices[previous + 1 : current + 1]
            if lower < index <= upper
        }
        chronological_window = rows[previous + 1 : current + 1]
        if milestone.get("include_previous_map_boundary") and not any(
            r.get("t") == "engine_event" and r.get("name") == "map_loaded"
            for r in chronological_window
        ):
            boundary = next(
                (
                    index
                    for index in range(previous, -1, -1)
                    if rows[index].get("t") == "engine_event"
                    and rows[index].get("name") == "map_loaded"
                ),
                None,
            )
            if (
                boundary is not None
                and original_indices[boundary] < upper
                and rows[boundary].get("src") == "engine"
                and not rows[boundary].get("probe")
            ):
                selected.add(original_indices[boundary])
        return [original_rows[index] for index in sorted(selected)]

    index = _CompletionAuditIndex(rows, _index_enabled)
    grow_shared = {}  # per-call projections for _GrowingEvidence / _ProjectedEvidence
    details, reached, cursor = [], 0, -1
    initial_t = min((_audit_time(r) for r in rows), default=0)
    last_t = initial_t
    engine_counts, count = [], 0
    for row in rows:
        if row.get("t") == "engine_event":
            count += 1
        engine_counts.append(count)
    # Completion traces cannot use privileged play substitutes, even when their effects happen before the first milestone.
    violation = None
    for r in rows:
        if (
            r.get("t") == "engine_event"
            and r.get("name") == "damage"
            and r.get("probe")
        ) or (
            r.get("t") == "probe"
            and r.get("step") in ("damage", "teleport", "console", "command")
        ):
            violation = "completion contains verifier-applied mutation"
            break
    for key in chain.get("monotone_keys", []):
        vals = [_get(r, "reported." + key) for r in _obs(rows)]
        vals = [v for v in vals if _num(v)]
        if any(b < a for a, b in zip(vals, vals[1:])):
            violation = f"reported {key} regressed"
    # Explicit declared speed bounds only. Loads delimit epochs; fast travel must be a declared event row.
    if chain.get("max_speed_cm_s"):
        previous = None
        allowed = set(chain.get("fast_travel_events", []))
        for r in rows:
            if (r.get("t") == "engine_event" and r.get("name") == "map_loaded") or (
                r.get("t") == "event" and r.get("name") in allowed
            ):
                previous = None
            if r.get("t") != "obs" or not _get(r, "pawn.loc"):
                continue
            if previous:
                dt = _audit_time(r) - _audit_time(previous)
                dist = math.dist(_get(r, "pawn.loc"), _get(previous, "pawn.loc"))
                if dt > 0 and dist > chain["max_speed_cm_s"] * dt + chain.get(
                    "position_slack_cm", 0
                ):
                    violation = "unexplained player displacement"
                    break
            previous = r
    for m in milestones:
        reason, chosen, evidence_details = "condition never observed", None, []
        engine_only = all(
            e.get("type")
            in {
                "input_before_engine",
                "player_kills",
                "map_loaded",
                "engine_event",
                "save_written",
                "save_decoded",
            }
            for e in m["evidence"]
        )
        last_evidence_epoch = -1
        if violation:
            reason = violation
        else:
            never = _audit_condition_never(m["condition"]) if index.enabled else None
            # Only evidence whose window is the plain full_window() below (evidence_rows' other branches keep their own windows).
            growers = [
                _GrowingEvidence.make(e, rows, grow_shared)
                if index.enabled
                and isinstance(e, dict)
                and not (
                    e.get("type") == "input_before_engine"
                    and m.get("include_previous_map_boundary")
                )
                else None
                for e in m["evidence"]
            ]
            for i in range(cursor + 1, len(rows)):
                # Existing assertions may look at a history, so pass only rows ending at this candidate.
                if never is not None and never(rows[i]):
                    continue
                if not _audit_condition(m["condition"], rows[i], summ, outdir):
                    continue
                if not index.epoch_agrees(m.get("epoch"), i, summ, outdir):
                    reason = "engine/report map epoch or readiness disagreement"
                    continue
                elapsed = _audit_time(rows[i]) - last_t
                if elapsed < m.get("min_elapsed_s", 0):
                    reason = "milestone too early"
                    continue
                if elapsed > m.get("max_elapsed_s", float("inf")):
                    reason = "milestone too late"
                    break
                if engine_only and engine_counts[i] == last_evidence_epoch:
                    continue
                last_evidence_epoch = engine_counts[i]
                boundary = index.boundary(
                    cursor, i, m.get("include_previous_map_boundary")
                )
                window = None

                def full_window():
                    nonlocal window
                    if window is None:
                        window = rows[cursor + 1 : i + 1]
                        if boundary is not None:
                            window = [rows[boundary]] + window
                    return window

                causal_window = None

                def evidence_rows(evidence):
                    nonlocal causal_window
                    if evidence.get("type") == "input_before_engine" and m.get(
                        "include_previous_map_boundary"
                    ):
                        # Borrow only the latest genuine native load as menu/epoch context.
                        prior_load = next(
                            (
                                j
                                for j in range(cursor, -1, -1)
                                if rows[j].get("t") == "engine_event"
                                and rows[j].get("name") == "map_loaded"
                                and rows[j].get("src") == "engine"
                                and not rows[j].get("probe")
                                and original_indices[j] <= original_indices[cursor]
                            ),
                            None,
                        )
                        selected_rows = rows[cursor + 1 : i + 1]
                        return (
                            [rows[prior_load]] + selected_rows
                            if prior_load is not None
                            else selected_rows
                        )
                    if evidence.get("type") == "input_before_observed":
                        lower = original_indices[cursor] if cursor >= 0 else -1
                        upper = original_indices[i]
                        if upper <= lower:
                            return []
                        selected = {
                            index
                            for index in original_indices[cursor + 1 : i + 1]
                            if lower < index <= upper
                        }
                        selected_rows = [
                            original_rows[index] for index in sorted(selected)
                        ]
                        return _input_observed_context(
                            original_rows[: upper + 1],
                            selected_rows,
                            min(selected) if selected else 0,
                        )
                    if (
                        evidence.get("type") in ("player_kills", "played_damage")
                        and "live_role_join" in evidence
                    ):
                        if causal_window is None:
                            causal_window = live_role_window(cursor, i, m)
                        return causal_window
                    projected = index.evidence_rows(evidence, cursor + 1, i, boundary)
                    return projected if projected is not None else full_window()

                ev = [
                    grower.evaluate(
                        cursor + 1,
                        i,
                        boundary,
                        lambda e=e: evidence_rows(e),
                        summ,
                        outdir,
                    )
                    if grower is not None
                    else _audit_evidence(e, evidence_rows(e), summ, outdir)
                    for e, grower in zip(m["evidence"], growers)
                ]
                evidence_details = [
                    {"type": e["type"], "ok": o, "detail": d}
                    for e, (o, d) in zip(m["evidence"], ev)
                ]
                if not all(o for o, _ in ev):
                    reason = "independent evidence missing"
                    continue
                plausible = True
                for d in m.get("supported_deltas", []):
                    kill_spec = d.get("player_kills", {})
                    delta_rows, previous_rows = full_window(), rows[: cursor + 1]
                    if "live_role_join" in kill_spec:
                        delta_rows = evidence_rows(dict(kill_spec, type="player_kills"))
                        # Report baselines must obey the same causal prefix as the opt-in kill ledger.
                        previous_raw = original_indices[cursor] if cursor >= 0 else -1
                        previous_rows = [
                            original_rows[index]
                            for index in sorted(original_indices[: cursor + 1])
                            if index <= previous_raw
                        ]
                    vals = [_get(o, "reported." + d["key"]) for o in _obs(delta_rows)]
                    vals = [v for v in vals if _num(v)]
                    prev_vals = [
                        _get(o, "reported." + d["key"]) for o in _obs(previous_rows)
                    ]
                    prev_vals = [v for v in prev_vals if _num(v)]
                    baseline = prev_vals[-1] if prev_vals else vals[0] if vals else None
                    delta = (
                        vals[-1] - baseline if vals and baseline is not None else None
                    )
                    measured = _audit_kills(
                        evidence_rows(dict(kill_spec, type="player_kills")), kill_spec
                    )
                    if (
                        delta is None
                        or delta < 0
                        or delta > measured * d.get("per_kill", 1)
                    ):
                        plausible = False
                        reason = f"unsupported reported delta {d['key']}"
                        break
                if plausible:
                    chosen = i
                    reason = "independently evidenced"
                    break
        passed = chosen is not None
        details.append(
            {
                "id": m["id"],
                "passed": passed,
                "reason": reason,
                "evidence": evidence_details,
                **(
                    {
                        "frame": rows[chosen].get("frame"),
                        "sim_s": _audit_time(rows[chosen]),
                        "row_index": chosen,
                    }
                    if passed
                    else {}
                ),
            }
        )
        if not passed:
            break
        reached += 1
        cursor = chosen
        last_t = _audit_time(rows[chosen])
    fraction = reached / len(milestones)
    result = {
        "reached": reached,
        "total": len(milestones),
        "fraction": fraction,
        "level": floor_level(fraction),
        "complete": reached == len(milestones),
        "milestones": details,
    }
    if violation:
        result["violation"] = violation
    result["failure_attribution"] = completion_attribution(rows, summ, result)
    return result


# Exact-result reuse only. Content validation/hashing is repeated on EVERY lookup, including hits.
_AUDIT_CACHE_MAX_ENTRIES = 4
_AUDIT_CACHE_MAX_ROWS = 500000
_AUDIT_CACHE_MAX_PAYLOAD_BYTES = 512 * 1024 * 1024
_AUDIT_CACHE_MAX_RESULT_BYTES = 8 * 1024 * 1024
_AUDIT_CACHE_MAX_ROOT_FILES = 4096
_AUDIT_CACHE_MAX_ROOT_ENTRIES = 8192
_AUDIT_CACHE_MAX_ROOT_NAME_BYTES = 1024 * 1024
_AUDIT_CACHE_MAX_ROOT_BYTES = 2 * 1024 * 1024 * 1024
_AUDIT_CACHE = {}
_AUDIT_CACHE_LOCK = _audit_threading.RLock()
_AUDIT_CACHE_STATS = {
    "hits": 0,
    "misses": 0,
    "bypasses": 0,
    "hash_wall_s": 0.0,
    "payload_bytes": 0,
    "root_bytes": 0,
    "store_recheck_wall_s": 0.0,
    "store_recheck_root_bytes": 0,
    "store_recheck_payload_bytes": 0,
}


def _audit_json_context(value):
    """Strict built-in JSON tree; no custom reduction hooks, tuple/key coercion, cycles or nonfinite numbers."""
    done, active = set(), set()
    remaining = [20000000]

    def visit(item, depth):
        remaining[0] -= 1
        if remaining[0] < 0 or depth > 128:
            return False
        kind = type(item)
        if kind in (str, int, bool, type(None)):
            return True
        if kind is float:
            return math.isfinite(item)
        if kind not in (list, dict):
            return False
        identity = id(item)
        if identity in active:
            return False
        if identity in done:
            return True
        if kind is dict and any(type(key) is not str for key in item):
            return False
        active.add(identity)
        # Same visits in the same order as visit(child, depth + 1) for each child, with scalar children inlined (no call).
        below = depth + 1
        for child in item.values() if kind is dict else item:
            child_kind = type(child)
            if child_kind in scalars:
                remaining[0] -= 1
                if remaining[0] < 0 or below > 128:
                    return False
            elif child_kind is float:
                remaining[0] -= 1
                if remaining[0] < 0 or below > 128 or not math.isfinite(child):
                    return False
            elif not visit(child, below):
                return False
        active.remove(identity)
        done.add(identity)
        return True

    scalars = (str, int, bool, type(None))
    try:
        return visit(value, 0)
    except (RecursionError, TypeError, ValueError):
        return False


def _audit_root_digest(outdir):
    """Bind current bytes of the entire evidence directory; never follow links or trust saved hashes/stat alone."""
    digest, total, count, entries, name_bytes = hashlib.sha256(), 0, 0, 0, 0
    if outdir == "":
        return digest.digest(), total
    root = os.path.abspath(outdir)
    digest.update(os.fsencode(root))
    if not os.path.lexists(root):
        digest.update(b"missing-root")
        return digest.digest(), total
    try:
        if os.path.islink(root) or not os.path.isdir(root):
            return None

        def traversal_error(error):
            raise error

        for directory, dirs, files in os.walk(
            root, followlinks=False, onerror=traversal_error
        ):
            dirs.sort()
            files.sort()
            entries += len(dirs) + len(files)
            name_bytes += sum(
                len(os.fsencode(os.path.relpath(os.path.join(directory, name), root)))
                for name in dirs + files
            )
            if (
                entries > _AUDIT_CACHE_MAX_ROOT_ENTRIES
                or name_bytes > _AUDIT_CACHE_MAX_ROOT_NAME_BYTES
            ):
                return None
            for name in dirs:
                if os.path.islink(os.path.join(directory, name)):
                    return None
            for name in files:
                path = os.path.join(directory, name)
                before = os.stat(path, follow_symlinks=False)
                if not _audit_stat.S_ISREG(before.st_mode):
                    return None
                count += 1
                total += before.st_size
                if (
                    count > _AUDIT_CACHE_MAX_ROOT_FILES
                    or total > _AUDIT_CACHE_MAX_ROOT_BYTES
                ):
                    return None
                relative = os.path.relpath(path, root).encode("utf-8", "surrogatepass")
                digest.update(len(relative).to_bytes(8, "big"))
                digest.update(relative)
                content = hashlib.sha256()
                with open(path, "rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if (opened.st_dev, opened.st_ino, opened.st_size) != (
                        before.st_dev,
                        before.st_ino,
                        before.st_size,
                    ):
                        return None
                    read_bytes = 0
                    while True:
                        block = stream.read(
                            min(1024 * 1024, before.st_size - read_bytes + 1)
                        )
                        if not block:
                            break
                        read_bytes += len(block)
                        if read_bytes > before.st_size:
                            return None
                        content.update(block)
                    after = os.fstat(stream.fileno())
                current = os.stat(path, follow_symlinks=False)
                signature = lambda st: (
                    st.st_dev,
                    st.st_ino,
                    st.st_size,
                    st.st_mtime_ns,
                    st.st_ctime_ns,
                )
                if signature(before) != signature(after) or signature(
                    after
                ) != signature(current):
                    return None
                digest.update(content.digest())
        return digest.digest(), total
    except (OSError, ValueError, TypeError):
        return None


class _EvaluationAuditMemo:
    """grader-fix: exact reuse of milestone audits inside ONE evaluate_cases call, for sessions of any size.

    evaluate_cases runs after every game process is dead and the evidence is locked; no assertion mutates rows or summaries.
    Inside that call a row segment is identified by the identity of its row objects (a tuple snapshot is kept, so ids cannot
    be reused while an entry lives). Each distinct segment is JSON-validated once; each distinct (segment, chain, summary,
    evidence dir, level rule) is audited once. The evidence dir is bound by a cheap stat fingerprint (path, type, size,
    mtime, inode), not a content hash. The result is computed by the unchanged _audit_milestones_uncached with the same
    _index_enabled flag, so it is identical to an uncached call. Memory: pinned row references and stored results are capped
    (oldest evicted); the memo is discarded when evaluate_cases returns."""

    MAX_PINNED_ROWS = 40_000_000  # row references held by remembered segments (8 bytes each, <= 320 MB)
    MAX_RESULT_BYTES = (
        8 * 1024 * 1024
    )  # a larger audit result is returned but not stored
    MAX_STORED_BYTES = 256 * 1024 * 1024  # all stored results together
    MAX_EVIDENCE_ENTRIES = (
        100000  # an evidence dir with more entries is not fingerprinted (no reuse)
    )

    def __init__(self):
        self.sequences, self.order, self.pinned, self.token = {}, [], 0, 0
        self.results, self.stored = {}, 0
        self.stats = {
            "hits": 0,
            "misses": 0,
            "uncacheable": 0,
            "segments_validated": 0,
            "validate_s": 0.0,
            "audit_s": 0.0,
        }

    def _segment(self, rows):
        bucket = (len(rows), id(rows[0]) if rows else 0, id(rows[-1]) if rows else 0)
        for entry in self.sequences.get(bucket, ()):
            if all(map(_memo_is, entry["rows"], rows)):
                return entry
        started = time.perf_counter()
        self.token += 1
        entry = {
            "rows": tuple(rows),
            "supported": _audit_json_context(rows),
            "token": self.token,
            "bucket": bucket,
        }
        self.stats["segments_validated"] += 1
        self.stats["validate_s"] += time.perf_counter() - started
        self.sequences.setdefault(bucket, []).append(entry)
        self.order.append(entry)
        self.pinned += len(rows)
        while self.pinned > self.MAX_PINNED_ROWS and len(self.order) > 1:
            old = self.order.pop(0)
            self.pinned -= len(old["rows"])
            self.sequences[old["bucket"]].remove(old)
            for key in [k for k in self.results if k[0] == old["token"]]:
                self.stored -= len(self.results.pop(key))
        return entry

    @classmethod
    def evidence_fingerprint(cls, outdir):
        if outdir == "":
            return ()
        root = os.path.abspath(outdir)
        try:
            if not os.path.lexists(root):
                return ("missing",)
            top = os.lstat(root)
            if not _audit_stat.S_ISDIR(top.st_mode):
                return None
            items = [(".", top.st_mode, top.st_size, top.st_mtime_ns, top.st_ino)]

            def traversal_error(error):
                raise error

            for directory, dirs, files in os.walk(
                root, followlinks=False, onerror=traversal_error
            ):
                dirs.sort()
                files.sort()
                for name in dirs + files:
                    path = os.path.join(directory, name)
                    st = os.lstat(path)
                    items.append(
                        (
                            os.path.relpath(path, root),
                            st.st_mode,
                            st.st_size,
                            st.st_mtime_ns,
                            st.st_ino,
                        )
                    )
                    if len(items) > cls.MAX_EVIDENCE_ENTRIES:
                        return None
            return tuple(items)
        except (OSError, ValueError, TypeError):
            return None

    def audit(self, chain, rows, summ, outdir):
        entry = self._segment(rows)
        chain_ok, summ_ok = _audit_json_context(chain), _audit_json_context(summ)
        supported = (
            chain_ok and entry["supported"] and summ_ok
        )  # exactly the flag audit_milestones computes
        evidence = self.evidence_fingerprint(outdir) if supported else None
        if evidence is None:
            self.stats["uncacheable"] += 1
            return _audit_milestones_uncached(
                chain, rows, summ, outdir, _index_enabled=supported
            )
        key = (
            entry["token"],
            json.dumps(chain),
            hashlib.sha256(_audit_pickle.dumps(summ, protocol=4)).digest(),
            outdir,
            LEVEL_RULE,
            evidence,
        )
        stored = self.results.get(key)
        if stored is not None:
            self.stats["hits"] += 1
            return _audit_pickle.loads(stored)
        self.stats["misses"] += 1
        started = time.perf_counter()
        result = _audit_milestones_uncached(
            chain, rows, summ, outdir, _index_enabled=True
        )
        self.stats["audit_s"] += time.perf_counter() - started
        if (
            _audit_json_context(result)
            and self.evidence_fingerprint(outdir) == evidence
        ):
            blob = _audit_pickle.dumps(result, protocol=4)
            if (
                len(blob) <= self.MAX_RESULT_BYTES
                and self.stored + len(blob) <= self.MAX_STORED_BYTES
            ):
                self.results[key] = blob
                self.stored += len(blob)
        return result


_EVAL_AUDIT_MEMO = None  # set only while evaluate_cases runs


def audit_milestones(chain, rows, summ=None, outdir=""):
    memo = _EVAL_AUDIT_MEMO
    if memo is not None and type(rows) is list and type(outdir) is str:
        return memo.audit(chain, rows, summ, outdir)
    started, payload_bytes, root_bytes = time.perf_counter(), 0, 0
    supported = all(_audit_json_context(value) for value in (chain, rows, summ))
    key = None
    if (
        supported
        and type(rows) is list
        and len(rows) <= _AUDIT_CACHE_MAX_ROWS
        and type(outdir) is str
        and outdir != ""
    ):
        root = _audit_root_digest(outdir)
        if root is not None:
            root_digest, root_bytes = root
            # Only validated built-ins reach pickle.dumps; no arbitrary object/reducer is ever invoked.
            payload = _audit_pickle.dumps(
                (chain, rows, summ, outdir, LEVEL_RULE), protocol=4
            )
            payload_bytes = len(payload)
            if payload_bytes <= _AUDIT_CACHE_MAX_PAYLOAD_BYTES:
                fingerprint = hashlib.sha256(payload)
                fingerprint.update(root_digest)
                key = fingerprint.digest()
            del payload
    with _AUDIT_CACHE_LOCK:
        _AUDIT_CACHE_STATS["hash_wall_s"] += time.perf_counter() - started
        _AUDIT_CACHE_STATS["payload_bytes"] += payload_bytes
        _AUDIT_CACHE_STATS["root_bytes"] += root_bytes
        cached = _AUDIT_CACHE.get(key) if key is not None else None
        if cached is not None:
            _AUDIT_CACHE_STATS["hits"] += 1
            return _audit_copy.deepcopy(cached)
        _AUDIT_CACHE_STATS["misses" if key is not None else "bypasses"] += 1
    result = _audit_milestones_uncached(
        chain, rows, summ, outdir, _index_enabled=supported
    )
    if (
        key is not None
        and _audit_json_context(result)
        and len(_audit_pickle.dumps(result, protocol=4))
        <= _AUDIT_CACHE_MAX_RESULT_BYTES
    ):
        # A writer changing root evidence during computation cannot seed a reusable pass.
        recheck_started = time.perf_counter()
        current = _audit_root_digest(outdir)
        current_key, current_size = None, 0
        if current is not None and all(
            _audit_json_context(value) for value in (chain, rows, summ)
        ):
            current_payload = _audit_pickle.dumps(
                (chain, rows, summ, outdir, LEVEL_RULE), protocol=4
            )
            current_size = len(current_payload)
            fingerprint = hashlib.sha256(current_payload)
            fingerprint.update(current[0])
            current_key = fingerprint.digest()
            del current_payload
        with _AUDIT_CACHE_LOCK:
            _AUDIT_CACHE_STATS["store_recheck_wall_s"] += (
                time.perf_counter() - recheck_started
            )
            _AUDIT_CACHE_STATS["store_recheck_payload_bytes"] += current_size
            if current is not None:
                _AUDIT_CACHE_STATS["store_recheck_root_bytes"] += current[1]
        if current_key == key:
            with _AUDIT_CACHE_LOCK:
                if key not in _AUDIT_CACHE:
                    while len(_AUDIT_CACHE) >= _AUDIT_CACHE_MAX_ENTRIES:
                        _AUDIT_CACHE.pop(next(iter(_AUDIT_CACHE)))
                _AUDIT_CACHE[key] = _audit_copy.deepcopy(result)
    return result


def _check_milestone_chain(a, rows, summ, outdir):
    result = audit_milestones(a["chain"], rows, summ, outdir)
    # One assertion per prefix milestone gives fraction-of-chain partial credit through unchanged rubric scoring.
    through = a.get("through", result["total"])
    if not isinstance(through, int) or not 1 <= through <= result["total"]:
        raise InfraError("invalid milestone through")
    return result["reached"] >= through, json.dumps(
        result, sort_keys=True, separators=(",", ":")
    )


def _check_segment_milestone(a, rows, summ, outdir):
    part = next((s for s in summ.get("segments", []) if s["id"] == a["segment"]), None)
    if not part or not part.get("attempts"):
        return False, "segment never ran"
    attempt = part["attempts"][-1]
    part_rows = [r for r in rows if r.get("segment_id") == a["segment"]]
    part_summ = {
        "save_snapshot": attempt.get("save_snapshot"),
        "save_witnesses": attempt.get("save_witnesses"),
    }
    return _check_milestone_chain(a, part_rows, part_summ, attempt.get("out", outdir))


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for data in iter(lambda: f.read(1 << 20), b""):
            h.update(data)
    return h.hexdigest()


def _save_root(uproject):
    return os.path.join(os.path.dirname(uproject), "Saved", "SaveGames")


def _save_hashes(uproject):
    return {k: [v[0], v[2]] for k, v in snapshot_savegames(uproject).items()}


def _checkpoint_saves(uproject, checkpoint):
    """Root-side immutable retry checkpoint. Refuse symlink components rather than following game-owned paths."""
    saved = _save_root(uproject)
    for p in (os.path.dirname(saved), saved):
        if os.path.islink(p):
            raise ValueError("save directory is a symlink")
    manifest = _save_hashes(uproject)
    os.makedirs(checkpoint, exist_ok=False)
    for rel in manifest:
        p = os.path.join(saved, rel)
        if any(
            os.path.islink(os.path.join(saved, *rel.split(os.sep)[:n]))
            for n in range(1, len(rel.split(os.sep)) + 1)
        ):
            raise ValueError("save path is a symlink")
        dest = os.path.join(checkpoint, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(p, dest)
    # Detect a copy race or content mutation rather than accepting a checkpoint that differs from its manifest.
    for rel, (size, digest) in manifest.items():
        p = os.path.join(checkpoint, rel)
        if os.path.getsize(p) != size or _file_sha256(p) != digest:
            raise ValueError("save changed during checkpoint")
    return manifest


def _restore_saves(uproject, checkpoint, manifest):
    saved = _save_root(uproject)
    if os.path.islink(os.path.dirname(saved)):
        raise ValueError("Saved directory is a symlink")
    _clear(saved)
    os.makedirs(saved, exist_ok=True)
    for rel, (size, digest) in manifest.items():
        source = os.path.join(checkpoint, rel)
        if os.path.getsize(source) != size or _file_sha256(source) != digest:
            raise ValueError("checkpoint hash mismatch")
        dest = os.path.join(saved, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(source, dest)
    if _save_hashes(uproject) != manifest:
        raise ValueError("restored save hash mismatch")


def _offset_segment_rows(rows, frame_offset, sim_offset, segment_id):
    out = []
    for r in rows:
        r = json.loads(json.dumps(r))
        r["segment_id"] = segment_id
        if _num(r.get("frame")):
            r["frame"] += frame_offset
        if _num(r.get("ms")):
            r["ms"] += sim_offset * 1000
        if _num(r.get("sim")):
            r["sim"] += sim_offset
        if r.get("t") == "track":
            cols = r.get("cols", [])
            for v in r.get("rows", []):
                for k, off in (
                    ("f", frame_offset),
                    ("s", sim_offset),
                    ("ms", sim_offset * 1000),
                ):
                    if k in cols and _num(v[cols.index(k)]):
                        v[cols.index(k)] += off
        out.append(r)
    return out


def _handoff_save_observed(before, after, rows, summ):
    if after != before:
        return True
    written = {
        r.get("file")
        for r in _events(
            rows, {"name": "save_file", "where": {"change": "created|modified"}}
        )
    }
    witnesses = summ.get("save_witnesses") or {}
    if not witnesses.get("unsafe"):
        for record in witnesses.get("records", []):
            name = record.get("file")
            if (
                record.get("changed")
                and name in written
                and name in after
                and after[name] == [record.get("size"), record.get("sha256")]
            ):
                return True
    # Root snapshots include write metadata, even when valid mission saves repeat identical content.
    snapshot = summ.get("save_snapshot") or {}
    old = snapshot.get("before") or {}
    new = snapshot.get("after") or {}
    return any(
        name in written
        and name in new
        and name in old
        and new[name][1] != old[name][1]
        and name in after
        and after[name] == [new[name][0], new[name][2]]
        for name in after
    )


def _audit_handoff(handoff, audit, rows, summ):
    if (
        not isinstance(handoff, dict)
        or not handoff.get("after_milestone")
        or not handoff.get("save", {}).get("fields")
    ):
        raise InfraError(
            "semantic handoff needs after_milestone and nonempty declared save.fields"
        )
    marker = next(
        (
            m
            for m in audit.get("milestones", [])
            if m["id"] == handoff["after_milestone"] and m.get("passed")
        ),
        None,
    )
    if marker is None:
        return False, "handoff progress milestone not reached"
    # Must match audit_milestones: marker.row_index addresses this exact frame/emission ordering.
    ordered = sorted(
        enumerate(rows), key=lambda pair: (pair[1].get("frame", 0), pair[0])
    )
    following = [r for _, r in ordered[marker["row_index"] + 1 :]]
    return _audit_decoded_save(handoff["save"], following, summ)


def run_segment_session(uproject, session, outdir):
    """Opt-in save-chained runner; failed attempts never contaminate the next attempt or next segment."""
    _asset_not_ready_policy(session)
    parts = session.get("segments", [])
    if not parts or len({s["id"] for s in parts}) != len(parts):
        raise InfraError("segments need unique ids")
    # Checkpoints are outside the chowned project/output subtree. Never put root-owned evidence inside the game directory.
    checkpoint_root = os.path.join(OUTD, "segment-checkpoints", session["id"])
    os.makedirs(checkpoint_root, exist_ok=True)
    checkpoint = os.path.join(checkpoint_root, "initial")
    try:
        manifest = _checkpoint_saves(uproject, checkpoint)
    except (OSError, ValueError) as e:
        return [], {
            "segments": [],
            "failure_attribution": {"kind": "game_blocked", "reason": str(e)},
        }
    all_rows, results, frame_offset, sim_offset = [], [], 0, 0.0
    last_summ = {}
    asset_missing_captures = []
    for part in parts:
        _asset_not_ready_policy(part)
        if not part.get("audit"):
            raise InfraError("every segment requires independent milestone audit")
        budget = part.get("wall_budget_s", 900)
        if not _num(budget) or budget <= 0:
            raise InfraError("invalid segment wall budget")
        started, attempts, accepted = time.monotonic(), [], False
        for n in range(part.get("retries", 2) + 1):
            left = budget - (time.monotonic() - started)
            if left <= 125:
                break  # ue-playtest hard-stop grace is 120 s; leave enough budget for it.
            case = {
                k: v
                for k, v in part.items()
                if k not in ("audit", "wall_budget_s", "retries")
            }
            if "asset_not_ready_policy" in session:
                case["asset_not_ready_policy"] = _asset_not_ready_policy(session)
            case["max_seconds"] = int(
                min(case.get("max_seconds", left - 120), left - 120)
            )
            case["trace"] = [{"completion": True}] + case.get("trace", [])
            if case["max_seconds"] <= 0:
                break
            attempt_out = os.path.join(outdir, part["id"], f"attempt-{n + 1}")
            try:
                _restore_saves(uproject, checkpoint, manifest)
                before = _save_hashes(uproject)
                # Single launch: outer retries preserve the exact input save and wall budget.
                if n and last_summ.get("crashed"):
                    _budget_build_loss("crash_retry_relaunch", attempt_out)
                rows, summ = _playtest_once(
                    uproject,
                    case,
                    attempt_out,
                    case.get("nullrhi", session.get("nullrhi", False)),
                )
                _apply_asset_capture_policy(case, rows, summ, attempt_out)
                if _asset_not_ready_policy(case) == "missing_capture":
                    for capture in summ.get("missing_captures", []):
                        saved = dict(
                            capture,
                            segment=part["id"],
                            attempt=n + 1,
                            native_frame=capture["frame"],
                        )
                        saved["frame"] += frame_offset
                        if "ms" in saved:
                            saved["native_ms"] = saved["ms"]
                            saved["ms"] += sim_offset * 1000
                        asset_missing_captures.append(saved)
                if _asset_not_ready_policy(
                    case
                ) == "missing_capture" and _asset_observer_unavailable(summ):
                    raise InfraError(
                        "observer asset readiness budget exhausted during segment"
                    )
                after = _save_hashes(uproject)
                audit = audit_milestones(part["audit"], rows, summ, attempt_out)
                changed = _handoff_save_observed(before, after, rows, summ)
                accepted = (
                    audit["complete"]
                    and not summ.get("crashed")
                    and not summ.get("timed_out")
                    and not summ.get("execution_unavailable")
                )
                if part.get("handoff"):
                    handoff_ok, handoff_detail = _audit_handoff(
                        part["handoff"], audit, rows, summ
                    )
                    if not handoff_ok:
                        accepted = False
                        audit["failure_attribution"] = {
                            "kind": "bot_failed",
                            "reason": handoff_detail,
                        }
                if part.get("require_save", True) and not changed:
                    accepted = False
                    audit["failure_attribution"] = {
                        "kind": "game_blocked",
                        "reason": "no observed save write for handoff",
                    }
                if accepted:
                    next_checkpoint = os.path.join(
                        checkpoint_root, part["id"] + f"-{n + 1}"
                    )
                    manifest = _checkpoint_saves(uproject, next_checkpoint)
                    checkpoint = next_checkpoint
                attempt = {
                    "attempt": n + 1,
                    "accepted": accepted,
                    "input_save_hashes": before,
                    "output_save_hashes": after,
                    "audit": audit,
                    "failure_attribution": audit["failure_attribution"],
                    "save_snapshot": summ.get("save_snapshot"),
                    "save_witnesses": summ.get("save_witnesses"),
                    "out": attempt_out,
                }
            except (OSError, ValueError) as e:
                rows, summ = [], {}
                attempt = {
                    "attempt": n + 1,
                    "accepted": False,
                    "failure_attribution": {
                        "kind": "game_blocked",
                        "reason": "save integrity: " + str(e),
                    },
                }
                accepted = False
            attempts.append(attempt)
            last_summ = summ
            if accepted:
                combined = _offset_segment_rows(
                    rows, frame_offset, sim_offset, part["id"]
                )
                all_rows.extend(combined)
                frame_offset = (
                    max((r.get("frame", 0) for r in all_rows), default=frame_offset) + 1
                )
                sim_offset = (
                    max((_audit_time(r) for r in all_rows), default=sim_offset) + 1 / 30
                )
                break
        results.append(
            {
                "id": part["id"],
                "accepted": accepted,
                "attempts": attempts,
                "wall_s": round(time.monotonic() - started, 3),
                "failure_attribution": attempts[-1]["failure_attribution"]
                if attempts
                else {"kind": "bot_failed", "reason": "segment wall budget exhausted"},
            }
        )
        if not accepted:
            # Keep evidence from the final failed attempt for per-milestone partial credit; never continue the save chain.
            if attempts:
                all_rows.extend(
                    _offset_segment_rows(rows, frame_offset, sim_offset, part["id"])
                )
        # Persist each accepted prefix before another launch can consume the global wall budget.
        os.makedirs(outdir, exist_ok=True)
        with open(os.path.join(outdir, "observe.jsonl"), "w") as handle:
            handle.writelines(json.dumps(row) + "\n" for row in all_rows)
        _atomic_json(
            os.path.join(outdir, "summary.json"),
            dict(
                last_summ,
                segments=results,
                chain_complete=False,
                failure_attribution=results[-1]["failure_attribution"],
            ),
        )
        if not accepted:
            break
    complete = len(results) == len(parts) and all(r["accepted"] for r in results)
    summary = dict(
        last_summ,
        segments=results,
        chain_complete=complete,
        failure_attribution={"kind": "passed", "reason": "all segments audited"}
        if complete
        else results[-1]["failure_attribution"],
    )
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "observe.jsonl"), "w") as f:
        f.writelines(json.dumps(row) + "\n" for row in all_rows)
    _atomic_json(os.path.join(outdir, "summary.json"), summary)
    if asset_missing_captures:
        summary["missing_captures"] = asset_missing_captures
        summary["asset_not_ready_policy"] = "missing_capture"
        _atomic_json(os.path.join(outdir, "summary.json"), summary)
    lock_evidence(outdir)
    return all_rows, summary


# ---------- optional isolated two-lane execution; no effect unless execution.workers == 2 ----------
import collections as _sched_collections
import concurrent.futures as _sched_futures
import pwd as _sched_pwd
import signal as _sched_signal
import stat as _sched_stat
import threading as _sched_threading
import uuid as _sched_uuid


class VerifierBudgetUnavailable(BaseException):
    """Verifier budget unavailable: never an agent build error or proof of a game crash."""


class VerifierWallBudget:
    """Measured monotonic deadline covering build, warmup, play, judge and final cleanup/output.

    Instantiate at main() entry, BEFORE assembly/build. call() is for bounded main-thread phases;
    worker processes are bounded separately by their absolute play_deadline.
    """

    def __init__(
        self, total_s, started=None, judge_reserve_s=900, cleanup_reserve_s=120
    ):
        if (
            total_s <= 0
            or judge_reserve_s < 0
            or cleanup_reserve_s <= 0
            or judge_reserve_s + cleanup_reserve_s >= total_s
        ):
            raise InfraError("invalid verifier wall budget/reserves")
        self.started = time.monotonic() if started is None else started
        self.deadline = self.started + total_s
        self.judge_reserve_s, self.cleanup_reserve_s = (
            judge_reserve_s,
            cleanup_reserve_s,
        )

    def stage_deadline(self, stage):
        # grader-fix: every stage except "judge" and "cleanup" (build, warmup, play, and "evaluate" = sanitize_shots +
        # evaluate_cases) keeps the full judge AND cleanup reserves, so the judge always starts with its whole reserve.
        reserve = (
            0
            if stage == "cleanup"
            else self.cleanup_reserve_s
            if stage == "judge"
            else self.cleanup_reserve_s + self.judge_reserve_s
        )
        return self.deadline - reserve

    def remaining(self, stage="play"):
        return max(0, self.stage_deadline(stage) - time.monotonic())

    def call(self, stage, function, *args, cap_s=None, **kwargs):
        available = self.remaining(stage)
        if cap_s is not None:
            available = min(available, cap_s)
        if available <= 0:
            raise VerifierBudgetUnavailable(f"{stage}: global wall budget exhausted")
        if _sched_threading.current_thread() is not _sched_threading.main_thread():
            raise RuntimeError("main phase wall guard must run on the main thread")
        previous_handler = _sched_signal.getsignal(_sched_signal.SIGALRM)
        previous_timer = _sched_signal.getitimer(_sched_signal.ITIMER_REAL)
        if previous_timer[0] > 0:
            available = min(available, previous_timer[0])

        def expire(signum, frame):
            raise VerifierBudgetUnavailable(f"{stage}: global wall budget exhausted")

        _sched_signal.signal(_sched_signal.SIGALRM, expire)
        started = time.monotonic()
        _sched_signal.setitimer(_sched_signal.ITIMER_REAL, available)
        try:
            return function(*args, **kwargs)
        finally:
            _sched_signal.setitimer(_sched_signal.ITIMER_REAL, 0)
            _sched_signal.signal(_sched_signal.SIGALRM, previous_handler)
            if previous_timer[0] > 0:
                _sched_signal.setitimer(
                    _sched_signal.ITIMER_REAL,
                    max(1e-6, previous_timer[0] - (time.monotonic() - started)),
                    previous_timer[1],
                )


def _scheduler_units(sessions, execution):
    """Legacy fresh-save groups are indivisible; explicit ordered lanes may join whole groups only."""
    workers = execution.get("workers", 1)
    if workers not in (1, 2):
        raise InfraError("execution.workers must be 1 or 2")
    ids = [s["id"] for s in sessions]
    if len(set(ids)) != len(ids):
        raise InfraError("duplicate session ids")
    by_id = {s["id"]: s for s in sessions}
    groups = []
    for session in sessions:
        if not groups or session.get("fresh_save"):
            groups.append([])
        groups[-1].append(session)
    group_of = {s["id"]: i for i, group in enumerate(groups) for s in group}
    assigned, units = set(), []
    inactive = set(execution.get("inactive_sessions", []))
    for lane in execution.get("lanes", []):
        if not isinstance(lane, list) or not lane:
            raise InfraError("execution.lanes requires nonempty ordered lists")
        active_lane = []
        for sid in lane:
            if sid not in by_id:
                if sid not in inactive:
                    raise InfraError(f"unknown lane session {sid}")
                continue
            if sid in assigned:
                raise InfraError(f"session assigned twice: {sid}")
            assigned.add(sid)
            active_lane.append(sid)
        position = 0
        while position < len(active_lane):
            group = groups[group_of[active_lane[position]]]
            expected = [s["id"] for s in group]
            if active_lane[position : position + len(expected)] != expected:
                raise InfraError(
                    "ordered lane must include complete consecutive fresh_save dependency groups"
                )
            position += len(expected)
        if active_lane:
            units.append([by_id[sid] for sid in active_lane])
    independent = set(execution.get("independent_sessions", []))
    if independent - set(ids) - inactive:
        raise InfraError("unknown independent session")
    # A declaration cannot split legacy ancestry. Group heads may be named for documentation only.
    heads = {group[0]["id"] for group in groups}
    if independent - heads - inactive:
        raise InfraError(
            "independent declaration must name a whole fresh_save group head, never an interior session"
        )
    for group in groups:
        if any(s["id"] in assigned for s in group):
            if not all(s["id"] in assigned for s in group):
                raise InfraError("incomplete fresh_save dependency group")
            continue
        units.append(group)
    return units


def _scheduler_prepare_sessions(cases, rng):
    """Random choices and demo expansion stay in original session order, independent of completion scheduling."""
    if cases.get("_scheduler_prepared"):
        return cases["sessions"]
    prepared = []
    for original in cases["sessions"]:
        variant = rng.choice(original.get("variants") or [{}])
        encoded = json.dumps(original)
        for k, v in variant.items():
            encoded = encoded.replace("{{" + k + "}}", json.dumps(v).strip('"'))
        sess = json.loads(encoded)
        sess["_scheduler_variant"] = variant
        if sess.get("demo"):
            sub = (
                SUB
                if os.path.isdir(os.path.join(SUB, "Content"))
                else os.path.join(SUB, PROJECT_NAME)
            )
            path = os.path.join(sub, "Demos", sess["demo"] + ".json")
            try:
                with open(path) as f:
                    steps = json.load(f)
            except Exception:
                steps = []
                log("demo missing/invalid:", path)
            if not isinstance(steps, list):
                steps = []
            allowed = {
                "key",
                "event",
                "action",
                "value",
                "hold",
                "release",
                "click",
                "click_text",
                "look_at",
                "goto",
                "radius",
                "max_frames",
                "nav",
                "wait",
                "frame",
                "mark",
                "shot",
            }
            steps = [
                {k: v for k, v in st.items() if k in allowed}
                for st in steps
                if isinstance(st, dict)
                and not ({"camera", "camera_release", "quit"} & set(st))
            ]
            sess["trace"] = (
                [{"frame": 30, "mark": "demo_start"}]
                + [s for s in steps if s]
                + [{"wait": 60, "mark": "demo_end"}, {"wait": 30, "quit": True}]
            )
            sess["max_seconds"] = min(int(sess.get("max_seconds", 1800)), 3600)
        prepared.append(sess)
    return prepared


def _scheduler_unavailable(session, reason, outdir):
    # No synthetic crash/timeout/end row: unavailable assertions fail and stability penalties have no fabricated evidence.
    return (
        [],
        {
            "execution_unavailable": True,
            "failure_attribution": {"kind": "bot_failed", "reason": reason},
        },
        outdir,
        session.get("_scheduler_variant", {}),
    )


def _scheduler_dispatch(units, workers, deadline, launch):
    """At most two active callbacks; unit order is stable, completion order does not alter session identity."""
    if workers not in (1, 2):
        raise InfraError("scheduler supports at most two workers")
    pending = _sched_collections.deque(enumerate(units))
    active = {}
    completed = {}
    free = list(range(workers))
    with _sched_futures.ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            while pending or active:
                while pending and free and time.monotonic() < deadline:
                    index, unit = pending.popleft()
                    lane = free.pop(0)
                    active[pool.submit(launch, lane, index, unit)] = (lane, index)
                if not active:
                    break
                done, _ = _sched_futures.wait(
                    active,
                    timeout=max(0.001, deadline - time.monotonic()),
                    return_when=_sched_futures.FIRST_COMPLETED,
                )
                if not done:
                    # launch() must enforce the same deadline on its subprocess, then return after its own-user cleanup.
                    done, _ = _sched_futures.wait(
                        active, return_when=_sched_futures.FIRST_COMPLETED
                    )
                for future in done:
                    lane, index = active.pop(future)
                    free.append(lane)
                    free.sort()
                    try:
                        completed[index] = future.result()
                    except Exception as e:
                        completed[index] = {"worker_error": repr(e)}
        except VerifierBudgetUnavailable:
            # All real launch callbacks use the absolute deadline, so only their owned-user cleanup remains.
            for future, (lane, index) in list(active.items()):
                try:
                    completed[index] = future.result()
                except Exception as e:
                    completed[index] = {"worker_error": repr(e)}
    return completed, [index for index, _ in pending]


class _SchedulerIdentities:
    """Unique users created by THIS verifier only; never adopt or kill a preexisting identity."""

    def __init__(self, root, workers):
        self.root, self.workers, self.owned = root, workers, []

    def __enter__(self):
        if os.geteuid() != 0:
            raise InfraError(
                "isolated concurrent scheduler requires root user management"
            )
        try:
            for lane in range(self.workers):
                name = "uev_" + _sched_uuid.uuid4().hex[:12]
                home = os.path.join(self.root, f"lane{lane}", "home")
                result = subprocess.run(
                    [
                        "useradd",
                        "--system",
                        "--user-group",
                        "--no-create-home",
                        "--home-dir",
                        home,
                        name,
                    ],
                    capture_output=True,
                    env=child_env(),
                )
                if result.returncode:
                    raise InfraError("could not create isolated verifier lane user")
                uid = _sched_pwd.getpwnam(name).pw_uid
                self.owned.append((name, uid, home))
            return self.owned
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, exc_type, exc, tb):
        failed = False
        for name, uid, home in reversed(self.owned):
            try:
                if _sched_pwd.getpwnam(name).pw_uid != uid:
                    failed = True
                    continue
            except KeyError:
                continue
            _scheduler_kill_user(name)
            if (
                subprocess.run(
                    ["pgrep", "-u", str(uid)], capture_output=True
                ).returncode
                == 0
            ):
                failed = True
                continue  # never release a UID while its processes remain
            result = subprocess.run(
                ["userdel", name], capture_output=True, env=child_env()
            )
            if result.returncode:
                failed = True
        if failed:
            raise InfraError(
                "isolated lane processes/users could not be cleaned up; refusing judge access"
            )
        return False


def _scheduler_kill_user(name):
    """Caller may pass ONLY a dedicated identity this scheduler created, not an arbitrary existing game user."""
    for _ in range(5):
        if subprocess.run(["pgrep", "-u", name], capture_output=True).returncode != 0:
            return
        subprocess.run(["pkill", "-STOP", "-u", name], capture_output=True)
        subprocess.run(["pkill", "-9", "-u", name], capture_output=True)
        time.sleep(0.1)


def _scheduler_copy_project(uproject, lane_root, username, warm_ddc=None):
    """Full copies, never hard links. All writable cache/home/temp/project paths are lane-private."""
    project = os.path.join(lane_root, PROJECT_NAME)
    os.makedirs(lane_root, mode=0o700, exist_ok=False)
    shutil.copytree(os.path.dirname(uproject), project, symlinks=True)
    # Never follow an agent-supplied cache symlink into a shared writable location.
    for relative in ("Saved", "DerivedDataCache"):
        path = os.path.join(project, relative)
        if os.path.islink(path):
            raise InfraError("lane project writable root is a symlink")
    for relative in ("home", "tmp"):
        os.makedirs(os.path.join(lane_root, relative), mode=0o700)
    if warm_ddc and os.path.isdir(warm_ddc):
        if os.path.islink(warm_ddc):
            raise InfraError("warm DDC root is a symlink")
        for cache_root, cache_dirs, cache_files in os.walk(warm_ddc):
            if any(
                os.path.islink(os.path.join(cache_root, name))
                for name in cache_dirs + cache_files
            ):
                raise InfraError("warm DDC contains symlink; refusing privileged copy")
        shutil.copytree(warm_ddc, os.path.join(lane_root, "ddc"), symlinks=True)
    else:
        os.makedirs(os.path.join(lane_root, "ddc"), mode=0o700)
    subprocess.run(
        ["chown", "-R", "-h", username + ":" + username, lane_root],
        capture_output=True,
        check=True,
        env=child_env(),
    )
    return os.path.join(project, os.path.basename(uproject))


def _scheduler_lane_copy(spec):
    """Absent is the exact serial path; the only accepted opt-in is parallel."""
    if spec is None or "lane_copy" not in spec:
        return False
    if type(spec["lane_copy"]) is not str or spec["lane_copy"] != "parallel":
        raise InfraError('execution.lane_copy must be the literal string "parallel"')
    return True


def _scheduler_copy_lanes(uproject, root, identities, warm_ddc):
    """Terminable private copy processes; no lane runs until all copies succeed."""
    import ctypes
    from multiprocessing import Pipe
    from multiprocessing.connection import wait

    # Adopt/reap killed chown descendants instead of leaving them to PID 1.
    libc = ctypes.CDLL(None, use_errno=True)
    previous_subreaper = ctypes.c_int()
    if libc.prctl(37, ctypes.byref(previous_subreaper), 0, 0, 0):
        raise InfraError("could not read lane copy descendant cleanup state")
    children = []
    readers = {}
    projects = [None] * len(identities)
    failures = {}
    try:
        if libc.prctl(36, 1, 0, 0, 0):
            raise InfraError("could not establish lane copy descendant cleanup")
        for i, identity in enumerate(identities):
            # An alarm cannot strand a fork between creation and registration.
            previous_mask = _sched_signal.pthread_sigmask(
                _sched_signal.SIG_BLOCK, {_sched_signal.SIGALRM}
            )
            receiver = sender = None
            try:
                receiver, sender = Pipe(duplex=False)
                pid = os.fork()
                if pid == 0:
                    try:
                        receiver.close()
                        for reader in readers:
                            reader.close()
                        os.setpgid(0, 0)
                        _sched_signal.setitimer(_sched_signal.ITIMER_REAL, 0)
                        _sched_signal.signal(
                            _sched_signal.SIGALRM, _sched_signal.SIG_DFL
                        )
                        _sched_signal.pthread_sigmask(
                            _sched_signal.SIG_SETMASK, previous_mask
                        )
                        try:
                            project = _scheduler_copy_project(
                                uproject,
                                os.path.join(root, f"lane{i}"),
                                identity[0],
                                warm_ddc,
                            )
                        except InfraError as error:
                            sender.send(("infra", str(error)))
                        except BaseException as error:
                            # Builtin OS/shutil/subprocess exceptions retain their
                            # class, args, filenames, errno, output and stderr.
                            sender.send(("error", error))
                        else:
                            sender.send(("ok", project))
                    finally:
                        os._exit(0)
                children.append(pid)
                readers[receiver] = i
                sender.close()
                sender = None
                # Either parent or child may win this race; both set the same PGID.
                os.setpgid(pid, pid)
            finally:
                if sender is not None:
                    sender.close()
                if receiver is not None and receiver not in readers:
                    receiver.close()
                _sched_signal.pthread_sigmask(_sched_signal.SIG_SETMASK, previous_mask)
        while readers:
            for reader in sorted(wait(readers), key=lambda item: readers[item]):
                if reader not in readers:
                    continue  # a lower failure cancelled it
                index = readers.pop(reader)
                try:
                    kind, value = reader.recv()
                except EOFError:
                    kind, value = "infra", "lane copy child exited without a result"
                finally:
                    reader.close()
                if kind == "ok":
                    projects[index] = value
                else:
                    failures[index] = InfraError(value) if kind == "infra" else value
                    # Serial execution would never reach higher lanes after this
                    # failure. Stop them now, but let lower lanes resolve first.
                    for higher in range(index + 1, len(children)):
                        try:
                            os.killpg(children[higher], _sched_signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    for pending in list(readers):
                        if readers[pending] > index:
                            readers.pop(pending)
                            pending.close()
                if failures:
                    first = min(failures)
                    if not any(lane < first for lane in readers.values()):
                        raise failures[first]
        return projects
    finally:
        # Children remain unreaped until their PGIDs are killed: no PID reuse can
        # redirect this cleanup. chown inherits the child's dedicated process group.
        cleanup_mask = _sched_signal.pthread_sigmask(
            _sched_signal.SIG_BLOCK, {_sched_signal.SIGALRM}
        )
        try:
            for pid in children:
                try:
                    os.killpg(pid, _sched_signal.SIGKILL)
                except ProcessLookupError:
                    try:
                        os.kill(pid, _sched_signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            for pid in children:
                while True:
                    try:
                        os.waitpid(pid, 0)
                        break
                    except InterruptedError:
                        continue
                while True:
                    try:
                        os.waitpid(-pid, 0)
                    except InterruptedError:
                        continue
                    except ChildProcessError:
                        break
        finally:
            try:
                for reader in readers:
                    reader.close()
                if libc.prctl(36, previous_subreaper.value, 0, 0, 0):
                    raise InfraError("could not restore lane copy descendant cleanup")
            finally:
                _sched_signal.pthread_sigmask(_sched_signal.SIG_SETMASK, cleanup_mask)


def _scheduler_installed_cache_paks(spec, workers=2):
    if "installed_cache_paks" not in spec:
        return False
    value = spec["installed_cache_paks"]
    if type(value) is not bool:
        raise InfraError("execution.installed_cache_paks must be a boolean")
    if value and workers != 2:
        raise InfraError("installed_cache_paks requires execution.workers:2")
    return value


def run_parallel_sessions(cases, uproject, rng, breakdown, budget):
    """Shared warmup and gate run ONCE before this entry point. Gate result is supplied by the caller."""
    _configure_asset_policies(cases)
    execution = cases["execution"]
    _scheduler_lane_copy(execution)
    installed_cache_paks = _scheduler_installed_cache_paks(
        execution, execution.get("workers", 1)
    )
    if execution.get("workers") != 2:
        raise InfraError("parallel entry requires workers:2")
    if execution.get("binary_strategy") != "canonical":
        raise InfraError("parallel entry requires proven canonical binary strategy")
    prepared = _scheduler_prepare_sessions(cases, rng)
    units = _scheduler_units(prepared, execution)
    root = os.path.join(WORK + "_lanes_" + _sched_uuid.uuid4().hex[:8])
    control = os.path.join(OUTD, "scheduler-control-" + _sched_uuid.uuid4().hex[:8])
    os.makedirs(root, mode=0o711)
    os.makedirs(control, mode=0o700)
    baseline = os.path.join(control, "baseline-save")
    source_save = os.path.join(os.path.dirname(uproject), "Saved", "SaveGames")
    if os.path.islink(source_save) or os.path.islink(os.path.dirname(source_save)):
        raise InfraError("gate save fixture is a symlink")
    if os.path.isdir(source_save):
        # Root checkpoint helper rejects nested symlinks and hashes copied regular bytes.
        manifest = _checkpoint_saves(uproject, baseline)
    else:
        os.makedirs(baseline, mode=0o700)
        manifest = {}
    if subprocess.run(["pgrep", "-u", GAME_USER], capture_output=True).returncode == 0:
        raise InfraError("base game user still active before isolated lane setup")
    binary_roots = _scheduler_canonical_binaries(uproject)
    sessions = {}
    started = time.monotonic()
    all_metadata = []
    try:
        with _SchedulerIdentities(root, 2) as identities:
            if _scheduler_lane_copy(execution):
                projects = _scheduler_copy_lanes(
                    uproject, root, identities, execution.get("_warm_ddc")
                )
            else:
                projects = [
                    _scheduler_copy_project(
                        uproject,
                        os.path.join(root, f"lane{i}"),
                        identity[0],
                        execution.get("_warm_ddc"),
                    )
                    for i, identity in enumerate(identities)
                ]
            for project in projects:
                _scheduler_link_binaries(uproject, project, binary_roots)
            for session in prepared:
                out = os.path.join(REPORT, "sessions", session["id"])
                mode = 0o711 if session.get("segments") else 0o700
                os.makedirs(out, mode=mode, exist_ok=True)
                os.chmod(out, mode)

            def launch(lane, index, unit):
                username, uid, home = identities[lane]
                job_path = os.path.join(control, f"job-{index}.json")
                result_path = os.path.join(control, f"result-{index}.json")
                job = {
                    "username": username,
                    "uid": uid,
                    "uproject": projects[lane],
                    "lane_root": os.path.dirname(os.path.dirname(projects[lane])),
                    "baseline": baseline,
                    "baseline_manifest": manifest,
                    "sessions": unit,
                    "result": result_path,
                    "play_deadline": budget.stage_deadline("play"),
                    "report": REPORT,
                    "outd": OUTD,
                    "task": TASK,
                    "submission": SUB,
                }
                if _STRICT_BUDGET_POLICY:
                    job["budget_exhaustion_policy"] = "infra"
                    if "build_allowance_s" in execution:
                        job["build_allowance_s"] = execution["build_allowance_s"]
                if installed_cache_paks:
                    job["installed_cache_paks"] = True
                if _RETRY_RESTORES_SAVES:
                    job["retry_restores_saves"] = True
                _atomic_json(job_path, job)
                env = child_env()
                env["VERIFIER_SCHEDULER_JOB"] = job_path
                command = [sys.executable, os.path.abspath(__file__)]
                error = None
                try:
                    remaining = budget.remaining("play")
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, 0)
                    result = subprocess.run(
                        command, capture_output=True, timeout=remaining, env=env
                    )
                    if result.returncode:
                        error = "worker exited " + str(result.returncode)
                except subprocess.TimeoutExpired:
                    error = "global play wall budget exhausted"
                finally:
                    _scheduler_kill_user(username)
                try:
                    with open(result_path) as f:
                        result = json.load(f)
                except (OSError, ValueError):
                    result = {"sessions": {}}
                if error:
                    result["worker_error"] = error
                result["lane"] = lane
                return result

            completed, skipped = _scheduler_dispatch(
                units, 2, budget.stage_deadline("play"), launch
            )
            for index, unit in enumerate(units):
                metadata = completed.get(
                    index,
                    {
                        "sessions": {},
                        "worker_error": "global play wall budget prevented launch",
                    },
                )
                if metadata.get("infra_error"):
                    raise InfraError(metadata["infra_error"])
                all_metadata.append(
                    {
                        "unit": index,
                        "lane": metadata.get("lane"),
                        "sessions": [s["id"] for s in unit],
                        "error": metadata.get("worker_error"),
                    }
                )
                for session in unit:
                    sid = session["id"]
                    out = os.path.join(REPORT, "sessions", sid)
                    record = metadata.get("sessions", {}).get(sid)
                    if record:
                        if not record.get("complete", True):
                            candidates = ["grader_summary.json"] + (
                                ["summary.json"] if session.get("segments") else []
                            )
                            for filename in candidates:
                                path = os.path.join(out, filename)
                                try:
                                    info = os.lstat(path)
                                    if (
                                        not _sched_stat.S_ISREG(info.st_mode)
                                        or info.st_uid != 0
                                    ):
                                        continue
                                    with open(path) as f:
                                        recovered = json.load(f)
                                    if (
                                        session.get("segments")
                                        and filename == "summary.json"
                                        and "segments" not in recovered
                                    ):
                                        continue
                                    record["summary"] = dict(
                                        recovered,
                                        execution_unavailable=True,
                                        failure_attribution={
                                            "kind": "bot_failed",
                                            "reason": "global play budget interrupted session; retained root-derived prefix",
                                        },
                                    )
                                    break
                                except (OSError, ValueError):
                                    pass
                        lock_evidence(out)
                        rows = []
                        path = os.path.join(out, "observe.jsonl")
                        if os.path.isfile(path):
                            with open(path, errors="replace") as f:
                                for line in f:
                                    try:
                                        rows.append(json.loads(line))
                                    except ValueError:
                                        pass
                        sessions[sid] = (
                            rows,
                            record["summary"],
                            out,
                            session.get("_scheduler_variant", {}),
                        )
                    else:
                        sessions[sid] = _scheduler_unavailable(
                            session,
                            metadata.get(
                                "worker_error", "ordered predecessor unavailable"
                            ),
                            out,
                        )
    finally:
        # Keep root-side scheduler metadata/evidence; remove only project copies created by this scheduler.
        shutil.rmtree(root, ignore_errors=True)
    breakdown["execution"] = {
        "workers": 2,
        "wall_s": round(time.monotonic() - started, 3),
        "units": all_metadata,
        "play_deadline_monotonic_s": budget.stage_deadline("play"),
    }
    return sessions


def _scheduler_worker_main(job_path):
    """Root orchestration child only. Actual game code always runs under this worker's unique unprivileged UID."""
    global \
        GAME_USER, \
        REPORT, \
        OUTD, \
        TASK, \
        SUB, \
        LANE_ENGINE_ARGS, \
        _STRICT_BUDGET_POLICY, \
        _RETRY_RESTORES_SAVES
    with open(job_path) as f:
        job = json.load(f)
    _STRICT_BUDGET_POLICY = _strict_budget_policy(job)
    _RETRY_RESTORES_SAVES = _retry_restores_saves(job)
    GAME_USER = job["username"]
    if _sched_pwd.getpwnam(GAME_USER).pw_uid != job["uid"]:
        raise InfraError("lane identity changed")
    REPORT, OUTD, TASK, SUB = job["report"], job["outd"], job["task"], job["submission"]
    LANE_ENGINE_ARGS = [
        "-DDC=(ProjectPak,EnginePak,Local)",
        "-LocalDataCachePath=" + os.path.join(job["lane_root"], "ddc"),
    ]
    if _scheduler_installed_cache_paks(job):
        LANE_ENGINE_ARGS[0] = (
            "-DDC=(ProjectPak,InstalledProjectPak,EnginePak,InstalledEnginePak,Local)"
        )
    # These values reach child_env unchanged; no credentials are introduced.
    os.environ.update(
        {
            "UE-LocalDataCachePath": os.path.join(job["lane_root"], "ddc"),
            "UE-SharedDataCachePath": "None",
            "UE_SharedDataCachePath": "None",
            "UE-ZenDataPath": os.path.join(job["lane_root"], "ddc", "Zen"),
            "XDG_CACHE_HOME": os.path.join(job["lane_root"], "home", ".cache"),
            "TMPDIR": os.path.join(job["lane_root"], "tmp"),
        }
    )
    output = {"sessions": {}}
    try:
        _restore_saves(job["uproject"], job["baseline"], job["baseline_manifest"])
        for session in job["sessions"]:
            left = job["play_deadline"] - time.monotonic()
            if left <= 125:
                break
            sess = dict(session)
            out = os.path.join(REPORT, "sessions", sess["id"])
            # One ordinary session can retry once after crash. Its outer worker deadline still enforces total wall time.
            sess["_requested_max_seconds"] = sess.get("max_seconds", 900)
            sess["_budget_cap_applied"] = not sess.get("segments") and sess[
                "_requested_max_seconds"
            ] > int(left - 120)
            sess["max_seconds"] = max(
                1, int(min(sess.get("max_seconds", 900), left - 120))
            )
            if sess.get("fresh_save"):
                _clear(
                    os.path.join(os.path.dirname(job["uproject"]), "Saved", "SaveGames")
                )
            output["sessions"][sess["id"]] = {
                "summary": {
                    "execution_unavailable": True,
                    "failure_attribution": {
                        "kind": "bot_failed",
                        "reason": "global play budget interrupted launched session",
                    },
                },
                "complete": False,
            }
            _atomic_json(job["result"], output)
            if sess.get("segments"):
                # The absolute worker deadline bounds the whole segment chain, including retry overhead.
                rows, summ = run_segment_session(job["uproject"], sess, out)
            else:
                rows, summ = playtest(
                    job["uproject"], sess, out, sess.get("nullrhi", False)
                )
            _apply_asset_capture_policy(sess, rows, summ, out)
            if _asset_observer_unavailable(summ):
                raise InfraError(
                    "observer asset readiness budget exhausted in isolated lane"
                )
            if sess.get("completion_audit"):
                summ["completion_audit"] = audit_milestones(
                    sess["completion_audit"], rows, summ, out
                )
                summ["failure_attribution"] = summ["completion_audit"][
                    "failure_attribution"
                ]
            output["sessions"][sess["id"]] = {"summary": summ, "complete": True}
            _atomic_json(job["result"], output)
    except Exception as e:
        output["worker_error"] = repr(e)
        if isinstance(e, InfraError):
            output["infra_error"] = str(e)
        _atomic_json(job["result"], output)
        raise
    finally:
        kill_ue()


def _scheduler_canonical_binaries(uproject):
    """Freeze only this verifier's built scratch binaries/ancestors, then share their canonical loader identity."""
    project = os.path.abspath(os.path.dirname(uproject))
    work = os.path.abspath(WORK)
    if os.path.commonpath([project, work]) != work:
        raise InfraError("canonical binaries must belong to assembled verifier scratch")
    if os.path.realpath(project) != project or os.path.realpath(work) != work:
        raise InfraError("canonical scratch path contains symlink ancestor")
    roots = []
    for current, dirs, files in os.walk(project, followlinks=False):
        dirs[:] = [
            name
            for name in dirs
            if name not in ("Content", "Saved", "Intermediate", "DerivedDataCache")
        ]
        if "Binaries" in dirs:
            path = os.path.join(current, "Binaries")
            if os.path.islink(path):
                raise InfraError("canonical binary directory is a symlink")
            roots.append(path)
            dirs.remove("Binaries")
    for binary in roots:
        ancestor = binary
        while True:
            if os.path.islink(ancestor):
                raise InfraError("canonical binary ancestor is a symlink")
            os.chown(ancestor, 0, 0)
            os.chmod(ancestor, 0o755)
            if ancestor == work:
                break
            ancestor = os.path.dirname(ancestor)
        for current, dirs, files in os.walk(binary, followlinks=False):
            for name in dirs + files:
                path = os.path.join(current, name)
                info = os.lstat(path)
                if _sched_stat.S_ISLNK(info.st_mode):
                    raise InfraError(
                        "canonical binary symlink needs separate runtime proof"
                    )
                os.chown(path, 0, 0)
                os.chmod(
                    path,
                    0o755
                    if _sched_stat.S_ISDIR(info.st_mode)
                    else ((info.st_mode & 0o777) | 0o444) & ~0o022,
                )
    return roots


def _scheduler_link_binaries(uproject, cloned_project, binary_roots):
    project = os.path.dirname(uproject)
    for canonical in binary_roots:
        target = os.path.join(
            os.path.dirname(cloned_project), os.path.relpath(canonical, project)
        )
        _clear(target)
        os.symlink(canonical, target, target_is_directory=True)


def _budget_partial_session(session, out, reason, exception=None):
    rows = getattr(exception, "rows", None)
    summ = getattr(exception, "summary", None)
    if rows is None:
        rows = []
        path = os.path.join(out, "observe.jsonl")
        if os.path.isfile(path) and not os.path.islink(path):
            with open(path, errors="replace") as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
    if summ is None:
        for filename in (["summary.json"] if session.get("segments") else []) + [
            "grader_summary.json"
        ]:
            path = os.path.join(out, filename)
            try:
                info = os.lstat(path)
                if not _sched_stat.S_ISREG(info.st_mode) or info.st_uid != 0:
                    continue
                with open(path) as f:
                    summ = json.load(f)
                break
            except (OSError, ValueError):
                pass
    if summ is not None:
        _apply_asset_capture_policy(session, rows, summ, out)
    if summ and _asset_observer_unavailable(summ):
        raise InfraError(
            "observer asset readiness budget exhausted; evidence unavailable"
        )
    summ = dict(
        summ or {},
        execution_unavailable=True,
        budget_timeout=True,
        failure_attribution={"kind": "bot_failed", "reason": reason},
    )
    lock_evidence(out)
    return rows, summ, out, session.get("_scheduler_variant", {})


def run_budgeted_sessions(cases, uproject, rng, breakdown, budget):
    """Explicit execution opt-in; legacy no-execution run_sessions remains untouched."""
    _configure_asset_policies(cases)
    global LANE_ENGINE_ARGS
    execution = cases["execution"]
    workers = execution.get("workers", 1)
    _scheduler_lane_copy(execution)
    installed_cache_paks = _scheduler_installed_cache_paks(execution, workers)
    if workers not in (1, 2):
        raise InfraError("execution.workers must be1 or2")
    if workers == 2 and execution.get("binary_strategy") != "canonical":
        raise InfraError(
            "workers2 requires explicit binary_strategy:canonical; fullcopy native relocation unproven"
        )
    prepared = _scheduler_prepare_sessions(cases, rng)
    cases = dict(cases, sessions=prepared, _scheduler_prepared=True)
    sessions = {}
    previous_args = LANE_ENGINE_ARGS
    warm_ddc = None
    try:
        if workers == 2:
            warm_ddc = WORK + "_warm_ddc_" + _sched_uuid.uuid4().hex[:8]
            os.makedirs(warm_ddc, mode=0o700)
            if os.geteuid() == 0:
                subprocess.run(
                    ["chown", GAME_USER + ":" + GAME_USER, warm_ddc],
                    check=True,
                    capture_output=True,
                )
            LANE_ENGINE_ARGS = (
                "-DDC=(ProjectPak,EnginePak,Local)",
                "-LocalDataCachePath=" + warm_ddc,
            )
            if installed_cache_paks:
                LANE_ENGINE_ARGS = (
                    "-DDC=(ProjectPak,InstalledProjectPak,EnginePak,InstalledEnginePak,Local)",
                    LANE_ENGINE_ARGS[1],
                )
            execution["_warm_ddc"] = warm_ddc
        try:
            budget.call(
                "warmup", warmup, cases, uproject, breakdown, cap_s=WARMUP_TOTAL_S + 10
            )
        except VerifierBudgetUnavailable as e:
            kill_ue()
            breakdown["warmup"] = dict(
                breakdown.get("warmup", {}), execution_unavailable=str(e)
            )
        finally:
            # Even an interrupted warmup cannot leave game-written state as the scored gate's initial fixture.
            _clear(os.path.join(os.path.dirname(uproject), "Saved", "SaveGames"))
        gate = dict(cases["gate"])
        out = os.path.join(REPORT, "gate")
        if budget.remaining("play") <= 125:
            sessions["gate"] = _scheduler_unavailable(
                gate, "global play budget prevented gate launch", out
            )
        else:
            limit = max(1, int(budget.remaining("play") - 120))
            gate["_requested_max_seconds"] = gate.get("max_seconds", 900)
            gate["_budget_cap_applied"] = gate["_requested_max_seconds"] > limit
            gate["max_seconds"] = min(gate.get("max_seconds", 900), limit)
            try:
                rows, summ = budget.call("play", playtest, uproject, gate, out, False)
                _apply_asset_capture_policy(gate, rows, summ, out)
                if _asset_observer_unavailable(summ):
                    raise InfraError("observer asset readiness exhausted during gate")
                sessions["gate"] = (rows, summ, out, {})
                if not summ.get("execution_unavailable") and (
                    not summ or not summ.get("frames_simulated")
                ):
                    budget.call("play", canary_check, gate)
            except VerifierBudgetUnavailable as e:
                kill_ue()
                sessions["gate"] = _budget_partial_session(gate, out, str(e), e)
        if sessions["gate"][1].get("execution_unavailable"):
            for sess in _scheduler_prepare_sessions(cases, rng):
                sessions[sess["id"]] = _scheduler_unavailable(
                    sess,
                    "gate unavailable under global wall budget",
                    os.path.join(REPORT, "sessions", sess["id"]),
                )
            return sessions
        if workers == 2:
            sessions.update(
                budget.call(
                    "play",
                    run_parallel_sessions,
                    cases,
                    uproject,
                    rng,
                    breakdown,
                    budget,
                )
            )
        else:
            for sess in _scheduler_prepare_sessions(cases, rng):
                out = os.path.join(REPORT, "sessions", sess["id"])
                if budget.remaining("play") <= 125:
                    sessions[sess["id"]] = _scheduler_unavailable(
                        sess, "global play budget prevented launch", out
                    )
                    continue
                if sess.get("fresh_save"):
                    _clear(
                        os.path.join(os.path.dirname(uproject), "Saved", "SaveGames")
                    )
                limit = max(1, int(budget.remaining("play") - 120))
                sess = dict(sess)
                sess["_requested_max_seconds"] = sess.get("max_seconds", 900)
                sess["_budget_cap_applied"] = (
                    not sess.get("segments") and sess["_requested_max_seconds"] > limit
                )
                sess["max_seconds"] = min(sess.get("max_seconds", 900), limit)
                try:
                    if sess.get("segments"):
                        rows, summ = budget.call(
                            "play", run_segment_session, uproject, sess, out
                        )
                    else:
                        rows, summ = budget.call(
                            "play",
                            playtest,
                            uproject,
                            sess,
                            out,
                            sess.get("nullrhi", False),
                        )
                    _apply_asset_capture_policy(sess, rows, summ, out)
                    if _asset_observer_unavailable(summ):
                        raise InfraError(
                            "observer asset readiness exhausted during " + sess["id"]
                        )
                    if sess.get("completion_audit"):
                        summ["completion_audit"] = audit_milestones(
                            sess["completion_audit"], rows, summ, out
                        )
                        summ["failure_attribution"] = summ["completion_audit"][
                            "failure_attribution"
                        ]
                    sessions[sess["id"]] = (
                        rows,
                        summ,
                        out,
                        sess.get("_scheduler_variant", {}),
                    )
                except VerifierBudgetUnavailable as e:
                    kill_ue()
                    sessions[sess["id"]] = _budget_partial_session(sess, out, str(e), e)
        return sessions
    except VerifierBudgetUnavailable as e:
        kill_ue()
        for sess in _scheduler_prepare_sessions(cases, rng):
            if sess["id"] not in sessions:
                sessions[sess["id"]] = _scheduler_unavailable(
                    sess, str(e), os.path.join(REPORT, "sessions", sess["id"])
                )
        if "gate" not in sessions:
            sessions["gate"] = _scheduler_unavailable(
                cases["gate"], str(e), os.path.join(REPORT, "gate")
            )
        return sessions
    finally:
        LANE_ENGINE_ARGS = previous_args
        if warm_ddc:
            shutil.rmtree(warm_ddc, ignore_errors=True)


# ---------------------------------------------------------------- main
def warmup(cases, uproject, breakdown):
    """Untimed warm-up: launch the built game once per distinct map the scored sessions use (default boot map first, then the
    gate's and the sessions' --map values), WARMUP_FRAMES simulated frames each, so first-run shader / DDC compilation happens
    here and not inside a scored session. Bounded by WARMUP_TOTAL_S; never scored; any failure is ignored; every `ue` process is
    killed after each launch, and save games it wrote are deleted."""
    maps = [None]
    for m in [cases["gate"].get("map")] + [x.get("map") for x in cases["sessions"]]:
        if m and m not in maps:
            maps.append(m)
    t0, done = time.time(), []
    for i, m in enumerate(maps):
        left = WARMUP_TOTAL_S - (time.time() - t0)
        if left < 30:
            break
        lim = int(min(WARMUP_LAUNCH_S, left - 10))
        c = {
            "id": f"warmup{i}",
            "map": m,
            "max_seconds": max(10, lim - 5),
            "trace": [{"frame": WARMUP_FRAMES, "quit": True}],
        }
        out = os.path.join(REPORT, "warmup", f"{i:02d}")
        t1 = time.time()
        try:
            os.makedirs(out, exist_ok=True)
            if os.geteuid() == 0:
                subprocess.run(
                    ["chown", "-R"]
                    + (["-h"] if LANE_ENGINE_ARGS else [])
                    + [
                        f"{GAME_USER}:{GAME_USER}",
                        out,
                        os.path.dirname(os.path.dirname(uproject)),
                    ],
                    capture_output=True,
                )
            json.dump(c["trace"], open(os.path.join(out, "trace.json"), "w"))
            cmd = [
                UE_PLAYTEST,
                "--project",
                uproject,
                "--trace",
                os.path.join(out, "trace.json"),
                "--out",
                out,
                "--max-seconds",
                str(c["max_seconds"]),
            ] + (["--map", m] if m else [])
            if LANE_ENGINE_ARGS:
                cmd += ["--extra=" + " ".join(LANE_ENGINE_ARGS)]
            subprocess.run(
                as_game_user(cmd), capture_output=True, timeout=lim, env=child_env()
            )
        except (
            Exception
        ) as e:  # includes TimeoutExpired: warm-up never affects the reward
            log("warm-up launch", i, "ended early:", type(e).__name__)
        finally:
            kill_ue()
        asset_warmup = None
        if _asset_not_ready_policy(cases.get("execution")) == "missing_capture":
            asset_rows = []
            path = os.path.join(out, "observe.jsonl")
            if os.path.isfile(path):
                with open(path, errors="replace") as stream:
                    for line in stream:
                        try:
                            asset_rows.append(json.loads(line))
                        except ValueError:
                            raise InfraError("invalid native warmup observation")
            path = os.path.join(out, "summary.json")
            if os.path.isfile(path):
                try:
                    with open(path) as stream:
                        asset_warmup = json.load(stream)
                except (OSError, ValueError) as e:
                    raise InfraError("invalid native warmup summary") from e
                if not isinstance(asset_warmup, dict):
                    raise InfraError("invalid native warmup summary")
            else:
                asset_warmup = {}
            _apply_asset_capture_policy(
                {"asset_not_ready_policy": "missing_capture"},
                asset_rows,
                asset_warmup,
                out,
            )
            _atomic_json(os.path.join(out, "grader_summary.json"), asset_warmup)
        done.append({"map": m or "(default)", "wall_s": round(time.time() - t1, 1)})
        if asset_warmup is not None:
            done[-1]["missing_captures"] = asset_warmup["missing_captures"]
    # the scored sessions start from the same game state as without a warm-up: drop any save game it wrote
    shutil.rmtree(
        os.path.join(os.path.dirname(uproject), "Saved", "SaveGames"),
        ignore_errors=True,
    )
    breakdown["warmup"] = {
        "launches": done,
        "wall_s": round(time.time() - t0, 1),
        "skipped_maps": len(maps) - len(done),
    }
    log("warm-up", breakdown["warmup"])


def run_sessions(cases, uproject, rng, breakdown):
    _configure_asset_policies(cases)
    sessions = {}
    gate = cases["gate"]
    try:
        warmup(cases, uproject, breakdown)
    except Exception as e:
        if _asset_not_ready_policy(
            cases.get("execution")
        ) == "missing_capture" and isinstance(e, InfraError):
            raise
        kill_ue()
        log("warm-up skipped:", repr(e))
    rows, summ = playtest(uproject, gate, os.path.join(REPORT, "gate"), nullrhi=False)
    _apply_asset_capture_policy(gate, rows, summ, os.path.join(REPORT, "gate"))
    if _asset_observer_unavailable(summ):
        raise InfraError(
            "observer asset readiness budget exhausted during gate; no game score"
        )
    sessions["gate"] = (rows, summ, os.path.join(REPORT, "gate"), {})
    log("session gate rows", len(rows), "frames", summ.get("frames_simulated"))
    if not summ or not summ.get("frames_simulated"):
        canary_check(gate)
    for sess in cases["sessions"]:
        variants = sess.get("variants") or [{}]
        var = rng.choice(variants)
        sj = json.dumps(sess)
        for k, v in var.items():
            sj = sj.replace("{{" + k + "}}", json.dumps(v).strip('"'))
        sess = json.loads(sj)
        out = os.path.join(REPORT, "sessions", sess["id"])
        if sess.get("demo"):
            sub = (
                SUB
                if os.path.isdir(os.path.join(SUB, "Content"))
                else os.path.join(SUB, PROJECT_NAME)
            )
            dp = os.path.join(sub, "Demos", sess["demo"] + ".json")
            steps = []
            try:
                steps = json.load(open(dp))
            except Exception:
                log("demo missing/invalid:", dp)
            if not isinstance(steps, list):
                steps = []
            ALLOWED = {
                "key",
                "event",
                "action",
                "value",
                "hold",
                "release",
                "click",
                "click_text",
                "look_at",
                "goto",
                "radius",
                "max_frames",
                "nav",
                "wait",
                "frame",
                "mark",
                "shot",
            }
            steps = [
                {k: v for k, v in st.items() if k in ALLOWED}
                for st in steps
                if isinstance(st, dict)
                and not ({"camera", "camera_release", "quit"} & set(st))
            ]
            steps = [st for st in steps if st]
            sess["trace"] = (
                [{"frame": 30, "mark": "demo_start"}]
                + steps
                + [{"wait": 60, "mark": "demo_end"}, {"wait": 30, "quit": True}]
            )
            sess["max_seconds"] = min(int(sess.get("max_seconds", 1800)), 3600)
        if sess.get(
            "fresh_save"
        ):  # session must not depend on save games written by earlier sessions
            shutil.rmtree(
                os.path.join(os.path.dirname(uproject), "Saved", "SaveGames"),
                ignore_errors=True,
            )
        if sess.get("segments"):
            rows, summ = run_segment_session(uproject, sess, out)
        else:
            rows, summ = playtest(
                uproject, sess, out, nullrhi=sess.get("nullrhi", False)
            )
        _apply_asset_capture_policy(sess, rows, summ, out)
        if _asset_observer_unavailable(summ):
            raise InfraError(
                f"observer asset readiness budget exhausted during {sess['id']}; no game score"
            )
        if sess.get("completion_audit"):
            summ["completion_audit"] = audit_milestones(
                sess["completion_audit"], rows, summ, out
            )
            summ["failure_attribution"] = summ["completion_audit"][
                "failure_attribution"
            ]
        sessions[sess["id"]] = (rows, summ, out, var)
        log(
            "session",
            sess["id"],
            "rows",
            len(rows),
            "frames",
            summ.get("frames_simulated"),
            "crashed" if summ.get("crashed") else "",
            "timed_out" if summ.get("timed_out") else "",
        )
    return sessions


def canary_check(gate):
    """The agent's game produced no simulated frame at all. Decide whether Unreal itself cannot start here (infrastructure) or the
    agent's project is broken: run the same gate trace on the pristine empty start project (no map override)."""
    log(
        "gate produced no frames: running the pristine start project as an infrastructure canary"
    )
    work = WORK + "_canary"
    up = assemble(None, work)
    if not build(up, "canary_build.log"):
        raise InfraError(
            "the pristine start project does not build (see report/canary_build.log)"
        )
    c = {"id": "canary", "trace": gate["trace"], "max_seconds": 600}
    rows, summ = _playtest_once(up, c, os.path.join(REPORT, "canary"), False)
    shutil.rmtree(work, ignore_errors=True)
    if not summ or not summ.get("frames_simulated"):
        raise InfraError(
            "Unreal cannot run the pristine start project either (see report/canary): not an agent defect"
        )
    log(
        "canary ran",
        summ.get("frames_simulated"),
        "frames: the agent's game failing to start is an AGENT DEFECT",
    )


def evaluate_cases(cases, sessions, built):
    """grader-fix: milestone audits are memoised for the duration of this call (_EvaluationAuditMemo); every case logs its
    start and end, and each session's total evaluation time is logged at the end."""
    global _EVAL_AUDIT_MEMO
    previous, memo = _EVAL_AUDIT_MEMO, _EvaluationAuditMemo()
    _EVAL_AUDIT_MEMO = memo
    timing, started = {}, time.monotonic()
    try:
        return _evaluate_cases(cases, sessions, built, timing)
    finally:
        _EVAL_AUDIT_MEMO = previous
        if timing:
            log(
                f"evaluate_cases: {sum(n for n, _ in timing.values())} cases in {time.monotonic() - started:.1f}s; milestone audits "
                f"{memo.stats['misses']} computed ({memo.stats['audit_s']:.1f}s), {memo.stats['hits']} reused, {memo.stats['uncacheable']} uncacheable; "
                f"{memo.stats['segments_validated']} segments validated ({memo.stats['validate_s']:.1f}s)"
            )
            for sid, (n, seconds) in sorted(
                timing.items(), key=lambda item: -item[1][1]
            ):
                log(f"evaluate session {sid}: {n} cases {seconds:.2f}s")


def _evaluate_cases(cases, sessions, built, timing):
    res = {}
    allc = [dict(cases["gate"], session="gate")] + cases["cases"]
    t_all = time.monotonic()
    for k, c in enumerate(allc, 1):
        if not built:
            res[c["id"]] = {
                "ran": False,
                "asserts": [
                    {
                        "a": a,
                        "ok": False,
                        "detail": "project failed to build (agent defect)",
                    }
                    for a in c["asserts"]
                ],
            }
            continue
        t_case = time.monotonic()
        log(
            f"evaluate case {k}/{len(allc)} {c['id']} (session {c['session']}) start at +{t_case - t_all:.1f}s"
        )
        rows, summ, out, var = sessions.get(c["session"], ([], {}, "", {}))
        ran = bool(summ) or bool(rows)
        seg = segment(rows, c.get("start"), c.get("end"))
        if any(_contains_input_dispatch(a) for a in c["asserts"]):
            seg = _input_dispatch_segment(rows, c.get("start"), c.get("end"))
        if seg:
            r = [
                {"a": a, "ok": ok, "detail": d}
                for a in c["asserts"]
                for ok, d in [check(a, seg, summ, out)]
            ]
            for x in r:
                if x["detail"] == NO_STABILITY_EVIDENCE:
                    x["missing"] = True  # penalties count only proven failures
        else:
            r = [
                {"a": a, "ok": False, "detail": "segment missing", "missing": True}
                for a in c["asserts"]
            ]
        res[c["id"]] = {
            "ran": ran,
            "session": c["session"],
            "variant": var,
            "asserts": r,
        }
        elapsed = time.monotonic() - t_case
        n, seconds = timing.get(c["session"], (0, 0.0))
        timing[c["session"]] = (n + 1, seconds + elapsed)
        log(f"evaluate case {k}/{len(allc)} {c['id']} end {elapsed:.2f}s")
    return res


def score_objective(cr, case_res, active_cases):
    ids = [x for x in cr["checks"] if x in active_cases]
    ev = []
    for cid in ids:
        for r in case_res[cid]["asserts"]:
            ev.append(
                {
                    "case": cid,
                    "check": r["a"].get("type"),
                    "args": {k: v for k, v in r["a"].items() if k != "type"},
                    "ok": r["ok"],
                    "detail": r["detail"],
                    "ran": case_res[cid]["ran"] and not r.get("missing"),
                }
            )
    out = {"evidence": ev, "checks_used": ids}
    if cr["weight"] < 0:
        considered = [e for e in ev if e["ran"]]
        failed = sum(1 for e in considered if not e["ok"])
        f = failed / len(considered) if considered else 0.0
        out["fraction_failed"] = round(f, 4)
        out["n"] = len(considered)
        out["value"] = (
            (1.0 if failed else 0.0) if cr["type"] == "binary" else nearest_level(f)
        )
        return out
    passed = sum(1 for e in ev if e["ok"])
    f = passed / len(ev) if ev else 0.0
    out["fraction_passed"] = round(f, 4)
    out["n"] = len(ev)
    v = (
        (1.0 if ev and passed == len(ev) else 0.0)
        if cr["type"] == "binary"
        else (floor_level(f) if LEVEL_RULE == "floor" else nearest_level(f))
    )
    unmet = [
        x
        for x in cr.get("requires", [])
        if x in case_res and not all(r["ok"] for r in case_res[x]["asserts"])
    ]
    if unmet:
        out["requires_unmet"] = unmet
        v = 0.0
    out["value"] = v
    return out


# Explicit budget policy state is verifier-only; never placed in native arguments.
_STRICT_BUDGET_POLICY = False


def _strict_budget_policy(execution):
    if execution is None or "budget_exhaustion_policy" not in execution:
        if execution is not None and "build_allowance_s" in execution:
            raise InfraError(
                "execution.build_allowance_s requires budget_exhaustion_policy infra"
            )
        return False
    value = execution["budget_exhaustion_policy"]
    if type(value) is not str or value != "infra":
        raise InfraError(
            'execution.budget_exhaustion_policy must be the literal string "infra"'
        )
    allowance = execution.get("build_allowance_s")
    if "build_allowance_s" in execution and (
        not _num(allowance) or not math.isfinite(allowance) or allowance <= 0
    ):
        raise InfraError(
            "execution.build_allowance_s must be a finite positive number with budget_exhaustion_policy infra"
        )
    return True


def _budget_build_loss(rule, out):
    """Persist before relaunch: a global worker kill must not erase earlier time loss."""
    if not _STRICT_BUDGET_POLICY:
        return
    directory = os.path.join(OUTD, "budget-policy-build-loss")
    os.makedirs(directory, mode=0o700, exist_ok=True)
    name = hashlib.sha256((rule + "\0" + out).encode()).hexdigest() + ".json"
    _atomic_json(os.path.join(directory, name), {"rule": rule, "session_out": out})


def _budget_build_loss_records(sessions, built, submitted_build=None):
    evidence = []
    if submitted_build:
        if submitted_build.get("interrupted"):
            evidence.append({"rule": "submitted_build_interrupted"})
        if submitted_build.get("canary_interrupted_after_submitted_failure"):
            evidence.append(
                {"rule": "canary_build_interrupted_after_submitted_failure"}
            )
        measured = submitted_build.get("elapsed_s")
        if (
            measured is not None
            and submitted_build.get("allowance_s") is not None
            and measured > submitted_build["allowance_s"]
        ):
            evidence.append({"rule": "submitted_build_over_allowance"})
    if built is False:
        evidence.append({"rule": "definite_submitted_compile_failure"})
    for sid, record in sessions.items():
        summary = record[1]
        if summary.get("retried_after_crash"):
            evidence.append({"rule": "crash_retry_relaunch", "session": sid})
        if (summary.get("timed_out") or summary.get("hard_timeout")) and not (
            summary.get("execution_unavailable")
            or summary.get("budget_timeout")
            or summary.get("budget_cap")
        ):
            evidence.append({"rule": "own_session_limit", "session": sid})
    directory = os.path.join(OUTD, "budget-policy-build-loss")
    if os.path.isdir(directory):
        for name in sorted(os.listdir(directory)):
            path = os.path.join(directory, name)
            info = os.lstat(path)
            if not _sched_stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise InfraError("unsafe verifier budget policy receipt")
            with open(path) as handle:
                evidence.append(json.load(handle))
    return evidence


def _enforce_strict_budget_policy(
    budget,
    built,
    build_unavailable,
    budget_events,
    sessions,
    results,
    policy,
    judge_state,
    warmup_unavailable,
    submitted_build=None,
):
    unavailable = [
        sid
        for sid, r in sessions.items()
        if r[1].get("execution_unavailable") or r[1].get("budget_timeout")
    ]
    # Applied caps are diagnostic only; only an actual global stop is an event.
    capped = [sid for sid, r in sessions.items() if r[1].get("budget_cap")]
    judged = [
        r["id"] for r in results if r.get("judge", {}).get("execution_unavailable")
    ]
    expired = budget.remaining("cleanup") <= 0
    judge_expired = bool(
        judge_state and judge_state["started"] and budget.remaining("judge") <= 0
    )
    loss = _budget_build_loss_records(sessions, built, submitted_build)
    event = bool(
        built is None
        or build_unavailable
        or budget_events
        or unavailable
        or judged
        or expired
        or judge_expired
        or warmup_unavailable
    )
    if not event and not loss:
        return
    infra = not loss
    _atomic_json(
        os.path.join(OUTD, "budget-infrastructure.json"),
        {
            "status": "infrastructure_error" if infra else "budget_scoring_preserved",
            "scored": not infra,
            "reason": "verifier global budget/evidence unavailable",
            **(policy or {}),
            "budget_exhaustion_policy": "infra",
            "decision_rule": "build_caused_time_loss"
            if loss
            else "explicit_global_budget_infra",
            "build_caused_time_loss": loss,
            "judge_state": judge_state,
            "submitted_build": submitted_build,
            "submitted_build_seconds": submitted_build.get("elapsed_s")
            if submitted_build
            else None,
            "build_allowance_s": submitted_build.get("allowance_s")
            if submitted_build
            else None,
            "budget_event_observed": event,
            "judge_deadline_expired": judge_expired,
            "warmup_unavailable": warmup_unavailable,
            "build_unavailable": build_unavailable,
            "unavailable_events": list(budget_events),
            "sessions_unavailable": unavailable,
            "sessions_capped": capped,
            "sessions_not_scored": unavailable if infra else [],
            "judged_unavailable": judged,
            "judged_not_scored": judged if infra else [],
            "global_deadline_expired": expired,
        },
    )
    if infra:
        raise InfraError(
            "verifier budget/evidence unavailable; no reward (see budget-infrastructure.json)"
        )


def _budget_policy_enabled(execution):
    enabled = (execution or {}).get("budget_exhaustion_is_infra", False)
    if type(enabled) is not bool:
        raise InfraError("execution.budget_exhaustion_is_infra must be a boolean")
    return enabled


def _budget_policy_floor(cases, execution):
    """Worst allowed build/canary, warmup, gate, and dependency-aware worker plan.

    Ordinary launches include the existing crash retry and 120-second harness grace;
    segment retries already share each segment's declared wall budget. The worker
    bound is the list-scheduling bound, not an optimistic division of serial groups.
    """

    def seconds(value, label):
        if not _num(value) or not math.isfinite(value) or value <= 0:
            raise InfraError(
                "budget_exhaustion_is_infra requires finite positive " + label
            )
        return float(value)

    def cost(session, gate=False):
        choices = []
        for variant in [{}] if gate else session.get("variants") or [{}]:
            encoded = json.dumps(session)
            for key, value in variant.items():
                encoded = encoded.replace(
                    "{{" + key + "}}", json.dumps(value).strip('"')
                )
            chosen = json.loads(encoded)
            if chosen.get("segments") and not gate:
                amount = sum(
                    seconds(part.get("wall_budget_s", 900), "segment wall_budget_s")
                    for part in chosen["segments"]
                )
            else:
                limit = seconds(
                    chosen.get(
                        "max_seconds", 1800 if chosen.get("demo") and not gate else 900
                    ),
                    "session max_seconds",
                )
                if chosen.get("demo") and not gate:
                    limit = min(limit, 3600)
                amount = 2 * (limit + 120)  # playtest() retries a crashed launch once.
            choices.append(amount)
        return max(choices)

    workers = execution.get("workers", 1)
    if workers not in (1, 2):
        raise InfraError("execution.workers must be 1 or 2")
    units = (
        _scheduler_units(cases["sessions"], execution)
        if workers == 2
        else [cases["sessions"]]
    )
    loads = [sum(cost(session) for session in unit) for unit in units]
    total = sum(loads)
    parallel = min(total, total / workers + (1 - 1 / workers) * max(loads, default=0))
    # Either build may consume its full native 5400-second timeout. Keep the outer
    # alarm 120 seconds later so a hung submitted compile becomes a definite failure.
    build_allowance = 2 * (5400 + 120)
    # A gate with no frames invokes canary_check: its build is included above;
    # its pristine single launch has a fixed 600-second limit plus 120-second grace.
    required = (
        build_allowance
        + WARMUP_TOTAL_S
        + 10
        + cost(cases["gate"], gate=True)
        + 600
        + 120
        + parallel
        + seconds(execution.get("cleanup_reserve_s", 120), "cleanup_reserve_s")
    )
    judge = execution.get("judge_reserve_s", 900)
    if not _num(judge) or not math.isfinite(judge) or judge < 0:
        raise InfraError(
            "budget_exhaustion_is_infra requires finite nonnegative judge_reserve_s"
        )
    return required + judge


def _validate_budget_policy(cases, execution, budget):
    strict = _strict_budget_policy(execution)
    if not _budget_policy_enabled(execution) and not strict:
        return
    if budget is None:
        raise InfraError(
            "budget infrastructure policy requires an execution wall budget"
            if strict
            else "budget_exhaustion_is_infra requires an execution wall budget"
        )
    required = _budget_policy_floor(cases, execution)
    wall = execution.get("wall_budget_s", 10800)
    if not _num(wall) or not math.isfinite(wall) or wall <= 0:
        raise InfraError(
            "budget_exhaustion_is_infra requires finite positive wall_budget_s"
        )
    return {
        "session_budget_infra": wall >= required,
        "required_floor_s": required,
        "configured_wall_budget_s": wall,
    }


def _enforce_budget_exhaustion_infra(
    execution,
    budget,
    built,
    build_unavailable,
    budget_events,
    sessions,
    results=(),
    policy=None,
    judge_state=None,
    warmup_unavailable=None,
    submitted_build=None,
):
    """Session fairness floor; judge-only infra when its full reserve survived setup."""
    if _strict_budget_policy(execution):
        if budget is None:
            raise InfraError(
                "budget infrastructure policy requires an execution wall budget"
            )
        return _enforce_strict_budget_policy(
            budget,
            built,
            build_unavailable,
            budget_events,
            sessions,
            results,
            policy,
            judge_state,
            warmup_unavailable,
            submitted_build,
        )
    if not _budget_policy_enabled(execution):
        return
    if budget is None:
        raise InfraError("budget_exhaustion_is_infra requires an execution wall budget")
    # Standalone guard callers may already have validated a full-budget plan.
    policy = policy if policy is not None else {"session_budget_infra": True}
    unavailable = [
        sid
        for sid, record in sessions.items()
        if record[1].get("execution_unavailable") or record[1].get("budget_timeout")
    ]
    judged = [
        r["id"] for r in results if r.get("judge", {}).get("execution_unavailable")
    ]
    expired = budget.remaining("cleanup") <= 0
    judge_event = bool(
        judge_state
        and judge_state["started"]
        and (judge_state["budget_event"] or expired)
    )
    judge_infra = judge_event and (
        policy["session_budget_infra"] or judge_state["reserve_preserved"]
    )
    event = (
        built is None
        or build_unavailable
        or budget_events
        or unavailable
        or judged
        or expired
        or warmup_unavailable
    )
    if event:
        infra = bool(policy["session_budget_infra"] or judge_infra)
        _atomic_json(
            os.path.join(OUTD, "budget-infrastructure.json"),
            {
                "status": "infrastructure_error"
                if infra
                else "budget_scoring_preserved",
                "scored": not infra,
                "reason": "verifier global budget/evidence unavailable",
                **policy,
                "judge_budget_infra": bool(judge_infra),
                "judge_state": judge_state,
                "warmup_unavailable": warmup_unavailable,
                "build_unavailable": build_unavailable,
                "unavailable_events": list(budget_events),
                "sessions_not_scored": unavailable if infra else [],
                "sessions_unavailable": unavailable,
                "judged_not_scored": judged if infra else [],
                "judged_unavailable": judged,
                "global_deadline_expired": expired,
            },
        )
        if infra:
            raise InfraError(
                "verifier budget/evidence unavailable; no reward (see budget-infrastructure.json)"
            )


# Opt-in (cases.json "no_game_gate"): a build that shows no game at all scores exactly 0. Absent key -> no effect.
_NO_GAME_GATE_KEYS = {"contract_keys", "blank_sd_max", "note"}


def no_game_gate_spec(spec):
    """Validate the opt-in spec up front (an invalid spec is an infrastructure error, never a score)."""
    if spec is None:
        return None
    if not isinstance(spec, dict) or set(spec) - _NO_GAME_GATE_KEYS:
        raise InfraError("no_game_gate: unknown keys")
    keys = spec.get("contract_keys")
    if (
        not isinstance(keys, list)
        or not keys
        or not all(isinstance(k, str) and k for k in keys)
    ):
        raise InfraError(
            "no_game_gate.contract_keys must be a non-empty list of key names"
        )
    sd = spec.get("blank_sd_max", 0.012)
    if not _num(sd) or not 0 <= sd < 0.5:
        raise InfraError("no_game_gate.blank_sd_max must be a number in [0, 0.5)")
    return spec


def no_game_gate(spec, sessions, built):
    """Fires only when the built game left no sign of a game in ANY played session: no value for any of the contract's reported
    keys, no visible UMG text, no actor carrying any tag, and every screenshot blank (grey standard deviation <= blank_sd_max,
    the judge's own blank threshold). Criteria earned by booting an empty level (map name, a default pawn, "nothing spawned
    early") then do not count: the reward is 0. Any one sign of a game, or a session without evidence because the verifier
    ran out of budget, leaves the score untouched. Cheap signals are read first; screenshots are opened only if all are absent."""
    if spec is None:
        return None
    rec = {"fired": False, "sessions": len(sessions), "signals": {}}
    if built is not True:
        rec["skipped"] = "build not ok"
        return rec
    if not sessions:
        rec["skipped"] = "no session ran"
        return rec
    keys = set(spec["contract_keys"])
    unavailable = sorted(
        sid for sid, s in sessions.items() if s[1].get("execution_unavailable")
    )
    if unavailable:
        rec["skipped"] = "sessions without evidence: " + ", ".join(unavailable)
        return rec
    reported, texts, tagged = set(), 0, set()
    for sid, (rows, summ, d, _v) in sessions.items():
        for r in rows:
            t = r.get("t")
            if t == "report" and r.get("key") in keys:
                reported.add(r["key"])
            elif t == "obs":
                rep = r.get("reported")
                if isinstance(rep, dict):
                    reported |= keys & set(rep)
                if r.get("screen_text"):
                    texts += 1
                c = r.get("census")
                if isinstance(c, dict):
                    for field in ("by_tag", "by_tag_live", "tags_all"):
                        tagged |= {
                            k
                            for k, n in (c.get(field) or {}).items()
                            if _num(n) and n > 0
                        }
            elif t == "engine_event" and r.get("tags"):
                tagged |= set(map(str, r["tags"]))
    rec["signals"] = {
        "reported_contract_keys": sorted(reported),
        "screen_text_rows": texts,
        "tags_seen": sorted(tagged)[:20],
    }
    if reported or texts or tagged:
        return rec
    sd_max = spec.get("blank_sd_max", 0.012)
    shots = nonblank = 0
    for sid, (rows, summ, d, _v) in sessions.items():
        for f in sorted(glob.glob(os.path.join(d, "shots", "*"))):
            if not _is_png(f):
                continue
            shots += 1
            st = _image_stats(f)
            if st and st[1] > sd_max:
                nonblank += 1
                break
        if nonblank:
            break
    rec["signals"].update(shots_read=shots, nonblank_shots=nonblank)
    if nonblank:
        return rec
    rec["fired"] = True
    rec["reason"] = (
        "no contract key reported, no on-screen text, no tagged actor and no non-blank screenshot in any of "
        f"{len(sessions)} sessions: the build shows no game, reward 0"
    )
    log("NO GAME:", rec["reason"])
    return rec


def main():
    global _STRICT_BUDGET_POLICY, _RETRY_RESTORES_SAVES
    os.makedirs(REPORT, exist_ok=True)
    t0 = time.time()
    monotonic_start = time.monotonic()
    step = int(os.environ.get("TASK_STEP", sys.argv[1] if len(sys.argv) > 1 else "99"))
    cases = json.load(open(os.path.join(TASK, "cases.json")))
    parallel_criteria = 1
    judge_image = (None, None)
    if "judge" in cases:
        import judge as J

        try:
            parallel_criteria = J.parallel_criteria(cases["judge"])
            judge_image = J.image_settings(cases["judge"])
        except ValueError as e:
            raise InfraError(str(e))
    _configure_asset_policies(cases)
    no_game_spec = no_game_gate_spec(
        cases.get("no_game_gate")
    )  # opt-in; None when not configured
    execution = cases.get("execution") or None
    _scheduler_lane_copy(execution)
    _budget_policy_enabled(execution)
    _STRICT_BUDGET_POLICY = _strict_budget_policy(execution)
    _RETRY_RESTORES_SAVES = _retry_restores_saves(execution)
    budget = (
        VerifierWallBudget(
            execution.get("wall_budget_s", 10800),
            started=monotonic_start,
            judge_reserve_s=execution.get("judge_reserve_s", 900),
            cleanup_reserve_s=execution.get("cleanup_reserve_s", 120),
        )
        if execution
        else None
    )
    build_unavailable = None
    budget_events = []
    submitted_build = (
        {
            "elapsed_s": None,
            "allowance_s": execution.get("build_allowance_s"),
            "interrupted": False,
            "canary_interrupted_after_submitted_failure": False,
        }
        if _STRICT_BUDGET_POLICY
        else None
    )
    if execution:
        _scheduler_installed_cache_paks(execution, execution.get("workers", 1))
        if execution.get("workers", 1) not in (1, 2):
            raise InfraError("execution.workers must be1 or2")
        if (
            execution.get("workers") == 2
            and execution.get("binary_strategy") != "canonical"
        ):
            raise InfraError("workers2 requires explicit canonical binary strategy")
        execution["inactive_sessions"] = [
            sess["id"] for sess in cases["sessions"] if sess.get("step", 1) > step
        ]
    all_case_steps = {"gate": 1, **{c["id"]: c.get("step", 1) for c in cases["cases"]}}
    rubric = load_rubric(RUBRIC, set(all_case_steps))
    cases["sessions"] = [x for x in cases["sessions"] if x.get("step", 1) <= step]
    cases["cases"] = [x for x in cases["cases"] if x.get("step", 1) <= step]
    budget_policy = _validate_budget_policy(cases, execution, budget)
    active_cases = {"gate"} | {c["id"] for c in cases["cases"]}
    active = []
    for cr in rubric:
        if cr["criterion_type"] == "Subjective":
            if cr.get("step", 5) <= step:
                active.append(cr)
        elif any(x in active_cases for x in cr["checks"]):
            active.append(cr)
    log(
        "step",
        step,
        "sessions",
        len(cases["sessions"]),
        "cases",
        len(cases["cases"]),
        "criteria",
        len(active),
        "of",
        len(rubric),
    )
    seed = int(os.environ.get("VERIFIER_SEED", str(int(time.time()))))
    rng = random.Random(seed)
    breakdown = {"seed": seed, "step": step}

    rescore = os.environ.get(
        "RESCORE_REPORT"
    )  # dev only: re-score an existing report dir without building/playing
    report_root = rescore or REPORT
    sessions = {}
    if rescore:
        built = True
        for sid in ["gate"] + [x["id"] for x in cases["sessions"]]:
            d = os.path.join(
                rescore, "gate" if sid == "gate" else os.path.join("sessions", sid)
            )
            rows = (
                [
                    json.loads(l)
                    for l in open(os.path.join(d, "observe.jsonl"), errors="replace")
                    if l.strip()
                ]
                if os.path.exists(os.path.join(d, "observe.jsonl"))
                else []
            )
            summ = (
                json.load(open(os.path.join(d, "summary.json")))
                if os.path.exists(os.path.join(d, "summary.json"))
                else {}
            )
            if summ and os.path.exists(os.path.join(d, "save_snapshot.json")):
                try:
                    summ["save_snapshot"] = json.load(
                        open(os.path.join(d, "save_snapshot.json"))
                    )
                except Exception:
                    pass
            sessions[sid] = (rows, summ, d, {})
    else:
        if budget:
            try:
                submitted_started = time.monotonic() if _STRICT_BUDGET_POLICY else None
                try:
                    uproject = budget.call("build", assemble, SUB, WORK)
                    built = budget.call(
                        "build",
                        build,
                        uproject,
                        cap_s=5520
                        if budget_policy
                        and (
                            budget_policy["session_budget_infra"]
                            or _STRICT_BUDGET_POLICY
                        )
                        else 5400,
                    )
                finally:
                    if submitted_build is not None:
                        submitted_build["elapsed_s"] = (
                            time.monotonic() - submitted_started
                        )
            except VerifierBudgetUnavailable as e:
                if submitted_build is not None:
                    submitted_build["interrupted"] = True
                kill_ue()
                built = None
                build_unavailable = str(e)
                budget_events.append(str(e))
        else:
            uproject = assemble(SUB, WORK)
            built = build(uproject)
    if rescore:
        pass
    elif built is None:
        log(
            "BUILD UNKNOWN: verifier wall budget unavailable; no agent build defect inferred"
        )
    elif not built:
        # Is it the agent's project or the build environment? Build the pristine start project the same way: if that fails too,
        # the engine/toolchain is broken here (infrastructure error, no reward); only otherwise is the failure the agent's.
        log(
            "submitted project failed to build: building the pristine start project as a canary"
        )
        try:
            if budget:
                cup = budget.call("build", assemble, None, WORK + "_buildcanary")
                cok = budget.call(
                    "build",
                    build,
                    cup,
                    "canary_build.log",
                    cap_s=5520
                    if budget_policy
                    and (budget_policy["session_budget_infra"] or _STRICT_BUDGET_POLICY)
                    else 5400,
                )
            else:
                cup = assemble(None, WORK + "_buildcanary")
                cok = build(cup, "canary_build.log")
        except VerifierBudgetUnavailable as e:
            if submitted_build is not None:
                submitted_build["canary_interrupted_after_submitted_failure"] = True
            kill_ue()
            built = None
            build_unavailable = str(e)
            budget_events.append(str(e))
            cok = None
        finally:
            shutil.rmtree(WORK + "_buildcanary", ignore_errors=True)
        if cok is False:
            raise InfraError(
                "the pristine start project does not build either (report/canary_build.log): build environment broken"
            )
        if cok:
            log(
                "AGENT DEFECT: the submitted project failed to build (report/build.log) while the pristine start project builds. "
                "This is a legitimate score, not an infrastructure error: no session runs, every positive criterion scores 0, "
                "no penalty is triggered."
            )
    else:
        if budget_policy and (
            budget_policy["session_budget_infra"] or _STRICT_BUDGET_POLICY
        ):
            try:
                sessions = run_budgeted_sessions(
                    cases, uproject, rng, breakdown, budget
                )
            except VerifierBudgetUnavailable as e:
                kill_ue()
                budget_events.append(str(e))
            if breakdown.get("warmup", {}).get("execution_unavailable"):
                budget_events.append(str(breakdown["warmup"]["execution_unavailable"]))
        else:
            sessions = (
                run_budgeted_sessions(cases, uproject, rng, breakdown, budget)
                if budget
                else run_sessions(cases, uproject, rng, breakdown)
            )
    # every `ue` process (the agent's code) must be gone before any network call with a credential is made
    for _ in range(30):
        kill_ue()
        if (
            subprocess.run(["pgrep", "-u", GAME_USER], capture_output=True).returncode
            != 0
        ):
            break
        time.sleep(1)
    else:
        raise InfraError("could not stop the game user's processes before judging")

    if not rescore:
        if budget:
            try:
                budget.call("evaluate", sanitize_shots, REPORT)
            except VerifierBudgetUnavailable as e:
                budget_events.append(str(e))
        else:
            sanitize_shots(REPORT)
    _enforce_budget_exhaustion_infra(
        execution,
        budget,
        built,
        build_unavailable,
        budget_events,
        sessions,
        policy=budget_policy,
        warmup_unavailable=breakdown.get("warmup", {}).get("execution_unavailable"),
        submitted_build=submitted_build,
    )
    if built is None:
        for sess in [dict(cases["gate"], id="gate")] + cases["sessions"]:
            out = os.path.join(
                REPORT, "gate" if sess["id"] == "gate" else "sessions/" + sess["id"]
            )
            sessions[sess["id"]] = _scheduler_unavailable(
                sess,
                "build evidence unavailable: "
                + (build_unavailable or "verifier budget"),
                out,
            )
    if budget:
        try:
            case_res = budget.call("evaluate", evaluate_cases, cases, sessions, built)
        except VerifierBudgetUnavailable as e:
            # Our own evaluation ran out of verifier wall time: never score the build as "segment missing".
            budget_events.append(str(e))
            os.makedirs(OUTD, exist_ok=True)
            _atomic_json(
                os.path.join(OUTD, "budget-infrastructure.json"),
                {
                    "status": "infrastructure_error",
                    "scored": False,
                    "reason": "evaluate_cases exceeded the verifier wall budget",
                    "unavailable_events": list(budget_events),
                    "global_deadline_expired": budget.remaining("cleanup") <= 0,
                },
            )
            raise InfraError(
                "evaluate_cases exceeded the verifier wall budget; no reward"
            )
    else:
        case_res = evaluate_cases(cases, sessions, built)
    if built is None:
        for result in case_res.values():
            result["ran"] = False
            result["failure_attribution"] = {
                "kind": "bot_failed",
                "reason": build_unavailable or "build evidence unavailable",
            }
            for assertion in result["asserts"]:
                assertion.update(
                    ok=False,
                    missing=True,
                    detail="build evidence unavailable: "
                    + (build_unavailable or "verifier budget"),
                )
    breakdown["cases"] = [
        {
            "id": k,
            **{kk: vv for kk, vv in v.items() if kk != "asserts"},
            "score": (sum(r["ok"] for r in v["asserts"]) / max(1, len(v["asserts"]))),
            "checks": [
                {"a": r["a"].get("type"), "ok": r["ok"], "detail": r["detail"]}
                for r in v["asserts"]
            ],
        }
        for k, v in case_res.items()
    ]
    for c in breakdown["cases"]:
        log(c["id"], f"{c['score']:.2f}")

    results = []
    judge_meta = None
    subj = [cr for cr in active if cr["criterion_type"] == "Subjective"]
    judge_budget_state = None
    if _budget_policy_enabled(execution) or _STRICT_BUDGET_POLICY:
        judge_budget_state = {
            "started": False,
            "budget_event": False,
            "reserve_preserved": budget.remaining("judge") >= budget.judge_reserve_s
            and budget.remaining("judge") > 0
            and budget.remaining("cleanup") > 0,
        }
    judge_results = None
    if subj:
        import judge as J

        jg = J.Judge(SECRETS, os.path.join(OUTD, "judge"), log, InfraError)
        jg.image_quality, jg.max_size = judge_image
        brief_dir = os.path.join(TASK, "brief")
        if parallel_criteria > 1:
            judge_results = jg.parallel_scores(
                subj,
                report_root,
                brief_dir,
                sessions if built else {},
                parallel_criteria,
            )
    try:
        for cr in active:
            base = {
                k: cr[k]
                for k in (
                    "id",
                    "description",
                    "dimension",
                    "criterion_type",
                    "criterion_necessity",
                    "type",
                    "weight",
                )
            }
            if cr["criterion_type"] == "Subjective":
                if budget:
                    try:
                        if built is None:
                            raise VerifierBudgetUnavailable(
                                "judge: build evidence unavailable"
                            )
                        if judge_budget_state is not None and built is True:
                            judge_budget_state["started"] = True
                        r = (
                            budget.call("judge", next, judge_results)
                            if judge_results is not None
                            else budget.call(
                                "judge",
                                jg.score,
                                cr,
                                report_root,
                                brief_dir,
                                sessions if built else {},
                            )
                        )
                    except VerifierBudgetUnavailable as e:
                        if judge_results is not None:
                            judge_results.close()
                            judge_results = None
                        if (
                            judge_budget_state is not None
                            and judge_budget_state["started"]
                        ):
                            judge_budget_state["budget_event"] = True
                        budget_events.append(str(e))
                        r = {
                            "value": 0,
                            "execution_unavailable": True,
                            "failure_attribution": {
                                "kind": "bot_failed",
                                "reason": str(e),
                            },
                        }
                else:
                    r = (
                        next(judge_results)
                        if judge_results is not None
                        else jg.score(
                            cr, report_root, brief_dir, sessions if built else {}
                        )
                    )
                out = {"value": r["value"], "judge": r}
            else:
                out = score_objective(cr, case_res, active_cases)
            results.append(dict(base, **out))
            log(cr["id"], cr["weight"], f"value={out['value']}", cr["description"][:70])
    finally:
        if judge_results is not None:
            judge_results.close()
    if subj:
        judge_meta = jg.meta()

    pos_total = sum(c["weight"] for c in results if c["weight"] > 0)
    num = sum(c["value"] * c["weight"] for c in results)
    score = max(0.0, num / pos_total) if pos_total else 0.0
    no_game = no_game_gate(no_game_spec, sessions, built)
    if no_game and no_game["fired"]:
        score = 0.0
    details = {
        "reward": round(score, 4),
        "step": step,
        "seed": seed,
        "formula": "max(0, (sum_P s_i*w_i + sum_N h_j*w_j) / sum_P w_i)",
        "positive_weight_total": pos_total,
        "weighted_sum": num,
        "penalty_weight_total": sum(-c["weight"] for c in results if c["weight"] < 0),
        "build_ok": built,
        "agent_defect": None if built or built is None else "project failed to build",
        "judge": judge_meta,
        "elapsed_s": round(time.time() - t0, 1),
        "criteria": [
            dict(c, **({"s": c["value"]} if c["weight"] > 0 else {"h": c["value"]}))
            for c in results
        ],
    }
    if no_game is not None:
        details["no_game_gate"] = no_game
    if any(s[1].get("failure_attribution") for s in sessions.values()):
        details["completion_sessions"] = {
            sid: {
                "failure_attribution": s[1].get("failure_attribution"),
                "segments": s[1].get("segments", []),
            }
            for sid, s in sessions.items()
            if s[1].get("failure_attribution")
        }
    if budget:
        details["execution"] = {
            "workers": execution.get("workers", 1),
            "wall_budget_s": execution.get("wall_budget_s", 10800),
            "elapsed_wall_s": round(time.monotonic() - monotonic_start, 3),
            "build_unknown": built is None,
            "build_unavailable": build_unavailable,
            "unavailable_events": budget_events,
            "scheduling": breakdown.get("execution"),
            "sessions": {
                sid: _execution_session_report(record[1])
                for sid, record in sessions.items()
            },
        }
    _enforce_budget_exhaustion_infra(
        execution,
        budget,
        built,
        build_unavailable,
        budget_events,
        sessions,
        results,
        policy=budget_policy,
        judge_state=judge_budget_state,
        warmup_unavailable=breakdown.get("warmup", {}).get("execution_unavailable"),
        submitted_build=submitted_build,
    )
    _enforce_judge_available(results, built, sessions, budget_events, submitted_build)
    write_outputs(score, details, breakdown)


def _enforce_judge_available(
    results, built, sessions, budget_events, submitted_build=None
):
    """grader-fix: a Subjective criterion the judge could not run (verifier budget or infrastructure) is never scored 0.
    Under every budget policy the run is an infrastructure error with no reward. A criterion the judge did run, including the
    rubric rule "fewer than min_eligible_frames non-blank captures -> 0 without a model call" (a genuine build result), is
    unaffected. Only exception: the opt-in strict policy (budget_exhaustion_policy "infra") when the submission's own build
    consumed the budget (build unknown + build-caused time loss): no frame from the build exists, so 0 stands."""
    judged = [
        r["id"]
        for r in results
        if r.get("criterion_type") == "Subjective"
        and (r.get("judge") or {}).get("execution_unavailable")
    ]
    if not judged:
        return
    if (
        _STRICT_BUDGET_POLICY
        and built is None
        and _budget_build_loss_records(sessions, built, submitted_build)
    ):
        return
    os.makedirs(OUTD, exist_ok=True)
    previous = None
    try:
        with open(os.path.join(OUTD, "budget-infrastructure.json")) as handle:
            previous = json.load(handle)
    except (OSError, ValueError):
        pass
    _atomic_json(
        os.path.join(OUTD, "budget-infrastructure.json"),
        {
            "status": "infrastructure_error",
            "scored": False,
            "reason": "judge could not run for Subjective criteria (verifier budget or infrastructure); never scored as 0",
            "judged_unavailable": judged,
            "judged_not_scored": judged,
            "unavailable_events": list(budget_events),
            "previous_policy_record": previous,
        },
    )
    raise InfraError(
        f"judge unavailable for {len(judged)} Subjective criteria ({', '.join(judged[:5])}{'...' if len(judged) > 5 else ''}); no reward"
    )


def _check_contact_damage(a, rows, summ, outdir):
    """Opt-in temporal native contact/victim-damage join; no universal damage-source claim."""
    allowed = {
        "type",
        "actor_tag",
        "victim_tag",
        "min",
        "max_damage_age_frames",
        "start",
        "end",
        "label",
    }
    if set(a) - allowed:
        raise InfraError("unknown contact_damage option")
    for key in ("start", "end", "label"):
        if key in a and a[key] is not None and type(a[key]) is not str:
            raise InfraError("contact_damage " + key + " must be a string or null")
    for key in ("actor_tag", "victim_tag"):
        if type(a.get(key)) is not str or not a[key]:
            raise InfraError("contact_damage " + key + " must be a nonempty string")
    minimum = a.get("min", 1)
    age = a.get("max_damage_age_frames", 2)
    if type(minimum) is not int or minimum < 1:
        raise InfraError("contact_damage min must be a positive integer")
    if type(age) is not int or not 0 <= age <= 300:
        raise InfraError(
            "contact_damage max_damage_age_frames must be an integer from 0 through 300"
        )

    def identity(value):
        if (type(value) is int and value > 0) or (type(value) is str and value):
            return (type(value).__name__, value)
        return None

    def tags(row, field, tag):
        value = row.get(field)
        return type(value) is list and tag in value

    def trusted(row, name):
        return (
            row.get("t") == "engine_event"
            and row.get("name") == name
            and row.get("src") == "engine"
            and not row.get("probe")
            and type(row.get("frame")) is int
            and row["frame"] >= 0
            and identity(row.get("world_id")) is not None
        )

    # Raw map boundaries prevent a same numeric world token from bridging a travel.
    epoch = 0
    contacts = {}
    generations = {}
    destroyed = {}
    damage = []
    for index, row in enumerate(rows):
        if (
            row.get("t") == "engine_event"
            and row.get("name") == "map_loaded"
            and row.get("src") == "engine"
            and not row.get("probe")
        ):
            epoch += 1
        if (trusted(row, "spawn") or trusted(row, "destroy")) and identity(
            row.get("actor")
        ) is not None:
            life = (epoch, identity(row["world_id"]), identity(row["actor"]))
            if row["name"] == "spawn":
                generations[life] = generations.get(life, 0) + 1
                destroyed.pop(life, None)
            else:
                destroyed[life] = row["frame"]
        if trusted(row, "contact") and row.get("kind") in ("overlap_begin", "hit"):
            for actor, victim in (("self", "other"), ("other", "self")):
                if (
                    identity(row.get(actor)) is not None
                    and identity(row.get(victim)) is not None
                    and row.get(actor) != row.get(victim)
                    and tags(row, actor + "_tags", a["actor_tag"])
                    and tags(row, victim + "_tags", a["victim_tag"])
                ):
                    key = (epoch, identity(row["world_id"]), identity(row[victim]))
                    if key in destroyed and row["frame"] > destroyed[key]:
                        continue
                    key = key + (generations.get(key, 0),)
                    frames = contacts.setdefault(key, {})
                    frames[row["frame"]] = min(index, frames.get(row["frame"], index))
        elif trusted(row, "damage"):
            amount = row.get("amount")
            if (
                identity(row.get("victim")) is None
                or type(amount) not in (int, float)
                or not math.isfinite(amount)
                or amount <= 0
            ):
                continue
            key = (epoch, identity(row["world_id"]), identity(row["victim"]))
            if key in destroyed and row["frame"] > destroyed[key]:
                continue
            key = key + (generations.get(key, 0),)
            damage.append((key, row["frame"], index))
    count = sum(
        any(
            contact in contacts.get(key, {})
            and (contact == frame or contacts[key][contact] < index)
            for contact in range(max(0, frame - age), frame + 1)
        )
        for key, frame, index in damage
    )
    return (
        count >= minimum,
        f"contact/damage joins {count} (min {minimum}, max age {age} frames)",
    )


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        if os.environ.get("VERIFIER_SCHEDULER_JOB"):
            _scheduler_worker_main(os.environ["VERIFIER_SCHEDULER_JOB"])
        else:
            main()
    except InfraError as e:
        log("INFRASTRUCTURE ERROR (no reward written):", e)
        sys.exit(3)
    except Exception as e:
        import traceback

        traceback.print_exc()
        log("INFRASTRUCTURE ERROR: grader crashed (no reward written):", repr(e))
        sys.exit(2)
