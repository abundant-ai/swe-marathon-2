"""Run a bounded root-owned access and UID-cleanup smoke in an idle exact SDK image."""

import argparse
import grp
import os
import pwd
import subprocess
import sys
from pathlib import Path

PYTHON = "/usr/local/bin/python3"


def probe_access(user, extra_groups, readable, protected):
    script = (
        "import os,sys\n"
        "k=int(sys.argv[1]); paths=sys.argv[2:]\n"
        "raise SystemExit(0 if all(os.access(p,os.R_OK) for p in paths[:k]) "
        "and not any(os.access(p,os.R_OK) for p in paths[k:]) else 1)"
    )
    entry = pwd.getpwnam(user)
    subprocess.run(
        [PYTHON, "-I", "-S", "-c", script, str(len(readable)), *readable, *protected],
        user=entry.pw_uid,
        group=entry.pw_gid,
        extra_groups=extra_groups,
        timeout=3,
        check=True,
        cwd="/",
        env={},
        stdin=subprocess.DEVNULL,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", choices=["agent", "grader"])
    image = parser.parse_args().image
    if sys.platform != "linux" or os.geteuid() != 0:
        raise SystemExit("Run as root inside a fresh, disposable SDK Linux image.")
    shared = Path("/app/staging")
    assert {path.name for path in (shared / "bin").iterdir()} == {"stagectl"}
    assert not (shared / "cell").exists()
    assert os.access("/app/PR-RULES.md", os.R_OK)
    if image == "agent":
        assert not Path("/tests").exists()
        assert os.access("/usr/local/bin/worker-serve", os.X_OK)
        sys.path.insert(0, "/usr/local/lib/handover")
        users = ["dev"]
        probe_access(
            "dev",
            [],
            ["/app/sdk", "/app/staging/limits.json"],
            ["/usr/local/lib/handover/agent-handover"],
        )
    else:
        sys.path.insert(0, "/tests/verifier")
        users = ["mig1", "mig2", "svc1", "svc2"]
        for user in users:
            agent = user.startswith("mig")
            allowed = (
                ["/app/sdk", "/app/staging/limits.json", "/tests/starter/agent"]
                if agent
                else []
            )
            hidden = [
                "/tests/verify.py",
                "/tests/verifier/cellrun.py",
                "/tests/verifier/harness.py",
                "/tests/private",
            ]
            if not agent:
                hidden += [
                    "/app/sdk",
                    "/app/staging/limits.json",
                    "/tests/starter/agent",
                ]
            probe_access(
                user, [grp.getgrnam("agents").gr_gid] if agent else [], allowed, hidden
            )
    import lane_processes

    for user in users:
        entry = pwd.getpwnam(user)
        uid = entry.pw_uid
        # Never send a signal if this image is in use by anything else.
        if lane_processes.groups(uid):
            raise SystemExit(f"{user} is already active; use a fresh container.")
        child = subprocess.Popen(
            [PYTHON, "-I", "-S", "-c", "import time; time.sleep(20)"],
            user=uid,
            group=entry.pw_gid,
            extra_groups=[],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd="/",
            env={},
        )
        try:
            assert lane_processes.groups(uid) == [child.pid]
            lane_processes.clear(uid)
            assert not lane_processes.groups(uid)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=2)
    print(
        f"{image}: staging, read permissions and {len(users)} UID cleanup checks passed"
    )


if __name__ == "__main__":
    main()
