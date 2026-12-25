"""Multi-electron configuration interaction on top of the RHF (half-electron) SCF: port of MECI.

The original program (src/meci, src/SCF/iter.F90, src/output/writmo.F90) treats a job with C.I.=n, OPEN(m,n), EXCI,
BIRAD or an odd number of electrons with RHF like this:

1. The SCF is restricted.  ``nclose`` levels hold two electrons, the following ``nopen - nclose`` levels hold ``fract``
   electrons each (the average of the configurations that the C.I. will mix), see ``scf.py``.
2. After convergence the Fock matrix of that density is diagonalised once more and ``meci`` builds the C.I. in an
   active space of ``nmos`` consecutive M.O.s: all determinants with the given number of alpha and beta electrons, whose
   matrix is built from the M.O. energies, the two-electron integrals over the active M.O.s and a mean-field term
   that removes the average occupation ``occa`` (the SCF already contained it).  The root that is asked for (``ROOT=``,
   the multiplicity keyword) gives the C.I. energy ``summ``, which is added to the electronic energy.
3. The writer of the results corrects the SCF density for the C.I. (``mecip``) before the charges and the dipole are
   computed; the ionisation potential stays the Koopmans value of the SCF.

Energies are in eV, as in the original.  The optimizer reselects the requested root at each geometry.
"""

from dataclasses import dataclass, field, replace
from .system import Job
from itertools import combinations
from math import sqrt

import numpy as np

from . import corrections
from .constants import FPC_9
from .energy import atomic_charges, base_atheat, dipole_moment
from .hamiltonian import build_hamiltonian
from .scf import ScfState, run_scf

MAXCI = 10000  # largest number of configurations (readmo.F90)
LISTED_STATES = 10  # states of the spectrum that are reported


@dataclass
class CIResult:
    summ: float  # eV, energy of the selected root relative to the SCF reference (what MECI returns)
    eig: np.ndarray  # all state energies (eV), ascending
    ispin: (
        np.ndarray
    )  # multiplicity of every state (1 = singlet; 11 = not a pure spin state)
    root: int  # 0-based index of the selected state
    nstate: int  # number of states averaged in the density correction
    vectors: np.ndarray  # (lab, nstate) state vectors
    microa: np.ndarray  # (lab, nmos) alpha occupations
    microb: np.ndarray
    nalmat: np.ndarray
    nmos: int
    nelec: int
    occa: np.ndarray
    xy: np.ndarray = field(repr=False, default=None)
    rjkab11: float = 0.0


# ---------------------------------------------------------------------------------------------------------------
# integrals over the active molecular orbitals
def mo_integrals(ham, cact):
    """xy[i,j,k,l] = <ij|kl> over the active M.O.s (columns of cact), from the AO Coulomb operator of the Hamiltonian
    (one- and two-center NDDO integrals).  IJKL / PARTXY of the original."""
    n, m = cact.shape
    xy = np.zeros((m, m, m, m))
    for i in range(m):
        for j in range(i + 1):
            d = np.outer(cact[:, i], cact[:, j])
            d = 0.5 * (d + d.T)
            blk = cact.T @ ham.coulomb(d) @ cact  # <ij|kl> for all k, l
            xy[i, j] = blk
            xy[j, i] = blk
    return xy


# ---------------------------------------------------------------------------------------------------------------
# matrix elements between determinants (microstates); a and b are the alpha and beta occupation vectors
def _first_diff(u, v, start=0):
    for k in range(start, len(u)):
        if u[k] != v[k]:
            return k
    return len(u)


def _aababc(a1, b1, a2, xy, occa):
    nm = len(a1)
    i = _first_diff(a1, a2)
    ij = int(b1[i])
    j = i + 1
    while j < nm:
        if a1[j] != a2[j]:
            break
        ij += int(a1[j]) + int(b1[j])
        j += 1
    k = np.arange(nm)
    s = float(
        np.sum(
            (xy[i, j, k, k] - xy[i, k, j, k]) * (a1 - occa)
            + xy[i, j, k, k] * (b1 - occa)
        )
    )
    return -s if ij % 2 == 1 else s


