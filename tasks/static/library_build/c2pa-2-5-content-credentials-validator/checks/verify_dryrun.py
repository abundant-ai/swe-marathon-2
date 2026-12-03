"""Run tests/verify.py's own code paths without containers or root: the user switch, ownership changes and process
sweeps are replaced by no-ops, paths point into a temporary folder, and a subset of the staged private cases is used.

Run: python checks/verify_dryrun.py SUBMISSION_DIR [N_CASES]
SUBMISSION_DIR is a validator folder (for example solution/validator, or environment/validator for the empty start).
"""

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


def main():
    sub = os.path.abspath(sys.argv[1])
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    tmp = tempfile.mkdtemp(prefix="c2pav-dry-")
    priv = os.path.join(tmp, "private")
    os.makedirs(os.path.join(priv, "cases"))
    src = os.path.join(TASK, "tests", "private")
    cases = json.load(open(os.path.join(src, "index.json")))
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
    json.dump(pick, open(os.path.join(priv, "index.json"), "w"))
    shutil.copytree(sub, os.path.join(tmp, "app", "validator"))
    me = pwd.getpwuid(os.getuid()).pw_name
    verify.SUBMITTED = os.path.join(tmp, "app", "validator")
    verify.LISTING = os.path.join(tmp, "listing.json")
    verify.PRIVATE = priv
    verify.WORK = os.path.join(tmp, "work")
    verify.APP = os.path.join(tmp, "work", "app")
    verify.RUNS = os.path.join(tmp, "work", "runs")
    verify.LOGS = os.path.join(tmp, "logs", "verifier")
    verify.RUN_USER = me
    verify.lock_down_logs = lambda: os.makedirs(verify.LOGS, exist_ok=True)
    verify.chown_tree = lambda root, uid, gid: None
    verify.LIMITER = "import os, sys; os.execv(sys.argv[2], sys.argv[2:])"
    verify.kill_user_processes = lambda uid: None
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

    def build(env):
        env = dict(env, PATH=env_path)
        return orig_build(env)

    verify.build = build
    orig_run_case = verify.run_case

    def run_case(i, case, env, deadline):
        return orig_run_case(i, case, dict(env, PATH=env_path), deadline)

    verify.run_case = run_case
    verify.main()
    m = json.load(open(os.path.join(verify.LOGS, "metrics.json")))
    reward = open(os.path.join(verify.LOGS, "reward.txt")).read().strip()
    print(
        "reward",
        reward,
        "build",
        m["build"].get("ok"),
        "statuses",
        m.get("statuses"),
        "families",
        m.get("families"),
    )
    shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
