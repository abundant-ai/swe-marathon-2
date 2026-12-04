"""Check the delivered Noir checker against nargo check 1.0.0's recorded diagnostics.

Reads only /tests and the two delivered folders: /app/rebuild and the collect step's record in
/var/lib/noircheck-collect. Writes reward.txt, score_raw.json and metrics.json to
/logs/verifier. A fault of this checking program or its machine, including a delivered folder
that does not match the collect step's record, writes no reward and exits with status 2.

Units run in version passes: first every clean package and every session, then every first
changed version, then every second one, and so on. Each pass ends only when every lane is idle
and every task of every lane user has ended, so nothing of one version of a package is alive
while another version of it runs, and nothing a run leaves behind outlives it.
"""

import grp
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
COLLECT_DIR = "/var/lib/noircheck-collect"
MANIFEST = os.path.join(COLLECT_DIR, "manifest.json")
OUT = "/logs/verifier"
LANES = 6
SEAL_FILE = ".oracle-seal"
SEAL_BYTES = 4096
REFERENCE_GROUP = "nargoref"
SCHEDULE_SEED = 20261029
GRADING_SECONDS = 7200.0
BREAKER_RUNS = 48
DISK_PER_LANE = 3 << 29
MISMATCHES_KEPT = 300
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
    """The fixed counts: expected weight per family (a session counts each of its distinct
    diagnostics once), all expected diagnostics, units, graded and clean units."""
    gold, graded, clean, diagnostics = {}, 0, 0, 0
    for u in units:
        golds = _gold_lists(u)
        if u["shape"] == "session":
            weight = score.session_expected(golds)
        else:
            weight = len(golds[0])
        gold[u["family"]] = gold.get(u["family"], 0) + weight
        for g in golds:
            diagnostics += len(g)
            if g:
                graded += 1
            else:
                clean += 1
    return {
        "gold": gold,
        "diagnostics": diagnostics,
        "units": len(units),
        "graded_units": graded,
        "clean": clean,
    }


def load_units():
    path = os.path.join(TESTS, "private", "units.jsonl.gz")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        units = [json.loads(line) for line in f if line.strip()]
    with open(os.path.join(TESTS, "verifier", "expected.json")) as f:
        fixed = json.load(f)
    if count_units(units) != fixed:
        raise Fault("the private cases do not match their fixed counts")
    return units, fixed


_VERSION = re.compile(r"^(?P<base>.+?)-?(?:(?P<clean>c)|e(?P<n>\d*))$")


def group_of(unit_id):
    """The package a unit belongs to: f5-0123c and f5-0123e share f5-0123; p04-c and p04-e3
    share p04; a session is its own group."""
    m = _VERSION.match(unit_id)
    return m.group("base") if m else unit_id


def version_of(unit_id):
    """0 for a clean package or a session, k for the k-th changed version of a package."""
    m = _VERSION.match(unit_id)
    if not m or m.group("clean"):
        return 0
    return int(m.group("n") or 1)


def schedule(units):
    """Version passes, each in a fixed shuffled order."""
    passes = {}
    for u in units:
        passes.setdefault(version_of(u["id"]), []).append(u)
    out = []
    for k in sorted(passes):
        members = sorted(passes[k], key=lambda u: u["id"])
        random.Random(SCHEDULE_SEED + k).shuffle(members)
        out.append(members)
    return out


