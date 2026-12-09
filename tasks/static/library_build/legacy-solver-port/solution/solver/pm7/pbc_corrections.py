"""PM7 corrections of a periodic cell (SET_UP_DENTATE, PM6_DH_Disp and their gradient with ``id > 0``).

* bonds (used for the C6 of carbon): an atom pair is bonded when its shortest distance over the images of the
  neighbouring cells (-1..1 along every translation vector) is within the usual covalent-radius criterion;
* dispersion: pairs i < j only (an atom has no dispersion with its own images), summed over the images of j in the
  neighbouring cells, only up to 6.5 A and with the extra factor 1 - exp(-(R - 6.5)^2);
* hydrogen bonds: the molecular code with distances, angles and dihedrals taken over the images (DISTANCE, BANGLE
  and DIHED of a cell, see ImageMetric);
* dispersion gradient: the original's forward difference of the energy of atom k, but filed under the gradient entry
  ``k`` of an array that holds every atom in every cell of the lattice box (``numat * l123`` entries), i.e. under atom
  ``(k - 1) // l123 + 1`` (1-based).  The gradient of atom k therefore does not contain its own dispersion term.
"""

import math

import numpy as np

from .corrections import (
    _ALPHA,
    _C6,
    _CSCALE,
    _NEFF,
    _R0,
    _S,
    angle_from_squares,
    dihed_from_vectors,
)
from .system import COVALENT_RADIUS

DISP_LIMIT = 6.5


def connectivity_periodic(z, coords, lat):
    cells_sh = lat.near_cells()[1]
    n = len(z)
    nb = [0] * n
    ib = [[] for _ in range(n)]
    for i in range(n):
        for j in range(i):
            d = coords[j][None, :] + cells_sh - coords[i][None, :]
            d2 = float(np.min(np.einsum("ij,ij->i", d, d)))
            il, iu = min(z[i], z[j]), max(z[i], z[j])
            safety = 1.1
            if il == 1:
                if iu == 6:
                    safety = 1.25
            elif il == 6:
                if iu < 8:
                    safety = 1.2
            elif il == 16:
                if iu == 16:
                    safety = 1.2
            if d2 < (safety * (COVALENT_RADIUS[z[i]] + COVALENT_RADIUS[z[j]])) ** 2:
                if nb[i] < 15 and nb[j] < 15:
                    ib[i].append(j)
                    ib[j].append(i)
                    nb[i] += 1
                    nb[j] += 1
    for i in range(n):
        if z[i] != 1 or nb[i] < 2:
            continue
        ib[i] = [j for j in ib[i] if z[j] != 1]
        nb[i] = len(ib[i])
    return nb, ib


def _c6_r0(zi, zj, nbi, nbj):
    c6i = (0.95 if nbi == 4 else 1.65) if zi == 6 else _C6[zi]
    c6j = (0.95 if nbj == 4 else 1.65) if zj == 6 else _C6[zj]
    ni_, nj_ = _NEFF[zi], _NEFF[zj]
    c6 = (
        2.0
        * (c6i**2 * c6j**2 * ni_ * nj_) ** (1.0 / 3.0)
        / ((c6i * nj_**2) ** (1.0 / 3.0) + (c6j * ni_**2) ** (1.0 / 3.0))
    )
    r0 = (_R0[zi] ** 3 + _R0[zj] ** 3) / (_R0[zi] ** 2 + _R0[zj] ** 2) / 1000.0 * 2.0
    return c6, r0


def _pair_disp(c6, r0, v):
    """sum over the image vectors v (Angstrom) of one pair (kcal/mol, before cscale)."""
    s = 0.0
    for vec in v:
        rij = math.sqrt(float(vec @ vec)) * 0.1
        if rij * 10.0 < DISP_LIMIT:
            damp = 1.0 / (1.0 + math.exp(-_ALPHA * (rij / (_S * r0) - 1.0)))
            s += (
                c6
                / rij**6
                * damp
                / (1000.0 * 4.184)
                * (1.0 - math.exp(-((rij * 10.0 - DISP_LIMIT) ** 2)))
            )
    return s


def _disp(z, coords, nbonds, shifts, atoms, all_pairs):
    e = 0.0
    n = len(z)
    for ii, i in enumerate(atoms):
        if z[i] not in _C6:
            continue
        j0 = ii + 1 if all_pairs else 0
        for j in range(j0, n):
            if i == j or z[j] not in _C6:
                continue
            c6, r0 = _c6_r0(z[i], z[j], nbonds[i], nbonds[j])
            v = coords[i][None, :] - coords[j][None, :] + shifts
            e -= _pair_disp(c6, r0, v)
    return e * _CSCALE


def dispersion_energy(z, coords, nbonds, lat):
    return _disp(z, coords, nbonds, lat.near_cells()[1], list(range(len(z))), True)


