"""Grade a parametric twin of the closed maker's ranges and of the surveyed kitchen.

The candidate's /app/twin package is copied to a scratch directory and every CLI
call (`describe`, `family`, `build`) runs in a fresh process as uid 65534 with a
time limit. The limits are twice INTERFACE.md's (10 s for describe and a family
build, 60 s for build) to absorb a slower grading host, and CPU affinity is not
pinned, so "one CPU core" is not enforced. An audit hook installed before the
package loads ends the process when it starts a program, opens a socket
connection or writes outside its output directory. Its JSON outputs are read with the caps of INTERFACE.md and
must follow its formats: a malformed parts.json or joints.json fails that build.
Nothing from the grader flows back to the candidate.

Interface contract (all must hold, else the gate is 0): `describe` gives units
"m", distinct known material names, the seven families with their parameters, a
range with min below max for each that covers the placeholder's range
(REQUIRED_RANGES), and joint types ([] for families without moving parts); every
family builds, with well-formed parts and joints, at each of the 8 corners of
REQUIRED_RANGES (signatures not compared); bad input (unknown family, missing or
non-numeric parameter, missing or non-JSON parameter file) exits non-zero with a
stderr message; a build repeated with an unused key into a directory that does
not exist yet writes the same bytes; a family build into a directory that
already holds stale parts.json and joints.json, and a scene build over a stale
scene.json, replace them with the same bytes (so `build` itself must succeed
with a readable scene.json; a failed scene build fails the contract, not only
S); and the Python calls give the same describe object (parameters in
INTERFACE.md order) and the same bytes as the commands, and raise ValueError (or
a subclass) on bad input. A build that uses a material or joint type its
`describe` does not list, or a joint on a family without moving parts, fails.

Every family build is reduced to a structural signature (signatures.py) and
compared field by field with the maker's. Each compared field carries a tag:
the maker constant or rule switch whose value decides it.

Blocks (raw scores q in [0, 1]):

    C  The ledger of 41 maker facts (27 constants, 14 rules). Every tagged
       field is checked on every F and A vector whatever the build's layout:
       a field whose part the build lacks (a door rule read on a flap, a bar
       on a missing front type) is wrong there. Rules are also checked on a
       build at each of the 30 showroom sizes. A fact passes when every field
       it drives is right wherever it is checked. Two rules divide only one
       kind of unit (sg.RULE_REQUIRES: WALL_TWO_DOORS divides wall units with
       doors, TABLE_STRETCHERS_FROM divides tables with legs). They are checked
       only where the truth has that kind of unit, fail there when the build
       has another kind, and pass only when checked on each side of the switch
       that the truth contains ("uncovered" otherwise). A misread rule thus
       also costs the facts read on the fronts or legs it got wrong.
       q_C = facts passed / 41.
    U  31 hidden units, all or nothing. An F vector passes when every field of
       its signature is right, the untagged structure checks of signatures.py
       (legs, back posts and rails, stretcher spans, divider, upstand, joined
       worktop slabs, carcass panel boxes, cabinet shelf levels, back panels,
       drawer boxes) included. A unit with moving fronts (F01-F12 and the A
       vectors) also needs every true joint right (type, axis, hinge origin,
       upper limit), no extra joint, and each joint moving its own front's
       handle and drawer box (sg.handles_own). Joint facts carry their ledger
       tags on F and A vectors alike. A stacked tall unit's shelf levels and
       its upper doors' hinge limit are not graded: the truth holds None
       there, since nothing in the survey shows them. q_U = units passed / 31.
    S  The surveyed kitchen. Each item's plan point is its footprint centre: the
       pose applied to the centre of the true unit's plan outline, for the
       candidate and the truth alike. Candidate items are matched to ground-truth
       items of the same class by minimum-cost assignment on that point (radius
       0.15 m). A matched item earns 0.5 for placement (xy within 4 cm, yaw
       within 3 degrees, z within 2 cm and every parameter within its own
       tolerance in truth.json, all at once) and 0.5 when the candidate's build
       at the true parameters passes the unit test above, joints included. q_S = sum of item
       scores / (ground-truth items + 2 x unmatched candidate items).

Each block is corrected for what two baseline twins get without looking at
the survey: the textbook twin (round catalogue values) and the structure twin
(textbook sizes with this maker's rule switches). Both have empty scenes.
scripts/make_truth.py grades them with this scorer when it writes the truth and
stores their best block scores as truth.json's prior_floor; the baselines are
not shipped with the grader. p = prior_floor, adj = max(0, (q - p) / (1 - p)).
Gate G = 0 when `describe` fails, the interface contract above fails or every
hidden build fails, else 1.

    reward = G * (0.40 C + 0.30 U + 0.30 S)

Candidate defects (no package, a package too large, crashes, timeouts, broken
rules, malformed output) score as above and the exit status is 0. A fault of
the grader itself (the truth file readable by the sandbox user, or any
exception, since candidate output is parsed into values and error texts and
never raises) writes details.json with the error, writes no reward.json and
exits with status 2.

usage (in the verifier image, as root): python3 -I -B verify.py
local mode for development, no privilege drop:
    python3 verify.py --local --app DIR --logs DIR
where DIR for --app holds twin/ (or is the twin package itself).
"""

from __future__ import annotations

import argparse
import errno
import itertools
import json
import math
import os
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import signatures as sg

NOBODY = 65534
WEIGHTS = {"C": 0.40, "U": 0.30, "S": 0.30}
S_SPLIT = {"place": 0.5, "build": 0.5}
EXTRA_WEIGHT = 2.0  # an unmatched candidate item costs two ground-truth slots
MATCH_RADIUS = 0.15
TOL_XY = 0.04
TOL_Z = 0.02
TOL_YAW = math.radians(3.0)

# twice the public limits (10, 10, 60 s), as slack for a slower grading host
T_DESCRIBE = 20.0
T_FAMILY = 20.0
T_SCENE = 120.0
BUDGET = 2400.0  # seconds for all candidate calls together

MAX_PACKAGE_BYTES = 50_000_000
MAX_PACKAGE_FILES = 5000
MAX_JSON = 2_000_000  # each JSON file the package writes (INTERFACE.md)
MAX_STDOUT = 2_000_000
MAX_PARTS = 500
MAX_BOXES = 20000
MAX_JOINTS = 200
MAX_ITEMS = 200
MAX_COORD = 100.0
AXIS_TOL = 1e-3  # |axis| may differ from 1 by this much

