"""Run a checker on every example program and list the ones that differ from the release build.

usage: python3 /app/examples/run_examples.py PROGRAM [NAME ...] [-v]

Each example folder is copied to a new folder and PROGRAM is run there as
`PROGRAM --no-color main.roc` from a cleared environment (PATH, HOME, TMPDIR, USER, LANG and TZ
only) with a new, empty home and temporary folder for each run, as the editor runs a checker, and
under the editor's limits: it must be over within 8 seconds of its start, print at most 8 MB on
each stream, write at most 256 MB to any one file, hold at most 1 GB of data in each process, use
at most 512 processes and threads at a time (here: 512 more than this user already runs when the
run starts), and keep the resident memory of its processes together within 1 GB (checked every
0.1 seconds). A run is over once none of its processes is left, the first one included; the
runner looks every 5 ms, and a run it has not seen to be over 8 seconds after its start has not
finished. Here the processes of a run are those of its session.

Its output is compared with what the Roc 0.1.0 release build printed (outputs.json) the way
/app/CHECKING.md describes: each stream is read on its own, the report headers are compared as a
multiset, and for the titles with type text, the type text of matching reports in normal form.
With -v, each difference is shown. If PROGRAM's folder changes while an example runs, a warning
says so: the editor's copy of the checker never changes.
"""

import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
# whole lines only (CHECKING.md C1): a header ends in path:line:column (or a bare path), a summary
# line in a path
HEADER = re.compile(r"^── ([✗●]) (.+?) ─+ (\S+?)(?::(\d{1,9}):(\d{1,9}))?$")
SUMMARY = re.compile(
    r"^── \d{1,9} (?:error|warning)s?(?: and \d{1,9} (?:error|warning)s?)? ─+ \S+$"
)
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+|\S")
CLOSING = {"]", ")", "}"}
TYPE_SYNTAX = {"where"}
TYPED = {
    "type mismatch",
    "missing method",
    "type does not support equality",
    "non exhaustive match",
    "non exhaustive destructure",
}
PATTERNS = {"non exhaustive match", "non exhaustive destructure"}
LIMIT_SECONDS = 8.0
OUTPUT_BYTES = 8 << 20
FILE_BYTES = 256 << 20
DATA_BYTES = 1 << 30
MEMORY_BYTES = 1 << 30
PROCESSES = 512
POLL_SECONDS = 0.005
MEMORY_POLL_SECONDS = 0.1
PATH = (
    "/usr/local/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
)
MAX_WATCHED = 20000


def introduces(line):
    """A line that introduces type text: no space or tab first, and a colon as its last character."""
    return line.endswith(":") and line[:1] not in (" ", "\t")


def blocks(body):
    out, i, n = [], 0, len(body)
    while i < n:
        if introduces(body[i]):
            j = i + 1
            if j < n and body[j].strip() == "":
                j += 1
            run = []
            while j < n and body[j].startswith("    ") and body[j].strip():
                run.append(body[j].strip())
                j += 1
            if run and not run[0].startswith("- "):
                out.append(run)
            i = j if run else i + 1
        else:
            i += 1
    return out


def is_variable(tok, prev, nxt):
    """A type variable: a lower-case name or `_name`; a bare `_` (a catch-all) and `where` are not."""
    if tok == "_" or tok in TYPE_SYNTAX or not (tok[0].islower() or tok[0] == "_"):
        return False
    return nxt != ":" and prev != "."


def normal_text(text, names):
    """Tokens (a name, a run of digits, or one other character), a comma before a closing bracket
    dropped, type variables renamed in order, joined with one space."""
    toks = TOKEN.findall(text)
    res = []
    for k, t in enumerate(toks):
        nxt = toks[k + 1] if k + 1 < len(toks) else ""
        prev = toks[k - 1] if k else ""
        if t == "," and nxt in CLOSING:
            continue
        if is_variable(t, prev, nxt):
            names.setdefault(t, f"'{len(names)}")
            t = names[t]
        res.append(t)
    return " ".join(res)


def normal(block_list, patterns=False):
    """The blocks in normal form; with patterns, the second block is the missing patterns, one per
    line, each line on its own, compared as a multiset (the lines are sorted)."""
    names, out = {}, []
    for i, lines in enumerate(block_list):
        if patterns and i == 1:
            out.append("\n".join(sorted(normal_text(line, names) for line in lines)))
        else:
            out.append(normal_text(" ".join(lines), names))
    return out


def stream_reports(text):
    """[((marker, title, path, line, column), types or None)] for the reports in one stream's
    text; line and column are read as numbers (0 for a bare path)."""
    out, cur = [], None
    for line in text.split("\n"):
        line = line.rstrip("\r")
        m = HEADER.match(line)
        if m:
            mk, t, path, ln, col = m.groups()
            cur = [(mk, t, path, int(ln or 0), int(col or 0)), t, []]
            out.append(cur)
        elif SUMMARY.match(line):
            cur = None
        elif cur is not None:
            cur[2].append(line)
    return [
        (key, normal(blocks(body), t in PATTERNS) if t in TYPED else None)
        for key, t, body in out
    ]


def reports(stderr, stdout):
    """The reports of a run: each stream read on its own, standard error's first."""
    return stream_reports(stderr) + stream_reports(stdout)


