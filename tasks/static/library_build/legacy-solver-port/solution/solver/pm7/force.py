"""FORCE job: port of FORCE / FMAT / FREQCY of MOPAC (PRECISE Hessian from analytic-style gradients)."""

import math
import re

import numpy as np

from . import gradient
from .constants import FPC_9, MASS, PI
from .energy import atomic_charges, dipole_vector, evaluate
from .scf import ScfState
from .system import Electrons, Job, connectivity
from .sym import point_group_ops, build_group

SCFCRT = None
FPC_6 = 6.62607015e-27  # Planck, erg s
FPC_8 = 2.99792458e10  # c, cm/s
FPC_10 = 6.02214076e23  # Avogadro


def _axis(coord, mass):
    """AXIS: centred coordinates, principal-axes matrix and the smallest moment."""
    wsum = mass.sum()
    cm = (mass[:, None] * coord).sum(axis=0) / wsum
    xyz = coord - cm
    x, y, z = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    t = np.array([1, 2, 3, 4, 5, 6], float) * 1.0e-10
    t[0] += np.sum(mass * (y * y + z * z))
    t[1] -= np.sum(mass * x * y)
    t[2] += np.sum(mass * (z * z + x * x))
    t[3] -= np.sum(mass * z * x)
    t[4] -= np.sum(mass * y * z)
    t[5] += np.sum(mass * (x * x + y * y))
    m = np.array([[t[0], t[1], t[3]], [t[1], t[2], t[4]], [t[3], t[4], t[5]]])
    eig, evec = np.linalg.eigh(m)
    for i in range(3):
        if evec[i, i] < 0.0:
            evec[:, i] = -evec[:, i]
    det = np.linalg.det(evec)
    if det < 0:
        s = 1.0
        idx = 0
        for j in range(3):
            if evec[j, j] < s:
                s = evec[j, j]
                idx = j
        evec[:, idx] = -evec[:, idx]
    return xyz, evec, eig


def _frame(fm, xyz, mass, rot, n_trivial):
    """FRAME mode 1: add 40000+100 i to the translations/rotations (fm is a full symmetric matrix)."""
    n = len(mass)
    n3 = 3 * n
    coord1 = xyz @ rot
    vib = np.zeros((6, n3))
    for i in range(n):
        w = math.sqrt(mass[i])
        j = 3 * i
        vib[0, j] = w
        vib[1, j + 1] = w
        vib[2, j + 2] = w
        vib[4, j] = coord1[i, 2] * w
        vib[5, j] = coord1[i, 1] * w
        vib[3, j + 1] = coord1[i, 2] * w
        vib[5, j + 1] = -coord1[i, 0] * w
        vib[3, j + 2] = -coord1[i, 1] * w
        vib[4, j + 2] = -coord1[i, 0] * w
    for i in range(n):
        j = 3 * i
        for k in range(3, 6):
            v = vib[k, j : j + 3].copy()
            vib[k, j : j + 3] = rot @ v
    sums = np.sum(vib**2, axis=1)
    if n_trivial == 5:
        thr = 0.01 + sums.min()
        for i in range(6):
            if sums[i] > thr:
                sums[i] = math.sqrt(1.0 / sums[i])
    else:
        sums = np.sqrt(1.0 / sums)
    shift = np.array([40000.0 + 100.0 * (i + 1) for i in range(6)])
    vib = vib * sums[:, None]
    return fm + (vib.T * shift) @ vib


def _block(hm, k, l):
    """3x3 block (rows: coordinates of atom k, columns: atom l) of the lower-triangle matrix hm (1-based)."""
    out = np.empty((3, 3))
    for a in range(3):
        for b in range(3):
            p = 3 * k + a + 1
            q = 3 * l + b + 1
            out[a, b] = hm[p, q] if p >= q else hm[q, p]
    return out


def _symh(hm, i, n, mats, ipo, numat):
    """port of SYMH: rows of atom i from those of its image k = ipo(i,n) < i."""
    A = mats[n]
    k = ipo[n][i]
    for j in range(numat - 1, i, -1):
        l = ipo[n][j]
        B = _block(hm, k, l)
        if k > l:
            fact = 0.5
        else:
            fact = 0.5 if l < i else 1.0
        T2 = A.T @ (fact * B) @ A
        for a in range(3):
            for b in range(3):
                hm[3 * j + a + 1, 3 * i + b + 1] = T2[b, a]
    B = 0.5 * _block(hm, k, k)
    T2 = A.T @ B @ A
    for a in range(3):
        for b in range(a + 1):
            hm[3 * i + a + 1, 3 * i + b + 1] = T2[a, b]
    for p in range(3 * i + 1, 3 * i + 4):
        hm[p, 1 : p + 1] *= 2.0


