"""The checking player: the lab's own player plus the fault and contention steps.

Extra step forms:
  {"hold": ID}                          the station stops answering Switchyard's calls (they are kept)
  {"release": ID, "count": N}           the station answers its N oldest held calls (default all), stays held
  {"unhold": ID}                        answers every held call and answers at once from now on
  {"kill": "between"}                   the service and every process of its user are killed now (R7.3 a)
  {"restart": true}                     start.sh again on the same data
  {"send": ..., "lose_answer": true}    the answer arrives, is kept aside, the service is killed, and the
                                        station queues the same call again under a new message id (R7.3 b)
  {"api": ..., "kill_after": true}      every station holds; after the API answer the service is killed and
                                        any call it sent meanwhile is lost (R7.3 c)
  {"parallel": [[STEP...], ...]}        each list runs in its own thread, with seeded jitter
  {"snapshot": [PATH...], "final": t}   a group of API reads
A "race" key on a send step tags its answer for the group-limit invariant.
"""

import os
import random
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import labcore

SETTLE = 0.04
QUIET_ROUNDS = 3
LIVE = []  # services started by run_program and not yet stopped


def ts_of(s):
    from datetime import datetime

    s = str(s)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return int(d.timestamp())


def user_pids(uid):
    """Live processes of `uid`, read from /proc; zombies are left out (they hold nothing and cannot act)."""
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/status", encoding="utf-8") as h:
                state, owner = None, None
                for line in h:
                    if line.startswith("State:"):
                        state = line.split()[1]
                    elif line.startswith("Uid:"):
                        owner = int(line.split()[1])
                        break
            if owner == uid and state != "Z":
                out.append(int(pid))
        except (OSError, ValueError, IndexError):
            continue
    return out


def kill_as(uid, gid):
    """kill(-1, SIGKILL) from a child that has become `uid`: every process of that user at once, without exec."""
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
            os.kill(-1, signal.SIGKILL)
        except OSError:
            pass
        os._exit(0)
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass


def reap():
    """Collects every exited child. Only the program's own process calls it: it is the subreaper of the services
    it starts, and it has no other children whose status matters."""
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def kill_user(user, within=30.0):
    """Kills every process of `user` until none is left, for up to `within` seconds; True when none is left."""
    if user is None:
        return True
    import pwd

    pw = pwd.getpwnam(user)
    t0 = time.time()
    while True:
        kill_as(pw.pw_uid, pw.pw_gid)
        for pid in user_pids(pw.pw_uid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                continue
        if not user_pids(pw.pw_uid):
            return True
        if time.time() - t0 > within:
            return False
        time.sleep(0.05)


def become_subreaper():
    """Orphans of the services this process starts become its children, so it can collect them (Linux)."""
    try:
        import ctypes

        ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)
    except (OSError, AttributeError):
        pass


class Service(labcore.Service):
    """start.sh in its own session, as the lane's own user when the checker runs as root."""

    def __init__(self, app_dir, data_dir, ports, log_path, home, user=None, path=None):
        super().__init__(
            app_dir, data_dir, ports[0], ports[1], ports[2], log_path=log_path
        )
        self.home = home
        self.user = user
        self.path = path or "/usr/local/bin:/usr/bin:/bin"

    def env(self):
        return {
            "PATH": self.path,
            "HOME": self.home,
            "TMPDIR": self.home,
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "SWITCHYARD_DATA": self.data_dir,
            "SWITCHYARD_OCPP_PORT": str(self.ports[0]),
            "SWITCHYARD_API_PORT": str(self.ports[1]),
            "SWITCHYARD_LABCLOCK": f"http://127.0.0.1:{self.ports[2]}",
        }

    def start(self, ready_within=15.0):
        self.kill_user()
        busy = [p for p in self.ports[:2] if labcore._port_open(p)]
        if busy:
            return False
        os.makedirs(self.data_dir, exist_ok=True)
        log = open(self.log_path, "ab")  # noqa: SIM115 (handed to the child, closed below)
        kw = {}
        if self.user is not None:
            import pwd

            pw = pwd.getpwnam(self.user)
            kw = {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}

            def limits():
                import resource

                resource.setrlimit(resource.RLIMIT_NPROC, (256, 256))
                resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
                resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 30, 1 << 30))

            kw["preexec_fn"] = limits
        try:
            self.proc = subprocess.Popen(
                ["/bin/bash", "start.sh"],
                cwd=self.app_dir,
                env=self.env(),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                **kw,
            )
        except OSError:
            log.close()
            return False
        log.close()
        t0 = time.time()
        while time.time() - t0 < ready_within:
            if self.proc.poll() is not None:
                return False
            if all(labcore._port_open(p) for p in self.ports[:2]):
                return True
            time.sleep(0.05)
        return False

    def kill_user(self):
        kill_user(self.user)

    def stop(self):
        if self.proc is not None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            self.proc = None
        self.kill_user()
        reap()
        t0 = time.time()
        while (
            any(labcore._port_open(p) for p in self.ports[:2]) and time.time() - t0 < 3
        ):
            time.sleep(0.05)


