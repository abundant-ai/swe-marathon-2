"""Image build check of the sign-off path, run once while the checking image is built: as the run
user, compile house level 1 and a large generated module (about 9 MB of code) with
`seat-host --compile`, then let the judge play one game between the two compiled modules on a
sign-off map. Both seats must load and run without a trap, a host exit or a wall-time limit.
The compile times are printed; they are not judged here, since the machine that builds the
image may be busier than the one that signs off.

Usage: python3 -I -B smoke.py MAP
"""

import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bigmodule

LIB = "/usr/local/lib/veinfront"
ROOT = "/srv/veinfront-signoff"


def as_run_user(cmd, cwd, pw):
    return subprocess.run(
        cmd,
        cwd=cwd,
        env={"PATH": "/usr/bin:/bin"},
        user=pw.pw_uid,
        group=pw.pw_gid,
        extra_groups=[],
        capture_output=True,
        timeout=900,
        check=False,
    )


def main():
    pw = pwd.getpwnam("vfrun")
    work = tempfile.mkdtemp(prefix="smoke-", dir=ROOT)
    try:
        os.chown(work, pw.pw_uid, pw.pw_gid)
        os.chmod(work, 0o755)
        shutil.copyfile(sys.argv[1], os.path.join(work, "map.map"))
        shutil.copyfile("/tests/private/house/l1.wasm", os.path.join(work, "l1.wasm"))
        bigmodule.write(os.path.join(work, "big.wasm"), 20000)
        for n in ("l1", "big"):
            src = os.path.join(work, f"{n}.wasm")
            t0 = time.monotonic()
            r = as_run_user(
                [f"{LIB}/seat-host", "--compile", f"{work}/{n}.cwasm", src], work, pw
            )
            print(
                f"compiled {n}: {os.path.getsize(src)} bytes in {time.monotonic() - t0:.2f} s, "
                f"status {r.returncode}"
            )
            if r.returncode != 0:
                print(r.stderr.decode(errors="replace")[-600:], file=sys.stderr)
                return 1
        r = as_run_user(
            [
                f"{LIB}/judge",
                "play",
                "--map",
                f"{work}/map.map",
                "--seat0",
                f"{work}/big.cwasm",
                "--seat1",
                f"{work}/l1.cwasm",
                "--seed",
                "1",
                "--host",
                f"{LIB}/seat-host",
                "--precompiled",
            ],
            work,
            pw,
        )
        res = json.loads(r.stdout.decode().strip().splitlines()[-1])
        print("game as the run user:", res)
        for s in res["seats"]:
            if (
                s["not_loaded"]
                or s["trapped"]
                or s["host_exits"]
                or s["wall_limit"]
                or s["over_budget"]
            ):
                return 1
        return 0 if r.returncode == 0 else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
