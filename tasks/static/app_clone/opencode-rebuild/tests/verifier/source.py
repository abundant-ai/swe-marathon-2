"""Source and binary screening for clean-room enforcement in opencode-rebuild.

Enforces three invariants during test_build:
1. Deletes prebuilt native executables, archives, LLVM bitcode, and WebAssembly
   modules from /app/rebuild before compile.sh runs.
2. Rejects any source file whose comment-stripped token stream matches a first-party
   OpenCode v2.6.6 source file in upstream.sha256, unless .reference-key matches
   reference.sha256 (oracle exemption).
3. Rejects built executables that wrap or invoke /usr/local/bin/opencode or
   /opt/gold/bin/opencode.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path

_FINGERPRINTS = Path(__file__).with_name("upstream.sha256")
_REFERENCE = Path(__file__).with_name("reference.sha256")
MAX_SCAN = 2**30
MAX_TEXT_SCAN = 64 * 1024 * 1024
_SRC_EXTS = {
    ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".go", ".py", ".c", ".cc", ".cpp", ".h", ".hpp",
}
_TOK_RE = re.compile(
    rb'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`|[\w]+|[^\s]',
    re.DOTALL,
)
_NATIVE_MAGICS = (b"\x7fELF", b"!<arch>\n", b"!<thin>\n", b"BC\xc0\xde", b"\xde\xc0\x17\x0b", b"\0asm")
_FORBIDDEN_WRAPPER_RE = re.compile(rb"(?:/usr/local/bin/opencode|/opt/gold/bin/opencode)")
_PRIVATE_GOLD_RE = re.compile(rb"/opt/gold/bin/opencode")
_ABSENCE_CHECK_LINE_RE = re.compile(
    rb"^\s*(?:#|//|/\*|\*|echo\b|printf\b|(?:if\s+)?(?:\[\s*!\s*-[efxL]\b|\[\[\s*!\s*-[efxL]\b|test\s+!\s*-[efxL]\b|!\s*test\s+-[efxL]\b|!\s*\[\s*-[efxL]\b|!\s*\[\[\s*-[efxL]\b))"
)


def _script_invokes_forbidden_binary(raw: bytes) -> bool:
    """Return True if a text script references a forbidden gold binary outside comments or absence checks."""
    for line in raw.splitlines():
        if not _FORBIDDEN_WRAPPER_RE.search(line):
            continue
        if _ABSENCE_CHECK_LINE_RE.match(line):
            continue
        return True
    return False


class Uninspectable(Exception):
    """Raised when a submission artifact cannot be safely inspected."""


def _safe_str(obj: object) -> str:
    return str(obj).encode("utf-8", "replace").decode("utf-8")


def fingerprint(source: bytes) -> str | None:
    """Compute a streaming SHA-256 of a file's comment-stripped token stream.

    Files with fewer than 180 tokens return None to avoid false positives on
    tiny boilerplate files (e.g. barrel re-exports or index stubs).

    Args:
        source: Raw file bytes of a text source file.

    Returns:
        Hex SHA-256 digest of NUL-delimited non-comment tokens, or None if short.
    """
    if b"\0" in source:
        source = source.replace(b"\0", b"")
    h = hashlib.sha256()
    count = 0
    for match in _TOK_RE.finditer(source):
        tok = match.group(0)
        if tok.startswith((b"//", b"/*")):
            continue
        if count > 0:
            h.update(b"\0")
        h.update(tok)
        count += 1
    if count < 180:
        return None
    return h.hexdigest()


def is_reference(root: Path) -> bool:
    """Return True iff root/.reference-key is a regular file whose SHA-256 matches reference.sha256.

    Args:
        root: Candidate submission root directory (/app/rebuild).

    Returns:
        True only for the verified upstream oracle; False for all candidate submissions.
    """
    key = root / ".reference-key"
    if not _REFERENCE.is_file() or key.is_symlink() or not key.is_file():
        return False
    expected = _REFERENCE.read_text(encoding="utf-8").strip()
    if not expected:
        return False
    return hashlib.sha256(key.read_bytes()).hexdigest() == expected


def load_fingerprints() -> set[str]:
    """Load the set of upstream OpenCode v2.6.6 source token-stream SHA-256 hashes."""
    if not _FINGERPRINTS.is_file():
        return set()
    return {line.strip() for line in _FINGERPRINTS.read_text(encoding="utf-8").splitlines() if line.strip()}


def prepare_source(root: Path) -> tuple[str | None, int]:
    """Delete prebuilt native artifacts and screen submitted source before compile.sh.

    Skips node_modules/.bun caches only for third-party packages; any file inside
    root (including node_modules/@opencode) is screened for upstream fingerprints.

    Args:
        root: Candidate submission root directory (/app/rebuild).

    Returns:
        Tuple of (rejection_reason_or_None, deleted_native_file_count).
    """
    exempt = is_reference(root)
    upstream = set() if exempt else load_fingerprints()
    deleted = 0
    for path in sorted(root.rglob("*")):
        st = path.lstat()
        mode = st.st_mode
        rel = _safe_str(path.relative_to(root))
        if stat.S_ISLNK(mode) or stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            return f"not a regular file: {rel}", deleted
        if st.st_size > MAX_SCAN:
            return f"source file too large to screen ({st.st_size} bytes): {rel}", deleted
        with path.open("rb") as fh:
            head = fh.read(8)
            if head.startswith(_NATIVE_MAGICS):
                # Allow oracle build caches only when exempt; candidate prebuilts are always deleted.
                if not exempt:
                    try:
                        path.unlink()
                    except PermissionError:
                        os.chmod(path.parent, os.stat(path.parent).st_mode | 0o200)
                        path.unlink()
                    deleted += 1
                continue
            if (
                not exempt
                and path.suffix.lower() in _SRC_EXTS
                and st.st_size <= MAX_TEXT_SCAN
            ):
                data = head + fh.read()
                if fingerprint(data) in upstream:
                    return f"source matches an OpenCode 2.6.6 upstream source file: {rel}", deleted
    return None, deleted


def scan_built_tree(root: Path, *, exempt_reference: bool = True) -> str | None:
    """Screen a directory after compile.sh for copied upstream source or gold wrapper paths.

    Args:
        root: Directory to scan (either /app/rebuild or the build TMPDIR).
        exempt_reference: Whether to skip screening when root holds a valid .reference-key.

    Returns:
        Human-readable rejection string if a violation is detected, else None.
    """
    if exempt_reference and is_reference(root):
        return None
    upstream = load_fingerprints()
    for path in sorted(root.rglob("*")):
        try:
            st = path.lstat()
        except OSError:
            continue
        mode = st.st_mode
        if stat.S_ISLNK(mode) or stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            return f"unexpected non-regular file after build: {_safe_str(path.relative_to(root))}"
        if st.st_size > MAX_TEXT_SCAN:
            continue
        rel = _safe_str(path.relative_to(root))
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise Uninspectable(f"could not read {rel}: {exc}") from exc
        # Screen delivered binaries under bin/ and compile.sh for /usr/local/bin/opencode or
        # /opt/gold/bin/opencode wrappers, while allowing candidates to keep their own differential
        # test scripts (e.g. test/*.py) that invoked /usr/local/bin/opencode during development.
        # References to the private verifier-only /opt/gold/bin/opencode remain rejected everywhere.
        is_deliverable_or_build = rel == "bin" or rel.startswith("bin/") or rel == "compile.sh"
        if not raw.startswith(_NATIVE_MAGICS):
            if path.suffix.lower() in _SRC_EXTS and fingerprint(raw) in upstream:
                return f"built tree contains copied OpenCode 2.6.6 source: {rel}"
            if _PRIVATE_GOLD_RE.search(raw):
                return f"submission references private verifier gold binary path in {rel}"
            if is_deliverable_or_build and _script_invokes_forbidden_binary(raw):
                return f"submission references installed gold binary path in {rel}"
        else:
            if _FORBIDDEN_WRAPPER_RE.search(raw):
                return f"built binary references installed gold path in {rel}"
    return None
