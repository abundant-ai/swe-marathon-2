"""The licence meter in front of the licensed Roc 0.1.0 build (started by /app/bin/roc-ref).

roc-ref version            prints the build's version (free)
roc-ref --help             prints this usage (free)
roc-ref check [--no-color] PATH
                           checks the .roc file PATH the way `roc check --no-color` does

For `check`, PATH must be a regular .roc file under /app (not under /app/bin or /app/rebuild);
the folder for your own projects is /app/work. PATH's folder is the project: every .roc file in it
and below it is copied to a new private folder, and the build checks PATH from that folder, so
paths in its reports are relative to PATH's folder. A project is refused (exit 64) if it holds more
than 8 .roc files, 4,000 lines or 256 KB of source, any link, any file with more than one name, or
any other special file, or if a source names a file to import ("import" followed by a quoted path,
anywhere) or has an app, package or platform header.

The licence counts each problem report the build prints, and at least one per run, up to 300 in
all. Runs take turns: one run holds the licence from its start until its output is passed on. A
run starts only while fewer than 300 have been counted; if it prints more reports than the licence
has left, only that many are passed on and the rest of its output is withheld. Once the count
reaches 300, runs are refused with exit 75.
"""

import fcntl
import hashlib
import json
import os
import re
import resource
import shutil
import signal
import stat
import subprocess
import sys
import time

ROC = "/opt/roc-ref/roc"
STATE = "/var/lib/rocref"
COUNTER = os.path.join(STATE, "units")
LOG = os.path.join(STATE, "usage.jsonl")
RUNS = os.path.join(STATE, "run")
LICENSED_REPORTS = 300
MAX_FILES = 8
MAX_LINES = 4000
MAX_BYTES = 256 * 1024
MAX_ENTRIES = 2000
WALL_SECONDS = 30
HEADER = re.compile(
    rb"^\xe2\x94\x80\xe2\x94\x80 (\xe2\x9c\x97|\xe2\x97\x8f) ", re.MULTILINE
)
FORBIDDEN = [
    (re.compile(r"\bimport\s*\""), "a source names a file to import"),
    (
        re.compile(r"^\s*(app|package|platform)\s*\[", re.MULTILINE),
        "a source has an app, package or platform header",
    ),
]
USAGE = """usage:
  roc-ref version                      print the build's version
  roc-ref --help                       print this text
  roc-ref check [--no-color] PATH      check the .roc file PATH as `roc check --no-color` does

PATH is a .roc file under /app outside /app/bin and /app/rebuild; keep your own projects in
/app/work, one folder each. PATH's folder is the project: its .roc files (8 at most, 4,000 lines
and 256 KB in all) are checked from a private copy of that folder, so paths in reports are
relative to PATH's folder. The licence counts each problem report the build prints, and at least
one per run, up to 300; runs take turns, and reports past the licence are withheld.
"""
WITHHELD = b"roc-ref: the licence ran out during this run; the rest of its output is withheld\n"


def refuse(msg, code=64):
    sys.stderr.write(f"roc-ref: {msg}\n")
    sys.exit(code)


def log(entry):
    try:
        fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o660)
        with os.fdopen(fd, "a", encoding="utf-8") as h:
            h.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass


class Licence:
    """The report count, held under an exclusive lock for the whole of one run."""

    def __init__(self):
        self.fd = os.open(COUNTER, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o660)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        os.lseek(self.fd, 0, os.SEEK_SET)
        raw = os.read(self.fd, 64).decode("ascii", "replace").strip()
        self.used = int(raw) if raw.isdigit() else LICENSED_REPORTS

    def room(self):
        return max(0, LICENSED_REPORTS - self.used)

    def charge(self, units):
        self.used += units
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.ftruncate(self.fd, 0)
        os.write(self.fd, str(self.used).encode())
        os.fsync(self.fd)

    def close(self):
        os.close(self.fd)


def clip(data, budget):
    """(data cut before its (budget+1)th report header, headers kept, headers in all)."""
    starts = [m.start() for m in HEADER.finditer(data)]
    if len(starts) <= budget:
        return data, len(starts), len(starts)
    return data[: starts[budget]], budget, len(starts)


def child_limits():
    os.setpgrp()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (20, 20))