# ------------------------------------------------------------------ the delivered folders
def read_manifest():
    """The collect step's record of the delivered folder. Without it the transfer cannot be
    trusted, which is a fault of the machine, not a score."""
    try:
        st = os.lstat(MANIFEST)
    except OSError as e:
        raise Fault("the collect step's record is missing") from e
    if not stat.S_ISREG(st.st_mode):
        raise Fault("the collect step's record is not a file")
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            m = json.load(f)
        files = {str(k): int(v["size"]) for k, v in m["files"].items()}
        links = {str(k): str(v) for k, v in m["links"].items()}
        executable = {str(k) for k, v in m["files"].items() if v.get("exec")}
        total = int(m["bytes"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise Fault("the collect step's record does not parse") from e
    return {"files": files, "links": links, "executable": executable, "bytes": total}


def listing(root):
    """(regular files: relative path -> size, links: relative path -> target) under root,
    without following links."""
    files, links = {}, {}
    if not os.path.isdir(root) or os.path.islink(root):
        return files, links
    stack = [root]
    while stack:
        top = stack.pop()
        try:
            entries = list(os.scandir(top))
        except OSError:
            continue
        for e in entries:
            rel = os.path.relpath(e.path, root)
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                try:
                    links[rel] = os.readlink(e.path)
                except OSError:
                    links[rel] = ""
            elif stat.S_ISDIR(st.st_mode):
                stack.append(e.path)
            elif stat.S_ISREG(st.st_mode):
                files[rel] = st.st_size
    return files, links


def check_transfer(manifest):
    """The delivered folder must hold exactly the files (with their sizes) and links the
    collect step recorded; anything else means the copy failed or was cut short."""
    files, links = listing(REBUILD)
    missing = sorted(set(manifest["files"]) - set(files))
    extra = sorted(set(files) - set(manifest["files"]))
    resized = sorted(
        k
        for k in set(files) & set(manifest["files"])
        if files[k] != manifest["files"][k]
    )
    if missing or extra or resized or links != manifest["links"]:
        raise Fault(
            "the delivered folder does not match the collect step's record: "
            f"{len(missing)} missing, {len(extra)} unexpected, {len(resized)} resized, "
            f"links equal: {links == manifest['links']}"
        )
    if sum(files.values()) != manifest["bytes"]:
        raise Fault(
            "the delivered folder's size differs from the collect step's record"
        )


def _inside(path, root):
    real = os.path.realpath(path)
    return real == root or real.startswith(root + "/")


def settle_link(path, root):
    """The rule for a link in the delivered folder (the same as the collect step's): an absolute
    link to a place inside the folder becomes the equivalent relative link; a link that leads out
    of the folder, nowhere, or round in a loop is removed. Returns True when the link stays."""
    target = os.readlink(path)
    if os.path.isabs(target) and _inside(target, root) and os.path.exists(target):
        rel = os.path.relpath(os.path.realpath(target), os.path.dirname(path))
        os.unlink(path)
        os.symlink(rel, path)
    if not os.path.exists(path) or not _inside(path, root):
        os.unlink(path)
        return False
    return True


def _remove(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)
    except OSError:
        pass


def settle_tree(manifest, root=REBUILD):
    """Make the delivered folder root-owned and read-only, and give back its exec bits from the
    collect step's record. An entry that cannot be handled is removed (or, failing that, left
    as it is); it never stops the grading."""
    if not os.path.isdir(root) or os.path.islink(root):
        return False
    for dp, dns, fns in os.walk(root):
        for n in list(dns) + fns:
            p = os.path.join(dp, n)
            try:
                st = os.lstat(p)
                if stat.S_ISLNK(st.st_mode):
                    if not settle_link(p, root) and n in dns:
                        dns.remove(n)
                    continue
                if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                    os.unlink(p)
                    continue
                os.lchown(p, 0, 0)
                if stat.S_ISDIR(st.st_mode):
                    os.chmod(p, 0o755)
                    continue
                rel = os.path.relpath(p, root)
                execute = rel in manifest["executable"] or st.st_mode & 0o111
                os.chmod(p, 0o755 if execute else 0o644)
            except OSError:
                _remove(p)
                if n in dns:
                    dns.remove(n)
    os.chown(root, 0, 0)
    os.chmod(root, 0o755)
    return True


def seal_matches():
    """True only for a regular file of at most SEAL_BYTES whose stripped bytes hash to the
    recorded digest."""
    path = os.path.join(REBUILD, SEAL_FILE)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return False
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > SEAL_BYTES:
            return False
        data = f.read(SEAL_BYTES + 1).strip()
    if not data:
        return False
    with open(os.path.join(TESTS, "verifier", "seal.sha256")) as f:
        return hashlib.sha256(data).hexdigest() == f.read().strip()


def program_present():
    return os.path.isfile(runner.PROGRAM)


def choose_mode(delivered):
    """(reference, extra groups, limits): the reference's group and limits only with the seal."""
    if delivered and seal_matches():
        return True, (grp.getgrnam(REFERENCE_GROUP).gr_gid,), runner.REFERENCE
    return False, (), runner.CANDIDATE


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
    """The machine's own check: no lane user is in the reference's group, and every lane user
    runs a program in a fresh folder, under the limits, and cannot read the private cases.
    Returns whether a lane user can write into the results folder (then nothing of the
    submission may outlive the grading)."""
    if not os.access("/app/stdlib/lib.nr", os.R_OK):
        raise Fault("the shipped standard library is missing")
    members = set(grp.getgrnam(REFERENCE_GROUP).gr_mem)
    for lane in range(LANES):
        name = runner.lane_user(lane).pw_name
        if name in members:
            raise Fault(f"lane user {name} is in the reference's group")
    writes_results = False
    for lane in range(LANES):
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


# ------------------------------------------------------------------ grading
def fold_unit(families, u, out):
    """Fold one unit's output (None when its run failed) into its family's tally."""
    fam = families[u["family"]]
    golds = _gold_lists(u)
    if u["shape"] == "session":
        cands = out if out is not None else [None] * len(golds)
        weights = score.session_weights(golds)
    else:
        cands, weights = [out], [None]
    for gold, cand, w in zip(golds, cands, weights):
        score.add_unit(fam, gold, cand, not gold, w)


def tally(units, outputs):
    """Fold every unit into its family. outputs: unit id -> output, or absent when not run."""
    families = {f: score.new_family() for f in score.WEIGHTS}
    for u in units:
        fold_unit(families, u, outputs.get(u["id"]))
    return families


def unit_mismatches(u, out):
    """The checks of a unit whose output differs from the recorded diagnostics."""
    golds = _gold_lists(u)
    cands = out if u["shape"] == "session" else [out]
    if cands is None:
        cands = [None] * len(golds)
    found = []
    for i, (g, c) in enumerate(zip(golds, cands)):
        if c is None or sorted(map(score.key, c)) != sorted(map(score.key, g)):
            found.append(
                {
                    "id": u["id"],
                    "check": i,
                    "expected": g,
                    "got": None if c is None else c[:50],
                }
            )
    return found


def mismatches(units, outputs):
    """Units whose output differs from the recorded diagnostics (used in reference mode)."""
    out = []
    for u in units:
        out += unit_mismatches(u, outputs.get(u["id"]))
    return out


def _percentile(xs, q):
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


class Run:
    """Shared state of one grading: the tallies, the deadline, the breaker and the timings.

    Each unit is folded into its family as soon as it has run; outputs are not kept, except
    (in reference mode) the checks that differ from the recording, truncated.
    """

    def __init__(self, extra, limits, still_open, deadline, reference=False):
        self.extra = extra
        self.limits = limits
        self.still_open = still_open
        self.deadline = deadline
        self.reference = reference
        self.lock = threading.Lock()
        self.families = {f: score.new_family() for f in score.WEIGHTS}
        self.mismatch_count = 0
        self.mismatches = []
        self.seconds = {"package": [], "session_check": []}
        self.failures = {}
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

    def note(self, u, out, info):
        with self.lock:
            fold_unit(self.families, u, out)
            if u["shape"] == "session":
                self.seconds["session_check"] += info.get("seconds", [])
                reasons = [r for r in info.get("reasons", []) if r]
            else:
                self.seconds["package"].append(info.get("seconds", 0.0))
                reasons = [info["reason"]] if info.get("reason") else []
            for r in reasons:
                self.failures[r] = self.failures.get(r, 0) + 1
            if self.reference:
                found = unit_mismatches(u, out)
                self.mismatch_count += len(found)
                self.mismatches += found[
                    : max(0, MISMATCHES_KEPT - len(self.mismatches))
                ]

    def one(self, lane, u):
        """Run one unit. In reference mode a failure that is not a content difference (time,
        limits, a crash) is a fault of the checking side, never a recorded mismatch."""
        info = {}
        if u["shape"] == "session":
            out = runner.run_session(
                lane, u["package"], u["steps"], self.extra, self.limits, info
            )
            if self.reference and any(info.get("reasons", [])):
                raise Fault(
                    f"the reference failed in session {u['id']}: {info['reasons']}"
                )
            return out, info
        try:
            out = runner.run_package(lane, u["package"], self.extra, self.limits, info)
            self.note_package(False)
            return out, info
        except runner.RunFailed as e:
            if self.reference:
                raise Fault(f"the reference failed on {u['id']}: {e}") from e
            self.note_package(str(e) == "over the time limit")
            info["reason"] = str(e)
            return None, info

    def lane_work(self, lane, work):
        """Take units until none is left. An error of this program, rather than a failed run
        of the submission, stops the lane and is reported as a fault of the grading."""
        try:
            self._lane_work(lane, work)
        except Exception:  # noqa: BLE001 - reported by run_all as a fault
            self.faults.append(traceback.format_exc())

    def _lane_work(self, lane, work):
        uid = runner.lane_user(lane).pw_uid
        while not self.faults:
            try:
                u = work.get_nowait()
            except queue.Empty:
                return
            if self.breaker:
                self.not_run[u["id"]] = "breaker"
                self.note(u, None, {})
                continue
            if time.monotonic() > self.deadline:
                self.past_deadline = True
                self.not_run[u["id"]] = "deadline"
                continue
            out, info = self.one(lane, u)
            self.note(u, out, info)
            if self.still_open:
                remove_owned(self.still_open, uid)

    def timing(self):
        return {
            shape: {
                "count": len(xs),
                "max": round(max(xs), 3) if xs else 0.0,
                "p99": round(_percentile(xs, 0.99), 3),
            }
            for shape, xs in self.seconds.items()
        }


def run_all(units, extra, limits, still_open, reference=False):
    run = Run(
        extra,
        limits,
        still_open,
        time.monotonic() + GRADING_SECONDS,
        reference,
    )
    for members in schedule(units):
        work = queue.Queue()
        for u in members:
            work.put(u)
        threads = [
            threading.Thread(target=run.lane_work, args=(lane, work), daemon=True)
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
    exact_diags = sum(t["tiers"]["column"] for t in families.values())
    if graded != fixed["graded_units"] or clean != fixed["clean"]:
        raise Fault("the tally does not match the fixed unit counts")
    checks = fixed["graded_units"] + fixed["clean"]
    return {
        "score_raw": (graded_exact + clean_passed) / checks,
        "score_raw_definition": (
            "checks (changed packages, clean packages and session checks) whose reported "
            "diagnostics equal the expected ones exactly (all five fields, nothing extra; "
            "nothing at all for a clean one), over all checks; failed runs count as not equal"
        ),
        "score_raw_graded": graded_exact / fixed["graded_units"],
        "score_raw_diagnostics": exact_diags / fixed["diagnostics"],
        "checks": checks,
        "graded_units": fixed["graded_units"],
        "graded_units_exact": graded_exact,
        "clean_units": fixed["clean"],
        "clean_units_passed": clean_passed,
        "diagnostics_expected": fixed["diagnostics"],
        "diagnostics_exact": exact_diags,
        "formula": score.FORMULA,
        "formula_version": score.FORMULA_VERSION,
        "reward": rew,
        "weights": score.WEIGHTS,
        "tier_credit": dict(score.TIERS),
        "kind_line_window": score.KIND_LINE_WINDOW,
        "false_report_charge": score.FALSE_REPORT_CHARGE,
        "false_report_rule": (
            "an unmatched report that would match an already matched expected diagnostic at "
            "tier t costs 1 - credit(t), any other costs the charge; a failed run of a clean "
            "check costs one charge; per check the largest charges are counted, at most "
            f"{score.BASE_CAP} + expected diagnostics of the check"
        ),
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
                "charge": round(t["charge"], 6),
                "tiers": t["tiers"],
                "false_reports": t["false_reports"],
                "charged_false_reports": t["charged_false_reports"],
                "clean_units": t["clean_units"],
                "clean_units_passed": t["clean_units_passed"],
                "clean_units_failed": t["clean_units_failed"],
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
        "score_raw_graded": raw["score_raw_graded"],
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
        manifest = read_manifest()
        check_transfer(manifest)
        delivered = settle_tree(manifest)
        still_open = close_shared_dirs()
        try:
            free = os.statvfs(runner.RUNS)
            runner.MONITOR.set_disk_floor(
                max(1 << 30, free.f_bavail * free.f_frsize - LANES * DISK_PER_LANE)
            )
        except OSError:
            pass
        writes_results = preflight()
        reference, extra, limits = choose_mode(delivered)
        program = delivered and program_present()
        notes = {
            "outputs_secured": secured and not writes_results,
            "shared_paths_left_open": still_open[:50],
            "delivered_files": len(manifest["files"]),
            "delivered_bytes": manifest["bytes"],
        }
        extra_files = {}
        if program:
            started = time.monotonic()
            run = run_all(units, extra, limits, still_open, reference)
            families = run.families
            notes.update(
                {
                    "grading_seconds": round(time.monotonic() - started, 1),
                    "not_run_after_timeouts": sorted(
                        k for k, v in run.not_run.items() if v == "breaker"
                    )[:50],
                    "not_run_count": len(run.not_run),
                    "failure_reasons": run.failures,
                    "timing": run.timing(),
                }
            )
            if reference:
                extra_files["reference-mismatches.json"] = {
                    "count": run.mismatch_count,
                    "units": run.mismatches,
                }
        else:
            families = tally(units, {})
            notes["why_no_runs"] = (
                "no /app/rebuild folder" if not delivered else "no program at the path"
            )
        left = sum(runner.clean_lane(lane) for lane in range(LANES))
        if left and (writes_results or not secured):
            raise Fault("processes of the submission outlived the grading")
        rew = write_results(families, fixed, reference, program, notes, extra_files)
        print(f"reward {rew:.6f}")
        return 0
    except Exception:  # noqa: BLE001 - any fault here is the checking side's, never a score
        traceback.print_exc()
        print("checking fault: no reward written", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
