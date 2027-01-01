"""Geometry optimization of protein-size systems with a fixed number of cycles (CYCLES=n, no 1SCF).

The original program optimizes a system of more than 100 variables with its L-BFGS driver (``pm7/lbfgs.py``): every
cycle is one SCF and one gradient, and the energy and gradient of every cycle are what the optimizer sees, so the numbers
after n cycles contain the original's SCF error of each cycle, not only its fixed point.  Two parts are therefore
reproduced as they are:

* The SCF is the original's ITER loop (``pm7/scf.py``, the same one the small molecules use: convergence test that depends
  on the gradient norm of the previous cycle, density of the previous cycle as the starting guess, extrapolation and level
  shift), run on the Fock matrix of the large-system machinery of ``pm7/scale.py`` (exact two-center integrals closer
  than 7 A, point charges beyond).  Without it the first quasi-Newton step already differs by 4e-4 A, and a decision of the
  optimizer in cycle 4 (the skipped update that follows the 1e-5 trial step) goes the other way.
* The gradient is the original's (``dcart``/``dhc``): the derivative of the energy with the final density held fixed, taken
  pair by pair, plus the derivatives of the post-SCF corrections.
  - Atom pairs closer than 7 A: the forward-difference stencil of the original on the pair energy (one-electron,
    two-center two-electron and core-core terms, exact NDDO integrals).
  - Beyond 7 A the two-center terms are point charges (monopole Coulomb, the point-charge exchange of the shell up to
    ``rk`` and the tail of the core-core term): analytic derivatives of those expressions, which is what the pair energies of
    the original reduce to there.
  - Dispersion: analytic derivative of the pair sum; hydrogen-bond and amide-torsion terms: the finite differences of
    ``pm7/corrections.py`` (the original's own, which are not exact derivatives of the hydrogen-bond energy).

The ITER loop is dense (full diagonalization every iteration), so it is used up to ``DENSE_OPT_MAX`` orbitals; above that
the SCF is converged to 1e-7 by the divide-and-conquer code, which gives the same first quasi-Newton step to about 1e-3 A
but not the original's SCF error (jobs above the limit are out of scope).
"""

import os
import time

import numpy as np
import scipy.sparse as sp
from scipy.spatial import cKDTree

from . import method
from . import corrections as C
from . import scale, scale_corr
from .constants import A0, EV, FPC_9
from .energy import base_atheat
from .lbfgs import mopac_lbfgs
from .overlap import h1elec
from .params import ELEMENTS
from .scf import ScfState, run_scf
from .twocenter import ccrep, pair_integrals

DENSE_OPT_MAX = 3000  # orbitals: the dense ITER emulation is used up to this size
CHNGE = 1.0e-4
CHNGE2 = 0.5 * CHNGE
VERBOSE = bool(os.environ.get("PM7_VERBOSE"))

_G = {}


def log(*a):
    if VERBOSE:
        print("[popt %.1fs]" % (time.time() - scale._T0), *a, flush=True)


# ------------------------------------------------------------------------------ pair part
def _pair_energy(zi, zj, xi, xj, pii, pjj, pij):
    """dhc for a closed shell: pair energy (eV) with fixed alpha-density blocks of the pair."""
    W, Vi, Vj, enuc = pair_integrals(zi, zj, xi, xj)
    hres = h1elec(zi, zj, xi, xj)
    if W.size:
        jii = np.einsum("mnls,ls->mn", W, 2.0 * pjj)
        jjj = np.einsum("mnls,mn->ls", W, 2.0 * pii)
        k = np.einsum("mnls,ns->ml", W, pij)
    else:
        jii = np.zeros_like(pii)
        jjj = np.zeros_like(pjj)
        k = np.zeros_like(pij)
    e = np.sum(pii * (2.0 * Vi + jii))
    e += np.sum(pjj * (2.0 * Vj + jjj))
    e += 2.0 * np.sum(pij * (2.0 * hres - k))
    return float(e) + enuc


