"""ESP: charges fitted to the electrostatic potential on Connolly surfaces (potentials/esp.F90: esp, surfac, elesn,
ovlp, naicas, naicap, fsub, espfit; potentials/genun.F90; collid; potentials/setupg.F90 STO-6G tables).

Default path only (no WILLIAMS, CUBE, ESPGRID, STO3G, DIPOLE, SYMAVG or restart): four shells of points at 1.4, 1.6,
1.8 and 2.0 times the van der Waals radii, one point per square Angstrom, each point kept when it lies inside no other
atom's sphere of the same shell. The electronic potential at each point comes from the density of the SCF orbitals
taken back to a non-orthogonal STO-6G expansion of the s and p valence orbitals (C' = S^-1/2 C, S the overlap of the
expansions); the nuclei count with their core charges. The charges solve the least-squares fit of that potential with
the total charge as the one constraint.
"""

import math

import numpy as np

from .constants import A0
from .params import ELEMENTS

# setupg.F90: STO-6G expansions (exponents for zeta = 1, coefficients), [n][l] with l = 0 (s) or 1 (p)
_ALLZ = {
    (1, 0): (
        2.310303149e01,
        4.235915534e00,
        1.185056519e00,
        4.070988982e-01,
        1.580884151e-01,
        6.510953954e-02,
    ),
    (2, 0): (
        2.768496241e01,
        5.077140627e00,
        1.426786050e00,
        2.040335729e-01,
        9.260298399e-02,
        4.416183978e-02,
    ),
    (2, 1): (
        5.868285913e00,
        1.530329631e00,
        5.475665231e-01,
        2.288932733e-01,
        1.046655969e-01,
        4.948220127e-02,
    ),
    (3, 0): (
        3.273031938e00,
        9.200611311e-01,
        3.593349765e-01,
        8.636686991e-02,
        4.797373812e-02,
        2.724741144e-02,
    ),
    (3, 1): (
        5.077973607e00,
        1.340786940e00,
        2.248434849e-01,
        1.131741848e-01,
        6.076408893e-02,
        3.315424265e-02,
    ),
    (4, 0): (
        1.365346e00,
        4.393213e-01,
        1.877069e-01,
        9.360270e-02,
        5.052263e-02,
        2.809354e-02,
    ),
    (4, 1): (
        1.365346e00,
        4.393213e-01,
        1.877069e-01,
        9.360270e-02,
        5.052263e-02,
        2.809354e-02,
    ),
    (5, 0): (
        7.701420258e-01,
        2.756268915e-01,
        1.301847480e-01,
        6.953441940e-02,
        4.002545502e-02,
        2.348388309e-02,
    ),
    (5, 1): (
        7.701420258e-01,
        2.756268915e-01,
        1.301847480e-01,
        6.953441940e-02,
        4.002545502e-02,
        2.348388309e-02,
    ),
}
_ALLC = {
    (1, 0): (
        9.163596280e-03,
        4.936149294e-02,
        1.685383049e-01,
        3.705627997e-01,
        4.164915298e-01,
        1.303340841e-01,
    ),
    (2, 0): (
        -4.151277819e-03,
        -2.067024148e-02,
        -5.150303337e-02,
        3.346271174e-01,
        5.621061301e-01,
        1.712994697e-01,
    ),
    (2, 1): (
        7.924233646e-03,
        5.144104825e-02,
        1.898400060e-01,
        4.049863191e-01,
        4.012362861e-01,
        1.051855189e-01,
    ),
    (3, 0): (
        -6.775596947e-03,
        -5.639325779e-02,
        -1.587856086e-01,
        5.534527651e-01,
        5.015351020e-01,
        7.223633674e-02,
    ),
    (3, 1): (
        -3.329929840e-03,
        -1.419488340e-02,
        1.639395770e-01,
        4.485358256e-01,
        3.908813050e-01,
        7.411456232e-02,
    ),
    (4, 0): (
        3.775056e-03,
        -5.585965e-02,
        -3.192946e-01,
        -2.764780e-02,
        9.049199e-01,
        3.406258e-01,
    ),
    (4, 1): (
        -7.052075e-03,
        -5.259505e-02,
        -3.773450e-02,
        3.874773e-01,
        5.791672e-01,
        1.221817e-01,
    ),
    (5, 0): (
        1.267447151e-02,
        3.266734789e-03,
        -4.307553999e-01,
        -3.231998963e-01,
        1.104322879e00,
        4.368498703e-01,
    ),
    (5, 1): (
        -1.105673292e-03,
        -6.243132446e-02,
        -1.628476766e-01,
        3.210328714e-01,
        6.964579592e-01,
        1.493146125e-01,
    ),
}
# SURFAC van der Waals radii (Angstrom); 0 where the original has none
_VANDER = [
    1.20,
    1.20,
    1.37,
    1.45,
    1.45,
    1.50,
    1.50,
    1.40,
    1.35,
    1.30,
    1.57,
    1.36,
    1.24,
    1.17,
    1.80,
    1.75,
    1.70,
]
_VANDER = _VANDER + [0.0] * 17 + [2.3] + [0.0] * 65
_VANDER[29] = 1.00
_TF = (33.0, 37.0, 41.0)
_FAC = (1.0, 1.0, 1.0 / 2.0, 1.0 / 6.0, 1.0 / 24.0, 1.0 / 120.0, 1.0 / 720.0)


