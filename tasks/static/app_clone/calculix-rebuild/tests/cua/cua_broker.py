#!/usr/bin/env python3
"""Launcher broker for the CUA stage: the few privileged things the observer agent may ask for.

The explorer's shell runs as an unprivileged user (cuaobs, uid 10002). Starting the submission as
its own user (uid 10001) needs root, so cua_stage.sh runs this broker as root:

    cua_broker.py serve SOCKET UX_DIR

and the /cua/bin launchers call it as the observer:

    cua_broker.py call OP [ARG...]

OPs: run-submission (cgx in an xterm on the submission's nested display), run-submission-ccx,
stop-submission. The caller hands over its stdin/stdout/stderr (SCM_RIGHTS), so the
program writes to the caller's terminal as if the caller had started it, and the call returns the
program's exit status. When the caller dies (e.g. `pkill -f run-submission`), the broker kills the
program it started for it.

The submission's display (Xephyr :2) is started here, as root, the first time it is needed. If it
does not come up, that is a grader failure, not the submission's: the broker writes
UX_DIR/infra_error.txt (cua_reset.py and cua_stage.sh then stop with a grader failure) and refuses
the launch.
Only root and the observer's uid may connect (SO_PEERCRED). Standard library only."""
from __future__ import annotations

import array
import json
import os
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time

SUB_UID = 10001
OBS_UID = 10002
XEPHYR_SOCKET = "/tmp/.X11-unix/X2"
XEPHYR_TITLE = "SUBMISSION display"
XEPHYR_START_SEC = 20
WINDOW_SEARCH_SEC = 15
RUN_LIMIT_SEC = 120   # one ccx run (instruction)
MAX_START_BYTES = 1024 * 2**20   # all files one start of a program may write (instruction)
MAX_ENTRIES = 100_000            # cap on entries scanned under /cua
CUA_ROOT = "/cua"

# The submission's environment: nothing of the grader's (no credentials). Unchanged from the
# launchers this broker replaces.
SUB_ENV = ["PATH=/usr/bin:/bin", "HOME=/cua/home-sub", "LC_ALL=C.UTF-8", "LANG=C.UTF-8", "OMP_NUM_THREADS=1"]
_ENTER = 'cd "$1" || { echo "cannot enter $1 as the submission'"'"'s user: start it from /cua/sub" >&2; exit 126; }; shift; exec "$@"'
NONET_BIN = "/cua/bin/nonet.py"
CCX_RUNS_LOG = "/cua/home-obs/ccx-runs.log"


def as_submission(cwd: str, env: list[str], argv: list[str]) -> list[str]:
    """argv run as the submission's user with only `env` and seccomp network isolation (when
    supported), after it enters `cwd` itself (with its own permissions, so a folder it may not
    read stays closed)."""
    prefix = ["/usr/bin/python3", "-I", NONET_BIN, "--best-effort"] if os.path.isfile(NONET_BIN) else []
    return [*prefix, "prlimit", f"--fsize={256 * 2**20}",   # the instruction's per-file limit, as in the batch runs
            "setpriv", f"--reuid={SUB_UID}", f"--regid={SUB_UID}", "--clear-groups",
            "env", "-i", *env, "/bin/sh", "-c", _ENTER, "sh", cwd, *argv]


def submission_cgx_argv(cwd: str, args: list[str]) -> list[str]:
    return as_submission(cwd, SUB_ENV + ["DISPLAY=:2"],
                         ["xterm", "-geometry", "100x14+0+676", "-T", "SUBMISSION terminal",
                          "-e", "/app/rebuild/bin/cgx", *args])


def submission_ccx_argv(cwd: str, args: list[str]) -> list[str]:
    return as_submission(cwd, SUB_ENV, ["/app/rebuild/bin/ccx", *args])


