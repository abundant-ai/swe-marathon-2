"""Periodic systems: polymers, layers and crystals given with translation vectors (``Tv``).

Port of the original's cluster treatment of a unit cell (SETCUP, HCORE/SOLROT, FOCK2 with ``id > 0``, ITER, and the
PM7 corrections with images).  The unit cell is treated as one large molecule whose atoms interact with all images of
every atom inside a box of lattice cells ("Gamma point" only):

* one-electron resonance integrals and Coulomb-type two-electron integrals are summed over the images;
* exchange-type two-electron integrals come from the nearest image of each pair only (the image with the largest
  (ss|ss) integral), and an atom has no exchange with its own images;
* beyond ``CLOWER`` = 17 A the NDDO integrals of an image are replaced by point charges at a smoothly truncated distance
  (``trunk``: linear up to 17 A, quadratic up to ``CUPPER`` = 30 A, constant beyond);
* the Coulomb term of an atom with its own images is added to the Fock matrix with the original's packed loop, which
  counts the (ij|ij) integral twice for i != j (reproduced here);
* the SCF uses a constant level shift of -80 eV and, for three translation vectors, a criterion scaled by numat/20.

The heat of formation, the charges and the ionization potential are those of the whole cell.
"""

import math
from dataclasses import dataclass

import numpy as np

from . import method
from .constants import A0, EV, FPC_9
from .hamiltonian import Hamiltonian, _uspd
from .overlap import h1elec
from .params import ELEMENTS
from .twocenter import ev_point, pair_integrals

CUTOFP = 30.0  # default CUTOFP of SETCUP
CLOWER = min(CUTOFP * 2.0 / 3.0, 17.0)
CUPPER = CUTOFP
OVERLAP_CUT2 = 225.0  # overlaps (h1elec/diat) vanish beyond 15 A


# ------------------------------------------------------------------ lattice
@dataclass
class Lattice:
    tvec: np.ndarray  # (3,3): rows are the translation vectors; missing ones are zero
    nid: int  # number of translation vectors (MOPAC's id)
    lu: tuple  # (l1u, l2u, l3u)
    cells: np.ndarray  # (l123, 3) integer lattice indices in the original's loop order
    shifts: np.ndarray  # (l123, 3) Cartesian translation of every cell

    @property
    def l123(self):
        return len(self.cells)

    def near_cells(self):
        """the cells -1..1 along the periodic directions (l11, l21, l31 of the original), in loop order."""
        lim = [min(v, 1) for v in self.lu]
        keep = np.all(np.abs(self.cells) <= np.array(lim), axis=1)
        return self.cells[keep], self.shifts[keep]


def _cross(a, b):
    return np.array(
        [
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        ]
    )


def setcup(tv, coords):
    """Number of cells in each direction (SETCUP, second part): the box of cells that connects the central cell with
    every atom within CUTOFP."""
    nid = len(tv)
    tvec = np.zeros((3, 3))
    for k, v in enumerate(tv):
        tvec[k] = v
    lvec = np.zeros((3, 3))  # rows
    lvec[0] = tvec[0]
    if nid > 1:
        lvec[1] = tvec[1]
    else:
        t = tvec[0]
        if abs(t[0]) < abs(t[1]) and abs(t[0]) < abs(t[2]):
            lvec[1] = [0.0, t[2], -t[1]]
        elif abs(t[1]) < abs(t[0]) and abs(t[1]) < abs(t[2]):
            lvec[1] = [t[2], 0.0, -t[0]]
        else:
            lvec[1] = [t[1], -t[0], 0.0]
    lvec[2] = tvec[2] if nid == 3 else _cross(lvec[0], lvec[1])
    rvec = np.array(
        [_cross(lvec[1], lvec[2]), _cross(lvec[2], lvec[0]), _cross(lvec[0], lvec[1])]
    )
    vol = float(np.dot(rvec[0], lvec[0]))
    rvec = rvec / vol
    lc = coords @ rvec.T  # (n,3) lattice coordinates
    lmin, lmax = lc.min(axis=0), lc.max(axis=0)
    lu = [0, 0, 0]
    for k in range(nid):
        lu[k] = math.ceil(
            math.sqrt(float(np.dot(rvec[k], rvec[k]))) * CUTOFP + lmax[k] - lmin[k]
        )
    rng = [np.arange(-v, v + 1) for v in lu]
    cells = np.array(np.meshgrid(*rng, indexing="ij")).reshape(3, -1).T
    shifts = cells @ tvec
    return Lattice(tvec=tvec, nid=nid, lu=tuple(lu), cells=cells, shifts=shifts)


