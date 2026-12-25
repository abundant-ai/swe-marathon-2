"""Adaptive fast multipole method of the original's protein-size COSMO (afmm_C.F90), p = 3.

The original evaluates the interaction between distant atoms and surface segments of a large
system with this expansion instead of exact sums, and its result carries the expansion error; the
port therefore reproduces the same tree, the same interaction lists and the same truncated
translations.  Expansions are kept as complex arrays e[n, p + m] (n = 0..P, m = -n..n).
"""

import math

import numpy as np

P = 3
SMALL = 1.0e-3
_NM = [(n, m) for n in range(P + 1) for m in range(-n, n + 1)]  # all (n, m), |m| <= n
_POS = [(n, m) for n in range(P + 1) for m in range(0, n + 1)]  # m >= 0


def _tables():
    fact = [1.0, 1.0]
    t = 1.0
    for i in range(2, 2 * P + 1):
        t *= i
        fact.append(t)
    y = np.zeros((2 * P + 1, P + 1))
    y[P, 0] = 1.0
    for i in range(1, P + 1):
        for j in range(0, i + 1):
            v = math.sqrt(fact[i - j] / fact[i + j])
            y[P + j, i] = v
            y[P - j, i] = v
    a = np.zeros((2 * P + 1, P + 1))
    a[P, 0] = 1.0
    t = 1.0
    for i in range(1, P + 1):
        t = -t
        for j in range(-i, i + 1):
            a[P + j, i] = t / math.sqrt(fact[i - j] * fact[i + j])
    return y, a


YN, AMN = _tables()


def legendre(x):
    """GET_LEGENDRE for arrays: pmn[k, P + m, n] (associated Legendre with its sign convention);
    x is clipped to [-1, 1] as in the original."""
    x = np.asarray(x, float)
    x2 = x * x
    out = x2 >= 1.0
    x = np.where(out, np.where(x > 0, 1.0, -1.0), x)
    x2 = np.where(out, 1.0, x2)
    t = np.where(out, 0.0, np.sqrt(np.where(out, 0.0, 1.0 - x2)))
    pm = np.zeros(x.shape + (2 * P + 1, P + 1))
    pm[..., P, 0] = 1.0
    pm[..., P, 1] = x
    pm[..., P + 1, 1] = -t
    pm[..., P, 2] = 0.5 * (3.0 * x2 - 1.0)
    pm[..., P + 1, 2] = -3.0 * x * t
    pm[..., P + 2, 2] = 3.0 * t * t
    s = pm[..., P + 2, 2].copy()
    for n in range(3, P + 1):
        s = s * (2 * n - 1) * t
        pm[..., P + n, n] = s * (-1) ** n
    for n in range(3, P + 1):
        for m in range(n - 1, -1, -1):
            s = 1.0 / float(n - m)
            s1 = x * (2 * n - 1) * pm[..., P + m, n - 1]
            if m <= n - 2:
                s1 = s1 - (n + m - 1) * pm[..., P + m, n - 2]
            pm[..., P + m, n] = s1 * s
    for n in range(1, P + 1):
        for m in range(1, n + 1):
            pm[..., P - m, n] = pm[..., P + m, n]
    return pm


def _sph(dx, dy, dz, special=False):
    r = np.sqrt(dx**2 + dy**2 + dz**2)
    cos_t = dz / r
    phi = np.arctan2(dy, dx)
    if special:
        phi = np.where((np.abs(dx) < 1.0e-6) & (np.abs(dy) < 1.0e-6), 0.0, phi)
    return r, cos_t, phi


def _ipow(m):
    return (0, 1, 0, -1)[m % 4] * 1j if m % 2 else (1, 0, -1, 0)[m % 4]


