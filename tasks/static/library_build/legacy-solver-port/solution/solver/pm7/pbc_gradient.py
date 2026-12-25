"""Gradient of the atoms of a periodic cell (port of DCART/DHC/JCARIN with ``id > 0``).

As for molecules, the original differentiates pair energies with the final density held fixed by a forward difference
(the partner atom shifted by 5e-5 A along x, y and z, the atom itself moved by 1e-4 A), here for every atom pair and
every image of the partner within 20 A (2/3 of CUTOFP).  What differs from a molecule:

* beyond 20 A the derivative is that of point charges q_i q_j / trunk(r) with the Mulliken charges;
* within 20 A the pair energy (DHC) uses point-charge integrals beyond 17 A (CLOWER), no overlap beyond 15 A, and
  exchange integrals only when (ss|ss) of that image is at least 4 eV (decided at the shifted partner position);
* an atom paired with its own images contributes to the central atom and to the image with opposite signs, so it cancels
  in the gradient of the atom (it only enters the gradient of a translation vector, which is not computed here);
* JCARIN adds the derivatives of all images of an atom;
* corrections: the hydrogen-bond gradient of every atom, and the dispersion gradient as the original files it (see
  pbc_corrections.dispersion_gradient).
"""

import numpy as np

from . import method
from . import pbc_corrections
from .constants import A0, EV, FPC_9
from .overlap import h1elec
from .params import ELEMENTS
from .periodic import CLOWER, CUTOFP, OVERLAP_CUT2, derp, solid_pair_integrals, trunk

_NID = [
    0
]  # translation vectors of the cell being differentiated (set by periodic_gradient)


def pair_integrals(zi, zj, xi, xj):
    return solid_pair_integrals(zi, zj, xi, xj, _NID[0])


CHNGE = 1.0e-4
CHNGE2 = CHNGE * 0.5
WLIM = 4.0  # eV: exchange integrals are kept in the derivative when (ss|ss) is at least this large


def _point_integrals(zi, zj, r):
    ei, ej = ELEMENTS[zi], ELEMENTS[zj]
    na, nb = ei.natorb, ej.natorb
    ee = EV * A0 / float(trunk(r))
    W = np.zeros((na, na, nb, nb))
    for a in range(na):
        for b in range(nb):
            W[a, a, b, b] = ee
    Vi = np.diag(np.full(na, -ee * ej.tore))
    Vj = np.diag(np.full(nb, -ee * ei.tore))
    return W, Vi, Vj, ee * ei.tore * ej.tore


def pair_energy_dhc(zi, zj, xi, xj, blocks, flags, ints=None):
    """DHC for a cell: energy (eV) of atom i at xi and an image of atom j at xj for fixed density blocks (RHF).

    flags = (ignore_overlap, use_point, no_exchange), decided at the first geometry of the stencil; ints: the integrals
    at (xi, xj) when already known."""
    ignor1, lpoint, kzero = flags
    ei, ej = ELEMENTS[zi], ELEMENTS[zj]
    na, nb = ei.natorb, ej.natorb
    d = np.asarray(xj) - np.asarray(xi)
    if ints is not None:
        W, Vi, Vj, enuc = ints
    elif lpoint:
        W, Vi, Vj, enuc = _point_integrals(zi, zj, float(np.sqrt(d @ d)))
    else:
        W, Vi, Vj, enuc = pair_integrals(zi, zj, xi, xj)
    hres = np.zeros((na, nb)) if ignor1 else h1elec(zi, zj, xi, xj)
    pa_ii, pa_jj, pa_ij = blocks
    pt_ii, pt_jj = 2.0 * pa_ii, 2.0 * pa_jj
    jii = np.einsum("mnls,ls->mn", W, pt_jj)
    jjj = np.einsum("mnls,mn->ls", W, pt_ii)
    e = np.sum(pa_ii * (Vi + Vi + jii)) + np.sum(pa_jj * (Vj + Vj + jjj))
    k = 0.0 if kzero else np.einsum("mnls,ns->ml", W, pa_ij)
    e += 2.0 * np.sum(pa_ij * (hres + hres - k))
    return float(e) + enuc  # 2 x (0.5 e) for the two spins of an RHF density


