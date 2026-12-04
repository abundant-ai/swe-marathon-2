"""Runs tests/verify.py for real on this machine, without Docker: the real judge and seat host
(built natively), the staged sign-off set, and a given module. Used to check the reference AI
reaches 1.0 and the starting module 0 before packaging.

Usage: python3 -I checks/local_signoff.py MODULE.wasm --judge JUDGE --host SEAT_HOST
           --house DIR_WITH_l1..l5.wasm [--lanes N] [--out DIR]

The private set is read from tests/private (staged by scripts/package.py); the house modules
from --house, since the verifier image builds them itself.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("module")
    ap.add_argument("--judge", required=True)
    ap.add_argument("--host", required=True)
    ap.add_argument("--house", required=True)
    ap.add_argument("--lanes", type=int, default=2)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    root = Path(tempfile.mkdtemp(prefix="vf-local-"))
    try:
        private = root / "private"
        shutil.copytree(
            TASK / "tests" / "private", private, ignore=shutil.ignore_patterns("house")
        )
        (private / "house").mkdir()
        for level in range(1, 6):
            shutil.copyfile(
                Path(a.house) / f"l{level}.wasm", private / "house" / f"l{level}.wasm"
            )
        spec = importlib.util.spec_from_file_location(
            "verify_local", TASK / "tests" / "verify.py"
        )
        v = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(v)
        v.PRIVATE = str(private)
        v.JUDGE = str(Path(a.judge).resolve())
        v.HOST = str(Path(a.host).resolve())
        v.MODULE = str(root / "app" / "bot.wasm")
        v.RECEIPT = str(root / "receipt.json")
        v.LOGS = str(Path(a.out).resolve() if a.out else root / "logs")
        v.WORK_ROOT = str(root / "work")
        v.run_as = dict
        v.machine_cpus = lambda: a.lanes * 4 // 3 + 1
        os.makedirs(v.WORK_ROOT)
        os.makedirs(root / "app")
        if a.module != "-":
            shutil.copyfile(a.module, v.MODULE)
            data = Path(v.MODULE).read_bytes()
            receipt = {
                "delivered": True,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        else:
            receipt = {"delivered": False}
        Path(v.RECEIPT).write_text(json.dumps(receipt))
        status = v.main()
        logs = Path(v.LOGS)
        metrics = json.loads((logs / "metrics.json").read_text())
        raw = (
            json.loads((logs / "score_raw.json").read_text())
            if (logs / "score_raw.json").exists()
            else None
        )
        summary = {
            "status": status,
            "reward": metrics.get("reward"),
            "score_raw": raw and raw["score_raw"],
            "components": raw and raw["components"],
            "seconds": metrics.get("seconds"),
            "checker_fault": metrics.get("checker_fault"),
            "bot_fuel_max": max(
                (
                    g.get("bot", {}).get("turn_fuel_max", 0)
                    for g in metrics.get("games", [])
                ),
                default=0,
            ),
            "bot_traps": sum(
                g.get("bot", {}).get("trapped", 0)
                + g.get("bot", {}).get("out_of_fuel", 0)
                for g in metrics.get("games", [])
            ),
        }
        print(json.dumps(summary, indent=1))
        if status == 0:
            # score_raw.json exists and agrees with reward.txt and with the formula, recomputed
            # here from its own counts.
            reward = float((logs / "reward.txt").read_text())
            assert raw is not None, "score_raw.json is missing"
            assert abs(raw["reward"] - reward) < 1e-12
            m, b = raw["components"]["matches"], raw["components"]["book"]
            assert (
                abs(
                    raw["score_raw"]
                    - (m["points"] + b["sound"]) / (m["games"] + b["positions"])
                )
                < 1e-12
            )
            weights = {"1": 0.02, "2": 0.04, "3": 0.04, "4": 0.32, "5": 0.58}
            again = 0.9 * sum(
                weights[k] * v["points"] / v["games"] for k, v in m["per_level"].items()
            )
            again += 0.1 * sum(
                0.5 * v["sound"] / v["positions"] for v in b["per_kind"].values()
            )
            assert abs(again - reward) < 1e-12, (again, reward)
            print("score_raw.json matches reward.txt and the formula")
        return status
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