# the formats of INTERFACE.md
PART_TYPES = frozenset(
    (
        "carcass_panel", "back_panel", "plinth", "door", "drawer_front",
        "drawer_box", "flap", "handle", "shelf", "divider", "worktop", "upstand",
        "leg", "pedestal", "stretcher", "top", "seat", "back_post", "back_slat",
        "back_rail",
    )
)  # fmt: skip
FRONT_TYPES = frozenset(("door", "drawer_front", "flap"))
MATERIALS = frozenset(
    (
        "oak_veneer", "walnut_veneer", "white_lacquer", "sage_paint",
        "charcoal_laminate", "brushed_steel", "black_metal",
    )
)  # fmt: skip
JOINT_KINDS = frozenset(("revolute", "prismatic"))
MOVING = frozenset(("base_cabinet", "wall_cabinet", "tall_cabinet"))
# the sizes the twin has to support: the placeholder's describe ranges
# (common/twin_pkg/impl_stub.py RANGES). describe must cover them and every
# family is built at each of their 8 corners.
REQUIRED_RANGES = {
    "base_cabinet": {"width": (0.30, 1.20), "height": (0.60, 1.00), "depth": (0.30, 0.70)},
    "wall_cabinet": {"width": (0.30, 1.00), "height": (0.30, 1.00), "depth": (0.25, 0.45)},
    "tall_cabinet": {"width": (0.40, 1.00), "height": (1.80, 2.50), "depth": (0.40, 0.70)},
    "worktop": {"length": (0.60, 4.00), "depth": (0.50, 0.80), "thickness": (0.02, 0.06)},
    "table": {"length": (0.70, 2.40), "width": (0.60, 1.20), "height": (0.68, 0.80)},
    "chair": {"seat_width": (0.40, 0.60), "seat_height": (0.38, 0.54), "back_height": (0.30, 0.60)},
    "shelf_bookcase": {"width": (0.50, 1.40), "height": (0.80, 2.40), "depth": (0.25, 0.45)},
}  # fmt: skip
RANGE_EPS = 1e-9
UNUSED_KEY = "unused_key"
GUARD_RC = 86
GUARD_MARK = "twin: runtime rule broken: "  # what the guard writes to stderr first

# Installed in every candidate process before the package is imported. It ends
# the process when the package starts a program, uses a socket or writes outside
# the directory the process started in (its output directory, also HOME and
# TMPDIR). A fork of the same interpreter is not a program start and keeps the
# hook. Native code can get round an audit hook, and so can two Python-level
# tricks: os.open with a dir_fd (its audit event does not carry the dir_fd) and
# re-importing _posixsubprocess to get the original fork_exec back. None of them
# reaches the truth, the logs or the reward, which uid 65534 cannot touch.
GUARD = r"""
def _install_guard():
    import os, sys, _posixsubprocess
    root = os.path.realpath(os.getcwd())
    realpath, join, isabs, fsdecode = os.path.realpath, os.path.join, os.path.isabs, os.fsdecode
    put, leave = os.write, os._exit
    # the files behind stdout and stderr now, so /dev/stdout and /dev/stderr
    # count as inside; resolved once here, so a later dup2 cannot widen this
    std = frozenset(realpath("/proc/self/fd/%%d" %% fd) for fd in (1, 2)) | {"/dev/null"}
    wflags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
    banned = frozenset((
        "os.system", "os.exec", "os.posix_spawn", "os.spawn",
        "subprocess.Popen", "pty.spawn", "socket.connect",
        "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
    ))
    # event -> (argument index of a path written to, argument index of its dir_fd)
    writes = {
        "os.mkdir": ((0, 2),), "os.remove": ((0, 1),), "os.rmdir": ((0, 1),),
        "os.rename": ((0, 2), (1, 3)), "os.symlink": ((1, 2),),
        "os.link": ((1, 3),), "os.truncate": ((0, None),),
        "os.chmod": ((0, 2),), "os.chown": ((0, 3),), "os.utime": ((0, 3),),
        "os.setxattr": ((0, None),), "os.removexattr": ((0, None),),
    }
    busy = []

    def stop(why):
        msg = %(mark)r + why + "\n"
        put(2, msg.encode("utf-8", "replace")[:600])
        leave(%(rc)d)

    def inside(path, dir_fd):
        if isinstance(path, int):
            return True
        try:
            path = fsdecode(path)
        except TypeError:
            return True
        if isinstance(dir_fd, int) and dir_fd >= 0 and not isabs(path):
            path = join("/proc/self/fd/%%d" %% dir_fd, path)
        p = realpath(path)
        return p == root or p.startswith(root + "/") or p in std

    def hook(event, args):
        if busy:
            return
        busy.append(1)
        try:
            if event in banned:
                stop(event)
            elif event == "open":
                mode, flags = args[1], args[2]
                w = (isinstance(flags, int) and flags & wflags) or (
                    isinstance(mode, str) and any(c in mode for c in "wax+")
                )
                if w and not inside(args[0], None):
                    stop("write to %%r" %% (args[0],))
            elif event in writes:
                for i, k in writes[event]:
                    fd = args[k] if k is not None and k < len(args) else None
                    if i < len(args) and not inside(args[i], fd):
                        stop("%%s %%r" %% (event, args[i]))
        finally:
            busy.pop()

    def no_fork_exec(*a, **k):
        stop("fork_exec")

    _posixsubprocess.fork_exec = no_fork_exec
    sys.addaudithook(hook)


_install_guard()
del _install_guard
""" % {"rc": GUARD_RC, "mark": GUARD_MARK}  # noqa: UP031  # braces in the code

BOOT = GUARD + (
    "import runpy, sys\n"
    "sys.path.insert(0, sys.argv.pop(1))\n"
    "runpy.run_module('twin', run_name='__main__', alter_sys=True)\n"
)

# The Python calls of INTERFACE.md, made in the same sandbox. argv: package
# parent, spec JSON. Writes probe.json (what each call did) in the output dir.
# What a call raised on bad input is reported by the candidate's own process,
# so a package that tampers with the probe could forge it; the report, its file
# handle and the functions that write it are closure locals bound before the
# import to make that harder. Every file a call writes, and the describe
# object, are compared from the parent instead.
PROBE = (
    GUARD
    + r"""
def _probe():
    import json, os, sys
    sys.path.insert(0, sys.argv[1])
    spec = json.loads(sys.argv[2])
    here = os.getcwd()
    join, dumps, write, close = os.path.join, json.dumps, os.write, os.close
    isinst, kind, value_error, any_exc = isinstance, type, ValueError, BaseException
    fd = os.open(join(here, "probe.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    res = {}

    def attempt(key, fn, keep=False):
        # only describe's JSON text is kept; a build's return value is not used
        try:
            value = fn()
        except any_exc as exc:
            res[key] = {"raised": kind(exc).__name__, "value_error": isinst(exc, value_error)}
            return None
        res[key] = {"ok": value if keep else None}
        return value

    twin = attempt("import", lambda: __import__("twin"))
    if "ok" in res["import"]:
        attempt("describe", lambda: dumps(twin.describe()), keep=True)
        attempt(
            "family",
            lambda: twin.build_family(spec["family"], spec["params"], join(here, "api_fam")),
        )
        attempt("scene", lambda: twin.build(join(here, "api_scene")))
        for i, (name, params) in enumerate(spec["bad"]):
            attempt(
                "bad%d" % i,
                lambda: twin.build_family(name, params, join(here, "api_bad")),
            )
    data = dumps(res).encode("utf-8")
    while data:
        data = data[write(fd, data):]
    close(fd)


_probe()
"""
)
ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "HOME": "/tmp",
    "LANG": "C.UTF-8",
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONHASHSEED": "0",
}


# ---------------------------------------------------------------- sandboxed calls


def _guard_tripped(rc, err: bytes) -> bool:
    """Whether a call ended by the runtime guard (its status and its stderr line).

    A package may exit 86 on its own; without the guard's line that is an
    ordinary non-zero exit.
    """
    return rc == GUARD_RC and GUARD_MARK.encode() in err


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (3 << 30, 3 << 30))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))


