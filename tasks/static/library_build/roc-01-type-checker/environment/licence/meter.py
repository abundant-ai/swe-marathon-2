"""The licence meter in front of the licensed Roc 0.1.0 build (started by /app/bin/roc-ref).

roc-ref version            prints the build's version (free)
roc-ref --help             prints this usage (free)
roc-ref check [--no-color] PATH
                           checks the .roc file PATH the way `roc check --no-color` does

For `check`, PATH must be a regular .roc file under /app (not under /app/bin or /app/rebuild)
whose name does not start with `-`; the folder for your own projects is /app/work. PATH's folder
is the project: every .roc file in it and below it is copied to a new private folder, and the
build checks PATH from that folder, so paths in its reports are relative to PATH's folder. A
project is refused (exit 64) if it holds more than 8 .roc files, 4,000 lines or 256 KB of source,
any link, any file with more than one name, or any other special file, or if a source contains
the word `import` anywhere, or a line that starts with `app`, `package`, `platform`, `module`,
`hosted` or `interface` (a header). A run is also refused (exit 64) when the caller's resource
limits are lower than the meter's own and cannot be raised.

The licence counts units, up to 300 in all. A run costs the largest of: 1; the number of problem
reports the build prints; the type text those reports print (CHECKING.md C3, counted in bytes
without indentation), one unit per started 1,024 bytes; and the lines of source in the project,
one unit per started 250 lines. Runs take turns: one run holds the licence from its start until
its output is passed on. A run starts only while its lines' cost fits in what the licence has
left; if what it prints would cost more than that, its reports are passed on in printed order
only as far as the licence reaches and the rest of its output is withheld. Once nothing is left,
runs are refused with exit 75.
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
REFUSED = os.path.join(STATE, "refused")
LOG = os.path.join(STATE, "usage.jsonl")
LOG_BYTES = 1 << 20
RUNS = os.path.join(STATE, "run")
LICENSED_UNITS = 300
LINES_PER_UNIT = 250
TYPE_BYTES_PER_UNIT = 1024
MAX_FILES = 8
MAX_LINES = 4000
MAX_BYTES = 256 * 1024
MAX_ENTRIES = 2000
WALL_SECONDS = 30
# The meter's own limits, whatever the caller's were: (soft, hard), where a hard limit of None
# keeps the caller's, which must be at least the soft one.
OWN_LIMITS = (
    ("RLIMIT_FSIZE", 64 << 20, 64 << 20),
    ("RLIMIT_NOFILE", 1024, None),
    ("RLIMIT_CPU", 120, 120),
    ("RLIMIT_AS", resource.RLIM_INFINITY, resource.RLIM_INFINITY),
    ("RLIMIT_STACK", 8 << 20, None),
)
# whole lines only, as CHECKING.md C1 reads them
HEADER = re.compile(r"^── ([✗●]) (.+?) ─+ (\S+?)(?::(\d{1,9}):(\d{1,9}))?$")
SUMMARY = re.compile(
    r"^── \d{1,9} (?:error|warning)s?(?: and \d{1,9} (?:error|warning)s?)? ─+ \S+$"
)
TYPED = {
    "type mismatch",
    "missing method",
    "type does not support equality",
    "non exhaustive match",
    "non exhaustive destructure",
}
FORBIDDEN = [
    (re.compile(r"\bimport\b"), "a source contains the word import"),
    (
        re.compile(
            r"^\s*(app|package|platform|module|hosted|interface)\b", re.MULTILINE
        ),
        "a source has a header",
    ),
]
USAGE = """usage:
  roc-ref version                      print the build's version
  roc-ref --help                       print this text
  roc-ref check [--no-color] PATH      check the .roc file PATH as `roc check --no-color` does

PATH is a .roc file under /app outside /app/bin and /app/rebuild, whose name does not start with
`-`; keep your own projects in /app/work, one folder each. PATH's folder is the project: its .roc
files (8 at most, 4,000 lines and 256 KB in all, no imports, no headers) are checked from a
private copy of that folder, so paths in reports are relative to PATH's folder.

