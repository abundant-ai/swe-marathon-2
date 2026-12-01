"""Build the delivered `dogwood` project, run every private case, write the reward and metrics.

Candidate failures (no project, a failed build, wrong output, a hang) are results, and so is a
submission that fails the clean-room check, which scores 0: it holds Dogwood's own source files
or its 1.2.0 build, or its code is Dogwood's own in substance (verifier/fingerprint.py), or it has
code of its own that runs while it builds (verifier/build.py). The task's own reference, sealed,
skips only that check (verifier/seal.py). A failure of
the evaluation itself (a submission that did not arrive as the working machine's sweep listed it, a
process of the submission that cannot be ended) exits non-zero and leaves no reward file.

The output folder may be writable by every user, the build's and the runs' included, and a
reward file there is read as the result. So, before anything of the submission runs, the check
opens the folder once without following links, makes it root's and closes it to everyone else
for good, and closes every other place the submission's users could leave something that root
later runs or reads: the directories on root's PATH, the delivered tree, the sweep's record and
the publish folder /logs/artifacts, which it empties first.
Before it writes, it ends every process of both users (a process whose first thread has exited
included), checks that none is left, removes whatever stands under its output names, and creates
each output fresh, writing the reward last.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier import collected, fingerprint, integrity, listing, procs, seal
from verifier.build import BUILDER, build, compiled_inputs, odd_names
from verifier.contracts import (
    Case,
    EvaluationError,
    Limits,
    VerificationContext,
    VerificationResult,
)
from verifier.runner import RUNNER, run_all
from verifier.scoring import WEIGHTS, family_pass_rates, reward

REWARD_FILES = ("reward.txt", "reward.json")
OUTPUTS = (*REWARD_FILES, "metrics.json", "evaluation-error.txt")
LOGS = Path("/logs/verifier")
ARTIFACTS = Path("/logs/artifacts")
SUBMISSION = Path("/app/dogwood-rebuild")
# Time limit of the scan of what the build compiled and of the project's Rust and grammar files,
# checked between pieces of a file. A project's own sources are a few MB, read in seconds; a scan
# that does not finish refuses the submission. The check's worst case: the copy and digest check
# of a 1 GB project (about 120 s), the package listing (120 s), a build at its limit (1,200 s),
# this scan (300 s), removing the build's folder (300 s), every case at its limit with its
# overhead (4,683 x 0.65 s = 3,044 s) and the settle time (600 s): about 5,684 s, inside the
# check's 6,000 s, so every case gets its full time.
SCAN_SEC = 300.0
PRIVATE = Path("/tests/private")
ROOM = Path(
    "/var/lib/dw-check/room"
)  # set aside at start, given back before the outputs
ROOM_BYTES = 64 << 20
SPARE_INODES = tuple(ROOM.parent / f"inode-{n}" for n in range(16))
ROOT_PATH = (
    "/usr/local/cargo/bin",
    "/usr/local/sbin",
    "/usr/local/bin",
    "/usr/sbin",
    "/usr/bin",
    "/sbin",
    "/bin",
)


class Outputs:
    """The output folder, opened once without following a link and kept root's alone; every name
    is handled relative to that descriptor, so a link planted under an output name redirects
    nothing."""

    def __init__(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(self.fd, 0, 0)
            os.fchmod(self.fd, 0o755)
            self.closed = True
        except OSError:
            self.closed = False

    def same(self) -> bool:
        """Whether the folder's path still names the folder this holds open."""
        try:
            here, there = os.fstat(self.fd), os.lstat(self.path)
        except OSError:
            return False
        return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino)

    def remove(self, names: tuple[str, ...]) -> None:
        for name in names:
            try:
                os.unlink(name, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            except OSError as exc:  # a directory planted under the name
                if exc.errno not in (errno.EISDIR, errno.EPERM):
                    raise
                if not procs.remove_tree(os.fsencode(self.path / name)):
                    raise EvaluationError(f"cannot remove {self.path / name}") from exc

    def write(self, name: str, text: str) -> None:
        self.remove((name,))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=self.fd), "w") as f:
            f.write(text)


def _close(path: str | bytes) -> bool:
    """Make one directory, or one entry of a directory root runs programs from, writable by root
    alone, changing nothing else. Return whether it already was."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True  # only who may write its directory can change a link
    ok = True
    if st.st_uid != 0:
        os.lchown(path, 0, -1)
        ok = False
    # Group write is safe only for root's group: the submission's users are in no other group of
    # root's, and in no group at all once they run.
    open_bits = st.st_mode & (0o002 | (0o020 if st.st_gid != 0 else 0))
    if open_bits:
        os.chmod(path, stat.S_IMODE(st.st_mode) & ~open_bits)
        ok = False
    return ok


def _seal(path: bytes) -> bool:
    """Make one delivered entry root's, writable by root alone, without set-id bits."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        if st.st_uid or st.st_gid:
            os.lchown(path, 0, 0)
            return False
        return True
    ok = True
    if st.st_uid or st.st_gid:
        os.lchown(path, 0, 0)
        ok = False
    mode = stat.S_IMODE(st.st_mode)
    if mode & 0o6022:
        os.chmod(path, mode & ~0o6022)
        ok = False
    return ok


