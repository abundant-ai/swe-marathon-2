"""Verifier for legacy-solver-port (MOPAC PM7).

usage: verify_core.py --step N --solver DIR --refs DIR [--out reward.json] [--reward-mode pooled|mean|area]

REFS layout (private: values of MOPAC 23.2.5, never shipped to the solver):
  REFS/step1/{visible,hidden}/<case>/<case>.{mop,json}      sp and opt references (kind = sp | opt)
  REFS/step2/...                                            FORCE references (kind = force)
  REFS/step3/...                                            protein references (kind = scale)
  REFS/step4/...                                            format references (kind = fmt)
  REFS/step5/, step6/                                       COSMO references (kind = cosmo | cosmoscale | cosmograd)
  REFS/step7/...                                            elements with d orbitals (kind = dsp | dopt)
  REFS/step8/...                                            configuration interaction and excited states (kind = ci)
  REFS/step9/...                                            protein optimization with a fixed number of cycles (kind = popt)
  REFS/step10/...                                           periodic systems with translation vectors (kind = pbc)
The deployed entry point uses the ordered release manifest. For local diagnostics --step N
runs a contiguous prefix and --areas I,J runs only the listed workflows. In area mode, a
workflow counts only if every hidden case and every example passes. The diagnostics preserve
the per-area mean and the pooled fraction over hidden cases.
A case passes when every quantity is within tolerance. Any harness error exits non-zero and writes no reward.
The solver directory is copied alone into a clean temp dir; jobs run with a minimal environment.
"""

import argparse
import errno
import glob
import importlib.util
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import numpy as np

SP = {
    "heat_of_formation": 1e-4,
    "gradients": 1e-3,
    "atom_charges": 1e-5,
    "ionization_potential": 1e-4,
    "dipole": 1e-4,
}
OPT = {
    "heat_of_formation": 5e-3,
    "geometry": 3e-3,
    "atom_charges": 1e-3,
    "ionization_potential": 1e-3,
    "dipole": 1e-3,
}
FORCE = {"heat_of_formation": 1e-4, "zero_point_energy": 1e-3, "frequencies": 0.2}
# FORCE with THERMO: per-mode transition dipoles and reduced masses (in the order of the frequencies) and the
# thermochemistry table (the temperatures exactly)
THERMO = {
    "vibrational_dipoles": 1e-3,
    "reduced_masses": 1e-3,
    "thermo_temperatures": 0.0,
    "enthalpy": 0.5,
    "heat_capacity": 2e-3,
    "entropy": 2e-3,
    "thermo_heat_of_formation": 1e-3,
}
# STATIC (finite-field polarizabilities): the ascending eigenvalues (a.u.) of the energy-expansion and the
# dipole-expansion tensors; the original's own values move by up to about 0.01 and 0.025 a.u. between runs of the
# same input and between rotated copies, the two tensors differ from each other by 0.01 to 0.1 a.u.
STATIC = {
    "heat_of_formation": 1e-3,
    "polarizability_energy": 0.02,
    "polarizability_dipole": 0.05,
}
# BONDS and MULLIK (on jobs of the input-format area): the bond-order matrix (lower triangle, valencies on the
# diagonal) and the Mulliken charges
BONDS = {"bond_orders": 1e-4, "mulliken_charges": 1e-4}
# ESP (on single points in solution): the charges fitted to the electrostatic potential; the original writes them to
# five decimals
ESP = {"esp_charges": 1e-3}
# IRC (from a saddle point): the first 100 points of the path as the original reports them, potential energy
# (kcal/mol) and distance moved from the saddle (Angstrom); the original reproduces them to about 1e-9 between runs,
# threads and rotated copies
IRC = {"heat_of_formation": 1e-3, "irc_potentials": 1e-3, "irc_movements": 1e-4}
IRC_POINTS = 100
# DRC (from rest): the first 80 points of the trajectory (one per 0.1 fs), potential and kinetic energy (kcal/mol) and
# distance moved from the start (Angstrom); with PRECISE the original reproduces them to about 0.01 of these limits
DRC = {
    "heat_of_formation": 1e-3,
    "drc_potentials": 1e-3,
    "drc_kinetic": 1e-3,
    "drc_movements": 1e-4,
}
DRC_POINTS = 80
COSMO = {
    "heat_of_formation": 0.05,
    "atom_charges": 2e-3,
    "ionization_potential": 2e-3,
    "dipole": 2e-3,
    "area": 1e-2,
    "volume": 5e-2,
}
COSMOGRAD = {**COSMO, "gradients": 5e-3}
# COSMO single points of proteins (the original's MOZYME solvent model): limits of the protein section for the SCF
# quantities, those of the molecular COSMO jobs for the surface.
COSMOSCALE = {
    "heat_of_formation": 0.5,
    "atom_charges": 0.02,
    "area": 1e-2,
    "volume": 5e-2,
}
COSMOOPT = {**COSMO, "geometry": OPT["geometry"]}
TS = {
    "heat_of_formation": OPT["heat_of_formation"],
    "geometry": OPT["geometry"],
    # MOPAC reoptimization of the saddle moved a mode by up to 2.76 cm^-1.
    "frequencies": 3.0,
}
PBCOPT = {
    "heat_of_formation": OPT["heat_of_formation"],
    "geometry": OPT["geometry"],
    "optimized_translation_vectors": OPT["geometry"],
}
CIOPT = {
    "heat_of_formation": OPT["heat_of_formation"],
    "geometry": OPT["geometry"],
    "state_energy": 1e-3,
    "excitation_energy": 1e-3,
    "state_multiplicity": 0,
}
PATH_LIMITS = {
    "coordinate": 1e-5,
    "heat_of_formation": OPT["heat_of_formation"],
    "geometry": OPT["geometry"],
}
FIELD_NAMES = {"geometry": "optimized_geometry", "internal": "internal_coordinates"}
SCALE = {"heat_of_formation": 1.0, "atom_charges": 0.02}
# Elements with d orbitals (area 7).  Looser than SP for the quantities that depend on where the original program's SCF
# stops: its own single points move by up to 5e-4 in heat, 2.5e-4 in charges and IP and 5e-4 in dipole when the input is
# only rotated.
# Gradients are compared with the 5e-3 of the COSMO areas; they are the value of the original's finite-difference
# scheme in the input frame.
DSP = {
    "heat_of_formation": 1e-3,
    "gradients": 5e-3,
    "atom_charges": 5e-4,
    "ionization_potential": 5e-4,
    "dipole": 1e-3,
}
DOPT = dict(OPT)
# Configuration interaction and excited states (area 8): single points with C.I.=, OPEN(m,n), EXCI or BIRAD. The original's
# own value moves by up to a few 1e-4 when the input is only rotated (its SCF stops at a loose criterion for a closed-shell C.I.).
# The multiplicities and the number of configurations are integers and must be equal.
CI = {
    "heat_of_formation": 2e-3,
    "atom_charges": 5e-4,
    "ionization_potential": 5e-4,
    "dipole": 2e-3,
    "state_energy": 5e-4,
    "excitation_energy": 5e-4,
    "state_energies": 5e-4,
    "state_multiplicities": 0,
    "n_configurations": 0,
}
# Protein geometry optimization with a fixed number of cycles (area 9): the original's own result moves by up to 0.23 kcal/mol
# in the heat and 1.2e-3 A in an interatomic distance when the input is only rotated and translated (its SCF stops early far
# from a minimum and the optimizer amplifies the stop error through the first quasi-Newton step); the limits are 0.5 kcal/mol
# and 3e-3 A (all interatomic distances are compared, so the frame does not matter).
POPT = {"heat_of_formation": 0.5, "geometry": 3e-3}
# Periodic systems (area 10): single points of polymers, layers and crystals given with translation vectors. The original's
# own values move by up to 4.3e-4 kcal/mol in the heat, 2.4e-4 in a charge and 1e-4 eV in the IP when the input is only
# rotated and translated (SCF stop); its atom gradients move by less than 1e-4 under translation, another choice of the
# atoms of the cell and one thread.
PBC = {
    "heat_of_formation": 1e-3,
    "gradients": 5e-3,
    "atom_charges": 5e-4,
    "ionization_potential": 5e-4,
}
# The solver is the candidate's code: when the verifier runs as root it is executed as this unprivileged user, so it
# cannot read the references (/tests/private, mode 0700, root) or write the reward file.
SOLVER_UID = 10001
INPUT_SUFFIXES = (".mop", ".pdb")
# A published limit is inclusive and exact: a value read from out.json and the reference are compared as the decimal
# numbers they are written as (no binary rounding and no slack), so a value just past a limit fails.
MAX_OUT_BYTES = 50_000_000
HARNESS_ERRNOS = {errno.EIO, errno.ENOMEM, errno.ENFILE, errno.EMFILE}
TIMEOUT = {
    "sp": 900,
    "opt": 900,
    "force": 900,
    "scale": 1800,
    "fmt": 900,
    "cosmo": 900,
    "cosmograd": 900,
    "cosmoscale": 1800,
    "cosmoopt": 900,
    "path": 900,
    "recovery": 900,
    "ts": 900,
    "pbcopt": 900,
    "ciopt": 900,
    "static": 900,
    "irc": 900,
    "drc": 900,
    "dsp": 900,
    "dopt": 900,
    "ci": 900,
    "popt": 1800,
    "pbc": 900,
}


