"""Reference twin: a verbatim copy of the true bench (author oracle, not an inferred solution).

The model code below is common/stopdp.py and the parameter vector is common/truth.py's TRUE, both
copied from the author's ground truth by scripts/sync_common.py. Nothing here was measured from
the footage. Regenerate with `python scripts/sync_common.py`; do not edit by hand.
"""

"""Compound double pendulum with joint friction and a rigid elbow end stop (model FORM only, no values).

Relative angles (q1 upper link from straight down, q2 lower link relative to upper), lower-link
inertia about the elbow scaled to 1:

  M(q2) qdd + h(q, qd) + g(q) + tau_fric(qd) = [0, F2]
  M11 = a + 1 + 2 b cos q2, M12 = 1 + b cos q2, M22 = 1
  tau_fric_i = v_i w_i + f_i tanh(w_i / EPS)

The elbow carries a bumper on the upper link that stops the lower link at q2 = qhi (> 0) and
q2 = qlo (< 0).  An impact is an impulse on the q2 coordinate only (the bumper is internal to the
mechanism), so the momentum conjugate to q1, p1 = M11 w1 + M12 w2, is conserved and
w2+ = -e w2-  (Newton restitution on the relative rate).
An impact slower than VLOCK rad/s is plastic: the lower link then rests on the bumper (q2 fixed,
w2 = 0) while the bumper force F2 pushes (F2 <= 0 at qhi, >= 0 at qlo), and leaves when it would
have to pull.  Everything else is free motion.

Integration: RK4, dt = 1/240 s, 8 substeps per 30 fps frame (as in v1).  Events (stop crossing,
release) are located inside a substep by bisection (NBIS halvings) on the RK4 step length, the
transition is applied, and the rest of the substep is integrated in the new mode.  A crossing that
enters and leaves the stop within one substep is caught with a cubic Hermite check.  The code is
branch-free per element and fully deterministic.

P = (a, b, d1, d2, v1, v2, f1, f2, qhi, qlo, e); each entry a scalar or an array broadcastable to
the batch.  A stop can be disabled with qhi = +inf / qlo = -inf.
"""

import numpy as np

DT = 1 / 240.0
FPS = 30
SUB = 8
EPS = 0.05
VLOCK = 0.1
NBIS = 56
PNAMES = ["a", "b", "d1", "d2", "v1", "v2", "f1", "f2", "qhi", "qlo", "e"]


def _acc_free(q1, q2, w1, w2, P):
    a, b, d1, d2, v1, v2, f1, f2 = P[:8]
    c2, s2 = np.cos(q2), np.sin(q2)
    s12 = np.sin(q1 + q2)
    m11 = a + 1 + 2 * b * c2
    m12 = 1 + b * c2
    r1 = (
        b * s2 * (2 * w1 * w2 + w2 * w2)
        - d1 * np.sin(q1)
        - d2 * s12
        - v1 * w1
        - f1 * np.tanh(w1 / EPS)
    )
    r2 = -b * s2 * w1 * w1 - d2 * s12 - v2 * w2 - f2 * np.tanh(w2 / EPS)
    det = m11 - m12 * m12
    return (r1 - m12 * r2) / det, (m11 * r2 - m12 * r1) / det


def _acc_lock(q1, q2, w1, P):
    """Locked on the bumper (q2 const, w2 = 0): returns (q1'', F2)."""
    a, b, d1, d2, v1, _, f1, _ = P[:8]
    c2, s2 = np.cos(q2), np.sin(q2)
    s12 = np.sin(q1 + q2)
    m11 = a + 1 + 2 * b * c2
    m12 = 1 + b * c2
    a1 = -(d1 * np.sin(q1) + d2 * s12 + v1 * w1 + f1 * np.tanh(w1 / EPS)) / m11
    F2 = m12 * a1 + b * s2 * w1 * w1 + d2 * s12
    return a1, F2