class Tree:
    """DIVIDE_BOX for a point set (min_d: smallest box edge, min_p: points per undivided box)."""

    def __init__(self, coord, min_d, min_p):
        coord = np.asarray(coord, float)
        n = len(coord)
        xmax = xmin = coord[0, 0]
        ymax = ymin = coord[0, 1]
        zmax = zmin = coord[0, 2]
        for i in range(1, n):
            x, y, z = coord[i]
            if xmax < x:
                xmax = x
            elif xmin > x:
                xmin = x
            if ymax < y:
                ymax = y
            elif ymin > y:
                ymin = y
            if zmax < z:
                zmax = z
            elif zmin > z:
                zmin = z
        t = max(xmax - xmin, ymax - ymin, zmax - zmin)
        c0 = ((xmax + xmin) / 2, (ymax + ymin) / 2, (zmax + zmin) / 2)
        t = t / 2
        max_lev = int(
            min(
                math.log(t / min_d) / math.log(2.0) + 1.0,
                math.log(n / float(min_p)) / math.log(8.0) + 2.0,
            )
        )
        max_lev = max(max_lev, 3)
        self.level, self.center, self.members, self.children, self.parent = (
            [],
            [],
            [],
            [],
            [],
        )

        def split(parent, lev, c, d, mem):
            kids = []
            for sx, mx in (
                (-1, mem[coord[mem, 0] < c[0]]),
                (1, mem[~(coord[mem, 0] < c[0])]),
            ):
                if not len(mx):
                    continue
                for sy, my in (
                    (-1, mx[coord[mx, 1] < c[1]]),
                    (1, mx[~(coord[mx, 1] < c[1])]),
                ):
                    if not len(my):
                        continue
                    for sz, mz in (
                        (-1, my[coord[my, 2] < c[2]]),
                        (1, my[~(coord[my, 2] < c[2])]),
                    ):
                        if not len(mz):
                            continue
                        self.level.append(lev)
                        self.center.append(
                            (c[0] + sx * d, c[1] + sy * d, c[2] + sz * d)
                        )
                        self.members.append(mz)
                        self.children.append([])
                        self.parent.append(parent)
                        kids.append(len(self.level) - 1)
            return kids

        starts = [0]
        split(-1, 1, c0, t * 0.5, np.arange(n))
        dsize = [t]
        starts.append(len(self.level))
        for i in range(1, max_lev):
            division = False
            t = t / 2
            for j in range(starts[i - 1], starts[i]):
                if len(self.members[j]) > min_p:
                    self.children[j] = split(
                        j, i + 1, self.center[j], t * 0.5, self.members[j]
                    )
                    division = True
            if not division:
                break
            dsize.append(t)
            starts.append(len(self.level))
        self.nlev = len(dsize)
        self.dsize = dsize
        self.starts = starts
        self.nbox = len(self.level)
        cen = np.array(self.center)
        self.cen = cen
        # L1 (touching boxes of the same level) and L2 (interaction lists)
        self.l1 = [[] for _ in range(self.nbox)]
        for lv in range(self.nlev):
            tt = dsize[lv] + SMALL
            idx = np.arange(starts[lv], starts[lv + 1])
            for j in idx:
                dd = np.abs(cen[idx] - cen[j])
                for k in idx[(dd[:, 0] < tt) & (dd[:, 1] < tt) & (dd[:, 2] < tt)]:
                    if k == j:
                        continue
                    if self.children[j] or j > k or self.children[k]:
                        self.l1[j].append(int(k))
        self.l2 = [[] for _ in range(self.nbox)]
        for i in range(starts[1], self.nbox):
            tt = dsize[self.level[i] - 1] + SMALL
            for j0 in self.l1[self.parent[i]]:
                for i1 in self.children[j0]:
                    dd = np.abs(cen[i] - cen[i1])
                    if not (dd[0] < tt and dd[1] < tt and dd[2] < tt):
                        self.l2[i].append(i1)
        self.leaves = [j for j in range(self.nbox) if not self.children[j]]
        self.leaf_of = np.empty(n, dtype=np.int64)
        for j in self.leaves:
            self.leaf_of[self.members[j]] = j

    def subtree(self, j):
        if not self.children[j]:
            return [j]
        out = []
        for c in self.children[j]:
            out += self.subtree(c)
        return out

    def direct_pairs(self):
        """Leaf pairs (a, b) whose points interact directly (both directions, a == b included)."""
        pairs = set()
        for j in self.leaves:
            pairs.add((j, j))
            for k in self.l1[j]:
                for lk in self.subtree(k):
                    pairs.add((j, lk))
                    pairs.add((lk, j))
        return pairs


# ---------------------------------------------------------------------------- translations
def _m2m(dx, dy, dz):
    """child multipole -> parent multipole (AFMM_STEP2), offset = child - parent; returns
    T[16 out (all n, m; m < 0 filled by conjugation later), 16 in]."""
    r, ct, ph = _sph(dx, dy, dz)
    pm = legendre(ct)
    T = np.zeros((len(_NM), len(_NM)), complex)
    ix = {nm: k for k, nm in enumerate(_NM)}
    for n1, m1 in _POS:
        for n2 in range(0, n1 + 1):
            for m2 in range(-n2, n2 + 1):
                if abs(m1 - m2) > n1 - n2:
                    continue
                m = abs(m1) - abs(m2) - abs(m1 - m2)
                tt = (
                    AMN[P + m2, n2]
                    * AMN[P + m1 - m2, n1 - n2]
                    / AMN[P + m1, n1]
                    * r**n2
                    * YN[P - m2, n2]
                    * pm[P - m2, n2]
                )
                T[ix[(n1, m1)], ix[(n1 - n2, m1 - m2)]] += (
                    tt * np.exp(complex(0, -m2 * ph)) * _ipow(m)
                )
    return T


