"""Single-geometry evaluation (port of COMPFG): energy, charges, IP and dipole."""

from dataclasses import dataclass

import numpy as np

from . import corrections
from .cosmo import CosmoParams, CosmoModel
from .constants import A0, FPC_1, FPC_8, FPC_9, MASS
from .hamiltonian import Hamiltonian, build_hamiltonian
from .params import ELEMENTS
from .scf import ScfState, ScfResult, run_scf
from .system import Electrons, connectivity


@dataclass
class Evaluation:
    coords: np.ndarray
    heat: float  # kcal/mol
    scf: ScfResult
    ham: Hamiltonian
    atheat: float
    corrections: dict
    charges: np.ndarray
    ip: float
    dipole: float
    cosmo: CosmoModel | None = None


def base_atheat(z):
    return (
        sum(ELEMENTS[zz].eheat for zz in z)
        - sum(ELEMENTS[zz].eisol for zz in z) * FPC_9
    )


def atomic_charges(p, el):
    q = np.zeros(len(el.z))
    for i, zz in enumerate(el.z):
        a, b = el.offsets[i], el.offsets[i + 1]
        q[i] = ELEMENTS[zz].tore - float(np.sum(np.diag(p)[a:b]))
    return q


def dipole_moment(p, coords, el, q):
    """Port of DIPOLE (point-charge + sp/pd hybridisation terms), Debye."""
    return float(np.sqrt(np.sum(dipole_vector(p, coords, el, q) ** 2)))


def dipole_vector(p, coords, el, q):
    """The dipole vector of DIPOLE (Debye): hybridisation terms plus point charges, for a charged system about
    the centre of mass."""
    z = el.z
    n = len(z)
    coords = np.array(coords, float)
    chargd = abs(float(np.sum(q))) > 0.5
    if chargd:
        mass = np.array([MASS[zz] for zz in z])
        center = (mass[:, None] * coords).sum(axis=0) / mass.sum()
        coords = coords - center
    dip_h = np.zeros(3)
    dip_p = np.zeros(3)
    factdm = FPC_8 * FPC_1 * 1.0e-10
    for i in range(n):
        ei = ELEMENTS[z[i]]
        ia = el.offsets[i]
        nor = ei.natorb
        if nor > 1:
            hyfsp = 2.0 * ei.dd * A0 * FPC_8 * FPC_1 * 1.0e-10
            for j in range(3):
                dip_h[j] -= hyfsp * p[ia + 1 + j, ia]
            if nor == 9:
                xt = 1.0 / np.sqrt(3.0)
                hyfpd = 2.0 * ei.ddp[5] * A0 * FPC_8 * FPC_1 * 1.0e-10
                P = lambda a, b: p[
                    ia + a, ia + b
                ]  # orbital offsets within the atom (row, col)
                dx = P(5, 3) + P(4, 1) + P(8, 2) - xt * P(6, 1)
                dy = P(7, 3) - P(4, 2) + P(8, 1) - xt * P(6, 2)
                dz = P(5, 1) + P(7, 2) + 2.0 * xt * P(6, 3)
                dip_h[0] -= dx * hyfpd
                dip_h[1] -= dy * hyfpd
                dip_h[2] -= dz * hyfpd
        dip_p += q[i] * coords[i] * factdm
    return dip_h + dip_p


def ionization_potential(res, el):
    if el.uhf:
        eig_min = -res.eigs[el.nalpha - 1]
        if el.nbeta > 0:
            eig_min = min(eig_min, -res.eigb[el.nbeta - 1])
        return float(eig_min)
    eig_min = -res.eigs[el.nopen - 1]
    eig_min = min(eig_min, -res.eigs[el.nclose - 1])
    return float(eig_min)


def evaluate(
    job_z,
    coords,
    el,
    state=None,
    gnorm=0.0,
    precise=False,
    last=True,
    scfcrt=None,
    limscf=False,
    force=False,
    efield=None,
):
    coords = np.asarray(coords, float)
    ham = build_hamiltonian(job_z, coords, el.offsets, efield)
    corr = corrections.correction_energy(job_z, coords)
    atheat = base_atheat(job_z) + corr["total"]
    if state is None:
        state = ScfState()
    res = run_scf(
        ham,
        el,
        atheat,
        st=state,
        gnorm=gnorm,
        precise=precise,
        last=last,
        scfcrt=scfcrt,
        limscf=limscf,
        force=force,
    )
    heat = (res.ee + ham.enuclr) * FPC_9 + atheat
    q = atomic_charges(res.p, el)
    ip = ionization_potential(res, el)
    dip = dipole_moment(res.p, coords, el, q)
    return Evaluation(
        coords=coords,
        heat=heat,
        scf=res,
        ham=ham,
        atheat=atheat,
        corrections=corr,
        charges=q,
        ip=ip,
        dipole=dip,
    )


def evaluate_cosmo(
    job_z: list[int],
    coords: np.ndarray,
    el: Electrons,
    cp: CosmoParams,
    precise: bool = False,
    gnorm: float = 0.0,
    *,
    state: ScfState | None = None,
    last: bool = True,
    limscf: bool = False,
) -> Evaluation:
    """Rebuild the screening surface and run the SCF for a single geometry.

    MOPAC's COMPFG first solves the gas-phase system only on the first call
    of each job. Later calls inherit the solvent density at the previous
    geometry but always rebuild the cavity and charge operators.

    Args:
        job_z: Atomic numbers in input order.
        coords: Cartesian coordinates in Angstrom, one row per atom.
        el: Atomic orbital and electron occupations for this job.
        cp: Solvent dielectric and cavity parameters.
        precise: Apply MOPAC's PRECISE convergence thresholds.
        gnorm: Gradient norm supplied by the optimizer in kcal/mol/Angstrom.
        state: Mutable density history, shared across EF steps when supplied.
        last: Recompute final orbital energies for a reporting step.
        limscf: Allow the optimization driver's early energy exit.

    Returns:
        Solvated energy, density, electrostatic properties and active cavity.
    """
    import copy

    coords = np.asarray(coords, float)
    tore = [ELEMENTS[zz].tore for zz in job_z]
    model = CosmoModel(job_z, coords, el, cp, tore)
    coords = model.coord
    ham = build_hamiltonian(job_z, coords, el.offsets)
    corr = corrections.correction_energy(job_z, coords)
    atheat = base_atheat(job_z) + corr["total"]
    if state is None:
        state = ScfState()
    if state.nscf == 0:
        run_scf(
            ham,
            el,
            atheat,
            st=state,
            gnorm=gnorm,
            precise=precise,
            last=last,
            limscf=limscf,
        )
    ham2 = copy.copy(ham)
    ham2.h = model.add_to_h(ham.h)
    ham2.enuclr = ham.enuclr + model.enuc
    res = run_scf(
        ham2,
        el,
        atheat,
        st=state,
        gnorm=gnorm,
        precise=precise,
        last=last,
        limscf=limscf,
        fock_hook=model.fock,
    )
    heat = (res.ee + ham2.enuclr) * FPC_9 + atheat
    q = atomic_charges(res.p, el)
    ip = ionization_potential(res, el)
    dip = dipole_moment(res.p, coords, el, q)
    ev = Evaluation(
        coords=coords,
        heat=heat,
        scf=res,
        ham=ham2,
        atheat=atheat,
        corrections=corr,
        charges=q,
        ip=ip,
        dipole=dip,
    )
    ev.cosmo = model
    return ev