def as_exact(x):
    """The exact rational value of a number as written (Decimal from out.json and the references, int, or a float
    in direct calls, which counts as its shortest repr). Rational arithmetic has no precision context to round in."""
    if isinstance(x, float):
        x = Decimal(repr(x))
    return Fraction(x)


def within(a, b, limit):
    """Every |a_i - b_i| <= limit, in exact rational arithmetic on the numbers as written (lists of equal length)."""
    a = a if isinstance(a, list) else [a]
    b = b if isinstance(b, list) else [b]
    if len(a) != len(b):
        return False
    lim = Fraction(Decimal(str(limit)))
    return all(abs(as_exact(x) - as_exact(y)) <= lim for x, y in zip(a, b))


def dist(x):
    """Interatomic distances in binary64, each as sqrt((dx*dx + dy*dy) + dz*dz) with dx = x_i - x_j (in this order)."""
    x = np.array(x, float).reshape(-1, 3)
    d = x[:, None] - x[None]
    return np.sqrt(
        (d[..., 0] * d[..., 0] + d[..., 1] * d[..., 1]) + d[..., 2] * d[..., 2]
    )


def shortest_decimal(x):
    """The shortest decimal number with the double value x, as an exact fraction."""
    return Fraction(Decimal(repr(float(x))))


def geometry_ok(got, ref, limit):
    """Every interatomic distance within `limit` of the reference's. Distances are computed in binary64 from the written
    coordinates; each computed distance is then taken as the shortest decimal number with its double value, and the
    difference of two such numbers is compared with the limit exactly. A list of another length fails before any
    distance is computed."""
    if len(got) != len(ref) or len(got) % 3:
        return False
    with np.errstate(all="ignore"):
        dg, dr = dist(got), dist(ref)
        diff = np.abs(dg - dr)
    if not np.all(np.isfinite(diff)):
        return False
    # binary64 subtraction is within a few units in the last place of the exact difference of the two decimals
    # (distances below 1e4 A): only pairs near the limit need the exact comparison
    if float(diff.max()) <= limit - 1e-9:
        return True
    if float(diff.max()) > limit + 1e-9:
        return False
    lim = Fraction(Decimal(str(limit)))
    i, j = np.nonzero(diff > limit - 1e-9)
    return all(
        abs(shortest_decimal(dg[a, b]) - shortest_decimal(dr[a, b])) <= lim
        for a, b in zip(i, j)
    )


