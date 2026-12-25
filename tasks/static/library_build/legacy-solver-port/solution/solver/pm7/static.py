"""STATIC: finite-field polarizabilities (properties/static_polarizability.F90: static_polarizability, ffhpol,
dipind; properties/polar.F90: pol_vol).

The molecule is turned to its principal axes (geometry/axis.F90, as in FORCE) and centred on the mean of its atom
positions; the SCF is then restarted from the initial guess (the original counts a new calculation) and repeated
with a uniform field of +-0.002 and +-0.004 a.u. along each axis and along each pair of axes (36 SCF calculations,
each starting from the density of the previous one). The polarizability tensor follows from the heats (energy
expansion) and from the dipoles (dipole expansion) by fourth-order central differences; the diagonal of each is
corrected by pol_vol; the results are the eigenvalues of the two tensors (a.u.), in ascending order.
"""

import numpy as np

from .constants import A0, EV, FPC_1, FPC_8, FPC_9, MASS
from .energy import atomic_charges, evaluate
from .force import _axis
from .method import NAME
from .params import ELEMENTS
from .scf import ScfState
from .system import Electrons

# pol_vol constants (polar.F90) and the per-atom terms polvol of each method (models/parameters_for_*_C.F90);
# elements without a value have 0
POL_C = {
    "PM7": (0.445109, 0.351109),
    "PM6": (0.791396, 0.373638),
    "AM1": (0.54687, 0.321973),
    "PM3": (0.246502, 0.0),
}
POLVOL = {
    "PM7": {1: 0.229769, 6: 0.935524, 7: 0.551046, 8: 0.312052, 9: 0.121273, 14: 3.45304, 15: 2.85841,
            16: 1.72642, 17: 1.61718, 35: 2.64509, 53: 4.40052},
    "PM6": {1: 0.262114, 6: 0.485071, 7: 0.204743, 8: 0.154301, 9: 0.199611, 14: 1.88611, 15: 2.31461,
            16: 1.45331, 17: 1.23621, 35: 2.14242, 53: 3.82316},
    "AM1": {1: 0.171989, 6: 0.847295, 7: 0.683813, 8: 0.324589, 9: 0.128674, 17: 1.66355, 35: 2.59419,
            53: 4.55238},
    "PM3": {1: 0.178581, 6: 1.24273, 7: 0.92019, 8: 0.434605, 9: 0.235893, 17: 1.8556, 35: 2.84542,
            53: 4.79973},
}  # fmt: skip


def pol_vol(average, z):
    c1, c2 = POL_C[NAME]
    pol = average * A0**3
    if c1 > 1.0e-4:
        pol = pol * c1 + c2
        for zz in z:
            pol = pol + POLVOL[NAME].get(zz, 0.0)
    return pol / A0**3


class _Dipind:
    """dipind: the dipole vector (Debye, sign as the original's dipvec) from the current density; whether the
    system is charged (and so the dipole is taken about the centre of mass) is fixed at the first call."""

    def __init__(self, z, el):
        self.z, self.el, self.first = z, el, True

    def __call__(self, p, coords):
        z, el = self.z, self.el
        q = atomic_charges(p, el)
        coords = np.array(coords, float)
        if self.first:
            self.wtmol = sum(MASS[zz] for zz in z)
            self.chargd = abs(float(np.sum(q))) > 0.5
            self.first = False
        if self.chargd:
            mass = np.array([MASS[zz] for zz in z])
            center = np.zeros(3)
            for i in range(3):
                for j in range(len(z)):
                    center[i] = center[i] + mass[j] * coords[j, i]
            coords = coords - center / self.wtmol
        dip1, dip2 = np.zeros(3), np.zeros(3)
        for i, zz in enumerate(z):
            ia = el.offsets[i]
            nl = min(el.offsets[i + 1] - 1 - ia, 3)
            hyfsp = 2.0 * ELEMENTS[zz].dd * A0 * FPC_8 * FPC_1 * 1.0e-10
            for j in range(1, nl + 1):
                dip2[j - 1] = dip2[j - 1] - hyfsp * p[ia + j, ia]
            dip1 = dip1 + 4.803 * q[i] * coords[i]
        return -(dip2 + dip1)


