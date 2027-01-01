"""IRC=n from a saddle point and DRC from rest (forces/force.F90 IRC branch, forces/freqcy.F90 normal coordinates,
reactions/drc.F90, reactions/prtdrc.F90, reactions/drcout.F90, reactions/quadr.F90), for the first points of the path.

FORCE at the input geometry gives the normal coordinates (freqcy with eorc: mass-weighted eigenvectors with the sign
of their largest component made positive (phase_lock), then each taken back to Cartesian displacements and scaled to a
total atomic motion of 1 Angstrom). DRC negates the first of them, takes mode |n| (times -1 for n < 0), removes the
centre-of-mass motion and scales it to a kinetic energy of 2 kcal/mol; the path then follows the gradient with the
original's time steps, its kinetic energy being removed once the geometry has moved by 0.1 Angstrom. PRTDRC prints a
point at every step after the second, with the potential energy and the movement (the sum over atoms of the distance
from the start) of the step two calls back; DRCOUT skips a point whose movement equals the previous point's.
"""

import math
import re

import numpy as np

from . import gradient
from .energy import evaluate
from .constants import MASS
from .force import force_core
from .scf import ScfState
from .system import Electrons


def _normal_coordinates(vecs, mass):
    """phase_lock and the eorc part of freqcy: Cartesian modes (columns), total atomic motion 1 Angstrom."""
    nvar = vecs.shape[0]
    v = vecs.copy()
    for i in range(nvar):
        asum, ssum = 0.0, 0.0
        for j in range(nvar):
            if abs(v[j, i]) > asum:
                asum = abs(v[j, i])
                ssum = v[j, i]
        if ssum < 0.0:
            v[:, i] = -v[:, i]
    w = np.repeat(1.0 / np.sqrt(mass), 3)
    out = np.zeros_like(v)
    for i in range(nvar):
        c = v[:, i] * w
        s = 0.0
        for a in range(nvar // 3):
            s = s + math.sqrt(c[3 * a] ** 2 + c[3 * a + 1] ** 2 + c[3 * a + 2] ** 2)
        out[:, i] = c * (1.0 / s)
    return out


def _quadr(f0, f1, f2, x1, x2):
    """reactions/quadr.F90: f(x) = a + b x + c x^2 through (0, f0), (x1, f1), (x2, f2)."""
    c = (x2 * (f1 - f0) - x1 * (f2 - f0)) / (x2 * x1 * (x1 - x2))
    b = (f1 - f0 - c * x1**2) / x1
    return f0, b, c


class _Printer:
    """PRTDRC / DRCOUT without X-, T- or H-PRIORITY keywords.

    IRC: one point per call from the third call on (at the geometry of two calls back), a point being skipped when its
    movement equals the previous point's. DRC: time priority every 0.1 fs, each point interpolated by the quadratic
    through the last three calls; a point at the time of the previous one (within 5e-4 fs) is skipped. Each point is
    (potential, kinetic energy, movement), the movement being the sum over atoms of the distance from the start.
    """

    def __init__(self, ref, drc):
        self.ref = np.array(ref, float).reshape(-1, 3)
        self.drc = drc
        self.stept = 0.1 if drc else 0.0
        self.iloop = 1
        self.e = [0.0, 0.0, 0.0]  # escf0, escf1, escf2
        self.k = [0.0, 0.0, 0.0]  # ekin0, ekin1, ekin2
        self.x = [0.0, 0.0, 0.0]  # xtot0, xtot1, xtot2
        self.totime = 0.0
        self.told1 = self.told2 = 0.0
        self.tref = 0.0
        self.ione = 1
        self.last_rxn = 10.0
        self.last_point = -1.0e8
        self.points = []

    def _out(self, time, fract, e3, k3, x3):
        if self.drc:
            if abs(self.last_point - time) < 5.0e-4:
                return
            self.last_point = time
        rc_escf = e3[0] + e3[1] * fract + e3[2] * fract**2
        ekin = k3[0] + k3[1] * fract + k3[2] * fract**2
        rxn = x3[0] + x3[1] * fract + x3[2] * fract**2
        if not self.drc:
            if abs(rxn - self.last_rxn) < 1.0e-7:
                return
            self.last_rxn = rxn
        self.points.append((rc_escf, ekin, rxn))

    def __call__(self, deltt, xparam, escf, ekin):
        deltat = deltt * 1.0e15
        e, k, x = self.e, self.k, self.x
        if self.iloop == 1:
            e[1] = e[0] = escf
            k[1] = k[0] = ekin
        t1 = max(self.told2, 0.02)
        t2 = max(self.told1, 0.02) + t1
        k[2], k[1], k[0] = k[1], k[0], ekin
        k3 = _quadr(k[2], k[1], k[0], t1, t2)
        e[2], e[1], e[0] = e[1], e[0], escf
        e3 = _quadr(e[2], e[1], e[0], t1, t2)
        xx = np.asarray(xparam, float).reshape(-1, 3)
        s1 = 0.0
        for a in range(len(xx)):
            s1 = s1 + math.sqrt(float(np.sum((xx[a] - self.ref[a]) ** 2)))
        x[2], x[1], x[0] = x[1], x[0], 0.0 + s1
        x3 = _quadr(x[2], x[1], x[0], t1, t2)
        if self.iloop >= 3:
            fract = -10.0
            nfract = 1
            tsteps = []
            if self.stept != 0.0:
                if abs(self.totime + self.told2 - self.tref) > self.stept:
                    i = int(self.totime / self.stept)
                    fract = i * self.stept - self.totime
                    i = int((self.told2 + self.totime) / self.stept)
                    j = int(self.totime / self.stept)
                    nfract = i - j + self.ione
                    self.ione = 0
                    tsteps = [fract + m * self.stept for m in range(1, nfract + 1)]
                    self.tref = self.tref + nfract * self.stept
            else:
                fract = 0.0
            if fract >= -9.0:
                if fract == 0.0 and nfract == 1:
                    self._out(self.totime, 0.0, e3, k3, x3)
                else:
                    for ts in tsteps:
                        self._out(self.totime + ts, ts, e3, k3, x3)
        elif self.iloop == 1:
            self._out(0.0, 0.0, e3, k3, x3)
        self.totime = self.totime + self.told2
        self.told2 = self.told1
        self.told1 = deltat
        self.iloop += 1


def _trajectory(
    z,
    el,
    state,
    mass,
    geo0,
    velo0,
    *,
    precise,
    l_irc,
    half,
    addonk,
    addk,
    letot,
    let,
    deltat,
    minstep,
    npoints,
):
    """The main loop of reactions/drc.F90 (no restart, no KINETIC, no GNORM, no EPS), until npoints are printed."""
    n = len(z)
    nvar = 3 * n
    accu, cnvg = (0.25, 0.000001) if precise else (1.0, 0.00001)
    stepxx = 0.01 if l_irc else 0.0
    ilim = 30
    n_min = 40
    gnlim = 1.0
    am = np.repeat(mass, 3)
    xparam = np.asarray(geo0, float).ravel().copy()
    georef = xparam.copy()
    velo0 = np.asarray(velo0, float).copy()
    quadr = 1.0
    etot = 0.0
    escf = 0.0
    const = 1.0
    ekin = 0.0
    elost1 = 0.0
    etold = 0.0
    dlold2 = 0.0
    delold = 10.0
    gnorm = 0.0
    old_hof = new_hof = 0.0
    escf_min = 1.0e20
    n_escf = 0
    i_constant = 1
    one = 0.0
    past10 = [0.0] * 10
    past10[4] = 100.0
    grold2 = np.zeros(nvar)
    grold = np.zeros(nvar)
    grad = np.zeros(nvar)
    velo1 = np.zeros(nvar)
    velo2 = np.zeros(nvar)
    velo3 = np.zeros(nvar)
    printer = _Printer(georef, drc=not l_irc)
    xparam_geo = xparam.copy()
    for iloop in range(1, 5001):
        error = etot - (ekin + escf)
        if iloop > 2:
            quadr = 1.0 + error / (ekin * const + 0.001) * 0.5
            quadr = min(1.3, max(0.8, quadr))
        else:
            quadr = 1.0
        if (let or ekin > 0.2) and addk:
            etot = etot + addonk
            addk = False
            addonk = 0.0
        const = max(1.0e-36, 0.5 ** (deltat * 1.0e15 / half))
        const = math.sqrt(const)
        ekin = 0.0
        delta1 = delold + dlold2
        elost = 0.0
        if iloop > 3:
            for i in range(nvar):
                velo1[i] = 1.0 / am[i] * grad[i]
                velo3[i] = (
                    2.0
                    / am[i]
                    * (delta1 * (grold[i] - grad[i]) - delold * (grold2[i] - grad[i]))
                    / (delta1 * (delold**2 * 1.0e30) - delold * (delta1**2 * 1.0e30))
                )
                velo2[i] = (
                    1.0
                    / am[i]
                    * (grad[i] - grold[i] - 0.5 * velo3[i] * (1.0e30 * delold**2))
                    / (delold * 1.0e15)
                )
            if l_irc:
                velo2[:] = 0.0
                velo3[:] = 0.0
            while True:
                startv = np.empty(nvar)
                for i in range(nvar):
                    startv[i] = xparam[i] - 1.0e8 * (
                        deltat * velo0[i] * one
                        + 0.5 * deltat**2 * velo1[i]
                        + 0.16666 * (deltat**2 * 1.0e15) * deltat * velo2[i]
                        + 0.0416666 * deltat**2 * (1.0e30 * deltat**2) * velo3[i]
                    )
                if stepxx < 1.0e-5 or (l_irc and iloop > 4):
                    break
                s = 1.0e-5
                for i in range(nvar):
                    s = s + (xparam[i] - startv[i]) ** 2
                s = stepxx / math.sqrt(s)
                if 0.8 < s < 1.25:
                    break
                deltat = deltat * max(0.99, min(1.01, s))
            s = 0.0
            for i in range(nvar):
                s = s + (xparam_geo[i] - georef[i]) ** 2
            if s > 0.01:
                gnorm = 4.0
            if l_irc:
                velo0[:] = 0.0
            for i in range(nvar):
                velo0[i] = (
                    velo0[i]
                    + deltat * velo1[i]
                    + 0.5 * deltat**2 * velo2[i] * 1.0e15
                    + 0.166666 * deltat * (1.0e30 * deltat**2) * velo3[i]
                )
                if let or gnorm > 3.0:
                    let = True
                    elost = elost + velo0[i] ** 2 * am[i] * (1 - const**2)
                    velo0[i] = velo0[i] * const * quadr
                ekin = ekin + velo0[i] ** 2 * am[i]
            xparam = startv.copy()
        else:
            for i in range(nvar):
                velo1[i] = 1.0 / am[i] * grad[i]
                velo2[i] = 1.0 / am[i] * (grad[i] - grold[i]) / (1.0e15 * delold)
                velo3[i] = 0.0
                xparam[i] = xparam[i] - 1.0e8 * (
                    deltat * velo0[i] * one
                    + 0.5 * deltat**2 * velo1[i]
                    + 0.16666 * (deltat**2 * 1.0e15) * deltat * velo2[i]
                    + 0.0416666 * deltat**2 * (1.0e30 * deltat**2) * velo3[i]
                )
                velo0[i] = (
                    velo0[i]
                    + deltat * velo1[i]
                    + 0.5 * deltat**2 * velo2[i] * 1.0e15
                    + 0.166666 * deltat * (1.0e30 * deltat**2) * velo3[i]
                )
                if let or gnorm > 3.0:
                    let = True
                    elost = elost + velo0[i] ** 2 * am[i] * (1 - const**2)
                    velo0[i] = velo0[i] * const * quadr
                ekin = ekin + velo0[i] ** 2 * am[i]
        one = 1.0
        if let or gnorm > 3.0:
            if not letot:
                if abs(half) < 1.0e-3:
                    etot = escf + elost1
                    addonk = 0.0
                    elost1 = 0.0
                    elost = 0.0
                    deltat = 5.0e-16
                else:
                    etot = etot - addonk
            letot = True
        ekin = 0.5 * ekin / 4.184e10
        if letot and abs(half) > 0.00001:
            etot = etot - ekin / const**2 + ekin
        elost1 = elost1 + 0.5 * elost / 4.184e10
        grold2 = grold.copy()
        grold = grad.copy()
        if abs(new_hof) > 1.0e-20:
            old_hof = escf
        ev = evaluate(
            z,
            xparam.reshape(n, 3),
            el,
            state=state,
            gnorm=gnorm,
            precise=precise,
            last=True,
        )
        escf = ev.heat
        grad = gradient.cartesian_gradient(
            z, xparam.reshape(n, 3), el, ev.scf, precise
        ).ravel()
        xparam_geo = xparam.copy()  # COMPFG puts the geometry into GEO
        if abs(new_hof) < 1.0e-20:
            old_hof = escf + 5.0
            new_hof = escf
        new_hof = escf
        gnorm = math.sqrt(float(grad @ grad))
        grad = grad * 4.184e18
        if iloop == 1:
            grold = grad.copy()
        dlold2 = delold
        delold = deltat
        s = 0.0
        for i in range(nvar):
            s = s + ((grad[i] - grold[i]) / 4.184e18) ** 2
        done = False
        if abs(half) < 0.001:
            deltat = (
                deltat
                * min(2.0, 2.0e-4 * accu / (abs(escf + elost1 - etold) + 1.0e-20))
                ** 0.25
            )
            etold = escf + elost1
            if (
                iloop > ilim and addonk < 1.0e-5 and abs(old_hof - new_hof) < cnvg
            ) or iloop > 10000:
                i_constant += 1
                if i_constant > 3 or iloop > 10000:
                    done = True
            else:
                i_constant = 1
            if not done:
                if escf < escf_min or iloop < 10:
                    escf_min = escf
                    n_escf = 0
                else:
                    n_escf += 1
                    if n_escf > n_min:
                        done = True
        else:
            deltat = deltat * min(1.05, 10.0 * accu / (s + 1.0e-4))
            deltat = min(deltat, 3.0e-15 * accu)
            past10[9] = gnorm
            s = 0.0
            for i in range(9):
                s = s + abs(past10[i] - past10[i + 1])
                past10[i] = past10[i + 1]
            if s < gnlim:
                done = True
            deltat = min(deltat, 2.0e-15)
        if done:
            break
        deltat = max(minstep, deltat)
        if abs(half) < 0.00001:
            if iloop == 1:
                etot = escf + elost1  # PRTDRC's first call sets the caller's ETOT
            printer(deltat, xparam, escf, elost1)
        else:
            if iloop == 1:
                etot = escf + ekin
            printer(deltat, xparam, escf, ekin)
        if len(printer.points) >= npoints:
            break
    return printer.points[:npoints]


def irc_job(job, npoints):
    kw = " " + " ".join(job.keywords.upper().split()) + " "
    c = force_core(job, force_kw=" FORCE " in kw)
    z, el, state = c["z"], c["el"], c["state"]
    mass = c["mass"]
    n = len(z)
    nvar = 3 * n
    cnorml = _normal_coordinates(c["vecs"], mass)
    startv = cnorml.T.ravel().copy()  # mode k at (k-1)*nvar, as cnorml(j + (k-1)*nvar)
    geo0 = np.asarray(c["coords"], float).ravel()
    open_rhf = (not el.uhf) and el.nopen > el.nclose
    minstep = 5.0e-16 if open_rhf else 1.0e-16
    addonk = 2.0
    if float(startv[:nvar] @ startv[:nvar]) > 0.001:
        startv[:nvar] = -startv[:nvar]
    if addonk > 1.0e-4:
        startv[:nvar] = startv[:nvar] * addonk
    half = math.copysign(max(0.000001, abs(0.0)), 0.0)
    deltat = min(1.0e-13, 1.0e-16 * (n * 0.25) ** 4)
    m = re.search(r"IRC=([-+]?\d+)", kw)
    k = int(m.group(1))
    one = 1.0
    if k < 0:
        k, one = -k, -1.0
    kl = (k - 1) * nvar
    velo0 = np.zeros(nvar)
    velo1 = np.zeros(3)
    summas = 0.0
    for ii in range(n):
        ams = mass[ii]
        summas = summas + ams
        for j in range(3):
            velo0[3 * ii + j] = startv[kl + 3 * ii + j] * one
            velo1[j] = velo1[j] + velo0[3 * ii + j] * ams
    velo1 = -velo1 / summas
    summ = 0.0
    for ii in range(n):
        for j in range(3):
            velo0[3 * ii + j] = velo0[3 * ii + j] + velo1[j]
            summ = summ + velo0[3 * ii + j] ** 2 * mass[ii]
    if summ < 1.0e-4:
        return {
            "heat_of_formation": c["heat"],
            "irc_potentials": [],
            "irc_movements": [],
        }
    summ = math.sqrt(addonk / (0.5 * summ / 4.184e10))
    if summ > 1.0e-10:
        velo0 = velo0 * summ
    pts = _trajectory(
        z,
        el,
        state,
        mass,
        geo0,
        velo0,
        precise=job.precise,
        l_irc=True,
        half=half,
        addonk=addonk,
        addk=False,
        letot=False,
        let=False,
        deltat=deltat,
        minstep=minstep,
        npoints=npoints,
    )
    return {
        "heat_of_formation": c["heat"],
        "irc_potentials": [float(p[0]) for p in pts],
        "irc_movements": [float(p[2]) for p in pts],
    }


def drc_job(job, npoints):
    """DRC or DRC=t (half-life of the kinetic energy in fs) from rest at the input geometry."""
    kw = " " + " ".join(job.keywords.upper().split()) + " "
    z = job.z
    n = len(z)
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    mass = np.array([MASS[zz] for zz in z])
    m = re.search(r"DRC=([-+]?[\d.]+(?:[ED][-+]?\d+)?)", kw)
    half = float(m.group(1).replace("D", "E")) if m else 1.0e6
    half = math.copysign(max(0.000001, abs(half)), half)
    pts = _trajectory(
        z,
        el,
        ScfState(),
        mass,
        np.asarray(job.coords, float),
        np.zeros(3 * n),
        precise=job.precise,
        l_irc=False,
        half=half,
        addonk=0.0,
        addk=True,
        letot=True,
        let=False,
        deltat=1.0e-16,
        minstep=1.0e-16,
        npoints=npoints,
    )
    return {
        "heat_of_formation": float(pts[0][0]) if pts else None,
        "drc_potentials": [float(p[0]) for p in pts],
        "drc_kinetic": [float(p[1]) for p in pts],
        "drc_movements": [float(p[2]) for p in pts],
    }
