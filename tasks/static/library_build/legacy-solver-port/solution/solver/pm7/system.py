"""Molecule description: elements, geometry, charge/spin bookkeeping, connectivity."""

import math
import re
from dataclasses import dataclass, field

import numpy as np

from .constants import ATOMIC_NUMBER, MASS, SYMBOLS
from .params import ELEMENTS, SUPPORTED
from .pm7_data_d import COVALENT_RADIUS_D

# covalent radii used by MOPAC's connectivity test (atom_radius_covalent)
COVALENT_RADIUS = {
    1: 0.37,
    6: 0.77,
    7: 0.75,
    8: 0.73,
    9: 0.71,
    15: 1.06,
    16: 1.02,
    17: 0.99,
    35: 1.14,
    **COVALENT_RADIUS_D,
}


@dataclass
class Job:
    keywords: str
    title: str
    elements: list
    coords: np.ndarray  # (n,3) Angstrom
    flags: np.ndarray  # (n,3) optimisation flags (1 = optimise)
    charge: int = 0
    uhf: bool = False
    msdel: int = None  # n_alpha - n_beta (None: default)
    one_scf: bool = False
    grad: bool = False
    precise: bool = False
    gnorm_limit: float = 1.0
    ts: bool = False
    force: bool = False
    nosym: bool = False
    eps: float = None  # dielectric constant of EPS= (COSMO), None: gas phase
    rsolv: float = None
    nspa: int = None
    disex: float = None
    ci: dict = None  # configuration-interaction / half-electron request (ci.parse_ci), None: plain SCF
    tvec: list = None  # translation vectors (Tv lines) of a polymer, layer or crystal; None: a molecule

    @property
    def z(self):
        return [ATOMIC_NUMBER[e.upper()] for e in self.elements]


def parse_keywords(line):
    kw = " " + line.upper() + " "
    words = kw.split()
    job = {}
    job["uhf"] = " UHF " in kw
    job["one_scf"] = " 1SCF " in kw
    job["grad"] = " GRAD " in kw
    job["precise"] = " PRECISE " in kw
    m = re.search(r" CHARGE=([+-]?\d+)", kw)
    job["charge"] = int(m.group(1)) if m else 0
    msdel = None
    for name, v in (
        ("SING", 0),
        ("DOUB", 1),
        ("TRIP", 2),
        ("QUAR", 3),
        ("QUIN", 4),
        ("SEXT", 5),
    ):
        if " " + name in kw:
            msdel = v
    job["msdel"] = msdel
    m = re.search(r" GNORM=([0-9.eE+-]+)", kw)
    job["gnorm"] = float(m.group(1)) if m else 1.0
    job["rhf"] = " RHF " in kw
    job["force"] = " FORCE " in kw
    job["ci"] = parse_ci_keywords(kw)
    job["nosym"] = " NOSYM" in kw
    for key, name in (
        ("eps", "EPS"),
        ("rsolv", "RSOLV"),
        ("nspa", "NSPA"),
        ("disex", "DISEX"),
    ):
        m = re.search(r" " + name + r"=([-+0-9.eEdD]+)", kw)
        job[key] = float(m.group(1).replace("D", "E")) if m else None
    return job


def parse_ci_keywords(kw):
    """Keywords that switch on the RHF half-electron / configuration-interaction path (moldat, meci), or None.

    kw is the upper-cased keyword line with a blank on both sides."""
    has_ci = " C.I." in kw
    m_open = re.search(r"OPEN\((\d+),(\d+)\)", kw)
    exci = " EXCI" in kw
    birad = " BIRAD" in kw
    if not (has_ci or m_open or exci or birad or " RHF " in kw):
        return None
    spec = {
        "ci": has_ci,
        "exci": exci,
        "birad": birad,
        "open": (int(m_open.group(1)), int(m_open.group(2))) if m_open else None,
        "nmos": None,
        "ndoubl": None,
        "root": 2 if exci else 1,
        "geook": " GEO-OK" in kw,
        "rhf": True,
    }
    m = re.search(r"C\.I\.=\((\d+),(\d+)\)", kw)
    if m:
        spec["nmos"], spec["ndoubl"] = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r"C\.I\.=(\d+)", kw)
        if m:
            spec["nmos"] = int(m.group(1))
    m = re.search(r" ROOT=(\d+)", kw)
    if m:
        spec["root"] = int(m.group(1))
    spec["smult"] = -1
    if " SING" in kw or exci or birad:
        spec["smult"] = 1
    for name, v in (("DOUB", 2), ("TRIP", 3), ("QUAR", 4), ("QUIN", 5), ("SEXT", 6)):
        if " " + name in kw:
            spec["smult"] = v
    # CIS / CISD / CISDT (meci.F90): keep only the determinants within 2, 4 or 6 changed spin-orbital occupations
    # of the first one; moldat.F90 also sets MSDEL = 0 for any keyword starting with CIS
    spec["limci"] = 0
    for name, v in (("CIS", 2), ("CISD", 4), ("CISDT", 6)):
        if " " + name + " " in kw:
            spec["limci"] = v
    spec["ms0"] = " CIS" in kw
    return spec