The licence holds 300 units. A run costs the largest of: 1; the number of problem reports
printed; one unit per started 1,024 bytes of type text in those reports; one unit per started
250 lines of source in the project. Runs take turns; a run starts only if its lines' cost fits in
what is left, and reports past the licence are withheld.
"""
WITHHELD = b"roc-ref: the licence ran out during this run; the rest of its output is withheld\n"


def refuse(msg, code=64):
    sys.stderr.write(f"roc-ref: {msg}\n")
    sys.exit(code)


def own_limits():
    """Set the meter's own limits; False if a caller's hard limit is too low to allow them."""
    for name, soft, hard in OWN_LIMITS:
        which = getattr(resource, name)
        try:
            if hard is None:
                hard = resource.getrlimit(which)[1]
                if hard != resource.RLIM_INFINITY and hard < soft:
                    return False
            resource.setrlimit(which, (soft, hard))
        except (OSError, ValueError):
            return False
    return True


def log(entry):
    """Append one row to the usage log, while it is under LOG_BYTES."""
    try:
        fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o660)
        with os.fdopen(fd, "a", encoding="utf-8") as h:
            if os.fstat(h.fileno()).st_size < LOG_BYTES:
                h.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass


def count_refused():
    """One more refused run in a count of its own (the usage log may be full)."""
    try:
        fd = os.open(REFUSED, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o660)
    except OSError:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        raw = os.read(fd, 64).decode("ascii", "replace").strip()
        n = (int(raw) if raw.isdigit() else 0) + 1
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, str(n).encode())
    except OSError:
        pass
    finally:
        os.close(fd)


class Licence:
    """The unit count, held under an exclusive lock for the whole of one run."""

    def __init__(self):
        self.fd = os.open(COUNTER, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o660)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        self.used = self.read()

    def read(self):
        os.lseek(self.fd, 0, os.SEEK_SET)
        raw = os.read(self.fd, 64).decode("ascii", "replace").strip()
        return int(raw) if raw.isdigit() else LICENSED_UNITS

    def room(self):
        return max(0, LICENSED_UNITS - self.used)

    def charge(self, units):
        """Add units to the count; raise OSError unless the count reads back as written."""
        self.used += units
        data = str(self.used).encode()
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.ftruncate(self.fd, 0)
        if os.write(self.fd, data) != len(data):
            raise OSError("the count was not written whole")
        os.fsync(self.fd)
        if self.read() != self.used:
            raise OSError("the count does not read back as written")

    def close(self):
        os.close(self.fd)


def type_bytes(body):
    """Bytes of type text in one report's body (the blocks of CHECKING.md C3), without indentation."""
    total, i, n = 0, 0, len(body)
    while i < n:
        line = body[i]
        if line.endswith(b":") and line[:1] not in (b" ", b"\t"):
            j = i + 1
            if j < n and body[j].strip() == b"":
                j += 1
            run = []
            while j < n and body[j].startswith(b"    ") and body[j].strip():
                run.append(body[j].strip())
                j += 1
            if run and not run[0].startswith(b"- "):
                total += sum(len(x) for x in run)
            i = j if run else i + 1
        else:
            i += 1
    return total


def report_spans(data):
    """[(start offset of the header, type-text bytes)] for each report in one stream."""
    spans, offset, cur = [], 0, None
    for raw in data.split(b"\n"):
        text = raw.rstrip(b"\r").decode("utf-8", "replace")
        m = HEADER.match(text)
        if m:
            cur = [offset, m.group(2) in TYPED, []]
            spans.append(cur)
        elif SUMMARY.match(text):
            cur = None
        elif cur is not None:
            cur[2].append(raw.rstrip(b"\r"))
        offset += len(raw) + 1
    return [(start, type_bytes(body) if typed else 0) for start, typed, body in spans]


def cost(reports, tbytes, line_units):
    return max(1, reports, -(-tbytes // TYPE_BYTES_PER_UNIT), line_units)


def clip(err, out, room, line_units):
    """(err, out, units, kept, printed): the streams cut before the first report the licence
    cannot pay for (standard error's reports first, in printed order), and what is charged."""
    spans = [("err", s, b) for s, b in report_spans(err)] + [
        ("out", s, b) for s, b in report_spans(out)
    ]
    kept, tbytes = 0, 0
    for _, _, b in spans:
        if cost(kept + 1, tbytes + b, line_units) > room:
            break
        kept += 1
        tbytes += b
    if kept < len(spans):
        stream, start, _ = spans[kept]
        if stream == "err":
            err, out = err[:start], b""
        else:
            out = out[:start]
    return err, out, cost(kept, tbytes, line_units), kept, len(spans)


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
            if len(data) > MAX_BYTES:
                refuse("the project holds more than 256 KB of source")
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
    if os.path.basename(real).startswith("-"):
        refuse("PATH's name must not start with -")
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
            lines += len(data.splitlines())
            text = data.decode("utf-8", "replace")
            for pattern, why in FORBIDDEN:
                if pattern.search(text):
                    refuse(why)
        if size > MAX_BYTES:
            refuse("the project holds more than 256 KB of source")
        if lines > MAX_LINES:
            refuse(f"the project holds more than {MAX_LINES} lines")
        line_units = -(-lines // LINES_PER_UNIT)
        entry = {
            "t": round(time.time(), 3),
            "project": digest.hexdigest(),
            "examples": real.startswith("/app/examples/"),
            "lines": lines,
        }
        licence = Licence()
        try:
            room = licence.room()
            if room == 0:
                log({**entry, "refused": "licence used up", "units": 0})
                count_refused()
                refuse("licence used up: all 300 units have been counted", 75)
            first = max(1, line_units)
            if first > room:
                log({**entry, "refused": "too few units left", "units": 0})
                count_refused()
                refuse(
                    f"the licence has {room} units left; {lines} lines of source cost {first}",
                    75,
                )
            licence.charge(first)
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
                log({**entry, "units": first, "exit": None})
                refuse("the build did not finish in time", 70)
            err, out, units, kept, printed = clip(
                proc.stderr, proc.stdout, room, line_units
            )
            if units > first:
                licence.charge(units - first)
            log(
                {
                    **entry,
                    "units": units,
                    "printed": printed,
                    "kept": kept,
                    "exit": proc.returncode,
                }
            )
        except OSError as e:
            refuse(f"the licence count could not be kept: {e}", 70)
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
    if not own_limits():
        refuse("the caller's resource limits are lower than the meter's own")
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
