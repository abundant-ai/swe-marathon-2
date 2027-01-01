"""The original program's L-BFGS driver (src/optimization/lbfgs.F90), unconstrained case.

The original uses this optimizer for a geometry optimization of more than 100 variables unless EF, BFGS or TS is
requested.  Its core is L-BFGS-B 2.1 (Byrd, Lu, Nocedal, Zhu; More-Thuente line search) with no bounds, wrapped by a
driver that clips the steps.  Three properties of this particular build decide the path of the first cycles and are
reproduced here, not "fixed":

* a "cycle" is one energy-and-gradient evaluation (the first one is at the input geometry), and CYCLES=n stops after n of
  them; the geometry that is kept is the one of the lowest heat among the evaluated ones (a later point has to be lower
  by more than 5e-4 kcal/mol to take over from an earlier best one only when the last point is worse than the best);
* the line search is called with a maximal step of 1e-5 (``big`` in ``lnsrlb``).  The first trial step is 1e-5 times
  the steepest-descent direction and is accepted ("STP = STPMAX").  Every later iteration starts the search with the
  full quasi-Newton step 1, which is larger than that maximum, so the search routine reports an error without
  initializing its state, the full step is taken, and the search continues from the saved state of the *previous* search
  (stale bracketing data), which then moves the next trial points by at most 1e-5 times the direction;
* the driver adds 1e4 to the stored previous function value after every call of the optimizer (so the "relative
  reduction" stopping test never fires), limits each step to twice the root-mean-square of the last ten steps
  (at most 1 Angstrom norm) and every coordinate to SLOG = 0.2 Angstrom.
"""

import numpy as np

EPSMCH = float(np.finfo(float).eps)
M = 12
BIG = 1.0e-5
FTOL, GTOL, XTOL = 1.0e-3, 0.9, 0.1


def dpofa(a, n):
    """LINPACK Cholesky factor R of the upper triangle of ``a`` (a = R' R); returns (R, info)."""
    a = np.array(a, float)
    for j in range(n):
        s = 0.0
        for k in range(j):
            t = a[k, j] - float(a[:k, k] @ a[:k, j])
            t /= a[k, k]
            a[k, j] = t
            s += t * t
        s = a[j, j] - s
        if s <= 0.0:
            return a, j + 1
        a[j, j] = np.sqrt(s)
    return a, 0


def solve_upper_t(t, b):
    """dtrsl job 11: solve trans(T) x = b, T upper triangular."""
    n = len(b)
    b = np.array(b, float)
    for j in range(n):
        b[j] = (b[j] - float(t[:j, j] @ b[:j])) / t[j, j]
    return b


def solve_upper(t, b):
    """dtrsl job 01: solve T x = b, T upper triangular."""
    n = len(b)
    b = np.array(b, float)
    for j in range(n - 1, -1, -1):
        b[j] = (b[j] - float(t[j, j + 1 :] @ b[j + 1 :])) / t[j, j]
    return b


