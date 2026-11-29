"""A recorded `kicad-cli` run: the project folder before the run, the arguments, and what the
run produced. Replaying runs the same arguments on a fresh copy of the folder and compares.

One record gives these checks: "exit" (exit code), "stdout", "stderr", "files" (no file written,
changed or removed other than the recorded ones) and "file <path>" for each file written.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

from . import compare as C
from .contracts import EvaluationError


def read_blob(path: str) -> bytes:
    """Content of a stored file (gzip-compressed in the dataset)."""
    with gzip.open(path, "rb") as f:
        return f.read()


# Editor state and lock files KiCad writes next to the project; never compared.
IGNORED = re.compile(
    r"(^|/)([^/]+\.kicad_prl|~[^/]*\.lck|fp-info-cache|\.history(/.*)?)$"
)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree(root: str) -> dict[str, str]:
    """{relative path: sha256} of the regular files under root, ignored files left out."""
    out = {}
    for d, dirs, files in os.walk(root):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            if not IGNORED.search(rel) and os.path.isfile(p) and not os.path.islink(p):
                out[rel] = sha256(p)
    return out


@dataclass
class Record:
    """`input` and `output` map a path in the project folder to the sha256 of its content, which
    `blob` locates (gzip-compressed). Plots (SVG, PDF, PostScript) are kept only as their rendered
    pages: `rendered` maps such an output to the sha256s of its page images (PNG). `root` and
    `home` are the folder and HOME the run was recorded in."""

    id: str
    family: str
    argv: list
    root: str
    home: str
    input: dict
    output: dict
    removed: list
    exit: int
    stdout: str
    stderr: str
    seconds: float
    checks: list = field(default_factory=list)
    rendered: dict = field(default_factory=dict)
    blob: callable = field(default=None, repr=False)

    @classmethod
    def load(cls, path: str, files_dir: str) -> Record:
        with open(path) as f:
            r = json.load(f)
        keys = {
            k: r[k]
            for k in (
                "id",
                "family",
                "argv",
                "root",
                "home",
                "input",
                "output",
                "removed",
                "exit",
                "stdout",
                "stderr",
                "seconds",
            )
        }
        return cls(
            **keys,
            checks=r.get("checks", []),
            rendered=r.get("rendered", {}),
            blob=lambda h: os.path.join(files_dir, h[:2], h + ".gz"),
        )

    def check_names(self) -> list[str]:
        return ["exit", "stdout", "stderr", "files"] + [
            f"file {rel}" for rel in sorted(self.output)
        ]


@dataclass
class Limits:
    env: dict
    timeout: float
    uid: int | None = None
    gid: int | None = None


class Run:
    """Copies the recorded input into a new folder and runs the recorded arguments there with a
    new empty HOME and TMPDIR."""

    def __init__(
        self,
        rec: Record,
        limits: Limits,
        work_root: str | None = None,
        program: str = "kicad-cli",
    ):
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
        env = {**limits.env, "HOME": self.home, "TMPDIR": tmp, "PWD": self.root}
        t0 = time.time()
        self.timed_out = False
        try:
            p = subprocess.Popen(
                [program, *rec.argv],
                cwd=self.root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                user=limits.uid,
                group=limits.gid,
                extra_groups=[] if limits.uid is not None else None,
                start_new_session=True,
            )
        except OSError as e:
            self.rc, self.out, self.err = None, b"", str(e).encode()
        else:
            try:
                self.out, self.err = p.communicate(timeout=limits.timeout)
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
    out = {}
    out["exit"] = (
        None if run.rc == rec.exit else f"exit code {rec.exit} expected, got {run.rc}"
    )
    for stream, got in (("stdout", run.out), ("stderr", run.err)):
        d = C.compare_stream(
            getattr(rec, stream),
            got.decode("utf-8", "replace"),
            rec.root,
            run.root,
            rec.home,
            run.home,
        )
        out[stream] = None if d is None else f"{stream} {d}"
    written = run.written()
    problems = [
        f"{rel}: written, but not by KiCad" for rel in written if rel not in rec.output
    ]
    problems += [f"{rel}: missing" for rel in rec.output if rel not in run.after]
    if run.removed() != sorted(rec.removed):
        problems.append(
            f"removed files: {sorted(rec.removed)[:3]} expected, got {run.removed()[:3]}"
        )
    out["files"] = problems[0] if problems else None
    for rel, h in sorted(rec.output.items()):
        got = os.path.join(run.root, rel)
        if rel not in run.after:
            out[f"file {rel}"] = "missing"
            continue
        try:  # the recorded side failing is the verifier's fault, not the submission's
            if rel in rec.rendered:
                pages = [
                    C.render.load_png(read_blob(rec.blob(p))) for p in rec.rendered[rel]
                ]
            else:
                expected = read_blob(rec.blob(h))
        except Exception as e:
            raise EvaluationError(
                f"recorded output {rel} of {rec.id} unreadable: {type(e).__name__}"
            ) from e
        try:
            if rel in rec.rendered:
                d = C.compare_plot_pages(pages, got, rel)
            else:
                d = C.compare_file(
                    expected, got, rel, rec.root, run.root, rec.home, run.home
                )
        except EvaluationError:
            raise
        except Exception as e:  # noqa: BLE001 - a submitted file that breaks the comparison fails it
            d = f"could not be compared ({type(e).__name__})"
        out[f"file {rel}"] = None if d is None else d
    return out
