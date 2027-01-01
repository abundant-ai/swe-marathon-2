"""BONDS and MULLIK at the final geometry (properties/bonds.F90, properties/mullik.F90, properties/mpcsyb.F90 mpcpop).

bond_orders: the lower triangle (row by row, diagonal included) of the original's bond-order matrix: off the diagonal
the sum of squared density elements between the orbitals of two atoms (times kappa for UHF and open shells), on the
diagonal the valency 2 sum(P_jj) - sum over the atom's own orbital pairs of P^2.

mulliken_charges: the overlap matrix is recovered from the one-electron matrix (H_ij / ((beta_i + beta_j) / 2) between
atoms, 1 on the diagonal), the eigenvectors are taken back to the atomic basis with S^-1/2, and the gross atomic
populations of P(back-transformed) * S give the charges tore - population.
"""

import numpy as np

from .energy import evaluate
from .params import ELEMENTS
from .scf import ScfState
from .system import Electrons


def _kappa(res, el, keywords):
    kw = " " + keywords.upper() + " "
    if el.uhf:
        zk = 0.0
        for n in range(el.nalpha):
            for m in range(el.nbeta):
                s = float(np.dot(res.c[:, n], res.cb[:, m]))
                zk = zk + s**2
        return 1.0 / (zk / float(el.nalpha + el.nbeta) + 0.5)
    nopn = max(el.nopen - el.nclose, 0)
    ci = "C.I." in kw or "MECI" in kw
    nci = "ROOT" not in kw and "OPEN" not in kw
    kci = "MICROS" not in kw
    if not ci and nopn == 0 and nci and kci:
        return 1.0
    nelecs = el.nclose + el.nclose + nopn + el.nalpha + el.nbeta
    return 1.0 / (1.0 - (float(nopn) / float(nelecs)) / 2.0)


def bond_orders(res, el, keywords):
    b = res.p
    off = el.offsets
    nat = len(el.z)
    zk = _kappa(res, el, keywords)
    out = []
    for i in range(nat):
        l, ll = off[i], off[i + 1]
        row = []
        for j in range(i + 1):
            k, kk = off[j], off[j + 1]
            row.append(float(np.sum(b[l:ll, k:kk] ** 2)))
        x = -row[i]
        for j in range(l, ll):
            x = x + 2.0 * b[j, j]
        row = [v * zk for v in row[:i]] + [x]
        out.extend(row)
    return out


def mulliken_charges(res, h, el):
    z, off = el.z, el.offsets
    n = int(off[-1])
    s = np.eye(n)
    for i in range(len(z)):
        ei = ELEMENTS[z[i]]
        bi = np.array([ei.betas] + [ei.betap] * 3 + [ei.betad] * 5) * 0.5
        for j in range(i):
            ej = ELEMENTS[z[j]]
            bj = np.array([ej.betas] + [ej.betap] * 3 + [ej.betad] * 5) * 0.5
            a, b = off[i], off[j]
            na, nb = off[i + 1] - a, off[j + 1] - b
            blk = h[a : a + na, b : b + nb] / (bi[:na, None] + bj[None, :nb])
            s[a : a + na, b : b + nb] = blk
            s[b : b + nb, a : a + na] = blk.T
    eig, vec = np.linalg.eigh(s)
    work = (vec / np.sqrt(np.abs(eig))) @ vec.T
    if el.uhf:
        va, vb = work @ res.c, work @ res.cb
        pm = (
            va[:, : el.nalpha] @ va[:, : el.nalpha].T
            + vb[:, : el.nbeta] @ vb[:, : el.nbeta].T
        )
    else:
        v = work @ res.c
        nopn = max(el.nopen, el.nclose)
        pm = 2.0 * v[:, : el.nclose] @ v[:, : el.nclose].T
        if nopn > el.nclose:
            fract = getattr(el, "fract", 0.0)
            pm = pm + fract * v[:, el.nclose : nopn] @ v[:, el.nclose : nopn].T
    gross = np.sum(pm * s, axis=1)
    return [
        float(ELEMENTS[zz].tore - np.sum(gross[off[i] : off[i + 1]]))
        for i, zz in enumerate(z)
    ]


def bonds_and_mulliken(job, coords):
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    ev = evaluate(
        z,
        np.asarray(coords, float),
        el,
        state=ScfState(),
        gnorm=0.0,
        precise=job.precise,
        last=True,
    )
    kw = " " + job.keywords.upper() + " "
    out = {}
    if " BONDS " in kw:
        out["bond_orders"] = bond_orders(ev.scf, el, job.keywords)
    if " MULLIK " in kw:
        out["mulliken_charges"] = mulliken_charges(ev.scf, ev.ham.h, el)
    return out
