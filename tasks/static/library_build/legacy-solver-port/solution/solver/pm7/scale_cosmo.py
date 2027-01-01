"""COSMO for protein-size systems (the solvent model that the original uses together with its
localized-orbital SCF).

What is the same as the molecular model (cosmo.py): the screening equations, the B multipole
expansion of the solute potential on the segments (ADDNUC / ADDFCK), the diagonal and near-pair
elements of A, and the energy expressions.  What is different:

* the cavity is COSCANZ (linear_cosmo.F90), the version the original builds for such jobs: a grid
  point counts as exposed unless it lies more than 0.001 A inside a neighbouring sphere, the three
  nearest neighbours are searched among the intersecting atoms only, and an atom without a second
  neighbour gets a fixed second axis; nothing else changes (cosmo.build_cavity(linear=True));
* A is never stored: A q = (1/r between all distinct segments) q + (near-pair and diagonal
  corrections, sparse) q, the first term evaluated block by block; A q = y is solved by
  conjugate gradients with a diagonal preconditioner, started from the previous solution;
* B is never stored either: B^T x and B y are evaluated atom block by atom block, with the rows
  of GET_BVEC (no s-dz2 quadrupole term on d-shell atoms);
* above 8,000 atoms, as in the original, only atoms and segments of atoms in the same or touching
  boxes of its atom tree interact through B; the rest goes through its truncated multipole
  expansion (pm7/afmm.py), whose error is part of the original's result;
* above 6,000 segments the same holds for A on a tree of the segments: near pairs (same or
  touching boxes) directly, the rest through the expansion.  A is then not symmetric and
  A q = y is solved by BiCGSTAB.  Above 8,000 atoms the exact A is kept (the original's segment
  expansion moves the 11,613-atom trimer by 0.09 kcal/mol; the exact A is faster here).
* from 2,000 segments on, the A solves are preconditioned by a single-precision Cholesky factor
  of the dense A (packed storage); the products with A stay exact.
"""

import math
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy.spatial import cKDTree

from . import afmm
from .constants import A0, EV
from .cosmo import build_cavity, get_params
from .params import ELEMENTS


def _bblock(e, x, y, zc):
    """Rows of the B matrix of one atom (lower triangle of its density block, MOPAC order) for
    segment displacement vectors (x, y, zc) of any common shape; returns (ntri,) + shape."""
    idel = e.natorb
    ntri = idel * (idel + 1) // 2
    dist = x * x + y * y + zc * zc
    rm1 = 1.0 / np.sqrt(dist)
    out = np.zeros((ntri,) + rm1.shape)
    out[0] = rm1
    if idel > 1:
        ddi = e.dd * A0
        qqi2 = (A0 * e.qq) ** 2
        rm3 = rm1**3
        rm5 = rm1**5
        out[2] = rm1 + 3 * x**2 * qqi2 * rm5 - qqi2 * rm3
        out[5] = rm1 + 3 * y**2 * qqi2 * rm5 - qqi2 * rm3
        out[9] = rm1 + 3 * zc**2 * qqi2 * rm5 - qqi2 * rm3
        out[1] = x * ddi * rm3
        out[3] = y * ddi * rm3
        out[6] = zc * ddi * rm3
        out[4] = 3 * x * y * qqi2 * rm5
        out[7] = 3 * x * zc * qqi2 * rm5
        out[8] = 3 * zc * y * qqi2 * rm5
        if idel > 4:
            # d rows: only the five diagonal monopoles.  Unlike the molecular model (cosmo.py), the
            # protein-size model of the original (GET_BVEC) has no s-dz2 quadrupole term.
            for k in (14, 20, 27, 35, 44):
                out[k] = rm1
    return out


NB_MAX = 8000  # above this many atoms the original couples distant atoms and segments by multipoles
NA_MAX = 6000  # above this many segments it couples distant segments by multipoles
MOZ_CUTOF2 = (
    9.9**2
)  # its default NDDO cutoff (squared); the minimum box size is its square root
_DIAG_ROWS = (0, 2, 5, 9, 14, 20, 27, 35, 44)
PRECOND_MIN = 2000  # segments: from here on the A solves use a Cholesky preconditioner