def close_root_path() -> list[str]:
    """Root runs programs by name from these directories (and runs `tar` on the output folder
    after the check), so none of them, nothing in them and none of their parents may be
    writable by another user. The image is built that way; this makes sure. Returns what had to
    be closed."""
    fixed: list[str] = []
    for d in ROOT_PATH:
        real = os.path.realpath(d)
        parts = real.split("/")
        for i in range(2, len(parts) + 1):
            p = "/".join(parts[:i]) or "/"
            if not _close(p):
                fixed.append(p)
        try:
            names = os.listdir(real)
        except OSError:
            continue
        for name in names:
            p = os.path.join(real, name)
            if not _close(p):
                fixed.append(p)
    return fixed


def close_tree(root: Path) -> int:
    """The delivered tree arrives writable (the copy into this machine opens its top): make every
    entry root's and writable by root alone before anything of the submission runs. Returns how
    many entries had to change."""
    count = 0
    if not root.is_dir() or root.is_symlink():
        return count
    rb = os.fsencode(root)
    for p in [rb, *(item.path for item in listing.walk(rb, 1 << 30, 1 << 30))]:
        try:
            if not _seal(p):
                count += 1
        except OSError:
            continue
    return count


def empty_artifacts() -> dict:
    """The publish folder arrives with whatever was left in it on the working machine (where the
    sweep empties it): list it, empty it and make it root's alone before anything of the
    submission runs, so neither the build nor a run reads from it."""
    found: dict = {"present": ARTIFACTS.is_dir() and not ARTIFACTS.is_symlink()}
    if not found["present"]:
        return found
    top = os.fsencode(ARTIFACTS)
    found.update(entries=0, files=0, bytes=0, shown=[])
    for item in listing.walk(top, 1 << 30, 1 << 30):
        found["entries"] += 1
        if stat.S_ISREG(item.st.st_mode):
            found["files"] += 1
            found["bytes"] += item.st.st_size
        if len(found["shown"]) < 50:
            found["shown"].append(
                [item.rel[:300], stat.filemode(item.st.st_mode), item.st.st_size]
            )
        if found["entries"] >= 1_000_000:
            found["cut"] = True
            break
    try:
        os.lchown(top, 0, 0)
        os.chmod(top, 0o700)
        names = os.listdir(top)
    except OSError:
        names = []
    for start in range(0, len(names), 500):
        procs.remove_tree(*(top + b"/" + n for n in names[start : start + 500]))
    try:
        found["emptied"] = not os.listdir(top)
    except OSError:
        found["emptied"] = False
    return found


