"""Check the delivered Noir checker against nargo check 1.0.0's recorded diagnostics.

Reads only /tests and the delivered folder /app/rebuild. Writes reward.txt, score_raw.json
and metrics.json to /logs/verifier. A fault of this checking program or its machine writes
no reward and exits with status 2.

Units that share a package (a clean package and its changed copies) form one group. Groups run
in a fixed shuffled order; all units of a group run one after another in the same lane, so
two versions of one package are never checked at the same time, and nothing a run leaves
behind outlives it.
"""

import gzip
import hashlib
import json
import os
import queue
import random
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verifier import runner, score

TESTS = os.path.dirname(os.path.abspath(__file__))
REBUILD = "/app/rebuild"
OUT = "/logs/verifier"
LANES = 6
EXEC_MANIFEST = ".delivered-modes.json"
SEAL_FILE = ".oracle-seal"
SCHEDULE_SEED = 20261029
GRADING_SECONDS = 5100.0
BREAKER_RUNS = 48
DISK_PER_LANE = 3 << 29
RESULT_NAMES = (
    "reward.txt",
    "reward.json",
    "score_raw.json",
    "metrics.json",
    "reference-mismatches.json",
)
SHARED_ROOTS = ("/",)
SKIP_TREES = ("/proc", "/sys", "/dev", REBUILD, runner.RUNS)
SHARED_DEVICE_DIRS = ("/dev/shm", "/dev/mqueue")


class Fault(Exception):
    """A fault of the checking side; no reward is written."""


# ------------------------------------------------------------------ the private cases
def _gold_lists(u):
    return u["gold"] if u["shape"] == "session" else [u["gold"]]


def count_units(units):
    gold, graded, clean = {}, 0, 0
    for u in units:
        for g in _gold_lists(u):
            gold[u["family"]] = gold.get(u["family"], 0) + len(g)
            if g:
                graded += 1
            else:
                clean += 1
    return {"gold": gold, "units": len(units), "graded_units": graded, "clean": clean}


