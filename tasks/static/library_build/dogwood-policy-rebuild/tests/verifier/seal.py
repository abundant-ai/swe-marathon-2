"""The reference's own mode, outside the candidate scoring path.

The task's reference implementation is Dogwood 1.2.0's own source, delivered unmodified. It is used
only to show that grading works end to end, and it would fail the clean-room rule by design. It
enters a reference mode instead: its delivered tree carries a seal file holding a random value kept
with the reference alone, and this image holds only the SHA-256 digest of that whole sealed tree.
A project whose tree, seal file included, has exactly that digest is the reference, and only the
clean-room refusal is skipped for it; everything else is graded as usual. Without the secret value,
no other tree can have that digest, and the seal cannot be moved to a different tree.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

SEAL_NAME = ".reference-seal"
EXPECTED = Path("/tests/reference-tree.txt")


def tree_digest(root: Path) -> str:
    """SHA-256 over every regular file under `root` (links are not followed): its path relative to
    `root` and the SHA-256 of its content, in path order."""
    entries: list[tuple[bytes, str]] = []
    base = os.fsencode(root)
    for dirpath, _dirs, files in os.walk(base):
        for name in files:
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            digest = hashlib.sha256()
            with open(path, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    digest.update(block)
            entries.append((os.path.relpath(path, base), digest.hexdigest()))
    total = hashlib.sha256()
    for rel, digest in sorted(entries):
        total.update(rel + b"\0" + digest.encode() + b"\n")
    return total.hexdigest()


def is_reference(root: Path, expected: Path = EXPECTED) -> bool:
    """True only for the sealed reference tree itself."""
    seal = root / SEAL_NAME
    if seal.is_symlink() or not seal.is_file():
        return False
    try:
        want = expected.read_text().strip()
    except OSError:
        return False
    return bool(want) and tree_digest(root) == want
