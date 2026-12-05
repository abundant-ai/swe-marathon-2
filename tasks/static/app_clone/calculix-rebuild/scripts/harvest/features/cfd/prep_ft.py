#!/usr/bin/env python3
"""Copy the usable upstream fluidtest decks into ft/ and write cases_ft.jsonl.

    python3 prep_ft.py <fluidtest dir>

Decks that finish within ~60 s single-threaded are copied unchanged.  Slower decks are
copied with a reduced iteration cap (INCF on *STEP, and FREQUENCYF set to the same value so
only the start and the final state are written): the run then stops after a fixed number of
CFD iterations, which is deterministic.  A few copies also swap an option (noted below).
"""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "ft"

# name -> (new INCF or None for unchanged, comment, extra substitutions)
DECKS = {
    "couettecyl": (None, "upstream fluidtest deck, unchanged: Couette flow between cylinders "
                   "(*TRANSFORM TYPE=C, *EQUATION, EL FILE)", []),
    "lid400": (None, "upstream fluidtest deck, unchanged: lid-driven cavity Re=400 (F3D6)", []),
    "rae2822_c3d6": (None, "upstream fluidtest deck, unchanged: RAE2822 viscous transonic airfoil "
                     "(F3D6, shock smoothing recovery after compdt divergence)", []),
    "lambounlay": (5000, "upstream laminar boundary layer deck, 5000 iterations; the obsolete "
                   "*FACE PRINT card replaced by *SECTION PRINT (DRAG, FLUX)",
                   [(r"\*FACE PRINT,SURFACE=Swall,FREQUENCYF=\d+",
                     "*SECTION PRINT,SURFACE=Swall,NAME=SWALL,FREQUENCYF=5000")]),
    "naca012_visc_mach0.85": (1500, "upstream NACA0012 viscous M=0.85 deck, 1500 iterations "
                              "(SECTION PRINT DRAG on the airfoil)", []),
    "agard01": (2000, "upstream AGARD case 01 inviscid airfoil deck (F3D6, *EQUATION), "
                "2000 iterations", []),
    "backstepturb": (600, "upstream turbulent backward-facing step deck (SST), 600 iterations", []),
    "backstep": (1000, "upstream laminar backward-facing step deck, 1000 iterations", []),
    "stepsuperwedge": (2000, "upstream supersonic forward step deck, mixed F3D6/F3D8, "
                       "2000 iterations", []),
    "cylfine": (400, "upstream flow around a cylinder deck (amplitude, surfaces), 400 iterations", []),
    "naca23012_inviscid": (1000, "upstream NACA23012 inviscid deck (*EQUATION), 1000 iterations", []),
    "cylair": (700, "upstream compressible flow around a cylinder (*TRANSFORM on the wall), "
               "700 iterations", []),
    "bumpsuperfineshallow": (800, "upstream supersonic bump deck, 800 iterations", []),
    "ringfinecent": (250, "upstream rotating ring deck (centrifugal *DLOAD, *TRANSFORM), "
                     "250 iterations", []),
}


def main():
    src = Path(sys.argv[1])
    OUT.mkdir(exist_ok=True)
    cases = []
    for name, (incf, comment, subs) in DECKS.items():
        text = (src / f"{name}.inp").read_text()
        if incf is not None:
            text = re.sub(r"INCF=\d+", f"INCF={incf}", text, flags=re.I)
            text = re.sub(r"FREQUENCYF=\d+", f"FREQUENCYF={incf}", text, flags=re.I)
        for a, b in subs:
            text, n = re.subn(a, b, text, flags=re.I)
            assert n, (name, a)
        job = name if incf is None else f"{name}_short"
        job = job.replace(".", "_")
        (OUT / f"{job}.inp").write_text(text)
        cases.append({"id": f"f_cfd_ft_{job}", "family": "cfd", "inputs": [f"ft/{job}.inp"],
                      "steps": [{"job": job}], "comment": comment})
    with open(HERE / "cases_ft.jsonl", "w") as f:
        for c in cases:
            f.write(json.dumps(c) + "\n")
    print(len(cases), "fluidtest cases")


if __name__ == "__main__":
    main()