def dcstep(stx, fx, dx, sty, fy, dy, stp, fp, dp, brackt, stpmin, stpmax):
    """Safeguarded cubic/quadratic step (MINPACK-2 dcstep); returns the updated state."""
    sgnd = dp * (dx / abs(dx))
    if abs(stp - stx) < 1.0e-5:
        stp = stp + 1.0e-5
    if fp > fx:
        theta = 3.0 * (fx - fp) / (stp - stx) + dx + dp
        s = max(abs(theta), abs(dx), abs(dp))
        gamma = s * np.sqrt((theta / s) ** 2 - (dx / s) * (dp / s))
        if stp < stx:
            gamma = -gamma
        p = (gamma - dx) + theta
        q = ((gamma - dx) + gamma) + dp
        r = p / q
        stpc = stx + r * (stp - stx)
        stpq = stx + ((dx / ((fx - fp) / (stp - stx) + dx)) / 2.0) * (stp - stx)
        if abs(stpc - stx) < abs(stpq - stx):
            stpf = stpc
        else:
            stpf = stpc + (stpq - stpc) / 2.0
        brackt = True
    elif sgnd < 0.0:
        theta = 3.0 * (fx - fp) / (stp - stx) + dx + dp
        s = max(abs(theta), abs(dx), abs(dp))
        gamma = s * np.sqrt((theta / s) ** 2 - (dx / s) * (dp / s))
        if stp > stx:
            gamma = -gamma
        p = (gamma - dp) + theta
        q = ((gamma - dp) + gamma) + dx
        r = p / q
        stpc = stp + r * (stx - stp)
        stpq = stp + (dp / (dp - dx)) * (stx - stp)
        if abs(stpc - stp) > abs(stpq - stp):
            stpf = stpc
        else:
            stpf = stpq
        brackt = True
    elif abs(dp) < abs(dx):
        theta = 3.0 * (fx - fp) / (stp - stx) + dx + dp
        s = max(abs(theta), abs(dx), abs(dp))
        gamma = s * np.sqrt(max(0.0, (theta / s) ** 2 - (dx / s) * (dp / s)))
        if stp > stx:
            gamma = -gamma
        p = (gamma - dp) + theta
        q = (gamma + (dx - dp)) + gamma
        r = p / q
        if r < 0.0 and gamma != 0.0:
            stpc = stp + r * (stx - stp)
        elif stp > stx:
            stpc = stpmax
        else:
            stpc = stpmin
        stpq = stp + (dp / (dp - dx)) * (stx - stp)
        if brackt:
            if abs(stpc - stp) < abs(stpq - stp):
                stpf = stpc
            else:
                stpf = stpq
            if stp > stx:
                stpf = min(stp + 0.66 * (sty - stp), stpf)
            else:
                stpf = max(stp + 0.66 * (sty - stp), stpf)
        else:
            if abs(stpc - stp) > abs(stpq - stp):
                stpf = stpc
            else:
                stpf = stpq
            stpf = min(stpmax, stpf)
            stpf = max(stpmin, stpf)
    elif brackt:
        theta = 3.0 * (fp - fy) / (sty - stp) + dy + dp
        s = max(abs(theta), abs(dy), abs(dp))
        gamma = s * np.sqrt((theta / s) ** 2 - (dy / s) * (dp / s))
        if stp > sty:
            gamma = -gamma
        p = (gamma - dp) + theta
        q = ((gamma - dp) + gamma) + dy
        r = p / q
        stpc = stp + r * (sty - stp)
        stpf = stpc
    elif stp > stx:
        stpf = stpmax
    else:
        stpf = stpmin
    if fp > fx:
        sty, fy, dy = stp, fp, dp
    else:
        if sgnd < 0.0:
            sty, fy, dy = stx, fx, dx
        stx, fx, dx = stp, fp, dp
    return stx, fx, dx, sty, fy, dy, stpf, brackt


class Dcsrch:
    """MINPACK-2 dcsrch with the state kept in two arrays like the original's isave/dsave: a call that stops with an
    error at start leaves the arrays of the previous search untouched, and the next call reads them."""

    def __init__(self):
        self.isave = [0, 0]
        self.dsave = [0.0] * 13

    def __call__(self, f, g, stp, stpmin, stpmax, task):
        ftol, gtol, xtol = FTOL, GTOL, XTOL
        if task.startswith("START"):
            task = ""
            if stp < stpmin:
                task = "ERROR: STP .LT. STPMIN"
            if stp > stpmax:
                task = "ERROR: STP .GT. STPMAX"
            if g >= 0.0:
                task = "ERROR: INITIAL G .GE. ZERO"
            if stpmax < stpmin:
                task = "ERROR: STPMAX .LT. STPMIN"
            if task.startswith("ERROR"):
                return stp, task
            brackt = False
            stage = 1
            finit = f
            ginit = g
            gtest = ftol * ginit
            width = stpmax - stpmin
            width1 = width / 0.5
            stx = 1.0e-5
            fx = finit
            gx = ginit
            sty = 1.0e-4
            fy = finit
            gy = ginit
            stmin = 0.0
            stmax = stp + 4.0 * stp
            task = "FG"
        else:
            brackt = self.isave[0] == 1
            stage = self.isave[1]
            (
                ginit,
                gtest,
                gx,
                gy,
                finit,
                fx,
                fy,
                stx,
                sty,
                stmin,
                stmax,
                width,
                width1,
            ) = self.dsave
            ftest = finit + stp * gtest
            if stage == 1 and f <= ftest and g >= 0.0:
                stage = 2
            if brackt and (stp <= stmin or stp >= stmax):
                task = "WARNING: ROUNDING ERRORS PREVENT PROGRESS"
            if brackt and stmax - stmin <= xtol * stmax:
                task = "WARNING: XTOL TEST SATISFIED"
            if abs(stp - stpmax) < 1.0e-20 and f <= ftest and g <= gtest:
                task = "WARNING: STP = STPMAX"
            if abs(stp - stpmin) < 1.0e-20 and (f > ftest or g >= gtest):
                task = "WARNING: STP = STPMIN"
            if f <= ftest and abs(g) <= gtol * (-ginit):
                task = "CONVERGENCE"
            if task[:4] != "WARN" and task[:4] != "CONV":
                if stage == 1 and f <= fx and f > ftest:
                    fm = f - stp * gtest
                    fxm = fx - stx * gtest
                    fym = fy - sty * gtest
                    gm = g - gtest
                    gxm = gx - gtest
                    gym = gy - gtest
                    stx, fxm, gxm, sty, fym, gym, stp, brackt = dcstep(
                        stx, fxm, gxm, sty, fym, gym, stp, fm, gm, brackt, stmin, stmax
                    )
                    fx = fxm + stx * gtest
                    fy = fym + sty * gtest
                    gx = gxm + gtest
                    gy = gym + gtest
                else:
                    stx, fx, gx, sty, fy, gy, stp, brackt = dcstep(
                        stx, fx, gx, sty, fy, gy, stp, f, g, brackt, stmin, stmax
                    )
                if brackt:
                    if abs(sty - stx) >= 0.66 * width1:
                        stp = stx + 0.5 * (sty - stx)
                    width1 = width
                    width = abs(sty - stx)
                if brackt:
                    stmin = min(stx, sty)
                    stmax = max(stx, sty)
                else:
                    stmin = stp + 1.1 * (stp - stx)
                    stmax = stp + 4.0 * (stp - stx)
                stp = max(stp, stpmin)
                stp = min(stp, stpmax)
                if (brackt and (stp <= stmin or stp >= stmax)) or (
                    brackt and stmax - stmin <= xtol * stmax
                ):
                    stp = stx
                task = "FG"
        self.isave = [1 if brackt else 0, stage]
        self.dsave = [
            ginit,
            gtest,
            gx,
            gy,
            finit,
            fx,
            fy,
            stx,
            sty,
            stmin,
            stmax,
            width,
            width1,
        ]
        return stp, task


