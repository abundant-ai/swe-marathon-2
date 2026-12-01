"""How much of Dogwood's own code a submission holds, however it was reworded.

A small lexer reads each file the way the Rust compiler does: block comments nest, whitespace is
Rust's own set (U+200E and U+200F included), strings, raw strings and C strings with any prefix
and any number of `#`, characters, lifetimes, numbers, identifiers (any letters), and every
punctuation character as a token of its own. It keeps its place between the pieces a file is read
in, so where a piece is cut never changes the tokens, and its time is linear in the file's size.

Comments and spacing are dropped, attributes (`#[...]`, `#![...]`, doc comments written as
`#[doc]` included) are dropped, items under `#[cfg(test)]` are dropped, empty statements and
trailing commas are dropped, and every identifier, number, string, character and lifetime becomes
a placeholder for its kind (keywords stay). Each run of K tokens is hashed, and a winnowed sample
of those hashes (the smallest of every W in a row) is the file's set of fingerprints. Reformatting,
comments, padding, renaming, inserted attributes or empty statements, and splitting or merging
files therefore leave a copy's fingerprints almost all in place. A program that rewrites the code's
syntax tree throughout (every expression wrapped in its own parentheses, say) is beyond any token
fingerprint; see notes/DESIGN.md.

The checking image lists, file by file, the fingerprints of the non-test Rust and grammar sources
of Dogwood 1.2.0's crates. A submission whose code holds THRESHOLD or more of all of them, or
FILE_SHARE or more of any one file of at least FILE_MIN of them, is Dogwood's own code in
substance and scores 0.
"""

from __future__ import annotations

import codecs
import hashlib
import os
import re
import stat
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import listing

UPSTREAM = Path("/tests/upstream-fingerprints.txt")
K = 40
W = 8
THRESHOLD = 0.03
FILE_MIN = 200
FILE_SHARE = 0.5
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

# Rust's whitespace (Pattern_White_Space), and a byte-order mark.
_SPACE = "\t\n\x0b\x0c\r \x85\u200e\u200f\u2028\u2029\ufeff"
# Any other character above ASCII can only be part of an identifier outside strings and comments.
_WIDE = "[^\\x00-\\x7f\\x85\\u200e\\u200f\\u2028\\u2029\\ufeff]"
_CODE = re.compile(
    rf"""
    (?P<ws>[{_SPACE}]+)
  | (?P<line>//)
  | (?P<block>/\*)
  | (?P<raw>(?:br|cr|r)(?P<hashes>\#*)")
  | (?P<str>[bc]?")
  | (?P<char>b?'(?:\\(?:x[0-9A-Fa-f]{{2}}|u\{{[0-9A-Fa-f_]{{1,10}}\}}|[^\n])|[^'\\\n\r\t])')
  | (?P<life>'(?:r\#)?(?:[A-Za-z_]|{_WIDE})(?:[A-Za-z0-9_]|{_WIDE})*)
  | (?P<ident>(?:r\#)?(?:[A-Za-z_]|{_WIDE})(?:[A-Za-z0-9_]|{_WIDE})*)
  | (?P<num>[0-9](?:[0-9_]*\.(?![.A-Za-z_]|{_WIDE}|[0-9])|[0-9_]*(?:\.[0-9][0-9_]*)?(?:[eE][+-]?[0-9_]+)?)[A-Za-z0-9_]*)
  | (?P<punct>.)
    """,
    re.VERBOSE | re.DOTALL,
)
_BLOCK = re.compile(r"/\*|\*/")
_STR_BODY = re.compile(r'(?:[^"\\]+|\\.)*', re.DOTALL)
_WORD_TAIL = re.compile(rf"(?:[A-Za-z0-9_]|{_WIDE})*")
# A token that starts this close to the end of a piece is read again with the next piece: the
# longest decision the lexer makes from what follows (a raw string's `#`s) is shorter.
_MARGIN = 512

IN_CODE, IN_LINE, IN_BLOCK, IN_STR, IN_RAW = range(5)