def mopac_number(tok):
    """MOPAC's READA/DIGIT text -> double conversion (geometry fields).

    The integer part is accumulated as c1 = c1*10 + d and the fraction as c2 = c2 + d*deciml with
    deciml = deciml/10 at every digit, compiled with fused multiply-add: the result differs from
    the correctly rounded value in the last bits for about a third of all inputs.  The COSMO cavity
    is a discrete construction whose tie decisions see those bits, so jobs with EPS= use it."""
    try:
        fma = math.fma
    except AttributeError:
        from fractions import Fraction

        def fma(a, b, c):
            return float(Fraction(a) * Fraction(b) + Fraction(c))

    def digit(txt):
        c1 = 0.0
        c2 = 0.0
        neg = False
        i = 0
        while i < len(txt):
            ch = txt[i]
            if "0" <= ch <= "9":
                c1 = c1 * 10.0 + (ord(ch) - 48)
            elif ch in "-+ ":
                if ch == "-":
                    neg = True
            elif ch == ".":
                break
            else:
                break
            i += 1
        deciml = 1.0
        for ch in txt[i + 1 :]:
            if "0" <= ch <= "9":
                deciml = deciml / 10.0
                c2 = fma(float(ord(ch) - 48), deciml, c2)
            else:
                break
        r = c1 + c2
        return -r if neg else r

    for k, ch in enumerate(tok):
        if ch in "eEdD" and k > 0:
            return digit(tok[:k]) * 10.0 ** digit(tok[k + 1 :])
    return digit(tok)


def fortran_float(tok):
    """A number as the original reads it (READA): a D or d exponent is an exponent like E."""
    return float(tok.replace("D", "E").replace("d", "e"))


def read_mop(path):
    with open(path) as f:
        lines = f.read().splitlines()
    kwline = lines[0]
    num = mopac_number if parse_keywords(kwline)["eps"] is not None else fortran_float
    title = lines[1] if len(lines) > 1 else ""
    atoms = []
    flags = []
    elems = []
    tvec = []
    for ln in lines[3:]:
        if not ln.strip():
            continue
        t = ln.split()
        if re.sub(r"[^A-Za-z]", "", t[0]).upper() == "TV":
            # translation vector of a periodic system (its flags are not used: the cell is not optimized)
            tvec.append(
                [
                    num(t[1]),
                    num(t[3] if len(t) >= 7 else t[2]),
                    num(t[5] if len(t) >= 7 else t[3]),
                ]
            )
            continue
        elems.append(re.sub(r"[^A-Za-z]", "", t[0]))
        if len(t) >= 7:
            vals = [num(t[1]), num(t[3]), num(t[5])]
            fl = [int(float(t[2])), int(float(t[4])), int(float(t[6]))]
        else:
            vals = [num(t[1]), num(t[2]), num(t[3])]
            fl = [1, 1, 1]
        atoms.append(vals)
        flags.append(fl)
    k = parse_keywords(kwline)
    job = Job(
        keywords=kwline.strip(),
        title=title,
        elements=[e[0].upper() + e[1:].lower() for e in elems],
        coords=np.array(atoms, float),
        flags=np.array(flags, int),
        charge=k["charge"],
        uhf=k["uhf"],
        msdel=k["msdel"],
        one_scf=k["one_scf"],
        grad=k["grad"],
        precise=k["precise"],
        gnorm_limit=k["gnorm"],
        force=k["force"],
        nosym=k["nosym"],
        eps=k["eps"],
        rsolv=k["rsolv"],
        nspa=None if k["nspa"] is None else int(round(k["nspa"])),
        disex=k["disex"],
        ci=k["ci"],
        tvec=tvec or None,
    )
    for z in job.z:
        if z not in SUPPORTED:
            raise ValueError("unsupported element %d" % z)
    return job