def _m2l(dx, dy, dz):
    """source multipole -> target local (AFMM_STEP35 first part), offset = source - target."""
    r, ct, ph = _sph(dx, dy, dz, special=True)
    pm = legendre(ct)
    T = np.zeros((len(_NM), len(_NM)), complex)
    ix = {nm: k for k, nm in enumerate(_NM)}
    for n1, m1 in _POS:
        for n2 in range(0, P + 1):
            if n1 + n2 > P:
                continue
            for m2 in range(-n2, n2 + 1):
                if abs(m2 - m1) > n1 + n2:
                    continue
                m = abs(m1 - m2) - abs(m1) - abs(m2)
                tt = (
                    AMN[P + m2, n2]
                    * AMN[P + m1, n1]
                    / (AMN[P + m2 - m1, n1 + n2] * r ** (n1 + n2 + 1))
                    * YN[P + m2 - m1, n1 + n2]
                    * pm[P + m2 - m1, n1 + n2]
                    / (-1) ** n2
                )
                T[ix[(n1, m1)], ix[(n2, m2)]] += (
                    tt * np.exp(complex(0, (m2 - m1) * ph)) * _ipow(m)
                )
    return T


def _l2l(dx, dy, dz):
    """parent local -> child local (AFMM_STEP35 second part), offset = parent - child; all m."""
    r, ct, ph = _sph(dx, dy, dz)
    pm = legendre(ct)
    T = np.zeros((len(_NM), len(_NM)), complex)
    ix = {nm: k for k, nm in enumerate(_NM)}
    for n1, m1 in _NM:
        for n2 in range(n1, P + 1):
            for m2 in range(-n2, n2 + 1):
                if abs(m2 - m1) > n2 - n1:
                    continue
                m = abs(m2) - abs(m2 - m1) - abs(m1)
                tt = (
                    AMN[P + m2 - m1, n2 - n1]
                    * AMN[P + m1, n1]
                    / AMN[P + m2, n2]
                    * r ** (n2 - n1)
                    * YN[P + m2 - m1, n2 - n1]
                    * pm[P + m2 - m1, n2 - n1]
                    / (-1) ** (n2 + n1)
                )
                T[ix[(n1, m1)], ix[(n2, m2)]] += (
                    tt * np.exp(complex(0, (m2 - m1) * ph)) * _ipow(m)
                )
    return T


_NEG = [k for k, (n, m) in enumerate(_NM) if m < 0]
_NEG_SRC = [_NM.index((n, -m)) for (n, m) in _NM if m < 0]


def _conj_fill(e):
    e[..., _NEG] = np.conj(e[..., _NEG_SRC])
    return e


def multipoles(centers, pts, q):
    """NORMAL_MULTIPOLES: expansion about centers[k] of charges q[k] at pts[k] (rows summed by
    the caller); returns (npts, 16)."""
    dx = pts[:, 0] - centers[:, 0]
    dy = pts[:, 1] - centers[:, 1]
    dz = pts[:, 2] - centers[:, 2]
    r, ct, ph = _sph(dx, dy, dz)
    pm = legendre(ct)
    out = np.zeros((len(q), len(_NM)), complex)
    for k, (n, m) in enumerate(_NM):
        if m < 0:
            continue
        out[:, k] = np.exp(-1j * m * ph) * (YN[P - m, n] * pm[:, P - m, n] * r**n * q)
    return _conj_fill(out)


def evaluate(centers, pts, psi):
    """*_MULT_INT: value of local expansions psi (npts, 16) about centers at pts."""
    dx = pts[:, 0] - centers[:, 0]
    dy = pts[:, 1] - centers[:, 1]
    dz = pts[:, 2] - centers[:, 2]
    d, ct, ph = _sph(dx, dy, dz)
    pm = legendre(ct)
    t = np.zeros(len(pts))
    ix = {nm: k for k, nm in enumerate(_NM)}
    for j in range(P + 1):
        tc = np.zeros(len(pts), complex)
        for k in range(1, j + 1):
            tc = tc + YN[P + k, j] * pm[:, P + k, j] * d**j * psi[
                :, ix[(j, k)]
            ] * np.exp(1j * k * ph)
        t = t + 2.0 * tc.real + pm[:, P, j] * d**j * psi[:, ix[(j, 0)]].real
    return t


