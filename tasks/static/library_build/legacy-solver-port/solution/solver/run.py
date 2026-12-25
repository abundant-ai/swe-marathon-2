#!/usr/bin/env python3
"""Command line entry:  python3 run.py job.mop out.json

Standalone PM7 port (H, C, N, O, F, P, S, Cl, Br and the d-orbital elements Al, Si, As, I, Ti, Fe, Co, Ni, Cu, Zr, Mo, Pd, Ag;
protein single points and fixed-cycle protein optimizations; single points of polymers, layers and crystals given with
translation vectors).
Needs only numpy.
Inputs: Cartesian .mop, Z-matrix (dummy atoms, fixed flags), PDB through GEO_DAT.
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BIG_ATOMS = 250  # Cartesian single points with more atoms go to the linear-scaling path (pm7/scale.py)


def _count_atoms(path):
    """Cheap pre-scan (before numpy is imported): number of atom lines of a Cartesian .mop."""
    try:
        with open(path) as f:
            lines = f.read().splitlines()
        return sum(1 for ln in lines[3:] if ln.strip()), lines[0].upper()
    except Exception:
        return 0, ""


if len(sys.argv) == 3:
    _n, _kw = _count_atoms(sys.argv[1])
    # the Hamiltonian (pm7/method.py) must be known before the parameter tables are built at import
    _words = _kw.split()
    os.environ["PM7_METHOD"] = next(
        (m for m in ("PM6", "AM1", "PM3") if m in _words), "PM7"
    )
    if (
        _n <= BIG_ATOMS
        and any(word in _kw for word in (" TS ", " C.I.=", " EPS=", " STEP="))
        and "1SCF" not in _kw
    ):
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
    elif _n > BIG_ATOMS and " CYCLES=" in " " + _kw and " 1SCF" not in " " + _kw:
        # protein optimization: the dense SCF needs a multi-threaded BLAS (as many threads as the job may use)
        try:
            _nt = len(os.sched_getaffinity(0))
        except AttributeError:
            _nt = os.cpu_count() or 1
        for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[_v] = str(max(1, min(_nt, 8)))
    elif _n > BIG_ATOMS and " 1SCF" in " " + _kw:
        # the large-system path is task parallel (threads, one BLAS thread each); a multi-threaded
        # BLAS underneath would oversubscribe the cores.  Must be set before numpy is imported.
        for _v in (
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
            "NUMEXPR_NUM_THREADS",
        ):
            os.environ[_v] = "1"

import numpy as np  # noqa: E402
from pm7.driver import run_job, single_point, optimise  # noqa: E402
from pm7.system import Electrons, read_mop  # noqa: E402
from pm7 import formats  # noqa: E402


def main(argv: list[str]) -> int:
    """Run the PM7 workflow selected by the input keywords and write its JSON.

    Args:
        argv: Program name, MOPAC input path and output path, in order.

    Returns:
        Zero on success or two for an invalid number of arguments.
    """
    if len(argv) != 3:
        sys.stderr.write("usage: run.py job.mop out.json\n")
        return 2
    job, zi = formats.load(argv[1])
    if job is None:
        job = read_mop(argv[1])
    xall = None
    zvals = None
    if zi is not None and np.any(np.asarray(zi.flags) == -1):
        with open(argv[2], "w") as f:
            json.dump({"kind": "path", **formats.scan_path(job, zi)}, f, indent=1)
        return 0
    if job.tvec:
        # polymer, layer or crystal (translation vectors): single point of the cell (pm7/periodic.py)
        from pm7 import periodic

        res = periodic.single_point_periodic(job)
        with open(argv[2], "w") as f:
            json.dump(
                {
                    "kind": "pbc",
                    "elements": list(job.elements),
                    "keywords": job.keywords,
                    **res,
                },
                f,
                indent=1,
            )
        return 0
    if re.search(r"(^| )DRC( |=|$)", job.keywords.upper()):
        # dynamic reaction coordinate from rest (pm7/irc.py)
        from pm7.irc import drc_job

        with open(argv[2], "w") as f:
            json.dump({"kind": "drc", **drc_job(job, 80)}, f, indent=1)
        return 0
    if re.search(r"(^| )IRC=", job.keywords.upper()):
        # intrinsic reaction coordinate from a saddle point (pm7/irc.py)
        from pm7.irc import irc_job

        with open(argv[2], "w") as f:
            json.dump({"kind": "irc", **irc_job(job, 100)}, f, indent=1)
        return 0
    if "TS" in job.keywords.upper().split():
        from pm7.saddle import locate

        with open(argv[2], "w") as f:
            json.dump({"kind": "ts", **locate(job)}, f, indent=1)
        return 0
    cycles = re.search(r" CYCLES=(\d+)", " " + job.keywords.upper())
    if (
        cycles
        and zi is None
        and len(job.elements) > BIG_ATOMS
        and not job.one_scf
        and not job.force
        and not job.uhf
        and job.eps is None
    ):
        # protein optimization that stops after n cycles (the original uses its L-BFGS optimizer here)
        from pm7 import popt

        res, _ = popt.optimise_protein(job, int(cycles.group(1)))
        with open(argv[2], "w") as f:
            json.dump(
                {
                    "kind": "popt",
                    "elements": list(job.elements),
                    "keywords": job.keywords,
                    **res,
                },
                f,
                indent=1,
            )
        return 0
    if (
        job.ci is not None
        and Electrons(job.z, job.charge, job.uhf, job.msdel, ci=job.ci).ci is not None
    ):
        from pm7 import ci

        res = ci.single_point_ci(job) if job.one_scf else ci.optimise_ci(job)
        with open(argv[2], "w") as f:
            json.dump(
                {
                    "kind": "ci" if job.one_scf else "ciopt",
                    "elements": list(job.elements),
                    "keywords": job.keywords,
                    **res,
                },
                f,
                indent=1,
            )
        return 0
    if job.eps is not None and zi is not None:
        # the Z-matrix -> Cartesian conversion of pm7/formats.py gives the mirror image (z -> -z) of
        # MOPAC's frame; energies do not care, the discrete COSMO surface does
        job.coords = job.coords * np.array([1.0, 1.0, -1.0])
    if zi is not None and not job.one_scf and not job.force and not zi.variables():
        # every flag 0: the original prints "NO PARAMETERS MARKED FOR OPTIMIZATION, SO 1SCF WAS USED"
        job.one_scf = True
        res = run_job(job)
        res["optimized_geometry"] = np.asarray(job.coords, float).ravel().tolist()
        job.one_scf = False
    elif zi is not None and not job.one_scf and not job.force:
        res, xall, zvals = formats.optimise_internal(job, zi)
    elif (
        len(job.elements) > BIG_ATOMS
        and job.one_scf
        and not job.force
        and not job.uhf
        and (job.eps is None or not job.grad)
    ):
        from pm7 import scale

        try:
            res, _ = scale.single_point_big(job)
        except scale.NotSupported:
            res = run_job(job)
    else:
        res = run_job(job)
    kwu = " " + job.keywords.upper() + " "
    if " BONDS " in kwu or " MULLIK " in kwu:
        from pm7.bonds import bonds_and_mulliken

        final = res.get("optimized_geometry")
        xyz = job.coords if final is None else np.asarray(final, float).reshape(-1, 3)
        res.update(bonds_and_mulliken(job, xyz))
    if " ESP " in kwu:
        from pm7.esp import esp_job

        res.update(esp_job(job))
    static = " STATIC " in " " + job.keywords.upper() + " "
    if static:
        from pm7.static import static_polarizability

        res.update(static_polarizability(job))
    out = {
        "kind": "static"
        if static
        else "force"
        if job.force
        else (
            ("cosmoopt" if not job.one_scf else ("cosmograd" if job.grad else "cosmo"))
            if job.eps is not None
            else ("sp" if job.one_scf else "opt")
        ),
        "elements": [e for e in job.elements],
        "keywords": job.keywords,
    }
    out.update(res)
    if zi is not None:
        if xall is None:
            xall = formats.zmat_to_cart(zi.vals, zi.refs)
            zvals = zi.vals
        out["internal_coordinates"] = formats.cart_to_zmat(xall, zi.refs, zvals)
    with open(argv[2], "w") as f:
        json.dump(out, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