def _symt(hm, nvar, mats, ipo):
    nsym = len(mats)
    if nsym < 2:
        return hm
    numat = nvar // 3
    ha = np.zeros_like(hm)
    for n in range(nsym):
        A = mats[n]
        for i in range(numat):
            for j in range(i):
                k = ipo[n][i]
                l = ipo[n][j]
                T2 = A.T @ _block(hm, k, l) @ A
                for a in range(3):
                    for b in range(3):
                        ha[3 * i + a + 1, 3 * j + b + 1] += T2[a, b]
            k = ipo[n][i]
            T2 = A.T @ _block(hm, k, k) @ A
            for a in range(3):
                for b in range(a + 1):
                    ha[3 * i + a + 1, 3 * i + b + 1] += T2[a, b]
    return ha / nsym


def _symt_dip(deldip, mats, ipo):
    """The dipole-derivative part of SYMT: the average over the group of R D(image) R^T per atom."""
    nsym = len(mats)
    if nsym < 2:
        return deldip
    numat = deldip.shape[1] // 3
    out = np.zeros_like(deldip)
    for n in range(nsym):
        A = mats[n]
        for i in range(numat):
            k = ipo[n][i]
            out[:, 3 * i : 3 * i + 3] += A.T @ deldip[:, 3 * k : 3 * k + 3] @ A
    return out / nsym


def hessian(z, coords, el, state, gnorm, precise, sym=None, force=True):
    """FMAT.  Returns the lower-triangle Hessian (1-based (nvar+1)^2 array), in mdyn/A, and the dipole
    derivatives DELDIP (3, nvar): half the central difference of the dipole (Debye) at +-delta/2."""
    n = len(z)
    nvar = 3 * n
    fact = 4.184 / FPC_10 * 1.0e21
    x0 = np.array(coords, float).ravel()
    hm = np.zeros((nvar + 1, nvar + 1))
    deldip = np.zeros((3, nvar))

    def grad_at(x, want_dip=False):
        ev = evaluate(
            z,
            x.reshape(n, 3),
            el,
            state=state,
            gnorm=gnorm,
            precise=precise,
            last=True,
            scfcrt=SCFCRT,
            force=force,
        )
        g = gradient.cartesian_gradient(z, x.reshape(n, 3), el, ev.scf, precise).ravel()
        if not want_dip:
            return g
        q = atomic_charges(ev.scf.p, el)
        return g, dipole_vector(ev.scf.p, x.reshape(n, 3), el, q)

    iskip = 0
    for i in range(1, nvar + 1):
        if (i - 1) % 3 == 0:
            atom = (i - 1) // 3
            iskip = 0
            if sym is not None:
                mats, ipo = sym
                for jop in range(len(mats)):
                    if ipo[jop][atom] >= atom:
                        continue
                    _symh(hm, atom, jop, mats, ipo, n)
                    k = ipo[jop][atom]
                    A = mats[jop]
                    deldip[:, 3 * atom : 3 * atom + 3] = (
                        A.T @ deldip[:, 3 * k : 3 * k + 3] @ A
                    )
                    iskip = 3
                    break
        if iskip > 0:
            iskip -= 1
            continue
        ic = i - 1
        delta = 1.0 / 120.0
        if precise:
            x = x0.copy()
            x[ic] += delta
            g = grad_at(x)
            delta = delta * 10.0 / math.sqrt(float(g @ g))
            delta = min(0.05, max(0.005, delta))
            x = x0.copy()
            x[ic] += delta
            g2old = grad_at(x)
            x = x0.copy()
            x[ic] -= delta
            g2rad = grad_at(x)
        x = x0.copy()
        x[ic] += 0.5 * delta
        grold, dplus = grad_at(x, True)
        x = x0.copy()
        x[ic] -= 0.5 * delta
        grad, dminus = grad_at(x, True)
        deldip[:, ic] = (dplus - dminus) * 0.5 / delta
        if precise:
            dumy = (8.0 * (grold - grad) - (g2old - g2rad)) / delta * fact / 12.0
        else:
            dumy = (grold - grad) * 0.5 / delta * fact
        for q in range(1, i + 1):
            hm[i, q] += dumy[q - 1]
        for k in range(i, nvar + 1):
            hm[k, i] += dumy[k - 1]
    return hm, deldip