def load_units():
    path = os.path.join(TESTS, "private", "units.jsonl.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        units = [json.loads(line) for line in f if line.strip()]
    with open(os.path.join(TESTS, "verifier", "expected.json")) as f:
        fixed = json.load(f)
    if count_units(units) != fixed:
        raise Fault("the private cases do not match their fixed counts")
    return units, fixed


_GROUP = re.compile(r"^(?P<base>.+?)-?(?:c|e\d*)$")


def group_of(unit_id):
    """The package a unit belongs to: f5-0123c and f5-0123e share f5-0123; p04-c and p04-e3
    share p04; a session is its own group."""
    m = _GROUP.match(unit_id)
    return m.group("base") if m else unit_id


def schedule(units):
    """Groups in a fixed shuffled order, each with its units in a fixed shuffled order."""
    groups = {}
    for u in units:
        groups.setdefault(group_of(u["id"]), []).append(u)
    rng = random.Random(SCHEDULE_SEED)
    order = sorted(groups)
    rng.shuffle(order)
    out = []
    for g in order:
        members = sorted(groups[g], key=lambda u: u["id"])
        rng.shuffle(members)
        out.append(members)
    return out


# ------------------------------------------------------------------ the machine
def secure_outputs():
    """Make the output folder root's and closed to others. True when that holds."""
    os.makedirs(OUT, exist_ok=True)
    try:
        os.chown(OUT, 0, 0)
        os.chmod(OUT, 0o755)
    except OSError:
        pass
    st = os.lstat(OUT)
    return stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022


def _close(path, st):
    if st.st_mode & 0o002 and (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
        try:
            os.chmod(path, stat.S_IMODE(st.st_mode) & ~0o022)
        except OSError:
            return False
    return True


def close_shared_dirs():
    """Take write access for others off every directory and file that has it, so the lane
    users can write nowhere but their own run folders. Returns the paths still open."""
    still_open = []
    stack = list(SHARED_ROOTS)
    while stack:
        top = stack.pop()
        try:
            entries = list(os.scandir(top))
        except OSError:
            continue
        for e in entries:
            p = e.path
            if p in SKIP_TREES:
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            if not _close(p, st):
                still_open.append(p)
            if stat.S_ISDIR(st.st_mode):
                stack.append(p)
    for d in SHARED_DEVICE_DIRS:
        try:
            st = os.lstat(d)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) and not _close(d, st):
            still_open.append(d)
    return still_open


def remove_owned(paths, uid):
    """Remove what uid left at the top of the given folders (used only where they stay open)."""
    for d in paths:
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if st.st_uid != uid:
                continue
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(e.path, ignore_errors=True)
            else:
                try:
                    os.unlink(e.path)
                except OSError:
                    pass


def lane_check(lane, script):
    """Run a shell line as the lane user, exactly as the checker is run; return its output."""
    base, pkg, home, tmp = runner.prepare_folder(lane, {"Nargo.toml": ""})
    proc = runner._spawn(
        ["/bin/sh", "-c", script],
        lane,
        pkg,
        home,
        tmp,
        (),
        subprocess.DEVNULL,
        runner.CANDIDATE,
    )
    try:
        out, _ = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        out = b""
    finally:
        runner.clean_lane(lane)
        shutil.rmtree(base, ignore_errors=True)
    return out


def preflight():
    """The machine's own check: every lane user runs a program in a fresh folder, under the
    limits, and cannot read the private cases. Returns whether a lane user can write into the
    results folder (then nothing of the submission may outlive the grading)."""
    if not os.access("/app/stdlib/lib.nr", os.R_OK):
        raise Fault("the shipped standard library is missing")
    writes_results = False
    for lane in range(LANES):
        runner.lane_user(lane)
        out = lane_check(
            lane,
            "echo ok; "
            "if cat /tests/verify.py >/dev/null 2>&1; then echo reads-tests; fi; "
            f"if : > {OUT}/.lane-check 2>/dev/null; then echo writes-results; fi",
        )
        lines = out.decode("utf-8", "replace").split()
        if not lines or lines[0] != "ok":
            raise Fault(f"lane {lane} cannot run a program")
        if "reads-tests" in lines:
            raise Fault(f"lane {lane} can read the private cases")
        if "writes-results" in lines:
            writes_results = True
            try:
                os.unlink(os.path.join(OUT, ".lane-check"))
            except OSError:
                pass
    return writes_results


def _looks_executable(path):
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    return head.startswith(b"#!") or head == b"\x7fELF"


def settle_tree():
    """Make the delivered folder root-owned and read-only, and give back its exec bits.

    The collect step records which files were executable; without that record (a regrade
    from stored files, whose modes are lost), a file that starts with #! or an ELF header
    is taken as executable.
    """
    if not os.path.isdir(REBUILD) or os.path.islink(REBUILD):
        return False
    modes = {}
    mpath = os.path.join(REBUILD, EXEC_MANIFEST)
    if os.path.isfile(mpath) and not os.path.islink(mpath):
        try:
            with open(mpath) as f:
                modes = {
                    k: int(v) for k, v in json.load(f).get("executable", {}).items()
                }
        except (ValueError, OSError, AttributeError, TypeError):
            modes = {}
    for dp, dns, fns in os.walk(REBUILD):
        for n in dns + fns:
            p = os.path.join(dp, n)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                target = os.path.realpath(p)
                if not (target == REBUILD or target.startswith(REBUILD + "/")):
                    os.unlink(p)
                continue
            if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                os.unlink(p)
                continue
            os.lchown(p, 0, 0)
            if stat.S_ISDIR(st.st_mode):
                os.chmod(p, 0o755)
                continue
            rel = os.path.relpath(p, REBUILD)
            execute = bool(modes.get(rel)) if modes else _looks_executable(p)
            os.chmod(p, 0o755 if execute or st.st_mode & 0o111 else 0o644)
    os.chown(REBUILD, 0, 0)
    os.chmod(REBUILD, 0o755)
    return True


def seal_matches():
    path = os.path.join(REBUILD, SEAL_FILE)
    if not os.path.isfile(path) or os.path.islink(path):
        return False
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read(4096).strip()).hexdigest()
    with open(os.path.join(TESTS, "verifier", "seal.sha256")) as f:
        return digest == f.read().strip()


def program_present():
    return os.path.isfile(runner.PROGRAM)