class EspNotSupported(Exception):
    pass


def _fsub(n, x):
    """FSUB: the Boys function F_n(x) by its series (small x) or asymptotic expansion (large x)."""
    a1s2, pie4 = 0.5, 0.7853981633974483096156608
    e = a1s2 * math.exp(-x)
    fac0 = n + a1s2
    term = [0.0] * 201
    restart = x <= 24.0
    i = 0
    s = 0.0
    while True:
        if restart:
            fact = fac0
            term0 = e / fact
            s = term0
            ku = int(x - fac0)
            for _ in range(ku):
                fact += 1.0
                term0 = term0 * x / fact
                s += term0
            i = 1
            fact += 1.0
            term[1] = term0 * x / fact
            suma = s + term[1]
            if abs(s - suma) >= 1.0e-20:
                i += 1
                fact += 1.0
                term[i] = term[i - 1] * x / fact
                sum1 = suma
                suma = suma + term[i]
                while sum1 - suma != 0.0:
                    i += 1
                    fact += 1.0
                    term[i] = term[i - 1] * x / fact
                    sum1 = suma
                    suma = suma + term[i]
            break
        s = math.sqrt(pie4 / x)
        fact = -a1s2
        for _ in range(n):
            fact += 1.0
            s = s * fact / x
        i = 1
        term[1] = -e / x
        suma = s + term[1]
        if abs(s - suma) < 1.0e-20:
            break
        fact = fac0
        ku = int(x + fac0 - 1.0)
        done = False
        for i in range(2, ku + 1):
            fact -= 1.0
            term[i] = term[i - 1] * fact / x
            suma = suma + term[i]
            if abs(s - suma) < 1.0e-20:
                done = True
                break
        if done:
            break
        restart = True
    sum1 = 0.0
    for k in range(1, i + 1):
        sum1 += term[i + 1 - k]
    ff = [0.0] * 22
    ff[n + 1] = s + sum1
    for k in range(1, n + 1):
        fac0 -= 1.0
        ff[n + 1 - k] = (e + x * ff[n + 2 - k]) / fac0
    return ff[n + 1]


_FV = None


def _fv():
    """ELESN: F_m(t) for m = 0..8 at t = 0, 0.05, ..., 41."""
    global _FV
    if _FV is None:
        fv = np.zeros((9, 821))
        for m in range(9):
            fv[m, 0] = 1.0 / (2.0 * m + 1.0)
            t = 0.0
            for k in range(1, 821):
                t += 0.05
                fv[m, k] = _fsub(m, t)
        _FV = fv
    return _FV


def _boys(m, u):
    """F_m(u) as NAICAS/NAICAP evaluate it: Taylor series about the nearest table point, asymptotic beyond tf(m)."""
    fv = _fv()
    out = np.empty_like(u)
    small = u <= _TF[m]
    us = u[small]
    iref = np.floor(us * 20.0 + 0.5).astype(int)
    res = us - 0.05 * iref
    term = np.ones_like(us)
    acc = np.zeros_like(us)
    for k in range(7):
        acc = acc + fv[k + m, iref] * term * _FAC[k]
        term = -term * res
    out[small] = acc
    ul = u[~small]
    f = np.sqrt(np.pi / ul) * 0.5
    for j in range(m):
        f = f * (j + 0.5) / ul
    out[~small] = f
    return out


