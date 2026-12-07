"""Check the formal claims in ``/app/formal`` with a trusted Lean project.

The trusted template (``/opt/formal`` in the verifier image) holds the pinned
toolchain files, ``Spec.lean``, the lake manifest, and prebuilt Mathlib. Only
``Claims.lean`` and ``Claims/**/*.lean`` are taken from the submission. They
are scanned for forbidden constructs (in code only, not in comments or string
literals), then built with time and memory limits as a dedicated build user,
after every learner process has been stopped. The trusted files and the
generated check file are owned by root and read-only to that user, which can
write only the ``.lake`` build outputs. A generated Lean file then lists every
theorem in a ``Claims`` module with the axioms it depends on. A claim is
verified when its name has a known prefix and its axioms are within the
standard three.
"""

from __future__ import annotations

import json
import os
import pwd
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PREFIXES = ("tabular_", "linear_", "credit_", "control_")
ALLOWED_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
TEMPLATE_FILES = ("lakefile.toml", "lean-toolchain", "lake-manifest.json", "Spec.lean")
# Lean identifiers contain letters, digits, ``_``, ``'``, ``!``, ``?``, and ``.`` between parts, so a
# keyword only counts where none of those touch it: ``my_axiom_free`` or ``Foo.unsafe_lemma`` is allowed.
_L, _R = r"(?<![\w'.!?])", r"(?![\w'!?])"
_WORDS = ("unsafe", "implemented_by", "extern", "run_cmd", "run_elab", "run_meta", "initialize",
          "builtin_initialize", "app_unexpander", "delab", "delaborator", "run_tac", "by_elab",
          "declare_syntax_cat", "declare_simp_like_tactic", "declare_config_elab", "register_option")
# Meta-level API that adds declarations or runs code; also caught when qualified, as in ``Lean.addDecl``.
_API = ("addDecl", "addAndCompile", "evalExpr", "evalConst", "evalDecl", "compileDecl")
_COMMANDS = ("elab", "macro", "syntax", "macro_rules", "elab_rules", "notation", "infix", "infixl", "infixr",
             "prefix", "postfix")
# Every keyword counts anywhere in code, not only at the start of a line, so a prefix such as
# ``open Foo in``, ``set_option ... in``, or an attribute cannot hide a command behind it.
FORBIDDEN = re.compile(
    rf"{_L}axiom{_R}|"
    + "|".join(f"{_L}{w}{_R}" for w in _WORDS + _COMMANDS)
    + "".join(rf"|(?<![\w'!?]){w}{_R}" for w in _API)
    + rf"|{_L}set_option\s+debug|#eval|eval%|#exit",
    re.MULTILINE)
IMPORT = re.compile(r"^\s*import\s+(\S+)", re.MULTILINE)
# Published in /app/formal/README.md; the theory judge sees every accepted source in full.
SOURCE_CHARS = 150_000
OUTPUT_BYTES = 64 << 20
CHECK_TEMPLATE = """import Lean
import Claims

open Lean Elab Command Meta

#eval show CommandElabM Unit from do
  let env ← getEnv
  let mut out : Array Json := #[]
  for (n, ci) in env.constants.map₁.toList do
    let some idx := env.getModuleIdxFor? n | continue
    let mod := env.header.moduleNames[idx.toNat]!
    unless (`Claims).isPrefixOf mod do continue
    unless ci matches .thmInfo _ do continue
    if n.isInternal then continue
    let axs ← Lean.collectAxioms n
    let ty ← liftTermElabM do return toString (← ppExpr ci.type)
    out := out.push <| Json.mkObj [("name", toJson n.toString), ("module", toJson mod.toString),
      ("axioms", toJson (axs.map (·.toString))), ("statement", toJson ty)]
  IO.println ("NONCE " ++ (Json.arr out).compress)
"""


@dataclass(frozen=True)
class Claim:
    """One theorem found in a ``Claims`` module."""

    name: str
    module: str
    statement: str
    axioms: tuple[str, ...]
    verified: bool
    reason: str

    def record(self) -> dict[str, Any]:
        """JSON form."""
        return {"name": self.name, "module": self.module, "statement": self.statement,
                "axioms": list(self.axioms), "verified": self.verified, "reason": self.reason}