def mopac_frame(coords):
    """Cartesian -> internal -> Cartesian (XYZINT/GMETRY) amounts to: atom 1 at the origin, atom 2 on +x,
    atom 3 in the xy plane with y >= 0."""
    c = np.array(coords, float)
    n = len(c)
    if n < 2:
        return c
    v = c - c[0]
    ex = v[1] / np.linalg.norm(v[1])
    if n == 2:
        ey = np.cross(ex, np.array([0.0, 0.0, 1.0]))
        if np.linalg.norm(ey) < 1e-6:
            ey = np.cross(ex, np.array([0.0, 1.0, 0.0]))
    else:
        w = v[2] - (v[2] @ ex) * ex
        ey = w
        if np.linalg.norm(w) < 1e-9:
            # collinear start: use the first atom with a perpendicular displacement
            ey = None
            for k in range(3, n):
                w = v[k] - (v[k] @ ex) * ex
                if np.linalg.norm(w) > 1e-9:
                    ey = w
                    break
            if ey is None:
                ey = np.cross(ex, np.array([0.0, 0.0, 1.0]))
                if np.linalg.norm(ey) < 1e-6:
                    ey = np.cross(ex, np.array([0.0, 1.0, 0.0]))
    ey = ey / np.linalg.norm(ey)
    ez = np.cross(ex, ey)
    return v @ np.array([ex, ey, ez]).T


def force_job(
    job: Job, *, initial_coords: np.ndarray | None = None
) -> dict[str, float | list[float]]:
    c = force_core(job, initial_coords=initial_coords)
    heat, fr, mass, coords = c["heat"], c["fr"], c["mass"], c["coords"]
    const = 0.5 * FPC_10 * FPC_6 * FPC_8 / (1.0e10 * 4.184)
    zpe = float(np.sum(fr[fr > 0])) * const
    out = {
        "heat_of_formation": heat,
        "zero_point_energy": zpe,
        "frequencies": sorted(float(f) for f in fr),
    }
    if "THERMO" in job.keywords.upper():
        dipt, redmas = _mode_properties(
            c["vecs"][:, : c["nvib"]], c["w"], mass, c["deldip"]
        )
        out["vibrational_dipoles"] = [float(v) for v in dipt]
        out["reduced_masses"] = [float(v) for v in redmas]
        out.update(
            thermo_table(
                job.keywords,
                coords,
                mass,
                linear_rot(coords, mass),
                IROT[c["igroup"] - 1],
                fr,
                heat,
            )
        )
    return out


