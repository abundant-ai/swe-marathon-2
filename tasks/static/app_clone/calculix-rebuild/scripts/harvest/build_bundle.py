#!/usr/bin/env python3
"""Assemble every batch case set into one bundle with one manifest, ready to record.

    build_bundle.py <harvest_dir> <out_dir> [--test /src/CalculiX/ccx_2.24/test]
                    [--examples /src/CalculiX/cgx_2.24/examples]
                    [--fluidtest /src/CalculiX/ccx_2.24/fluidtest]

Run inside the gold image (it reads the upstream tests and cgx examples). Sets:
  suite (data/suite.jsonl), gen (gen_cases.py), mut (mutate_cases.py), opt (option_cases.py),
  cgx (cgx_cases.py), and every features/<group>/cases.jsonl except the GUI group.
Each set's files go to <out_dir>/<set>/; manifest rows get "set" (the folder their inputs are
relative to) and "family". GUI sessions are not batch cases and have their own runner.
"""
import argparse, json, shutil, subprocess, sys
from pathlib import Path

FEATURES = ["dynamics", "sensitivity", "materials", "control", "thermal", "contact", "cfd", "cgx_am", "cgx_nz", "cgx_gap"]

# Feature-case inputs that come verbatim from the upstream archives unpacked in the gold stage,
# rather than being duplicated inside tests/verifier/harvest/.
UPSTREAM_INPUTS = {
    ("cgx_nz", "rae2822.fbd"): ("examples", "airfoil/rae2822.fbd"),
    ("cgx_am", "sphere_vol.fbd"): ("examples", "basic/sphere_vol.fbd"),
    ("cgx_gap", "inputs/sphere_vol.fbd"): ("examples", "basic/sphere_vol.fbd"),
    ("cgx_nz", "beamhtfc.inp"): ("test", "beamhtfc.inp"),
    ("cgx_nz", "beamp.inp"): ("test", "beamp.inp"),
    ("cfd", "ft/couettecyl.inp"): ("fluidtest", "couettecyl.inp"),
    ("cfd", "ft/lid400.inp"): ("fluidtest", "lid400.inp"),
    ("cfd", "ft/rae2822_c3d6.inp"): ("fluidtest", "rae2822_c3d6.inp"),
}


def run(*a):
    subprocess.run([sys.executable, *map(str, a)], check=True, stdout=subprocess.DEVNULL)


def rows(p):
    return [json.loads(l) for l in Path(p).read_text().splitlines() if l.strip()]


def copy_inputs(case, src: Path, dst: Path, group: str | None = None, upstream: dict | None = None):
    for f in case.get("inputs", [f"{case['id']}.inp"]):
        t = dst / f
        if not t.exists():
            t.parent.mkdir(parents=True, exist_ok=True)
            if group and upstream and (group, f) in UPSTREAM_INPUTS:
                kind, rel = UPSTREAM_INPUTS[(group, f)]
                shutil.copy(upstream[kind] / rel, t)
            else:
                shutil.copy(src / f, t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("harvest", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--test", type=Path, default=Path("/src/CalculiX/ccx_2.24/test"))
    ap.add_argument("--examples", type=Path, default=Path("/src/CalculiX/cgx_2.24/examples"))
    ap.add_argument("--fluidtest", type=Path, default=Path("/src/CalculiX/ccx_2.24/fluidtest"))
    a = ap.parse_args()
    H, O = a.harvest, a.out
    upstream = {"test": a.test, "examples": a.examples, "fluidtest": a.fluidtest}
    if O.exists():
        shutil.rmtree(O)
    O.mkdir(parents=True)
    manifest = []
    suite = H / "data/suite.jsonl"

    def add_set(name, cases, src, group=None):
        d = O / name
        d.mkdir(exist_ok=True)
        for c in cases:
            copy_inputs(c, src, d, group=group, upstream=upstream)
            c = dict(c, set=name)
            c.setdefault("family", name)
            manifest.append(c)
        print(f"{name}: {len(cases)}")

    add_set("suite", rows(suite), a.test)
    tmp = O / "_gen"
    for name, script, extra in (("gen", "gen_cases.py", []),
                                ("mut", "mutate_cases.py", [suite, a.test]),
                                ("opt", "option_cases.py", [suite, a.test])):
        d = tmp / name
        if name == "gen":
            run(H / script, d)
        else:
            run(H / script, *extra, d)
        add_set(name, rows(d / "cases.jsonl"), d)
    d = tmp / "cgx"
    run(H / "cgx_cases.py", suite, a.test, a.examples, d)
    add_set("cgx", rows(d / "cases.jsonl"), d)
    shutil.rmtree(tmp)
    for g in FEATURES:
        gd = H / "features" / g
        add_set(g, rows(gd / "cases.jsonl"), gd, group=g)
    ids = [c["id"] for c in manifest]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        sys.exit(f"duplicate case ids: {sorted(dup)[:10]}")
    with open(O / "manifest.jsonl", "w") as f:
        for c in manifest:
            f.write(json.dumps(c) + "\n")
    print(f"total {len(manifest)} cases -> {O / 'manifest.jsonl'}")


if __name__ == "__main__":
    main()