class GStation(labcore.Station):
    """A station that can hold Switchyard's calls unanswered."""

    def __init__(self, lab, sid):
        super().__init__(lab, sid)
        self.held = False
        self.held_calls = []

    def handle_call(self, frame):
        if self.held or self.lab.hold_all:
            self.held_calls.append(frame)
        else:
            self.answer(frame)


class GLab(labcore.Lab):
    OPS = labcore.Lab.OPS + (
        "hold",
        "release",
        "unhold",
        "kill",
        "restart",
        "parallel",
        "snapshot",
    )
    station_class = GStation

    def __init__(self, svc, ports, seed=0, deadline=None):
        super().__init__(ports[0], ports[1], ports[2])
        self.hold_all = False
        self.down = False
        self.svc = svc
        self.rng = random.Random(seed)
        self.violations = []
        self.lost = []
        self.deadline = deadline
        self.aborted = False

    def on_service_call(self, station, frame):
        """R6.2: a call that arrives while an earlier one is unanswered and not yet 30 s of lab time old."""
        now = ts_of(self.clock.now) if self.clock is not None else 0
        recv = getattr(station, "recv_at", None)
        if recv is None:
            recv = station.recv_at = {}
        recv[id(frame)] = now
        live = [f for f in station.unanswered[:-1] if now - recv.get(id(f), now) < 30]
        if live:
            self.violations.append(
                {
                    "station": station.id,
                    "call": frame[2],
                    "outstanding": [f[2] for f in live],
                }
            )

    def settle(self):
        if self.down:
            return
        quiet = 0
        rounds = 0
        while quiet < QUIET_ROUNDS and rounds < 60:
            rounds += 1
            m = self.mark()
            now = self.clock.now if self.clock is not None else None
            st, _ = (
                self.http("POST", "/lab/tick", {"now": now}, timeout=5.0)
                if now
                else (0, None)
            )
            if st != 200:
                time.sleep(0.1)
                return
            time.sleep(SETTLE)
            new = [f for f in self.since(m) if f["d"] == "in"]
            quiet = 0 if new else quiet + 1

    def _drop_connections(self):
        for s in self.stations.values():
            if s.ws is not None:
                try:
                    s.ws.close()
                except OSError:
                    pass
                s.ws = None
            s.unanswered, s.held_calls = [], []

    def _kill(self):
        self.svc.stop()
        self.down = True
        self._drop_connections()

    def after_connect(self, s):
        s.held_calls = []

    def op_kill(self, step):
        self._kill()
        return {"killed": step["kill"]}

    def op_restart(self, step):
        ok = self.svc.start()
        self.down = not ok
        return {"restarted": ok}

    def op_tick(self, step):
        if self.down:
            self.clock.now = step["tick"]
            return {"tick": step["tick"], "status": "down"}
        return super().op_tick(step)

    def op_hold(self, step):
        self.station(step["hold"]).held = True
        return {"held": True}

    def _release(self, s, n=None):
        calls = list(s.held_calls)
        if n is not None:
            calls = calls[:n]
        for f in calls:
            s.held_calls.remove(f)
            s.answer(f)
        return len(calls)

    def op_release(self, step):
        s = self.station(step["release"])
        return {"released": self._release(s, step.get("count"))}

    def op_unhold(self, step):
        s = self.station(step["unhold"])
        s.held = False
        return {"released": self._release(s)}

    def op_send(self, step):
        if not step.get("lose_answer"):
            res = super().op_send(step)
            if step.get("race"):
                res["race"] = step["race"]
            return res
        s = self.station(step["send"])
        res = self.call(s, step["action"], step.get("payload", {}), None)
        self.lost.append(
            {
                "station": s.id,
                "action": step["action"],
                "answer": res.get("answer"),
                "bind": step.get("bind"),
            }
        )
        self._kill()
        s.queue.insert(
            0, (step["action"], self.resolve(step.get("payload", {})), step.get("bind"))
        )
        return {"lost_answer": res.get("answer")}

    def op_api(self, step):
        if not step.get("kill_after"):
            return super().op_api(step)
        self.hold_all = True
        res = super().op_api(step)
        self._kill()
        self.hold_all = False
        return res

    def op_snapshot(self, step):
        out = []
        for path in step["snapshot"]:
            st, body = self.http("GET", path, None)
            out.append({"path": path, "status": st, "body": body})
        return {"snapshot": out, "final": bool(step.get("final"))}

    def op_parallel(self, step):
        lanes = step["parallel"]
        results = [[] for _ in lanes]
        jit = [random.Random(self.rng.random()) for _ in lanes]

        def run(k):
            for sub in lanes[k]:
                time.sleep(jit[k].random() * step.get("jitter_ms", 12) / 1000.0)
                op = next((o for o in self.OPS if o in sub), None)
                results[k].append(
                    getattr(self, "op_" + op)(sub) if op else {"error": "unknown"}
                )

        order = list(range(len(lanes)))
        self.rng.shuffle(order)
        th = [threading.Thread(target=run, args=(k,), daemon=True) for k in order]
        for t in th:
            t.start()
        for t in th:
            t.join(120)
        return {"parallel": results}

    def run_step(self, i, step):
        if self.deadline is not None and time.time() > self.deadline:
            self.aborted = True
            rec = {
                "i": i,
                "op": "aborted",
                "step": step,
                "result": {"aborted": True},
                "frames": [],
            }
            self.steps.append(rec)
            return rec
        return super().run_step(i, step)


