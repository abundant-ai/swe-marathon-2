"""Input formats: Z-matrix (dummy atoms, fixed flags) and PDB (GEO_DAT), plus internal-coordinate output."""

import math
import os
import re

import numpy as np

from .constants import MASS
from .energy import evaluate
from . import gradient
from .scf import ScfState
from .system import Electrons, Job, fortran_float, parse_keywords
from .params import SUPPORTED
from .constants import ATOMIC_NUMBER


# ---------------------------------------------------------------- geometry maps
def zmat_to_cart(vals, refs):
    """vals: (n,3) [r, angle(deg), dihedral(deg)]; refs: list of (a,b,c) 0-based or None. Returns (n,3)."""
    n = len(vals)
    x = np.zeros((n, 3))
    for i in range(n):
        a, b, c = refs[i]
        r, th, ph = vals[i]
        if a is None:
            continue
        if b is None:
            x[i] = x[a] + np.array([r, 0.0, 0.0])
            continue
        th, ph = np.radians(th), np.radians(ph)
        if c is None:
            # first angle: place in the xz plane
            ab = x[b] - x[a]
            u = ab / np.linalg.norm(ab)
            perp = np.cross(u, [0.0, 1.0, 0.0])
            if np.linalg.norm(perp) < 1e-8:
                perp = np.cross(u, [1.0, 0.0, 0.0])
            perp /= np.linalg.norm(perp)
            m = np.cross(perp, u)
            x[i] = x[a] + r * (np.cos(th) * u + np.sin(th) * m)
            continue
        bc = x[a] - x[b]
        bc /= np.linalg.norm(bc)
        nv = np.cross(x[b] - x[c], bc)
        nn = np.linalg.norm(nv)
        if nn < 1e-8:
            nv = np.cross(bc, [0.0, 1.0, 0.0])
            nn = np.linalg.norm(nv)
        nv /= nn
        m = np.cross(nv, bc)
        d = r * np.array(
            [-np.cos(th), np.sin(th) * np.cos(ph), -np.sin(th) * np.sin(ph)]
        )
        x[i] = x[a] + d[0] * bc + d[1] * m + d[2] * nv
    return x


def _angle(p, q, r):
    u, v = p - q, r - q
    c = np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v))
    return float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))))


def _dihedral(p0, p1, p2, p3):
    b0, b1, b2 = p1 - p0, p2 - p1, p3 - p2
    n1, n2 = np.cross(b0, b1), np.cross(b1, b2)
    m = np.cross(n1, b1 / np.linalg.norm(b1))
    return float(np.degrees(np.arctan2(np.dot(m, n2), np.dot(n1, n2))))


def _collinear(p, q, r):
    """True when p, q and r lie on a line, so that a dihedral built on them is not fixed by the coordinates."""
    u, v = p - q, r - q
    return float(np.linalg.norm(np.cross(u, v))) <= 1e-9 * float(
        np.linalg.norm(u) * np.linalg.norm(v)
    )


def _geout_row(ang, dih):
    """The original's printout (geout.F90) of the angle and dihedral of atom 4 on: the angle is brought into 0 to 180
    degrees, the dihedral turned by 180 degrees when the angle is reflected, and the dihedral brought into -180 to 180."""
    w = ang - math.trunc(ang / 360.0) * 360.0
    if w < -1.0e-6:
        w += 360.0
    if w > 180.000001:
        dih += 180.0
        w = 360.0 - w
    s = math.copysign(0.5 - 1.0e-9, dih)
    dih = dih - math.trunc(dih / 360.0 + s - 1.0e-9) * 360.0
    return w, dih


def cart_to_zmat(x, refs, vals=None):
    """Internal coordinates of the Cartesian geometry x, as the original prints them (geout.F90). Two values come from the
    Z-matrix itself (vals) rather than from the geometry: the angle of atom 3, which the original prints as it stores it
    (no reduction to 0 to 180 degrees, so 236 stays 236 and -124 stays -124), and a dihedral that the geometry does not
    determine (the atom or its third reference on the line of the other two), reduced as the original's printout does."""
    out = []
    for i, (a, b, c) in enumerate(refs):
        r = ang = dih = 0.0
        if a is not None:
            r = float(np.linalg.norm(x[i] - x[a]))
        if b is not None:
            ang = _angle(x[i], x[a], x[b])
            if vals is not None and c is None:
                ang = float(vals[i][1])
        if c is not None:
            if vals is not None and (
                _collinear(x[i], x[a], x[b]) or _collinear(x[a], x[b], x[c])
            ):
                dih = _geout_row(float(vals[i][1]), float(vals[i][2]))[1]
            else:
                dih = _dihedral(x[i], x[a], x[b], x[c])
        out.append([r, ang, dih])
    return out