def _rk4_free(q1, q2, w1, w2, h, P):
    h2 = h / 2
    a1, a2 = _acc_free(q1, q2, w1, w2, P)
    b1, b2 = _acc_free(q1 + h2 * w1, q2 + h2 * w2, w1 + h2 * a1, w2 + h2 * a2, P)
    c1, c2 = _acc_free(
        q1 + h2 * (w1 + h2 * a1),
        q2 + h2 * (w2 + h2 * a2),
        w1 + h2 * b1,
        w2 + h2 * b2,
        P,
    )
    d1, d2 = _acc_free(
        q1 + h * (w1 + h2 * b1), q2 + h * (w2 + h2 * b2), w1 + h * c1, w2 + h * c2, P
    )
    h6 = h / 6
    return (
        q1 + h6 * (w1 + 2 * (w1 + h2 * a1) + 2 * (w1 + h2 * b1) + (w1 + h * c1)),
        q2 + h6 * (w2 + 2 * (w2 + h2 * a2) + 2 * (w2 + h2 * b2) + (w2 + h * c2)),
        w1 + h6 * (a1 + 2 * b1 + 2 * c1 + d1),
        w2 + h6 * (a2 + 2 * b2 + 2 * c2 + d2),
    )


def _rk4_lock(q1, q2, w1, h, P):
    h2 = h / 2
    a1, _ = _acc_lock(q1, q2, w1, P)
    b1, _ = _acc_lock(q1 + h2 * w1, q2, w1 + h2 * a1, P)
    c1, _ = _acc_lock(q1 + h2 * (w1 + h2 * a1), q2, w1 + h2 * b1, P)
    d1, _ = _acc_lock(q1 + h * (w1 + h2 * b1), q2, w1 + h * c1, P)
    h6 = h / 6
    return (
        q1 + h6 * (w1 + 2 * (w1 + h2 * a1) + 2 * (w1 + h2 * b1) + (w1 + h * c1)),
        w1 + h6 * (a1 + 2 * b1 + 2 * c1 + d1),
    )


def _sub(P, m):
    return tuple(p[m] for p in P)


def _hermite_peak(y0, m0, y1, m1, h, qhi, qlo):
    """Interior extremum of the cubic Hermite through (y0, m0), (y1, m1) on [0, h].
    Returns (tau, side) with side +1/-1 if the cubic passes a stop inside the step, else 0."""
    C = h * m0
    B = 3 * (y1 - y0) - 2 * h * m0 - h * m1
    A = 2 * (y0 - y1) + h * m0 + h * m1
    side = np.zeros(y0.shape, int)
    tau = np.full(y0.shape, h if np.ndim(h) == 0 else 0.0) * 0 + h
    # roots of 3A s^2 + 2B s + C
    qa, qb, qc = 3 * A, 2 * B, C
    disc = qb * qb - 4 * qa * qc
    ok = disc >= 0
    sq = np.sqrt(np.where(ok, disc, 0.0))
    for sgn in (-1.0, 1.0):
        with np.errstate(divide="ignore", invalid="ignore"):
            s = np.where(
                np.abs(qa) > 1e-300,
                (-qb + sgn * sq) / (2 * qa),
                -qc / np.where(qb == 0, 1, qb),
            )
        good = ok & (s > 0) & (s < 1)
        val = ((A * s + B) * s + C) * s + y0
        hit_hi = good & (val > qhi) & (side == 0)
        hit_lo = good & (val < qlo) & (side == 0)
        side = np.where(hit_hi, 1, np.where(hit_lo, -1, side))
        tau = np.where(hit_hi | hit_lo, s * h, tau)
    return tau, side


class Stats:
    def __init__(self):
        self.impacts = 0
        self.locks = 0
        self.releases = 0
        self.hermite = 0
        self.maxloop = 0


def _impact(q1, q2, w1, w2, side, P):
    """Apply the bumper impact at q2 = stop (side +1 upper, -1 lower). Returns new (w1, w2, mode)."""
    a, b = P[0], P[1]
    e = P[10]
    c2 = np.cos(q2)
    m11 = a + 1 + 2 * b * c2
    m12 = 1 + b * c2
    slow = np.abs(w2) < VLOCK
    w2p = np.where(slow, 0.0, -e * w2)
    w1p = w1 + (m12 / m11) * (w2 - w2p)
    # a plastic (slow) impact locks the link on the bumper unless the bumper would have to pull
    _, F2 = _acc_lock(q1, q2, w1p, P)
    lock = slow & (side * F2 <= 0)
    mode = np.where(lock, side, 0)
    return w1p, w2p, mode