# ---------------------------------------------------------------- server
def submission_snapshot(root: str = CUA_ROOT, sub_uid: int = SUB_UID) -> dict[str, tuple[int, int, int]] | None:
    """Regular files owned by sub_uid under `root` (links not followed): relpath -> (size, mtime_ns, ino).
    Returns None if more than MAX_ENTRIES entries exist under `root`."""
    snap: dict[str, tuple[int, int, int]] = {}
    seen = 0
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        seen += len(dirs) + len(files)
        if seen > MAX_ENTRIES:
            return None
        for n in files:
            p = os.path.join(dirpath, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if st.st_uid == sub_uid and (st.st_mode & 0o170000) == 0o100000:
                snap[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns, st.st_ino)
    return snap


def modified_files(before: dict[str, tuple[int, int, int]] | None,
                   after: dict[str, tuple[int, int, int]] | None) -> dict[str, int] | None:
    """Files created or modified between `before` and `after`: relpath -> new size; None on overflow."""
    if before is None or after is None:
        return None
    return {k: v[0] for k, v in after.items() if before.get(k) != v}


def bytes_written(before: dict[str, tuple[int, int, int]] | None,
                  after: dict[str, tuple[int, int, int]] | None) -> int | None:
    """Total bytes in files created or modified between `before` and `after`; None on entry overflow."""
    changed = modified_files(before, after)
    return None if changed is None else sum(changed.values())


class Broker:
    def __init__(self, ux: str, cua_root: str = CUA_ROOT, sub_uid: int = SUB_UID) -> None:
        self.ux = ux
        self.cua_root = cua_root
        self.sub_uid = sub_uid
        self.xephyr: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.quota_lock = threading.Lock()
        self.active_runs: list[dict] = []
        self.shared_bytes: int = 0
        self.shared_paths: dict[str, int] = {}
        self.shared_contrib: dict[str, int] = {}
        self.shared_absorbed_cap: int = 0
        self.last_snap: dict[str, tuple[int, int, int]] | None = None

    def _clear_shared_locked(self) -> None:
        self.shared_bytes = 0
        self.shared_paths.clear()
        self.shared_contrib.clear()
        self.shared_absorbed_cap = 0

    @staticmethod
    def _eval_overlap_dual(us: list[int], shared_keys: list[list[tuple[int, int]]],
                           weights: list[int], scale: int) -> tuple[int, list[int]]:
        """Evaluate exact integer-scaled Lagrangian dual D(weights / scale) * scale and its
        supergradient for the overlap-pool lower-bound LP. For any integer weights in [0, scale],
        val // scale is a proven lower bound on the run's retained bytes across the pools."""
        val = sum(weights[i] * us[i] for i in range(len(us)))
        grad = list(us)
        for entries in shared_keys:
            r = len(entries)
            ws = [0] * r
            w = 0
            for j in range(r - 1, -1, -1):
                w += weights[entries[j][1]]
                ws[j] = w
            prev_e = 0
            cum_pen = 0
            for j in range(r):
                e_j, idx_j = entries[j]
                de = e_j - prev_e
                prev_e = e_j
                if ws[j] > scale:
                    val += (scale - ws[j]) * de
                    cum_pen += de
                elif ws[j] == scale:
                    cum_pen += de // 2
                grad[idx_j] -= cum_pen
        return val, grad

    @classmethod
    def _overlap_lower_bound(cls, pools: list[dict], exclude: dict[str, int] | None = None) -> int:
        """Tight, sound lower bound on bytes a run must have retained across its unabsorbed
        overlap pools without double-counting paths shared across pools (or covered by `exclude`)."""
        active: list[tuple[dict[str, int], int, int]] = []
        seen: set[tuple[int, tuple[tuple[str, int], ...]]] = set()
        for pool in pools:
            if exclude:
                eff = {k: rem for k, c in pool["contrib"].items() if (rem := c - exclude.get(k, 0)) > 0}
            else:
                eff = {k: c for k, c in pool["contrib"].items() if c > 0}
            cap = pool["absorbed_cap"]
            u = sum(eff.values()) - cap
            if u > 0:
                sig = (cap, tuple(sorted(eff.items())))
                if sig not in seen:
                    seen.add(sig)
                    active.append((eff, cap, u))
        if not active:
            return 0
        if len(active) == 1:
            return active[0][2]

        # 1. Greedy max-u disjoint-keys bound: for each chosen pool on unused keys R_i = P_i \ U,
        # sum_{k in R_i} x_k >= sum_{k in R_i} eff[k] - absorbed_cap = u_i, and chosen R_i are
        # pairwise disjoint, so adding repeated/duplicate pools never lowers the bound.
        used: set[str] = set()
        rem_pools = [(eff, cap) for eff, cap, _ in active]
        greedy_max = 0
        while rem_pools:
            best_idx = -1
            best_u = 0
            best_rem: dict[str, int] = {}
            for idx, (eff, cap) in enumerate(rem_pools):
                rem = {k: v for k, v in eff.items() if k not in used}
                u = sum(rem.values()) - cap
                if u > best_u:
                    best_idx = idx
                    best_u = u
                    best_rem = rem
            if best_idx < 0:
                break
            greedy_max += best_u
            used.update(best_rem)
            rem_pools.pop(best_idx)

        # 2. Chronological disjoint-keys bound (append-monotone across sequential overlaps).
        used = set()
        greedy_chrono = 0
        for eff, cap, _ in active:
            rem = {k: v for k, v in eff.items() if k not in used}
            u = sum(rem.values()) - cap
            if u > 0:
                greedy_chrono += u
                used.update(rem)

        best = max(greedy_max, greedy_chrono)

        # 3. Exact integer-scaled Lagrangian dual bound via projected subgradient ascent
        # (handles bridge/fractional overlap graphs with zero floating-point rounding risk).
        key_entries: dict[str, list[tuple[int, int]]] = {}
        for i, (eff, _cap, _u) in enumerate(active):
            for k, v in eff.items():
                key_entries.setdefault(k, []).append((v, i))
        shared_keys = [sorted(lst) for lst in key_entries.values() if len(lst) > 1]
        if not shared_keys:
            return sum(u for _, _, u in active)

        scale = 1024
        m = len(active)
        us = [u for _, _, u in active]
        best_scaled = best * scale
        weights = [scale // 2] * m
        w_sum = [0] * m
        avg_count = 0
        steps = 80
        burn_in = 20
        for step in range(steps):
            val, grad = cls._eval_overlap_dual(us, shared_keys, weights, scale)
            if val > best_scaled:
                best_scaled = val
            if step >= burn_in:
                avg_count += 1
                for i in range(m):
                    w_sum[i] += weights[i]
            max_g = max((abs(g) for g in grad), default=0)
            if max_g == 0:
                break
            step_size = max(1, (scale * 2) // (step + 3))
            for i in range(m):
                if grad[i] > 0:
                    weights[i] = min(scale, weights[i] + max(1, (grad[i] * step_size) // max_g))
                elif grad[i] < 0:
                    weights[i] = max(0, weights[i] - max(1, (-grad[i] * step_size) // max_g))
        if avg_count > 0:
            w_avg = [min(scale, max(0, s // avg_count)) for s in w_sum]
            val_avg, _ = cls._eval_overlap_dual(us, shared_keys, w_avg, scale)
            if val_avg > best_scaled:
                best_scaled = val_avg
        return max(best, best_scaled // scale)

    @classmethod
    def _run_bytes(cls, run: dict, exclude: dict[str, int] | None = None) -> int:
        direct = sum(run.get("paths", {}).values())
        pools = run.get("overlap_pools", ())
        if not pools:
            return direct
        return direct + cls._overlap_lower_bound(pools, exclude=exclude)

    def record_over_limit(self, msg: str) -> None:
        with open(os.path.join(self.ux, "over_limit.txt"), "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")

    def _reconcile_retained_locked(self, snap: dict[str, tuple[int, int, int]]) -> None:
        """Reconcile tracked per-run and shared retained byte counts against the current live
        snapshot `snap`: deleted files free their quota and truncated files are clamped to their
        retained size so deleted temporary files never cause false quota rejections."""
        for r in self.active_runs:
            paths = r.setdefault("paths", {})
            for k in list(paths):
                entry = snap.get(k)
                if entry is None or entry[0] <= 0:
                    del paths[k]
                elif paths[k] > entry[0]:
                    paths[k] = entry[0]
            pools = r.get("overlap_pools")
            if pools:
                kept: list[dict] = []
                for pool in pools:
                    contrib = pool["contrib"]
                    for k in list(contrib):
                        entry = snap.get(k)
                        rem_cap = 0 if entry is None else max(0, entry[0] - paths.get(k, 0))
                        if rem_cap <= 0:
                            del contrib[k]
                        elif contrib[k] > rem_cap:
                            contrib[k] = rem_cap
                    if sum(contrib.values()) > pool["absorbed_cap"]:
                        kept.append(pool)
                pools[:] = kept
            r["bytes"] = self._run_bytes(r)

        for k in list(self.shared_paths):
            entry = snap.get(k)
            if entry is None or entry[0] <= 0:
                del self.shared_paths[k]
            elif self.shared_paths[k] > entry[0]:
                self.shared_paths[k] = entry[0]

        for k in list(self.shared_contrib):
            entry = snap.get(k)
            if entry is None or entry[0] <= 0:
                del self.shared_contrib[k]
            else:
                max_run_path = max((r.get("paths", {}).get(k, 0) for r in self.active_runs), default=0)
                rem_cap = max(0, entry[0] - max_run_path)
                if rem_cap <= 0:
                    del self.shared_contrib[k]
                elif self.shared_contrib[k] > rem_cap:
                    self.shared_contrib[k] = rem_cap

        shared_total = sum(self.shared_contrib.values())
        if self.shared_absorbed_cap > shared_total:
            self.shared_absorbed_cap = shared_total
        self.shared_bytes = max(0, shared_total - self.shared_absorbed_cap)

    def _account_quota_locked(self, snap: dict[str, tuple[int, int, int]] | None,
                              owner: dict | None = None) -> None:
        """Account retained bytes written since `self.last_snap` without double-charging
        overlapping launches, in-place rewrites, or deleted temporary files:
        - At each snapshot, tracked per-run paths, overlap pools, and shared state are reconciled
          against `snap` (pruning deleted files and clamping truncated files to retained size).
        - When a single launch is active, each modified path is charged only for net growth above
          that launch's retained per-path byte count (`paths[k]`). Any overlap-pool contribution on
          that path is credited back so rewriting an overlap file once does not double-charge,
          while rewriting files totaling > MAX_START_BYTES alone is still provably charged.
        - When multiple launches overlap, net growth above the active/shared retained per-path
          size goes into `self.shared_contrib` and is enforced against the sum of remaining budgets
          across the active launches. When a launch exits (`owner is not None`), it absorbs up to
          its own remaining budget from `self.shared_contrib`; any unabsorbed overlap pool when
          down to one active launch is attached to the surviving launch (`overlap_pools`) rather
          than blindly crediting every shared path as paid."""
        target = owner if owner is not None else (self.active_runs[-1] if self.active_runs else None)
        if snap is None:
            if target is not None and not target["flagged"]:
                target["flagged"] = True
                self.record_over_limit(
                    f"the submission left more than {MAX_ENTRIES} entries under {self.cua_root} during {target['op']}")
            if owner is not None:
                self.active_runs[:] = [r for r in self.active_runs if r is not owner]
                if not self.active_runs:
                    self._clear_shared_locked()
            return
        self._reconcile_retained_locked(snap)
        if self.active_runs and self.last_snap is not None:
            changed = modified_files(self.last_snap, snap)
            if changed is None:
                if target is not None and not target["flagged"]:
                    target["flagged"] = True
                    self.record_over_limit(
                        f"the submission left more than {MAX_ENTRIES} entries under {self.cua_root} during {target['op']}")
            elif len(self.active_runs) == 1:
                sole = self.active_runs[0]
                paths = sole.setdefault("paths", {})
                pools = sole.setdefault("overlap_pools", [])
                for k, sz in changed.items():
                    prev = paths.get(k, 0)
                    if sz > prev:
                        inc = sz - prev
                        paths[k] = sz
                        if pools:
                            # Since paths[k] is now directly charged for `inc` bytes above its
                            # previous solo high-water mark, credit up to `inc` bytes on path `k`
                            # from every overlap pool independently (the same bytes written on `k`
                            # cannot be double-charged across sequential overlaps).
                            for pool in pools:
                                c = pool["contrib"].get(k, 0)
                                if c > 0:
                                    if c <= inc:
                                        del pool["contrib"][k]
                                    else:
                                        pool["contrib"][k] = c - inc
                            pools[:] = [p for p in pools if sum(p["contrib"].values()) > p["absorbed_cap"]]
                sole["bytes"] = self._run_bytes(sole)
                if sole["bytes"] > MAX_START_BYTES and not sole["flagged"]:
                    sole["flagged"] = True
                    self.record_over_limit(
                        f"a {sole['op']} start wrote {sole['bytes']} bytes of files (limit {MAX_START_BYTES} per start)")
            else:
                for k, sz in changed.items():
                    prev = max(
                        self.shared_paths.get(k, 0),
                        *(r.setdefault("paths", {}).get(k, 0) for r in self.active_runs),
                    )
                    if sz > prev:
                        self.shared_contrib[k] = self.shared_contrib.get(k, 0) + (sz - prev)
                    if sz > self.shared_paths.get(k, 0):
                        self.shared_paths[k] = sz
                self.shared_bytes = max(0, sum(self.shared_contrib.values()) - self.shared_absorbed_cap)
                active_cap = sum(
                    max(0, MAX_START_BYTES - self._run_bytes(r, exclude=self.shared_contrib))
                    for r in self.active_runs
                )
                if self.shared_bytes > active_cap and target is not None and not target["flagged"]:
                    target["flagged"] = True
                    self.record_over_limit(
                        f"overlapping submission starts ({len(self.active_runs)} active, latest {target['op']}) "
                        f"wrote {self.shared_bytes} shared bytes exceeding remaining budget {active_cap}")
        self.last_snap = snap
        if owner is not None:
            owner_rem = max(0, MAX_START_BYTES - self._run_bytes(owner, exclude=self.shared_contrib))
            absorb = min(self.shared_bytes, owner_rem)
            self.shared_absorbed_cap += absorb
            self.shared_bytes = max(0, sum(self.shared_contrib.values()) - self.shared_absorbed_cap)
            self.active_runs[:] = [r for r in self.active_runs if r is not owner]
            if len(self.active_runs) == 1:
                sole = self.active_runs[0]
                if self.shared_bytes > 0:
                    sole.setdefault("overlap_pools", []).append({
                        "contrib": dict(self.shared_contrib),
                        "absorbed_cap": self.shared_absorbed_cap,
                    })
                self._clear_shared_locked()
                sole["bytes"] = self._run_bytes(sole)
                if sole["bytes"] > MAX_START_BYTES and not sole["flagged"]:
                    sole["flagged"] = True
                    self.record_over_limit(
                        f"a {sole['op']} start wrote at least {sole['bytes']} bytes of files "
                        f"(limit {MAX_START_BYTES} per start)")
            elif not self.active_runs:
                if self.shared_bytes > 0 and not owner["flagged"]:
                    owner["flagged"] = True
                    self.record_over_limit(
                        f"overlapping starts exceeded the {MAX_START_BYTES} bytes-per-start limit "
                        f"by {self.shared_bytes} bytes")
                self._clear_shared_locked()
            elif self.shared_bytes == 0:
                self._clear_shared_locked()

    def infra_error(self, msg: str) -> None:
        with open(os.path.join(self.ux, "infra_error.txt"), "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        print(f"[cua-broker] infrastructure failure: {msg}", file=sys.stderr, flush=True)

    def ensure_xephyr(self) -> str | None:
        """Starts the submission's nested display if it is not running; None when it is up, else why
        it is not (and the failure is recorded as the grader's)."""
        with self.lock:
            if self.xephyr and self.xephyr.poll() is None and os.path.exists(XEPHYR_SOCKET):
                return None
            if self.xephyr and self.xephyr.poll() is None:
                self.xephyr.kill()
            for p in (XEPHYR_SOCKET, "/tmp/.X2-lock"):
                try:
                    os.unlink(p)
                except FileNotFoundError:
                    pass
            log = open("/tmp/xephyr.log", "ab")
            self.xephyr = subprocess.Popen(
                ["Xephyr", ":2", "-screen", "790x880", "-title", XEPHYR_TITLE, "-nolisten", "tcp", "-noreset"],
                env={"PATH": "/usr/bin:/bin", "DISPLAY": ":1"}, stdin=subprocess.DEVNULL, stdout=log,
                stderr=log, start_new_session=True)
            log.close()
            t0 = time.time()
            while time.time() - t0 < XEPHYR_START_SEC:
                if self.xephyr.poll() is not None:
                    why = f"Xephyr exited with status {self.xephyr.returncode} (see /tmp/xephyr.log)"
                    break
                if os.path.exists(XEPHYR_SOCKET) and os.stat(XEPHYR_SOCKET).st_uid == 0:
                    why = None
                    break
                time.sleep(0.25)
            else:
                why = f"Xephyr did not create {XEPHYR_SOCKET} within {XEPHYR_START_SEC} s"
            if why is None:
                r = subprocess.run(["timeout", str(WINDOW_SEARCH_SEC), "xdotool", "search", "--sync", "--name",
                                    XEPHYR_TITLE, "windowmove", "0", "0"],
                                   env={"PATH": "/usr/bin:/bin", "DISPLAY": ":1", "HOME": "/root"},
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    why = f"no '{XEPHYR_TITLE}' window on the desktop within {WINDOW_SEARCH_SEC} s"
            if why is not None:
                if self.xephyr.poll() is None:
                    self.xephyr.kill()
                self.infra_error(f"the submission's display could not be started: {why}")
            return why

    def handle(self, conn: socket.socket) -> None:
        uid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
        if uid not in (0, OBS_UID):
            conn.close()
            return
        fds = array.array("i")
        msg, anc, _, _ = conn.recvmsg(65536, socket.CMSG_LEN(3 * fds.itemsize))
        for level, typ, data in anc:
            if level == socket.SOL_SOCKET and typ == socket.SCM_RIGHTS:
                fds.frombytes(data[:len(data) - len(data) % fds.itemsize])
        try:
            if len(fds) != 3:
                raise ValueError("expected three file descriptors")
            req = json.loads(msg.decode())
            rc = self.run(req, conn, *fds)
        except Exception as e:  # noqa: BLE001 - reported to the caller
            if len(fds) == 3:
                os.write(fds[2], f"cua launcher: {e}\n".encode())
            rc = 70
        finally:
            for fd in fds:
                os.close(fd)
        try:
            conn.sendall(json.dumps({"rc": rc}).encode())
        except OSError:
            pass
        conn.close()

    def _record_ccx_run(self, args: list[str], rc: int) -> None:
        """Append a trusted completion line to the observer-owned CCX run log (unwritable by sub)."""
        try:
            parent = os.path.dirname(CCX_RUNS_LOG)
            if os.path.isdir(parent):
                fd = os.open(CCX_RUNS_LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
                try:
                    if os.geteuid() == 0:
                        os.fchown(fd, OBS_UID, OBS_UID)
                    arg_s = " ".join(args)
                    os.write(fd, f"{time.strftime('%H:%M:%S')} sub ccx {arg_s} -> exit={rc}\n".encode())
                finally:
                    os.close(fd)
        except OSError:
            pass

    def _allow_sub_read(self, name: str) -> tuple[bool, str]:
        """Make a submission-owned regular file directly in <cua_root>/sub readable by the observer
        (e.g. files created 0600 via mkstemp + atomic rename). Uses O_NOFOLLOW + fchmod on the open
        fd so symlinks, directories, FIFOs, and non-submission-owned files are never touched."""
        if not name or "/" in name or name in (".", ".."):
            return False, "invalid file name"
        sub_dir = os.path.join(self.cua_root, "sub")
        try:
            dir_fd = os.open(sub_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as e:
            return False, f"cannot open sub dir: {e.strerror}"
        try:
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
            except OSError as e:
                return False, f"cannot open {name}: {e.strerror}"
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    return False, "not a regular file"
                if st.st_uid != self.sub_uid:
                    return False, "not owned by submission"
                if st.st_size > 256 * 2**20:
                    return False, "file too large"
                os.fchmod(fd, (st.st_mode & 0o7777) | 0o004)
                return True, "ok"
            finally:
                os.close(fd)
        finally:
            os.close(dir_fd)

    def run(self, req: dict, conn: socket.socket, fin: int, fout: int, ferr: int) -> int:
        op, args, cwd = req.get("op"), [str(a) for a in req.get("args", [])], str(req.get("cwd") or "/cua/sub")
        if op == "allow-sub-read":
            if len(args) != 1:
                os.write(ferr, b"usage: allow-sub-read NAME\n")
                return 2
            ok, msg = self._allow_sub_read(args[0])
            if not ok:
                os.write(ferr, f"allow-sub-read: {msg}\n".encode())
                return 1
            return 0
        if op == "stop-submission":
            subprocess.run(["pkill", "-KILL", "-u", str(self.sub_uid)], capture_output=True)
            with self.quota_lock:
                snap = submission_snapshot(self.cua_root, self.sub_uid)
                self._account_quota_locked(snap)
            os.write(fout, b"stopped the submission's programs\n")
            return 0
        if op == "run-submission":
            why = self.ensure_xephyr()
            if why:
                os.write(ferr, f"the submission's display could not be started ({why}): grader failure\n".encode())
                return 70
            argv = submission_cgx_argv(cwd, args)
        elif op == "run-submission-ccx":
            argv = submission_ccx_argv(cwd, args)
        else:
            os.write(ferr, f"unknown operation {op!r}\n".encode())
            return 2
        # One line per start of a submission program (defense-in-depth for cua_reset.py), while
        # enforcing the instruction's 1 GiB limit at every start boundary here rather than only
        # averaging across starts at session end.
        fd = os.open(os.path.join(self.ux, "starts.txt"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, f"{time.strftime('%H:%M:%S')} {op}\n".encode())   # one write: whole lines
        finally:
            os.close(fd)
        with self.quota_lock:
            before = submission_snapshot(self.cua_root, self.sub_uid)
            self._account_quota_locked(before)
            run_state = {"op": op, "bytes": 0, "flagged": False, "paths": {}, "overlap_pools": []}
            if before is None:
                run_state["flagged"] = True
                self.record_over_limit(
                    f"the submission left more than {MAX_ENTRIES} entries under {self.cua_root} before {op}")
            self.active_runs.append(run_state)
        try:
            proc = subprocess.Popen(argv, stdin=fin, stdout=fout, stderr=ferr, cwd="/", start_new_session=True,
                                    env={"PATH": "/usr/bin:/bin"})
            # Wait for the program; if the caller goes away first, its program goes with it. A ccx run
            # is stopped after the instruction's 120 s, as in the batch cases (exit 124); cgx is
            # interactive and stays until the session ends.
            deadline = time.monotonic() + RUN_LIMIT_SEC if op == "run-submission-ccx" else None
            while proc.poll() is None:
                if deadline is not None and time.monotonic() > deadline:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                    os.write(ferr, f"ccx stopped after {RUN_LIMIT_SEC} s\n".encode())
                    self._record_ccx_run(args, 124)
                    return 124
                r, _, _ = select.select([conn], [], [], 0.2)
                if r:
                    try:
                        gone = conn.recv(1, socket.MSG_PEEK) == b""
                    except OSError:
                        gone = True
                    if gone:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        proc.wait()
                        break
            rc = proc.returncode if proc.returncode >= 0 else 128 - proc.returncode
            if op == "run-submission-ccx":
                self._record_ccx_run(args, rc)
            return rc
        finally:
            with self.quota_lock:
                after = submission_snapshot(self.cua_root, self.sub_uid)
                self._account_quota_locked(after, owner=run_state)


def serve(path: str, ux: str) -> None:
    os.umask(0o022)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    os.chown(path, 0, OBS_UID)
    os.chmod(path, 0o660)
    srv.listen(16)
    broker = Broker(ux)
    print("[cua-broker] ready", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=broker.handle, args=(conn,), daemon=True).start()


# ---------------------------------------------------------------- client
def call(path: str, op: str, args: list[str]) -> int:
    # The launchers put the program's name in the caller's command line (`pkill -f cgx` matches it).
    if args[:1] in (["submission-cgx"], ["submission-ccx"]):
        args = args[1:]
    # The program name in the process list, so `pkill cgx` / `pkill -f cgx` also end the
    # submission's cgx through its caller (the broker kills it when the caller dies).
    if op == "run-submission":
        try:
            import ctypes
            ctypes.CDLL(None).prctl(15, b"cgx", 0, 0, 0)   # PR_SET_NAME
        except Exception:  # noqa: BLE001 - cosmetic
            pass
    fds = []
    for fd in (0, 1, 2):
        try:
            os.fstat(fd)
            fds.append(fd)
        except OSError:
            fds.append(os.open(os.devnull, os.O_RDWR))
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(path)
    except OSError as e:
        print(f"cua launcher unavailable: {e}", file=sys.stderr)
        return 70
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = "/cua/sub"
    s.sendmsg([json.dumps({"op": op, "args": args, "cwd": cwd}).encode()],
              [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds).tobytes())])
    buf = b""
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    try:
        return int(json.loads(buf.decode())["rc"])
    except (ValueError, KeyError):
        return 70


SOCKET = "/cua/broker/sock"

if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "serve":
        serve(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 3 and sys.argv[1] == "call":
        sys.exit(call(SOCKET, sys.argv[2], sys.argv[3:]))
    else:
        sys.exit(__doc__)