# ---------------------------------------------------------------- readers
class ZInfo:
    def __init__(self, elements, vals, flags, refs):
        self.elements, self.vals, self.flags, self.refs = elements, vals, flags, refs
        self.real = [i for i, e in enumerate(elements) if e.upper() not in ("XX", "X")]

    def variables(self):
        """Indices (atom, col) of the free internal coordinates (atoms 1-3 have fewer real coordinates)."""
        v = []
        for i, (a, b, c) in enumerate(self.refs):
            for col, ref in enumerate((a, b, c)):
                if ref is not None and self.flags[i][col] == 1:
                    v.append((i, col))
        return v


def read_zmat(lines, kwline):
    elems, vals, flags, refs = [], [], [], []
    for ln in lines:
        t = ln.split()
        elems.append(re.sub(r"[^A-Za-z]", "", t[0]))
        vals.append([fortran_float(t[1]), fortran_float(t[3]), fortran_float(t[5])])
        flags.append([int(float(t[2])), int(float(t[4])), int(float(t[6]))])
        rr = [int(t[7]), int(t[8]), int(t[9])]
        i = len(elems) - 1
        if i == 0:
            refs.append((None, None, None))
        else:
            r = [x - 1 if x > 0 else None for x in rr]
            if i == 1:
                r[1] = r[2] = None
            if i == 2:
                r[2] = None
            refs.append(tuple(r))
    return ZInfo(
        [e[0].upper() + e[1:].lower() for e in elems],
        np.array(vals, float),
        flags,
        refs,
    )


def read_pdb(path):
    elems, xyz = [], []
    for ln in open(path):
        if ln.startswith(("ATOM", "HETATM")):
            e = ln[76:78].strip() if len(ln) >= 78 else ""
            if not e:
                e = re.sub(r"[^A-Za-z]", "", ln[12:16])[:1]
            elems.append(e[0].upper() + e[1:].lower())
            xyz.append([float(ln[30:38]), float(ln[38:46]), float(ln[46:54])])
    return elems, np.array(xyz, float)


def load(path):
    """Returns (job, zinfo or None). The job holds real atoms only."""
    lines = open(path).read().splitlines()
    kwline = lines[0]
    title = lines[1] if len(lines) > 1 else ""
    k = parse_keywords(kwline)
    body = [ln for ln in lines[3:] if ln.strip()]
    m = re.search(r'GEO_DAT\s*=\s*"?([^"\s]+)"?', kwline, re.I)
    zi = None
    if m:
        pdb = m.group(1)
        if not os.path.isabs(pdb):
            pdb = os.path.join(os.path.dirname(os.path.abspath(path)), pdb)
        elems, xyz = read_pdb(pdb)
        flags = np.ones((len(elems), 3), int)
    elif body and all(len(ln.split()) >= 10 for ln in body):
        zi = read_zmat(body, kwline)
        xall = zmat_to_cart(zi.vals, zi.refs)
        elems = [zi.elements[i] for i in zi.real]
        xyz = xall[zi.real]
        flags = np.ones((len(elems), 3), int)
    else:
        return None, None
    job = Job(
        keywords=kwline.strip(),
        title=title,
        elements=elems,
        coords=xyz,
        flags=flags,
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
    )
    for z in job.z:
        if z not in SUPPORTED:
            raise ValueError("unsupported element %d" % z)
    return job, zi