def _flags(zi, zj, xi, xj):
    """flags of DHC from the first geometry of the stencil, and the integrals there (reused for that energy)."""
    d = np.asarray(xj) - np.asarray(xi)
    r2 = float(d @ d)
    ignor1 = r2 > OVERLAP_CUT2
    lpoint = r2 > CLOWER**2
    if lpoint:
        ints = _point_integrals(zi, zj, float(np.sqrt(r2)))
    else:
        ints = pair_integrals(zi, zj, xi, xj)
    return (ignor1, lpoint, ints[0][0, 0, 0, 0] < WLIM), ints


def _atom_row(ii, z, x, lat, pa, q, offs):
    """derivatives of the pairs (ii, jj < ii) over all images of jj: returns the (n, 3) contribution."""
    n = len(z)
    d = np.zeros((n, 3))
    rpoint2 = (2.0 / 3.0 * CUTOFP) ** 2
    ia, na = offs[ii], ELEMENTS[z[ii]].natorb
    for jj in range(ii):
        ja, nb = offs[jj], ELEMENTS[z[jj]].natorb
        blocks = (
            pa[ia : ia + na, ia : ia + na],
            pa[ja : ja + nb, ja : ja + nb],
            pa[ia : ia + na, ja : ja + nb],
        )
        dv = (x[jj] - x[ii])[None, :] + lat.shifts
        r2 = np.einsum("ij,ij->i", dv, dv)
        far = r2 > rpoint2
        if np.any(far):
            r = np.sqrt(r2[far])
            ee = q[ii] * q[jj] * FPC_9 * EV * A0 * derp(r)
            s = ((ee / r)[:, None] * dv[far]).sum(axis=0)
            d[ii] -= s
            d[jj] += s
        for k in np.nonzero(~far)[0]:
            xi0 = x[ii]
            xj = x[jj] + lat.shifts[k] + CHNGE2
            fl, ints = _flags(z[ii], z[jj], xi0, xj)
            aa = pair_energy_dhc(z[ii], z[jj], xi0, xj, blocks, fl, ints)
            for c in range(3):
                xi = xi0.copy()
                xi[c] += CHNGE
                e1 = pair_energy_dhc(z[ii], z[jj], xi, xj, blocks, fl)
                deriv = (aa - e1) * FPC_9 / CHNGE
                d[ii, c] -= deriv
                d[jj, c] += deriv
    return d


_WORK = None  # arguments of _atom_row, inherited by forked workers


def _row_worker(ii):
    return _atom_row(ii, *_WORK)


def _workers():
    import os

    try:
        ncpu = len(os.sched_getaffinity(0))
    except AttributeError:
        ncpu = os.cpu_count() or 1
    return max(1, min(ncpu, 8))


def periodic_gradient(z, coords, el, ev):
    """Atom gradients (kcal/mol/A), shape (n, 3)."""
    global _WORK
    n = len(z)
    x = np.asarray(coords, float)
    lat = ev.lat
    _NID[0] = lat.nid
    args = (z, x, lat, ev.scf.pa, ev.charges, el.offsets)
    dxyz = np.zeros((n, 3))
    nw = _workers()
    if nw > 1 and n * n * lat.l123 > 2.0e6:
        # large cells: the rows of atom pairs are independent (forked worker processes, results summed in row order)
        import multiprocessing as mp

        _WORK = args
        try:
            with mp.get_context("fork").Pool(nw) as pool:
                rows = pool.map(_row_worker, range(n), chunksize=1)
        finally:
            _WORK = None
        for d in rows:
            dxyz += d
    else:
        for ii in range(n):
            dxyz += _atom_row(ii, *args)
    if method.PM7:
        dxyz += pbc_corrections.dispersion_gradient(z, x, ev.nbonds, lat)
        dxyz += pbc_corrections.hbond_energy_and_gradient(z, x, lat, True)[1]
    dxyz += pbc_corrections.nhco_gradient_periodic(z, x, lat)
    return dxyz
