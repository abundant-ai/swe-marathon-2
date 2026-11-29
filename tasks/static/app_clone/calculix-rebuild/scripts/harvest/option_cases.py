#!/usr/bin/env python3
"""Option sweeps over the suite decks: for keywords a deck already uses, switch parameters to the
other documented values (solvers, contact formulations, dynamics schemes, output options, step
options). The decks stay well-formed, so these reach computational branches rather than errors.

    option_cases.py <suite_cases.jsonl> <test_dir> <out_dir> [--seed N] [--per-deck K]

A variant is (keyword, parameter, value): value None adds a flag, "-" removes the parameter.
"""
import argparse, json, random, shutil
from pathlib import Path

SOLVERS = ["SPOOLES", "ITERATIVE SCALING", "ITERATIVE CHOLESKY"]
VARIANTS = {
    "*STATIC": [("SOLVER", s) for s in SOLVERS] + [("DIRECT", None), ("DIRECT", "-"), ("TIME RESET", None)],
    "*FREQUENCY": [("SOLVER", "SPOOLES"), ("STORAGE", "YES"), ("GLOBAL", "YES"), ("CYCMPC", "INACTIVE")],
    "*BUCKLE": [("SOLVER", s) for s in SOLVERS],
    "*DYNAMIC": [("EXPLICIT", None), ("DIRECT", None), ("DIRECT", "-"), ("ALPHA", "-0.2"), ("ALPHA", "-0.05")],
    "*HEAT TRANSFER": [("STEADY STATE", None), ("STEADY STATE", "-"), ("DIRECT", None), ("DELTMX", "5."),
                       ("SOLVER", "ITERATIVE SCALING")],
    "*COUPLED TEMPERATURE-DISPLACEMENT": [("STEADY STATE", None), ("STEADY STATE", "-"), ("DIRECT", None),
                                          ("DELTMX", "5.")],
    "*UNCOUPLED TEMPERATURE-DISPLACEMENT": [("STEADY STATE", None), ("DIRECT", None)],
    "*STEADY STATE DYNAMICS": [("HARMONIC", "NO"), ("HARMONIC", "YES"), ("SOLVER", "SPOOLES")],
    "*MODAL DYNAMIC": [("STEADY STATE", None), ("DELTMX", "5."), ("SOLVER", "SPOOLES")],
    "*CONTACT PAIR": [("TYPE", t) for t in ("NODE TO SURFACE", "SURFACE TO SURFACE", "MORTAR", "LINMORTAR",
                                             "PGMORTAR", "PGLINMORTAR")] + [("SMALL SLIDING", None), ("ADJUST", "0.01")],
    "*STEP": [("NLGEOM", None), ("NLGEOM", "-"), ("INC", "5"), ("AMPLITUDE", "STEP"), ("AMPLITUDE", "RAMP"),
              ("PERTURBATION", None)],
    "*NODE FILE": [("OUTPUT", "2D"), ("OUTPUT", "3D"), ("FREQUENCY", "2"), ("GLOBAL", "NO"), ("LAST ITERATIONS", None),
                   ("CONTACT ELEMENTS", None)],
    "*EL FILE": [("OUTPUT", "2D"), ("OUTPUT", "3D"), ("FREQUENCY", "2"), ("GLOBAL", "NO"), ("SECTION FORCES", None)],
    "*NODE PRINT": [("TOTALS", "YES"), ("TOTALS", "ONLY"), ("GLOBAL", "NO"), ("FREQUENCY", "2")],
    "*EL PRINT": [("TOTALS", "YES"), ("TOTALS", "ONLY"), ("GLOBAL", "NO"), ("FREQUENCY", "2")],
    "*SENSITIVITY": [("NLGEOM", None), ("NLGEOM", "-"), ("WRITE", None)],
    "*COMPLEX FREQUENCY": [("CORIOLIS", None), ("CORIOLIS", "-")],
    "*CYCLIC SYMMETRY MODEL": [("NGRAPH", "2"), ("NGRAPH", "4")],
    "*SURFACE BEHAVIOR": [("PRESSURE-OVERCLOSURE", "HARD")],
    "*MATRIX ASSEMBLE": [],
    "*ELECTROMAGNETICS": [("DIRECT", None), ("DELTMX", "5.")],
    "*GREEN": [("SOLVER", "SPOOLES")],
}


def parse(line):
    head, *params = [p.strip() for p in line.rstrip("\n").split(",")]
    out = []
    for p in params:
        if not p:
            continue
        k, _, v = p.partition("=")
        out.append([k.strip().upper(), v.strip() if _ else None])
    return head, out


def render(head, params):
    return ", ".join([head] + [k if v is None else f"{k}={v}" for k, v in params]) + "\n"


def apply(line, par, val):
    head, ps = parse(line)
    names = [k for k, _ in ps]
    if val == "-":
        if par not in names:
            return None
        ps = [p for p in ps if p[0] != par]
    elif par in names:
        cur = ps[names.index(par)][1]
        if cur == val:
            return None
        ps[names.index(par)][1] = val
    else:
        ps.append([par, val])
    return render(head, ps)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("suite", type=Path); ap.add_argument("test", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--seed", type=int, default=20261127); ap.add_argument("--per-deck", type=int, default=6)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(a.out / "cases.jsonl", "w") as f:
        for row in map(json.loads, a.suite.read_text().splitlines()):
            if "steps" in row:
                continue
            c = row["id"]
            lines = (a.test / f"{c}.inp").read_text(errors="replace").splitlines(keepends=True)
            cands = []
            for i, l in enumerate(lines):
                if not l.startswith("*") or l.startswith("**"):
                    continue
                kw = l.split(",")[0].strip().upper()
                for par, val in VARIANTS.get(kw, []):
                    new = apply(l, par, val)
                    if new is not None:
                        cands.append((i, kw, par, val, new))
            rnd = random.Random(f"{a.seed}:{c}")
            # one variant per (keyword, parameter, value): the first occurrence in the deck
            seen, uniq = set(), []
            for cand in cands:
                k = cand[1:4]
                if k not in seen:
                    seen.add(k); uniq.append(cand)
            for i, kw, par, val, new in rnd.sample(uniq, min(a.per_deck, len(uniq))):
                L = list(lines); L[i] = new
                tag = f"{kw[1:]}_{par}_{'flag' if val is None else 'del' if val == '-' else val}"
                tag = "".join(ch if ch.isalnum() else "_" for ch in tag.lower()).strip("_")
                cid = f"o_{c}__{tag}"[:120]
                (a.out / f"{cid}.inp").write_text("".join(L))
                others = [x for x in row["inputs"] if x != f"{c}.inp"]
                for x in others:
                    if not (a.out / x).exists():
                        shutil.copy(a.test / x, a.out / x)
                f.write(json.dumps({"id": cid, "family": f"opt_{kw[1:].lower().replace(' ', '_')}", "base": c,
                                    "variant": [kw, par, val], "inputs": [f"{cid}.inp"] + others}) + "\n")
                n += 1
    print(f"{n} option variants -> {a.out}")


if __name__ == "__main__":
    main()
