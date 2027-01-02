"""Start, probe, compact and stop one sync service process tree.

`argv` starts the service in the foreground; `argv + ["compact"]` compacts its storage. The
service gets a clean environment holding only the FIELDLINE_* settings, PATH, HOME and the
locale. When `user` is given the tree runs under that account, in its own session, and stopping
it ends every process the account owns. Every tree runs under fixed resource limits (processes,
open files, file size) and, when started by root, is the first candidate of the kernel's
out-of-memory killer.
"""

import os
import pwd
import resource
import signal
import subprocess
import threading
import time

LOG_KEEP = 1 << 20
PRLIMIT = "/usr/bin/prlimit"
WANTED = (
    ("nproc", resource.RLIMIT_NPROC, 2048),
    ("nofile", resource.RLIMIT_NOFILE, 16384),
    ("fsize", resource.RLIMIT_FSIZE, 4 << 30),
    ("core", resource.RLIMIT_CORE, 0),
)


def limit_args():
    """prlimit options that only ever lower the limits this process already has."""
    out = []
    for name, which, want in WANTED:
        try:
            _soft, hard = resource.getrlimit(which)
        except (OSError, ValueError):
            continue
        value = want if hard == resource.RLIM_INFINITY else min(want, hard)
        out.append(f"--{name}={value}:{value}")
    return out


def _drain(pipe, keep):
    kept = 0
    buf = []
    try:
        while True:
            chunk = pipe.read(65536)
            if not chunk:
                break
            if kept < keep:
                buf.append(chunk[: keep - kept])
                kept += len(buf[-1])
    except (OSError, ValueError):
        pass
    finally:
        try:
            pipe.close()
        except OSError:
            pass
    return b"".join(buf)


def _memory_of(pid):
    """Proportional resident memory of one process (shared pages split between their users), or
    its resident set where the proportional figure is not available."""
    try:
        with open(f"/proc/{pid}/smaps_rollup", encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("Pss:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return 0


class Service:
    def __init__(self, argv, settings, cwd, endpoint, user=None, extra_env=None):
        self.argv = list(argv)
        if os.path.exists(PRLIMIT):
            self.argv = [PRLIMIT, *limit_args(), "--"] + self.argv
        self.cwd = cwd
        self.endpoint = endpoint
        self.user = user
        self.proc = None
        self.log = []
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "HOME": cwd,
        }
        env.update(extra_env or {})
        env.update(settings)
        self.env = env

    def _account(self):
        if self.user is None:
            return {}
        pw = pwd.getpwnam(self.user)
        return {
            "user": pw.pw_uid,
            "group": pw.pw_gid,
            "extra_groups": [],
            "umask": 0o077,
        }

    def _spawn(self, extra):
        proc = subprocess.Popen(
            self.argv + extra,
            cwd=self.cwd,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            **self._account(),
        )
        if os.geteuid() == 0:
            try:
                with open(
                    f"/proc/{proc.pid}/oom_score_adj", "w", encoding="ascii"
                ) as f:
                    f.write("1000")
            except OSError:
                pass
        holder = {}
        t = threading.Thread(
            target=lambda: holder.setdefault("log", _drain(proc.stdout, LOG_KEEP)),
            daemon=True,
        )
        t.start()
        return proc, holder, t

    def start(self, ready_timeout):
        """(True, seconds to ready) or (False, reason)."""
        t0 = time.monotonic()
        self.proc, self._holder, self._drainer = self._spawn([])
        while time.monotonic() - t0 < ready_timeout:
            if self.proc.poll() is not None:
                return (
                    False,
                    f"exited with status {self.proc.returncode} before it answered",
                )
            if self.endpoint.alive(timeout=2.0):
                return True, round(time.monotonic() - t0, 3)
            time.sleep(0.2)
        return False, f"no liveness answer within {ready_timeout} s"

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def compact(self, timeout):
        """Run the compaction command to the end: (ok, note)."""
        proc, _holder, drainer = self._spawn(["compact"])
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill_group(proc)
            return False, f"compaction did not finish within {timeout} s"
        drainer.join(5)
        if code != 0:
            return False, f"compaction exited with status {code}"
        return True, ""

    @staticmethod
    def _kill_group(proc):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                proc.wait(timeout=5)
                return
            except subprocess.TimeoutExpired:
                continue

    def stop(self):
        if self.proc is not None:
            self._kill_group(self.proc)
            self._drainer.join(5)
            self.log = [self._holder.get("log", b"")]
        if self.user is not None:
            kill_user(self.user)

    def memory_bytes(self):
        """Memory of every process of the service's account (or of its process group), counting
        shared pages once."""
        uid = pwd.getpwnam(self.user).pw_uid if self.user else None
        total = 0
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                st = os.stat("/proc/" + pid)
                if uid is not None and st.st_uid != uid:
                    continue
                if uid is None and os.getpgid(int(pid)) != (
                    self.proc.pid if self.proc else -1
                ):
                    continue
            except (OSError, ValueError):
                continue
            total += _memory_of(pid)
        return total


def kill_user(user):
    """End every process `user` owns; repeat until none is left (bounded)."""
    try:
        uid = pwd.getpwnam(user).pw_uid
    except KeyError:
        return
    for _ in range(20):
        found = False
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat("/proc/" + pid).st_uid != uid:
                    continue
                os.kill(int(pid), signal.SIGKILL)
                found = True
            except (OSError, ValueError):
                continue
        if not found:
            return
        time.sleep(0.1)