# ------------------------------------------------------------------ NDDO -> point charge in solids (not PM7)
def solid_pair_integrals(zi, zj, xi, xj, nid):
    """ROTATE for a cell: pair_integrals, then for a 3-D cell and a method other than PM7 NDDO_TO_POINT (solrot.F90):
    beyond 3 A the integrals are mixed with the point-charge ones, const = exp(-0.025 (r - 3)**2) (no feathering)."""
    W, Vi, Vj, enuc = pair_integrals(zi, zj, xi, xj)
    if nid != 3 or method.PM7:
        return W, Vi, Vj, enuc
    d = np.asarray(xj, float) - np.asarray(xi, float)
    r = math.sqrt(float(d @ d))
    if method.FEATHER:
        const = ev_point(r)[1]
    else:
        if r < 3.0:
            return W, Vi, Vj, enuc
        const = math.exp(-0.025 * (r - 3.0) ** 2)
    ei, ej = ELEMENTS[zi], ELEMENTS[zj]
    na, nb = ei.natorb, ej.natorb
    ee = EV * A0 / float(trunk(r))
    Wp = np.zeros_like(W)
    for a in range(na):
        for b in range(nb):
            Wp[a, a, b, b] = ee
    W = const * W + (1.0 - const) * Wp
    Vi = const * Vi + (1.0 - const) * np.diag(np.full(na, -ee * ej.tore))
    Vj = const * Vj + (1.0 - const) * np.diag(np.full(nb, -ee * ei.tore))
    enuc = const * enuc + (1.0 - const) * ee * ei.tore * ej.tore
    return W, Vi, Vj, enuc


# ------------------------------------------------------------------ truncated point charges
def _trunk_constants():
    bound1 = CLOWER / CUTOFP
    bound2 = CUPPER / CUTOFP
    rng = bound2 - bound1
    c = -0.5 * bound1**2 * CUTOFP / rng
    cr = 1.0 + bound1 / rng
    cr2 = -1.0 / (CUTOFP * 2 * rng)
    clim = c + cr * CUPPER + cr2 * CUPPER**2
    return c, cr, cr2, clim


_TC, _TCR, _TCR2, _TCLIM = _trunk_constants()


def trunk(r):
    """apparent distance of a point-charge interaction (vectorized)."""
    r = np.asarray(r, float)
    out = np.where(r > CUPPER, _TCLIM, _TC + _TCR * r + _TCR2 * r**2)
    return np.where(r > CLOWER, out, r)


def derp(r):
    """derivative of 1/trunk(r) (DERP)."""
    r = np.asarray(r, float)
    mid = -(_TCR + 2 * _TCR2 * r) / (_TC + _TCR * r + _TCR2 * r**2) ** 2
    out = np.where(r > CUPPER, 0.0, mid)
    return np.where(r > CLOWER, out, -1.0 / r**2)


# ------------------------------------------------------------------ Hamiltonian
@dataclass
class PeriodicHamiltonian(Hamiltonian):
    """Hamiltonian of a cell: two-center lists with separate Coulomb (t_w, summed over images) and exchange (t_wk,
    nearest image) integrals, and the Coulomb term of every atom with its own images (s_*)."""

    t_wk: np.ndarray = None
    s_ti: np.ndarray = None
    s_tj: np.ndarray = None
    s_si: np.ndarray = None
    s_sj: np.ndarray = None
    s_c: np.ndarray = None

    def __post_init__(self):
        super().__post_init__()
        n = self.norbs
        self._s_t = self.s_ti * n + self.s_tj
        self._s_s = self.s_si * n + self.s_sj

    def coulomb(self, ptot):
        j = super().coulomb(ptot)
        n = self.norbs
        if len(self.s_c):
            g = np.bincount(
                self._s_t, weights=self.s_c * ptot.ravel()[self._s_s], minlength=n * n
            ).reshape(n, n)
            # targets are lower-triangle elements (i >= j); the matrix is symmetric
            j = j + g + np.tril(g, -1).T
        return j

    def exchange(self, pspin):
        n = self.norbs
        pf = pspin.ravel()
        k = np.bincount(
            self._t_ml, weights=self.t_wk * pf[self._t_ns], minlength=n * n
        ).reshape(n, n)
        k = k + k.T
        k += np.bincount(
            self._o_ac, weights=self.o_w * pf[self._o_bd], minlength=n * n
        ).reshape(n, n)
        return k


