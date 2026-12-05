#!/usr/bin/env python3
"""cgx batch cases (`cgx -bg <file>.fbl`, no window), graded on stdout and the files written.

    cgx_cases.py <suite_cases.jsonl> <test_dir> <examples_dir> <out_dir> [--seed N]

Families:
  cgx_deck     read a ccx deck (`read x.inp inp`), list sets, export in several formats
  cgx_result   run the deck with ccx, read the .frd, query datasets, export with results
  cgx_mesh     read an example geometry (.fbd), set an element type, mesh, export
Writes <out_dir>/<id>.fbl, copies the inputs, and <out_dir>/cases.jsonl.
"""
import argparse, json, random, shutil
from pathlib import Path

FORMATS = ["abq", "frd", "vtk", "nas", "ans", "ast", "dar", "gmp", "lst", "pat", "tcg", "vtu"]
ELTYPES = {"3d": ["he8", "he20", "pe6", "pe15"], "2d": ["qu4", "qu8", "tr3", "tr6"],
           "1d": ["be2", "be3"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("suite", type=Path); ap.add_argument("test", type=Path)
    ap.add_argument("examples", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--seed", type=int, default=20261127)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for row in map(json.loads, a.suite.read_text().splitlines()):
        if "steps" in row or len(row["inputs"]) != 1:
            continue
        c = row["id"]; rnd = random.Random(f"{a.seed}:{c}")
        shutil.copy(a.test / f"{c}.inp", a.out / f"{c}.inp")
        fmts = rnd.sample(FORMATS, 3)
        cmds = [f"read {c}.inp inp", "prnt se"] + [f"send all {f}" for f in fmts]
        sets = ["+bou", "+cflux", "+dflux", "+fix"]
        cmds += [f"prnt se {rnd.choice(sets)}", "prnt info", "quit"]
        cid = f"x_deck_{c}"
        (a.out / f"{cid}.fbl").write_text("\n".join(cmds) + "\n")
        rows.append({"id": cid, "family": "cgx_deck", "inputs": [f"{c}.inp", f"{cid}.fbl"],
                     "steps": [{"cgx": f"{cid}.fbl"}]})
        cid = f"x_result_{c}"
        cmds = [f"read {c}.frd", "prnt se", "ds 1 e 1", "ds l e 1", "ds", f"send all {rnd.choice(['abq', 'frd', 'vtk'])} ds1",
                "send all frd", "quit"]
        (a.out / f"{cid}.fbl").write_text("\n".join(cmds) + "\n")
        rows.append({"id": cid, "family": "cgx_result", "inputs": [f"{c}.inp", f"{cid}.fbl"],
                     "steps": [{"job": c}, {"cgx": f"{cid}.fbl"}]})
    for fbd in sorted(a.examples.rglob("*.fbd")):
        rel = fbd.relative_to(a.examples)
        base = str(rel).replace("/", "_").removesuffix(".fbd")
        shutil.copy(fbd, a.out / f"{base}.fbd")
        for dim, types in ELTYPES.items():
            for t in types:
                cid = f"x_mesh_{base}_{t}"
                cmds = [f"read {base}.fbd", f"elty all {t}", "mesh all", "prnt se", "prnt info",
                        "send all abq", "send all frd", "quit"]
                (a.out / f"{cid}.fbl").write_text("\n".join(cmds) + "\n")
                rows.append({"id": cid, "family": "cgx_mesh", "inputs": [f"{base}.fbd", f"{cid}.fbl"],
                             "steps": [{"cgx": f"{cid}.fbl"}]})
    with open(a.out / "cases.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(f"{len(rows)} cgx cases -> {a.out}")


if __name__ == "__main__":
    main()