def _grad_worker(args):
    ci, lo, hi = args
    c = _G["classes"][ci]
    z, xyz, P = _G["z"], _G["xyz"], _G["P"]
    ia, ib = c.iA_n[lo:hi], c.iB_n[lo:hi]
    pii = P[c.pDA[lo:hi]]
    pjj = P[c.pDB[lo:hi]]
    pij = P[c.pU_n[lo:hi]]
    out = np.zeros((hi - lo, 3))
    precise = _G.get("precise", False)
    for q in range(hi - lo):
        i, j = ia[q], ib[q]
        xi0 = xyz[i]
        if precise:
            for k in range(3):
                xi = xi0.copy()
                xi[k] -= CHNGE2
                aa = _pair_energy(z[i], z[j], xi, xyz[j], pii[q], pjj[q], pij[q])
                xi = xi0.copy()
                xi[k] += CHNGE2
                ee = _pair_energy(z[i], z[j], xi, xyz[j], pii[q], pjj[q], pij[q])
                out[q, k] = (aa - ee) * FPC_9 / CHNGE
            continue
        xjs = xyz[j] + CHNGE2
        aa = _pair_energy(z[i], z[j], xi0, xjs, pii[q], pjj[q], pij[q])
        for k in range(3):
            xi = xi0.copy()
            xi[k] += CHNGE
            ee = _pair_energy(z[i], z[j], xi, xjs, pii[q], pjj[q], pij[q])
            out[q, k] = (aa - ee) * FPC_9 / CHNGE
    return ci, lo, out