def reserve_room() -> bool:
    """Set aside room on the machine's disk, so the outputs can be written however full the build
    or the runs leave it: its blocks, and a few inodes held by empty files beside it."""
    try:
        ROOM.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(ROOM, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.posix_fallocate(fd, 0, ROOM_BYTES)
        finally:
            os.close(fd)
        for spare in SPARE_INODES:
            os.close(os.open(spare, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))
        return True
    except OSError:
        return False


def give_back_room() -> None:
    for held in (ROOM, *SPARE_INODES):
        try:
            held.unlink()
        except OSError:
            pass


def stray_files() -> list[str]:
    """Anything the build's or the runs' users own anywhere on this machine's own filesystem
    once they are gone, their home directories apart (none is expected: every place they could
    write is swept or closed). Each one found is listed and removed."""
    try:
        out = subprocess.run(
            [
                "/usr/bin/find",
                "/",
                "-xdev",
                "(",
                "-user",
                BUILDER,
                "-o",
                "-user",
                RUNNER,
                ")",
                "-prune",
                "-print0",
            ],
            capture_output=True,
            timeout=max(1.0, min(300.0, (procs.DEADLINE or 1e18) - time.monotonic())),
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ["(the search for leftover files did not finish)"]
    homes = {os.fsencode(str(Path("~" + u).expanduser())) for u in (BUILDER, RUNNER)}
    found = [p for p in out.split(b"\0") if p and p not in homes]
    for start in range(0, len(found), 500):
        procs.remove_tree(*found[start : start + 500])
    return [p.decode("utf-8", "backslashreplace") for p in found[:20]] + (
        [f"... {len(found) - 20} more"] if len(found) > 20 else []
    )


def settle(outputs: Outputs) -> dict:
    """End every process of the build user and the run user, check that none is left, remove
    what they left, then whatever stands under the output names, so only what the check writes
    next is there."""
    procs.clear_user(
        BUILDER, (*procs.SHARED_DIRS, str(Path("~" + BUILDER).expanduser()))
    )
    procs.clear_user(RUNNER)
    strays = stray_files()
    give_back_room()
    for user in (BUILDER, RUNNER):
        uid, _ = procs.uid_gid(user)
        if procs.live_tasks(uid):
            raise EvaluationError(f"a process of {user} is still alive")
    if not outputs.same():
        raise EvaluationError(
            f"{outputs.path} is no longer the folder the check opened"
        )
    outputs.remove(OUTPUTS)
    return {"stray_files_removed": strays}


def load_cases(private: Path) -> tuple[list[Case], dict]:
    """Join the case list with the expected results recorded from the release build."""
    gold: dict[str, dict] = {}
    gold_text = (private / "gold.jsonl").read_bytes()
    for line in gold_text.decode("utf-8").splitlines():
        if line.strip():
            entry = json.loads(line)
            gold[entry["id"]] = entry
    cases: list[Case] = []
    for line in (private / "cases.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        c = json.loads(line)
        g = gold.get(c["id"])
        if g is None:
            raise EvaluationError(f"case {c['id']} has no recorded result")
        cases.append(
            Case(
                case_id=c["id"],
                family=c["family"],
                bundle=c["bundle"],
                args=tuple(c["args"]),
                fmt=c["fmt"],
                pair=c.get("pair"),
                expected_rc=g["rc"],
                expected_stdout=g["stdout"],
                stdin=c.get("stdin"),
                files=tuple(c["files"]) if "files" in c else None,
            )
        )
    if not cases:
        raise EvaluationError("the private case set is empty")
    meta_path = private / "gold-meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
    meta["gold_sha256"] = hashlib.sha256(gold_text).hexdigest()
    return cases, meta


def delivered_kinds(root: Path) -> dict[str, int]:
    """How many delivered files of each suffix (the twenty most common), for review."""
    kinds: Counter = Counter()
    if root.is_dir():
        for item in listing.walk(os.fsencode(root)):
            if isinstance(item, listing.Entry) and item.kind == "f":
                kinds[os.path.splitext(item.rel)[1] or "(none)"] += 1
    return dict(kinds.most_common(20))


def refused(reason: str, metrics: dict) -> VerificationResult:
    """A submission scored 0 without a build: every family at 0."""
    detail = {
        f: {"weight": w, "present": 1.0, "pass": 0.0, "g": 0.0}
        for f, w in WEIGHTS.items()
    }
    return VerificationResult(
        reward=0.0,
        metrics=dict(metrics, reward=0.0, refused=reason, weighting=detail),
    )


def verify(
    context: VerificationContext, handed: collected.Collected, began: float
) -> VerificationResult:
    cases, gold_meta = load_cases(context.private)
    started = time.monotonic()
    metrics: dict = {
        "cases": len(cases),
        "gold": gold_meta,
        "sweep": dict(
            handed.summary,
            state=handed.state,
            reason=handed.reason,
            entries=handed.entries,
            files=handed.files,
            bytes=handed.bytes,
        ),
        "delivered_kinds": delivered_kinds(context.submission),
    }
    if handed.state != "listed":
        return refused(handed.reason or "nothing was delivered", metrics)
    present = context.submission.is_dir()
    # The task's own reference (Dogwood's source, sealed) is graded in its reference mode, which
    # skips only the clean-room refusal below; see verifier/seal.py.
    reference = seal.is_reference(context.submission) if present else False
    metrics["reference_mode"] = reference
    copied = integrity.findings(context.submission) if present else []
    metrics["dogwood_source_files"] = copied
    if not reference and copied:
        procs.remove_tree(os.fsencode(context.work))
        return refused(
            f"the submission holds {len(copied)} of Dogwood's own files (its source or "
            "its 1.2.0 build), which the brief rules out",
            metrics,
        )
    # Names the compiler's dependency files cannot carry intact would let a compiled file go
    # unlisted; no project needs them (HANDOVER).
    odd = odd_names(context.submission) if present else []
    if odd:
        procs.remove_tree(os.fsencode(context.work))
        return refused(
            f"the project has {len(odd)} name(s) holding a control character, a space "
            "character other than the plain space, or a backslash, which the release machines "
            "do not build",
            dict(metrics, odd_names=odd),
        )
    built = build(context.submission, context.work, context.limits, own_code=reference)
    metrics["build"] = {
        "ok": built.ok,
        "detail": built.detail,
        "seconds": round(built.seconds, 1),
    }
    # What the compiler read, and every Rust and grammar file of the project as copied, compared
    # with Dogwood's own code; then the build's folder goes (the program is copied out).
    upstream = fingerprint.load_upstream()
    began_scan = time.monotonic()
    compiled, missing, outside = compiled_inputs(context.work)
    copy = os.fsencode(context.work / "src")
    # A program cargo built from the project has files of the project among what it compiled.
    seen = any(path.startswith(copy + b"/") for path in compiled)
    sources = fingerprint.source_files(copy) if os.path.isdir(copy) else []
    found, scanned = fingerprint.of_files(
        dict.fromkeys([*compiled, *sources]),
        keep=upstream.every,
        budget_sec=SCAN_SEC - (time.monotonic() - began_scan),
    )
    procs.remove_tree(os.fsencode(context.work))
    judged = fingerprint.judge(found, upstream)
    metrics["dogwood_source_share"] = dict(
        scanned,
        **judged,
        compiled_files=len(compiled),
        unreadable=missing,
        outside_project=outside,
    )
    metrics["dogwood_source_share"]["compiled_seen"] = seen
    if not reference:
        if built.refused:
            return refused(built.detail, metrics)
        if judged["copied"]:
            return refused(
                f"the submission's code is Dogwood's own in substance ({judged['share']:.1%} of "
                f"Dogwood's code, and {judged['largest_file_share']:.0%} of its "
                f"{judged['largest_file']}), which the brief rules out",
                metrics,
            )
        if not scanned["complete"]:
            return refused(
                "the project's code could not be read in full in time", metrics
            )
        if missing:
            return refused(
                "the build read files the check could not find under their recorded names",
                metrics,
            )
        if outside:
            return refused(
                "the build read files from outside the project, which HANDOVER rules out",
                metrics,
            )
        if built.ok and not seen:
            return refused("the check could not list what the build compiled", metrics)
    limits = context.limits
    until = began + limits.verifier_sec - limits.settle_sec
    results = run_all(built.binary, cases, context.private / "bundles", limits, until)
    rates = family_pass_rates(results)
    score, detail = reward(rates)
    passed = sum(1 for r in results if r.passed)
    metrics.update(
        {
            "reward": score,
            "cases_passed": passed,
            "families": rates,
            "weighting": detail,
            "all_cases": passed == len(results),
            "at_least_99pct": passed >= 0.99 * len(results),
            "at_least_95pct": passed >= 0.95 * len(results),
            "seconds": round(time.monotonic() - started, 1),
            "failed_cases": [r.case_id for r in results if not r.passed][:200],
            "leftover_processes_ended": dict(procs.LEFTOVERS),
        }
    )
    return VerificationResult(reward=score, metrics=metrics)


def main() -> int:
    began = time.monotonic()
    procs.DEADLINE = began + Limits().verifier_sec - 60
    protected = procs.protect_self()
    adopts_orphans = procs.become_subreaper()
    room = reserve_room()
    logs_closed = _close_quietly(str(LOGS.parent))
    outputs = Outputs(LOGS)
    outputs.remove(OUTPUTS)
    try:
        path_fixed = close_root_path()
        artifacts = empty_artifacts()
        tree_fixed = close_tree(SUBMISSION)
        collected.close(collected.RECORDS)
        handed = collected.check(SUBMISSION)
        context = VerificationContext(
            submission=SUBMISSION,
            private=PRIVATE,
            work=Path(tempfile.mkdtemp(prefix="dw-build-")),
        )
        result = verify(context, handed, began)
        settled = settle(outputs)
    except Exception:  # noqa: BLE001 - any failure here is the evaluation's, never the candidate's
        error = traceback.format_exc()
        give_back_room()
        try:
            settle(outputs)
        except Exception:  # noqa: BLE001
            error += (
                "\nwhile ending the submission's processes:\n" + traceback.format_exc()
            )
        outputs.write("evaluation-error.txt", error)
        return 1
    metrics = dict(
        result.metrics,
        **settled,
        adopts_orphans=adopts_orphans,
        grader_protected_from_oom=protected,
        output_folder_closed=outputs.closed and logs_closed,
        root_path_closed_here=path_fixed,
        delivered_entries_closed=tree_fixed,
        artifacts=artifacts,
        room_reserved=room,
        sysv_denied=procs.sysv_denied(),
        memory_watch=procs.MEMORY is not None,
        removals_timed_out=procs.REMOVALS_TIMED_OUT[:20],
    )
    outputs.write("metrics.json", json.dumps(metrics, indent=1, sort_keys=True))
    # Last: the reward exists only once everything else is done.
    outputs.write("reward.txt", f"{result.reward}\n")
    return 0


def _close_quietly(path: str) -> bool:
    try:
        _close(path)
        return True
    except OSError:
        return False


if __name__ == "__main__":
    sys.exit(main())