def _genun(n):
    """GENUN: up to n roughly uniform unit vectors."""
    pi = 4.0 * math.atan(1.0)
    nequat = int(math.sqrt(n * pi))
    nvert = nequat // 2
    u = []
    for i in range(1, nvert + 2):
        fi = (pi * (i - 1)) / nvert
        z = math.cos(fi)
        xy = math.sin(fi)
        nhor = max(1, int(nequat * xy))
        for j in range(1, nhor + 1):
            fj = (2.0 * pi * (j - 1)) / nhor
            if len(u) >= n:
                return np.array(u)
            u.append((math.cos(fj) * xy, math.sin(fj) * xy, z))
    return np.array(u)


def _points(z, co):
    """SURFAC called four times (SCALE 1.4, SCINCR 0.2, NSURF 4, DEN 1)."""
    pts = []
    scale = 1.4
    for _ in range(4):
        rad = [_VANDER[zz - 1] * scale for zz in z]
        for i in range(len(z)):
            ri = rad[i]
            ncon = min(1000, int((4 * math.pi * ri**2) * 1.0))
            if ncon == 0:
                raise EspNotSupported("no van der Waals radius")
            con = _genun(ncon)
            nbr = [j for j in range(len(z)) if j != i]
            for v in con:
                cw = co[i] + ri * v
                hit = False
                for j in nbr:
                    sr = rad[j]
                    d = np.abs(cw - co[j])
                    if d[0] >= sr or d[1] >= sr or d[2] >= sr:
                        continue
                    if d[0] ** 2 + d[1] ** 2 + d[2] ** 2 < sr**2:
                        hit = True
                        break
                if not hit:
                    pts.append(co[i] + ri * v)
        scale += 0.2
    return np.array(pts)


def _basis(z, co):
    """ELESN: contracted functions in the original's AO order (per atom s, then px, py, pz), each a list of
    (coefficient with normalisation, exponent) and its centre (bohr) and Cartesian direction (-1 for s)."""
    funcs = []
    for a, zz in enumerate(z):
        cen = co[a] / A0
        if zz <= 2:
            shells = [((1, 0), ELEMENTS[1].zs, -1)]
        else:
            nqn = 2
            if 10 < zz <= 18:
                nqn = 3
            elif 18 < zz <= 36:
                nqn = 4
            elif 36 < zz <= 54:
                nqn = 5
            el = ELEMENTS[zz]
            shells = [((nqn, 0), el.zs, -1)] + [((nqn, 1), el.zp, k) for k in range(3)]
        for key, zeta, comp in shells:
            ex = np.array(_ALLZ[key]) * zeta**2
            l = 0 if comp < 0 else 1
            norm = (2.0 * ex / math.pi) ** 0.75 * (4.0 * ex) ** (l / 2.0)
            funcs.append((np.array(_ALLC[key]) * norm, ex, cen, comp))
    return funcs


def _pairs(funcs):
    """Primitive pairs of every ordered pair of functions: indices, combined exponent, centre, prefactor parts."""
    rows = []
    for mu, (ca, ea, A, ia) in enumerate(funcs):
        for nu, (cb, eb, B, ib) in enumerate(funcs):
            for k in range(6):
                for m in range(6):
                    p = ea[k] + eb[m]
                    P = (ea[k] * A + eb[m] * B) / p
                    kab = math.exp(-ea[k] * eb[m] / p * float(np.sum((A - B) ** 2)))
                    rows.append((mu, nu, ca[k] * cb[m], p, P, kab, A, B, ia, ib))
    return rows


def _overlap(funcs):
    n = len(funcs)
    s = np.zeros((n, n))
    for mu, nu, cc, p, P, kab, A, B, ia, ib in _pairs(funcs):
        v = (math.pi / p) ** 1.5 * kab
        if ia >= 0 and ib >= 0:
            v = (P[ia] - A[ia]) * (P[ib] - B[ib]) * v + (
                0.5 / p * v if ia == ib else 0.0
            )
        elif ia >= 0:
            v = (P[ia] - A[ia]) * v
        elif ib >= 0:
            v = (P[ib] - B[ib]) * v
        s[mu, nu] += cc * v
    return s