def dispersion_gradient(z, coords, nbonds, lat, delta=1.0e-5):
    """Atom gradients (kcal/mol/A) as the original accumulates them (see the module docstring)."""
    n = len(z)
    g = np.zeros((n, 3))
    x = np.array(coords, float)
    sh = lat.near_cells()[1]
    for k in range(n):
        e0 = _disp(z, x, nbonds, sh, [k], False)
        target = k // lat.l123
        for i in range(3):
            x[k, i] += delta
            e1 = _disp(z, x, nbonds, sh, [k], False)
            x[k, i] -= delta
            s1 = (e0 - e1) / delta
            if abs(s1) < 50.0:
                g[target, i] -= s1
    return g


class ImageMetric:
    """Geometry of a cell as the hydrogen-bond code of the original sees it: DISTANCE is the shortest distance over all
    images in the lattice box; BANGLE takes the three shortest squared distances over the neighbouring cells (each
    pair on its own) and DIHED the shortest vectors from atom k over the neighbouring cells."""

    def __init__(self, lat):
        self.shifts = lat.shifts
        self.near = lat.near_cells()[1]

    def _min_vec(self, v):
        d = v[None, :] + self.near
        r = np.einsum("ij,ij->i", d, d)
        k = int(np.argmin(r))
        return d[k], float(r[k])

    def bangle(self, xyz, i, j, k):
        return angle_from_squares(
            self._min_vec(xyz[i] - xyz[j])[1],
            self._min_vec(xyz[k] - xyz[j])[1],
            self._min_vec(xyz[i] - xyz[k])[1],
        )

    def dihed(self, xyz, i, j, k, l):
        return dihed_from_vectors(
            self._min_vec(xyz[i] - xyz[k])[0],
            self._min_vec(xyz[j] - xyz[k])[0],
            self._min_vec(xyz[l] - xyz[k])[0],
        )

    def dist2(self, xyz, a, b):
        d = xyz[a][None, :] + self.shifts - xyz[b][None, :]
        return float(np.min(np.einsum("ij,ij->i", d, d)))

    def dist(self, xyz, a, b):
        return math.sqrt(self.dist2(xyz, a, b))


def hbond_energy_and_gradient(z, coords, lat, want_grad):
    """PM7 hydrogen-bond correction of a cell (Hydrogen_bond_corrections with images)."""
    from .corrections import hbond_energy_and_gradient as hb

    return hb(z, coords, want_grad, metric=ImageMetric(lat))


def hbond_energy(z, coords, lat):
    return hbond_energy_and_gradient(z, coords, lat, False)[0]


def setup_nhco_periodic(z, coords, lat):
    """SETUP_NHCO of a cell: the O=C-N-H groups found with the cell's DISTANCE (shortest over the images of the lattice
    box), in the loop order of the molecular code."""
    from .corrections import HTYPE_PM7  # noqa: F401  (same constant)

    m = ImageMetric(lat)
    xyz = np.asarray(coords, float)
    n = len(z)
    d = lambda a, b: m.dist(xyz, a, b)  # noqa: E731
    nhco = []
    for j in range(n):
        if z[j] != 6:
            continue
        found = False
        for i in range(n):
            if z[i] != 8 or d(i, j) > 1.3:
                continue
            for k in range(n):
                if z[k] != 7 or d(k, j) > 1.6:
                    continue
                for l in range(n):  # noqa: E741
                    if z[l] != 1 or d(k, l) > 1.3:
                        continue
                    for mm in range(n):
                        if mm in (k, l, j) or d(mm, k) > 1.7:
                            continue
                        if any(nhco[jj][2] == k for jj in range(0, len(nhco), 2)):
                            continue
                        nhco.append((i, j, k, mm))
                        nhco.append((i, j, k, l))
                        found = True
                        break
                    if found:
                        break
                if found:
                    break
            if found:
                break
    return nhco


def nhco_energy_periodic(z, coords, lat):
    """The N-H-C=O torsion term of a cell (htype * sin^2 of every listed dihedral, DIHED over the images)."""
    from .corrections import HTYPE_PM7

    m = ImageMetric(lat)
    xyz = np.asarray(coords, float)
    return sum(HTYPE_PM7 * math.sin(m.dihed(xyz, a, b, c, d)) ** 2 for a, b, c, d in setup_nhco_periodic(z, xyz, lat))


def nhco_gradient_periodic(z, coords, lat, delta=1.0e-8):
    """The original's central difference of the torsion term, filed like the dispersion gradient: the derivative with
    respect to atom k goes to the entry of atom k // l123 (the array covers every atom in every cell of the box)."""
    from .corrections import HTYPE_PM7

    m = ImageMetric(lat)
    x = np.array(coords, float)
    g = np.zeros((len(z), 3))
    for a, b, c, d in setup_nhco_periodic(z, x, lat):
        for atom in (a, b, c, d):
            target = atom // lat.l123
            for k in range(3):
                x[atom, k] -= delta
                refh = HTYPE_PM7 * math.sin(m.dihed(x, a, b, c, d)) ** 2
                x[atom, k] += 2.0 * delta
                heat = HTYPE_PM7 * math.sin(m.dihed(x, a, b, c, d)) ** 2
                x[atom, k] -= delta
                g[target, k] -= (refh - heat) / (2.0 * delta)
    return g
