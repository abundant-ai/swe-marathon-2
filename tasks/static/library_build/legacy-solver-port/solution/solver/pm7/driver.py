"""High-level jobs: single point and geometry optimisation, producing the AUX-style results."""

import numpy as np

from . import gradient
from .constants import MASS
from .energy import Evaluation, evaluate, evaluate_cosmo
from .cosmo import get_params
from .optimize import ef_minimize
from .scf import DEFAULT_ITERATION_LIMIT, ScfState
from .system import Electrons, Job


def single_point_cosmo(job: Job) -> dict[str, float | list[float]]:
    """Apply the solvent cavity at the given geometry without relaxation.

    Args:
        job: Cartesian single point with dielectric constant and optional GRAD.

    Returns:
        Gas-phase observable names evaluated in solution, plus cavity area
        and volume and any requested gradient components.
    """
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    kw = {}
    if job.rsolv is not None:
        kw["rsolv"] = job.rsolv
    if job.nspa is not None:
        kw["nspa"] = job.nspa
    if job.disex is not None:
        kw["disex"] = job.disex
    cp = get_params(job.eps, **kw)
    ev = evaluate_cosmo(z, job.coords, el, cp, precise=job.precise)
    out = {
        "heat_of_formation": ev.heat,
        "atom_charges": ev.charges.tolist(),
        "ionization_potential": ev.ip,
        "dipole": ev.dipole,
        "area": ev.cosmo.cav.area,
        "volume": ev.cosmo.cav.volume,
    }
    if job.grad:
        # DCART (gas-phase pair energies with the final, solvated density; useps is switched off
        # and the geometry is the unperturbed one) + DIEGRD (COSMO terms)
        g = gradient.cartesian_gradient(z, job.coords, el, ev.scf, job.precise)
        g = g + ev.cosmo.gradient(ev.scf.p)
        out = {"gradients": g.ravel()[job.flags.ravel() == 1].tolist(), **out}
    return out


def single_point(job: Job) -> dict[str, float | list[float] | str]:
    """Evaluate a single point, including recovery after ordinary SCF stalls.

    Args:
        job: Parsed Cartesian input with requested derivative flags.

    Returns:
        Scalar and per-atom observables for a converged calculation. A failed
        recovery returns just the status, so no stale values are presented.
    """
    if job.eps is not None:
        return single_point_cosmo(job)
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    ev = evaluate(
        z,
        job.coords,
        el,
        state=ScfState(recover_stalls=True),
        gnorm=0.0,
        precise=job.precise,
        last=True,
    )
    if ev.scf.niter > DEFAULT_ITERATION_LIMIT:
        return {"convergence_status": "unconverged"}
    out = {
        "convergence_status": "converged",
        "heat_of_formation": ev.heat,
        "atom_charges": ev.charges.tolist(),
        "ionization_potential": ev.ip,
        "dipole": ev.dipole,
    }
    if job.grad:
        g = gradient.cartesian_gradient(z, job.coords, el, ev.scf, job.precise)
        out["gradients"] = g.ravel()[job.flags.ravel() == 1].tolist()
    return out


def optimise(job: Job) -> tuple[dict[str, float | list[float]], dict[str, int | str]]:
    """Optimize a Cartesian molecule using EF on its gas or solvent surface.

    Args:
        job: Parsed input including variable flags and an optional dielectric.

    Returns:
        Output properties for the final geometry and optimizer diagnostics.
        A solvent search that exhausts its trust radius restarts from the
        input geometry with a fresh electronic state and shorter steps.
    """
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    state = ScfState()
    masses = np.array([MASS[zz] for zz in z])
    n = len(z)
    free = job.flags.ravel() == 1
    xfull = job.coords.ravel().copy()

    cp = get_params(job.eps) if job.eps is not None else None

    def sample(x: np.ndarray, last: bool, gnorm: float) -> Evaluation:
        """Evaluate the requested geometry with the current density history.

        Args:
            x: All Cartesian coordinates in input order, Angstrom.
            last: Request final orbital energies.
            gnorm: Previous gradient norm used to set SCF accuracy.

        Returns:
            Energy and electronic state at this geometry.
        """
        coords = x.reshape(n, 3)
        if cp is not None:
            return evaluate_cosmo(
                z,
                coords,
                el,
                cp,
                state=state,
                gnorm=gnorm,
                precise=job.precise,
                last=last,
                limscf=True,
            )
        return evaluate(
            z,
            coords,
            el,
            state=state,
            gnorm=gnorm,
            precise=job.precise,
            last=last,
            limscf=True,
        )

    def fun(
        xf: np.ndarray, last: bool, want_grad: bool, gnorm: float
    ) -> tuple[float, np.ndarray | None]:
        """Apply the free-coordinate mask to one EF energy and gradient evaluation.

        Args:
            xf: Free coordinates in Angstrom, flattened in atom order.
            last: Whether the optimizer requests final SCF accuracy.
            want_grad: Whether to compute the derivative at this point.
            gnorm: Previous gradient norm used to set SCF accuracy.

        Returns:
            Heat in kcal/mol and, if requested, the gradient in kcal/mol/Angstrom.
        """
        x = xfull.copy()
        x[free] = xf
        ev = sample(x, last, gnorm)
        if not want_grad:
            return ev.heat, None
        # DERIV calls GMETRY again. DCART uses the unperturbed geometry,
        # while DIEGRD uses the screening surface built by COSCAV.
        g = gradient.cartesian_gradient(z, x.reshape(n, 3), el, ev.scf, job.precise)
        if ev.cosmo is not None:
            g += ev.cosmo.gradient(ev.scf.p)
        return ev.heat, g.ravel()[free]

    xf, info = ef_minimize(fun, xfull[free], masses, tol2=job.gnorm_limit)
    if cp is not None and info["status"] == "trust":
        # Rebuilding a discrete solvent cavity can spoil the local EF
        # model. Do not carry a rejected trial's density into a restart.
        for radius in (0.12, 0.05):
            state = ScfState()
            xf, info = ef_minimize(
                fun, xfull[free], masses, tol2=job.gnorm_limit, dmax=radius
            )
            if info["status"] != "trust":
                break
    x = xfull.copy()
    x[free] = xf
    ev = sample(x, True, 0.0)
    out = {
        "heat_of_formation": ev.heat,
        "atom_charges": ev.charges.tolist(),
        "ionization_potential": ev.ip,
        "dipole": ev.dipole,
        "optimized_geometry": x.tolist(),
    }
    if ev.cosmo is not None:
        out.update(area=ev.cosmo.cav.area, volume=ev.cosmo.cav.volume)
    return out, info


def run_job(job: Job):
    if job.force:
        from .force import force_job

        return force_job(job)
    if job.one_scf:
        return single_point(job)
    out, _ = optimise(job)
    return out