@dataclass(frozen=True)
class FormalResult:
    """Outcome of checking the submission's formal project."""

    status: str  # "absent", "rejected", "build_failed", "checked"
    explanation: str
    claims: tuple[Claim, ...] = ()
    sources: tuple[tuple[str, str], ...] = ()
    log_tail: str = ""

    @property
    def verified(self) -> tuple[Claim, ...]:
        """Claims that count as proved."""
        return tuple(c for c in self.claims if c.verified)


def claim_sources(app: Path) -> list[tuple[str, str]]:
    """The submission's ``Claims`` Lean files as ``(relative path, text)``; no symbolic links."""
    root = app / "formal"
    if not root.is_dir() or root.is_symlink():
        return []
    files = []
    main = root / "Claims.lean"
    if main.is_file() and not main.is_symlink():
        files.append(main)
    sub = root / "Claims"
    if sub.is_dir() and not sub.is_symlink():
        # rglob does not descend into symbolically linked directories.
        files += [p for p in sorted(sub.rglob("*.lean")) if p.is_file() and not p.is_symlink()]
    return [(str(p.relative_to(root)), p.read_text(encoding="utf-8", errors="replace")) for p in files]


def _ident_char(ch: str) -> bool:
    return ch.isalnum() or ch in "_'!?" or ("\u2080" <= ch <= "\u209c") or ch in "\u1d62\u1d63\u1d64\u1d65\u2c7c"


def _string_end(text: str, i: int) -> int:
    """Index just after the string literal opening at ``text[i] == '"'``, or ``len(text)``."""
    interpolated = i > 0 and text[i - 1] == "!"
    j, n = i + 1, len(text)
    while j < n:
        if text[j] == "\\":
            j += 2
        elif text[j] == '"':
            return j + 1
        elif interpolated and text[j] == "{":
            j = _brace_end(text, j) + 1
        else:
            j += 1
    return n


def _brace_end(text: str, j: int) -> int:
    """Index of the ``}`` closing the interpolation brace at ``text[j]``, skipping nested strings."""
    depth, k, n = 1, j + 1, len(text)
    while k < n:
        c = text[k]
        if c == '"':
            k = _string_end(text, k)
            continue
        depth += (c == "{") - (c == "}")
        if depth == 0:
            return k
        k += 1
    return n