def dummy_rows(mop):
    """Rows of a Z-matrix that involve a dummy atom (the atom itself or one of its three reference atoms).
    Their final values are not determined by the energy (flat directions), so they depend on the optimizer path
    and are not checked."""
    try:
        lines = Path(mop).read_text().splitlines()[3:]
        rows = [ln.split() for ln in lines if ln.strip()]
        dum = {i + 1 for i, t in enumerate(rows) if t[0].upper() in ("XX", "X")}
        return {
            i
            for i, t in enumerate(rows)
            if (i + 1) in dum or any(int(v) in dum for v in t[7:10])
        }
    except Exception:  # noqa: BLE001
        return set()


def ic_ok(got, ref, skip=()):
    """Row by row, in exact rational arithmetic: distance 5e-3, angle 0.2, dihedral 0.5 (the shorter way round)."""
    if len(got) != len(ref):
        return False
    lim = (Fraction(5, 1000), Fraction(2, 10), Fraction(5, 10))
    for i, (g, r) in enumerate(zip(got, ref)):
        if i in skip:
            continue
        if len(g) != 3 or len(r) != 3:
            return False
        g, r = [as_exact(x) for x in g], [as_exact(x) for x in r]
        dd = abs(g[2] - r[2]) % 360
        if (
            abs(g[0] - r[0]) > lim[0]
            or abs(g[1] - r[1]) > lim[1]
            or min(dd, 360 - dd) > lim[2]
        ):
            return False
    return True


def tolerances(ref: Mapping[str, object]) -> dict[str, float]:
    """Select required quantities exclusively from the trusted job reference.

    Args:
        ref: MOPAC result with a job kind and any mode-specific metadata.

    Returns:
        Limits for the required quantities. Structured results and literal
        status strings have separate comparison logic keyed by field name.

    Raises:
        ValueError: A reference contains an unsupported job or SCF status.
    """
    k = ref["kind"]
    if k == "sp":
        return SP
    if k == "opt":
        return OPT
    if k == "force":
        return {**FORCE, **THERMO} if "enthalpy" in ref else FORCE
    if k == "scale":
        return SCALE
    if k == "dsp":
        return DSP
    if k == "dopt":
        return DOPT
    if k == "ci":
        return CI
    if k == "popt":
        return POPT
    if k == "pbc":
        return PBC
    if k == "cosmo":
        return {**COSMO, **ESP} if "esp_charges" in ref else COSMO
    if k == "cosmograd":
        return COSMOGRAD
    if k == "cosmoscale":
        return COSMOSCALE
    if k == "cosmoopt":
        return COSMOOPT
    if k == "ts":
        return TS
    if k == "pbcopt":
        return PBCOPT
    if k == "ciopt":
        return CIOPT
    if k == "static":
        return STATIC
    if k == "irc":
        return IRC
    if k == "drc":
        return DRC
    if k == "path":
        return {"path_points": 0.0}
    if k == "recovery":
        if ref["convergence_status"] == "unconverged":
            return {"convergence_status": 0.0}
        if ref["convergence_status"] != "converged" or ref["limits"] not in (
            "sp",
            "dsp",
        ):
            raise ValueError("Invalid recovery result")
        return {"convergence_status": 0.0, **(DSP if ref["limits"] == "dsp" else SP)}
    if k == "fmt":
        t = dict(OPT if "optimized_geometry" in ref else SP)
        t.pop("gradients", None)
        if (
            "internal_coordinates" in ref
        ):  # Z-matrix jobs; a PDB job has no internal-coordinate result
            t["internal"] = 0
        if "bond_orders" in ref:
            t.update(BONDS)
        return t
    raise ValueError(k)


# file signatures that are not copied: ELF executables and shared libraries, static libraries, Python bytecode of this
# interpreter (importlib.util.MAGIC_NUMBER) and zip archives (zipimport, wheels, eggs)
SKIPPED_HEADERS = (b"\x7fELF", b"!<arch>", importlib.util.MAGIC_NUMBER, b"PK\x03\x04")

# The port is Python (NumPy and SciPy): run.py is started by this launcher, which first installs an audit hook (it stays
# for the life of the process and its forked children) that refuses to start other programs and refuses native calls
# through ctypes. NumPy and SciPy only open the interpreter itself with ctypes (dlopen of None) and keep working; fork
# (multiprocessing) and threads are allowed.
LAUNCHER = r"""
import os, runpy, sys
_BLOCK = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "pty.spawn", "ctypes.dlsym",
          "ctypes.call_function", "ctypes.cdata", "ctypes.addressof", "ctypes.string_at", "ctypes.wstring_at"}
def _hook(event, args):
    if event in _BLOCK or (event == "ctypes.dlopen" and args[0] is not None):
        raise RuntimeError("not allowed in the solver: " + event)
sys.addaudithook(_hook)
script = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(os.path.abspath(script))
runpy.run_path(script, run_name="__main__")
"""


def copy_artifact(src, dst):
    """Copy the candidate's solver folder as plain files and folders. Links, devices and other special entries are not
    copied (a link could point at a file the candidate must not read, and the copy is made with the verifier's privileges).
    The walk keeps its own list of folders (no recursion), so any depth of regular folders is copied."""
    todo = [(src, dst)]
    while todo:
        s, d = todo.pop()
        os.makedirs(d, exist_ok=True)
        # folders readable and searchable by the solver's uid, never writable by it (no state carried between cases)
        os.chmod(d, 0o755)
        for entry in os.scandir(s):
            target = os.path.join(d, entry.name)
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                todo.append((entry.path, target))
            elif entry.is_file(follow_symlinks=False):
                if entry.name.endswith((".pyc", ".pyo")):
                    continue  # compiled Python is not used: the port is delivered as Python source
                with open(entry.path, "rb") as fh:
                    if fh.read(7).startswith(SKIPPED_HEADERS):
                        continue  # prebuilt executables, libraries, bytecode and zip archives are not used: the port is Python source
                shutil.copyfile(entry.path, target, follow_symlinks=False)
                # only the execute bit is carried over: no set-user-ID, set-group-ID or sticky bits from the candidate
                executable = entry.stat(follow_symlinks=False).st_mode & 0o111
                os.chmod(target, 0o755 if executable else 0o644)