class FMM:
    """Far-field operator on a Tree: given leaf multipoles (nbox, 16), returns leaf locals."""

    def __init__(self, tree):
        self.tree = tree
        cen = tree.cen
        self._m2m = []  # (child, parent, T)
        cache = {}
        for i in range(tree.nlev - 1, 1, -1):  # parents at level i (1-based)
            for j in range(tree.starts[i - 1], tree.starts[i]):
                for c in tree.children[j]:
                    off = cen[c] - cen[j]
                    key = ("m2m", i, tuple(np.round(off / tree.dsize[i - 1], 6)))
                    if key not in cache:
                        cache[key] = _m2m(*off)
                    self._m2m.append((c, j, cache[key]))
        self._m2l = []
        for i in range(tree.starts[1], tree.nbox):
            for j in tree.l2[i]:
                off = cen[i] - cen[j]
                key = (
                    "m2l",
                    tree.level[i],
                    tuple(np.round(off / tree.dsize[tree.level[i] - 1], 6)),
                )
                if key not in cache:
                    cache[key] = _m2l(*off)
                self._m2l.append((i, j, cache[key]))
        self._l2l = []
        for i in range(tree.starts[1], tree.nbox):
            for j in tree.children[i]:
                off = cen[i] - cen[j]
                key = (
                    "l2l",
                    tree.level[i],
                    tuple(np.round(off / tree.dsize[tree.level[i] - 1], 6)),
                )
                if key not in cache:
                    cache[key] = _l2l(*off)
                self._l2l.append((i, j, cache[key]))
        self._group()

    def _group(self):
        import scipy.sparse as sp

        nbox = self.tree.nbox

        def stage(lst):
            """One translation stage: per distinct operator the source and target boxes, and a
            sparse matrix that sums the per-pair results into the target boxes."""
            by = {}
            for a, b, T in lst:
                by.setdefault(id(T), (T, [], []))
                by[id(T)][1].append(a)
                by[id(T)][2].append(b)
            groups, tgt = [], []
            k = 0
            for T, a, b in by.values():
                groups.append((T.T.copy(), np.array(a), k, k + len(a)))
                tgt += b
                k += len(a)
            S = sp.csr_matrix(
                (np.ones(k), (np.array(tgt, dtype=np.int64), np.arange(k))),
                shape=(nbox, k),
            )
            targets = np.array(sorted(set(tgt)), dtype=np.int64)
            return groups, S, targets, k

        # M2M level by level (bottom up), L2L top down
        lev = self.tree.level
        self.m2m_steps = [
            stage([x for x in self._m2m if lev[x[1]] == lv])
            for lv in range(self.tree.nlev - 1, 1, -1)
        ]
        self.m2l_stage = stage(self._m2l)
        self.l2l_steps = [
            stage([x for x in self._l2l if lev[x[0]] == lv])
            for lv in range(2, self.tree.nlev)
        ]

    @staticmethod
    def _apply(stage, src):
        groups, S, _, k = stage
        out = np.empty((k, src.shape[1]), complex)
        for TT, a, k0, k1 in groups:
            out[k0:k1] = src[a] @ TT
        return S @ out

    def run(self, phi):
        """phi: (nbox, 16) multipoles, non-zero on leaves; returns psi (nbox, 16)."""
        phi = phi.copy()
        for st in self.m2m_steps:
            if st[3]:
                phi += self._apply(st, phi)
                pl = st[2]
                phi[pl] = _conj_fill(phi[pl])
        psi = (
            _conj_fill(self._apply(self.m2l_stage, phi))
            if self.m2l_stage[3]
            else np.zeros_like(phi)
        )
        for st in self.l2l_steps:
            if st[3]:
                psi += self._apply(st, psi)
        return psi

    def leaf_sum(self, box, m):
        """phi of the boxes from per-point expansions m about their leaf boxes."""
        import scipy.sparse as sp

        cache = self.__dict__.setdefault("_leaf_S", {})
        key = (id(box), len(box))
        if key not in cache:
            n = len(box)
            cache[key] = (
                box,
                sp.csr_matrix(
                    (np.ones(n), (box, np.arange(n))), shape=(self.tree.nbox, n)
                ),
            )
        return cache[key][1] @ m
