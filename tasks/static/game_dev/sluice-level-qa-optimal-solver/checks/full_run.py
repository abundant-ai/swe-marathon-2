"""Runs tests/verify.py locally on the staged release set (tests/private) for several modules,
with two lanes, and prints each reward, the family values and the wall time.

Usage: full_run.py HOST REPLAY NAME=MODULE.wasm [NAME=MODULE.wasm ...]   (MODULE may be `none`)
"""

import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verify_dryrun import load_verify

PRIVATE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "tests", "private"
)


def main():
    host, replay = sys.argv[1], sys.argv[2]
    os.cpu_count = lambda: 3  # two lanes
    for arg in sys.argv[3:]:
        name, module = arg.split("=", 1)
        logs = tempfile.mkdtemp(prefix="sluice-full-")
        module = os.path.join(logs, "absent.wasm") if module == "none" else module
        v = load_verify(PRIVATE, host, replay, logs, module)
        t = time.time()
        code = v.main()
        with open(os.path.join(logs, "metrics.json")) as f:
            m = json.load(f)
        print(
            json.dumps(
                {
                    "module": name,
                    "exit": code,
                    "reward": m.get("reward"),
                    "families": m.get("family_values"),
                    "exact": m.get("exact_par_share"),
                    "fuel": m.get("fuel"),
                    "secs": round(time.time() - t, 1),
                    "error": m.get("evaluation_error"),
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
