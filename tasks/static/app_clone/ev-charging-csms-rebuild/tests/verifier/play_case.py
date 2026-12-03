"""Plays one program in its own process: python3 -I play_case.py JOB.json OUT.json

JOB holds the program, the lane's ports and user, the service folder, the case folder, the seed and the wall cap.
OUT receives the transcript and the facts of the run. A hang here costs this program only.
"""

import json
import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glab


def stop(signum, frame):
    for svc in list(glab.LIVE):
        try:
            svc.stop()
        except Exception:  # noqa: BLE001, S110 (stopping on a signal: nothing else can be done)
            pass
    os._exit(128 + signum)


def main():
    os.umask(0o077)
    glab.become_subreaper()
    with open(sys.argv[1], encoding="utf-8") as h:
        job = json.load(h)
    signal.signal(signal.SIGTERM, stop)
    out = glab.run_program(
        job["app"],
        job["program"],
        job["case_dir"],
        tuple(job["ports"]),
        seed=job["seed"],
        user=job.get("user"),
        cap=job["cap"],
        path=job.get("path"),
        data_name=job.get("data_name", "data"),
    )
    tmp = sys.argv[2] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as h:
        json.dump(out, h)
    os.replace(tmp, sys.argv[2])
    return 0


if __name__ == "__main__":
    sys.exit(main())