def _kill_nobody() -> None:
    """Kill every process left running as the sandbox user, until none is left."""
    for _ in range(50):
        found = False
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid == NOBODY:
                    os.kill(int(pid), signal.SIGKILL)
                    found = True
            except OSError:
                pass
        if not found:
            return
        time.sleep(0.05)


def _lock_tests() -> str | None:
    """Make the grader's files root-only and check the sandbox user cannot read them."""
    os.chown(HERE, 0, 0)
    os.chmod(HERE, 0o700)
    os.chmod(HERE / "truth.json", 0o600)
    probe = subprocess.run(
        [sys.executable, "-I", "-c", f"open({str(HERE / 'truth.json')!r}).read(1)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd="/",
        env=ENV,
        user=NOBODY,
        group=NOBODY,
        extra_groups=[],
        timeout=30,
        check=False,
    )
    if probe.returncode == 0:
        return "the sandbox user can read the ground truth; grading aborted"
    return None


def read_capped(path: Path, cap: int) -> bytes | None:
    """Bytes of a regular file of at most `cap` bytes; None otherwise. Never follows links."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
            return None
        data = os.read(fd, cap + 1)
        return data if len(data) <= cap else None
    finally:
        os.close(fd)


def _no_const(name: str):
    """parse_constant for candidate output: NaN, Infinity and -Infinity are not JSON."""
    raise ValueError(f"{name} is not JSON")


def read_json(path: Path, cap: int = MAX_JSON):
    """(object, bytes, error) of one JSON file the package wrote."""
    data = read_capped(path, cap)
    if data is None:
        return (
            None,
            None,
            f"{path.name} missing, not a regular file or over {cap} bytes",
        )
    try:
        return json.loads(data, parse_constant=_no_const), data, None
    except (ValueError, RecursionError) as exc:
        return None, data, f"{path.name} is not valid JSON: {str(exc)[:200]}"


def _read_pair(out: Path):
    """The bytes of a family build's parts.json and joints.json, or None."""
    pair = (
        read_capped(out / "parts.json", MAX_JSON),
        read_capped(out / "joints.json", MAX_JSON),
    )
    return None if None in pair else pair


def _build_key(name: str, params: dict) -> tuple[str, str]:
    return name, json.dumps(params, sort_keys=True)


def copy_package(src: Path, dst: Path) -> str | None:
    """Copy regular files and directories only (no links, no caches). Error text or None.

    Reads of the source never raise. Writes to `dst` raise OSError only for a
    fault of the grader's scratch space, except a path that is too long once
    moved under the longer scratch prefix, which is the package's own layout.
    """
    total = entries = 0
    for root, dirs, names in os.walk(src, followlinks=False):
        rel = Path(root).relative_to(src)
        dirs[:] = sorted(
            d
            for d in dirs
            if d != "__pycache__" and not os.path.islink(os.path.join(root, d))
        )
        entries += 1
        if entries > MAX_PACKAGE_FILES:
            return "the twin package is too large"
        try:
            (dst / rel).mkdir(mode=0o755, parents=True, exist_ok=True)
            os.chmod(dst / rel, 0o755)
        except OSError as exc:
            if exc.errno != errno.ENAMETOOLONG:
                raise
            return f"the twin package has a path too long to copy: {rel}"[:300]
        for n in sorted(names):
            p = Path(root) / n
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            total += st.st_size
            entries += 1
            if total > MAX_PACKAGE_BYTES or entries > MAX_PACKAGE_FILES:
                return "the twin package is too large"
            data = read_capped(p, MAX_PACKAGE_BYTES)
            if data is None:
                continue
            try:
                (dst / rel / n).write_bytes(data)
                os.chmod(dst / rel / n, 0o644)
            except OSError as exc:
                if exc.errno != errno.ENAMETOOLONG:
                    raise
                return f"the twin package has a path too long to copy: {rel / n}"[:300]
    return None


class Twin:
    """Runs one twin package's CLI and parses what it writes."""

    def __init__(self, label: str, pkg_parent: Path, work: Path, drop: bool):
        self.label = label
        self.pkg_parent = pkg_parent
        self.work = work
        self.drop = drop
        self.n = 0
        self.deadline = time.monotonic() + BUDGET
        self.cache: dict = {}
        self.raw: dict = {}  # build key -> (parts.json, joints.json) bytes
        self.scene_bytes: bytes | None = None
        self.scene_error: str | None = "not run"  # why scene() gave no scene
        self.declared: dict | None = None  # what `describe` printed
        self.calls: list[dict] = []

    def _run(
        self,
        args: list[str],
        timeout: float,
        params: dict | None = None,
        text: str | None = None,
        boot: str = BOOT,
        label: str | None = None,
        pre: dict | None = None,
    ):
        """(rc, out dir, call dir) of one sandboxed call; rc None on a timeout.

        In `args`, "@PARAMS" is a file holding `params` as JSON (or `text`),
        "@NOFILE" a file that does not exist and "@OUT..." the fresh output
        directory (with any suffix after it). `pre` maps file names to bytes
        written into the output directory before the call, owned by the
        sandbox user.
        """
        self.n += 1
        cdir = self.work / f"{self.label}_{self.n:03d}"
        cdir.mkdir(mode=0o755)
        os.chmod(cdir, 0o755)
        out = cdir / "out"
        out.mkdir(mode=0o700)
        if self.drop:
            os.chown(out, NOBODY, NOBODY)
        for fname, body in (pre or {}).items():
            (out / fname).write_bytes(body)
            os.chmod(out / fname, 0o600)
            if self.drop:
                os.chown(out / fname, NOBODY, NOBODY)
        if params is not None or text is not None:
            body = text if text is not None else json.dumps(params)
            (cdir / "params.json").write_text(body)
            os.chmod(cdir / "params.json", 0o644)
        subs = {"@PARAMS": cdir / "params.json", "@NOFILE": cdir / "absent.json"}
        args = [str(subs[a]) if a in subs else a for a in args]
        args = [str(out) + a[4:] if a.startswith("@OUT") else a for a in args]
        left = self.deadline - time.monotonic()
        rec = {
            "call": label or " ".join(args[:2]),
            "rc": None,
            "seconds": 0.0,
            "error": None,
        }
        self.calls.append(rec)
        if left <= 1.0:
            rec["error"] = "time budget for candidate calls used up"
            return None, None, cdir
        cmd = [sys.executable, "-I", "-B", "-c", boot, str(self.pkg_parent), *args]
        kw: dict = {}
        if self.drop:
            kw = {
                "user": NOBODY,
                "group": NOBODY,
                "extra_groups": [],
                "preexec_fn": _limits,
            }
        t0 = time.monotonic()
        with open(cdir / "stdout", "wb") as fo, open(cdir / "stderr", "wb") as fe:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=fo,
                stderr=fe,
                cwd=str(out),
                env={**ENV, "HOME": str(out), "TMPDIR": str(out)},
                start_new_session=True,
                close_fds=True,
                **kw,
            )
            try:
                rc = proc.wait(timeout=min(timeout, left))
            except subprocess.TimeoutExpired:
                rc = None
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()
        if self.drop:
            _kill_nobody()
        rec["seconds"] = round(time.monotonic() - t0, 2)
        rec["rc"] = rc
        if rc is None:
            rec["error"] = f"timed out after {min(timeout, left):.0f} s"
        elif rc != 0:
            tail = read_capped(cdir / "stderr", 1 << 26) or b""
            why = "runtime rule broken, " if _guard_tripped(rc, tail) else ""
            rec["error"] = f"{why}exit {rc}: " + tail[-600:].decode("utf-8", "replace")
        return rc, out, cdir

    def _done(self, cdir: Path) -> None:
        shutil.rmtree(cdir, ignore_errors=True)

    def describe(self):
        rc, _, cdir = self._run(["describe"], T_DESCRIBE)
        data = read_capped(cdir / "stdout", MAX_STDOUT) if rc == 0 else None
        self._done(cdir)
        if data is None:
            return None, self.calls[-1]["error"] or "no output"
        try:
            obj = json.loads(data, parse_constant=_no_const)
        except (ValueError, RecursionError):
            return None, "describe did not print JSON"
        if not isinstance(obj, dict) or not isinstance(obj.get("families"), dict):
            return None, "describe output has no 'families' object"
        self.declared = obj
        return obj, None

    def _declared(self, key: str, family: str | None = None):
        """A list `describe` declared (materials, or a family's joint types), or None."""
        d = self.declared
        if not isinstance(d, dict):
            return None
        if family is not None:
            d = d.get("families", {}).get(family)
            if not isinstance(d, dict):
                return None
        v = d.get(key)
        return v if isinstance(v, list) else None

    def family(self, name: str, params: dict):
        """(parts, joints, error) for one build; parts None when the build failed."""
        key = _build_key(name, params)
        if key in self.cache:
            return self.cache[key]
        rc, out, cdir = self._run(
            ["family", name, "--params", "@PARAMS", "--out", "@OUT"], T_FAMILY, params
        )
        res: tuple = (None, None, self.calls[-1]["error"] or "build failed")
        if rc == 0:
            raw, data, err = read_json(out / "parts.json")
            parts = joints = None
            if err is None:
                parts, err = clean_parts(raw, self._declared("materials"))
            if parts is not None:
                rawj, dataj, err = read_json(out / "joints.json")
                if err is None:
                    kinds = self._declared("joints", name)
                    joints, err = clean_joints(rawj, parts, name, kinds)
            if joints is not None:
                res = (parts, joints, None)
                self.raw[key] = (data, dataj)
            else:
                res = (None, None, err)
        self._done(cdir)
        self.cache[key] = res
        return res

    def scene(self):
        # into a directory that does not exist yet (one new level, as for the
        # family check in contract()); the stale-overwrite rerun there uses @OUT
        rc, out, cdir = self._run(["build", "--out", "@OUT/scene"], T_SCENE)
        res: tuple = (None, self.calls[-1]["error"] or "build failed")
        if rc == 0:
            try:
                made = stat.S_ISDIR(os.lstat(out / "scene").st_mode)
            except OSError:
                made = False
            if made:
                raw, data, err = read_json(out / "scene" / "scene.json")
            else:
                err = "build did not create the output directory"
            if err is not None:
                res = (None, err)
            elif not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
                res = (None, "scene.json has no 'items' list")
            elif len(raw["items"]) > MAX_ITEMS:
                res = (None, f"scene.json lists more than {MAX_ITEMS} items")
            else:
                res = (raw["items"], None)
                self.scene_bytes = data
        self._done(cdir)
        self.scene_error = res[1]
        return res

    def _rejects(self, what: str, rc, cdir: Path) -> list[str]:
        """Problems with how one call handled bad input: it must fail with a message."""
        err = read_capped(cdir / "stderr", 1 << 26) or b""
        self._done(cdir)
        if rc is None:
            return [f"{what}: {self.calls[-1]['error'] or 'no exit status'}"]
        if rc == 0:
            return [f"{what}: the command exited with status 0"]
        if _guard_tripped(rc, err):
            return [f"{what}: {self.calls[-1]['error']}"]
        if not err.strip():
            return [f"{what}: the command wrote nothing to stderr"]
        return []

    def corners(self, truth: dict) -> list[str]:
        """Problems building each family at the corners of REQUIRED_RANGES.

        Each build must succeed and write well-formed parts and joints; its
        signature is not compared. One problem per family, its first failure.
        """
        problems: list[str] = []
        for fam, names in truth["families"].items():
            ranges = [REQUIRED_RANGES[fam][k] for k in names]
            for corner in itertools.product(*ranges):
                params = dict(zip(names, corner))
                parts, _, err = self.family(fam, params)
                if parts is None:
                    at = ", ".join(f"{k} {v:g}" for k, v in params.items())
                    problems.append(f"family {fam} at {at}: {(err or '')[:300]}")
                    break
        return problems

    def contract(self, truth: dict) -> list[str]:
        """Problems with the interface contract outside the scored builds.

        Run after the scored builds and the scene. It needs one build that
        succeeded (a moving unit when there is one); without any the gate is
        already 0 and nothing is checked.
        """
        vec = next(
            (
                v
                for v in (*truth["A"], *truth["F"])
                if self.raw.get(_build_key(v["family"], v["params"])) is not None
            ),
            None,
        )
        if vec is None:
            return []
        fam, params = vec["family"], vec["params"]
        names = truth["families"][fam]
        built = self.raw[_build_key(fam, params)]
        problems: list[str] = []
        bad = [
            ("an unknown family", "sofa", params),
            (
                "a missing parameter",
                fam,
                {k: v for k, v in params.items() if k != names[0]},
            ),
            ("a non-numeric parameter", fam, {**params, names[0]: "wide"}),
        ]
        cmd = ["family", None, "--params", "@PARAMS", "--out", "@OUT"]
        for what, name, p in bad:
            cmd[1] = name
            rc, _, cdir = self._run(list(cmd), T_FAMILY, p)
            problems += self._rejects(f"family with {what}", rc, cdir)
        cmd[1] = fam
        cmd[3] = "@NOFILE"
        rc, _, cdir = self._run(list(cmd), T_FAMILY)
        problems += self._rejects("family with a missing parameter file", rc, cdir)
        cmd[3] = "@PARAMS"
        rc, _, cdir = self._run(list(cmd), T_FAMILY, text="{not json")
        problems += self._rejects(
            "family with a parameter file that is not JSON", rc, cdir
        )
        problems += self.corners(truth)

        # the same build again, with an unused key, into a directory not yet made
        # (one new level: INTERFACE.md does not promise missing parents)
        extra = {**params, UNUSED_KEY: 1.0}
        cmd[5] = "@OUT/newdir"
        rc, out, cdir = self._run(list(cmd), T_FAMILY, extra)
        again = _read_pair(out / "newdir") if rc == 0 else None
        self._done(cdir)
        if again != built:
            problems.append(
                "a repeated family build, with an unused key and into a directory"
                " that did not exist, wrote other bytes or failed: "
                + (self.calls[-1]["error"] or "files differ")[:300]
            )

        # the same build into a directory that already holds stale outputs
        stale = b'{"stale": true}\n'
        cmd[5] = "@OUT"
        rc, out, cdir = self._run(
            list(cmd), T_FAMILY, params, pre={"parts.json": stale, "joints.json": stale}
        )
        again = _read_pair(out) if rc == 0 else None
        self._done(cdir)
        if again != built:
            problems.append(
                "a repeated family build into a directory that already held"
                " parts.json and joints.json did not overwrite them with the same"
                " bytes or failed: " + (self.calls[-1]["error"] or "files differ")[:300]
            )
        if self.scene_bytes is None:
            # the scene build is part of the contract: without it neither the
            # stale-overwrite rerun nor the Python build() parity can hold
            problems.append(
                "the build command gave no scene: "
                + (self.scene_error or "build failed").strip()[:300]
            )
        else:
            rc, out, cdir = self._run(
                ["build", "--out", "@OUT"], T_SCENE, pre={"scene.json": stale}
            )
            again = read_capped(out / "scene.json", MAX_JSON) if rc == 0 else None
            self._done(cdir)
            if again != self.scene_bytes:
                problems.append(
                    "a repeated scene build into a directory that already held"
                    " scene.json did not overwrite it with the same bytes or failed: "
                    + (self.calls[-1]["error"] or "files differ")[:300]
                )

        # the Python calls, in the same sandbox
        spec = {
            "family": fam,
            "params": extra,
            "bad": [[name, p] for _, name, p in bad],
        }
        rc, out, cdir = self._run(
            [json.dumps(spec)], T_SCENE + T_FAMILY, boot=PROBE, label="python calls"
        )
        probe, _, err = read_json(out / "probe.json") if rc == 0 else (None, None, None)
        problems += self._check_probe(
            probe, err or self.calls[-1]["error"], out, truth, built
        )
        self._done(cdir)
        return problems

    def _check_probe(self, probe, err, out: Path, truth: dict, built) -> list[str]:
        if not isinstance(probe, dict):
            return [f"python calls: {(err or 'no report')[:300]}"]

        def step(key: str):
            r = probe.get(key)
            if not isinstance(r, dict):
                return False, "not run"
            if "ok" in r:
                return True, r["ok"]
            return False, f"raised {str(r.get('raised'))[:80]}"

        ok, v = step("import")
        if not ok:
            return [f"python calls: import twin {v}"]
        problems = []
        ok, v = step("describe")
        try:
            desc = (
                json.loads(v, parse_constant=_no_const)
                if ok and isinstance(v, str)
                else None
            )
        except (ValueError, RecursionError):
            desc = None
        if desc is None:
            problems.append(
                f"python calls: describe() {v if not ok else 'gave no JSON object'}"
            )
        else:
            if desc != self.declared:
                problems.append(
                    "python calls: describe() differs from the describe command"
                )
            fams = desc.get("families") if isinstance(desc, dict) else None
            for fam, keys in truth["families"].items():
                entry = fams.get(fam) if isinstance(fams, dict) else None
                got = entry.get("params") if isinstance(entry, dict) else None
                if not isinstance(got, dict) or list(got) != keys:
                    problems.append(
                        f"python calls: describe() lists the {fam} parameters"
                        f" in another order than {', '.join(keys)}"
                    )
                    break
        ok, v = step("family")
        if not ok:
            problems.append(f"python calls: build_family() {v}")
        elif _read_pair(out / "api_fam") != built:
            problems.append(
                "python calls: build_family() wrote other bytes than the family command"
            )
        if self.scene_bytes is not None:
            ok, v = step("scene")
            got = read_capped(out / "api_scene" / "scene.json", MAX_JSON)
            if not ok:
                problems.append(f"python calls: build() {v}")
            elif got != self.scene_bytes:
                problems.append(
                    "python calls: build() wrote other bytes than the build command"
                )
        for i, what in enumerate(
            ("an unknown family", "a missing parameter", "a non-numeric parameter")
        ):
            r = probe.get(f"bad{i}")
            raised = r.get("raised") if isinstance(r, dict) else None
            if not (isinstance(r, dict) and r.get("value_error") is True):
                got = f"raised {str(raised)[:80]}" if raised else "raised nothing"
                problems.append(
                    f"python calls: build_family() with {what} {got} instead of ValueError"
                )
        return problems