class Electrons:
    """Electron counting (moldat): nelecs, nclose, nalpha, nbeta, pdiag.

    With ``ci`` (the dict of ``parse_ci_keywords``) the system is a restricted (RHF) one with half-filled levels:
    ``OPEN(m,n)``, a radical with an odd number of electrons, ``EXCI`` / ``BIRAD`` or a configuration interaction.
    Then ``nclose`` doubly occupied levels are followed by ``nopen - nclose`` levels that hold ``fract`` electrons
    each (MOPAC's variable names: ``nopen`` counts the closed levels too)."""

    def __init__(self, z, charge, uhf, msdel, ci=None):
        self.z = list(z)
        self.charge = charge
        self.natorb = [ELEMENTS[zz].natorb for zz in z]
        self.norbs = sum(self.natorb)
        elecs = -charge + sum(ELEMENTS[zz].tore for zz in z)
        self.nelecs = int(round(max(elecs, 0.0)))
        odd = self.nelecs % 2 != 0
        self.ci = ci
        self.halfe = False
        if ci is not None:
            uhf = False
        elif not uhf and (odd or (msdel not in (None, 0))):
            # MOPAC would use RHF + half-electron/C.I. for an open shell without UHF; not ported, an unrestricted
            # determinant is used instead (the open-shell jobs of the brief carry UHF or a C.I. keyword)
            uhf = True
        self.uhf = uhf
        if msdel is None:
            msdel = 0 if (not odd or ci is not None) else 1
        self.msdel = msdel
        if uhf:
            self.nbeta = (self.nelecs - msdel) // 2
            self.nalpha = self.nelecs - self.nbeta
            self.nclose = 0
            self.nopen = 0
        elif ci is not None:
            # moldat, RHF branch
            ielec = nmo = 0
            if ci["exci"] or ci["birad"]:
                ielec, nmo = 2, 2
            elif odd:
                ielec, nmo = 1, 1
            if ci["open"] is not None:
                ielec, nmo = ci["open"]
            self.nclose = self.nelecs // 2
            self.nopen = self.nelecs - self.nclose * 2
            fract = 0.0
            if ielec != 0:
                if (self.nelecs % 2 == 0) != (ielec % 2 == 0):
                    raise ValueError("IMPOSSIBLE NUMBER OF OPEN SHELL ELECTRONS")
                self.nclose -= ielec // 2
                self.nopen = nmo
                if self.nclose + self.nopen > self.norbs or nmo == 0 or self.nclose < 0:
                    raise ValueError("IMPOSSIBLE OPEN SHELL SPECIFICATION")
                fract = ielec / nmo
            self.nopen += self.nclose
            self.nalpha = 0
            self.nbeta = 0
            self.fract = fract
            # the iterator's own test (iter.F90): half-filled levels with an occupancy strictly between 0 and 2
            self.halfe = (
                self.nopen != self.nclose
                and abs(fract - 2.0) > 1e-20
                and abs(fract) > 1e-20
            )
        else:
            self.nclose = self.nelecs // 2
            self.nopen = self.nclose  # nopen = nopen + nclose of moldat (closed shell)
            self.nalpha = 0
            self.nbeta = 0
        if ci is None or uhf:
            self.fract = 0.0
        # a C.I. keyword, or half-filled levels, make the original call MECI after the SCF; otherwise it is a plain
        # closed-shell job (RHF alone)
        self.has_ci = bool(ci is not None and ci["ci"])
        if ci is not None and not (self.has_ci or self.halfe):
            self.ci = None
        yy = charge / (self.norbs + 1e-10)
        pdiag = np.zeros(self.norbs)
        off = 0
        for zz, n in zip(z, self.natorb):
            el = ELEMENTS[zz]
            if n == 1:
                pdiag[off] = el.tore - yy
            elif n == 4:
                pdiag[off : off + 4] = el.tore * 0.25 - yy
            elif el.main_group:
                # main-group element: the d shell is formally empty
                pdiag[off : off + 4] = el.tore * 0.25 - yy
                pdiag[off + 4 : off + 9] = -yy
            else:
                # transition metal (moldat): 2 electrons in s, then the d shell, the rest in p
                tot = el.tore - 9 * yy
                pdiag[off] = max(0.0, min(tot, 2.0))
                tot -= 2.0
                if tot > 0.0:
                    for k in range(5):
                        pdiag[off + 4 + k] = max(0.0, min(tot * 0.2, 2.0))
                    tot -= 10.0
                    if tot > 0.0:
                        pdiag[off + 1 : off + 4] = tot / 3.0
            off += n
        self.pdiag = pdiag
        self.offsets = np.concatenate([[0], np.cumsum(self.natorb)])


def connectivity(z, coords):
    """Bond list (set_up_dentate): returns (nbonds, ibonds) with 0-based neighbour lists."""
    n = len(z)
    nb = [0] * n
    ib = [[] for _ in range(n)]
    for i in range(n):
        for j in range(i):
            d2 = float(np.sum((coords[i] - coords[j]) ** 2))
            il, iu = min(z[i], z[j]), max(z[i], z[j])
            safety = 1.1
            if il == 1:
                if iu == 6:
                    safety = 1.25
            elif il == 5:
                if iu == 7:
                    safety = 1.0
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
    # hydrogen attached to hydrogen: keep only non-H neighbours (as in set_up_dentate)
    for i in range(n):
        if z[i] != 1 or nb[i] < 2:
            continue
        ib[i] = [j for j in ib[i] if z[j] != 1]
        nb[i] = len(ib[i])
    return nb, ib