# ------------------------------------------------------------------ grading
class Run:
    """Shared state of one grading: the queue of groups, the deadline and the breaker."""

    def __init__(self, groups, extra, limits, still_open, deadline):
        self.groups = queue.Queue()
        for g in groups:
            self.groups.put(g)
        self.extra = extra
        self.limits = limits
        self.still_open = still_open
        self.deadline = deadline
        self.lock = threading.Lock()
        self.outputs = {}
        self.not_run = {}
        self.package_runs = 0
        self.timeouts = 0
        self.breaker = False
        self.past_deadline = False
        self.faults = []

    def note_package(self, timed_out):
        with self.lock:
            self.package_runs += 1
            self.timeouts += timed_out
            if self.package_runs >= BREAKER_RUNS and self.timeouts == self.package_runs:
                self.breaker = True

    def one(self, lane, u):
        if u["shape"] == "session":
            return runner.run_session(
                lane, u["package"], u["steps"], self.extra, self.limits
            )
        try:
            out = runner.run_package(lane, u["package"], self.extra, self.limits)
            self.note_package(False)
            return out
        except runner.RunFailed as e:
            self.note_package(str(e) == "over the time limit")
            return None

    def lane_work(self, lane):
        """Take groups until none is left. An error of this program, rather than a failed run
        of the submission, stops the lane and is reported as a fault of the grading."""
        try:
            self._lane_work(lane)
        except Exception:  # noqa: BLE001 - reported by run_all as a fault
            self.faults.append(traceback.format_exc())

    def _lane_work(self, lane):
        uid = runner.lane_user(lane).pw_uid
        while not self.faults:
            try:
                group = self.groups.get_nowait()
            except queue.Empty:
                return
            for u in group:
                if self.breaker:
                    self.not_run[u["id"]] = "breaker"
                    continue
                if time.monotonic() > self.deadline:
                    self.past_deadline = True
                    self.not_run[u["id"]] = "deadline"
                    continue
                self.outputs[u["id"]] = self.one(lane, u)
                if self.still_open:
                    remove_owned(self.still_open, uid)


