"""Write environment/params/: the original's parameter tables as JSON, for the agent image (version 51 ships no source).

usage: python3 -I scripts/make_params.py [--out environment/params]

The numbers come from the reference solver's own data modules (solution/solver/pm7/*_data*.py, filled from the MOPAC
source by scripts/extract_pm7_data.py and scripts/extract_method_data.py), so the agent's tables and the oracle's are the
same. Only numeric tables are written: per element and per pair parameters of each method, atomic masses, principal
quantum numbers, valence occupations, the per-element tables of the PM7 dispersion and hydrogen-bond terms and the
COSMO radii. Index tables and constants that belong to an algorithm are not written.
"""

import argparse
import json
import os
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parents[1]


def _key(k):
    # PM7 names in the solver carry a trailing 7 (uss7, gp27, poc_7); written without it
    k = k[:-1] if k.endswith("7") else k
    return k.rstrip("_")


def _elements(params, guess):
    out = {}
    for z in sorted(params):
        e = {_key(k): v for k, v in params[z].items()}
        g = guess.get(z)
        if g:
            # Gaussian core-core terms: index 1, 2, 3 = the multiplier, exponent and centre of up to four Gaussians
            e["gaussian_k"], e["gaussian_l"], e["gaussian_m"] = (
                list(g[i]) for i in (1, 2, 3)
            )
        out[str(z)] = e
    return out


def _pairs(d):
    return {f"{a}-{b}": v for (a, b), v in sorted(d.items())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(TASK / "environment" / "params"))
    out = Path(ap.parse_args().out)
    os.environ["PM7_METHOD"] = "PM7"
    sys.path.insert(0, str(TASK / "solution" / "solver"))
    from pm7 import (
        corrections,
        cosmo,
        method_data,
        pm7_data as D,
        pm7_data_d as DD,
        static,
    )

    out.mkdir(parents=True, exist_ok=True)
    pm7 = {
        "method": "PM7",
        "elements": _elements(
            {**D.ELEMENT_PARAMS, **DD.ELEMENT_PARAMS_D}, {**D.GUESS, **DD.GUESS_D}
        ),
        "alpb": _pairs({**D.ALPB, **DD.ALPB_D}),
        "xfac": _pairs({**D.XFAC, **DD.XFAC_D}),
        "v_par": {str(k): v for k, v in sorted(D.V_PAR.items())},
        "polvol": {str(k): v for k, v in sorted(static.POLVOL["PM7"].items())},
    }
    methods = {"pm7": pm7}
    for name, md in method_data.METHODS.items():
        params = {z: dict(p) for z, p in md["params"].items()}
        for z, v in md["pocord"].items():
            params.setdefault(z, {})["poc_7"] = v
        methods[name.lower()] = {
            "method": name,
            "elements": _elements(params, md["guess"]),
            "alpb": _pairs(md["alpb"]),
            "xfac": _pairs(md["xfac"]),
            "v_par": {str(k): v for k, v in sorted(md["v_par"].items())},
            "polvol": {
                str(k): v for k, v in sorted(static.POLVOL.get(name, {}).items())
            },
        }
    for name, t in methods.items():
        (out / f"{name}.json").write_text(json.dumps(t, indent=1) + "\n")

    heats = {**D.EHEAT, **DD.EHEAT_D}
    common = {
        "atomic_heat_of_formation_kcal_mol": {str(z): heats[z] for z in sorted(heats)},
        "atomic_mass": {
            str(z): D.AMS[z - 1] for z in range(1, len(D.AMS) + 1) if D.AMS[z - 1]
        },
        "principal_quantum_number": {
            shell: {str(z): D.NPQ[i][z - 1] for z in range(1, len(D.NPQ[i]) + 1)}
            for i, shell in enumerate("spd")
        },
        "valence_electrons": {
            shell: {str(z): t[z - 1] for z in range(1, len(t) + 1) if t[z - 1]}
            for shell, t in (("s", D.IOS), ("p", D.IOP), ("d", D.IOD))
        },
        "pm7_dispersion": {
            "c6": {str(k): v for k, v in sorted(corrections._C6.items())},
            "r0": {str(k): v for k, v in sorted(corrections._R0.items())},
            "neff": {str(k): v for k, v in sorted(corrections._NEFF.items())},
            "alpha": corrections._ALPHA,
            "s": corrections._S,
            "cscale": corrections._CSCALE,
        },
        "covalent_radius": {
            str(z): r for z, r in enumerate(corrections._COVRAD, start=1)
        },
        "cosmo_vdw_radius": {str(z): r for z, r in enumerate(cosmo._RVDW, start=1)},
    }
    (out / "common.json").write_text(json.dumps(common, indent=1) + "\n")
    print(sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