def near_pair_gradient(bc, P, precise=False):
    """Forward-difference pair gradient of the exact (closer than 7 A) pairs; (n,3) kcal/mol/A."""
    tasks = []
    for ci, c in enumerate(bc.classes):
        nn = c.nn
        if not nn:
            continue
        chunk = max(50, min(1000, nn // (bc.nthreads * 6) + 1))
        for lo in range(0, nn, chunk):
            tasks.append((ci, lo, min(nn, lo + chunk)))
    _G.update(classes=bc.classes, z=bc.z, xyz=bc.xyz, P=P, precise=precise)
    res = scale._run_tasks(_grad_worker, tasks, bc.nthreads if len(tasks) > 1 else 1)
    _G.clear()
    g = np.zeros((bc.nat, 3))
    for ci, lo, out in res:
        c = bc.classes[ci]
        ia, ib = c.iA_n[lo : lo + len(out)], c.iB_n[lo : lo + len(out)]
        np.add.at(g, ia, -out)
        np.add.at(g, ib, out)
    return g


def far_pair_gradient(bc, P):
    """Analytic gradient of the point-charge terms beyond 7 A: monopole Coulomb of everything beyond RNEAR, point-charge
    exchange of the shell RNEAR..rk and the tail of the core-core repulsion."""
    nat, xyz = bc.nat, bc.xyz
    pop = np.bincount(bc.orb_atom, weights=2.0 * P[bc.diagpos], minlength=nat)
    q = bc.tore - pop
    g = np.zeros((nat, 3))
    c0 = EV * A0
    step = 256
    for s in range(0, nat, step):
        d = xyz[s : s + step, None, :] - xyz[None, :, :]
        r2 = (d * d).sum(-1)
        far = r2 >= scale.RNEAR**2
        inv3 = np.zeros_like(r2)
        inv3[far] = 1.0 / (r2[far] * np.sqrt(r2[far]))
        w = q[s : s + step, None] * q[None, :] * inv3
        g[s : s + step] += -c0 * (w[:, :, None] * d).sum(1) * FPC_9
    # point-charge exchange: E = -2 pt(r) sum P_AB^2 over the pairs between RNEAR and rk (P alpha density)
    for c in bc.classes:
        nn = c.nn
        m = len(c.iA) - nn
        if m <= 0:
            continue
        ia, ib = c.iA_m, c.iB_m
        p2 = (P[c.pU[nn:]] ** 2).sum(axis=(1, 2))
        d = xyz[ia] - xyz[ib]
        r = np.sqrt((d * d).sum(1))
        # dE/dx_A = -2 p2 * dpt/dr * d/r,  dpt/dr = -pt/r
        coef = 2.0 * p2 * (c.pt_m / r) / r * FPC_9
        gi = coef[:, None] * d
        np.add.at(g, ia, gi)
        np.add.at(g, ib, -gi)
    g += _ccrep_tail_gradient(bc)
    return g


def _ccrep_tail_gradient(bc, rmax=16.0):
    g = np.zeros((bc.nat, 3))
    zs = sorted(set(bc.z))
    xyz = bc.xyz
    rg = np.linspace(scale.RNEAR, rmax, 1801)
    for ia_, za in enumerate(zs):
        for zb in zs[ia_:]:
            ea, eb = ELEMENTS[za], ELEMENTS[zb]
            pt = EV * A0 / rg
            tab = (
                np.array([ccrep(za, zb, r, p) for r, p in zip(rg, pt)])
                - ea.tore * eb.tore * pt
            )
            if np.abs(tab).max() < 1e-10:
                continue
            ok = np.nonzero(np.abs(tab) > 1e-10)[0]
            rc = rg[ok.max()]
            dtab = np.gradient(tab, rg)
            ia = np.nonzero(bc.zarr == za)[0]
            ib = np.nonzero(bc.zarr == zb)[0]
            sd = cKDTree(xyz[ia]).sparse_distance_matrix(
                cKDTree(xyz[ib]), rc, output_type="coo_matrix"
            )
            a, b, r = ia[sd.row], ib[sd.col], sd.data
            m = r >= scale.RNEAR
            if za == zb:
                m &= a < b
            a, b, r = a[m], b[m], r[m]
            if not len(r):
                continue
            de = np.interp(r, rg, dtab) * FPC_9
            d = xyz[a] - xyz[b]
            gi = (de / r)[:, None] * d
            np.add.at(g, a, gi)
            np.add.at(g, b, -gi)
    return g


# ------------------------------------------------------------------------------ corrections
def dispersion_gradient(z, xyz, nbonds):
    """Analytic gradient of the PM6_DH dispersion pair sum (kcal/mol/A), same pair set and parameters as
    ``scale_corr.dispersion_total``."""
    n = len(z)
    tid = np.empty(n, dtype=int)
    keys = {}
    reps = []
    for a in range(n):
        key = (z[a], 4 if (z[a] == 6 and nbonds[a] == 4) else 0)
        if key not in keys:
            keys[key] = len(reps)
            reps.append(a)
        tid[a] = keys[key]
    nt = len(reps)
    c6t = np.zeros((nt, nt))
    r0t = np.zeros((nt, nt))
    for p in range(nt):
        for q in range(nt):
            a, b = reps[p], reps[q]
            ni, nj = z[a], z[b]
            c6i = (0.95 if nbonds[a] == 4 else 1.65) if ni == 6 else C._C6[ni]
            c6j = (0.95 if nbonds[b] == 4 else 1.65) if nj == 6 else C._C6[nj]
            ni_, nj_ = C._NEFF[ni], C._NEFF[nj]
            c6t[p, q] = (
                2.0
                * (c6i**2 * c6j**2 * ni_ * nj_) ** (1.0 / 3.0)
                / ((c6i * nj_**2) ** (1.0 / 3.0) + (c6j * ni_**2) ** (1.0 / 3.0))
            )
            r0t[p, q] = (
                (C._R0[ni] ** 3 + C._R0[nj] ** 3)
                / (C._R0[ni] ** 2 + C._R0[nj] ** 2)
                / 1000.0
                * 2.0
            )
    g = np.zeros((n, 3))
    step = 256
    cols = np.arange(n)
    for s0 in range(0, n, step):
        s1 = min(n, s0 + step)
        d = xyz[s0:s1, None, :] - xyz[None, s0:, :]
        r2 = (d * d).sum(-1)
        ii = np.arange(s0, s1)[:, None]
        jj = cols[None, s0:]
        m = (jj > ii) & (r2 < 100.0**2)
        ri, ci = np.nonzero(m)
        dv = d[ri, ci]
        rang = np.sqrt(r2[ri, ci])
        u = rang * 0.1
        c6 = c6t[tid[s0 + ri], tid[s0 + ci]]
        r0 = r0t[tid[s0 + ri], tid[s0 + ci]]
        arg = -C._ALPHA * (u / (C._S * r0) - 1.0)
        damp = 1.0 / (1.0 + np.exp(arg))
        ddamp = C._ALPHA / (C._S * r0) * damp * (1.0 - damp)  # d damp / d u
        # e = -c6 u^-6 damp / (1000*4.184) * cscale ;  de/dr_angstrom = de/du * 0.1
        dedu = -c6 * (-6.0 * u**-7 * damp + u**-6 * ddamp) / (1000.0 * 4.184)
        de = dedu * 0.1 * C._CSCALE
        gi = (de / rang)[:, None] * dv
        np.add.at(g, s0 + ri, gi)
        np.add.at(g, s0 + ci, -gi)
    return g


def hbond_gradient(z, xyz, delta=1.0e-5):
    """E_hb gradient as Hydrogen_bond_corrections computes it (forward differences of the active records)."""
    n = len(z)
    grad = np.zeros((n, 3))
    if not any(zz in (7, 8) for zz in z):
        return grad
    xyz = np.array(xyz, float)
    pairs = scale_corr.find_hbonds(z, xyz)
    rows = scale_corr.setup_dh_plus(z, xyz, pairs)
    for rec in rows:
        s = C.eh_plus(z, xyz, rec)
        if s < -0.01:
            hb = rec["hb"]
            dlist = []
            for c in range(1, 10):
                if hb[c] >= 0 and hb[c] not in dlist:
                    dlist.append(hb[c])
            h = hb[9]
            for k in dlist:
                if float(np.sum((xyz[h] - xyz[k]) ** 2)) < 8.0**2:
                    for i in range(3):
                        xyz[k, i] += delta
                        s1 = C.eh_plus(z, xyz, rec)
                        if abs(s1) > 1.0e-5:
                            grad[k, i] += (s1 - s) / delta
                        xyz[k, i] -= delta
    return grad


def correction_gradient(z, xyz):
    nbonds, ibonds = scale_corr.connectivity(z, xyz)
    g = (
        C.c_triple_bond_gradient(z, xyz, ibonds)
        if method.PM6_FAMILY
        else np.zeros((len(z), 3))
    )
    nh = scale_corr.setup_nhco(z, xyz)
    g = g + C.nhco_gradient(z, xyz, nh)
    if method.PM6:
        g = g + C.nsp2_gradient(z, xyz, nbonds, ibonds)
    if not method.PM7:
        return g
    g = g + dispersion_gradient(z, xyz, nbonds)
    return g + hbond_gradient(z, xyz)


# ------------------------------------------------------------------------------ energy and gradient
class _Density:
    """The converged alpha density of one cycle, kept as the starting guess of the next one."""

    def __init__(self, bc):
        self.P, self.indices, self.indptr, self.norb = (
            bc.P.copy(),
            bc.indices,
            bc.indptr,
            bc.norb,
        )

    def density_on(self, other):
        N = self.norb
        Pm = sp.csr_matrix((self.P, self.indices, self.indptr), shape=(N, N))
        return np.asarray(Pm[other.rows_, other.indices]).ravel()


class _BigHam:
    """The two-electron machinery of ``scale.BigCalc`` seen as the dense Hamiltonian that ``scf.run_scf`` expects (closed
    shell: the Coulomb and exchange parts are returned together by ``coulomb``)."""

    def __init__(self, bc):
        n = bc.norb
        self.bc = bc
        bc.build_onecenter()
        self.h = sp.csr_matrix((bc.H, bc.indices, bc.indptr), shape=(n, n)).toarray()
        self.enuclr = bc.enuclr

    def coulomb(self, p):
        bc = self.bc
        pt = p[bc.rows_, bc.indices]
        g = bc.twoel(pt, 0.5 * pt)
        n = bc.norb
        return sp.csr_matrix((g, bc.indices, bc.indptr), shape=(n, n)).toarray()

    @staticmethod
    def exchange(pa):
        return 0.0


class ProteinEG:
    """Heat of formation and gradient of a protein at a geometry (the work of one cycle of the original)."""

    def __init__(self, z, charge, tol=None, precise=False, emulate=True):
        self.precise = precise
        self.iter_state = ScfState() if emulate else None
        self.gnorm = 0.0
        self.z = list(z)
        self.charge = charge
        self.tol = tol
        self.nevals = 0
        self.prev = None

    def _converged_scf(self, bc):
        """SCF converged to a density change of 1e-7 (exact diagonalization up to the size of scale.DENSE_MAX_ORBS, the
        divide-and-conquer SCF above it), started from the density of the previous cycle."""
        dense = bc.norb <= scale.DENSE_MAX_ORBS
        if dense:
            kw = {"mode": "dense", "tol": self.tol or 1e-7, "stall": 0.0}
            if self.prev is not None:
                kw["guess"] = self.prev.density_on(bc)
        else:
            kw = {
                "mode": "dc",
                "buffer": 9.0,
                "small_buffer": 6.0,
                "tol": self.tol or 2e-4,
                "stall": 0.0,
            }
        heat = bc.scf(**kw)
        self.prev = _Density(bc) if dense else None
        return heat, bc.P

    def _iter_scf(self, bc):
        """The SCF of the original (ITER, with its convergence test that depends on the gradient norm of the previous
        cycle), started from the density of the previous cycle."""
        ham = _BigHam(bc)
        res = run_scf(
            ham, bc.el, bc.atheat, st=self.iter_state, gnorm=self.gnorm, last=False
        )
        heat = (res.ee + ham.enuclr) * FPC_9 + bc.atheat
        self.niter = res.niter
        return heat, res.pa[bc.rows_, bc.indices]

    def evaluate(self, xyz, want_grad=True):
        xyz = np.asarray(xyz, float).reshape(-1, 3)
        z = self.z
        t0 = time.time()
        bc = scale.BigCalc(z, xyz, self.charge)
        corr = scale_corr.correction_energy(z, xyz)
        bc.atheat = base_atheat(z) + corr["total"]
        bc.build_static()
        if self.iter_state is not None and bc.norb <= DENSE_OPT_MAX:
            heat, P = self._iter_scf(bc)
        else:
            heat, P = self._converged_scf(bc)
        t1 = time.time()
        log(f"scf {t1 - t0:.1f}s heat {heat:.5f}")
        self.nevals += 1
        if not want_grad:
            return heat, None
        g = near_pair_gradient(bc, P, self.precise)
        t2 = time.time()
        g += far_pair_gradient(bc, P)
        g += correction_gradient(z, xyz)
        log(f"gradient {time.time() - t1:.1f}s (pairs {t2 - t1:.1f}s)")
        self.gnorm = float(np.linalg.norm(g))
        return heat, g


def optimise_protein(job, cycles, emulate=True):
    """CYCLES=cycles geometry optimization of a protein-size job (Cartesian, all coordinates free)."""
    eg = ProteinEG(job.z, job.charge, emulate=emulate)

    def fun(x):
        heat, g = eg.evaluate(x)
        return heat, g.ravel()

    res = mopac_lbfgs(fun, job.coords.ravel().copy(), cycles, log=lambda *a: log(*a))
    heat = float(res["heat"])
    if res["iflepo"] != -1:
        # the optimizer stopped before the last cycle (gradient norm below the criterion, stationary heat): the original
        # then runs one more SCF at the kept geometry to reset its quantities
        heat, _ = ProteinEG(job.z, job.charge, tol=1e-7, emulate=False).evaluate(
            res["x"], want_grad=False
        )
    return {
        "heat_of_formation": float(heat),
        "optimized_geometry": res["x"].tolist(),
    }, res
