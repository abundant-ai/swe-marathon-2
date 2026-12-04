"""Run tests/verify.py's own code paths without containers or root.

The collect step prepares a copy of the submission and writes its record; then verify.py reads the record, checks the
arrival, copies the listed files, builds and runs the submission on a subset of the staged private cases, and scores
it. The user switches, ownership changes, process sweeps, the isolation probe, the locking of /tests and the clearing
of shared temporary folders are replaced by no-ops (they need root and /proc), and every path points into a temporary
folder.

Run: python3 checks/verify_dryrun.py SUBMISSION_DIR [N_CASES]
     python3 checks/verify_dryrun.py --suite [N_CASES]
SUBMISSION_DIR is a validator folder (for example solution/validator, or environment/validator for the empty start).
The suite runs: the reference, the empty start, the reference with a build.sh that has no interpreter line and uses
bash-only syntax, a validator that prints one huge label on many entries, a record that lists files whose folder never
arrived (no reward may be written), an empty folder (reward 0), and checks that every code in the expected reports and
the examples is in tests/verifier/codes.txt.
"""

import glob
import importlib.machinery
import importlib.util
import json
import os
import pwd
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(TASK, "tests"))

import verify

REAL_POPEN = verify.subprocess.Popen


def load_collect():
    path = os.path.join(TASK, "environment", "collect", "validator-collect")
    loader = importlib.machinery.SourceFileLoader("validator_collect", path)
    spec = importlib.util.spec_from_loader("validator_collect", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def popen(argv, **kw):
    for k in ("user", "group", "extra_groups"):
        kw.pop(k, None)
    argv = [sys.executable if a == "/usr/local/bin/python3" else a for a in argv]
    return REAL_POPEN(argv, **kw)


def dry_run(sub, n, after_collect=None):
    """(outcome, reward, metrics): outcome is 'reward' or 'setup error: ...'."""
    tmp = tempfile.mkdtemp(prefix="c2pav-dry-")
    try:
        priv = os.path.join(tmp, "private")
        os.makedirs(os.path.join(priv, "cases"))
        src = os.path.join(TASK, "tests", "private")
        with open(os.path.join(src, "index.json")) as f:
            cases = json.load(f)
        by_fam = {}
        for c in cases:
            by_fam.setdefault(c["family"], []).append(c)
        pick = []
        for fam in sorted(by_fam):
            pick += by_fam[fam][: max(1, n // len(by_fam))]
        for c in pick:
            shutil.copytree(
                os.path.join(src, "cases", c["id"]),
                os.path.join(priv, "cases", c["id"]),
            )
        with open(os.path.join(priv, "index.json"), "w") as f:
            json.dump(pick, f)
        os.makedirs(os.path.join(tmp, "app"))
        if sub is not None:
            shutil.copytree(sub, os.path.join(tmp, "app", "validator"))
        collect = load_collect()
        collect.ROOT = os.path.join(tmp, "app", "validator")
        collect.OUT_DIR = os.path.join(tmp, "collect")
        collect.ARTIFACTS = os.path.join(tmp, "logs-artifacts")
        collect.stop_session_processes = lambda: 0
        collect.main()
        if after_collect:
            after_collect(collect.ROOT)
        me = pwd.getpwuid(os.getuid()).pw_name
        verify.SUBMITTED = collect.ROOT
        verify.COLLECT_DIR = collect.OUT_DIR
        verify.LISTING = os.path.join(collect.OUT_DIR, "listing.json")
        verify.PRIVATE = priv
        verify.TESTS = tmp
        verify.WORK = os.path.join(tmp, "work")
        verify.APP = os.path.join(tmp, "work", "app")
        verify.RUNS = os.path.join(tmp, "work", "runs")
        verify.RESERVE = os.path.join(tmp, "work", "reserve")
        verify.RESERVE_BYTES = 1 << 20
        verify.LOGS = os.path.join(tmp, "logs", "verifier")
        verify.BUILD_USER = me
        verify.LANE_USERS = (me, me, me)
        verify.lock_down_logs = lambda: os.makedirs(verify.LOGS, exist_ok=True)
        verify.lock_down_inputs = lambda: None
        verify.probe_isolation = lambda metrics: metrics.__setitem__(
            "isolation", "not probed in the dry run"
        )
        verify.chown_tree = lambda root, uid, gid: None
        verify.LIMITER = "import os, sys; os.execv(sys.argv[3], sys.argv[3:])"
        verify.kill_user_processes = lambda user: None
        verify.clear_shared_tmp = lambda user: None
        verify.subprocess.Popen = popen
        env_path = os.path.dirname(sys.executable) + ":/usr/bin:/bin"
        orig_build, orig_run_case = verify.build, verify.run_case
        verify.build = lambda env: orig_build(dict(env, PATH=env_path))
        verify.run_case = lambda i, case, env, deadline, lanes: orig_run_case(
            i, case, dict(env, PATH=env_path), deadline, lanes
        )
        try:
            verify.main()
            outcome = "reward"
        except verify.SetupError as e:
            outcome = f"setup error: {e}"
        finally:
            verify.build, verify.run_case = orig_build, orig_run_case
        reward, metrics = None, None
        if os.path.exists(os.path.join(verify.LOGS, "reward.txt")):
            with open(os.path.join(verify.LOGS, "reward.txt")) as f:
                reward = float(f.read())
            with open(os.path.join(verify.LOGS, "metrics.json")) as f:
                metrics = json.load(f)
        return outcome, reward, metrics
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def bash_only(tmp):
    """The reference with a build.sh that has no interpreter line and uses syntax only bash accepts."""
    d = os.path.join(tmp, "bash-only")
    shutil.copytree(
        os.path.join(TASK, "solution", "validator"),
        d,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    with open(os.path.join(d, "build.sh"), "w") as f:
        f.write(
            "set -euo pipefail\n"
            "parts=(bin/c2pav run.py)\n"
            '[[ -f "${parts[0]}" ]] && chmod +x "${parts[0]}"\n'
            "python3 -I -c \"import sys; sys.path.insert(0, '.'); import c2pav.report\" | cat\n"
        )
    return d


HOSTILE = """import json, sys
label = "L" * (4 * 1024 * 1024)
fail = [{"code": "assertion.hashedURI.mismatch", "url": f"self#jumbf=/c2pa/{label[:8]}/u{i}"} for i in range(50000)]
m = {"label": label, "validationResults": {"success": [], "informational": [], "failure": fail}}
json.dump({"crjson": {"manifests": [m]}, "states": {label: "Rejected"},
           "asset": {"activeManifest": label, "verdict": "Invalid"}}, sys.stdout)
"""


def hostile_label(tmp):
    """A validator that prints one 4 MB manifest label with 50,000 failure entries."""
    d = os.path.join(tmp, "hostile")
    os.makedirs(os.path.join(d, "bin"))
    with open(os.path.join(d, "build.sh"), "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    with open(os.path.join(d, "hostile.py"), "w") as f:
        f.write(HOSTILE)
    with open(os.path.join(d, "bin", "c2pav"), "w") as f:
        f.write('#!/bin/sh\nexec python3 -I "${0%/*}/../hostile.py" "$@"\n')
    os.chmod(os.path.join(d, "bin", "c2pav"), 0o755)
    return d


def codes_check():
    with open(os.path.join(TASK, "tests", "verifier", "codes.txt")) as f:
        codes = {x.strip() for x in f if x.strip()}
    paths = glob.glob(os.path.join(TASK, "tests", "private", "cases", "*", "gold.json"))
    paths += glob.glob(
        os.path.join(TASK, "environment", "examples", "*", "expected.json")
    )
    unknown = set()
    for p in paths:
        with open(p) as f:
            r = json.load(f)
        for m in r["crjson"]["manifests"]:
            for cat in ("success", "informational", "failure"):
                unknown |= {e["code"] for e in m["validationResults"][cat]} - codes
            for d in m.get("ingredientDeltas", []):
                for cat in ("success", "informational", "failure"):
                    unknown |= {e["code"] for e in d["validationDeltas"][cat]} - codes
    return len(paths), sorted(unknown)


def suite(n):
    os.chown = lambda *a, **k: None
    os.geteuid = lambda: 0
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        empty_dir = os.path.join(tmp, "empty-folder")
        os.makedirs(empty_dir)
        cases = [
            (
                "reference",
                os.path.join(TASK, "solution", "validator"),
                None,
                lambda o, r, m: o == "reward" and r == 1.0,
            ),
            (
                "empty start",
                os.path.join(TASK, "environment", "validator"),
                None,
                lambda o, r, m: o == "reward" and r == 0.0,
            ),
            (
                "build.sh without '#!', bash-only syntax",
                bash_only(tmp),
                None,
                lambda o, r, m: (
                    o == "reward"
                    and r == 1.0
                    and m["build"]["command"] == "bash build.sh"
                ),
            ),
            (
                "one 4 MB label on 50,000 entries",
                hostile_label(tmp),
                None,
                lambda o, r, m: o == "reward" and r == 0.0,
            ),
            (
                "files listed, folder never arrived",
                os.path.join(TASK, "solution", "validator"),
                lambda root: shutil.rmtree(root),
                lambda o, r, m: o.startswith("setup error") and r is None,
            ),
            (
                "empty folder",
                empty_dir,
                None,
                lambda o, r, m: (
                    o == "reward" and r == 0.0 and m.get("submission") == "empty"
                ),
            ),
        ]
        for name, sub, after, expect in cases:
            outcome, reward, metrics = dry_run(sub, n, after)
            ok = expect(outcome, reward, metrics)
            bad += not ok
            size = len(json.dumps(metrics)) if metrics else 0
            print(
                f"{'ok ' if ok else 'BAD'} {name}: {outcome}, reward {reward}, metrics {size} bytes"
                + (
                    f", build {metrics.get('build', {}) and metrics['build'].get('command')}"
                    if metrics
                    else ""
                )
            )
    n_reports, unknown = codes_check()
    ok = not unknown
    bad += not ok
    print(
        f"{'ok ' if ok else 'BAD'} every code of {n_reports} expected reports is in codes.txt"
        + (f": unknown {unknown}" if unknown else "")
    )
    return 1 if bad else 0


def main():
    if sys.argv[1] == "--suite":
        return suite(int(sys.argv[2]) if len(sys.argv) > 2 else 12)
    os.chown = lambda *a, **k: None
    os.geteuid = lambda: 0
    outcome, reward, m = dry_run(
        os.path.abspath(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 30
    )
    print(
        outcome,
        "reward",
        reward,
        "build",
        (m or {}).get("build", {}).get("ok"),
        "statuses",
        (m or {}).get("statuses"),
        "families",
        (m or {}).get("families"),
        "exact",
        (m or {}).get("exact_assets"),
        "seconds_max",
        (m or {}).get("seconds_max"),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