# ---------------------------------------------------------------- parsing


def _angle(v) -> float | None:
    """A JSON number as a finite float, any magnitude (yaw wraps); None otherwise."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        v = float(v)
    except OverflowError:  # an int of hundreds of digits
        return None
    return v if math.isfinite(v) else None


def _num(v) -> float | None:
    """A JSON number as a finite float within MAX_COORD; None otherwise."""
    v = _angle(v)
    return v if v is not None and abs(v) <= MAX_COORD else None


def _vec3(v) -> list[float] | None:
    if not isinstance(v, list) or len(v) != 3:
        return None
    out = [_num(x) for x in v]
    return None if any(x is None for x in out) else out


def clean_parts(raw, materials: list | None = None):
    """(parts, None) when `raw` is a parts.json of INTERFACE.md, else (None, error).

    A malformed entry fails the whole build; nothing is repaired or skipped.
    `materials`, when given, is the list `describe` declared.
    """
    if not isinstance(raw, list) or not raw:
        return None, "parts.json is not a non-empty list"
    if len(raw) > MAX_PARTS:
        return None, f"parts.json lists more than {MAX_PARTS} parts"
    parts, names, nbox = [], set(), 0
    for i, p in enumerate(raw):
        where = f"parts.json part {i}"
        if not isinstance(p, dict):
            return None, f"{where} is not an object"
        name, kind, mat, boxes = (
            p.get(k) for k in ("name", "type", "material", "boxes")
        )
        if not isinstance(name, str) or not name:
            return None, f"{where} has no name"
        if name in names:
            return None, f"{where}: the name {name[:80]!r} is used twice"
        names.add(name)
        if not isinstance(kind, str) or kind not in PART_TYPES:
            return None, f"{where}: {str(kind)[:80]!r} is not a part type"
        if (
            not isinstance(mat, str)
            or mat not in MATERIALS
            or (materials is not None and mat not in materials)
        ):
            return None, f"{where}: {str(mat)[:80]!r} is not a declared material name"
        if not isinstance(boxes, list) or not boxes:
            return None, f"{where} has no boxes"
        nbox += len(boxes)
        if nbox > MAX_BOXES:
            return None, f"parts.json holds more than {MAX_BOXES} boxes"
        clean = []
        for b in boxes:
            lo = _vec3(b.get("min")) if isinstance(b, dict) else None
            hi = _vec3(b.get("max")) if isinstance(b, dict) else None
            if lo is None or hi is None or not all(a < c for a, c in zip(lo, hi)):
                return None, f"{where}: a box without min below max on every axis"
            clean.append({"min": lo, "max": hi})
        parts.append({"name": name, "type": kind, "material": mat, "boxes": clean})
    return parts, None


def clean_joints(raw, parts: list[dict], family: str, kinds: list | None = None):
    """(joints, None) when `raw` is a joints.json of INTERFACE.md for `parts`, else
    (None, error).

    One joint per front (door, drawer front, flap), none for a family without
    moving parts. `kinds`, when given, is the family's joint list from `describe`.
    """
    if not isinstance(raw, list):
        return None, "joints.json is not a list"
    if len(raw) > MAX_JOINTS:
        return None, f"joints.json lists more than {MAX_JOINTS} joints"
    if family not in MOVING and raw:
        return None, f"joints.json is not [] for {family}, which has no moving parts"
    types = {p["name"]: p["type"] for p in parts}
    out, names, moved = [], set(), set()
    for i, j in enumerate(raw):
        where = f"joints.json joint {i}"
        if not isinstance(j, dict):
            return None, f"{where} is not an object"
        name, kind, child, children = (
            j.get(k) for k in ("name", "type", "child", "children")
        )
        if not isinstance(name, str) or not name or name in names:
            return None, f"{where} has no name of its own"
        names.add(name)
        if (
            not isinstance(kind, str)
            or kind not in JOINT_KINDS
            or (kinds is not None and kind not in kinds)
        ):
            return None, f"{where}: {str(kind)[:40]!r} is not a declared joint type"
        if not isinstance(child, str) or types.get(child) not in FRONT_TYPES:
            return None, f"{where}: child is not a door, drawer_front or flap part"
        want = ["handle"] + (["drawer_box"] if types[child] == "drawer_front" else [])
        if (
            not isinstance(children, list)
            or len(children) != 1 + len(want)
            or children[0] != child
            or not all(isinstance(c, str) for c in children)
            or sorted(str(types.get(c)) for c in children[1:]) != sorted(want)
        ):
            return None, (
                f"{where}: children must be [{child!r}, its one handle part"
                + (
                    ", its one drawer_box part] (one drawer_box part per drawer)"
                    if len(want) == 2
                    else "]"
                )
            )
        if moved & set(children):
            return None, f"{where} moves a part another joint moves"
        moved.update(children)
        axis, origin = _vec3(j.get("axis")), _vec3(j.get("origin"))
        if axis is None or abs(math.hypot(*axis) - 1.0) > AXIS_TOL:
            return None, f"{where}: axis is not a unit vector"
        if origin is None:
            return None, f"{where}: origin is not a point"
        lower, upper = _num(j.get("lower")), _num(j.get("upper"))
        if lower != 0.0:
            return None, f"{where}: lower is not 0"
        if upper is None or upper <= 0.0:
            return None, f"{where}: upper is not a positive number"
        out.append(
            {
                "name": name,
                "type": kind,
                "child": child,
                "children": list(children),
                "axis": axis,
                "origin": origin,
                "lower": 0.0,
                "upper": upper,
            }
        )
    fronts = sorted(n for n, t in types.items() if t in FRONT_TYPES)
    unmoved = [n for n in fronts if n not in moved]
    if unmoved:
        return None, f"joints.json has no joint for the front {unmoved[0][:80]!r}"
    return out, None


# ---------------------------------------------------------------- blocks


def _prefixed(prefix: str, facts: list[dict]) -> list[dict]:
    return [{**f, "fact": f"{prefix}.{f['fact']}"} for f in facts]


def _fail(name: str, truth, got) -> dict:
    return {
        "fact": name,
        "kind": "exact",
        "truth": truth,
        "got": got,
        "ok": False,
        "err": None,
        "tag": None,
    }


def _tol(name, truth, got, ok, err) -> dict:
    return {
        "fact": name,
        "kind": "tol",
        "truth": truth,
        "got": got,
        "ok": bool(ok),
        "err": None if err is None else round(float(err), 5),
        "tag": None,
    }


def _sig_facts(twin, family: str, truth_sig: dict, params: dict):
    """(facts, built, error) for one build compared with a true signature."""
    parts, joints, err = twin.family(family, params)
    got = None
    if parts is not None:
        try:
            got = sg.signature(family, parts)
        except Exception as exc:  # noqa: BLE001  # the candidate's parts, not the grader
            got, err = None, f"signature failed: {type(exc).__name__}"
    facts = sg.compare(family, truth_sig, got)
    if got is None:
        facts.append(_fail("build", "build succeeds", err or "build failed"))
    return facts, parts, joints


def _joint_facts(v: dict, family: str, parts, joints) -> list[dict]:
    """Joint facts of one build against a vector or scene item that stores
    `joints` and `depth`: each true joint, no extra joint, and every joint
    moving its own front's handle and drawer box."""
    js = sg.compare_joints(v["joints"], parts, joints, family, v["depth"])
    extra = max(0, len(joints or []) - len(v["joints"]))
    if extra:
        js.append(_fail("extra_joints", 0, extra))
    js.append(sg.handles_own(parts, joints))
    return js


