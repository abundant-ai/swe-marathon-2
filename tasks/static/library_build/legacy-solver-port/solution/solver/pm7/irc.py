"""IRC=n from a saddle point (forces/force.F90 IRC branch, forces/freqcy.F90 normal coordinates, reactions/drc.F90,
reactions/prtdrc.F90, reactions/drcout.F90), for the first points of the path.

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
from .force import force_core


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


class _Printer:
    """PRTDRC / DRCOUT for an IRC without X-, T- or H-PRIORITY: one point per call from the third call on."""

    def __init__(self, ref):
        self.ref = np.array(ref, float).reshape(-1, 3)
        self.iloop = 1
        self.escf0 = self.escf1 = self.escf2 = 0.0
        self.xtot0 = self.xtot1 = self.xtot2 = 0.0
        self.totime = 0.0
        self.told1 = self.told2 = 0.0
        self.last_rxn = 10.0
        self.points = []

    def __call__(self, deltt, xparam, escf):
        deltat = deltt * 1.0e15
        if self.iloop == 1:
            self.escf1 = escf
            self.escf0 = escf
        self.escf2 = self.escf1
        self.escf1 = self.escf0
        self.escf0 = escf
        self.xtot2 = self.xtot1
        self.xtot1 = self.xtot0
        x = np.asarray(xparam, float).reshape(-1, 3)
        s1 = 0.0
        for a in range(len(x)):
            s1 = s1 + math.sqrt(float(np.sum((x[a] - self.ref[a]) ** 2)))
        self.xtot0 = 0.0 + s1
        if self.iloop >= 3 or self.iloop == 1:
            # quadr(f0, f1, f2) at fract = 0 is f0, the value of two calls back
            rc_escf, rxn = self.escf2, self.xtot2
            if abs(rxn - self.last_rxn) >= 1.0e-7:
                self.last_rxn = rxn
                self.points.append((rc_escf, rxn))
        self.totime = self.totime + self.told2
        self.told2 = self.told1
        self.told1 = deltat
        self.iloop += 1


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

    precise = job.precise
    accu, cnvg = (0.25, 0.000001) if precise else (1.0, 0.00001)
    stepxx = 0.01
    ilim = 30
    n_min = 40
    open_rhf = (not el.uhf) and el.nopen > el.nclose
    minstep = 5.0e-16 if open_rhf else 1.0e-16
    addonk = 2.0
    if float(startv[:nvar] @ startv[:nvar]) > 0.001:
        startv[:nvar] = -startv[:nvar]
    let = False
    xparam = geo0.copy()
    georef = geo0.copy()
    half = 0.0
    if addonk > 1.0e-4:
        startv[:nvar] = startv[:nvar] * addonk
    letot = False
    half = math.copysign(max(0.000001, abs(half)), half)
    deltat = 1.0e-16
    deltat = min(1.0e-13, deltat * (n * 0.25) ** 4)
    quadr = 1.0
    etot = 0.0
    escf = 0.0
    const = 1.0
    am = np.repeat(mass, 3)
    velo0 = np.zeros(nvar)
    grold2 = np.zeros(nvar)
    grold = np.zeros(nvar)
    grad = np.zeros(nvar)
    m = re.search(r"IRC=([-+]?\d+)", kw)
    k = int(m.group(1))
    one = 1.0
    if k < 0:
        k, one = -k, -1.0
    kl = (k - 1) * nvar
    velo1 = np.zeros(nvar)
    summas = 0.0
    for ii in range(n):
        ams = mass[ii]
        summas = summas + ams
        for j in range(3):
            velo0[3 * ii + j] = startv[kl + 3 * ii + j] * one
            velo1[j] = velo1[j] + velo0[3 * ii + j] * ams
    velo1[:3] = -velo1[:3] / summas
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
    addk = False
    if summ > 1.0e-10:
        velo0 = velo0 * summ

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
    gerror = np.zeros(nvar)
    printer = _Printer(georef)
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
            velo1 = 1.0 / am * grad
            velo2 = np.zeros(nvar)
            velo3 = np.zeros(nvar)
            while True:
                startv = xparam - 1.0e8 * (
                    deltat * velo0 * one
                    + 0.5 * deltat**2 * velo1
                    + 0.16666 * (deltat**2 * 1.0e15) * deltat * velo2
                    + 0.0416666 * deltat**2 * (1.0e30 * deltat**2) * velo3
                )
                if stepxx < 1.0e-5 or iloop > 4:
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
            velo0 = np.zeros(nvar)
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
                v2 = 1.0 / am[i] * (grad[i] - grold[i]) / (1.0e15 * delold)
                xparam[i] = xparam[i] - 1.0e8 * (
                    deltat * velo0[i] * one
                    + 0.5 * deltat**2 * velo1[i]
                    + 0.16666 * (deltat**2 * 1.0e15) * deltat * v2
                )
                velo0[i] = velo0[i] + deltat * velo1[i] + 0.5 * deltat**2 * v2 * 1.0e15
                if let or gnorm > 3.0:
                    let = True
                    elost = elost + velo0[i] ** 2 * am[i] * (1 - const**2)
                    velo0[i] = velo0[i] * const * quadr
                ekin = ekin + velo0[i] ** 2 * am[i]
        one = 1.0
        if let or gnorm > 3.0:
            if not letot:
                etot = escf + elost1
                addonk = 0.0
                elost1 = 0.0
                elost = 0.0
                deltat = 5.0e-16
            letot = True
        ekin = 0.5 * ekin / 4.184e10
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
        deltat = (
            deltat
            * min(2.0, 2.0e-4 * accu / (abs(escf + elost1 - etold) + 1.0e-20)) ** 0.25
        )
        etold = escf + elost1
        done = False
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
        if done:
            break
        deltat = max(minstep, deltat)
        if iloop == 1:
            etot = escf + elost1  # PRTDRC's first call sets the caller's ETOT
        printer(deltat, xparam, escf)
        if len(printer.points) >= npoints:
            break
    pts = printer.points[:npoints]
    return {
        "heat_of_formation": c["heat"],
        "irc_potentials": [float(p[0]) for p in pts],
        "irc_movements": [float(p[1]) for p in pts],
    }