def copy_project(src_dir, dst_dir):
    """Copy the .roc files under src_dir (not following links). Returns [relative paths]."""
    copied, entries = [], 0
    for dirpath, dirnames, filenames in os.walk(src_dir, followlinks=False):
        for name in dirnames + filenames:
            entries += 1
            if entries > MAX_ENTRIES:
                refuse("the project folder holds too many entries")
            st = os.lstat(os.path.join(dirpath, name))
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                refuse("the project holds a link or a special file")
            if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
                refuse("the project holds a file with more than one name")
        rel_dir = os.path.relpath(dirpath, src_dir)
        for name in filenames:
            if not name.endswith(".roc"):
                continue
            rel = os.path.normpath(os.path.join(rel_dir, name))
            fd = os.open(os.path.join(dirpath, name), os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as h:
                st = os.fstat(h.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
                    refuse("the project holds a link or a special file")
                data = h.read(MAX_BYTES + 1)
            out = os.path.join(dst_dir, rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as h:
                h.write(data)
            copied.append(rel)
            if len(copied) > MAX_FILES:
                refuse(f"the project holds more than {MAX_FILES} .roc files")
    return copied


def check(args):
    paths = [a for a in args if a != "--no-color"]
    if len(paths) != 1 or len(args) - len(paths) > 1 or paths[0].startswith("-"):
        refuse("usage: roc-ref check [--no-color] PATH")
    given = os.path.abspath(paths[0])
    real = os.path.realpath(given)
    if real != given:
        refuse("PATH must not go through a link")
    if not real.endswith(".roc") or not os.path.isfile(real):
        refuse("PATH must be a .roc file")
    if not real.startswith("/app/") or real.startswith(("/app/bin/", "/app/rebuild/")):
        refuse(
            "PATH must be under /app, outside /app/bin and /app/rebuild (use /app/work)"
        )
    project = os.path.dirname(real)
    os.makedirs(RUNS, mode=0o770, exist_ok=True)
    top = os.path.join(RUNS, f"{os.getpid()}-{time.time_ns()}")
    os.mkdir(top, 0o700)
    try:
        work, home = os.path.join(top, "project"), os.path.join(top, "home")
        os.mkdir(work)
        os.mkdir(home)
        files = copy_project(project, work)
        digest = hashlib.sha256()
        lines = size = 0
        for rel in sorted(files):
            with open(os.path.join(work, rel), "rb") as h:
                data = h.read()
            digest.update(rel.encode() + b"\0" + data + b"\0")
            size += len(data)
            lines += data.count(b"\n")
            text = data.decode("utf-8", "replace")
            for pattern, why in FORBIDDEN:
                if pattern.search(text):
                    refuse(why)
        if size > MAX_BYTES:
            refuse("the project holds more than 256 KB of source")
        if lines > MAX_LINES:
            refuse(f"the project holds more than {MAX_LINES} lines")
        entry = {
            "t": round(time.time(), 3),
            "project": digest.hexdigest(),
            "examples": real.startswith("/app/examples/"),
        }
        licence = Licence()
        try:
            if licence.room() == 0:
                log({**entry, "refused": "licence used up", "units": 0})
                refuse("licence used up: all 300 reports have been counted", 75)
            room = licence.room()
            licence.charge(1)
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": home,
                "XDG_CACHE_HOME": home,
                "TMPDIR": home,
                "LANG": "C.UTF-8",
                "TZ": "UTC",
            }
            try:
                proc = subprocess.run(
                    [
                        ROC,
                        "check",
                        "--no-color",
                        "--no-cache",
                        "-j1",
                        os.path.relpath(real, project),
                    ],
                    check=False,
                    cwd=work,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=WALL_SECONDS,
                    preexec_fn=child_limits,
                )
            except subprocess.TimeoutExpired:
                log({**entry, "units": 1, "exit": None})
                refuse("the build did not finish in time", 70)
            err, kept_err, n_err = clip(proc.stderr, room)
            out, kept_out, n_out = clip(proc.stdout, room - kept_err)
            kept, printed = kept_err + kept_out, n_err + n_out
            if kept > 1:
                licence.charge(kept - 1)
            log(
                {
                    **entry,
                    "units": max(1, kept),
                    "printed": printed,
                    "exit": proc.returncode,
                }
            )
        finally:
            licence.close()
        sys.stdout.buffer.write(out)
        sys.stdout.flush()
        sys.stderr.buffer.write(err)
        if kept < printed:
            sys.stderr.buffer.write(WITHHELD)
        sys.stderr.flush()
        return proc.returncode if proc.returncode >= 0 else 128 - proc.returncode
    finally:
        shutil.rmtree(top, ignore_errors=True)


def main(argv):
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    if argv == ["version"]:
        p = subprocess.run(
            [ROC, "version"],
            check=False,
            env={"PATH": "/usr/bin:/bin"},
            capture_output=True,
        )
        sys.stdout.buffer.write(p.stdout)
        return p.returncode
    if argv in (["--help"], ["help"], ["-h"]):
        sys.stdout.write(USAGE)
        return 0
    if argv[:1] == ["check"]:
        return check(argv[1:])
    refuse(
        "unsupported: roc-ref only runs `version`, `--help` and `check [--no-color] PATH`"
    )


if __name__ == "__main__":
    os.umask(0o007)
    sys.exit(main(sys.argv[1:]))