def remove_tree(path):
    """Remove a folder and everything below it, links not followed, at any depth (rm walks the tree without a recursion limit)."""
    subprocess.run(
        ["rm", "-rf", "--", path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


# Folders every user may write in the verifier image (python:3.11-slim; /var/lock is a link to /run/lock): what the
# candidate's uid leaves there is removed after each job.
SHARED_DIRS = ("/tmp", "/var/tmp", "/dev/shm", "/run/lock")


def purge_solver_files(root):
    """Remove what the candidate's solver left in a shared folder, so that a case cannot use files made by an earlier case."""
    for entry in os.scandir(root):
        try:
            if entry.stat(follow_symlinks=False).st_uid == SOLVER_UID:
                if entry.is_dir(follow_symlinks=False):
                    remove_tree(entry.path)
                else:
                    os.unlink(entry.path)
        except OSError:
            continue


def solver_processes():
    """Process ids of the candidate's uid (real, effective, saved or file-system uid), zombies excluded."""
    found = []
    for entry in os.scandir("/proc") if os.path.isdir("/proc") else ():
        if not entry.name.isdigit():
            continue
        try:
            with open(f"/proc/{entry.name}/status") as fh:
                st = dict(ln.split(":", 1) for ln in fh if ":" in ln)
            if SOLVER_UID in {int(u) for u in st["Uid"].split()} and not st[
                "State"
            ].strip().startswith("Z"):
                found.append(int(entry.name))
        except (OSError, KeyError, ValueError):
            continue
    return found


def kill_solver_processes(wait=60.0):
    """Kill whatever the candidate's solver left running and wait until none of its processes is left, so that
    nothing outlives a case. A process that survives the wait is a harness error (the next case must start clean)."""
    deadline = time.time() + wait
    while True:
        left = solver_processes()
        if not left:
            return
        if time.time() > deadline:
            print(f"processes of the solver uid survive: {left}", file=sys.stderr)
            sys.exit(3)
        for pid in left:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        time.sleep(0.05)


# Every number written must have at most MAX_DIGITS significant digits (the digits of the number as written, leading zeros
# not counted) and, unless it is zero, a normalized exponent (that of scientific notation with one nonzero digit before the
# point: 360e400 is 3.6e402) within +-MAX_EXPONENT: every binary64 value qualifies, and the exact rational comparison of
# such a number with a reference stays small (a short token such as 1e-1000000000000 would otherwise need a denominator
# of a trillion digits).
MAX_DIGITS = 40
MAX_EXPONENT = 400
_FLOAT_TOKEN = re.compile(r"-?(\d+)(?:\.(\d+))?(?:[eE]([-+]?\d+))?")


class OutOfRange(ValueError):
    """A number token outside the written range: the job fails (it is not a harness error)."""


def parse_number_token(tok):
    """json parse_float hook: an exact Decimal, built only after the token is known to be small. A zero is zero whatever
    its exponent; a nonzero token whose exponent is too large to be in range is rejected before Decimal sees it."""
    m = _FLOAT_TOKEN.fullmatch(tok)
    if not m:
        raise OutOfRange(tok)
    digits = (m.group(1) + (m.group(2) or "")).lstrip("0")
    if not digits:
        return Decimal("-0" if tok.startswith("-") else "0")
    if m.group(3) and len(m.group(3).lstrip("+-").lstrip("0")) > 12:
        raise OutOfRange(
            "exponent"
        )  # beyond 1e12: no coefficient of an out.json of 50 MB brings it back in range
    d = Decimal(tok)
    if not is_number(d):
        raise OutOfRange(tok[:60])
    return d


def unique_object(pairs):
    """json object_pairs_hook: a member name written twice makes the output invalid (the job fails)."""
    out = {}
    for k, v in pairs:
        if k in out:
            raise OutOfRange("duplicate member " + k[:60])
        out[k] = v
    return out


def parse_int_token(tok):
    """json parse_int hook: the same digit bound for a number written without point or exponent."""
    if len(tok.lstrip("-").lstrip("0")) > MAX_DIGITS:
        raise OutOfRange(tok[:60])
    return int(tok)


# Arrays and objects in out.json nest at most MAX_DEPTH levels (the contracted fields need 3); deeper nesting fails the
# job before the document is decoded, so the outcome does not depend on the decoder's recursion limit.
MAX_DEPTH = 32
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*+"', re.DOTALL)
_JSON_BRACKET = re.compile(r"[\[\]{}]")


def check_depth(text):
    """Fail when arrays and objects nest deeper than MAX_DEPTH, counting brackets outside strings. One left-to-right
    pass: each string is matched once from its opening quote, and a string that is never closed fails the job (the text
    is not JSON), so the check takes time linear in the length of the file."""
    outside = []
    pos = 0
    while (quote := text.find('"', pos)) >= 0:
        string = _JSON_STRING.match(text, quote)
        if string is None:
            raise ValueError("out.json has an unterminated string")
        outside.append(text[pos:quote])
        pos = string.end()
    outside.append(text[pos:])
    depth = 0
    for m in _JSON_BRACKET.finditer("".join(outside)):
        depth += 1 if m.group() in "[{" else -1
        if depth > MAX_DEPTH:
            raise OutOfRange("nesting")


def is_number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        return False
    if isinstance(v, int):
        return v == 0 or len(str(abs(v)).lstrip("0")) <= MAX_DIGITS
    d = v if isinstance(v, Decimal) else Decimal(repr(v))
    if not d.is_finite():
        return False
    if d.is_zero():
        return True
    return len(d.as_tuple().digits) <= MAX_DIGITS and abs(d.adjusted()) <= MAX_EXPONENT


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def check_schema(got: Mapping[str, object], fields: set[str]) -> None:
    """Check types on the requested fields before numerical comparisons.

    Args:
        got: Parsed solver output, or one point of an ordered scan.
        fields: Required quantities for that result. Extra fields are ignored.

    Raises:
        ValueError: A present field has the wrong type or nesting.
    """
    if "convergence_status" in fields and got.get("convergence_status") not in (
        "converged",
        "unconverged",
    ):
        raise ValueError("convergence_status")
    if "path_points" in fields:
        points = got.get("path_points")
        required = {"coordinate", "heat_of_formation", "optimized_geometry"}
        if not isinstance(points, list) or not points:
            raise ValueError("path_points")
        for point in points:
            if not isinstance(point, dict) or not required <= point.keys():
                raise ValueError("path point")
            check_schema(point, required)
    scalars = (
        "coordinate",
        "heat_of_formation",
        "ionization_potential",
        "zero_point_energy",
        "area",
        "volume",
        "state_energy",
        "excitation_energy",
        "dipole",
    )
    flat = (
        "gradients",
        "atom_charges",
        "optimized_geometry",
        "optimized_translation_vectors",
        "frequencies",
        "state_energies",
        "state_multiplicities",
        *THERMO,
        "polarizability_energy",
        "polarizability_dipole",
        *BONDS,
        "irc_potentials",
        "irc_movements",
        "drc_potentials",
        "drc_kinetic",
        "drc_movements",
        "esp_charges",
    )
    for k in scalars:
        if k in fields and k in got and not is_number(got[k]):
            raise ValueError(k)
    # integer-valued fields are written as JSON integers (no decimal point or exponent): a float token is rounded to the
    # nearest binary64 before any comparison, so "36.000000000000001" would read as 36
    if (
        "n_configurations" in fields
        and "n_configurations" in got
        and not is_int(got["n_configurations"])
    ):
        raise ValueError("n_configurations")
    if "state_multiplicity" in fields and not is_int(got.get("state_multiplicity")):
        raise ValueError("state_multiplicity")
    if "state_multiplicities" in fields and "state_multiplicities" in got:
        v = got["state_multiplicities"]
        if not isinstance(v, list) or not all(is_int(x) for x in v):
            raise ValueError("state_multiplicities")
    for k in flat:
        if k in fields and k in got:
            v = got[k]
            if not isinstance(v, list) or not all(is_number(x) for x in v):
                raise ValueError(k)
    if "internal_coordinates" in fields and "internal_coordinates" in got:
        rows = got["internal_coordinates"]
        if not isinstance(rows, list) or not all(
            isinstance(r, list) and len(r) == 3 and all(is_number(x) for x in r)
            for r in rows
        ):
            raise ValueError("internal_coordinates")


def reject_constant(token):
    raise ValueError(f"{token} is not a JSON number")


def read_output(path, fields=()):
    """Read the solver's out.json: a regular file (not a link), of bounded size, with the contracted types."""
    st = os.lstat(path)
    if not os.path.isfile(path) or os.path.islink(path) or st.st_size > MAX_OUT_BYTES:
        raise ValueError("out.json is not a regular file")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as fh:
        text = fh.read()
    check_depth(text)
    got = json.loads(
        text,
        parse_constant=reject_constant,
        parse_float=parse_number_token,
        parse_int=parse_int_token,
        object_pairs_hook=unique_object,
    )
    if not isinstance(got, dict):
        raise TypeError("out.json is not an object")
    check_schema(got, set(fields))
    return got


D_ELEMENTS = frozenset(
    ["AL", "SI", "AS", "I", "TI", "FE", "CO", "NI", "CU", "ZR", "MO", "PD", "AG"]
)
SPIN = {"SINGLET": 1, "DOUBLET": 2, "TRIPLET": 3, "QUARTET": 4}


def validate_scan(
    path: Path, rows: list[list[str]], header: str, coordinates: list[Decimal]
) -> None:
    """Match all ordered path coordinates to the driving variable and STEP.

    Args:
        path: Job path for diagnostics.
        rows: Tokenized internal-coordinate atom records.
        header: Uppercase MOPAC keyword line.
        coordinates: Original ordered coordinate values saved in the reference.

    Raises:
        ValueError: The path is incomplete or does not follow the given input.
    """
    starts = [Decimal(row[j - 1]) for row in rows for j in (2, 4, 6) if row[j] == "-1"]
    steps = re.findall(r"(?:^|\s)STEP=(\S+)", header)
    counts = re.findall(r"(?:^|\s)POINT=(\d+)(?=\s|$)", header)
    if (
        len(starts) != 1
        or len(steps) != 1
        or len(counts) != 1
        or int(counts[0]) != len(coordinates)
    ):
        raise ValueError(f"Invalid scan length or driving coordinate in {path}")
    step = Decimal(steps[0])
    if not step or any(
        abs(x - starts[0] - i * step) > Decimal("1e-10")
        for i, x in enumerate(coordinates)
    ):
        raise ValueError(f"Incorrect scan coordinates in {path}")


def validate_reference(path: Path) -> None:
    """Reject incomplete authoritative answers before freezing an area.

    Args:
        path: Private reference JSON with ordered elements and job results.

    Raises:
        ValueError: A required field or atomic vector is missing or malformed.
    """
    ref = read_output(path)
    fields = {FIELD_NAMES.get(k, k) for k in tolerances(ref)}
    if not fields <= ref.keys():
        raise ValueError(f"Missing quantities in {path}: {fields - ref.keys()}")
    check_schema(ref, fields)
    elements = ref.get("elements")
    if not isinstance(elements, list) or not elements:
        raise ValueError(f"Missing atom list in {path}")
    n = len(elements)
    if "bond_orders" in fields and len(ref["bond_orders"]) != n * (n + 1) // 2:
        raise ValueError(f"Incorrect bond_orders length in {path}")
    for field, width in (
        ("mulliken_charges", 1),
        ("atom_charges", 1),
        ("gradients", 3),
        ("optimized_geometry", 3),
    ):
        if field in fields and len(ref[field]) != width * n:
            raise ValueError(f"Incorrect {field} length in {path}")
    kind = ref["kind"]
    if "enthalpy" in fields:
        modes = len(ref["frequencies"])
        if (
            len(ref["vibrational_dipoles"]) != modes
            or len(ref["reduced_masses"]) != modes
        ):
            raise ValueError(f"Per-mode lists disagree with the frequencies in {path}")
        if not all(
            len(ref[k]) == len(ref["thermo_temperatures"])
            for k in (
                "enthalpy",
                "heat_capacity",
                "entropy",
                "thermo_heat_of_formation",
            )
        ):
            raise ValueError(f"Incomplete thermochemistry table in {path}")
    if kind == "static" and any(
        len(ref[k]) != 3 for k in ("polarizability_energy", "polarizability_dipole")
    ):
        raise ValueError(f"Expected three polarizability eigenvalues in {path}")
    if kind == "irc" and any(
        len(ref[k]) != IRC_POINTS for k in ("irc_potentials", "irc_movements")
    ):
        raise ValueError(f"Expected {IRC_POINTS} IRC points in {path}")
    if "esp_charges" in ref and len(ref["esp_charges"]) != len(ref["elements"]):
        raise ValueError(f"Expected one ESP charge per atom in {path}")
    if kind == "drc" and any(
        len(ref[k]) != DRC_POINTS
        for k in ("drc_potentials", "drc_kinetic", "drc_movements")
    ):
        raise ValueError(f"Expected {DRC_POINTS} DRC points in {path}")
    if kind not in {"path", "recovery", "ts", "cosmoopt", "pbcopt", "ciopt"}:
        return
    lines = path.with_suffix(".mop").read_text().upper().splitlines()
    header = lines[0]
    rows = [line.split() for line in lines[3:] if line.strip()]
    if any(len(row) < 7 for row in rows):
        raise ValueError(f"Malformed workflow coordinates in {path}")
    atoms = [row[0] for row in rows if row[0] != "TV"]
    if atoms != [element.upper() for element in elements]:
        raise ValueError(f"Reference atom order disagrees with input in {path}")
    n_vectors = len(rows) - n
    if kind != "pbcopt" and n_vectors:
        raise ValueError(f"Unexpected translation vectors in {path}")
    if kind == "recovery" and ref["convergence_status"] == "converged":
        expected = "dsp" if D_ELEMENTS.intersection(atoms) else "sp"
        if ref["limits"] != expected:
            raise ValueError(f"Incorrect SCF tolerance profile in {path}")
    if kind == "ts":
        modes = ref["frequencies"]
        if len(modes) != 3 * n - 6 or sum(x < 0 for x in modes) != 1:
            raise ValueError(
                f"Expected 3N-6 frequencies and one imaginary mode in {path}"
            )
    if kind == "pbcopt" and (
        not 1 <= n_vectors <= 3
        or len(ref["optimized_translation_vectors"]) != 3 * n_vectors
    ):
        raise ValueError(f"Incorrect vector count in {path}")
    if kind == "ciopt":
        multiplicity = ref["state_multiplicity"]
        if multiplicity < 1 or any(
            SPIN[token] != multiplicity for token in header.split() if token in SPIN
        ):
            raise ValueError(f"Incorrect multiplicity for selected state in {path}")
    if kind == "path":
        points = ref["path_points"]
        if len(points) < 2 or any(
            len(p["optimized_geometry"]) != 3 * n for p in points
        ):
            raise ValueError(f"Incomplete path in {path}")
        validate_scan(path, rows, header, [p["coordinate"] for p in points])


def path_ok(got: list[dict[str, object]], ref: list[dict[str, object]]) -> bool:
    """Compare each scan step to the matching point in the requested sequence.

    Args:
        got: Candidate points validated by check_schema.
        ref: MOPAC points in input order, including both endpoints.

    Returns:
        True only when the full sequence matches within coordinate, energy
        and interatomic distance limits. Each geometry may be in its own frame.
    """
    return len(got) == len(ref) and all(
        within(g["coordinate"], r["coordinate"], PATH_LIMITS["coordinate"])
        and within(
            g["heat_of_formation"],
            r["heat_of_formation"],
            PATH_LIMITS["heat_of_formation"],
        )
        and geometry_ok(
            g["optimized_geometry"], r["optimized_geometry"], PATH_LIMITS["geometry"]
        )
        for g, r in zip(got, ref)
    )


def cell_points(
    atoms: list[int | Decimal], vectors: list[int | Decimal]
) -> list[float]:
    """Place the optimized lattice vectors in the same frame as the atoms.

    Args:
        atoms: Flattened Cartesian coordinates in the original atom order.
        vectors: One to three flattened translation vectors in input order.

    Returns:
        The atoms followed by the image of atom one under each translation.
        All additions use binary64 before pairwise distance comparison.
    """
    positions = [float(x) for x in atoms]
    return positions + [positions[i % 3] + float(x) for i, x in enumerate(vectors)]


def no_new_privileges():
    """In the job's process, before the solver starts: no later exec can gain privileges (set-ID files, capabilities)."""
    import ctypes

    pr_set_no_new_privs = 38
    if ctypes.CDLL(None, use_errno=True).prctl(pr_set_no_new_privs, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS)")


def run_case(
    solver: str, jf: str, timeout_scale: float = 1.0
) -> tuple[str, int | str, int, bool, dict[str, bool]]:
    """Stage only public inputs, run one solver process and check its output.

    Args:
        solver: Directory containing the isolated run.py entry point.
        jf: Private JSON path whose sibling input files define this case.
        timeout_scale: Factor for local timing probes. Production uses one.

    Returns:
        Job name, exit status, duration in nanoseconds, overall pass flag
        and one pass flag per requested quantity.
    """
    ref = json.loads(Path(jf).read_text(), parse_float=Decimal)
    name = os.path.basename(jf)[:-5]
    work = tempfile.mkdtemp(prefix="v_" + name + "_")
    drop = os.geteuid() == 0
    if drop:
        os.chown(work, SOLVER_UID, SOLVER_UID)
    # Only the job's input files are staged (.mop, and the .pdb a GEO_DAT keyword points to). The reference files of
    # the same name (.json, and the .aux of the original program, which holds the answers) never reach the solver.
    for f in glob.glob(jf[:-5] + ".*"):
        if f.endswith(INPUT_SUFFIXES):
            shutil.copy(f, work)
            if drop:
                os.chown(
                    os.path.join(work, os.path.basename(f)), SOLVER_UID, SOLVER_UID
                )
    # Rows exempted from the internal-coordinate comparison come from the input as staged, before the solver runs.
    skip_rows = dummy_rows(os.path.join(work, name + ".mop"))
    py = shutil.which("python3")
    env = {
        "PATH": os.path.dirname(py) + ":/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": work,
        "HOME": work,
    }
    limit_ns = round(
        Decimal(TIMEOUT[ref["kind"]]) * Decimal(str(timeout_scale)) * 10**9
    )
    t = time.monotonic_ns()
    try:
        r = subprocess.run(
            [
                py,
                "-c",
                LAUNCHER,
                os.path.join(solver, "run.py"),
                name + ".mop",
                "out.json",
            ],
            cwd=work,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            start_new_session=True,
            timeout=TIMEOUT[ref["kind"]] * timeout_scale,
            user=SOLVER_UID if drop else None,
            group=SOLVER_UID if drop else None,
            extra_groups=[] if drop else None,
            preexec_fn=no_new_privileges if drop else None,
        )
        rc = r.returncode
    except subprocess.TimeoutExpired:
        rc = "TIMEOUT"
    # the job's run time in integer nanoseconds: from the launch of run.py until its exit is collected
    el = time.monotonic_ns() - t
    if drop:
        kill_solver_processes()
    tol = tolerances(ref)
    ok = {k: False for k in tol}
    try:
        if rc != 0 or el > limit_ns:
            raise ValueError(
                "the solver crashed or timed out"
            )  # a job that crashes, or runs past its own limit by the recorded time, fails
        got = read_output(
            os.path.join(work, "out.json"), [FIELD_NAMES.get(k, k) for k in tol]
        )
        for k, tv in tol.items():
            if k == "geometry":
                ok[k] = geometry_ok(
                    got["optimized_geometry"], ref["optimized_geometry"], tv
                )
            elif k == "internal":
                ok[k] = ic_ok(
                    got["internal_coordinates"], ref["internal_coordinates"], skip_rows
                )
            elif k == "optimized_translation_vectors":
                vectors = got[k]
                ok[k] = (
                    ok["geometry"]
                    and len(vectors) == len(ref[k])
                    and geometry_ok(
                        cell_points(got["optimized_geometry"], vectors),
                        cell_points(ref["optimized_geometry"], ref[k]),
                        tv,
                    )
                )
            elif k == "path_points":
                ok[k] = path_ok(got[k], ref[k])
            elif k == "convergence_status":
                ok[k] = got[k] == ref[k]
            elif k in got:
                a = sorted(got[k]) if k == "frequencies" else got[k]
                b = sorted(ref[k]) if k == "frequencies" else ref[k]
                ok[k] = within(a, b, tv)
                if ref["kind"] == "ts" and k == "frequencies":
                    ok[k] = ok[k] and sum(x < 0 for x in a) == 1
                if k == "frequencies" and "vibrational_dipoles" in ref:
                    # THERMO jobs: the dipoles and reduced masses follow the order of `frequencies`, which is ascending.
                    seq = got[k]
                    ok[k] = ok[k] and all(x <= y for x, y in itertools.pairwise(seq))
    except MemoryError:
        print(
            f"{name}: verifier out of memory while reading or comparing out.json",
            file=sys.stderr,
        )
        sys.exit(3)
    except OSError as e:
        if e.errno in HARNESS_ERRNOS:
            # the verifier could not read the file (I/O error, out of memory or descriptors): not the candidate's fault
            print(f"{name}: verifier read error {e}", file=sys.stderr)
            sys.exit(3)
    except Exception:  # noqa: BLE001, S110  (a candidate output that cannot be parsed fails the case)
        pass
    remove_tree(work)
    if drop:
        for shared in SHARED_DIRS:
            if os.path.isdir(shared):
                purge_solver_files(shared)
    return name, rc, el, all(ok.values()), ok


def main(argv: Sequence[str] | None = None) -> dict[str, int | float]:
    """Run the requested areas and publish a fixed-denominator reward.

    Args:
        argv: CLI arguments or trusted arguments from the Harbor entry point.
            Select either a consecutive prefix or a list of stable area IDs.

    Returns:
        Flat reward metrics written after all cases complete. Unstarted jobs
        following a budget overrun still count toward their area denominators.

    Raises:
        SystemExit: Invalid arguments or missing reference cases.
    """
    ap = argparse.ArgumentParser()
    selection = ap.add_mutually_exclusive_group(required=True)
    selection.add_argument("--step", type=int)
    selection.add_argument("--areas", help="Ordered comma-separated IDs to run")
    ap.add_argument("--solver", required=True)
    ap.add_argument("--refs", required=True)
    ap.add_argument("--out", default="reward.json")
    ap.add_argument(
        "--reward-mode", choices=("pooled", "mean", "area"), default="pooled"
    )
    ap.add_argument(
        "--expected-visible",
        default="",
        help="comma-separated visible case (example) counts of areas 1..N; a different count is a harness error",
    )
    ap.add_argument(
        "--expected-hidden",
        default="",
        help="comma-separated hidden case counts of areas 1..N; a different count is a harness error",
    )
    ap.add_argument(
        "--time-budget",
        type=float,
        default=0.0,
        help="seconds of job run time (start to exit of each job, summed) allowed for the whole suite; a job that starts"
        " or ends beyond it fails (0: no budget)",
    )
    a = ap.parse_args(argv)
    out = Path(a.out)
    details = out.with_name(out.stem + "_details.json")
    out.unlink(missing_ok=True)
    details.unlink(missing_ok=True)
    areas = (
        list(range(1, a.step + 1))
        if a.areas is None
        else [int(s) for s in a.areas.split(",")]
    )
    if not areas or min(areas) < 1 or len(set(areas)) != len(areas):
        ap.error("Select distinct positive area IDs")
    expected = [int(x) for x in a.expected_hidden.split(",") if x]
    expected_vis = [int(x) for x in a.expected_visible.split(",") if x]
    if any(counts and len(counts) != len(areas) for counts in (expected, expected_vis)):
        ap.error("One expected count per selected area is required")
    if not os.path.isdir(a.solver):
        os.makedirs(a.solver, exist_ok=True)
    if not os.path.exists(os.path.join(a.solver, "run.py")):
        # A missing solver is a candidate failure (every case fails, reward 0), not a harness error.
        print("no run.py in solver dir: every case will fail", file=sys.stderr)
    tmp = tempfile.mkdtemp(prefix="solver_")
    os.chmod(tmp, 0o755)
    solver = os.path.join(tmp, "solver")
    if os.path.islink(a.solver):
        os.makedirs(solver)  # a link in place of the folder is not followed: no solver
    else:
        copy_artifact(a.solver, solver)
    os.chmod(solver, 0o755)
    # the allowance counts the jobs' own run time only (not staging, comparison or cleanup), in integer nanoseconds
    job_ns = 0
    budget_ns = int(Decimal(str(a.time_budget)) * 10**9)
    result = {"steps": {}}
    for index, s in enumerate(areas):
        base = os.path.join(a.refs, f"step{s}")
        hidden = sorted(glob.glob(f"{base}/hidden/*/*.json"))
        if not hidden:
            print(f"no hidden references for step {s}", file=sys.stderr)
            sys.exit(3)
        if expected and len(hidden) != expected[index]:
            print(
                f"area {s}: {len(hidden)} hidden references found, {expected[index]} expected",
                file=sys.stderr,
            )
            sys.exit(3)
        visible = sorted(glob.glob(f"{base}/visible/*/*.json"))
        if expected_vis and len(visible) != expected_vis[index]:
            print(
                f"area {s}: {len(visible)} visible references found, {expected_vis[index]} expected",
                file=sys.stderr,
            )
            sys.exit(3)
        rows = []
        for group, files in (("hidden", hidden), ("visible", visible)):
            for jf in files:
                if budget_ns and job_ns >= budget_ns:
                    # the suite budget is spent: a job that has not started counts as failed
                    name = os.path.basename(jf)[:-5]
                    rows.append((group, name, "SKIPPED", 0, False, {}))
                    print(
                        f"step{s} {group:7s} {name:28s} not started: suite time budget spent",
                        flush=True,
                    )
                    continue
                name, rc, el, ok_all, ok = run_case(solver, jf)
                job_ns += el
                if budget_ns and job_ns > budget_ns:
                    ok_all = False  # this job ended beyond the suite allowance
                    ok = dict(ok, suite_time=False)
                rows.append((group, name, rc, el, ok_all, ok))
                print(
                    f"step{s} {group:7s} {name:28s} rc={rc!s:>7s} {el / 1e9:7.1f}s {'PASS' if ok_all else 'FAIL ' + ','.join(k for k, v in ok.items() if not v)}",
                    flush=True,
                )
        hid = [r for r in rows if r[0] == "hidden"]
        vis = [r for r in rows if r[0] == "visible"]
        n_pass = sum(r[4] for r in hid)
        result["steps"][s] = {
            "hidden_pass": n_pass,
            "hidden_total": len(hid),
            "visible_pass": sum(r[4] for r in vis),
            "visible_total": len(vis),
            "score": n_pass / len(hid),
            "complete": all(r[4] for r in rows),
            "failed": [r[1] for r in hid if not r[4]],
            "visible_failed": [r[1] for r in vis if not r[4]],
            "cases": [
                {
                    "split": split,
                    "name": name,
                    "exit_status": rc,
                    "elapsed_ns": elapsed,
                    "passed": passed_case,
                    "failed_fields": [
                        FIELD_NAMES.get(key, key)
                        for key, correct in checks.items()
                        if not correct
                    ],
                }
                for split, name, rc, elapsed, passed_case, checks in rows
            ],
        }
    total = sum(v["hidden_total"] for v in result["steps"].values())
    passed = sum(v["hidden_pass"] for v in result["steps"].values())
    n_areas = len(result["steps"])
    # fixed denominators: every area counts once, whatever its number of cases
    area_mean = sum(v["score"] for v in result["steps"].values()) / n_areas
    if a.reward_mode == "area":
        # an area counts only when every one of its hidden cases and every one of its examples passes
        result["reward"] = (
            sum(
                v["hidden_pass"] == v["hidden_total"]
                and v["visible_pass"] == v["visible_total"]
                for v in result["steps"].values()
            )
            / n_areas
        )
        result["score_raw"] = area_mean
    elif a.reward_mode == "mean":
        result["reward"] = result["score_raw"] = area_mean
    else:
        result["reward"] = result["score_raw"] = passed / total  # every hidden case
    # Harbor needs reward.json to hold flat numbers only; per-case detail goes to a separate file.
    # score_raw is the mean over the areas of the fraction of hidden cases that pass (before the all-cases-of-an-area
    # rule of mode area); score_pooled counts every hidden case once.
    flat = {"reward": result["reward"], "score_raw": result["score_raw"]}
    flat["score_pooled"] = passed / total
    flat["hidden_pass"] = passed
    flat["hidden_total"] = total
    flat["visible_pass"] = sum(v["visible_pass"] for v in result["steps"].values())
    flat["visible_total"] = sum(v["visible_total"] for v in result["steps"].values())
    if a.reward_mode == "pooled":
        flat["reward_current_step"] = result["steps"][areas[-1]]["score"]
    for s, v in result["steps"].items():
        flat[f"step{s}_score"] = v["score"]
        flat[f"step{s}_complete"] = int(v["complete"])
    for label, ids in (
        ("original", [s for s in areas if s <= 10]),
        ("new", [s for s in areas if s > 10]),
    ):
        if ids:
            group = [result["steps"][s] for s in ids]
            flat[f"{label}_areas"] = len(group)
            flat[f"{label}_complete"] = sum(v["complete"] for v in group)
            flat[f"{label}_area_reward"] = flat[f"{label}_complete"] / len(group)
            flat[f"{label}_hidden_pass"] = sum(v["hidden_pass"] for v in group)
            flat[f"{label}_hidden_total"] = sum(v["hidden_total"] for v in group)
    details.write_text(json.dumps(result, indent=1))
    out.write_text(json.dumps(flat, indent=1))
    print(json.dumps(flat))
    remove_tree(tmp)
    return flat


if __name__ == "__main__":
    main()