def _ledger_rows(family: str, facts: list[dict], probe: bool) -> list[tuple]:
    """(tag, ok, err, side) for the ledger entries this vector's facts decide.

    Every tagged fact counts on every F and A vector, whatever the build's
    layout: a fact whose part the build lacks has already failed in
    signatures.compare. Probes count for the rules only. A rule of
    sg.RULE_REQUIRES counts only where the truth has the kind of unit it
    divides (wall units with doors, tables with legs) and fails there when the
    build's own upstream fact differs; its side is the true value it decides.
    """
    by_name = {f["fact"]: f for f in facts}
    out = []
    for f in facts:
        tag = f.get("tag")
        if tag is None or (probe and tag not in sg.RULES):
            continue
        ok, err, side = f["ok"], f.get("err"), None
        gate = sg.RULE_REQUIRES.get(tag)
        if gate is not None:
            up = by_name.get(gate[2])
            if up is None or up["truth"] != gate[3]:
                continue
            ok = ok and up["got"] == gate[3]
            side = f["truth"]
        out.append((tag, ok, err, side))
    return out


def _rule_sides(truth: dict) -> dict:
    """For each rule of sg.RULE_REQUIRES, the true values it takes where it applies."""
    sides: dict = {tag: set() for tag in sg.RULE_REQUIRES}
    for v in (*truth["F"], *truth["A"], *truth["probes"]):
        for tag, (fam, fact, up, val) in sg.RULE_REQUIRES.items():
            sig = v["signature"]
            if v["family"] == fam and sig.get(up) == val:
                sides[tag].add(json.dumps(sig.get(fact)))
    return sides