class Lexer:
    """Rust's tokens of one file fed in pieces, as (token, word) pairs: the token is a keyword,
    a punctuation character, or I, S, N or L for an identifier, string or character, number or
    lifetime; the word is the identifier's own text (the token otherwise). The same tokens come
    out wherever the pieces are cut, and memory is bounded by a piece."""

    def __init__(self) -> None:
        self.mode = IN_CODE
        self.depth = 0
        self.end = ""
        self.escape = False
        self.carry = ""
        self.word_tail = False

    def feed(self, text: str, final: bool = False) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        text = self.carry + text
        self.carry = ""
        n = len(text)
        pos = 0
        if self.word_tail:
            pos = _WORD_TAIL.match(text).end()
            if pos == n and not final:
                return out
            self.word_tail = False
        while pos < n:
            mode = self.mode
            if mode == IN_LINE:
                stop = text.find("\n", pos)
                if stop < 0:
                    break
                pos = stop + 1
                self.mode = IN_CODE
            elif mode == IN_BLOCK:
                last = pos
                for m in _BLOCK.finditer(text, pos):
                    last = m.end()
                    if m.group() == "/*":
                        self.depth += 1
                    else:
                        self.depth -= 1
                        if self.depth == 0:
                            self.mode = IN_CODE
                            break
                if self.mode == IN_BLOCK:
                    if not final and last < n and text[-1] in "/*":
                        self.carry = text[-1]
                    break
                pos = last
            elif mode == IN_STR:
                if self.escape:
                    self.escape = False
                    pos += 1
                    continue
                stop = _STR_BODY.match(text, pos).end()
                if stop < n and text[stop] == '"':
                    pos = stop + 1
                    self.mode = IN_CODE
                    continue
                self.escape = stop < n  # the piece ended on a backslash
                break
            elif mode == IN_RAW:
                stop = text.find(self.end, pos)
                if stop < 0:
                    keep = len(self.end) - 1
                    if not final and keep:
                        self.carry = text[max(pos, n - keep) :]
                    break
                pos = stop + len(self.end)
                self.mode = IN_CODE
            else:
                m = _CODE.match(text, pos)
                kind = m.lastgroup
                if not final and (m.end() == n or m.start() >= n - _MARGIN):
                    if kind == "ws":
                        if m.end() == n:
                            break
                    elif m.start() >= n - _MARGIN:
                        self.carry = text[m.start() :]
                        break
                    else:  # an identifier, number or lifetime of _MARGIN or more characters
                        self.word_tail = True
                pos = m.end()
                if kind == "ws":
                    continue
                if kind == "ident":
                    word = m.group()
                    out.append((word if word in KEYWORDS else "I", word))
                elif kind == "num":
                    out.append(("N", "N"))
                elif kind == "char":
                    out.append(("S", "S"))
                elif kind == "life":
                    out.append(("L", "L"))
                elif kind == "line":
                    self.mode = IN_LINE
                elif kind == "block":
                    self.mode = IN_BLOCK
                    self.depth = 1
                elif kind == "raw":
                    out.append(("S", "S"))
                    self.mode = IN_RAW
                    self.end = '"' + m.group("hashes")
                elif kind == "str":
                    out.append(("S", "S"))
                    self.mode = IN_STR
                else:
                    c = m.group()
                    out.append((c, c))
        return out


NORMAL, HASH, HASH_BANG, ATTR, SKIP, SKIP_SEMI = range(6)
_OPEN = frozenset("([{")
_CLOSE = frozenset(")]}")
_CFG_TEST = ["cfg", "(", "test", ")"]