def _babbbc(a1, b1, b2, xy, occa):
    nm = len(a1)
    i = _first_diff(b1, b2)
    ij = 0
    j = i + 1
    while j < nm:
        if b1[j] != b2[j]:
            break
        ij += int(a1[j]) + int(b1[j])
        j += 1
    ij += int(a1[j])
    k = np.arange(nm)
    s = float(
        np.sum(
            (xy[i, j, k, k] - xy[i, k, j, k]) * (b1 - occa)
            + xy[i, j, k, k] * (a1 - occa)
        )
    )
    return -s if ij % 2 == 1 else s


def _babbcd(a1, b1, a2, b2, xy):
    nm = len(a1)
    ij = 0
    i = 0
    while i < nm and not (b1[i] < b2[i]):
        i += 1
    j = i + 1
    while j < nm:
        if b1[j] < b2[j]:
            break
        ij += int(a2[j]) + int(b2[j])
        j += 1
    ij += int(a2[j])
    k = 0
    while k < nm and not (b1[k] > b2[k]):
        k += 1
    ll = k + 1
    while ll < nm:
        if b1[ll] > b2[ll]:
            break
        ij += int(a1[ll]) + int(b1[ll])
        ll += 1
    ij += int(a1[ll])
    one = 1.0 if ij % 2 == 0 else -1.0
    return (xy[i, k, j, ll] - xy[i, ll, j, k]) * one


def _aabacd(a1, b1, a2, b2, xy):
    nm = len(a1)
    ij = 0
    i = 0
    while i < nm and not (a1[i] < a2[i]):
        i += 1
    j = i + 1
    while j < nm:
        if a1[j] < a2[j]:
            break
        ij += int(a2[j]) + int(b2[j])
        j += 1
    k = 0
    while k < nm and not (a1[k] > a2[k]):
        k += 1
    ll = k + 1
    while ll < nm:
        if a1[ll] > a2[ll]:
            break
        ij += int(a1[ll]) + int(b1[ll])
        ll += 1
    ij += int(b2[i]) + int(b1[k])
    s = xy[i, k, j, ll] - xy[i, ll, k, j]
    return -s if ij % 2 == 1 else s


def _aabbcd(a1, b1, a2, b2, xy):
    """Returns (element, spin_flip_partner): the second value is True when the two determinants differ by an
    exchange of an alpha and a beta electron between the same two M.O.s (they enter <S**2>)."""
    nm = len(a1)
    i = _first_diff(a1, a2)
    j = _first_diff(a1, a2, i + 1)
    k = _first_diff(b1, b2)
    ll = _first_diff(b1, b2, k + 1)
    flip = i == k and j == ll and a1[i] != b1[i]
    if a1[i] < a2[i]:
        i, j = j, i
    if b1[k] < b2[k]:
        k, ll = ll, k
    xr = xy[i, j, k, ll]
    ij = 1
    if (i > k and j > ll) or (i <= k and j <= ll):
        ij = 0
    if i > k:
        ij += int(a1[k]) + int(b1[i])
    if j > ll:
        ij += int(a2[ll]) + int(b2[j])
    if i > k:
        i, k = k, i
    ij += int(np.sum(b1[i : k + 1] + a1[i : k + 1]))
    if j > ll:
        j, ll = ll, j
    ij += int(np.sum(b2[j : ll + 1] + a2[j : ll + 1]))
    return (-xr if ij % 2 == 1 else xr), flip


def _diagi(ma, mb, eiga, xy):
    """Energies of all microstates (DIAGI), without the reference energy."""
    nm = ma.shape[1]
    jm = np.einsum("iijj->ij", xy)
    km = np.einsum("ijij->ij", xy)
    jk = jm - km
    fa = ma.astype(float)
    fb = mb.astype(float)
    ta = eiga[None, :] + 0.5 * (fa @ jk.T) + fb @ jm.T
    tb = eiga[None, :] + fb @ np.tril(jk, -1).T
    return np.sum(fa * ta, axis=1) + np.sum(fb * tb, axis=1)