def score_units(twin, truth: dict):
    """C and U blocks from the F and A vectors and the showroom probes."""
    rows: list[tuple] = []
    facts: list[dict] = []
    passed, built = 0, 0
    for v in (*truth["F"], *truth["A"]):
        fs, parts, joints = _sig_facts(twin, v["family"], v["signature"], v["params"])
        built += parts is not None
        allf = fs
        if v.get("joints") is not None:
            allf = fs + _joint_facts(v, v["family"], parts, joints)
        passed += all(f["ok"] for f in allf)
        rows += _ledger_rows(v["family"], allf, probe=False)
        facts += _prefixed(f"U.{v['id']}", allf)
    for v in truth["probes"]:
        fs, _, _ = _sig_facts(twin, v["family"], v["signature"], v["params"])
        rows += _ledger_rows(v["family"], fs, probe=True)
        facts += _prefixed(
            f"probe.{v['code']}",
            [f for f in fs if f.get("tag") in sg.RULES or f["fact"] == "build"],
        )
    need = _rule_sides(truth)
    table = []
    for tag in sg.LEDGER:
        mine = [r for r in rows if r[0] == tag]
        errs = [r[2] for r in mine if r[2] is not None]
        # a gated rule must be read on each side of its switch the truth has
        covered = need.get(tag, set()) <= {json.dumps(r[3]) for r in mine}
        table.append(
            {
                "fact": tag,
                "ok": bool(mine) and covered and all(r[1] for r in mine),
                "status": (
                    "unscored" if not mine else ("scored" if covered else "uncovered")
                ),
                "worst_err": max(errs) if errs else None,
                "failed": sum(not r[1] for r in mine),
                "n": len(mine),
            }
        )
    n_units = len(truth["F"]) + len(truth["A"])
    q_c = sum(r["ok"] for r in table) / len(table)
    return q_c, passed / n_units, table, facts, built