def static_polarizability(job):
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    mass = np.array([MASS[zz] for zz in z])
    coords = np.asarray(job.coords, float)
    if " LET" not in " " + job.keywords.upper():
        xyz, evec, _ = _axis(coords, mass)
        coords = xyz @ evec
    n = len(z)
    s = np.zeros(3)
    for i in range(n):
        s = s + coords[i]
    geo = coords - s / n
    tore = np.array([ELEMENTS[zz].tore for zz in z])
    st = ScfState()

    def heat_at(e):
        ev = evaluate(
            z, geo, el, state=st, gnorm=0.0, precise=job.precise, last=True, efield=e
        )
        return ev.heat, ev.scf.p

    dipind = _Dipind(z, el)
    heat0, _ = heat_at(None)
    autokc = FPC_9 * EV
    autodb = A0 * FPC_8 * FPC_1 * 1.0e-10
    autovm = EV / A0
    efval = 0.002
    sfe = 1.0 / efval
    apole4, apoldp = np.zeros(6), np.zeros(6)
    for i in range(3):
        idx = i + 1
        hnuc = float(np.sum(efval * geo[:, i] * tore * autovm)) * FPC_9
        res = {}
        for tag, f in (("1p", 1.0), ("1m", -1.0), ("2p", 2.0), ("2m", -2.0)):
            e = np.zeros(3)
            e[i] = f * efval
            h, p = heat_at(e)
            res[tag] = (h, dipind(p, geo))
        (h1p, d1p), (h1m, d1m), (h2p, d2p), (h2m, d2m) = (
            res["1p"],
            res["1m"],
            res["2p"],
            res["2m"],
        )
        ivl = (idx * (idx + 1)) // 2
        eterm = 2.5 * heat0 - (4.0 / 3.0) * (h1p + h1m) + (1.0 / 12.0) * (h2p + h2m)
        apole4[ivl - 1] = eterm * sfe * sfe / autokc
        ae = (2.0 / 3.0) * (d1p[i] - d1m[i]) - (1.0 / 12.0) * (d2p[i] - d2m[i])
        apoldp[ivl - 1] = ae * sfe / autodb
        for k in range(i):
            kvl = (idx * (idx - 1)) // 2 + k + 1
            aki = (2.0 / 3.0) * (d1p[k] - d1m[k]) - (1.0 / 12.0) * (d2p[k] - d2m[k])
            apoldp[kvl - 1] = aki * sfe / autodb
        for j in range(i):
            hnucj = float(np.sum(efval * geo[:, j] * tore * EV / A0)) * FPC_9
            seq = []
            for fi, fj in ((1, 1), (1, -1), (-1, -1), (-1, 1)):
                e = np.zeros(3)
                e[i], e[j] = fi * efval, fj * efval
                h, p = heat_at(e)
                dipind(p, geo)
                seq.append(h)
            for fi, fj in ((2, 2), (2, -2), (-2, -2), (-2, 2)):
                e = np.zeros(3)
                e[i], e[j] = efval * fi, efval * fj
                seq.append(heat_at(e)[0])
            hpp, hpm, hmm, hmp, h2pp, h2pm, h2mm, h2mp = seq
            hpp = hpp + hnuc + hnucj
            hpm = hpm + hnuc - hnucj
            hmm = hmm - hnuc - hnucj
            hmp = hmp - hnuc + hnucj
            h2pp = h2pp + 2.0 * (hnuc + hnucj)
            h2pm = h2pm + 2.0 * (hnuc - hnucj)
            h2mm = h2mm - 2.0 * (hnuc + hnucj)
            h2mp = h2mp - 2.0 * (hnuc - hnucj)
            aterm = (1.0 / 48.0) * (h2pp - h2pm - h2mp + h2mm) - (1.0 / 3.0) * (
                hpp - hpm - hmp + hmm
            )
            apole4[(idx * (idx - 1)) // 2 + j] = aterm * sfe * sfe / autokc
    out = {}
    for name, a in (
        ("polarizability_energy", apole4),
        ("polarizability_dipole", apoldp),
    ):
        for k in (0, 2, 5):
            a[k] = pol_vol(a[k], z)
        m = np.array([[a[0], a[1], a[3]], [a[1], a[2], a[4]], [a[3], a[4], a[5]]])
        out[name] = [float(v) for v in np.linalg.eigvalsh(m)]
    return out
