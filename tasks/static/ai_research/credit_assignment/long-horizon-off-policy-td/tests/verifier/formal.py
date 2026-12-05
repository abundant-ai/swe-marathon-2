"""Check the formal claims in ``/app/formal`` with a trusted Lean project.

The trusted template (``/opt/formal`` in the verifier image) holds the pinned
toolchain files, ``Spec.lean``, the lake manifest, and prebuilt Mathlib. Only
``Claims.lean`` and ``Claims/**/*.lean`` are taken from the submission. They
are scanned for forbidden constructs, built as the sandbox user with time and
memory limits, and then a generated Lean file lists every theorem in a
``Claims`` module with the axioms it depends on. A claim is verified when its
name has a known prefix and its axioms are within the standard three.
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
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PREFIXES = ("tabular_", "linear_", "credit_", "control_")
ALLOWED_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
TEMPLATE_FILES = ("lakefile.toml", "lean-toolchain", "lake-manifest.json", "Spec.lean")
FORBIDDEN = re.compile(
    r"^\s*(private\s+|protected\s+|noncomputable\s+)*axiom\b|\bunsafe\b|implemented_by|\bextern\b|"
    r"set_option\s+debug|#eval|\brun_cmd\b|\brun_elab\b|\brun_meta\b|^\s*(scoped\s+|local\s+)?(elab|macro|syntax|"
    r"macro_rules|elab_rules|notation|infix|infixl|infixr|prefix|postfix)\b|\binitialize\b|"
    r"\bbuiltin_initialize\b|app_unexpander|\bdelab\b|\bdelaborator\b", re.MULTILINE)
IMPORT = re.compile(r"^\s*import\s+(\S+)", re.MULTILINE)
SOURCE_CHARS = 400_000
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


def scan(sources: list[tuple[str, str]]) -> list[str]:
    """Forbidden constructs and imports in the submission's Lean files."""
    problems = []
    total = sum(len(text) for _, text in sources)
    if total > SOURCE_CHARS:
        problems.append(f"Claims sources are {total} characters; the limit is {SOURCE_CHARS}")
    for path, text in sources:
        stripped = re.sub(r"/-.*?-/", " ", text, flags=re.DOTALL)
        stripped = re.sub(r"--[^\n]*", " ", stripped)
        for match in FORBIDDEN.finditer(stripped):
            problems.append(f"{path}: forbidden construct {match.group(0).strip()!r}")
        for module in IMPORT.findall(stripped):
            if not (module in ("Spec", "Mathlib", "Claims") or module.startswith(("Mathlib.", "Claims."))):
                problems.append(f"{path}: import {module} is not allowed")
    return problems


def stage(template: Path, sources: list[tuple[str, str]], dest: Path) -> None:
    """Build directory: trusted template files, the submission's Claims files, shared packages."""
    dest.mkdir(parents=True)
    for name in TEMPLATE_FILES:
        shutil.copy2(template / name, dest / name)
    for relative, text in sources:
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    # Lake's ``Claims.+`` glob lists the ``Claims/`` directory and fails when it is missing.
    (dest / "Claims").mkdir(exist_ok=True)
    (dest / ".lake").mkdir()
    (dest / ".lake" / "packages").symlink_to(template / ".lake" / "packages")


def _run(cmd: list[str], cwd: Path, user: str | None, elan_home: Path, seconds: float,
         memory: int) -> tuple[int | None, str]:
    """Run a command as ``user`` with limits; return (exit code or None on time-out, output tail)."""
    env = {"PATH": f"{elan_home}/bin:/usr/bin:/bin", "ELAN_HOME": str(elan_home), "HOME": str(cwd),
           "LAKE_NO_CACHE": "1", "MATHLIB_NO_CACHE_ON_UPDATE": "1"}
    identity: dict[str, Any] = {}
    if user is not None:
        entry = pwd.getpwnam(user)
        identity = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
    prefix = ["prlimit", f"--as={memory}", "--core=0", "--"] if shutil.which("prlimit") else []
    process = subprocess.Popen(prefix + cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, process_group=0, **identity)
    try:
        output, _ = process.communicate(timeout=seconds)
        code: int | None = process.returncode
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        output, _ = process.communicate()
        code = None
    return code, output.decode("utf-8", errors="replace")[-20_000:]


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
                 build_seconds: float, memory_bytes: int) -> FormalResult:
    """Build the submission's claims against the trusted template and classify them.

    Candidate problems (absent project, forbidden constructs, failed build,
    time-out) are results, not errors.
    """
    sources = claim_sources(app)
    if not sources:
        return FormalResult("absent", "no Claims.lean in /app/formal")
    problems = scan(sources)
    if problems:
        return FormalResult("rejected", "; ".join(problems)[:2000], sources=tuple(sources))
    build = scratch / ("formal-" + secrets.token_hex(12))
    stage(template, sources, build)
    nonce = "CLAIMS_" + secrets.token_hex(16)
    (build / "Check.lean").write_text(CHECK_TEMPLATE.replace("NONCE", nonce), encoding="utf-8")
    if user is not None:
        for path in [build, *build.rglob("*")]:
            if not path.is_symlink():
                shutil.chown(path, user=user)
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
