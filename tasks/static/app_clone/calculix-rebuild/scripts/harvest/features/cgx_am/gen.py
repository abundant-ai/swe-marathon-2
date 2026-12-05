#!/usr/bin/env python3
"""Generate the cgx_am cases: one .fbl command file per case plus cases.jsonl.

    python3 gen.py            (run from anywhere; writes next to this file)

Each entry in CASES is (name, inputs, commands, pre) where `pre` lists ccx jobs run before
cgx (their .frd/.dat are then read by the command file). The command file always ends with
`quit`; ids get the prefix f_xa_.
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = []


def case(name, inputs, cmds, pre=()):
    CASES.append((name, list(inputs), cmds.strip("\n"), list(pre)))


from cases_geo import add as add_geo      # noqa: E402
from cases_mesh import add as add_mesh    # noqa: E402
from cases_post import add as add_post    # noqa: E402
from cases_ctrl import add as add_ctrl    # noqa: E402

for f in (add_geo, add_mesh, add_post, add_ctrl):
    f(case)


def main():
    rows = []
    for name, inputs, cmds, pre in CASES:
        cid = f"f_xa_{name}"
        fbl = f"{cid}.fbl"
        body = cmds.rstrip() + "\n"
        if not body.rstrip().endswith("quit"):
            body += "quit\n"
        (HERE / fbl).write_text(body)
        steps = [{"job": j} for j in pre] + [{"cgx": fbl}]
        rows.append({"id": cid, "family": "cgx_am", "inputs": inputs + [fbl], "steps": steps})
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "duplicate ids"
    with open(HERE / "cases.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(f"{len(rows)} cases")


if __name__ == "__main__":
    main()
