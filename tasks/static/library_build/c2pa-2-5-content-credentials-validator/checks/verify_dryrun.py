"""Run tests/verify.py's own code paths without containers or root.

The collect step prepares a copy of the submission and writes its record; then verify.py reads the record, checks the
arrival, copies the listed files, builds and runs the submission on a subset of the staged private cases, and scores
it. The user switches, ownership changes, process sweeps and the clearing of shared temporary folders are replaced by
no-ops (they need root and /proc), and every path points into a temporary folder.

Run: python3 checks/verify_dryrun.py SUBMISSION_DIR [N_CASES]
SUBMISSION_DIR is a validator folder (for example solution/validator, or environment/validator for the empty start).
"""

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

import verify  # noqa: E402


def load_collect():
    path = os.path.join(TASK, "environment", "collect", "validator-collect")
    loader = importlib.machinery.SourceFileLoader("validator_collect", path)
    spec = importlib.util.spec_from_loader("validator_collect", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def main():
    sub = os.path.abspath(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    tmp = tempfile.mkdtemp(prefix="c2pav-dry-")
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
            os.path.join(src, "cases", c["id"]), os.path.join(priv, "cases", c["id"])
        )
    with open(os.path.join(priv, "index.json"), "w") as f:
        json.dump(pick, f)
    shutil.copytree(sub, os.path.join(tmp, "app", "validator"))
    collect = load_collect()
    collect.ROOT = os.path.join(tmp, "app", "validator")
    collect.OUT_DIR = os.path.join(tmp, "collect")
    collect.stop_session_processes = lambda: 0
    collect.main()
    me = pwd.getpwuid(os.getuid()).pw_name
    verify.SUBMITTED = collect.ROOT
    verify.LISTING = os.path.join(collect.OUT_DIR, "listing.json")
    verify.PRIVATE = priv
    verify.WORK = os.path.join(tmp, "work")
    verify.APP = os.path.join(tmp, "work", "app")
    verify.RUNS = os.path.join(tmp, "work", "runs")
    verify.RESERVE = os.path.join(tmp, "work", "reserve")
    verify.RESERVE_BYTES = 1 << 20
    verify.LOGS = os.path.join(tmp, "logs", "verifier")
    verify.BUILD_USER = me
    verify.LANE_USERS = (me, me, me)
    verify.lock_down_logs = lambda: os.makedirs(verify.LOGS, exist_ok=True)
    verify.chown_tree = lambda root, uid, gid: None
    verify.LIMITER = "import os, sys; os.execv(sys.argv[3], sys.argv[3:])"
    verify.kill_user_processes = lambda user: None
    verify.clear_shared_tmp = lambda user: None
    os.chown = lambda *a, **k: None
    real_popen = verify.subprocess.Popen

    def popen(argv, **kw):
        for k in ("user", "group", "extra_groups"):
            kw.pop(k, None)
        argv = [sys.executable if a == "/usr/local/bin/python3" else a for a in argv]
        return real_popen(argv, **kw)

    verify.subprocess.Popen = popen
    os.geteuid = lambda: 0
    env_path = os.path.dirname(sys.executable) + ":/usr/bin:/bin"
    orig_build = verify.build
    verify.build = lambda env: orig_build(dict(env, PATH=env_path))
    orig_run_case = verify.run_case
    verify.run_case = lambda i, case, env, deadline, lanes: orig_run_case(
        i, case, dict(env, PATH=env_path), deadline, lanes
    )
    verify.main()
    with open(os.path.join(verify.LOGS, "metrics.json")) as f:
        m = json.load(f)
    with open(os.path.join(verify.LOGS, "reward.txt")) as f:
        reward = f.read().strip()
    print(
        "reward",
        reward,
        "build",
        m.get("build", {}).get("ok"),
        "statuses",
        m.get("statuses"),
        "families",
        m.get("families"),
        "exact",
        m.get("exact_assets"),
        "seconds_max",
        m.get("seconds_max"),
    )
    shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