def run_all(units, extra, limits, still_open):
    run = Run(
        schedule(units),
        extra,
        limits,
        still_open,
        time.monotonic() + GRADING_SECONDS,
    )
    threads = [
        threading.Thread(target=run.lane_work, args=(lane,), daemon=True)
        for lane in range(LANES)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if run.faults:
        raise Fault("a lane of the grading failed:\n" + run.faults[0])
    if run.past_deadline:
        raise Fault("the grading ran past its own deadline with units left to run")
    return run


def tally(units, outputs):
    """Fold every unit into its family. outputs: unit id -> output, or absent when not run."""
    families = {f: score.new_family() for f in score.WEIGHTS}
    for u in units:
        fam = families[u["family"]]
        out = outputs.get(u["id"])
        golds = _gold_lists(u)
        if u["shape"] == "session":
            cands = out if out is not None else [None] * len(golds)
        else:
            cands = [out]
        for gold, cand in zip(golds, cands):
            score.add_unit(fam, gold, cand, not gold)
    return families


def mismatches(units, outputs):
    """Units whose output differs from the recorded diagnostics (used in reference mode)."""

    def key(d):
        return (d["file"], d["line"], d["column"], d["severity"], d["message"])

    out = []
    for u in units:
        got = outputs.get(u["id"])
        golds = _gold_lists(u)
        cands = got if u["shape"] == "session" else [got]
        if cands is None:
            cands = [None] * len(golds)
        for i, (g, c) in enumerate(zip(golds, cands)):
            if c is None or sorted(map(key, c)) != sorted(map(key, g)):
                out.append({"id": u["id"], "check": i, "expected": g, "got": c})
    return out


# ------------------------------------------------------------------ results
def _write_new(name, text):
    path = os.path.join(OUT, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def raw_record(families, fixed, reference, program, rew, fscores):
    graded = sum(f["graded_units"] for f in families.values())
    graded_exact = sum(f["graded_units_exact"] for f in families.values())
    clean = sum(f["clean_units"] for f in families.values())
    clean_passed = sum(f["clean_units_passed"] for f in families.values())
    expected_total = sum(fixed["gold"].values())
    exact_diags = sum(t["tiers"]["column"] for t in families.values())
    if graded != fixed["graded_units"] or clean != fixed["clean"]:
        raise Fault("the tally does not match the fixed unit counts")
    return {
        "score_raw": graded_exact / fixed["graded_units"],
        "score_raw_definition": (
            "units with at least one expected diagnostic (changed packages and session "
            "checks) whose reported diagnostics equal the expected ones exactly, over all "
            "such units; failed runs count as not equal"
        ),
        "graded_units": fixed["graded_units"],
        "graded_units_exact": graded_exact,
        "clean_units": fixed["clean"],
        "clean_units_passed": clean_passed,
        "diagnostics_expected": expected_total,
        "diagnostics_exact": exact_diags,
        "formula": score.FORMULA,
        "formula_version": score.FORMULA_VERSION,
        "reward": rew,
        "weights": score.WEIGHTS,
        "tier_credit": dict(score.TIERS),
        "false_report_charge": score.FALSE_REPORT_CHARGE,
        "false_report_cap": f"{score.BASE_CAP} + expected diagnostics of the unit",
        "families": {
            f: {
                "weight": score.WEIGHTS[f],
                "expected": fixed["gold"][f],
                "units": t["units"],
                "units_exact": t["units_exact"],
                "graded_units": t["graded_units"],
                "graded_units_exact": t["graded_units_exact"],
                "failed_runs": t["failed_runs"],
                "credit": round(t["credit"], 6),
                "tiers": t["tiers"],
                "false_reports": t["false_reports"],
                "charged_false_reports": t["charged_false_reports"],
                "clean_units": t["clean_units"],
                "clean_units_passed": t["clean_units_passed"],
                "clean_units_with_reports": t["clean_units_with_reports"],
                "score": fscores[f],
            }
            for f, t in families.items()
        },
        "program_present": program,
        "reference_mode": reference,
    }


def write_results(families, fixed, reference, program, notes, extra_files=None):
    rew, fscores = score.reward(families, fixed["gold"])
    raw = raw_record(families, fixed, reference, program, rew, fscores)
    clean = raw["clean_units"]
    metrics = {
        "reward": rew,
        "score_raw": raw["score_raw"],
        "family_scores": fscores,
        "clean_false_report_rate": (clean - raw["clean_units_passed"]) / clean
        if clean
        else 0.0,
        "failed_runs": sum(t["failed_runs"] for t in families.values()),
        **notes,
    }
    for name in RESULT_NAMES:
        path = os.path.join(OUT, name)
        if os.path.lexists(path):
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
    for name, data in (extra_files or {}).items():
        _write_new(name, json.dumps(data, indent=1, sort_keys=True))
    _write_new("score_raw.json", json.dumps(raw, indent=1, sort_keys=True))
    _write_new("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
    _write_new("reward.txt", f"{rew:.6f}\n")
    return rew


def main():
    try:
        units, fixed = load_units()
        secured = secure_outputs()
        delivered = settle_tree()
        still_open = close_shared_dirs()
        try:
            free = os.statvfs(runner.RUNS)
            runner.MONITOR.set_disk_floor(
                max(1 << 30, free.f_bavail * free.f_frsize - LANES * DISK_PER_LANE)
            )
        except OSError:
            pass
        writes_results = preflight()
        reference = delivered and seal_matches()
        program = delivered and program_present()
        notes = {
            "outputs_secured": secured and not writes_results,
            "shared_paths_left_open": still_open[:50],
        }
        extra_files = {}
        if program:
            started = time.monotonic()
            if reference:
                import grp

                extra = (grp.getgrnam("nargoref").gr_gid,)
                limits = runner.REFERENCE
            else:
                extra, limits = (), runner.CANDIDATE
            run = run_all(units, extra, limits, still_open)
            outputs = run.outputs
            notes.update(
                {
                    "grading_seconds": round(time.monotonic() - started, 1),
                    "not_run_after_timeouts": sorted(
                        k for k, v in run.not_run.items() if v == "breaker"
                    )[:50],
                    "not_run_count": len(run.not_run),
                }
            )
            if reference:
                found = mismatches(units, outputs)
                extra_files["reference-mismatches.json"] = {
                    "count": len(found),
                    "units": found[:300],
                }
        else:
            outputs = {}
            notes["why_no_runs"] = (
                "no /app/rebuild folder" if not delivered else "no program at the path"
            )
        left = sum(runner.clean_lane(lane) for lane in range(LANES))
        if left and (writes_results or not secured):
            raise Fault("processes of the submission outlived the grading")
        rew = write_results(
            tally(units, outputs), fixed, reference, program, notes, extra_files
        )
        print(f"reward {rew:.6f}")
        return 0
    except Exception:  # noqa: BLE001 - any fault here is the checking side's, never a score
        traceback.print_exc()
        print("checking fault: no reward written", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
