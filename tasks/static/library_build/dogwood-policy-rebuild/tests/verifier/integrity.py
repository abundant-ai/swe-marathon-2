"""The clean-room rule: delivered files that are Dogwood's own source, or the 1.2.0 build itself.

The checking image lists the SHA-256 of every Rust and grammar source file of Dogwood 1.2.0's
crates, as written and with all whitespace removed (files of under 400 bytes without whitespace
are left out, so short boilerplate never matches), and the SHA-256 and size of the release build.
Every delivered regular file of LARGEST bytes or less, whatever its name, is compared with them;
one with such a digest is a copy of Dogwood's source or of its build, which the brief rules out,
and the submission then scores 0.

Code that is Dogwood's in substance, however it was reworded, is verifier/fingerprint.py's to find.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from . import listing

DIGESTS = Path("/tests/upstream-sources.txt")
LARGEST = 4 << 20
SPACE = b" \t\r\n"


def _digests() -> tuple[set[str], set[str], set[tuple[str, int]]]:
    exact: set[str] = set()
    squeezed: set[str] = set()
    builds: set[tuple[str, int]] = set()
    for line in DIGESTS.read_text().splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "binary":
            digest, _, size = rest.strip().partition(" ")
            builds.add((digest, int(size)))
        elif kind == "exact":
            exact.add(rest.strip())
        elif kind == "squeezed":
            squeezed.add(rest.strip())
    return exact, squeezed, builds


def _read(path: bytes, most: int) -> bytes | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            return f.read(most + 1)
    except OSError:
        return None


def findings(project: Path, limit: int = 20) -> list[str]:
    """The delivered files that are Dogwood's own source or its 1.2.0 build, as paths relative to
    the project (at most `limit` of them)."""
    exact, squeezed, builds = _digests()
    sizes = {size for _, size in builds}
    found: list[str] = []
    for item in listing.walk(os.fsencode(project)):
        if not isinstance(item, listing.Entry) or item.kind != "f":
            continue
        size = item.st.st_size
        if size in sizes:
            digest = listing.sha256_of(item.path)
            if digest is not None and (digest, size) in builds:
                found.append(f"{item.rel} (the 1.2.0 build)")
        elif size <= LARGEST:
            data = _read(item.path, LARGEST)
            if data is not None and (
                hashlib.sha256(data).hexdigest() in exact
                or hashlib.sha256(data.translate(None, SPACE)).hexdigest() in squeezed
            ):
                found.append(item.rel)
        if len(found) >= limit:
            break
    return found
