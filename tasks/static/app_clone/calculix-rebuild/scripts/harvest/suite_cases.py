#!/usr/bin/env python3
"""Case list for CalculiX's bundled ccx test suite, each case self-contained.

    suite_cases.py <trace_dir> <test_dir> <out.jsonl>

Inputs come from trace_inputs.sh (files a case opened for reading that it did not write itself).
Restart chains (upstream's .ref files assume the producer's .rout was copied to the consumer's
.rin) become two-step cases. Cases whose prerequisite nothing in the suite produces are dropped.
"""
import json, sys
from pathlib import Path

# consumer -> (producer, file produced, name the consumer reads); checked against upstream .ref
CHAINS = {
    "beamread": ("beamwrite", "beamwrite.rout", "beamread.rin"),
    "beamread2": ("beamwrite2", "beamwrite2.rout", "beamread2.rin"),
    "beamread3": ("beamwrite3", "beamwrite3.rout", "beamread3.rin"),
    "beamread4": ("beamwrite2", "beamwrite2.rout", "beamread4.rin"),
    "beamhtfc2": ("beamhtfc", "beamhtfc.rout", "beamhtfc2.rin"),
}
# prerequisite not produced by anything in the suite (global models, view factors, .urf files)
DROP = {"axrad2", "submodel_2d3d", "submodel_2d3d_thermal", "crackIIinta", "circ11p"}
SKIP = {"circ10pcent.rfn", "circ10p.rfn", "circ11p.rfn", "segmentsmooth.rfn", "segmentsmooth2.rfn",
        "contact4tetrefine.rfn", "contact4bad.rfn", "contact4badnl.rfn"}


def main():
    trace, test, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    n = 0
    with open(out, "w") as f:
        for opens in sorted(trace.glob("*.opens")):
            c = opens.stem
            if c in DROP or c in SKIP:
                continue
            reads = [l.split(None, 1)[1] for l in opens.read_text().splitlines() if l.startswith("O_RDONLY")]
            inputs = sorted({r for r in reads if not r.startswith(c + ".") and (test / r).exists()} | {f"{c}.inp"})
            row = {"id": c, "family": "suite", "inputs": inputs}
            if c in CHAINS:
                p, made, as_name = CHAINS[c]
                row["inputs"] = sorted(set(inputs) | {f"{p}.inp"})
                row["steps"] = [{"job": p}, {"copy": [made, as_name]}, {"job": c}]
            f.write(json.dumps(row) + "\n"); n += 1
    print(f"{n} suite cases -> {out}")


if __name__ == "__main__":
    main()