class Setulb:
    """Port of setulb/mainlb for a problem without bounds.  ``call(x, f, g, task)`` works like the original: the caller
    evaluates f and g whenever the returned task starts with "FG" and calls again; x is changed in place."""

    def __init__(self, n, m=M):
        self.n, self.m = n, m
        self.task = "START"
        self.ls = Dcsrch()
        self.csave = "START"
        self.S, self.Y = [], []  # stored pairs, oldest first
        self.sy = np.zeros((m, m))
        self.ss = np.zeros((m, m))
        self.wn = None
        self.theta = 1.0
        self.col = 0
        self.iupdat = 0
        self.updatd = False
        self.fold = 0.0
        self.dnorm = 0.0
        self.gd = 0.0
        self.gdold = 0.0
        self.stp = 0.0
        self.stpmx = 0.0
        self.dtd = 0.0
        self.iback = 0
        self.ifun = 0
        self.iter = 0
        self.info = 0
        self.nskip = 0
        self.d = np.zeros(n)
        self.z = np.zeros(n)
        self.t = np.zeros(n)
        self.r = np.zeros(n)

    # -- memory handling ------------------------------------------------------------------------------------------
    def _reset_memory(self):
        self.S, self.Y = [], []
        self.col = 0
        self.theta = 1.0
        self.iupdat = 0
        self.updatd = False
        self.info = 0

    def _matupd(self, rr, dr):
        s, y = self.d.copy(), self.r.copy()
        self.iupdat += 1
        if self.iupdat <= self.m:
            self.col = self.iupdat
        else:
            self.S.pop(0)
            self.Y.pop(0)
            col = self.col
            for j in range(col - 1):
                self.ss[: j + 1, j] = self.ss[1 : j + 2, j + 1]
                self.sy[j : col - 1, j] = self.sy[j + 1 : col, j + 1]
        self.S.append(s)
        self.Y.append(y)
        col = self.col
        self.theta = rr / dr
        for j in range(col - 1):
            self.sy[col - 1, j] = float(s @ self.Y[j])
            self.ss[j, col - 1] = float(self.S[j] @ s)
        if abs(self.stp - 1.0) < 1.0e-20:
            self.ss[col - 1, col - 1] = self.dtd
        else:
            self.ss[col - 1, col - 1] = self.stp * self.stp * self.dtd
        self.sy[col - 1, col - 1] = dr

    def _formt(self):
        col, theta, sy, ss = self.col, self.theta, self.sy, self.ss
        wt = np.zeros((col, col))
        for j in range(col):
            wt[0, j] = theta * ss[0, j]
        for i in range(1, col):
            for j in range(i, col):
                k1 = min(i, j)
                ddum = 0.0
                for k in range(k1):
                    ddum += sy[i, k] * sy[j, k] / sy[k, k]
                wt[i, j] = ddum + theta * ss[i, j]
        _, info = dpofa(wt, col)
        return -3 if info else 0

    def _formk(self):
        """Matrix K of the subspace step for the unconstrained case (formk, all variables free).  Returns -1/-2 as the
        original when a factorization fails."""
        col, theta = self.col, self.theta
        S = np.array(self.S).T  # n x col
        Y = np.array(self.Y).T
        yy = Y.T @ Y
        sy_full = S.T @ Y  # (i, j) = s_i . y_j
        wn = np.zeros((2 * col, 2 * col))
        # No variable is active: the blocks that belong to the active set (S'AA'S and L_a) are zero.
        for iy in range(col):
            is_ = col + iy
            for jy in range(iy + 1):
                wn[jy, iy] = yy[iy, jy] / theta
            for jy in range(iy, col):
                wn[jy, is_] = sy_full[iy, jy]
            wn[iy, iy] += self.sy[iy, iy]
        r1, info = dpofa(wn[:col, :col], col)
        if info:
            return -1
        wn[:col, :col] = r1
        for js in range(col, 2 * col):
            wn[:col, js] = solve_upper_t(r1, wn[:col, js])
        for is_ in range(col, 2 * col):
            for js in range(is_, 2 * col):
                wn[is_, js] += float(wn[:col, is_] @ wn[:col, js])
        r2, info = dpofa(wn[col:, col:], col)
        wn[col:, col:] = r2
        self.wn = wn
        return -2 if info else 0

    def _subsm(self, x, g):
        """Subspace Newton step from the generalized Cauchy point x (= current x): z = x + d."""
        col, theta = self.col, self.theta
        d = -g.copy()
        S = np.array(self.S).T
        Y = np.array(self.Y).T
        wv = np.concatenate([Y.T @ d, theta * (S.T @ d)])
        wv = solve_upper_t(np.triu(self.wn), wv)
        wv[:col] = -wv[:col]
        wv = solve_upper(np.triu(self.wn), wv)
        d = d + Y @ (wv[:col] / theta) + S @ wv[col:]
        d = d / theta
        return x + d

    def _direction(self, x, g):
        """The inner loop of mainlb: sets self.z to the point the line search aims at.  Returns False if the problem has
        to be restarted (never, the loop repeats until a direction exists)."""
        while True:
            if self.col > 0:
                self.z = x.copy()
                wrk = self.updatd
            else:
                # generalized Cauchy point of the empty model: unit step along -g
                d = -g
                self.z = x + d  # dtm = -f1/f2 = 1/theta = 1
                break
            if wrk:
                info = self._formk()
            else:
                info = 0
            if info != 0:
                self._reset_memory()
                continue
            self.z = self._subsm(x, g)
            break
        self.d = self.z - x
        return True

    def _lnsrlb(self, x, f, g, task):
        """Returns the new task; changes x (and self.stp...)."""
        if task[:5] != "FG_LN":
            self.dtd = float(self.d @ self.d)
            self.dnorm = np.sqrt(self.dtd)
            self.stpmx = BIG
            if self.iter == 0:
                self.stp = min(1.0 / self.dnorm, self.stpmx)
            else:
                self.stp = 1.0
            self.t = x.copy()
            self.r = g.copy()
            self.fold = f
            self.ifun = 0
            self.iback = 0
            self.csave = "START"
        self.gd = float(g @ self.d)
        if self.ifun == 0:
            self.gdold = self.gd
            if self.gd >= 0.0:
                self.info = -4
                return task
        self.stp, self.csave = self.ls(
            f, self.gd, self.stp, 0.0, self.stpmx, self.csave
        )
        if self.csave[:4] == "CONV" or self.csave[:4] == "WARN":
            return "NEW_X"
        self.ifun += 1
        self.iback = self.ifun - 1
        if abs(self.stp - 1.0) < 1.0e-20:
            x[:] = self.z
        else:
            x[:] = self.stp * self.d + self.t
        return "FG_LNSRCH"

    # -- the reverse-communication entry -----------------------------------------------------------------------
    def call(self, x, f, g, task):
        if task == "START":
            self.task = "FG_START"
            return self.task
        if task[:5] != "FG_LN":
            if task[:5] == "NEW_X":
                ddum = max(abs(self.fold), abs(f), 1.0)
                if (self.fold - f) <= 0.0 * ddum:
                    self.task = "CONVERGENCE: REL_REDUCTION_OF_F <= FACTR*EPSMCH"
                    return self.task
                self.r = g - self.r
                rr = float(self.r @ self.r)
                if abs(self.stp - 1.0) < 1.0e-20:
                    dr = self.gd - self.gdold
                    ddum = -self.gdold
                else:
                    dr = (self.gd - self.gdold) * self.stp
                    self.d = self.d * self.stp
                    ddum = -self.gdold * self.stp
                if dr <= EPSMCH * ddum:
                    self.nskip += 1
                    self.updatd = False
                else:
                    self.updatd = True
                    self._matupd(rr, dr)
                    if self._formt() != 0:
                        self._reset_memory()
            elif task[:5] == "FG_ST":
                sbgnrm = float(np.max(np.abs(g)))
                if sbgnrm <= 0.0:
                    self.task = "CONVERGENCE: NORM OF PROJECTED GRADIENT <= PGTOL"
                    return self.task
            else:
                self.task = "FG_START"
                return self.task
            self._direction(x, g)
        while True:
            task = self._lnsrlb(x, f, g, task)
            if self.info == 0 and self.iback < 20:
                break
            # bad direction in the line search: restore, refresh the memory and restart from the old point
            x[:] = self.t
            g[:] = self.r
            f = self.fold
            if self.col == 0:
                break
            if self.info == 0:
                pass
            self._reset_memory()
            task = "RESTART_FROM_LNSRCH"
            self._direction(x, g)
        else:
            pass
        if self.info != 0 or self.iback >= 20:
            self.task = "ABNORMAL_TERMINATION_IN_LNSRCH"
            self.iter += 1
            return self.task
        if task[:5] != "FG_LN":
            self.iter += 1
        self.task = task
        return task