def force_core(job: Job, *, initial_coords=None, force_kw=True):
    """Compute the signed spectrum at a fixed geometry.

    Args:
        job: Cartesian structure and FORCE settings.
        initial_coords: Optional starting structure of a saddle search in
            Angstrom. Seed the SCF in the same molecular frame before
            approaching an exact symmetry plane to preserve occupations.

    Returns:
        Heat of formation and zero-point energy in kcal/mol, and the
        sorted vibrational frequencies in inverse centimeters.
    """
    z = job.z
    n = len(z)
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    coords = mopac_frame(job.coords)
    state = ScfState()
    if initial_coords is not None:
        evaluate(
            z,
            mopac_frame(initial_coords),
            el,
            state=state,
            precise=job.precise,
            force=force_kw,
        )
    ev = evaluate(
        z,
        coords,
        el,
        state=state,
        gnorm=0.0,
        precise=job.precise,
        last=True,
        force=force_kw,
    )
    heat = ev.heat
    ev = evaluate(
        z,
        coords,
        el,
        state=state,
        gnorm=0.0,
        precise=job.precise,
        last=True,
        force=force_kw,
    )  # 2nd COMPFG (with gradient)
    g0 = gradient.cartesian_gradient(z, coords, el, ev.scf, job.precise)
    gnorm = float(np.sqrt(np.sum(g0**2)))
    mass = np.array([MASS[zz] for zz in z])
    nvar = 3 * n

    xyz, rot, eig = _axis(coords, mass)
    nvib = nvar - 6
    linear = eig[0] < 3.0e-4
    if linear:
        nvib += 1
    n_trivial = nvar - nvib

    sym = None
    igroup = 1
    if not job.nosym:
        try:
            nb, ib = connectivity(z, coords)
            ops, st = point_group_ops(
                coords - (mass[:, None] * coords).sum(axis=0) / mass.sum(),
                z,
                mass,
                nb,
                ib,
            )
            igroup = st.igroup
            sym = build_group(
                coords - coords.mean(axis=0), ops
            )  # None: MOPAC stops with "PROBLEM IN SYMR"
        except Exception:
            sym = None
    hm, deldip = hessian(
        z, coords, el, state, gnorm, job.precise, sym=sym, force=force_kw
    )
    for loop in range(20):
        sumerr = 0.0
        for i in range(1, nvar + 1):
            s = 0.0
            for j in range(1, i):
                s += hm[i, j]
            for j in range(i + 1, nvar + 1):
                s += hm[j, i]
            err = hm[i, i] + s
            sumerr += abs(err)
            hm[i, i] = -s - err * 0.5
        if sym is not None:
            hm = _symt(hm, nvar, sym[0], sym[1])
            deldip = _symt_dip(deldip, sym[0], sym[1])
        if sumerr < 1.0e-6:
            break
    hl = hm[1:, 1:]
    fm = np.tril(hl) + np.tril(hl, -1).T
    oldf = fm.copy()
    w = np.repeat(1.0 / np.sqrt(mass), 3)
    fm = fm * w[:, None] * w[None, :]
    fm = _frame(fm, xyz, mass, rot, n_trivial)
    ev_, vecs = np.linalg.eigh(fm)
    freq = ev_.copy()
    for i in range(nvar):
        j = int((freq[i] + 50.0) * 0.01)
        freq[i] = freq[i] - j * 100
    freq = freq * 1.0e5
    c2pi = 1.0 / (FPC_8 * PI * 2.0)
    fr_all = np.sign(freq) * np.sqrt(FPC_10 * np.abs(freq)) * c2pi
    return {
        "z": z,
        "el": el,
        "coords": coords,
        "state": state,
        "heat": heat,
        "gnorm": gnorm,
        "mass": mass,
        "nvib": nvib,
        "vecs": vecs,
        "w": w,
        "deldip": deldip,
        "igroup": igroup,
        "fr": fr_all[:nvib],
        "fr_all": fr_all,
    }


# symmetry numbers of the point groups, in the order of the original's group table (force.F90, IROT)
IROT = (
    [1, 1, 1, 2, 4, 2, 2, 4, 3, 4, 2, 6, 3, 3, 5, 6, 3, 7, 8, 4, 4]
    + [8, 4, 5, 6, 12, 4, 6, 6, 7, 7, 8, 16, 8, 8, 5, 10, 10, 10, 6, 12, 12]
    + [14, 14, 14, 8, 16, 12, 12, 24, 12, 24, 24, 24, 1, 2, 1, 1, 1, 1]
)
FPC_5 = 1.987204258640832  # R, cal/(K mol)
FPC_7 = 1.380649e-16  # Boltzmann, erg/K


def _mode_properties(cmw, w, mass, deldip):
    """Per vibrational mode (columns of the mass-weighted unit eigenvectors cmw): the transition dipole DIPT of
    FORCE (dipole derivatives along the Cartesian mode, normalised as FREQCY and FORCE do) and the reduced mass of
    FREQCY, sum over atoms of (squared displacement of the atom)^2 * mass."""
    nat = len(mass)
    dipt, redmas = [], []
    for i in range(cmw.shape[1]):
        c = cmw[:, i]
        per_atom = (c.reshape(nat, 3) ** 2).sum(axis=1)
        redmas.append(float(np.sum(per_atom**2 * mass)))
        cu = c * w
        s = 1.0 / float(np.sum(np.sqrt((cu.reshape(nat, 3) ** 2).sum(axis=1))))
        cu = cu * s
        sum1 = 1.0e-20 + float(np.sum(cu**2))
        tr = (deldip @ cu) / math.sqrt(sum1)
        dipt.append(math.sqrt(float(np.sum(tr**2))))
    return dipt, redmas


def linear_rot(coords, mass):
    """AXIS: rotational constants (cm-1) A >= B >= C as the original passes them to THERMO (a = rot(3), ...)."""
    _, _, eig = _axis(np.asarray(coords, float), mass)
    const2 = FPC_6 * FPC_10 * 1.0e16 / (8.0 * PI**2 * FPC_8)
    rot = const2 / eig
    return rot[2], rot[1], rot[0]


