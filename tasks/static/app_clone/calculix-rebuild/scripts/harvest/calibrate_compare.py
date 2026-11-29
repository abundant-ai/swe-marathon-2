#!/usr/bin/env python3
"""Calibrate compare.py on the upstream suite.

    calibrate_compare.py <run_dir> <test_dir>

Positives: our gold's .dat/.frd against upstream's .dat.ref/.frd.ref (made by CalculiX's author on
another machine and compiler); a good rule accepts nearly all of them. Negatives, per file: (1) one
real value changed by 1 % of the block's largest value; (2) the output of another case with the
same line count; both must be rejected. Prints rates and the rejected positives.
"""
import random, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import compare, _blocks, _is_real, _to_float  # noqa: E402

FRDNUM = re.compile(r"[-+ ]\d\.\d{5}E[-+]\d\d")


def perturb(name, data: bytes, rnd):
    """Change one real value by 1 % of the largest |real| in the file (crude block-free bound)."""
    lines = data.decode("latin-1").splitlines(keepends=True)
    if name.endswith(".frd"):
        cand = [(i, m) for i, l in enumerate(lines) if l.startswith(" -1") for m in FRDNUM.finditer(l, 13)]
        if not cand:
            return None
        vmax = max(abs(float(m.group())) for _, m in cand) or 1.0
        i, m = rnd.choice(cand)
        v = float(m.group()) + 0.01 * vmax
        s = f"{v:12.5E}"[-12:]
        l = lines[i]
        lines[i] = l[:m.start()] + s[-len(m.group()):] + l[m.end():]
    else:
        cand = [(i, j) for i, l in enumerate(lines) for j, t in enumerate(l.split()) if _is_real(t)]
        if not cand:
            return None
        i, j = rnd.choice(cand)
        toks = lines[i].split()
        vmax = max(abs(_to_float(t)) for l in lines for t in l.split() if _is_real(t)) or 1.0
        toks[j] = f"{_to_float(toks[j]) + 0.01 * vmax:.6E}"
        lines[i] = " " + " ".join(toks) + "\n"
    return "".join(lines).encode("latin-1")


def main():
    run, test = Path(sys.argv[1]), Path(sys.argv[2])
    rnd = random.Random(7)
    pos = {"dat": [0, 0], "frd": [0, 0]}
    rejected = []
    neg = {"perturb": [0, 0], "swap": [0, 0]}
    by_len = {}
    for ref in sorted(test.glob("*.ref")):
        name = ref.name[:-4]
        ext = name.rsplit(".", 1)[-1]
        mine = run / name
        if ext not in pos or not mine.exists():
            continue
        g, c = mine.read_bytes(), ref.read_bytes()
        ok, msg = compare(name, c, g)          # upstream reference plays the gold
        pos[ext][0] += ok; pos[ext][1] += 1
        if not ok:
            rejected.append(f"{name}: {msg}")
        p = perturb(name, g, rnd)
        if p is not None and p != g:
            ok2, _ = compare(name, g, p)
            neg["perturb"][0] += not ok2; neg["perturb"][1] += 1
        by_len.setdefault((ext, len(g.splitlines())), []).append((name, g))
    for (ext, n), items in by_len.items():
        for (a, ga), (b, gb) in zip(items, items[1:]):
            if ga != gb:
                ok3, _ = compare(a, ga, gb)
                neg["swap"][0] += not ok3; neg["swap"][1] += 1
    for k, (a, n) in pos.items():
        print(f"positives {k}: accepted {a}/{n}")
    for k, (a, n) in neg.items():
        print(f"negatives {k}: rejected {a}/{n}")
    print("rejected positives:"); [print("  " + r) for r in rejected]


if __name__ == "__main__":
    main()