def snapshot(folder):
    """(path, size, mtime) of everything in folder, or None when it is too large to watch."""
    seen = []
    for dirpath, dirnames, filenames in os.walk(folder):
        for name in dirnames + filenames:
            path = os.path.join(dirpath, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            seen.append((path, st.st_size, st.st_mtime_ns))
            if len(seen) > MAX_WATCHED:
                return None
    return sorted(seen)


def my_tasks():
    """How many processes and threads this user runs now."""
    me, count = os.getuid(), 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            for tid in os.listdir(f"/proc/{pid}/task"):
                with open(f"/proc/{pid}/task/{tid}/status", "rb") as h:
                    for line in h:
                        if line.startswith(b"Uid:"):
                            count += int(line.split()[1]) == me
                            break
        except (OSError, ValueError, IndexError):
            continue
    return count


def session_resident(sid):
    """Resident bytes of the processes in session sid, each counted once."""
    total = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat", "rb") as h:
                fields = h.read().rsplit(b")", 1)[1].split()
            if int(fields[3]) != sid:
                continue
            with open(f"/proc/{pid}/status", "rb") as h:
                for line in h:
                    if line.startswith(b"VmRSS:"):
                        total += int(line.split()[1]) * 1024
                        break
        except (OSError, ValueError, IndexError):
            continue
    return total


def session_alive(sid):
    """Whether any process of session sid is still running (a zombie is not)."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat", "rb") as h:
                fields = h.read().rsplit(b")", 1)[1].split()
            if int(fields[3]) == sid and fields[0] not in (b"Z", b"X"):
                return True
        except (OSError, ValueError, IndexError):
            continue
    return False


def limiter(processes):
    """Set the editor's per-process limits in the run's first process, before PROGRAM starts."""

    def apply():
        for which, value in (
            (resource.RLIMIT_FSIZE, FILE_BYTES),
            (resource.RLIMIT_DATA, DATA_BYTES),
            (resource.RLIMIT_CORE, 0),
            (resource.RLIMIT_NPROC, processes),
        ):
            hard = resource.getrlimit(which)[1]
            if hard != resource.RLIM_INFINITY:
                value = min(value, hard)
            resource.setrlimit(which, (value, value))

    return apply


def run(program, folder):
    top = tempfile.mkdtemp(prefix="ex-")
    try:
        work = os.path.join(top, "project")
        home = os.path.join(top, "home")
        shutil.copytree(folder, work)
        os.mkdir(home, 0o700)
        env = {
            "PATH": PATH,
            "HOME": home,
            "TMPDIR": home,
            "USER": os.environ.get("USER", "dev"),
            "LANG": "C.UTF-8",
            "TZ": "UTC",
        }
        paths = [os.path.join(top, "stderr"), os.path.join(top, "stdout")]
        try:
            with open(paths[0], "wb") as err, open(paths[1], "wb") as out:
                proc = subprocess.Popen(
                    [program, "--no-color", "main.roc"],
                    cwd=work,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    start_new_session=True,
                    preexec_fn=limiter(my_tasks() + PROCESSES),  # noqa: PLW1509
                )
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            return None, f"cannot run: {getattr(e, 'strerror', None) or e}"
        start, last, why, over = time.monotonic(), 0.0, "", False
        while True:
            now = time.monotonic()
            if now - last >= MEMORY_POLL_SECONDS:
                last = now
                if session_resident(proc.pid) > MEMORY_BYTES:
                    why = "over 1 GB of memory"
                elif max(os.path.getsize(p) for p in paths) > OUTPUT_BYTES:
                    why = "over 8 MB of output"
            code = proc.poll()
            # over once the first process has exited and none of the others is left
            over = code is not None and not session_alive(proc.pid)
            if time.monotonic() - start > LIMIT_SECONDS:  # the time this pass saw it
                late = f"over {LIMIT_SECONDS:g} s"
                if code is not None and not over:
                    late += " (processes left running after the first one exited)"
                why = why or late
            if why or over:
                break
            time.sleep(POLL_SECONDS)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()
        if why:
            return None, why
        out = []
        for p in paths:
            with open(p, "rb") as h:
                data = h.read(OUTPUT_BYTES + 1)
            if len(data) > OUTPUT_BYTES:
                return None, "over 8 MB of output"
            out.append(data.decode("utf-8", "replace"))
        return (out[0], out[1]), ""
    finally:
        shutil.rmtree(top, ignore_errors=True)


def main(argv):
    verbose = "-v" in argv
    args = [a for a in argv if a != "-v"]
    if not args:
        sys.exit(__doc__)
    program = os.path.abspath(args[0])
    watched = os.path.dirname(program)
    with open(os.path.join(HERE, "outputs.json"), encoding="utf-8") as h:
        outputs = json.load(h)
    names = args[1:] or sorted(outputs)
    differ = 0
    for name in names:
        want = reports(outputs[name]["stderr"], outputs[name]["stdout"])
        before = snapshot(watched)
        streams, why = run(program, os.path.join(HERE, name))
        after = snapshot(watched)
        if before is not None and before != after:
            print(f"warning: {watched} changed while {name} ran")
        if streams is None:
            differ += 1
            print(f"{name}: {why}")
            continue
        got = reports(*streams)
        w, g = Counter(k for k, _ in want), Counter(k for k, _ in got)
        notes = [f"  missing: {k}" for k in sorted((w - g).elements())] + [
            f"  extra:   {k}" for k in sorted((g - w).elements())
        ]
        pool = {}
        for k, t in got:
            pool.setdefault(k, []).append(t)
        for k, t in want:
            if t is None or not pool.get(k):
                continue
            if t in pool[k]:
                pool[k].remove(t)
            else:
                notes.append(
                    f"  types of {k}:\n    want {t}\n    got  {pool[k].pop(0)}"
                )
        if notes:
            differ += 1
            print(name + (":\n" + "\n".join(notes) if verbose else ""))
    print(f"{len(names) - differ} of {len(names)} examples match")
    return 0 if differ == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