def advance(x, mode, P, h_total, st=None):
    """Advance batch state x = [q1, q2, w1, w2] (each shape (N,)) with modes (N,) int by h_total.
    P entries shape (N,).  Returns new x, mode."""
    q1, q2, w1, w2 = [v.copy() for v in x]
    mode = mode.copy()
    rem = np.full(q1.shape, h_total)
    loops = 0
    while True:
        act = rem > 0
        if not act.any():
            break
        loops += 1
        last = loops > 8  # safety: finish without further events
        idx = np.nonzero(act)[0]
        h = rem[idx]
        Ps = _sub(P, idx)
        md = mode[idx]
        y1, y2, z1, z2 = q1[idx], q2[idx], w1[idx], w2[idx]
        # ---- free elements
        fr = md == 0
        nq1, nq2, nw1, nw2 = y1.copy(), y2.copy(), z1.copy(), z2.copy()
        tau = h.copy()
        ev_side = np.zeros(len(idx), int)  # +-1 stop crossing, +-2 release
        if fr.any():
            f = np.nonzero(fr)[0]
            Pf = _sub(Ps, f)
            e1, e2, e3, e4 = _rk4_free(y1[f], y2[f], z1[f], z2[f], h[f], Pf)
            side = np.where(e2 > Pf[8], 1, np.where(e2 < Pf[9], -1, 0))
            tb = h[f].copy()
            near = (side == 0) & (
                (np.abs(e2 - Pf[8]) < 0.05)
                | (np.abs(e2 - Pf[9]) < 0.05)
                | (np.abs(y2[f] - Pf[8]) < 0.05)
                | (np.abs(y2[f] - Pf[9]) < 0.05)
            )
            if near.any():
                n = np.nonzero(near)[0]
                th, sh = _hermite_peak(
                    y2[f][n], z2[f][n], e2[n], e4[n], h[f][n], Pf[8][n], Pf[9][n]
                )
                if (sh != 0).any():
                    k = n[sh != 0]
                    th = th[sh != 0]
                    sh = sh[sh != 0]
                    # confirm on the actual RK4 step of length th
                    Pk = _sub(Pf, k)
                    _, c2_, _, _ = _rk4_free(
                        y1[f][k], y2[f][k], z1[f][k], z2[f][k], th, Pk
                    )
                    conf = np.where(sh > 0, c2_ > Pk[8], c2_ < Pk[9])
                    side[k[conf]] = sh[conf]
                    tb[k[conf]] = th[conf]
                    if st is not None:
                        st.hermite += int(conf.sum())
            if last:
                side[:] = 0
            nq1[f], nq2[f], nw1[f], nw2[f] = e1, e2, e3, e4
            ev = np.nonzero(side != 0)[0]
            if len(ev):
                g = f[ev]
                Pe = _sub(Pf, ev)
                sd = side[ev]
                stop = np.where(sd > 0, Pe[8], Pe[9])
                lo = np.zeros(len(ev))
                hi = tb[ev]
                Y = (y1[g], y2[g], z1[g], z2[g])
                for _ in range(NBIS):
                    mid = 0.5 * (lo + hi)
                    _, m2, _, _ = _rk4_free(*Y, mid, Pe)
                    beyond = np.where(sd > 0, m2 > stop, m2 < stop)
                    hi = np.where(beyond, mid, hi)
                    lo = np.where(beyond, lo, mid)
                r1, _, r3, r4 = _rk4_free(*Y, hi, Pe)
                nq1[g], nq2[g], nw1[g], nw2[g] = r1, stop, r3, r4
                tau[g] = hi
                ev_side[g] = sd
        # ---- locked elements
        lk = md != 0
        if lk.any():
            l = np.nonzero(lk)[0]
            Pl = _sub(Ps, l)
            e1, e3 = _rk4_lock(y1[l], y2[l], z1[l], h[l], Pl)
            _, F2 = _acc_lock(e1, y2[l], e3, Pl)
            rel = (md[l] * F2 > 0) & (not last)
            nq1[l], nq2[l], nw1[l], nw2[l] = e1, y2[l], e3, 0.0
            ev = np.nonzero(rel)[0]
            if len(ev):
                g = l[ev]
                Pe = _sub(Pl, ev)
                sd = md[g]
                lo = np.zeros(len(ev))
                hi = h[g].copy()
                for _ in range(NBIS):
                    mid = 0.5 * (lo + hi)
                    m1, m3 = _rk4_lock(y1[g], y2[g], z1[g], mid, Pe)
                    _, Fm = _acc_lock(m1, y2[g], m3, Pe)
                    out = sd * Fm > 0
                    hi = np.where(out, mid, hi)
                    lo = np.where(out, lo, mid)
                r1, r3 = _rk4_lock(y1[g], y2[g], z1[g], hi, Pe)
                nq1[g], nw1[g] = r1, r3
                tau[g] = hi
                ev_side[g] = 2 * sd
        # ---- transitions
        imp = np.abs(ev_side) == 1
        if imp.any():
            k = np.nonzero(imp)[0]
            Pk = _sub(Ps, k)
            a_, b_, m_ = _impact(nq1[k], nq2[k], nw1[k], nw2[k], ev_side[k], Pk)
            nw1[k], nw2[k] = a_, b_
            md[k] = m_
            if st is not None:
                st.impacts += len(k)
                st.locks += int((m_ != 0).sum())
        relz = np.abs(ev_side) == 2
        if relz.any():
            md[relz] = 0
            if st is not None:
                st.releases += int(relz.sum())
        q1[idx], q2[idx], w1[idx], w2[idx] = nq1, nq2, nw1, nw2
        mode[idx] = md
        rem[idx] = np.where(ev_side != 0, h - tau, 0.0)
        rem[idx] = np.where(rem[idx] < 1e-15, 0.0, rem[idx])
    if st is not None:
        st.maxloop = max(st.maxloop, loops)
    return [q1, q2, w1, w2], mode