def _electronic_potential(funcs, dens, pts):
    """sum over mu, nu of P(mu, nu) <mu| 1/|r - C| |nu> at every point C (bohr)."""
    rows = _pairs(funcs)
    w = np.array([dens[r[0], r[1]] * r[2] for r in rows])
    keep = np.abs(w) > 0.0
    rows = [r for r, k in zip(rows, keep) if k]
    w = w[keep]
    p = np.array([r[3] for r in rows])
    P = np.array([r[4] for r in rows])
    kab = np.array([r[5] for r in rows])
    A = np.array([r[6] for r in rows])
    B = np.array([r[7] for r in rows])
    ia = np.array([r[8] for r in rows])
    ib = np.array([r[9] for r in rows])
    pref = w * 2.0 * math.pi / p * kab
    ar = np.arange(len(rows))
    pa = np.where(ia >= 0, (P - A)[ar, np.maximum(ia, 0)], 0.0)
    pb = np.where(ib >= 0, (P - B)[ar, np.maximum(ib, 0)], 0.0)
    es = np.zeros(len(pts))
    for c0 in range(0, len(pts), 64):
        C = pts[c0 : c0 + 64]
        PC = P[:, None, :] - C[None, :, :]
        u = p[:, None] * np.sum(PC**2, axis=2)
        f0 = _boys(0, u.ravel()).reshape(u.shape)
        f1 = _boys(1, u.ravel()).reshape(u.shape)
        f2 = _boys(2, u.ravel()).reshape(u.shape)
        pca = np.where((ia >= 0)[:, None], PC[ar, :, np.maximum(ia, 0)], 0.0)
        pcb = np.where((ib >= 0)[:, None], PC[ar, :, np.maximum(ib, 0)], 0.0)
        ss = f0
        ps = pa[:, None] * f0 - pca * f1
        sp = pb[:, None] * f0 - pcb * f1
        pp = (
            pa[:, None] * pb[:, None] * f0
            - (pa[:, None] * pcb + pca * pb[:, None]) * f1
            + pca * pcb * f2
            + np.where((ia == ib)[:, None], (0.5 / p)[:, None] * (f0 - f1), 0.0)
        )
        sa, sb = (ia >= 0)[:, None], (ib >= 0)[:, None]
        v = np.where(sa & sb, pp, np.where(sa, ps, np.where(sb, sp, ss)))
        es[c0 : c0 + 64] = pref @ v
    return es


def esp_charges(job, c, nclose, coords=None):
    """ESP charges for a closed-shell RHF density (MO coefficients c, columns, the original's AO order)."""
    z = list(job.z)
    co = np.asarray(job.coords if coords is None else coords, float)
    for zz in z:
        if zz > 2 and getattr(ELEMENTS[zz], "zd", 0.0) and ELEMENTS[zz].zd > 1.0e-20:
            raise EspNotSupported("d orbitals")
    funcs = _basis(z, co)
    n = len(funcs)
    if c.shape[0] != n:
        raise EspNotSupported("basis size")
    s = _overlap(funcs)
    lam, vec = np.linalg.eigh(s)
    shalf = (vec / np.sqrt(lam)) @ vec.T
    v = shalf @ c
    dens = 2.0 * v[:, :nclose] @ v[:, :nclose].T
    pts = _points(z, co)
    es = _electronic_potential(funcs, dens, pts / A0)
    tore = np.array([ELEMENTS[zz].tore for zz in z])
    r = np.sqrt(((pts[:, None, :] - co[None, :, :]) ** 2).sum(axis=2)) / A0
    esp = (tore[None, :] / r).sum(axis=1) - es
    nat = len(z)
    a = np.zeros((nat + 1, nat + 1))
    a[:nat, :nat] = (1.0 / r).T @ (1.0 / r)
    a[nat, :nat] = 1.0
    a[:nat, nat] = 1.0
    b = np.zeros(nat + 1)
    b[:nat] = (esp[:, None] / r).sum(axis=0)
    b[nat] = round(job.charge)
    q = np.linalg.solve(a, b)
    return [float(x) for x in q[:nat]]


def esp_job(job):
    """The ESP charges of a single point (in solution when EPS= is given), from the SCF at the input geometry."""
    from .energy import evaluate, evaluate_cosmo
    from .scf import ScfState
    from .system import Electrons

    el = Electrons(job.z, job.charge, job.uhf, job.msdel)
    if job.uhf or el.nopen != el.nclose:
        raise EspNotSupported("open shell")
    if job.eps is not None:
        from .cosmo import get_params

        kw = {}
        for k in ("rsolv", "nspa", "disex"):
            if getattr(job, k) is not None:
                kw[k] = getattr(job, k)
        ev = evaluate_cosmo(
            job.z, job.coords, el, get_params(job.eps, **kw), precise=job.precise
        )
    else:
        ev = evaluate(
            job.z, job.coords, el, state=ScfState(), precise=job.precise, last=True
        )
    return {"esp_charges": esp_charges(job, ev.scf.c, el.nclose)}