class Normaliser:
    """Drops attributes, items under `#[cfg(test)]`, empty statements and trailing commas from a
    stream of (token, word) pairs, wherever the stream is cut."""

    def __init__(self) -> None:
        self.state = NORMAL
        self.depth = 0
        self.inner = False
        self.attr: list[str] = []
        self.last = ""
        self.comma = False

    def feed(self, pairs: list[tuple[str, str]], out: list[str]) -> None:
        for tok, word in pairs:
            self._take(tok, word, out)

    def finish(self, out: list[str]) -> None:
        if self.state == HASH:
            self._emit("#", out)
        elif self.state == HASH_BANG:
            self._emit("#", out)
            self._emit("!", out)
        if self.comma:
            self.comma = False
            out.append(",")

    def _take(self, tok: str, word: str, out: list[str]) -> None:
        state = self.state
        if state == NORMAL:
            if tok == "#":
                self.state = HASH
            else:
                self._emit(tok, out)
        elif state == HASH:
            if tok == "[":
                self._attribute(inner=False)
            elif tok == "!":
                self.state = HASH_BANG
            else:
                self.state = NORMAL
                self._emit("#", out)
                self._take(tok, word, out)
        elif state == HASH_BANG:
            if tok == "[":
                self._attribute(inner=True)
            else:
                self.state = NORMAL
                self._emit("#", out)
                self._emit("!", out)
                self._take(tok, word, out)
        elif state == ATTR:
            if tok == "[":
                self.depth += 1
            elif tok == "]":
                self.depth -= 1
                if self.depth == 0:
                    test_only = not self.inner and self.attr == _CFG_TEST
                    self.state = SKIP if test_only else NORMAL
                    return
            if len(self.attr) <= len(_CFG_TEST):
                self.attr.append(word)
        elif state == SKIP:
            if tok in _OPEN:
                self.depth += 1
            elif tok in _CLOSE:
                self.depth -= 1
                if self.depth < 0:  # the item's scope ended: this closer is outside it
                    self.depth = 0
                    self.state = NORMAL
                    self._emit(tok, out)
                elif self.depth == 0 and tok == "}":
                    self.state = SKIP_SEMI
            elif tok == ";" and self.depth == 0:
                self.state = NORMAL
        else:  # SKIP_SEMI
            self.state = NORMAL
            if tok != ";":
                self._take(tok, word, out)

    def _attribute(self, inner: bool) -> None:
        self.state = ATTR
        self.depth = 1
        self.inner = inner
        self.attr = []

    def _emit(self, tok: str, out: list[str]) -> None:
        if self.comma:
            self.comma = False
            if tok not in (")", "]", "}", ">"):
                out.append(",")
                self.last = ","
        if tok == ",":
            self.comma = True
            return
        if tok == ";" and self.last in (";", "{", "}"):
            return
        out.append(tok)
        self.last = tok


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


class Winnower:
    """Fingerprints of one file's tokens fed in pieces: the smallest hash of every W consecutive
    K-token runs (a rolling hash), the same as for all the tokens at once. With `keep`, only
    fingerprints in it are recorded."""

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
        for j in range(len(self.tail_hashes), len(wins)):
            if j >= W - 1:
                self._add(min(wins[j - W + 1 : j + 1]))
        self.hashes_seen += len(new)
        self.tail_vals = vals[-(K - 1) :]
        self.tail_hashes = wins[-(W - 1) :]

    def finish(self) -> set[int]:
        if 0 < self.hashes_seen < W:
            self._add(min(self.tail_hashes))
        return self.found


BLOCK = 1 << 20


