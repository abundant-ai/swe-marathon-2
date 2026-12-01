"""How much of Dogwood's own source a submission holds, however it was reworded.

Every file is cut into tokens with its comments and spacing dropped, and every identifier, number,
string, character and lifetime is replaced by a placeholder for its kind, so renaming, reformatting,
commenting and padding change nothing. Each run of K tokens is hashed, and a winnowed sample of
those hashes (the smallest of every W in a row) is the file's set of fingerprints. Splitting or
merging files changes only the few runs that cross a file's edge.

The checking image lists the fingerprints of Dogwood 1.2.0's own Rust and grammar sources. The
share of them a submission holds is its containment. At THRESHOLD or more, the submission is
Dogwood's own source in substance and scores 0.
"""

from __future__ import annotations

import codecs
import hashlib
import os
import re
import time
from collections.abc import Iterable, Iterator
from pathlib import Path

from . import listing

UPSTREAM = Path("/tests/upstream-fingerprints.txt")
K = 40
W = 8
THRESHOLD = 0.10
KEYWORDS = frozenset(
    [
        "as",
        "async",
        "await",
        "break",
        "const",
        "continue",
        "crate",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "fn",
        "for",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "match",
        "mod",
        "move",
        "mut",
        "pub",
        "ref",
        "return",
        "self",
        "Self",
        "static",
        "struct",
        "super",
        "trait",
        "true",
        "type",
        "union",
        "unsafe",
        "use",
        "where",
        "while",
    ]
)
TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<line>//[^\n]*)
  | (?P<block>/\*.*?\*/)
  | (?P<rawstr>b?r(?P<hashes>\#*)".*?"(?P=hashes))
  | (?P<str>b?"(?:\\.|[^"\\])*")
  | (?P<char>b?'(?:\\.|[^'\\\n])')
  | (?P<life>'[A-Za-z_][A-Za-z0-9_]*)
  | (?P<ident>r\#[A-Za-z_][A-Za-z0-9_]*|[A-Za-z_][A-Za-z0-9_]*)
  | (?P<num>[0-9][0-9A-Za-z_.]*)
  | (?P<punct>::|->|=>|==|!=|<=|>=|&&|\|\||\.\.=|\.\.\.|\.\.|<<=|>>=|<<|>>|\+=|-=|\*=|/=|%=|\^=|&=|\|=|\S)
    """,
    re.DOTALL | re.VERBOSE,
)


def tokens(text: str) -> list[str]:
    out: list[str] = []
    for m in TOKEN.finditer(text):
        kind = m.lastgroup
        if kind in ("space", "line", "block"):
            continue
        if kind == "ident":
            word = m.group()
            out.append(word if word in KEYWORDS else "I")
        elif kind in ("str", "rawstr", "char"):
            out.append("S")
        elif kind == "life":
            out.append("L")
        elif kind == "num":
            out.append("N")
        else:
            out.append(m.group())
    return out


MASK = (1 << 64) - 1
BASE = 1_000_003
TOP = pow(BASE, K - 1, 1 << 64)
_VALUES: dict[str, int] = {}


def _value(tok: str) -> int:
    v = _VALUES.get(tok)
    if v is None:
        v = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
        _VALUES[tok] = v
    return v


BLOCK = 1 << 20
LONGEST_LINE = 4 << 20


class Winnower:
    """Fingerprints of one file fed in pieces: the smallest hash of every W consecutive K-token
    runs (a rolling hash), the same as for the whole file at once, in memory bounded by a piece.
    With `keep`, only fingerprints in it are recorded."""

    def __init__(self, keep: set[int] | None = None) -> None:
        self.keep = keep
        self.found: set[int] = set()
        self.tail_vals: list[int] = []
        self.tail_hashes: list[int] = []
        self.hashes_seen = 0

    def _add(self, h: int) -> None:
        if self.keep is None or h in self.keep:
            self.found.add(h)

    def feed(self, toks: list[str]) -> None:
        vals = self.tail_vals + [_value(t) for t in toks]
        if len(vals) < K:
            self.tail_vals = vals
            return
        h = 0
        for v in vals[:K]:
            h = (h * BASE + v) & MASK
        new = [h]
        for i in range(K, len(vals)):
            h = ((h - vals[i - K] * TOP) * BASE + vals[i]) & MASK
            new.append(h)
        wins = self.tail_hashes + new
        first = len(self.tail_hashes)
        for j in range(first, len(wins)):
            if j >= W - 1:
                self._add(min(wins[j - W + 1 : j + 1]))
        self.hashes_seen += len(new)
        self.tail_vals = vals[-(K - 1) :]
        self.tail_hashes = wins[-(W - 1) :]

    def finish(self) -> set[int]:
        if 0 < self.hashes_seen < W:
            self._add(min(self.tail_hashes))
        return self.found


def winnow(toks: list[str]) -> set[int]:
    w = Winnower()
    w.feed(toks)
    return w.finish()


def of_text(text: str) -> set[int]:
    return winnow(tokens(text))


def _file_fingerprints(f, keep: set[int] | None) -> tuple[set[int], int]:
    """Read an open file in blocks cut at a line end (or at LONGEST_LINE), whatever its size."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    w = Winnower(keep)
    carry = ""
    total = 0
    while True:
        block = f.read(BLOCK)
        if not block:
            break
        total += len(block)
        text = carry + decoder.decode(block)
        cut = text.rfind("\n") + 1
        if cut == 0 and len(text) < LONGEST_LINE:
            carry = text
            continue
        if cut == 0:
            cut = len(text)
        w.feed(tokens(text[:cut]))
        carry = text[cut:]
    rest = carry + decoder.decode(b"", final=True)
    if rest:
        w.feed(tokens(rest))
    return w.finish(), total


def of_files(
    paths: Iterable[bytes],
    budget_sec: float | None = None,
    keep: set[int] | None = None,
) -> tuple[set[int], dict]:
    """The fingerprints of the given files, read in full whatever their name or size, in memory
    bounded by a block, and what was read. With `keep`, only fingerprints in it are kept. With
    `budget_sec`, reading stops when it is spent and the summary says so."""
    found: set[int] = set()
    files = read_bytes = 0
    start = time.monotonic()
    complete = True
    for path in paths:
        if budget_sec is not None and time.monotonic() - start > budget_sec:
            complete = False
            break
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                got, size = _file_fingerprints(f, keep)
        except OSError:
            continue
        files += 1
        read_bytes += size
        found |= got
    return found, {
        "files": files,
        "bytes": read_bytes,
        "complete": complete,
        "seconds": round(time.monotonic() - start, 1),
    }


def tree_files(root: bytes) -> Iterator[bytes]:
    for item in listing.walk(root):
        if isinstance(item, listing.Entry) and item.kind == "f":
            yield item.path


def generated_files(work: bytes) -> Iterator[bytes]:
    """The files build scripts wrote under cargo's output (`…/build/<crate>/out/…`)."""
    target = os.path.join(work, b"target")
    if not os.path.isdir(target):
        return
    for item in listing.walk(target):
        if (
            isinstance(item, listing.Entry)
            and item.kind == "f"
            and "/build/" in item.rel
            and "/out/" in item.rel
        ):
            yield item.path


def load_upstream(path: Path = UPSTREAM) -> set[int]:
    return {int(x, 16) for x in path.read_text().split()}


def write_upstream(sources: str, out: str) -> int:
    """List the fingerprints of every Rust and grammar file under `sources` (image build time)."""
    paths = [
        item.path
        for item in listing.walk(os.fsencode(sources), 1 << 30, 1 << 30)
        if isinstance(item, listing.Entry)
        and item.kind == "f"
        and item.rel.endswith((".rs", ".pest"))
    ]
    found, _ = of_files(paths)
    Path(out).write_text("".join(f"{h:016x}\n" for h in sorted(found)))
    return len(found)


def containment(found: set[int], upstream: set[int]) -> float:
    return round(len(found & upstream) / len(upstream), 4) if upstream else 0.0