def mopac_lbfgs(fun, x0, cycles, slog=0.2, tolerg=1.0, max_bad=30, log=None):
    """The driver ``lbfgs`` of the original for CYCLES=cycles.  ``fun(x)`` returns (heat, gradient) for the flat
    coordinate vector x.  Returns a dict with the geometry the original reports, its heat and gradient, and the list of
    all evaluated points ("path": heat, gradient norm, x)."""
    n = len(x0)
    x = np.array(x0, float)
    g = np.zeros(n)
    opt = Setulb(n)
    task = "START"
    oldstp = np.ones(10)
    best = {"f": 1.0e10, "x": None, "g": None, "gnorm": 1.0e10}
    n_bad = 0
    nstep = 0
    escf = 0.0
    iflepo = 0
    path = []
    while True:
        if nstep + 1 > cycles:
            iflepo = -1
            break
        xold = x.copy()
        task = opt.call(x, escf, g, task)
        opt.fold += 1.0e4  # dsave(2) = dsave(2) + 1.d4
        if task[:2] == "FG":
            if nstep > 1:
                s = float(np.linalg.norm(x - xold))
                i = min(n, 10)
                stepmx = min(1.0, np.sqrt(float(oldstp[:i] @ oldstp[:i]) / i))
                if s > stepmx * 2.0:
                    const = 2.0 * stepmx / s
                    x = const * x + (1.0 - const) * xold
                    s = 2.0 * stepmx
                oldstp[nstep % 10] = s
            dx = x - xold
            big = np.abs(dx) > slog
            if big.any():
                x = np.where(big, xold + np.clip(dx, -slog, slog), x)
            escf, g = fun(x)
            g = np.array(g, float)
            if best["f"] < escf:
                n_bad += 1
            else:
                n_bad = 0
            gnorm = float(np.linalg.norm(g))
            if n_bad > max_bad or (gnorm < 1.0 and n_bad > (max_bad * 2) // 3):
                iflepo = 3
                break
            nstep += 1
            path.append((escf, gnorm, x.copy()))
            if best["f"] > escf:
                best = {"f": escf, "x": x.copy(), "g": g.copy(), "gnorm": gnorm}
            if log:
                log(nstep, escf, gnorm)
            if gnorm < tolerg:
                iflepo = 3
                break
        elif task[:5] != "NEW_X":
            iflepo = 9
            break
    if best["f"] + 5.0e-4 < escf:
        xfin, ffin, gfin = best["x"], best["f"], best["g"]
        final_is_best = True
    else:
        xfin, ffin, gfin = x, escf, g
        final_is_best = False
    return {
        "x": xfin,
        "heat": ffin,
        "gradient": gfin,
        "iflepo": iflepo,
        "best_is_final": final_is_best,
        "path": path,
    }