# ---------------------------------------------------------------- internal-coordinate optimisation
def optimise_internal(job, zi, tight=2.0e-4):
    """Minimise PM7 heat over the free internal coordinates (flag 1); others stay fixed.
    BFGS with backtracking line search, tight convergence (the minimum does not depend on the path)."""
    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    state = ScfState()
    var = zi.variables()
    nv = len(var)
    n = len(zi.elements)
    q0 = np.array([zi.vals[i][col] for (i, col) in var], float)
    if nv == 0:
        return None

    def cart(qs):
        v = zi.vals.copy()
        for k, (i, col) in enumerate(var):
            v[i][col] = qs[k] if col == 0 else np.degrees(qs[k])
        return zmat_to_cart(v, zi.refs)

    def fun(qs, last=False):
        xall = cart(qs)
        xr = xall[zi.real]
        ev = evaluate(
            z,
            xr,
            el,
            state=state,
            gnorm=0.0,
            precise=job.precise,
            last=last,
            limscf=False,
        )
        g = gradient.cartesian_gradient(z, xr, el, ev.scf, job.precise)
        gfull = np.zeros((n, 3))
        gfull[zi.real] = g
        # chain rule by central differences of the (cheap) geometry map
        J = np.empty((n * 3, nv))
        for k in range(nv):
            h = 1e-5
            qp, qm = qs.copy(), qs.copy()
            qp[k] += h
            qm[k] -= h
            J[:, k] = (cart(qp) - cart(qm)).ravel() / (2 * h)
        return ev.heat, J.T @ gfull.ravel(), xall

    qs = np.array(
        [
            zi.vals[i][col] if col == 0 else np.radians(zi.vals[i][col])
            for (i, col) in var
        ],
        float,
    )
    hdiag = np.array([300.0 if col == 0 else 80.0 for (_, col) in var])
    H = np.diag(hdiag)
    e, g, _ = fun(qs)
    for it in range(300):
        if np.max(np.abs(g)) < tight:
            break
        step = -np.linalg.solve(H, g)
        smax = np.max(
            np.abs(step / np.where(np.array([c for _, c in var]) == 0, 0.1, 0.15))
        )
        if smax > 1.0:
            step /= smax
        t = 1.0
        for _ in range(20):
            e2, g2, _ = fun(qs + t * step)
            if e2 <= e + 1e-4 * t * float(g @ step) or e2 < e - 1e-9:
                break
            t *= 0.5
        s = t * step
        y = g2 - g
        qs = qs + s
        if float(y @ s) > 1e-12:
            Hs = H @ s
            H = H - np.outer(Hs, Hs) / float(s @ Hs) + np.outer(y, y) / float(y @ s)
        e, g = e2, g2
    e, g, xall = fun(qs, last=True)
    vfinal = zi.vals.copy()
    for k, (i, col) in enumerate(var):
        vfinal[i][col] = qs[k] if col == 0 else np.degrees(qs[k])
    xr = xall[zi.real]
    ev = evaluate(z, xr, el, state=state, gnorm=0.0, precise=job.precise, last=True)
    out = {
        "heat_of_formation": ev.heat,
        "atom_charges": ev.charges.tolist(),
        "ionization_potential": ev.ip,
        "dipole": ev.dipole,
        "optimized_geometry": np.asarray(xr, float).ravel().tolist(),
    }
    return out, xall, vfinal


def scan_path(job: Job, zi: ZInfo) -> dict[str, list[dict[str, float | list[float]]]]:
    """Relax the free internals at every point of a uniform Z-matrix scan.

    MOPAC's PATHK branch starts at the input coordinate. On each subsequent
    step it increments that coordinate only, retaining the relaxed values of
    every other variable and starting a fresh electronic calculation (for
    UHF, ITER keeps the previous point's density matrices).

    Args:
        job: Parsed atom and keyword data with STEP and POINT.
        zi: Internal coordinates with precisely one reaction flag. A local
            copy carries the previous geometry, leaving this input untouched.

    Returns:
        Ordered path points with coordinates in Angstrom or degrees,
        heats in kcal/mol and Cartesian geometries in Angstrom.

    Raises:
        ValueError: Missing scan parameters or invalid reaction flags.
    """
    step = re.search(r"\bSTEP=([^\s]+)", job.keywords, re.I)
    count = re.search(r"\bPOINT=(\d+)", job.keywords, re.I)
    axes = np.argwhere(np.asarray(zi.flags) == -1)
    if not step or not count or len(axes) != 1 or not zi.variables():
        raise ValueError(
            "A path needs STEP, POINT, one driven coordinate and free variables"
        )
    atom, column = axes[0]
    matrix = ZInfo(zi.elements, zi.vals.copy(), zi.flags, zi.refs)
    start = float(zi.vals[atom, column])
    increment = fortran_float(step.group(1))
    points = []
    state = None
    for index in range(int(count.group(1))):
        coordinate = start + index * increment
        matrix.vals[atom, column] = coordinate
        heat, geometry, state = _relax_point(job, matrix, state)
        points.append(
            {
                "coordinate": coordinate,
                "heat_of_formation": heat,
                "optimized_geometry": geometry,
            }
        )
    return {"path_points": points}