def run_program(
    app_dir,
    program,
    case_dir,
    ports,
    seed=0,
    user=None,
    cap=90.0,
    path=None,
    data_name="data",
):
    """Plays one program against a fresh service with a new, empty case folder. Returns the transcript."""
    os.makedirs(case_dir)
    data = os.path.join(case_dir, data_name)
    home = os.path.join(case_dir, "home")
    os.makedirs(data)
    os.makedirs(home)
    if user is not None:
        import pwd

        pw = pwd.getpwnam(user)
        for d in (data, home):
            os.chown(d, pw.pw_uid, pw.pw_gid)
            os.chmod(d, 0o700)
        os.chmod(case_dir, 0o711)
    svc = Service(
        app_dir,
        data,
        ports,
        os.path.join(case_dir, "svc.log"),
        home,
        user=user,
        path=path,
    )
    t0 = time.time()
    lab = GLab(svc, ports, seed=seed, deadline=t0 + cap)
    lab.clock = labcore.LabClock(ports[2], program["start"])
    ready, t_ready = False, 0.0
    LIVE.append(svc)
    try:
        ready = svc.start()
        t_ready = time.time() - t0
        if ready:
            lab.play(program)
    finally:
        lab.close()
        svc.stop()
        LIVE.remove(svc)
        lab.clock.close()
    return {
        "steps": lab.steps,
        "ready": ready,
        "ready_s": round(t_ready, 3),
        "wall_s": round(time.time() - t0, 3),
        "violations": lab.violations,
        "lost": lab.lost,
        "aborted": lab.aborted,
    }
