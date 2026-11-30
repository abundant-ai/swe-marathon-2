"""Reference solution. The lab's lost operator ("staggered spectral continual backprop", v3). PRIVATE.

This file is the ground truth the verifier replays and the oracle ships. It must never be
copied into the agent's image.

Per hidden layer i (0 .. depth-1), with W_in = net.W[i], W_next = net.W[i+1]:

every call to observe(acts), for every unit j of layer i (f_j is the value stored before
this call):
    c_j   = mean_batch |h_j - f_j| * sum_k |W_next[k, j]| / sum_k |W_in[j, k]|
    u_j  <- BETA_U * u_j + (1 - BETA_U) * c_j              (score)
    f_j  <- BETA_F * f_j + (1 - BETA_F) * mean_batch h_j   (mean activation)
    dormant_j = h_j == 0 on every row of this batch
    age_j += 1

every call to step(): t += 1, and layer i fires when t % K == (i * K) // depth.
When layer i fires (settled_i is False until the layer has replaced as many units as it is
wide, and the switch takes effect from the layer's next event):
    rate_i = rho_i / 2 if settled_i else rho_i,  rho_i = RHO0 + RHO1 * i / (depth - 1)
    gain_i = CAPG / 2 if settled_i else CAPG
    eligible = units with age >= MATURITY
    carry_i += rate_i * len(eligible)
    n = floor(carry_i); carry_i -= n
    the n eligible units first by (not dormant, score u, index) are replaced:
        b_next += W_next[:, sel] @ f[sel]     (their average contribution moves into the next bias)
        W_next[:, sel] = 0
        W_in[sel, :] ~ U(-1/sqrt(fan_in), 1/sqrt(fan_in)), b_in[sel] = 0
        Adam first and second moments of those rows, bias entries and outgoing columns = 0
        u, f, age of those units = 0
    then W_in's singular values are capped rank by rank against the initial spectrum s0:
        s_r <- min(s_r, capv_r),  capv_r = s0_r * (1 + gain_i * (s0_r / s0_1) ** CAPP)
    cum_i += n; settled_i becomes True once cum_i >= width_i
The output layer is never clipped and never has units replaced.
"""

from __future__ import annotations

import math

import numpy as np


class Operator:
    K = 227
    MATURITY = 517
    BETA_U = 0.978137
    BETA_F = 0.993364
    RHO0 = 0.0597977
    RHO1 = 0.0902563
    CAPG = 0.45412
    CAPP = 2.1085

    def __init__(self, net, init, optimizer=None, seed: int = 0):
        self.net, self.opt = net, optimizer
        self.rng = np.random.default_rng(seed)
        self.depth = net.depth
        self.ref = [
            np.linalg.svd(np.asarray(init["W"][i]), compute_uv=False)
            for i in range(self.depth)
        ]
        widths = [net.W[i].shape[0] for i in range(self.depth)]
        self.width = widths
        self.u = [np.zeros(w) for w in widths]
        self.f = [np.zeros(w) for w in widths]
        self.age = [np.zeros(w, dtype=np.int64) for w in widths]
        self.dormant = [np.zeros(w, dtype=bool) for w in widths]
        self.carry = [0.0] * self.depth
        self.cum = [0] * self.depth
        self.settled = [False] * self.depth
        self.t = 0

    def rho(self, i: int) -> float:
        if self.depth == 1:
            return self.RHO0
        return self.RHO0 + self.RHO1 * i / (self.depth - 1)

    def rate(self, i: int) -> float:
        return self.rho(i) / 2 if self.settled[i] else self.rho(i)

    def gain(self, i: int) -> float:
        return self.CAPG / 2 if self.settled[i] else self.CAPG

    def cap(self, i: int) -> np.ndarray:
        r = self.ref[i]
        return r * (1.0 + self.gain(i) * (r / r[0]) ** self.CAPP)

    def fires(self, i: int, t: int) -> bool:
        return t % self.K == (i * self.K) // self.depth

    def observe(self, acts) -> None:
        bu, bf = self.BETA_U, self.BETA_F
        for i, h in enumerate(acts):
            h = np.asarray(h)
            w_in, w_next = self.net.W[i], self.net.W[i + 1]
            spread = np.abs(h - self.f[i]).mean(0)
            c = spread * np.abs(w_next).sum(0) / np.abs(w_in).sum(1)
            self.u[i] = bu * self.u[i] + (1 - bu) * c
            self.f[i] = bf * self.f[i] + (1 - bf) * h.mean(0)
            self.dormant[i] = ~(h > 0).any(axis=0)
            self.age[i] += 1

    def _zero_moments(self, key: str, rows=None, cols=None) -> None:
        if self.opt is None:
            return
        for store in (self.opt.m, self.opt.v):
            if rows is not None:
                store[key][rows] = 0.0
            if cols is not None:
                store[key][:, cols] = 0.0

    def select(self, i: int, n: int) -> np.ndarray:
        eligible = np.flatnonzero(self.age[i] >= self.MATURITY)
        order = np.lexsort((eligible, self.u[i][eligible], ~self.dormant[i][eligible]))
        return np.sort(eligible[order[:n]])

    def _fire(self, i: int):
        net = self.net
        w_in, b_in = net.W[i], net.b[i]
        w_next, b_next = net.W[i + 1], net.b[i + 1]
        capv = self.cap(i)
        eligible = int((self.age[i] >= self.MATURITY).sum())
        self.carry[i] += self.rate(i) * eligible
        n = math.floor(self.carry[i])
        self.carry[i] -= n
        sel = np.empty(0, dtype=np.int64)
        if n > 0:
            sel = self.select(i, n)
            b_next += w_next[:, sel] @ self.f[i][sel]
            w_next[:, sel] = 0.0
            bound = 1.0 / math.sqrt(w_in.shape[1])
            w_in[sel] = self.rng.uniform(-bound, bound, (len(sel), w_in.shape[1]))
            b_in[sel] = 0.0
            self._zero_moments(f"W{i}", rows=sel)
            self._zero_moments(f"b{i}", rows=sel)
            self._zero_moments(f"W{i + 1}", cols=sel)
            self.u[i][sel] = 0.0
            self.f[i][sel] = 0.0
            self.age[i][sel] = 0
        U, s, Vt = np.linalg.svd(w_in, full_matrices=False)
        self.raw_sv = s.copy()  # before the cap; the grader reads it
        s = np.minimum(s, capv[: len(s)])
        w_in[...] = (U * s) @ Vt
        self.cum[i] += len(sel)
        if not self.settled[i] and self.cum[i] >= self.width[i]:
            self.settled[i] = True
        return sel.tolist(), s.tolist()

    def step(self):
        self.t += 1
        fired = [i for i in range(self.depth) if self.fires(i, self.t)]
        if not fired:
            return None
        event = {"t": self.t, "resets": {}, "sv": {}}
        for i in fired:
            sel, s = self._fire(i)
            event["resets"][i] = sel
            event["sv"][i] = s
        return event


# --- reference solution: the original operator behind the requested interface ---
_LabOperator = Operator


class Operator(_LabOperator):
    def step(self):
        event = super().step()
        if event is None:
            return None
        return {i: list(units) for i, units in event["resets"].items()}
