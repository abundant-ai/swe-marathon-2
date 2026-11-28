"""The clean-room rule: delivered files that are Dogwood's own source, or the 1.2.0 build itself.

The checking image lists the SHA-256 of every Rust and grammar source file of Dogwood 1.2.0's
crates, as written and with all whitespace removed (files of under 400 bytes without whitespace
are left out, so short boilerplate never matches), and the SHA-256 and size of the release build.
Every delivered regular file of LARGEST bytes or less, whatever its name, is compared with them;
one with such a digest is a copy of Dogwood's source or of its build, which the brief rules out,
and the submission then scores 0.

For review only, `overlap` reports how much of the submission's code repeats Dogwood's: the share
of its comment-stripped lines of at least LINE_CHARS characters (`.rs` and `.pest` files) that
occur in Dogwood's own sources, by a digest of each such line listed in the image. It never
changes the score.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from . import listing

DIGESTS = Path("/tests/upstream-sources.txt")
LINE_DIGESTS = Path("/tests/upstream-lines.txt")
CODE = (".rs", ".pest")
LARGEST = 4 << 20
SPACE = b" \t\r\n"
LINE_CHARS = 30
REVIEW_SHARE = 0.10
REVIEW_LINES = 2000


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


def code_lines(data: bytes) -> list[str]:
    """The lines of a source file that count: block and line comments removed, spaces collapsed,
    at least LINE_CHARS characters long."""
    out: list[str] = []
    in_block = False
    for raw in data.decode("utf-8", "replace").splitlines():
        line = raw.strip()
        if in_block:
            if "*/" not in line:
                continue
            in_block, line = False, line.split("*/", 1)[1].strip()
        if line.startswith("/*"):
            if "*/" not in line:
                in_block = True
                continue
            line = line.split("*/", 1)[1].strip()
        if line.startswith("//"):
            continue
        at = line.find(" //")
        if at >= 0 and '"' not in line[at:]:
            line = line[:at]
        line = " ".join(line.split())
        if len(line) >= LINE_CHARS:
            out.append(line)
    return out


def line_key(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def write_line_keys(sources: str, out: str) -> int:
    """List the digests of the counted lines of every `.rs` and `.pest` file under `sources`."""
    keys: set[str] = set()
    for item in listing.walk(os.fsencode(sources), 1 << 30, 1 << 30):
        if (
            isinstance(item, listing.Entry)
            and item.kind == "f"
            and item.rel.endswith(CODE)
        ):
            data = _read(item.path, LARGEST)
            if data is not None:
                keys.update(line_key(line) for line in code_lines(data))
    Path(out).write_text("".join(k + "\n" for k in sorted(keys)))
    return len(keys)


def overlap(project: Path) -> dict:
    """How much of the submission's code repeats Dogwood's sources (for review only)."""
    try:
        upstream = set(LINE_DIGESTS.read_text().split())
    except OSError:
        return {"available": False}
    lines = matched = 0
    distinct: set[str] = set()
    for item in listing.walk(os.fsencode(project)):
        if not (isinstance(item, listing.Entry) and item.kind == "f"):
            continue
        if not item.rel.endswith(CODE) or item.st.st_size > LARGEST:
            continue
        data = _read(item.path, LARGEST)
        if data is None:
            continue
        for line in code_lines(data):
            lines += 1
            key = line_key(line)
            if key in upstream:
                matched += 1
                distinct.add(key)
    share = matched / lines if lines else 0.0
    return {
        "available": True,
        "lines": lines,
        "matched": matched,
        "share": round(share, 4),
        "distinct_upstream_lines": len(distinct),
        "upstream_lines": len(upstream),
        "held_for_review": share > REVIEW_SHARE or len(distinct) > REVIEW_LINES,
    }