# ---------------------------------------------------------------------------------------------------------------
def _fortran_nint(x):
    return int(np.floor(x + 0.5)) if x >= 0 else -int(np.floor(-x + 0.5))


def active_space(el, spec):
    """The first part of MECI: size of the active space, its occupation, the number of M.O.s below it."""
    nclose, nopen, fract, norbs = el.nclose, el.nopen, el.fract, el.norbs
    ndoubl = 99
    if spec["ndoubl"] is not None:
        nmos = spec["nmos"]
        ndoubl = min(spec["ndoubl"], nclose)
    elif spec["nmos"] is not None:
        nmos = spec["nmos"]
    else:
        nmos = nopen - nclose
    nmos = min(nmos, norbs)
    if ndoubl == 99:
        j = max(min((nclose + nopen + 1) // 2 - (nmos - 1) // 2, norbs - nmos + 1), 1)
    else:
        j = nclose - ndoubl + 1
        if fract > 1.99:
            j += 1
    occa = np.zeros(nmos)
    n = 0
    if nclose - j + 1 > 0:
        occa[: nclose - j + 1] = 1.0
        n = nclose - j + 1
    j = max(j, nclose + 1)
    if nopen - j + 1 > 0:
        occa[n : nopen - j + 1 + n] = fract * 0.5
    xx = 2.0 * float(np.sum(occa))
    ne = _fortran_nint(xx)
    nelec = (el.nelecs - ne + 1) // 2
    return nmos, occa, xx, ne, nelec


def microstates(nmos, nalpha, nbeta):
    """All determinants: every way of putting nalpha alpha and nbeta beta electrons into nmos M.O.s."""

    def to_occ(count):
        combs = list(combinations(range(nmos), count))
        occ = np.zeros((len(combs), nmos), dtype=np.int8)
        for r, idx in enumerate(combs):
            occ[r, list(idx)] = 1
        return occ

    oa, ob = to_occ(nalpha), to_occ(nbeta)
    ma = np.repeat(oa, len(ob), axis=0)
    mb = np.tile(ob, (len(oa), 1))
    return ma, mb


def run_meci(el, ham, c, eigs, spec):
    """MECI for the converged SCF (orbitals c, orbital energies eigs).  Raises ValueError where the original stops."""
    nmos, occa, xx, ne, nelec = active_space(el, spec)
    norbs = el.norbs
    if nelec < 0:
        raise ValueError(
            "NUMBER OF ELECTRONS IN M.O.S BELOW ACTIVE SPACE IS LESS THAN ZERO"
        )
    if nelec + nmos > norbs:
        raise ValueError(
            "UPPER BOUND OF ACTIVE SPACE IS GREATER THAN THE NUMBER OF ORBITALS"
        )
    if not spec["geook"] and nelec > 0:
        if abs(eigs[nelec] - eigs[nelec - 1]) < 2e-2 or (
            nelec + 1 + nmos < norbs
            and abs(eigs[nelec + nmos] - eigs[nelec + nmos - 1]) < 2e-2
        ):
            raise ValueError("DEGENERATE ENERGY LEVELS DETECTED IN MECI")
    cact = c[:, nelec : nelec + nmos]
    xy = mo_integrals(ham, cact)
    rjkab = np.einsum("iijj->ij", xy)
    rjkaa = rjkab - np.einsum("ijij->ij", xy)
    eiga = eigs[nelec : nelec + nmos] - (rjkaa + rjkab) @ occa
    # reference energy of the (fractionally) occupied active space
    gse = 0.0
    for i in range(nmos):
        gse += eiga[i] * occa[i] * 2.0 + xy[i, i, i, i] * occa[i] * occa[i]
        for j in range(i + 1, nmos):
            gse += 2.0 * (2.0 * xy[i, i, j, j] - xy[i, j, i, j]) * occa[i] * occa[j]
    msdel = 0 if spec.get("ms0") else el.msdel
    if msdel == 0 and ne % 2 == 1:
        msdel = 1
    nupp = (ne + msdel) // 2
    ndown = ne - nupp
    if nupp * ndown < 0 or nupp > nmos or ndown > nmos:
        raise ValueError("IMPOSSIBLE VALUE OF DELTA S")
    ma, mb = microstates(nmos, nupp, ndown)
    limci = spec.get("limci", 0)
    if limci:
        # PERM drops alpha (beta) strings more than limci occupations from the first; MECI then drops the
        # determinants whose alpha plus beta changes exceed limci
        da = np.abs(ma.astype(int) - ma[0]).sum(axis=1)
        db = np.abs(mb.astype(int) - mb[0]).sum(axis=1)
        keep = (da <= limci) & (db <= limci) & (da + db <= limci)
        ma, mb = ma[keep], mb[keep]
    lab = len(ma)
    if lab > MAXCI:
        raise ValueError("Too many configurations requested")
    diag = _diagi(ma, mb, eiga, xy) - gse
    nalmat = ma.sum(axis=1).astype(int)
    spin = 4.0 * np.sum(ma.astype(int) * mb, axis=1) - (xx - 2 * nalmat) ** 2
    lroot = spec["root"]
    if lab < lroot:
        raise ValueError("C.I. IS OF SIZE LESS THAN ROOT SPECIFIED")
    # ---- the C.I. matrix
    mai, mbi = ma.astype(np.int16), mb.astype(np.int16)
    ix = np.zeros((lab, lab), dtype=np.int16)
    iy = np.zeros((lab, lab), dtype=np.int16)
    for k in range(nmos):
        ix += np.abs(mai[:, k][:, None] - mai[:, k][None, :])
        iy += np.abs(mbi[:, k][:, None] - mbi[:, k][None, :])
    tot = ix + iy
    ok = (tot <= 4) & (nalmat[:, None] == nalmat[None, :])
    cimat = np.zeros((lab, lab))
    partners = [
        [] for _ in range(lab)
    ]  # spin-flip partners jd <= id of every determinant id (ISPQR)
    ii, jj = np.nonzero(np.tril(ok))
    for r, s in zip(ii, jj):
        a1, b1, a2, b2 = ma[r], mb[r], ma[s], mb[s]
        t = tot[r, s]
        if t == 4:
            if ix[r, s] == 0:
                v = _babbcd(a1, b1, a2, b2, xy)
            elif ix[r, s] == 2:
                v, flip = _aabbcd(a1, b1, a2, b2, xy)
                if flip:
                    partners[r].append(s)
            else:
                v = _aabacd(a1, b1, a2, b2, xy)
        elif ix[r, s] == 2:
            v = _aababc(a1, b1, a2, xy, occa)
        elif iy[r, s] == 2:
            v = _babbbc(a1, b1, b2, xy, occa)
        elif t == 0:
            v = diag[r]
        else:
            continue
        cimat[r, s] = v
        cimat[s, r] = v
    # exact degeneracies upset the original's diagonaliser: it perturbs the diagonal
    idx = np.arange(1, lab + 1)
    cimat[np.arange(lab), np.arange(lab)] += 1.0e-10 * idx * (-1.0) ** idx
    eig, conf = np.linalg.eigh(cimat)
    # ---- spin of every state (the first call of MECI in a job reports all of them)
    ispin = np.zeros(lab, dtype=int)
    pr = np.array([r for r in range(lab) for _ in partners[r]], dtype=int)
    ps = np.array([s for r in range(lab) for s in partners[r]], dtype=int)
    for st in range(lab):
        v = conf[:, st]
        x = (
            0.5 * xx
            - float(np.sum(v * v * spin)) * 0.25
            + 2.0 * float(np.sum(v[pr] * v[ps]))
        )
        y = (-1.0 + sqrt(max(1.0 + 4.0 * x, 0.0))) * 0.5
        k = _fortran_nint(y * 2.0 + 1.0)
        ispin[st] = 11 if abs(k - y * 2.0 - 1.0) > 0.2 else min(k, 11)
    # ---- root selection: no symmetry labels are used (C1), so every state is its own level
    smult = spec["smult"]
    iroot = 0
    jroot = 1
    root = None
    for st in range(lab):
        if smult < 0 or ispin[st] == smult:
            iroot += 1
            if iroot >= lroot and jroot <= lroot:
                root = st
                break
            jroot = iroot
    if root is None:
        raise ValueError("ROOT REQUESTED DOES NOT EXIST IN C.I.")
    k = root
    nst = None
    while k <= min(lab - 1, root + 22):
        if abs(eig[k] - eig[root]) > 1e-2:
            nst = k - root
            break
        k += 1
    if nst is None:
        nst = min(lab - 1, root + 4) + 1 - root
    return CIResult(
        summ=float(eig[root]),
        eig=eig,
        ispin=ispin,
        root=root,
        nstate=nst,
        vectors=conf[:, root : root + nst],
        microa=ma,
        microb=mb,
        nalmat=nalmat,
        nmos=nmos,
        nelec=nelec,
        occa=occa,
        xy=xy,
        rjkab11=float(rjkab[0, 0]),
    )


def density_correction(res, cact):
    """MECIP: change of the total density matrix caused by the C.I. (state averaged over the nstate degenerate states)."""
    nm, lab, nst = res.nmos, len(res.microa), res.nstate
    ma, mb, vec = res.microa.astype(int), res.microb.astype(int), res.vectors
    ix = np.zeros((lab, lab), dtype=int)
    iy = np.zeros((lab, lab), dtype=int)
    for k in range(nm):
        ix += np.abs(ma[:, k][:, None] - ma[:, k][None, :])
        iy += np.abs(mb[:, k][:, None] - mb[:, k][None, :])
    dp = np.zeros((nm, nm))
    dp[np.arange(nm), np.arange(nm)] = -2.0 * res.occa
    gram = vec @ vec.T  # sum over the averaged states of c(id) c(jd)
    same_spin = res.nalmat[:, None] == res.nalmat[None, :]
    ok = np.tril(same_spin & (ix + iy <= 2))
    for r, s in zip(*np.nonzero(ok)):
        w = gram[r, s] / nst
        if ix[r, s] == 2:
            i = _first_diff(ma[r], ma[s])
            ij = int(mb[r, i])
            j = i + 1
            while j < nm:
                if ma[r, j] != ma[s, j]:
                    break
                ij += int(ma[r, j]) + int(mb[r, j])
                j += 1
            dp[j, i] += w * (1 - 2 * (ij % 2))
        elif iy[r, s] == 2:
            i = _first_diff(mb[r], mb[s])
            ij = 0
            j = i + 1
            while j < nm:
                if mb[r, j] != mb[s, j]:
                    break
                ij += int(ma[r, j]) + int(mb[r, j])
                j += 1
            ij += int(ma[r, j])
            dp[j, i] += w * (1 - 2 * (ij % 2))
        else:
            dp[np.arange(nm), np.arange(nm)] += (ma[r] + mb[r]) * w
    dp = np.tril(dp) + np.tril(dp, -1).T
    return cact @ dp @ cact.T


def ionisation_potential(eigs, el, rjkab11):
    """Koopmans value of the SCF, with the correction of the original for a single open level."""
    nopen, nclose = el.nopen, el.nclose
    eionis = 0.0
    if el.nelecs == 1:
        eionis = -eigs[0]
    elif el.nelecs > 1:
        if nopen > 0:
            eionis = -eigs[nopen - 1]
        if nclose > 0:
            eionis = min(eionis, -eigs[nclose - 1])
    i = nopen if el.fract > 1.99 else nclose
    nopn = nopen - i
    if nopn == 1:
        eionis += 0.5 * rjkab11
    return float(eionis)


def single_point_ci(job: Job) -> dict[str, int | float | list[float] | list[int]]:
    """Evaluate the selected CI state at the supplied coordinates.

    Args:
        job: Cartesian molecule, charge and CI state specification.

    Returns:
        PM7 properties and CI spectrum with the selected root's multiplicity.
    """
    from .system import Electrons

    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel, ci=job.ci)
    coords = np.asarray(job.coords, float)
    ham = build_hamiltonian(z, coords, el.offsets)
    corr = corrections.correction_energy(z, coords)
    atheat = base_atheat(z) + corr["total"]
    res = run_scf(
        ham,
        el,
        atheat,
        st=ScfState(),
        gnorm=0.0,
        precise=job.precise,
        last=True,
        # Centered differences amplify SCF noise. Preserve the original single-point stop.
        scfcrt=None if job.one_scf else 1.0e-9,
    )
    ci = run_meci(el, ham, res.c, res.eigs, job.ci)
    heat = (res.ee + ci.summ + ham.enuclr) * FPC_9 + atheat
    cact = res.c[:, ci.nelec : ci.nelec + ci.nmos]
    p = res.p + density_correction(ci, cact)
    q = atomic_charges(p, el)
    nl = min(len(ci.eig), LISTED_STATES)
    return {
        "heat_of_formation": heat,
        "atom_charges": q.tolist(),
        "ionization_potential": ionisation_potential(res.eigs, el, ci.rjkab11),
        "dipole": dipole_moment(p, coords, el, q),
        "state_energy": float(ci.eig[ci.root]),
        "state_multiplicity": int(ci.ispin[ci.root]),
        "excitation_energy": float(ci.eig[ci.root] - ci.eig[0]),
        "state_energies": (ci.eig[:nl] - ci.eig[0]).tolist(),
        "state_multiplicities": [int(s) for s in ci.ispin[:nl]],
        "n_configurations": int(len(ci.eig)),
    }


def optimise_ci(job: Job) -> dict[str, int | float | list[float] | list[int]]:
    """Relax a selected CI state with a centered Cartesian energy derivative.

    Args:
        job: Free Cartesian geometry and spin-filtered active-space request.

    Returns:
        Final observables and flattened optimized coordinates in input order.
        Each stencil sample diagonalizes its own CI matrix so the requested
        root is reselected using that geometry's spectrum.
    """
    from .constants import MASS
    from .optimize import ef_minimize

    def sample(
        position: np.ndarray, last: bool, want_grad: bool, gnorm: float
    ) -> tuple[float, np.ndarray | None]:
        """Evaluate one EF proposal at full precision.

        Args:
            position: Flattened Cartesian trial point in Angstrom.
            last: Final-evaluation flag. All evaluations use the same precision.
            want_grad: Skip differencing during energy-only evaluations.
            gnorm: Previous force norm supplied by the common EF interface.

        Returns:
            Heat of formation and optional derivatives in kcal/mol/Angstrom.
        """
        coords = position.reshape(-1, 3)
        heat = single_point_ci(replace(job, coords=coords))["heat_of_formation"]
        if not want_grad:
            return heat, None
        gradient = np.zeros_like(position)
        for index in range(len(position)):
            delta = np.zeros_like(coords)
            delta.flat[index] = 0.00015
            plus = single_point_ci(replace(job, coords=coords + delta))
            minus = single_point_ci(replace(job, coords=coords - delta))
            gradient[index] = (
                plus["heat_of_formation"] - minus["heat_of_formation"]
            ) / (2 * delta.flat[index])
        return heat, gradient

    masses = np.array([MASS[z] for z in job.z])
    # A trial step may split a nearly degenerate orbital pair at an active
    # space boundary. Restart on a different EF trajectory, keeping the same
    # electronic selection and the same degeneracy guard at every point.
    for radius in (0.2, 0.05, 0.08):
        try:
            flat, report = ef_minimize(
                sample,
                job.coords.ravel(),
                masses,
                tol2=job.gnorm_limit,
                dmax=radius,
                maxcycles=80,
            )
            if report["status"] in {"gradient", "already optimised", "stationary"}:
                break
        except ValueError as error:
            if "DEGENERATE ENERGY LEVELS" not in str(error) or radius == 0.08:
                raise
    final = single_point_ci(replace(job, coords=flat.reshape(-1, 3)))
    final["optimized_geometry"] = flat.tolist()
    return final