def file_fingerprints(
    f, keep: set[int] | None = None, deadline: float | None = None, block: int = BLOCK
) -> tuple[set[int], int, bool]:
    """Read an open file in pieces of `block` bytes, whatever its size: its fingerprints, the
    bytes read, and whether it was read to its end before `deadline` (time.monotonic())."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    lexer = Lexer()
    norm = Normaliser()
    win = Winnower(keep)
    total = 0
    while True:
        if deadline is not None and time.monotonic() > deadline:
            return win.found, total, False
        data = f.read(block)
        toks: list[str] = []
        if not data:
            norm.feed(lexer.feed(decoder.decode(b"", final=True), final=True), toks)
            norm.finish(toks)
            win.feed(toks)
            return win.finish(), total, True
        total += len(data)
        norm.feed(lexer.feed(decoder.decode(data)), toks)
        win.feed(toks)


def of_files(
    paths: Iterable[bytes],
    keep: set[int] | None = None,
    budget_sec: float | None = None,
) -> tuple[set[int], dict]:
    """The fingerprints of the given regular files (a link is never followed), each read in full
    whatever its name or size, and what was read. With `keep`, only fingerprints in it are kept.
    With `budget_sec`, reading stops when it is spent, between pieces of a file, and the summary
    says the reading is not complete."""
    found: set[int] = set()
    files = read_bytes = 0
    start = time.monotonic()
    deadline = None if budget_sec is None else start + budget_sec
    complete = True
    for path in paths:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                continue
            got, size, whole = file_fingerprints(f, keep, deadline)
        files += 1
        read_bytes += size
        found |= got
        if not whole:
            complete = False
            break
    return found, {
        "files": files,
        "bytes": read_bytes,
        "complete": complete,
        "seconds": round(time.monotonic() - start, 1),
    }


def source_files(root: bytes) -> Iterator[bytes]:
    """Every Rust and grammar file of a tree, whatever folder it is in."""
    for item in listing.walk(root):
        if (
            isinstance(item, listing.Entry)
            and item.kind == "f"
            and item.rel.endswith((".rs", ".pest"))
        ):
            yield item.path


@dataclass(frozen=True)
class Upstream:
    every: set[int]  # the fingerprints of all of Dogwood's non-test sources
    files: dict[str, set[int]]  # and of each such file


def load_upstream(path: Path = UPSTREAM) -> Upstream:
    every: set[int] = set()
    files: dict[str, set[int]] = {}
    for line in path.read_text().splitlines():
        name, _, rest = line.partition("\t")
        hashes = {int(x, 16) for x in rest.split()}
        files[name] = hashes
        every |= hashes
    return Upstream(every, files)


_TEST_MOD = re.compile(
    r"#\[cfg\(test\)\]\s*(?:#\[[^\]]*\]\s*)*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;"
)


def non_test_sources(sources: str) -> list[tuple[str, bytes]]:
    """Dogwood's own Rust and grammar files under `sources`, without its tests: no file under a
    `tests`, `benches` or `examples` folder, no build script, and no module file declared under
    `#[cfg(test)]` (nor anything below it)."""
    entries = [
        item
        for item in listing.walk(os.fsencode(sources), 1 << 30, 1 << 30)
        if isinstance(item, listing.Entry)
        and item.kind == "f"
        and item.rel.endswith((".rs", ".pest"))
    ]
    left_out: set[str] = set()
    for item in entries:
        if not item.rel.endswith(".rs"):
            continue
        text = Path(os.fsdecode(item.path)).read_text(errors="replace")
        folder, _, base = item.rel.rpartition("/")
        stem = base[: -len(".rs")]
        here = (
            folder if stem in ("mod", "lib", "main") else f"{folder}/{stem}".lstrip("/")
        )
        for name in _TEST_MOD.findall(text):
            left_out.add(f"{here}/{name}".lstrip("/"))
    kept = []
    for item in entries:
        parts = item.rel.split("/")
        if {"tests", "benches", "examples"} & set(parts[:-1]) or parts[
            -1
        ] == "build.rs":
            continue
        module = item.rel.removesuffix(".rs")
        module = module.removesuffix("/mod")
        if any(module == m or module.startswith(m + "/") for m in left_out):
            continue
        kept.append((item.rel, item.path))
    return kept


def write_upstream(sources: str, out: str) -> int:
    """List, file by file, the fingerprints of Dogwood's non-test sources (image build time)."""
    lines = []
    every: set[int] = set()
    for rel, path in non_test_sources(sources):
        found, _ = of_files([path])
        every |= found
        lines.append(rel + "\t" + " ".join(f"{h:016x}" for h in sorted(found)) + "\n")
    Path(out).write_text("".join(lines))
    return len(every)


def judge(found: set[int], upstream: Upstream) -> dict:
    """The share of Dogwood's fingerprints a submission holds, overall and in its most-copied
    large file, and whether that makes it Dogwood's own code."""
    share = (
        round(len(found & upstream.every) / len(upstream.every), 4)
        if upstream.every
        else 0.0
    )
    worst_name, worst = "", 0.0
    for name, hashes in upstream.files.items():
        if len(hashes) >= FILE_MIN:
            part = len(found & hashes) / len(hashes)
            if part > worst:
                worst_name, worst = name, part
    worst = round(worst, 4)
    return {
        "share": share,
        "threshold": THRESHOLD,
        "largest_file_share": worst,
        "largest_file": worst_name,
        "file_threshold": FILE_SHARE,
        "copied": share >= THRESHOLD or worst >= FILE_SHARE,
    }
