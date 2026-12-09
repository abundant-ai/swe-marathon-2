"""Run every measured schedule of the kit through a model build; exit 1 on any difference.

Usage: python3 -I kit_check.py ARCHSIM KIT_DIR   (wr2kit and card.py beside this file)
"""

import glob
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import wr2kit
from card import card


def main(exe: str, kit: str) -> int:
    cards, expect = [], []
    for path in sorted(glob.glob(os.path.join(kit, "kernels", "*.json"))):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        for m in doc["measured"]:
            _, _, plan = wr2kit.check(doc["kernel"], m["schedule"])
            cards.append(card(plan))
            expect.append(m["cycles"])
    out = subprocess.run(
        [exe], input="".join(cards), capture_output=True, text=True, check=True
    ).stdout.split()
    wrong = sum(1 for got, want in zip(out, expect) if got != str(want))
    print(f"{len(expect) - wrong} of {len(expect)} kit measurements reproduced")
    return 1 if wrong or len(out) != len(expect) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