def _self_coulomb_lists(ia, na, wsum):
    """FOCK2 (periodic branch) for an atom and its own images: loop over packed pairs ij >= kl of the atom,
    F(ij) += bb W P(kl) and F(kl) += aa W P(ij), except F(ii) += W P(ii) once for the all-diagonal integral."""
    ti, tj, si, sj, c = [], [], [], [], []
    pairs = [(i, j) for i in range(na) for j in range(i + 1)]
    for pi, (i, j) in enumerate(pairs):
        aa = 1.0 if i == j else 2.0
        for pk, (k, l) in enumerate(pairs):
            if pk > pi:
                continue
            w = wsum[i, j, k, l]
            if w == 0.0:
                continue
            bb = 1.0 if k == l else 2.0
            if i == k and aa + bb < 2.1:
                ti.append(ia + i)
                tj.append(ia + j)
                si.append(ia + k)
                sj.append(ia + l)
                c.append(w)
            else:
                ti.append(ia + i)
                tj.append(ia + j)
                si.append(ia + k)
                sj.append(ia + l)
                c.append(bb * w)
                ti.append(ia + k)
                tj.append(ia + l)
                si.append(ia + i)
                sj.append(ia + j)
                c.append(aa * w)
    return ti, tj, si, sj, c


def pair_image_sums(zi, zj, xi, xj, lat):
    """SOLROT + the image loop of HCORE for one pair (atom i at xi, atom j at xj; j may be i).

    Returns di (resonance), WJ (Coulomb, summed), WK (exchange, nearest image), Vi, Vj (electron-core attraction,
    summed) and enuc (summed; halved for an atom with its own images)."""
    ei, ej = ELEMENTS[zi], ELEMENTS[zj]
    na, nb = ei.natorb, ej.natorb
    same = bool(np.all(np.abs(np.asarray(xi) - np.asarray(xj)) < 1e-20))
    dvec = (np.asarray(xj) - np.asarray(xi))[None, :] + lat.shifts
    r2 = np.einsum("ij,ij->i", dvec, dvec)
    di = np.zeros((na, nb))
    for k in np.nonzero(r2 < OVERLAP_CUT2)[0]:
        di += h1elec(zi, zj, xi, np.asarray(xi) + dvec[k])
    WJ = np.zeros((na, na, nb, nb))
    Vi = np.zeros((na, na))
    Vj = np.zeros((nb, nb))
    enuc = 0.0
    near = r2 <= CLOWER**2
    w1 = np.zeros(len(r2))  # (ss|ss) of every image
    wnear = {}
    for k in np.nonzero(near)[0]:
        W, vi, vj, en = solid_pair_integrals(zi, zj, np.zeros(3), dvec[k], lat.nid)
        WJ += W
        Vi += vi
        Vj += vj
        enuc += en
        w1[k] = W[0, 0, 0, 0]
        wnear[k] = W
    far = ~near
    if np.any(far):
        # point charges beyond CLOWER (POINT): every (aa|bb) integral, core attractions and core-core term
        ee = EV * A0 / trunk(np.sqrt(r2[far]))
        w1[far] = ee
        s = float(np.sum(ee))
        for a in range(na):
            for b in range(nb):
                WJ[a, a, b, b] += s
        Vi[np.diag_indices(na)] += -s * ej.tore
        Vj[np.diag_indices(nb)] += -s * ei.tore
        enuc += s * ei.tore * ej.tore
    # exchange: the first image (loop order) with the largest (ss|ss) integral; none for an atom with its own images
    WK = np.zeros((na, na, nb, nb))
    if not same and np.max(w1) > 0.0:
        kbest = int(np.argmax(w1))
        if near[kbest]:
            WK = wnear[kbest].copy()
        else:
            for a in range(na):
                for b in range(nb):
                    WK[a, a, b, b] = w1[kbest]
    if same:
        enuc *= 0.5
    return di, WJ, WK, Vi, Vj, enuc


