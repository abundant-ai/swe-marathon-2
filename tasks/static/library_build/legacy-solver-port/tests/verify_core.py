"""Verifier for legacy-solver-port (MOPAC PM7).

usage: verify_core.py --step N --solver DIR --refs DIR [--out reward.json] [--reward-mode pooled|mean|area]

REFS layout (private: values of MOPAC 23.2.5, never shipped to the solver):
  REFS/step1/{visible,hidden}/<case>/<case>.{mop,json}      sp and opt references (kind = sp | opt)
  REFS/step2/...                                            FORCE references (kind = force)
  REFS/step3/...                                            protein references (kind = scale)
  REFS/step4/...                                            format references (kind = fmt)
  REFS/step5/, step6/                                       COSMO references (kind = cosmo | cosmograd)
  REFS/step7/...                                            elements with d orbitals (kind = dsp | dopt)
  REFS/step8/...                                            configuration interaction and excited states (kind = ci)
  REFS/step9/...                                            protein optimization with a fixed number of cycles (kind = popt)
  REFS/step10/...                                           periodic systems with translation vectors (kind = pbc)
Area N scores the areas 1..N (named step1..step10 in the references: PM7 points and optimization, FORCE, protein scale,
input formats, COSMO, COSMO gradients, elements with d orbitals, configuration interaction, protein optimization with a
fixed number of cycles, periodic systems). Only hidden cases count toward the reward; the denominator of each area is its
number of hidden cases (fixed, no matter how many jobs crash). Visible cases (the examples the agent has) run after the
hidden ones; they gate the `area` mode only (an area counts only when its examples pass as well). Reward mode `pooled`:
hidden cases passed over all hidden cases; `mean`: the mean of the per-area scores, so that an area with few cases
(protein scale: 5) weighs as much as one with many (input formats: 75); `area`: the fraction of areas in which every
hidden case passes (an area counts only when all of its jobs are right), with the `mean` value kept as `score_raw`.
A case passes when every quantity is within tolerance. Any harness error exits non-zero and writes no reward.
The solver directory is copied alone into a clean temp dir; jobs run with a minimal environment.
"""

import argparse
import errno
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
COSMO = {
    "heat_of_formation": 0.05,
    "atom_charges": 2e-3,
    "ionization_potential": 2e-3,
    "dipole": 2e-3,
    "area": 1e-2,
    "volume": 5e-2,
}
COSMOGRAD = {**COSMO, "gradients": 5e-3}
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


def tolerances(ref):
    k = ref["kind"]
    if k == "sp":
        return SP
    if k == "opt":
        return OPT
    if k == "force":
        return FORCE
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
        return COSMO
    if k == "cosmograd":
        return COSMOGRAD
    if k == "fmt":
        t = dict(OPT if "optimized_geometry" in ref else SP)
        t.pop("gradients", None)
        if (
            "internal_coordinates" in ref
        ):  # Z-matrix jobs; a PDB job has no internal-coordinate result
            t["internal"] = 0
        return t
    raise ValueError(k)


# file signatures that are not copied: ELF executables and shared libraries, static libraries, Python bytecode of this
# interpreter (importlib.util.MAGIC_NUMBER) and zip archives (zipimport, wheels, eggs)
SKIPPED_HEADERS = (b"\x7fELF", b"!<arch>", importlib.util.MAGIC_NUMBER, b"PK\x03\x04")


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
                        continue  # prebuilt executables, libraries, bytecode and zip archives are not used: the port is source, C is built at run time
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
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)
_JSON_BRACKET = re.compile(r"[\[\]{}]")


def check_depth(text):
    depth = 0
    for m in _JSON_BRACKET.finditer(_JSON_STRING.sub('""', text)):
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


def check_schema(got, fields):
    """The output contract: numbers are JSON numbers, vector fields are flat lists of numbers, internal_coordinates
    is a list of [distance, angle, dihedral] rows. A value of another type or shape fails the job."""
    scalars = (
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
        "frequencies",
        "state_energies",
        "state_multiplicities",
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


def no_new_privileges():
    """In the job's process, before the solver starts: no later exec can gain privileges (set-ID files, capabilities)."""
    import ctypes

    pr_set_no_new_privs = 38
    if ctypes.CDLL(None, use_errno=True).prctl(pr_set_no_new_privs, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS)")


def run_case(solver, jf, timeout_scale=1.0):
    """Run one job; returns (name, exit status, run time in integer nanoseconds, passed, per-quantity results)."""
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
            [py, os.path.join(solver, "run.py"), name + ".mop", "out.json"],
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
        names = {"geometry": "optimized_geometry", "internal": "internal_coordinates"}
        got = read_output(
            os.path.join(work, "out.json"), [names.get(k, k) for k in tol]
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
            elif k in got:
                a = sorted(got[k]) if k == "frequencies" else got[k]
                b = sorted(ref[k]) if k == "frequencies" else ref[k]
                ok[k] = within(a, b, tv)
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
        for shared in ("/tmp", "/var/tmp", "/dev/shm"):
            if os.path.isdir(shared):
                purge_solver_files(shared)
    return name, rc, el, all(ok.values()), ok


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", type=int, required=True)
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
    for s in range(1, a.step + 1):
        base = os.path.join(a.refs, f"step{s}")
        hidden = sorted(glob.glob(f"{base}/hidden/*/*.json"))
        if not hidden:
            print(f"no hidden references for step {s}", file=sys.stderr)
            sys.exit(3)
        expected = [int(x) for x in a.expected_hidden.split(",") if x]
        if expected and len(hidden) != expected[s - 1]:
            print(
                f"area {s}: {len(hidden)} hidden references found, {expected[s - 1]} expected",
                file=sys.stderr,
            )
            sys.exit(3)
        visible = sorted(glob.glob(f"{base}/visible/*/*.json"))
        expected_vis = [int(x) for x in a.expected_visible.split(",") if x]
        if expected_vis and len(visible) != expected_vis[s - 1]:
            print(
                f"area {s}: {len(visible)} visible references found, {expected_vis[s - 1]} expected",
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
            "failed": [r[1] for r in hid if not r[4]],
            "visible_failed": [r[1] for r in vis if not r[4]],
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
        flat["reward_current_step"] = result["steps"][a.step]["score"]
    for s, v in result["steps"].items():
        flat[f"step{s}_score"] = v["score"]
    Path(a.out).write_text(json.dumps(flat, indent=1))
    Path(os.path.splitext(a.out)[0] + "_details.json").write_text(
        json.dumps(result, indent=1)
    )
    print(json.dumps(flat))
    remove_tree(tmp)


if __name__ == "__main__":
    main()