def _reada(s, start):
    """READA: the first number at or after position start (0-based) of s."""
    m = re.search(r"[-+]?(\d+\.?\d*|\.\d+)([EeDd][-+]?\d+)?", s[start:])
    return float(m.group(0).replace("D", "E").replace("d", "e")) if m else 0.0


def _nint(x):
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


def _fdiv(a, b):
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def thermo_temperatures(keywords):
    """The temperature list of THERMO (thermo.F90): 298 K first, then THERMO(T1[,T2[,step]])."""
    kw = " ".join(keywords.upper().split())
    it1, it2, istep = 200, 400, 10
    i = kw.find("THERMO(")
    j = kw.find("THERMO=(")
    if i >= 0 or j >= 0:
        k = i if i >= 0 else j
        tmp = kw[kw.index("(", k) + 1 :]
        tmp = tmp[: tmp.index(")")] if ")" in tmp else tmp
        it1 = _nint(_reada(tmp, 0))
        if it1 < 100:
            it1 = 100
        ncomma = tmp.count(",")
        if ncomma == 0:
            it2 = it1 + 200
            istep = 10
        elif ncomma == 1:
            it2 = _nint(_reada(tmp, tmp.index(",") + 1))
            istep = _fdiv(it2 - it1, 20)
            if istep == 0:
                istep = 1
            elif istep < 5:
                istep = 2
            elif istep < 10:
                istep = 5
            elif istep < 20:
                istep = 10
            elif istep < 50:
                istep = 20
            elif istep < 100:
                istep = 50
            else:
                istep = 100
        else:
            a = tmp.index(",")
            b = tmp.index(",", a + 1)
            it2 = _nint(_reada(tmp, a + 1))
            istep = _nint(_reada(tmp, b + 1))
    if istep > it2:
        istep, it2 = it2, istep
    temps = [298.0]
    count = max(0, _fdiv(it2 - it1 + istep, istep)) if istep != 0 else 0
    temps += [float(it1 + m * istep) for m in range(count)]
    if len(temps) == 2 and abs(temps[0] - temps[1]) < 1.0e-4:
        temps = temps[:1]
    return temps


def thermo_table(keywords, coords, mass, abc, sym, freqs, escf):
    """THERMO: total enthalpy (cal/mol), heat capacity and entropy (cal/(K mol)) and heat of formation (kcal/mol)
    at each temperature of thermo_temperatures."""
    a, b, c = abc
    R, h, ak, ac = FPC_5, FPC_6, FPC_7, FPC_8
    mol_weight = float(np.sum(mass))
    vibs = [abs(float(v)) for v in freqs]
    linear = abs((a / (a + b + c)) * (b / (a + b + c)) * (c / (a + b + c))) < 1.0e-10
    temps = thermo_temperatures(keywords)
    res = {
        k: []
        for k in ("enthalpy", "heat_capacity", "entropy", "thermo_heat_of_formation")
    }
    h298 = 0.0
    for ir, tr in enumerate(temps):
        T = float(int(tr))
        c1 = h * ac / ak / T
        hv = cpv = sv1 = 0.0
        for wi in vibs:
            if wi < 1.0e-4:
                continue
            ewj = math.exp(-wi * c1)
            ewjr = 1.0 - ewj
            e0 = wi * ewj / ewjr
            hv += e0
            cpv += e0 * e0 / ewj
            sv1 += math.log(ewjr)
        e0 = R * c1
        sv = hv * e0 - R * sv1
        hv = hv * e0 * T
        cpv = cpv * e0 * c1
        if not vibs:
            cpr = hr = sr = 0.0
        elif not linear:
            e0 = PI / (a * b * c)
            cpr = 1.5 * R
            hr = cpr * T
            sr = R * (
                1.5 * math.log(1.0 / c1) - math.log(sym) + math.log(e0) / 2.0 + 1.5
            )
        else:
            qr = 1.0 / (c1 * a * sym)
            cpr = R
            hr = cpr * T
            sr = R * math.log(qr) + R
        cptr = 2.5 * R
        htr = cptr * T
        st = 4.96804 * (math.log(T) + 0.6 * math.log(mol_weight)) - 2.31482
        cptot = cptr + cpv + cpr
        stot = st + sv + sr
        htot = htr + hv + hr
        if ir == 0:
            h298 = htot
        res["enthalpy"].append(htot)
        res["heat_capacity"].append(cptot)
        res["entropy"].append(stot)
        res["thermo_heat_of_formation"].append(escf + (htot - h298) / 1000.0)
    res["thermo_temperatures"] = temps
    return res
