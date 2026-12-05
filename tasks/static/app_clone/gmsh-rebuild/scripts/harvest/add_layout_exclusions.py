#!/usr/bin/env python3
"""Add the outputs the reference solution (Gmsh's own source, built by solution/rebuild/compile.sh)
fails to tests/verifier/data/excluded.json as "layout_components": with the same code they can only
differ through memory layout (pointer-ordered containers: vertex numbering, periodic node order,
Mmg iteration logs), so no clean-room build can be expected to match them.

  add_layout_exclusions.py results.jsonl tests/verifier/data/excluded.json [--keep CASE::NAME ...]

--keep leaves failures that a grader fix addresses (e.g. a missing mask) graded.
"""
import argparse, json
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("results"); ap.add_argument("excluded")
ap.add_argument("--keep", nargs="*", default=[])
a = ap.parse_args()
keep = set(a.keep)
ex = json.loads(Path(a.excluded).read_text())
lay = ex.get("layout_components", {})
n = 0
for line in open(a.results):
    r = json.loads(line)
    if r["status"] != "graded":
        continue
    for name in r["failed"]:
        if name == "rc" or f"{r['case']}::{name}" in keep or (r["family"] == "f_gui" and name == "gmsh.log"):
            continue
        lay.setdefault(r["case"], [])
        if name not in lay[r["case"]]:
            lay[r["case"]].append(name); n += 1
ex["layout_components"] = {k: sorted(v) for k, v in sorted(lay.items())}
Path(a.excluded).write_text(json.dumps(ex, indent=0) + "\n")
print(f"{n} outputs added; {sum(map(len, ex['layout_components'].values()))} layout outputs in {len(ex['layout_components'])} cases")
