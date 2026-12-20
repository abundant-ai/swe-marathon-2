"""A recorded run of one PROJ program: the folder before the run, the arguments, standard input,
and what the run produced. Replaying runs the same arguments and input in a fresh copy of the
folder and compares.

One record gives these checks: "exit" (exit code), "stdout", "stderr", "files" (no file written,
changed or removed other than the recorded ones) and "file <path>" for each file written.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

from . import compare as C


def read_blob(path: str) -> bytes:
    """Content of a stored file (gzip-compressed in the dataset)."""
    with gzip.open(path, "rb") as f:
        return f.read()


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree(root: str) -> dict[str, str]:
    """{relative path: sha256} of the regular files under root."""
    out = {}
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            if os.path.isfile(p) and not os.path.islink(p):
                out[os.path.relpath(p, root)] = sha256(p)
    return out


@dataclass
class Record:
    """`argv[0]` names the program (proj, invproj, cs2cs, cct, geod, invgeod, projinfo).
    `input` and `output` map a path in the run folder to the sha256 of its content, which `blob`
    locates (gzip-compressed). `root` and `home` are the folder and HOME it was recorded in.
    `env` holds environment variables the run sets beyond the defaults (PROJ_NETWORK, ...)."""
    id: str
    family: str
    argv: list
    stdin: str
    root: str
    home: str
    input: dict
    output: dict
    removed: list
    exit: int
    stdout: str
    stderr: str
    seconds: float
    env: dict = field(default_factory=dict)
    blob: callable = field(default=None, repr=False)

    @classmethod
    def load(cls, path: str, files_dir: str) -> "Record":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            r = json.load(f)
        keys = {k: r[k] for k in ("id", "family", "argv", "stdin", "root", "home", "input", "output",
                                  "removed", "exit", "stdout", "stderr", "seconds")}
        return cls(**keys, env=r.get("env") or {}, blob=lambda h: os.path.join(files_dir, h[:2], h + ".gz"))

    def check_names(self) -> list[str]:
        return ["exit", "stdout", "stderr", "files"] + [f"file {rel}" for rel in sorted(self.output)]


@dataclass
class Limits:
    env: dict
    timeout: float
    uid: int | None = None
    gid: int | None = None


class Run:
    """Copies the recorded input into a new folder and runs the recorded program there, with the
    recorded standard input, environment and a new empty HOME and TMPDIR. The program is
    `programs[argv[0]]` when given, else `bindir/argv[0]`, or `program` for every record when it
    is given; argv[0] stays the recorded name either way."""

    def __init__(self, rec: Record, limits: Limits, work_root: str | None = None,
                 bindir: str = "/usr/local/bin", program: str | None = None,
                 programs: dict | None = None):
        self.rec = rec
        self.work = tempfile.mkdtemp(prefix="run-", dir=work_root)
        os.chmod(self.work, 0o755)
        self.root = os.path.join(self.work, "p")
        os.makedirs(self.root)
        for rel, h in rec.input.items():
            dst = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(read_blob(rec.blob(h)))
        self.before = tree(self.root)
        self.home = os.path.join(self.work, "home")
        tmp = os.path.join(self.work, "tmp")
        os.makedirs(self.home)
        os.makedirs(tmp)
        if limits.uid is not None:
            for d, dirs, fs in os.walk(self.work):
                for x in [d, *(os.path.join(d, f) for f in dirs + fs)]:
                    os.chown(x, limits.uid, limits.gid, follow_symlinks=False)
        env = {**limits.env, **rec.env, "HOME": self.home, "TMPDIR": tmp, "PWD": self.root}
        executable = program or (programs or {}).get(rec.argv[0]) or os.path.join(bindir, rec.argv[0])
        t0 = time.time()
        self.timed_out = False
        try:
            p = subprocess.Popen(rec.argv, executable=executable, cwd=self.root, env=env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 user=limits.uid, group=limits.gid,
                                 extra_groups=[] if limits.uid is not None else None, start_new_session=True)
        except OSError as e:
            self.rc, self.out, self.err = None, b"", str(e).encode()
        else:
            try:
                self.out, self.err = p.communicate(rec.stdin.encode(), timeout=limits.timeout)
                self.rc = p.returncode if p.returncode >= 0 else 128 - p.returncode
            except subprocess.TimeoutExpired:
                self.timed_out, self.rc, self.out, self.err = True, None, b"", b""
            finally:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                p.wait()
        self.seconds = time.time() - t0
        self.after = tree(self.root)

    def written(self) -> dict[str, str]:
        """Files new or changed by the run."""
        return {rel: h for rel, h in self.after.items() if self.before.get(rel) != h}

    def removed(self) -> list[str]:
        return sorted(set(self.before) - set(self.after))

    def close(self):
        shutil.rmtree(self.work, ignore_errors=True)


def check(run: Run) -> dict[str, str | None]:
    """{check name: None if it passes, else the first difference} for every check of the record."""
    rec = run.rec
    names = rec.check_names()
    if run.timed_out:
        return {n: "timed out" for n in names}
    rel = C.rel_for(rec.family)
    out = {"exit": None if run.rc == rec.exit else f"exit code {rec.exit} expected, got {run.rc}"}
    for stream, got in (("stdout", run.out), ("stderr", run.err)):
        d = C.compare_stream(getattr(rec, stream), got.decode("utf-8", "replace"), rec.root, run.root,
                             rec.home, run.home, rel)
        out[stream] = None if d is None else f"{stream} {d}"
    written = run.written()
    problems = [f"{rel}: written, but not by PROJ" for rel in written if rel not in rec.output]
    problems += [f"{rel}: missing" for rel in rec.output if rel not in run.after]
    if run.removed() != sorted(rec.removed):
        problems.append(f"removed files: {sorted(rec.removed)[:3]} expected, got {run.removed()[:3]}")
    out["files"] = problems[0] if problems else None
    for rel, h in sorted(rec.output.items()):
        if rel not in run.after:
            out[f"file {rel}"] = "missing"
            continue
        try:
            with open(os.path.join(run.root, rel), "rb") as f:
                d = C.compare_file(read_blob(rec.blob(h)), f.read(), rec.root, run.root, rec.home, run.home, rel)
        except Exception as e:
            d = f"could not be compared ({type(e).__name__})"
        out[f"file {rel}"] = d
    return out
