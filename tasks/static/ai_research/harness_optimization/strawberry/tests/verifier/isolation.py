"""Install immutable code and provision disjoint writable state inside the jail."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from sessions.visits import CandidateFailure

# The development record under /app/strawberry/dev/ (RECORD_FOLDER) is the
# solver's own notes and test data. The store does not run from it, so it
# never enters the jail.
from verifier.reward_rule import RECORD_FOLDER


def provision(code: Path, jail: Path) -> list[str]:
    """Copy regular submitted files into a root-owned read-only application directory.

    Links and special files are left out, never followed or opened: a link could
    point at private files this privileged process can read, and a named pipe
    would block it. Leaving one out does not fail the submission. The top-level
    dev/ folder is left out whole.

    Args:
        code: Restored Harbor submission package.
        jail: Dedicated filesystem that contains only the worker interpreter and SDK.
    Returns:
        Paths left out, relative to the package: "dev" when that folder exists,
        then each link or special file found elsewhere.
    Raises:
        CandidateFailure: The package or its memory.py is missing, or is a link.
    """
    if code.is_symlink() or not code.is_dir():
        raise CandidateFailure("Missing /app/strawberry/memory.py")
    entry = code / "memory.py"
    if not entry.exists() or not stat.S_ISREG(entry.lstat().st_mode):
        raise CandidateFailure("Missing /app/strawberry/memory.py")
    dest = jail / "app/strawberry"
    dest.mkdir(parents=True, exist_ok=True)
    # test.sh runs under umask 077, so every mode is set explicitly: the worker
    # runs as another user and must be able to read and import the package.
    dest.chmod(0o755)
    skipped: list[str] = []
    # os.walk lists a linked folder among the folder names but does not enter it.
    for folder, names, files in os.walk(code):
        here = Path(folder)
        if here == code and RECORD_FOLDER in names:
            names.remove(RECORD_FOLDER)
            skipped.append(RECORD_FOLDER)
        for name in sorted(names):
            if (here / name).is_symlink():
                names.remove(name)
                skipped.append(str((here / name).relative_to(code)))
                continue
            item = dest / (here / name).relative_to(code)
            item.mkdir(exist_ok=True)
            item.chmod(0o755)
        for name in sorted(files):
            path = here / name
            if not stat.S_ISREG(path.lstat().st_mode):
                skipped.append(str(path.relative_to(code)))
                continue
            item = dest / path.relative_to(code)
            shutil.copyfile(path, item, follow_symlinks=False)
            item.chmod(0o444)
    state = jail / "state"
    state.mkdir(exist_ok=True)
    # Workers may pass through to their own directory but not list others'.
    state.chmod(0o711)
    add_devices(jail)
    return skipped


# Character devices that ordinary tools open: name -> (major, minor).
DEVICES = {"null": (1, 3), "zero": (1, 5), "urandom": (1, 9)}


def add_devices(jail: Path) -> list[str]:
    """Give the worker root the device files and folder that child processes use.

    git and subprocess.DEVNULL open /dev/null, and process pools keep their
    locks under /dev/shm. Creating a device needs a privilege that not every
    container has, so each one is attempted and a refusal is not an error: the
    store then runs as it did before, without that file.

    Args:
        jail: Worker root.
    Returns:
        Names of the device files present afterwards.
    """
    dev = jail / "dev"
    dev.mkdir(exist_ok=True)
    dev.chmod(0o755)
    present = []
    for name, (major, minor) in DEVICES.items():
        node = dev / name
        try:
            if not node.exists():
                os.mknod(node, 0o666 | stat.S_IFCHR, os.makedev(major, minor))
            node.chmod(0o666)
        except OSError:
            continue
        present.append(name)
    shared = dev / "shm"
    shared.mkdir(exist_ok=True)
    # Like /tmp: anyone may create entries, only their owner may remove them.
    shared.chmod(0o1777)
    return present


def fresh_scratch(jail: Path, uid: int) -> None:
    """Give the next memory process empty temporary space of its own.

    Args:
        jail: Worker root.
        uid: The person's worker identity. Its temporary directory is emptied,
            and so are its own entries under /dev/shm. Other people's entries
            stay: their calls may be in progress.
    """
    scratch = jail / "tmp" / str(uid)
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(mode=0o700, parents=True)
    os.chown(scratch, uid, uid)
    shared = jail / "dev" / "shm"
    if shared.is_dir():
        for entry in shared.iterdir():
            mode = entry.lstat()
            if mode.st_uid != uid:
                continue
            if stat.S_ISDIR(mode.st_mode):
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)


def copy_state(source: Path, destination: Path, uid: int | None = None) -> None:
    """Copy durable worker files without following links across the trust boundary.

    Args:
        source: Previously committed checkpoint, or the finished worker directory.
        destination: New empty state tree.
        uid: Worker owner on restoration. Snapshots remain owned by the verifier.
    """
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    if uid is not None:
        os.chown(destination, uid, uid)
    if not source.exists():
        return
    for path in source.iterdir():
        target = destination / path.name
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            copy_state(path, target, uid)
        elif stat.S_ISREG(mode):
            shutil.copyfile(path, target)
            target.chmod(0o600)
            if uid is not None:
                os.chown(target, uid, uid)
        elif stat.S_ISLNK(mode):
            # Preserve the link itself. The privileged verifier never traverses it.
            target.symlink_to(os.readlink(path))
        else:
            raise CandidateFailure("Cannot checkpoint a nonregular memory state entry")