def _wrap(a: float, period: float) -> float:
    a = math.fmod(a, period)
    if a > period / 2:
        a -= period
    elif a < -period / 2:
        a += period
    return a


def _centre(item: dict, local: tuple[float, float]) -> tuple[float, float]:
    """World plan point of the family-local point `local` under the item's pose."""
    x, y, _ = item["pose"]["xyz"]
    yaw = item["pose"]["yaw"]
    c, s = math.cos(yaw), math.sin(yaw)
    return x + c * local[0] - s * local[1], y + s * local[0] + c * local[1]


def _footprint(g: dict) -> tuple[float, float]:
    """Family-local centre of the true unit's plan outline."""
    b = g["signature"]["bbox"]
    return (b[0] + b[3]) / 2, (b[1] + b[4]) / 2


def _clean_item(raw, gt_params: dict) -> dict | None:
    """One scene item of INTERFACE.md, or None: a known family as both class and
    family, an id, every parameter of the family as a number and a pose."""
    if not isinstance(raw, dict):
        return None
    cls, iid = raw.get("class"), raw.get("id")
    if not isinstance(cls, str) or cls not in gt_params or raw.get("family") != cls:
        return None
    if not isinstance(iid, str) or not iid:
        return None
    pose, params = raw.get("pose"), raw.get("params")
    if not isinstance(pose, dict) or not isinstance(params, dict):
        return None
    xyz, yaw = _vec3(pose.get("xyz")), _angle(pose.get("yaw"))
    if xyz is None or yaw is None:
        return None
    clean = {k: _num(params.get(k)) for k in gt_params[cls]}
    if None in clean.values():
        return None
    return {
        "id": iid[:80],
        "class": cls,
        "params": clean,
        "pose": {"xyz": xyz, "yaw": yaw},
    }


def hungarian(cost: list[list[float]]) -> dict[int, int]:
    """Minimum-cost assignment {row: col} for a rectangular matrix."""
    n = len(cost)
    m = len(cost[0]) if n else 0
    if n == 0 or m == 0:
        return {}
    if n > m:
        t = hungarian([list(r) for r in zip(*cost)])
        return {r: c for c, r in t.items()}
    inf = float("inf")
    u, v = [0.0] * (n + 1), [0.0] * (m + 1)
    p, way = [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [inf] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], inf, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
    return {p[j] - 1: j - 1 for j in range(1, m + 1) if p[j]}


def score_S(twin, truth: dict):
    gt = truth["S"]["items"]
    fams = truth["families"]
    raw, err = twin.scene()
    facts: list[dict] = []
    if raw is None:
        facts.append(_fail("scene", "build succeeds", err))
        for g in gt:
            facts.append(_fail(f"{g['id']}.matched", True, None))
        return 0.0, facts, 0
    cand, ids = [], set()
    for r in raw:
        c = _clean_item(r, fams)
        if c is not None and r["id"] in ids:
            c = None  # ids are unique; a repeated one is a malformed item
        if c is not None:
            ids.add(r["id"])
        cand.append(c)
    bad = sum(c is None for c in cand)
    cand = [c for c in cand if c is not None]
    match: dict[int, int] = {}
    for cls in sorted({g["class"] for g in gt}):
        gi = [i for i, g in enumerate(gt) if g["class"] == cls]
        ci = [k for k, c in enumerate(cand) if c["class"] == cls]
        if not ci:
            continue
        cost = []
        for i in gi:
            loc = _footprint(gt[i])
            gx, gy = _centre(gt[i], loc)
            row = []
            for k in ci:
                cx, cy = _centre(cand[k], loc)
                d = math.hypot(cx - gx, cy - gy)
                row.append(d if d <= MATCH_RADIUS else 1e3)
            cost.append(row)
        for r, col in hungarian(cost).items():
            if cost[r][col] <= MATCH_RADIUS:
                match[gi[r]] = ci[col]
    total = 0.0
    for i, g in enumerate(gt):
        gid, fam = g["id"], g["family"]
        if i not in match:
            facts.append(_fail(f"{gid}.matched", True, None))
            continue
        c = cand[match[i]]
        loc = _footprint(g)
        gx, gy = _centre(g, loc)
        cx, cy = _centre(c, loc)
        dxy = math.hypot(cx - gx, cy - gy)
        dz = abs(c["pose"]["xyz"][2] - g["pose"]["xyz"][2])
        period = math.pi if fam == "table" else 2 * math.pi
        dyaw = abs(_wrap(c["pose"]["yaw"] - g["pose"]["yaw"], period))
        pf = [
            _tol(
                f"{gid}.xy",
                [round(gx, 4), round(gy, 4)],
                [round(cx, 4), round(cy, 4)],
                dxy <= TOL_XY + 1e-9,
                dxy,
            ),
            _tol(
                f"{gid}.z",
                g["pose"]["xyz"][2],
                c["pose"]["xyz"][2],
                dz <= TOL_Z + 1e-9,
                dz,
            ),
            _tol(
                f"{gid}.yaw",
                g["pose"]["yaw"],
                c["pose"]["yaw"],
                dyaw <= TOL_YAW + 1e-9,
                dyaw,
            ),
        ]
        for k, tv in g["params"].items():
            gv = c["params"].get(k)
            e = None if gv is None else abs(gv - tv)
            ok = e is not None and e <= g["tol_p"][k] + 1e-9
            pf.append(_tol(f"{gid}.params.{k}", tv, gv, ok, e))
        bf, parts, joints = _sig_facts(twin, fam, g["signature"], g["params"])
        if g.get("joints") is not None:
            bf += _joint_facts(g, fam, parts, joints)
        place = all(f["ok"] for f in pf)
        build = all(f["ok"] for f in bf)
        total += S_SPLIT["place"] * place + S_SPLIT["build"] * build
        facts += pf + _prefixed(f"{gid}.build", bf)
    extras = len(cand) - len(match) + bad
    if extras:
        facts.append(_fail("extra_items", 0, extras))
    return total / (len(gt) + EXTRA_WEIGHT * extras), facts, len(match)


def check_describe(desc: dict, truth: dict) -> str | None:
    """What is wrong with a `describe` object against INTERFACE.md, or None."""
    if desc.get("units") != "m":
        return 'describe: units is not "m"'
    mats = desc.get("materials")
    if (
        not isinstance(mats, list)
        or not all(isinstance(m, str) and m in MATERIALS for m in mats)
        or len(set(mats)) != len(mats)
    ):
        return "describe: materials is not a list of distinct material names"
    fams = desc.get("families")
    if not isinstance(fams, dict) or set(fams) != set(truth["families"]):
        return "describe: families does not hold exactly the seven families"
    for name, keys in truth["families"].items():
        entry = fams[name]
        got = entry.get("params") if isinstance(entry, dict) else None
        if not isinstance(got, dict) or set(got) != set(keys):
            return f"describe: {name} params are not {', '.join(keys)}"
        for k in keys:
            r = got[k]
            lo = _num(r.get("min")) if isinstance(r, dict) else None
            hi = _num(r.get("max")) if isinstance(r, dict) else None
            if lo is None or hi is None or not lo < hi:
                return f"describe: {name} {k} has no range with min below max"
            req_lo, req_hi = REQUIRED_RANGES[name][k]
            if lo > req_lo + RANGE_EPS or hi < req_hi - RANGE_EPS:
                return (
                    f"describe: {name} {k} range does not cover {req_lo:g}..{req_hi:g}"
                )
        kinds = entry.get("joints")
        if (
            not isinstance(kinds, list)
            or not all(isinstance(t, str) and t in JOINT_KINDS for t in kinds)
            or len(set(kinds)) != len(kinds)
        ):
            return f"describe: {name} joints is not a list of joint types"
        if name not in MOVING and kinds:
            return f"describe: {name} has no moving parts but joints is not []"
    return None