def project(x, P, st=None):
    """Initial-state projection: a q2 beyond a stop is put on it; an outward rate there is treated
    as an impact at t = 0."""
    q1, q2, w1, w2 = [np.array(v, float).copy() for v in x]
    qhi, qlo = P[8], P[9]
    side = np.where(q2 >= qhi, 1, np.where(q2 <= qlo, -1, 0))
    q2 = np.clip(q2, qlo, qhi)
    mode = np.zeros(q1.shape, int)
    out = (side != 0) & (side * w2 > 0)
    if out.any():
        k = np.nonzero(out)[0]
        a_, b_, m_ = _impact(q1[k], q2[k], w1[k], w2[k], side[k], _sub(P, k))
        w1[k], w2[k], mode[k] = a_, b_, m_
        if st is not None:
            st.impacts += len(k)
    return [q1, q2, w1, w2], mode


def broadcast_params(P, n):
    return tuple(np.broadcast_to(np.asarray(p, float), (n,)).copy() for p in P)


def simulate(q0, w0, P, nframes, st=None, return_state=False):
    """q0, w0: (n, 2). Returns angles (n, nframes, 2) at 30 fps, frame 0 = projected q0."""
    q0 = np.asarray(q0, float)
    w0 = np.asarray(w0, float)
    n = q0.shape[0]
    Pb = broadcast_params(P, n)
    x, mode = project([q0[:, 0], q0[:, 1], w0[:, 0], w0[:, 1]], Pb, st)
    out = np.empty((n, nframes, 2))
    out[:, 0, 0], out[:, 0, 1] = x[0], x[1]
    for k in range(1, nframes):
        for _ in range(SUB):
            x, mode = advance(x, mode, Pb, DT, st)
        out[:, k, 0], out[:, k, 1] = x[0], x[1]
    if return_state:
        return out, np.stack(x, -1), mode
    return out


def tip(q, L1=1.0, L2=0.8):
    x = L1 * np.sin(q[..., 0]) + L2 * np.sin(q[..., 0] + q[..., 1])
    y = -L1 * np.cos(q[..., 0]) - L2 * np.cos(q[..., 0] + q[..., 1])
    return np.stack([x, y], -1)


P_TRUE = (2.6, 0.9, 30.0, 9.0, 0.05, 0.03, 0.15, 0.08, 2.3, -2.15, 0.6)


def predict(q0, w0, T):
    q0 = np.asarray(q0, dtype=float).reshape(-1, 2)
    w0 = np.asarray(w0, dtype=float).reshape(-1, 2)
    out = simulate(q0, w0, P_TRUE, round(T * FPS))
    return (out + np.pi) % (2 * np.pi) - np.pi
