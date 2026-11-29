#!/usr/bin/env python3
"""Mutated copies of the suite decks: input errors (for the keyword readers' error branches and
error messages) and output-request variants (for the .dat/.frd writers' options).

    mutate_cases.py <suite_cases.jsonl> <test_dir> <out_dir> [--seed N] [--per-deck K]

Mutations (each deck gets K of them, chosen with a seeded RNG):
  unknown_param    a keyword line gets ", BOGUSPARAM=1"
  unknown_keyword  "*NOTAKEYWORD" is inserted before a keyword
  bad_number       a numeric token on a data line becomes "1.2.3"
  missing_data     the data lines after a keyword are removed
  drop_block       a whole keyword block (*BOUNDARY, *MATERIAL, *SOLID SECTION, ...) is removed
  outputs          *NODE FILE/*EL FILE/*NODE PRINT/*EL PRINT data lines get other key sets
Writes <out_dir>/<id>.inp (plus the case's other input files) and <out_dir>/cases.jsonl.
"""
import argparse, json, random, re, shutil
from pathlib import Path

NODE_KEYS = ["U", "RF", "NT", "PU", "PNT", "V", "CP", "PS", "TS", "MF", "RFL", "DEPT", "HCRI", "SEN"]
EL_KEYS = ["S", "E", "PEEQ", "ENER", "SDV", "HFL", "ME", "ZZS", "ERR", "CEEQ", "EVOL", "EMAS", "ELSE", "ELKE"]
BLOCKS = ("*BOUNDARY", "*MATERIAL", "*SOLID SECTION", "*SHELL SECTION", "*BEAM SECTION", "*ELASTIC",
          "*DENSITY", "*CLOAD", "*DLOAD", "*STEP", "*END STEP", "*NSET", "*ELSET", "*SURFACE", "*CONTACT PAIR")
NUM = re.compile(r"(?<![\w.])[-+]?\d+\.\d*(?:[eEdD][-+]?\d+)?(?![\w.])")


def is_kw(l):
    return l.startswith("*") and not l.startswith("**")


def kw_name(l):
    return l.split(",")[0].strip().upper()


def mutate(lines, kind, rnd):
    kws = [i for i, l in enumerate(lines) if is_kw(l)]
    if not kws:
        return None
    L = list(lines)
    if kind == "unknown_param":
        i = rnd.choice(kws); L[i] = L[i].rstrip("\n") + ", BOGUSPARAM=1\n"
    elif kind == "unknown_keyword":
        i = rnd.choice(kws); L.insert(i, "*NOTAKEYWORD\n")
    elif kind == "bad_number":
        data = [i for i, l in enumerate(L) if not l.startswith("*") and NUM.search(l)]
        if not data:
            return None
        i = rnd.choice(data); ms = list(NUM.finditer(L[i])); m = rnd.choice(ms)
        L[i] = L[i][:m.start()] + "1.2.3" + L[i][m.end():]
    elif kind == "missing_data":
        cand = [i for i in kws if i + 1 < len(L) and not L[i + 1].startswith("*")]
        if not cand:
            return None
        i = rnd.choice(cand); j = i + 1
        while j < len(L) and not L[j].startswith("*"):
            j += 1
        del L[i + 1:j]
    elif kind == "drop_block":
        cand = [i for i in kws if kw_name(L[i]).startswith(BLOCKS)]
        if not cand:
            return None
        i = rnd.choice(cand); j = i + 1
        while j < len(L) and not is_kw(L[j]):
            j += 1
        del L[i:j]
    elif kind == "outputs":
        hit = False
        for i in kws:
            k = kw_name(L[i])
            if k in ("*NODE FILE", "*NODE PRINT", "*EL FILE", "*EL PRINT", "*NODE OUTPUT", "*ELEMENT OUTPUT") \
                    and i + 1 < len(L) and not L[i + 1].startswith("*"):
                pool = NODE_KEYS if "NODE" in k else EL_KEYS
                L[i + 1] = ", ".join(rnd.sample(pool, rnd.randint(1, 5))) + "\n"
                if rnd.random() < 0.3:
                    L[i] = L[i].rstrip("\n") + rnd.choice([", TOTALS=YES", ", TOTALS=ONLY", ", GLOBAL=NO",
                                                          ", OUTPUT=3D", ", FREQUENCY=2", ", TIME POINTS=T1"]) + "\n"
                hit = True
        if not hit:
            return None
    return L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("suite", type=Path); ap.add_argument("test", type=Path); ap.add_argument("out", type=Path)
    ap.add_argument("--seed", type=int, default=20261127); ap.add_argument("--per-deck", type=int, default=3)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    kinds = ["unknown_param", "unknown_keyword", "bad_number", "missing_data", "drop_block", "outputs"]
    n = 0
    with open(a.out / "cases.jsonl", "w") as f:
        for row in map(json.loads, a.suite.read_text().splitlines()):
            if "steps" in row:
                continue
            c = row["id"]
            lines = (a.test / f"{c}.inp").read_text(errors="replace").splitlines(keepends=True)
            rnd = random.Random(f"{a.seed}:{c}")
            for kind in rnd.sample(kinds, a.per_deck):
                L = mutate(lines, kind, rnd)
                if L is None or L == lines:
                    continue
                cid = f"m_{kind}_{c}"
                (a.out / f"{cid}.inp").write_text("".join(L))
                others = [x for x in row["inputs"] if x != f"{c}.inp"]
                for x in others:
                    if not (a.out / x).exists():
                        shutil.copy(a.test / x, a.out / x)
                f.write(json.dumps({"id": cid, "family": f"mut_{kind}", "base": c,
                                    "inputs": [f"{cid}.inp"] + others}) + "\n")
                n += 1
    print(f"{n} mutated decks -> {a.out}")


if __name__ == "__main__":
    main()