class BigCosmo:
    def __init__(self, bc, eps, log=None):
        self.log = log or (lambda *a: None)
        cp = get_params(eps)
        self.fepsi = cp.fepsi
        self.fcon = A0 * EV
        self.nthreads = bc.nthreads
        self.near = None
        self.nearA = None
        z = bc.zarr
        cav = build_cavity(list(z), bc.xyz, cp, linear=True, amat=False)
        self.cav = cav
        self.area = cav.area
        self.volume = cav.volume
        self.coord = np.asarray(cav.coord, float)
        self.pos = np.ascontiguousarray(cav.cosurf[:, :3])
        self.nps = cav.nps
        self.log("cosmo cavity: %d segments, area %.4f" % (self.nps, cav.area))
        self._near(cav, cp)
        if len(z) > NB_MAX:
            # the original's AFMM over the atoms: direct (full multipole) interaction between atoms
            # and the segments of atoms in the same or a touching box, the rest through the
            # truncated expansion of atomic net charges (potential on segments) and of segment
            # charges (potential at atoms, added to every diagonal element)
            tree = afmm.Tree(self.coord, math.sqrt(MOZ_CUTOF2), 10)
            self.fmm = afmm.FMM(tree)
            self.tree = tree
            lid = {j: k for k, j in enumerate(tree.leaves)}
            near = np.zeros((len(tree.leaves),) * 2, dtype=bool)
            for x, y in tree.direct_pairs():
                near[lid[x], lid[y]] = True
            self.near = near
            self.box_atom = tree.leaf_of
            self.box_seg = tree.leaf_of[np.asarray(cav.iatsp, int)]
            self.leaf_atom = np.array([lid[j] for j in self.box_atom])
            self.leaf_seg = self.leaf_atom[np.asarray(cav.iatsp, int)]
            self.log(
                "cosmo fmm: %d boxes, %d leaves, %.1f%% of atom pairs direct"
                % (tree.nbox, len(tree.leaves), 100.0 * near.mean())
            )
        # atoms grouped by element (B blocks), with the pattern positions of their density blocks
        self.groups = []
        for zz in sorted(set(z.tolist())):
            e = ELEMENTS[int(zz)]
            ats = np.nonzero(z == zz)[0]
            n = e.natorb
            jj, kk = np.tril_indices(n)
            order = np.argsort(
                jj * (jj + 1) // 2 + kk
            )  # MOPAC order: j outer, k <= j inner
            jj, kk = jj[order], kk[order]
            gden = np.where(jj == kk, -1.0, -2.0)
            dats, dpos = bc.dpos_atom[n]
            where = {int(a): r for r, a in enumerate(dats)}
            rows = np.array([where[int(a)] for a in ats])
            pjk = dpos[rows][:, jj, kk]  # (natoms, ntri) positions of (j, k)
            pkj = dpos[rows][:, kk, jj]
            self.groups.append((e, ats, gden, pjk, pkj))
        # nuclear screening (ADDNUC/ADDHCR)
        tore = bc.tore
        phin = self._bt_mono(tore)
        self._phin = phin
        self.q_nuc = -self.fepsi * self.solve(phin)
        self.enuc = self.fcon * float(np.sum(self.q_nuc * phin)) / 2
        self.x_last = None
        self.rtol = 1e-10  # A q = y tolerance of the Fock build; the SCF loosens it while far from convergence

    # ------------------------------------------------------------------ A
    def _near(self, cav, cp):
        srad = cav.srad
        tms = cav.tms
        coord = self.coord
        dirvec = cp.dirvec
        fdiagr = 2.1 * math.sqrt(math.pi)
        nps = self.nps
        cs = cav.cosurf
        rsc = cav.rsc_rows
        rc = cav.ring_cum
        cache = {}

        def atom_pts(i):
            g = cache.get(i)
            if g is None:
                r = srad[i]
                tm = tms[i]
                y = dirvec[:, :3] * r
                g = np.empty((1082, 3))
                for ix in range(3):
                    g[:, ix] = (
                        y[:, 0] * tm[0][ix]
                        + y[:, 1] * tm[1][ix]
                        + y[:, 2] * tm[2][ix]
                        + coord[i, ix]
                    )
                cache[i] = g
            return g

        elems = []
        for ips in range(nps):
            i = int(cav.iatsp[ips])
            r = srad[i]
            idx = cav.nsetf_pts[ips]
            pts = atom_pts(i)[idx] if idx else np.zeros((0, 3))
            w = dirvec[idx, 3] * r * r if idx else np.zeros(0)
            a = rc[ips - 1] if ips > 0 else 0
            b = rc[ips]
            if b > a:
                rr = np.array(rsc[a:b], float)
                pts = np.concatenate([pts, rr[:, :3]])
                w = np.concatenate([w, rr[:, 3]])
            elems.append((pts, w))
        diag = np.empty(nps)
        for ips, (p, w) in enumerate(elems):
            k = len(w)
            aa = float(np.sum(fdiagr * np.sqrt(w**3)))
            if k > 1:
                dx = p[:, None, :] - p[None, :, :]
                dm = np.sqrt(np.sum(dx * dx, axis=2))
                iu = np.tril_indices(k, -1)
                aa += float(np.sum(2 * w[iu[0]] * w[iu[1]] / dm[iu]))
            diag[ips] = aa / cs[ips, 3] ** 2
        self.diag = diag
        if nps > NA_MAX and len(cav.coord) <= NB_MAX:
            # the original's AFMM over the segments (DIVIDE_BOX with edge >= sqrt(disex2), boxes of
            # more than 20 segments split): pairs in the same or touching boxes directly, the rest
            # through the truncated expansion.  Above NB_MAX atoms the exact A is kept: on the
            # 11,613-atom trimer the original's own segment expansion moves the heat by only
            # 0.09 kcal/mol, and the exact A solves in about two thirds of the time.
            st = afmm.Tree(self.pos, math.sqrt(cp.disex2), 20)
            self.fmmA = afmm.FMM(st)
            self.treeA = st
            lid = {j: k for k, j in enumerate(st.leaves)}
            nearA = np.zeros((len(st.leaves),) * 2, dtype=bool)
            for x, y in st.direct_pairs():
                nearA[lid[x], lid[y]] = True
            self.nearA = nearA
            self.boxA = st.leaf_of
            self.leafA = np.array([lid[j] for j in st.leaf_of])
            self.log("cosmo A fmm: %d boxes, %d leaves" % (st.nbox, len(st.leaves)))
        # near pairs (d^2 <= disex2): finite-element double sum instead of 1/r
        tree = cKDTree(self.pos)
        pairs = np.array(
            sorted(tree.query_pairs(math.sqrt(cp.disex2) * (1 + 1e-12))), dtype=np.int64
        )
        ci, cj = [], []
        vals = []
        for a, b in pairs:
            d = self.pos[a] - self.pos[b]
            d2 = d[0] ** 2 + d[1] ** 2 + d[2] ** 2
            if d2 > cp.disex2:
                continue
            if self.nearA is not None and not self.nearA[self.leafA[a], self.leafA[b]]:
                continue  # a far pair of the tree: 1/r through the expansion, as in the original
            pa, wa = elems[a]
            pb, wb = elems[b]
            dx = pa[:, None, :] - pb[None, :, :]
            dm = np.sqrt(np.sum(dx * dx, axis=2))
            aa = float(np.sum(wa[:, None] * wb[None, :] / dm)) / cs[a, 3] / cs[b, 3]
            ci += [a, b]
            cj += [b, a]
            v = aa - 1.0 / math.sqrt(d2)
            vals += [v, v]
        import scipy.sparse as sp

        self.corr = sp.csr_matrix((vals, (ci, cj)), shape=(nps, nps))
        self.log("cosmo A: %d near pairs" % (len(vals) // 2))
        self._build_precond()

    def _build_precond(self):
        """Preconditioner for the A solves: a single-precision Cholesky factor of the dense A
        (1/r, near-pair finite-element values, diagonal).  The matrix-vector products stay
        exact, so only the number of iterations changes (about 45 -> a few per SCF cycle).
        Below PRECOND_MIN segments, or if the factorisation fails, the diagonal is used."""
        self._chol = None
        nps = self.nps
        if nps < PRECOND_MIN:
            return
        from scipy.linalg import cholesky, lapack

        t0 = time.time()
        A = np.empty((nps, nps), dtype=np.float32)
        step = 256

        def fill(b):
            s0, s1 = b
            d = self.pos[s0:s1, None, :] - self.pos[None, :, :]
            d2 = np.einsum("ijk,ijk->ij", d, d)
            idx = np.arange(s0, s1)
            d2[idx - s0, idx] = 1.0
            r = 1.0 / np.sqrt(d2)
            r[idx - s0, idx] = self.diag[s0:s1]
            A[s0:s1] = r

        blocks = [(s, min(nps, s + step)) for s in range(0, nps, step)]
        with ThreadPoolExecutor(self.nthreads) as ex:
            list(ex.map(fill, blocks))
        c = self.corr.tocoo()
        A[c.row, c.col] += c.data.astype(np.float32)
        try:
            # A is symmetric: its transpose is the same matrix in Fortran order, factorised in place
            L = cholesky(A.T, lower=True, overwrite_a=True, check_finite=False)
        except np.linalg.LinAlgError:
            self.log("cosmo preconditioner: factorisation failed, diagonal used")
            return
        # keep only the triangle (packed storage, half the memory of the full factor)
        ap, info = lapack.strttp(L, uplo="L")
        del L, A
        if info != 0:
            return
        self._chol = ap
        self.log("cosmo preconditioner: %d segments, %.1fs" % (nps, time.time() - t0))

    def _prec(self, r):
        if self._chol is None:
            return r / self.diag
        from scipy.linalg import lapack

        z, info = lapack.spptrs(
            self.nps, self._chol, r.astype(np.float32)[:, None], lower=1, overwrite_b=1
        )
        return z[:, 0].astype(np.float64)

    def _far_block(self, s0, s1, q):
        d = self.pos[s0:s1, None, :] - self.pos[None, :, :]
        d2 = np.einsum("ijk,ijk->ij", d, d)
        idx = np.arange(s0, s1)
        d2[idx - s0, idx] = np.inf
        rm1 = 1.0 / np.sqrt(d2)
        if self.nearA is not None:
            rm1[~self.nearA[np.ix_(self.leafA[s0:s1], self.leafA)]] = 0.0
        return rm1 @ q

    def matvec(self, q):
        nps = self.nps
        step = 256
        blocks = [(s, min(nps, s + step)) for s in range(0, nps, step)]
        out = np.empty(nps)
        with ThreadPoolExecutor(self.nthreads) as ex:
            for (s0, s1), r in zip(
                blocks, ex.map(lambda b: self._far_block(b[0], b[1], q), blocks)
            ):
                out[s0:s1] = r
        if self.nearA is not None:
            cen = self.treeA.cen
            m = afmm.multipoles(cen[self.boxA], self.pos, q)
            phi = self.fmmA.leaf_sum(self.boxA, m)
            psi = self.fmmA.run(phi)
            out += afmm.evaluate(cen[self.boxA], self.pos, psi[self.boxA])
        return out + self.corr @ q + self.diag * q

    def solve(self, y, x0=None, rtol=1e-12, maxit=1000):
        """A x = y by preconditioned conjugate gradients (A symmetric positive definite); with the
        multipole far field A is not symmetric, then by BiCGSTAB."""
        if self.nearA is not None:
            return self._solve_ns(y, x0, rtol, maxit)
        x = np.zeros_like(y) if x0 is None else x0.copy()
        r = y - self.matvec(x) if x0 is not None else y.copy()
        ny = float(np.linalg.norm(y)) or 1.0
        zv = self._prec(r)
        p = zv.copy()
        rz = float(r @ zv)
        for it in range(maxit):
            if float(np.linalg.norm(r)) <= rtol * ny:
                break
            ap = self.matvec(p)
            alpha = rz / float(p @ ap)
            x += alpha * p
            r -= alpha * ap
            zv = self._prec(r)
            rz_new = float(r @ zv)
            p = zv + (rz_new / rz) * p
            rz = rz_new
        self.log(
            "   cosmo cg %d its, residual %.2e" % (it, float(np.linalg.norm(r)) / ny)
        )
        return x

    def _solve_ns(self, y, x0, rtol, maxit):
        from scipy.sparse.linalg import LinearOperator, bicgstab

        n = self.nps
        A = LinearOperator((n, n), matvec=self.matvec, dtype=float)
        M = LinearOperator((n, n), matvec=self._prec, dtype=float)
        count = [0]

        def cb(xk):
            count[0] += 1

        x, info = bicgstab(
            A, y, x0=x0, rtol=rtol, atol=0.0, maxiter=maxit, M=M, callback=cb
        )
        res = float(np.linalg.norm(y - self.matvec(x))) / (
            float(np.linalg.norm(y)) or 1.0
        )
        self.log(
            "   cosmo bicgstab %d its, residual %.2e (info %d)" % (count[0], res, info)
        )
        return x

    # ------------------------------------------------------------------ B
    @staticmethod
    def _chunk(e):
        """atoms per block so that one B block stays near 240 rows x nps"""
        return max(1, 240 // (e.natorb * (e.natorb + 1) // 2))

    def _chunks(self, ats, size=24):
        return [ats[i : i + size] for i in range(0, len(ats), size)]

    def _bt_mono(self, tore):
        """B^T qnuc for nuclear charges (only the s-s row)."""
        out = np.zeros(self.nps)
        for e, ats, *_ in self.groups:
            for ch in self._chunks(ats, 256):
                d = self.pos[None, :, :] - self.coord[ch][:, None, :]
                rm1 = 1.0 / np.sqrt(np.einsum("ijk,ijk->ij", d, d))
                if self.near is not None:
                    rm1[~self.near[np.ix_(self.leaf_atom[ch], self.leaf_seg)]] = 0.0
                out += tore[ch] @ rm1
        if self.near is not None:
            out += self._far_seg(np.asarray(tore, float))
        return out

    def _block(self, e, ch):
        d = self.pos[None, :, :] - self.coord[ch][:, None, :]
        blk = _bblock(e, d[..., 0], d[..., 1], d[..., 2])  # (ntri, na, nps)
        if self.near is not None:
            far = ~self.near[np.ix_(self.leaf_atom[ch], self.leaf_seg)]
            for t in range(blk.shape[0]):
                blk[t][far] = 0.0
        return blk

    def _far_seg(self, qatom):
        """FMM potential on the segments of atomic charges qatom (far pairs only)."""
        cen = self.tree.cen
        m = afmm.multipoles(cen[self.box_atom], self.coord, qatom)
        phi = self.fmm.leaf_sum(self.box_atom, m)
        psi = self.fmm.run(phi)
        return afmm.evaluate(cen[self.box_seg], self.pos, psi[self.box_seg])

    def _far_atom(self, qseg):
        """FMM potential at the atoms of segment charges qseg (far pairs only)."""
        cen = self.tree.cen
        m = afmm.multipoles(cen[self.box_seg], self.pos, qseg)
        phi = self.fmm.leaf_sum(self.box_seg, m)
        psi = self.fmm.run(phi)
        return afmm.evaluate(cen[self.box_atom], self.coord, psi[self.box_atom])

    def bt(self, qden_by_group):
        """phi = B^T qden; qden_by_group: list of (natoms, ntri) arrays."""

        def work(args):
            e, ch, qd = args
            blk = self._block(e, ch)
            return np.einsum("tas,at->s", blk, qd, optimize=True)

        tasks = []
        for (e, ats, *_), qd in zip(self.groups, qden_by_group):
            m = self._chunk(e)
            for s in range(0, len(ats), m):
                tasks.append((e, ats[s : s + m], qd[s : s + m]))
        out = np.zeros(self.nps)
        with ThreadPoolExecutor(self.nthreads) as ex:
            for r in ex.map(work, tasks):
                out += r
        if self.near is not None:
            qatom = np.zeros(len(self.coord))
            for (e, ats, *_), qd in zip(self.groups, qden_by_group):
                rows = [t for t in _DIAG_ROWS if t < qd.shape[1]]
                qatom[ats] = qd[:, rows].sum(axis=1)
            out += self._far_seg(qatom)
        return out

    def b(self, q):
        """v = B q, returned per group as (natoms, ntri)."""

        def work(args):
            e, ch = args
            blk = self._block(e, ch)
            return np.einsum("tas,s->at", blk, q, optimize=True)

        res = []
        with ThreadPoolExecutor(self.nthreads) as ex:
            for e, ats, *_ in self.groups:
                m = self._chunk(e)
                parts = list(
                    ex.map(work, [(e, ats[s : s + m]) for s in range(0, len(ats), m)])
                )
                res.append(np.concatenate(parts, axis=0))
        if self.near is not None:
            pot = self._far_atom(q)
            for (e, ats, *_), v in zip(self.groups, res):
                rows = [t for t in _DIAG_ROWS if t < v.shape[1]]
                v[:, rows] += pot[ats][:, None]
        return res

    def energy_correction(self, Ptot):
        """With the multipole coupling, the potential on the segments (B side) and the potential
        at the atoms (Fock side) are not transposes of each other, and A is not symmetric.  The
        SCF energy of the solver assumes neither; the original's energy is E_gas + fcon/2 * qsc . phi
        with phi from the B side.  Returns the difference (eV) for the total density Ptot; zero
        without multipoles."""
        if self.near is None and self.nearA is None:
            return 0.0
        qd = [gden[None, :] * Ptot[pjk] for (e, ats, gden, pjk, pkj) in self.groups]
        phi_el = self.bt(qd)
        q_el = self.solve(-self.fepsi * phi_el, x0=self.x_last, rtol=1e-10)
        phin = self._phin

        def contract(x):  # x . phi_el' (Fock side)
            v = self.b(x)
            return float(
                sum(
                    np.sum(gden[None, :] * Ptot[pjk] * vg)
                    for (e, ats, gden, pjk, pkj), vg in zip(self.groups, v)
                )
            )

        f = self.fcon
        ours = (
            f * contract(self.q_nuc)
            + 0.5 * f * contract(q_el)
            + 0.5 * f * float(self.q_nuc @ phin)
        )
        qt = self.q_nuc + q_el
        moz = 0.5 * f * float(qt @ (phin + phi_el))
        self.log("cosmo energy (B-side form) - (SCF form): %.6f eV" % (moz - ours))
        return moz - ours

    # ------------------------------------------------------------------ SCF hooks
    def add_to_h(self, H):
        """ADDHCR: subtract fcon * B q_nuc on the atom-diagonal blocks (pattern storage)."""
        v = self.b(self.q_nuc)
        for (e, ats, gden, pjk, pkj), vg in zip(self.groups, v):
            w = self.fcon * vg
            H[pjk] -= w
            off = pjk != pkj
            H[pkj[off]] -= w[off]

    def fock(self, Ptot):
        """ADDFCK in pattern storage for the total density Ptot."""
        qd = [gden[None, :] * Ptot[pjk] for (e, ats, gden, pjk, pkj) in self.groups]
        phi = self.bt(qd)
        y = -self.fepsi * phi
        x0 = self.x_last
        qsc = self.solve(y, x0=x0, rtol=self.rtol)
        self.x_last = qsc
        v = self.b(qsc)
        G = np.zeros_like(Ptot)
        for (e, ats, gden, pjk, pkj), vg in zip(self.groups, v):
            w = -self.fcon * vg
            G[pjk] = w
            G[pkj] = w
        return G