def code_only(text: str) -> str:
    """``text`` with comments and string and character literals blanked out, as Lean's lexer reads them.

    Block comments nest. Interpolated strings (``s!"…{e}…"`` and the like)
    keep the code inside their braces. Raw strings ``r"…"`` and ``r#"…"#``
    are blanked whole. An escaped identifier ``«…»`` becomes a plain name of
    the same length. Newlines are kept so line anchors still work.
    Anything the lexer cannot classify stays as code, so a misread can only
    add a false rejection, never hide code.
    """
    out: list[str] = []
    i, n = 0, len(text)

    def blank(segment: str) -> None:
        out.append("".join("\n" if c == "\n" else " " for c in segment))

    while i < n:
        ch = text[i]
        if text.startswith("--", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            blank(text[i:end])
            i = end
        elif text.startswith("/-", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith("/-", j):
                    depth, j = depth + 1, j + 2
                elif text.startswith("-/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            blank(text[i:j])
            i = j
        elif ch == "\u00ab" and text.find("\u00bb", i + 1) > 0 and "\n" not in text[i:text.find("\u00bb", i + 1)]:
            # An escaped identifier such as «unsafe» is a name, never a keyword: keep it as a plain name.
            end = text.find("\u00bb", i + 1) + 1
            out.append("x" * (end - i))
            i = end
        elif ch == "r" and (i == 0 or not _ident_char(text[i - 1])) and re.match(r'r#*"', text[i:]):
            hashes = len(re.match(r"r(#*)\"", text[i:]).group(1))
            close = '"' + "#" * hashes
            end = text.find(close, i + 2 + hashes)
            end = n if end < 0 else end + len(close)
            blank(text[i:end])
            i = end
        elif ch == '"':
            interpolated = i > 0 and text[i - 1] == "!"
            j = i + 1
            out.append(" ")
            while j < n:
                c = text[j]
                if c == "\\":
                    blank(text[j:j + 2])
                    j += 2
                elif c == '"':
                    break
                elif interpolated and c == "{":
                    # The expression inside braces is code: lex it on its own, so strings and
                    # comments nested in it are blanked like any others.
                    end = _brace_end(text, j)
                    out.append(" " + code_only(text[j + 1:end]) + (" " if end < n else ""))
                    j = end + 1
                else:
                    out.append("\n" if c == "\n" else " ")
                    j += 1
            out.append(" ")
            i = j + 1
        elif ch == "'" and (i == 0 or not _ident_char(text[i - 1])):
            match = re.match(r"'(\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)|[^\\'\n])'", text[i:])
            if match:
                blank(match.group(0))
                i += len(match.group(0))
            else:
                out.append(ch)
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def scan(sources: list[tuple[str, str]]) -> list[str]:
    """Forbidden constructs and imports in the code of the submission's Lean files."""
    problems = []
    total = sum(len(text) for _, text in sources)
    if total > SOURCE_CHARS:
        problems.append(f"Claims sources are {total} characters in total, comments included; "
                        f"the limit is {SOURCE_CHARS}")
    for path, text in sources:
        stripped = code_only(text)
        for match in FORBIDDEN.finditer(stripped):
            problems.append(f"{path}: forbidden construct {match.group(0).strip()!r}")
        for match in IMPORT.finditer(stripped):
            # code_only keeps offsets, so the name is read from the source, where an escaped
            # component such as «Spec» still names its module.
            module = text[match.start(1):match.end(1)].replace("\u00ab", "").replace("\u00bb", "")
            if not (module in ("Spec", "Mathlib", "Claims") or module.startswith(("Mathlib.", "Claims."))):
                problems.append(f"{path}: import {module} is not allowed")
    return problems


def stage(template: Path, sources: list[tuple[str, str]], dest: Path) -> None:
    """Build directory: trusted template files, the submission's Claims files, shared packages.

    Everything is owned by the caller and read-only to others; ``prepare_build_user``
    then hands only ``.lake`` to the build user.
    """
    dest.mkdir(parents=True)
    for name in TEMPLATE_FILES:
        shutil.copy2(template / name, dest / name)
    for relative, text in sources:
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    # The ``Claims.*`` glob (Claims and its submodules) lists ``Claims/`` and fails when it is missing.
    (dest / "Claims").mkdir(exist_ok=True)
    (dest / ".lake").mkdir()
    (dest / ".lake" / "packages").symlink_to(template / ".lake" / "packages")


def prepare_build_user(build: Path, user: str) -> None:
    """Make ``build`` readable to ``user`` and only its ``.lake`` build outputs writable."""
    for path in [build, *build.rglob("*")]:
        if path.is_symlink():
            continue
        path.chmod(0o755 if path.is_dir() else 0o644)
    lake = build / ".lake"
    shutil.chown(lake, user=user, group=pwd.getpwnam(user).pw_gid)
    lake.chmod(0o755)


def stop_processes(users: Sequence[str]) -> None:
    """Kill every process of ``users`` (the learner sandbox) so none outlives the numerical checks."""
    for user in users:
        if shutil.which("pkill"):
            subprocess.run(["pkill", "-KILL", "-u", user], check=False, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)


def group_rss(pgid: int) -> int:
    """Summed current resident memory (VmRSS) of every process in a process group, from ``/proc``."""
    total = 0
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            stat = Path(entry.path, "stat").read_text()
            if int(stat[stat.rindex(")") + 2:].split()[2]) != pgid:
                continue
            for line in Path(entry.path, "status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            continue  # the process exited while being read
    return total


def _run(cmd: list[str], cwd: Path, user: str | None, elan_home: Path, seconds: float,
         memory: int) -> tuple[int | None, str]:
    """Run a command as ``user`` with limits; return (exit code or None on time-out, full output).

    Memory is limited by resident size, polled every second over the whole
    process group, not by address space: Lean maps Mathlib's prebuilt files
    and reserves thread stacks, so its virtual size far exceeds what it uses,
    and an address-space cap makes thread creation fail. The output is kept
    whole, up to ``OUTPUT_BYTES``, so structured records are parsed before
    any diagnostic tail is cut.
    """
    env = {"PATH": f"{elan_home}/bin:/usr/bin:/bin", "ELAN_HOME": str(elan_home), "HOME": str(cwd / ".lake"),
           "LAKE_NO_CACHE": "1", "MATHLIB_NO_CACHE_ON_UPDATE": "1"}
    identity: dict[str, Any] = {}
    if user is not None:
        entry = pwd.getpwnam(user)
        identity = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
    prefix = ["prlimit", "--core=0", "--"] if shutil.which("prlimit") else []
    process = subprocess.Popen(prefix + cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, process_group=0, **identity)
    chunks: list[bytes] = []
    reader = threading.Thread(target=lambda: chunks.append(process.stdout.read()), daemon=True)
    reader.start()
    deadline, code, note = time.monotonic() + seconds, None, ""
    while True:
        try:
            code = process.wait(timeout=1.0)
            break
        except subprocess.TimeoutExpired:
            pass
        if time.monotonic() > deadline:
            note = f"\n[stopped: exceeded {seconds:.0f}s]"
        elif group_rss(process.pid) > memory:
            note = f"\n[stopped: resident memory above {memory / 2**30:.1f} GiB]"
        else:
            continue
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        code = None if "exceeded" in note else -signal.SIGKILL
        break
    reader.join(timeout=30)
    output = b"".join(chunks) + note.encode()
    return code, output[-OUTPUT_BYTES:].decode("utf-8", errors="replace")


def parse_claims(output: str, nonce: str) -> list[dict[str, Any]] | None:
    """The claim list printed by the check file, or ``None`` if absent."""
    for line in reversed(output.splitlines()):
        if line.startswith(nonce + " "):
            try:
                data = json.loads(line[len(nonce) + 1:])
            except ValueError:
                return None
            return data if isinstance(data, list) else None
    return None


def classify(raw: list[dict[str, Any]]) -> tuple[Claim, ...]:
    """Mark each theorem verified or not, with a reason."""
    claims = []
    for item in raw:
        name = str(item.get("name", ""))
        axioms = tuple(sorted(str(a) for a in item.get("axioms", [])))
        short = name.split(".")[-1]
        extra = sorted(set(axioms) - ALLOWED_AXIOMS)
        if not short.startswith(PREFIXES):
            continue  # helper lemma, not a claim
        if extra:
            verified, reason = False, "depends on " + ", ".join(extra)
        else:
            verified, reason = True, "proved with standard axioms"
        claims.append(Claim(name, str(item.get("module", "")), str(item.get("statement", ""))[:4000], axioms,
                            verified, reason))
    return tuple(sorted(claims, key=lambda c: c.name))


def check_formal(app: Path, template: Path, elan_home: Path, scratch: Path, user: str | None,
                 build_seconds: float, memory_bytes: int, sandbox_users: Sequence[str] = ()) -> FormalResult:
    """Build the submission's claims against the trusted template and classify them.

    Args:
        app: Submitted workspace.
        template: Trusted Lean project.
        elan_home: Lean toolchain.
        scratch: Directory for the build.
        user: Dedicated build user, or ``None`` to build as the current user.
        build_seconds: Time limit of ``lake build``.
        memory_bytes: Resident-memory limit of the build, summed over its processes.
        sandbox_users: Learner sandbox users whose processes are stopped first.

    Candidate problems (absent project, forbidden constructs, failed build,
    time-out) are results, not errors.
    """
    sources = claim_sources(app)
    if not sources:
        return FormalResult("absent", "no Claims.lean in /app/formal")
    problems = scan(sources)
    if problems:
        return FormalResult("rejected", "; ".join(problems)[:2000], sources=tuple(sources))
    stop_processes(sandbox_users)
    build = scratch / ("formal-" + secrets.token_hex(12))
    stage(template, sources, build)
    nonce = "CLAIMS_" + secrets.token_hex(16)
    (build / "Check.lean").write_text(CHECK_TEMPLATE.replace("NONCE", nonce), encoding="utf-8")
    if user is not None:
        prepare_build_user(build, user)
    try:
        code, log = _run(["lake", "build", "Claims"], build, user, elan_home, build_seconds, memory_bytes)
        if code != 0:
            what = "timed out" if code is None else f"failed with exit code {code}"
            return FormalResult("build_failed", f"lake build {what}", sources=tuple(sources), log_tail=log[-4000:])
        code, out = _run(["lake", "env", "lean", "Check.lean"], build, user, elan_home, 600, memory_bytes)
        raw = parse_claims(out, nonce) if code == 0 else None
        if raw is None:
            return FormalResult("build_failed", "could not list the claims", sources=tuple(sources),
                                log_tail=out[-4000:])
    finally:
        shutil.rmtree(build, ignore_errors=True)
    claims = classify(raw)
    verified = sum(c.verified for c in claims)
    return FormalResult("checked", f"{verified}/{len(claims)} claims verified", claims, tuple(sources))