def _path_positions(values: np.ndarray, zi: ZInfo) -> np.ndarray:
    """Convert a batch of perturbed internal coordinates to Cartesian positions.

    Args:
        values: Rows of internal coordinates in Angstrom and radians, shaped
            (perturbation count, atom count, 3).
        zi: Common Z-matrix connectivity and indices of non-dummy atoms.

    Returns:
        Cartesian positions in Angstrom with dummy atoms removed. Vectorizing
        over the central-difference stencil keeps the path Jacobian cheap.
    """
    xyz = np.zeros_like(values)
    for i, (a, b, c) in enumerate(zi.refs):
        if a is None:
            continue
        radius, angle, dihedral = values[:, i, :].T
        if b is None:
            xyz[:, i] = xyz[:, a]
            xyz[:, i, 0] += radius
            continue
        axis = xyz[:, b] - xyz[:, a]
        axis /= np.linalg.norm(axis, axis=1)[:, None]
        if c is None:
            planar = np.broadcast_to([0.0, 1.0, 0.0], axis.shape)
            direction = axis * np.cos(angle)[:, None] + planar * np.sin(angle)[:, None]
        else:
            normal = np.cross(xyz[:, b] - xyz[:, c], -axis)
            norms = np.linalg.norm(normal, axis=1)
            if np.any(norms < 1.0e-8):
                raise ValueError("Undefined dihedral on a linear Z-matrix reference")
            normal /= norms[:, None]
            planar = np.cross(normal, -axis)
            perpendicular = (
                planar * np.cos(dihedral)[:, None] - normal * np.sin(dihedral)[:, None]
            )
            direction = (
                axis * np.cos(angle)[:, None] + perpendicular * np.sin(angle)[:, None]
            )
        xyz[:, i] = xyz[:, a] + radius[:, None] * direction
    return xyz[:, zi.real]


def _relax_point(
    job: Job, matrix: ZInfo, previous: ScfState | None = None
) -> tuple[float, list[float], ScfState]:
    """Follow the EF minimization branch at one constrained scan point.

    Args:
        job: Electronic state and convergence controls for the whole path.
        matrix: Starting geometry in Angstrom and degrees. Only its free
            coordinates are overwritten for the next point.
        previous: SCF state left by the previous point. ITER starts every
            point afresh, but a UHF path keeps the previous densities.

    Returns:
        Heat in kcal/mol, flattened Cartesian coordinates in Angstrom and the
        SCF state for the next point.
    """
    from .optimize import ef_minimize

    z = job.z
    el = Electrons(z, job.charge, job.uhf, job.msdel)
    state = ScfState()
    if previous is not None and previous.p is not None:
        state.keep_density = True
        state.p, state.pa, state.pb = previous.p, previous.pa, previous.pb
    variables = matrix.variables()
    rows, cols = np.asarray(variables).T
    nv = len(rows)
    step = 1.0e-7
    raw = matrix.vals.copy()
    raw[:, 1:] = np.radians(raw[:, 1:])
    offsets = np.vstack([np.zeros(nv), np.eye(nv) * step, -np.eye(nv) * step])
    samples = np.repeat(raw[None], 1 + 2 * nv, axis=0)

    def trial(
        q: np.ndarray, last: bool, want_grad: bool, gnorm: float
    ) -> tuple[float, np.ndarray | None]:
        """Evaluate EF's trial heat and transform Cartesian gradients as in JCARIN.

        Args:
            q: Free distances in Angstrom and angles in radians.
            last: Request final orbital energies.
            want_grad: Request a gradient as well as a heat.
            gnorm: Gradient norm for the intermediate SCF stopping threshold.

        Returns:
            Heat in kcal/mol and optional gradient over the free variables.
        """
        samples[:, rows, cols] = q + offsets
        xyz = _path_positions(samples if want_grad else samples[:1], matrix)
        ev = evaluate(
            z,
            xyz[0],
            el,
            state=state,
            gnorm=gnorm,
            precise=job.precise,
            last=last,
            limscf=True,
        )
        if not want_grad:
            return ev.heat, None
        g = gradient.cartesian_gradient(z, xyz[0], el, ev.scf, job.precise)
        jacobian = (xyz[1 : nv + 1] - xyz[nv + 1 :]).reshape(nv, -1) / (2.0 * step)
        return ev.heat, jacobian @ g.ravel()

    diagonal = np.array([1000.0, 500.0, 200.0])[cols]
    q, _ = ef_minimize(
        trial, raw[rows, cols], np.empty(0), tol2=job.gnorm_limit, hess_diag=diagonal
    )
    heat, _ = trial(q, True, False, 0.0)
    matrix.vals[rows, cols] = np.where(cols == 0, q, np.degrees(q))
    return heat, _path_positions(samples[:1], matrix)[0].ravel().tolist(), state
