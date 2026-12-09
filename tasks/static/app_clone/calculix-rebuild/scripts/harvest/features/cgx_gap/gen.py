#!/usr/bin/env python3
"""Generate the cgx_gap cases (prefix xg_): cgx batch cases aimed at cgx code that the graded
batch cases and scripted GUI sessions leave unexecuted (GAPS.md, uncovered_lines.json).

    python3 gen.py            # writes cases/xg_*.fbl (+ per-case data files) and cases.jsonl

Each area module gen_<area>.py has add(case). case(name, fbl, inputs=(), files=None, steps=None):
  name    case id without the xg_ prefix
  fbl     the command file text (cases/xg_<name>.fbl)
  inputs  shared files from inputs/ (cant.frd, blk.fbd, plate.fbd, sphere_vol.fbd, rae2822.fbd, ...)
  files   {filename: text} extra per-case input files, written to cases/ (prefix them xg_<name>_
          or another unique name)
  steps   optional list of extra steps run BEFORE the final `cgx -bg xg_<name>.fbl`, e.g.
          [{"cgx": "xg_<name>_pre.fbl"}] (the file must be in files)
"""
import importlib, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "cases"
AREAS = ["send", "geo", "data", "more"]
CASES = []
FILES = {}


def case(name, fbl, inputs=(), files=None, steps=None):
    cid = "xg_" + name
    assert cid not in {c["id"] for c in CASES}, cid
    fn = cid + ".fbl"
    own = {fn: fbl.strip("\n") + "\n"}
    own.update(files or {})
    for k, v in own.items():
        assert FILES.get(k, v) == v, f"{cid}: file {k} written twice with different content"
        FILES[k] = v
    ins = [f"inputs/{i}" for i in inputs] + [f"cases/{k}" for k in own]
    st = list(steps or []) + [{"cgx": fn}]
    CASES.append({"id": cid, "family": "cgx_gap", "inputs": ins, "steps": st})


def main():
    only = sys.argv[1:] or AREAS
    sys.path.insert(0, str(HERE))
    for a in only:
        p = HERE / f"gen_{a}.py"
        if p.exists():
            importlib.import_module(f"gen_{a}").add(case)
    if sys.argv[1:]:
        print(len(CASES), "cases (dry run, nothing written)")
        return
    OUT.mkdir(exist_ok=True)
    for old in OUT.iterdir():
        old.unlink()
    for k, v in FILES.items():
        (OUT / k).write_text(v) if isinstance(v, str) else (OUT / k).write_bytes(v)
    for c in CASES:
        for i in c["inputs"]:
            assert (HERE / i).exists(), (c["id"], i)
    with open(HERE / "cases.jsonl", "w") as f:
        for c in CASES:
            f.write(json.dumps(c) + "\n")
    print(len(CASES), "cases,", len(FILES), "files")


if __name__ == "__main__":
    main()