def build_periodic_hamiltonian(z, coords, offsets, lat):
    """HCORE for a cell (``id > 0``): every pair i > j and every atom with its own images."""
    n = int(offsets[-1])
    nat = len(z)
    h = np.zeros((n, n))
    enuclr = 0.0
    tm, tn, tl, ts, tw, twk = [], [], [], [], [], []
    oa, ob, oc, od, ow = [], [], [], [], []
    si_, sj_, sk_, sl_, sc_ = [], [], [], [], []
    for i in range(nat):
        ei = ELEMENTS[z[i]]
        ia = offsets[i]
        na = ei.natorb
        for k, u in enumerate(_uspd(ei)):
            h[ia + k, ia + k] = u
        g1 = ei.onecenter
        a, b, c, d = np.meshgrid(
            np.arange(na), np.arange(na), np.arange(na), np.arange(na), indexing="ij"
        )
        nz = g1 != 0.0
        oa.append((a + ia)[nz])
        ob.append((b + ia)[nz])
        oc.append((c + ia)[nz])
        od.append((d + ia)[nz])
        ow.append(g1[nz])
        for j in range(i + 1):
            ej = ELEMENTS[z[j]]
            ja = offsets[j]
            nb = ej.natorb
            di, WJ, WK, Vi, Vj, enuc = pair_image_sums(
                z[i], z[j], coords[i], coords[j], lat
            )
            enuclr += enuc
            if i == j:
                low = np.tril(di)
                h[ia : ia + na, ia : ia + na] += low + np.tril(low, -1).T
                h[ia : ia + na, ia : ia + na] += 0.5 * (Vi + Vj)
                lst = _self_coulomb_lists(ia, na, WJ)
                for dst, src in zip((si_, sj_, sk_, sl_, sc_), lst):
                    dst.extend(src)
                continue
            h[ia : ia + na, ja : ja + nb] += di
            h[ja : ja + nb, ia : ia + na] += di.T
            h[ia : ia + na, ia : ia + na] += Vi
            h[ja : ja + nb, ja : ja + nb] += Vj
            m, nn, l, s = np.meshgrid(
                np.arange(na),
                np.arange(na),
                np.arange(nb),
                np.arange(nb),
                indexing="ij",
            )
            nzw = (WJ != 0.0) | (WK != 0.0)
            tm.append((m + ia)[nzw])
            tn.append((nn + ia)[nzw])
            tl.append((l + ja)[nzw])
            ts.append((s + ja)[nzw])
            tw.append(WJ[nzw])
            twk.append(WK[nzw])

    def cat(lst, dt=float):
        return np.concatenate(lst) if lst else np.zeros(0, dtype=dt)

    return PeriodicHamiltonian(
        n,
        h,
        enuclr,
        cat(tm, int),
        cat(tn, int),
        cat(tl, int),
        cat(ts, int),
        cat(tw),
        cat(oa, int),
        cat(ob, int),
        cat(oc, int),
        cat(od, int),
        cat(ow),
        t_wk=cat(twk),
        s_ti=np.array(si_, int),
        s_tj=np.array(sj_, int),
        s_si=np.array(sk_, int),
        s_sj=np.array(sl_, int),
        s_c=np.array(sc_, float),
    )


# ------------------------------------------------------------------ single point
@dataclass
class PeriodicEvaluation:
    heat: float
    scf: object
    ham: PeriodicHamiltonian
    lat: Lattice
    charges: np.ndarray
    ip: float
    nbonds: list


def evaluate_periodic(z, coords, el, tv):
    """COMPFG for a cell: Hamiltonian with images, SCF, heat of formation, charges and ionization potential."""
    from . import pbc_corrections
    from .energy import atomic_charges, base_atheat, ionization_potential
    from .scf import ScfState, run_scf

    coords = np.asarray(coords, float)
    lat = setcup(tv, coords)
    ham = build_periodic_hamiltonian(z, coords, el.offsets, lat)
    nbonds, _ = pbc_corrections.connectivity_periodic(z, coords, lat)
    corr = pbc_corrections.nhco_energy_periodic(z, coords, lat)
    if method.PM7:
        corr += pbc_corrections.dispersion_energy(z, coords, nbonds, lat)
        corr += pbc_corrections.hbond_energy(z, coords, lat)
    atheat = base_atheat(z) + corr
    res = run_scf(ham, el, atheat, st=ScfState(), gnorm=0.0, last=True, pbc=lat.nid)
    heat = (res.ee + ham.enuclr) * FPC_9 + atheat
    q = atomic_charges(res.p, el)
    ip = ionization_potential(res, el)
    return PeriodicEvaluation(heat, res, ham, lat, q, ip, nbonds)


def single_point_periodic(job):
    """``1SCF`` (and ``GRAD``) on a cell: heat of formation, charges, ionization potential and the atom gradients."""
    from .system import Electrons

    if job.charge != 0 or job.uhf:
        raise ValueError("periodic systems: neutral closed-shell cells only")
    el = Electrons(job.z, 0, False, None)
    ev = evaluate_periodic(job.z, job.coords, el, job.tvec)
    out = {
        "heat_of_formation": ev.heat,
        "atom_charges": ev.charges.tolist(),
        "ionization_potential": ev.ip,
    }
    if job.grad:
        from .pbc_gradient import periodic_gradient

        g = periodic_gradient(job.z, job.coords, el, ev)
        out["gradients"] = g.ravel()[job.flags.ravel() == 1].tolist()
    return out


__all__ = [
    "Lattice",
    "setcup",
    "trunk",
    "derp",
    "PeriodicHamiltonian",
    "build_periodic_hamiltonian",
    "FPC_9",
]
