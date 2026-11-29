#!/usr/bin/env python3
"""Regenerate all decks (gen.py, gen_th.py) and write cases.jsonl (ids f_th_<deck>)."""
import json
from pathlib import Path

import gen
import gen_th

HERE = Path(__file__).resolve().parent
# cases needing more than one job: deck -> (inputs, steps)
SPECIAL = {
    "th_cavity_vfread": (["th_cavity_open.inp", "th_cavity_vfread.inp"],
                         [{"job": "th_cavity_open"}, {"copy": ["th_cavity_open.vwf", "prev.vwf"]},
                          {"job": "th_cavity_vfread"}]),
}
EXTRA = sorted(p.stem for p in HERE.glob("x_*.inp"))  # hand-written decks

lines = []
for d in gen.DECKS + gen_th.DECKS + EXTRA:
    inputs, steps = SPECIAL.get(d, ([f"{d}.inp"], [{"job": d}]))
    lines.append(json.dumps({"id": f"f_th_{d}", "family": "thermal", "inputs": inputs,
                             "steps": steps}))
(HERE / "cases.jsonl").write_text("\n".join(lines) + "\n")
print(len(lines), "cases")