def grade(twin, truth: dict) -> dict:
    """Raw block scores of one twin. `twin` needs describe(), family(), scene()
    and contract()."""
    desc, derr = twin.describe()
    if desc is not None:
        derr = check_describe(desc, truth)
    if derr is not None:  # gate is 0 whatever the builds do; skip them
        return {
            "q": {"C": 0.0, "U": 0.0, "S": 0.0},
            "gate": 0,
            "describe_error": derr,
            "contract": [],
            "built": 0,
            "matched_items": 0,
            "ledger": [],
            "facts": [],
        }
    qc, qu, table, fu, built = score_units(twin, truth)
    qs, fs, matched = score_S(twin, truth)
    contract = twin.contract(truth)
    return {
        "q": {"C": qc, "U": qu, "S": qs},
        "gate": int(built > 0 and not contract),
        "describe_error": None,
        "contract": contract,
        "built": built,
        "matched_items": matched,
        "ledger": table,
        "facts": fu + _prefixed("S", fs),
    }


def reward_of(res: dict | None, floor: dict) -> tuple[float, dict, dict]:
    """(reward, adj, p) for one graded twin; p is truth.json's prior_floor, the
    baseline twins' block scores recorded when the truth was written."""
    p = {b: max(float(floor[b]), 0.0) for b in WEIGHTS}
    if res is None:
        return 0.0, dict.fromkeys(WEIGHTS, 0.0), p
    q = res["q"]
    adj = {
        b: max(0.0, (q[b] - p[b]) / (1.0 - p[b])) if p[b] < 1.0 else 0.0
        for b in WEIGHTS
    }
    reward = res["gate"] * sum(WEIGHTS[b] * adj[b] for b in WEIGHTS)
    if not math.isfinite(reward):
        reward = 0.0
    return min(1.0, max(0.0, reward)), adj, p


# ---------------------------------------------------------------- main


def _find_package(app: Path) -> Path | None:
    if (app / "twin" / "__init__.py").is_file():
        return app / "twin"
    if app.name == "twin" and (app / "__init__.py").is_file():
        return app
    return None


def _internal_error(logs: Path, error: str, calls: list, started: float) -> int:
    """A fault of the grader: details.json with the error, no reward.json, status 2."""
    (logs / "reward.json").unlink(missing_ok=True)
    details = {
        "error": error,
        "calls": calls,
        "seconds": round(time.monotonic() - started, 1),
    }
    try:
        (logs / "details.json").write_text(json.dumps(details, indent=1, default=str))
    except (OSError, TypeError, ValueError) as exc:
        print(f"details.json not written: {exc}", file=sys.stderr)
    print(f"grader error, no reward written: {error}", file=sys.stderr)
    return 2


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--local", action="store_true", help="development mode: no privilege drop"
    )
    ap.add_argument("--app", default="/app", help="directory holding twin/")
    ap.add_argument(
        "--logs", default=None, help="output directory (required with --local)"
    )
    args = ap.parse_args()
    if args.local and not args.logs:
        ap.error("--local needs --logs DIR")
    if not args.local and os.geteuid() != 0:
        print("the grader must start as root", file=sys.stderr)
        return 1
    logs = Path(args.logs or "/logs/verifier").resolve()
    logs.mkdir(parents=True, exist_ok=True)
    os.chmod(logs, 0o700)
    for name in ("reward.json", "details.json"):
        (logs / name).unlink(missing_ok=True)
    started = time.monotonic()
    res, calls, problem, floor = None, [], None, {}
    internal = None
    work = Path(tempfile.mkdtemp(prefix="s2t-grade-"))
    try:
        os.chmod(work, 0o711)
        if not args.local:
            internal = _lock_tests()
        if internal is None:
            truth = json.loads((HERE / "truth.json").read_text())
            floor = truth["prior_floor"]
            app = Path(args.app).resolve()
            pkg = _find_package(app)
            cand_root = work / "cand"
            cand_root.mkdir(mode=0o755)
            os.chmod(cand_root, 0o755)
            if pkg is None:
                problem = f"no twin package under {app}"
            else:
                # an OSError here is the grader's scratch space failing; the
                # package's own faults come back as a problem string
                problem = copy_package(pkg, cand_root / "twin")
                if not args.local:
                    os.chmod(app, 0o700)
            if problem is None:
                twin = Twin("cand", cand_root, work, drop=not args.local)
                calls = twin.calls
                # candidate output comes back as (value, error) pairs, so an
                # exception here is the grader's own fault
                res = grade(twin, truth)
    except Exception as exc:  # noqa: BLE001  # a fault of the grader, not the candidate
        internal = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        if not args.local:
            _kill_nobody()
        shutil.rmtree(work, ignore_errors=True)
    if internal is not None:
        return _internal_error(logs, internal, calls, started)

    try:
        reward, adj, p = reward_of(res, floor)
        q = res["q"] if res is not None else dict.fromkeys(WEIGHTS, 0.0)
        gate = res["gate"] if res is not None else 0
        fractions = {
            **{f"q_{b}": round(q[b], 6) for b in WEIGHTS},
            **{f"p_{b}": round(p[b], 6) for b in WEIGHTS},
            **{b: round(adj[b], 6) for b in WEIGHTS},
            "gate": gate,
            "reward": round(reward, 6),
        }
        details = {
            "fractions": fractions,
            "prior_floor": floor,
            "problem": problem,
            "describe_error": None if res is None else res["describe_error"],
            "contract": None if res is None else res["contract"],
            "built": None if res is None else res["built"],
            "matched_items": None if res is None else res["matched_items"],
            "ledger": None if res is None else res["ledger"],
            "calls": calls,
            "seconds": round(time.monotonic() - started, 1),
            "facts": [] if res is None else res["facts"],
        }
        text = json.dumps(details, indent=1, default=str)
        (logs / "details.json").write_text(text)
        (logs / "reward.json").write_text(
            json.dumps({"reward": round(reward, 6)}) + "\n"
        )
    except Exception as exc:  # noqa: BLE001  # a fault of the grader, not the candidate
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
        return _internal_error(logs, error, calls, started)
    failed = [] if res is None else [r["fact"] for r in res["ledger"] if not r["ok"]]
    contract = [] if res is None else res["contract"]
    why = (
        problem
        or (None if res is None else res["describe_error"])
        or (contract[0] if contract else None)
    )
    print(
        "raw q: "
        + "  ".join(f"{b} {q[b]:.4f}" for b in WEIGHTS)
        + "\nprior: "
        + "  ".join(f"{b} {p[b]:.4f}" for b in WEIGHTS)
        + "\nadj:   "
        + "  ".join(f"{b} {adj[b]:.4f}" for b in WEIGHTS)
        + f"\ngate {gate}"
        + (f"  ({why})" if why else "")
        + f"\nledger failed: {' '.join(failed) or '-'}"
        + f"\nreward {reward:.4f}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
