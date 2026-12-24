"""Gate 1 deterministic preflight checks and git diff helpers ($0 LLM cost)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from cua_verifier.qa.desktop import iter_task_files
from cua_verifier.qa.models import PreflightCheck, PreflightResult
from cua_verifier.schema import Rubric, lint_task

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HEREDOC_RE = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
_MISSING_MOD_RE = re.compile(
    r"ModuleNotFoundError:\s+No module named ['\"]([^'\"]+)['\"]"
)
_CODE_SUFFIXES = frozenset(
    {".py", ".sh", ".js", ".ts", ".go", ".rs", ".c", ".cc", ".cpp"}
)


def has_cua_rubric(task: Path) -> bool:
    """Return True when the task declares a CUA rubric under tests/cua/."""
    gui = task / "tests/cua"
    if not gui.is_dir() or gui.is_symlink():
        return False
    return (
        (gui / "sessions").is_dir()
        or (gui / "context.md").is_file()
        or any(gui.glob("*.toml"))
    )


def verifier_code_files(task: Path) -> list[Path]:
    """Return deterministic verifier/comparator source files under tests/."""
    tests_dir = task / "tests"
    if not tests_dir.is_dir() or tests_dir.is_symlink():
        return []
    found: list[Path] = []
    for path in sorted(tests_dir.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(tests_dir).parts
        if "__pycache__" in rel:
            continue
        if path.suffix == ".py":
            found.append(path)
            continue
        if rel == ("test.sh",):
            found.append(path)
            continue
        if (
            len(rel) >= 2 and rel[0] == "verifier" and path.suffix in _CODE_SUFFIXES
        ) or (
            len(rel) >= 3
            and rel[:2] == ("cua", "bin")
            and path.suffix in _CODE_SUFFIXES
        ):
            found.append(path)
    return found


def task_file_hashes(task: Path) -> dict[str, str]:
    """Compute per-file short SHA-256 hashes for runtime task files."""
    out: dict[str, str] = {}
    for path in iter_task_files(task):
        rel = path.relative_to(task).as_posix()
        with path.open("rb") as stream:
            out[rel] = hashlib.file_digest(stream, "sha256").hexdigest()[:16]
    return out


def check_cua_lint(
    task: Path,
    *,
    params: dict[str, Any] | None = None,
    rubric: Rubric | None = None,
    lint_error: str | None = None,
) -> tuple[PreflightCheck, Rubric | None, str | None]:
    """Validate CUA rubric TOMLs if present, or skip cleanly for CLI-only tasks."""
    if rubric is not None:
        return (
            PreflightCheck(
                name="cua_lint",
                status="PASS",
                detail=f"{len(rubric.sessions)} session(s), {len(rubric.criteria)} criteria",
            ),
            rubric,
            None,
        )
    if lint_error is not None:
        return (
            PreflightCheck(name="cua_lint", status="FAIL", detail=lint_error),
            None,
            lint_error,
        )
    if not has_cua_rubric(task):
        return (
            PreflightCheck(
                name="cua_lint",
                status="SKIPPED",
                detail="No CUA rubric (CLI-only task)",
            ),
            None,
            None,
        )
    try:
        loaded = lint_task(task, params=params or None)
    except (OSError, TypeError, ValueError) as exc:
        err = str(exc)
        return (
            PreflightCheck(name="cua_lint", status="FAIL", detail=err),
            None,
            err,
        )
    return (
        PreflightCheck(
            name="cua_lint",
            status="PASS",
            detail=f"{len(loaded.sessions)} session(s), {len(loaded.criteria)} criteria",
        ),
        loaded,
        None,
    )


def _find_reference_sha_files(task: Path) -> list[Path]:
    tests_dir = task / "tests"
    if not tests_dir.is_dir() or tests_dir.is_symlink():
        return []
    preferred = tests_dir / "verifier" / "reference.sha256"
    found: list[Path] = []
    if preferred.is_file() and not preferred.is_symlink():
        found.append(preferred)
    for path in sorted(tests_dir.rglob("reference.sha256")):
        if (
            path not in found
            and path.is_file()
            and not path.is_symlink()
            and "__pycache__" not in path.parts
        ):
            found.append(path)
    return found


def _find_solution_key_files(task: Path) -> list[Path]:
    sol_dir = task / "solution"
    if not sol_dir.is_dir() or sol_dir.is_symlink():
        return []
    found: list[Path] = []
    for path in sorted(sol_dir.rglob("*")):
        if path.is_symlink() or not path.is_file() or "__pycache__" in path.parts:
            continue
        name = path.name.lower()
        if name == ".reference-key" or ("reference" in name and "key" in name):
            found.append(path)
    return found


def check_reference_key(task: Path) -> PreflightCheck:
    """Verify tests/**/reference.sha256 matches solution/*reference*key* when present."""
    sha_files = _find_reference_sha_files(task)
    key_files = _find_solution_key_files(task)
    if not sha_files and not key_files:
        return PreflightCheck(
            name="reference_key",
            status="SKIPPED",
            detail="No reference.sha256 or solution reference key present",
        )
    if sha_files and not key_files:
        rel_sha = sha_files[0].relative_to(task).as_posix()
        return PreflightCheck(
            name="reference_key",
            status="FAIL",
            detail=f"Found {rel_sha} but no matching reference key under solution/",
        )
    if key_files and not sha_files:
        rel_key = key_files[0].relative_to(task).as_posix()
        return PreflightCheck(
            name="reference_key",
            status="FAIL",
            detail=f"Found {rel_key} but no reference.sha256 under tests/",
        )

    sha_path = sha_files[0]
    rel_sha = sha_path.relative_to(task).as_posix()
    lines = [
        line.strip()
        for line in sha_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not lines:
        return PreflightCheck(
            name="reference_key",
            status="FAIL",
            detail=f"{rel_sha} is empty",
        )
    expected = lines[0].split()[0].lower()
    if not _SHA256_RE.fullmatch(expected):
        return PreflightCheck(
            name="reference_key",
            status="FAIL",
            detail=f"{rel_sha} does not contain a valid 64-hex SHA-256 digest",
        )

    mismatches: list[str] = []
    matched: list[str] = []
    for key_path in key_files:
        rel_key = key_path.relative_to(task).as_posix()
        actual = hashlib.sha256(key_path.read_bytes()).hexdigest()
        if actual == expected:
            matched.append(rel_key)
        else:
            mismatches.append(f"{rel_key} ({actual[:12]}… != {expected[:12]}…)")
    if mismatches:
        return PreflightCheck(
            name="reference_key",
            status="FAIL",
            detail=f"SHA-256 mismatch against {rel_sha}: {'; '.join(mismatches)}",
        )
    return PreflightCheck(
        name="reference_key",
        status="PASS",
        detail=f"{', '.join(matched)} matches {rel_sha} ({expected[:12]}…)",
    )


def _iter_dockerfile_instructions(text: str) -> list[tuple[int, str]]:
    """Return logical (start_line, instruction) tuples with continuations and heredocs handled."""
    lines = text.splitlines()
    instructions: list[tuple[int, str]] = []
    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue
        start_line = idx + 1
        parts = [stripped]
        while parts[-1].endswith("\\") and idx + 1 < len(lines):
            parts[-1] = parts[-1][:-1].rstrip()
            idx += 1
            nxt = lines[idx].strip()
            if nxt.startswith("#"):
                continue
            parts.append(nxt)
        joined = " ".join(p for p in parts if p)
        instructions.append((start_line, joined))
        idx += 1
        # Skip heredoc bodies referenced by the instruction (e.g. COPY <<EOF /dst).
        for marker in _HEREDOC_RE.findall(joined):
            while idx < len(lines) and lines[idx].strip() != marker:
                idx += 1
            if idx < len(lines):
                idx += 1
    return instructions


def _parse_copy_sources(rest: str) -> list[str] | None:
    """Parse COPY/ADD arguments and return local build-context sources, or None to skip."""
    if "<<" in rest:
        return None
    tokens: list[str] = []
    cur = rest.lstrip()
    # Consume leading --flag=value or --flag options before JSON array or shell tokens.
    while cur.startswith("--"):
        match = re.match(r"(--\S+)(?:\s+(.*))?$", cur)
        if not match:
            break
        flag = match.group(1)
        cur = (match.group(2) or "").lstrip()
        if flag.startswith("--from="):
            return None
        if flag == "--from":
            return None
    if not cur:
        return []
    if cur.startswith("["):
        try:
            arr = json.loads(cur)
        except json.JSONDecodeError:
            return []
        if isinstance(arr, list) and all(isinstance(x, str) for x in arr):
            tokens = arr
    else:
        try:
            tokens = shlex.split(cur)
        except ValueError:
            tokens = cur.split()
    if len(tokens) < 2:
        return []
    return tokens[:-1]


def _validate_dockerfile(
    dockerfile: Path, context_dir: Path, task: Path
) -> tuple[list[str], int]:
    """Validate one Dockerfile against its build context; return (errors, copy_count)."""
    rel_df = dockerfile.relative_to(task).as_posix()
    rel_ctx = context_dir.relative_to(task).as_posix()
    try:
        text = dockerfile.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{rel_df}: unreadable ({exc})"], 0
    instructions = _iter_dockerfile_instructions(text)
    if not any(inst.upper().startswith("FROM ") for _, inst in instructions):
        return [f"{rel_df}: missing FROM instruction"], 0

    errors: list[str] = []
    copies = 0
    for line_no, inst in instructions:
        parts = inst.split(None, 1)
        if len(parts) < 2 or parts[0].upper() not in ("COPY", "ADD"):
            continue
        sources = _parse_copy_sources(parts[1])
        if sources is None:
            continue
        for src in sources:
            if not src or "$" in src or src.startswith(("http://", "https://")):
                continue
            copies += 1
            norm = src.lstrip("/")
            if norm.startswith("./"):
                norm = norm[2:]
            if not norm or norm == ".":
                continue
            if any(ch in norm for ch in "*?["):
                exists = any(context_dir.glob(norm))
            else:
                exists = (context_dir / norm).exists()
            if not exists:
                errors.append(
                    f"{rel_df}:{line_no}: missing COPY source '{src}' in {rel_ctx}/"
                )
    return errors, copies


def check_dockerfile_sanity(task: Path) -> PreflightCheck:
    """Validate environment/Dockerfile and tests/Dockerfile COPY sources."""
    targets = [
        (task / "environment/Dockerfile", task / "environment"),
        (task / "tests/Dockerfile", task / "tests"),
    ]
    present = [(df, ctx) for df, ctx in targets if df.is_file() and not df.is_symlink()]
    if not present:
        if (task / "environment").is_dir():
            return PreflightCheck(
                name="dockerfile_sanity",
                status="WARN",
                detail="environment/ exists without environment/Dockerfile",
            )
        return PreflightCheck(
            name="dockerfile_sanity",
            status="SKIPPED",
            detail="No environment/Dockerfile or tests/Dockerfile present",
        )

    errors: list[str] = []
    warnings: list[str] = []
    checked: list[str] = []
    total_copies = 0
    for df, ctx in present:
        checked.append(df.relative_to(task).as_posix())
        df_errors, copies = _validate_dockerfile(df, ctx, task)
        errors.extend(df_errors)
        total_copies += copies
    if not (task / "environment/Dockerfile").is_file():
        warnings.append("environment/Dockerfile missing")

    if errors:
        shown = "; ".join(errors[:5])
        more = f" (+{len(errors) - 5} more)" if len(errors) > 5 else ""
        return PreflightCheck(
            name="dockerfile_sanity", status="FAIL", detail=f"{shown}{more}"
        )
    if warnings:
        return PreflightCheck(
            name="dockerfile_sanity",
            status="WARN",
            detail=f"Validated {', '.join(checked)}; {'; '.join(warnings)}",
        )
    return PreflightCheck(
        name="dockerfile_sanity",
        status="PASS",
        detail=f"Validated {', '.join(checked)} ({total_copies} local COPY source(s))",
    )


def _discover_unit_test_files(task: Path) -> list[Path]:
    files: list[Path] = []
    for folder in ("tests", "checks"):
        root = task / folder
        if not root.is_dir() or root.is_symlink():
            continue
        for path in sorted(root.glob("test_*.py")):
            if path.is_file() and not path.is_symlink():
                files.append(path)
    return files


def _is_local_module(task: Path, mod_name: str) -> bool:
    top = mod_name.split(".", 1)[0]
    for root in (task / "tests", task / "checks"):
        if (root / f"{top}.py").is_file() or (root / top).is_dir():
            return True
    return False


def check_unit_tests(task: Path, *, timeout_s: int = 120) -> PreflightCheck:
    """Run bundled pytest unit tests under tests/test_*.py and checks/test_*.py."""
    test_files = _discover_unit_test_files(task)
    if not test_files:
        return PreflightCheck(
            name="unit_tests",
            status="SKIPPED",
            detail="No bundled unit tests (tests/test_*.py or checks/test_*.py)",
        )

    env = dict(os.environ)
    py_paths = [str(p) for p in (task / "tests", task) if p.is_dir()]
    if env.get("PYTHONPATH"):
        py_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    try:
        with TemporaryDirectory(prefix="cua-qa-pytest-") as cache_dir:
            cmd = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--tb=short",
                "-o",
                f"cache_dir={cache_dir}",
                *[str(p) for p in test_files],
            ]
            proc = subprocess.run(
                cmd,
                cwd=task,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
    except subprocess.TimeoutExpired:
        return PreflightCheck(
            name="unit_tests",
            status="FAIL",
            detail=f"pytest timed out after {timeout_s}s",
        )
    except OSError as exc:
        return PreflightCheck(
            name="unit_tests",
            status="FAIL",
            detail=f"Could not run pytest: {exc}",
        )

    combined = "\n".join(
        part for part in (proc.stdout.strip(), proc.stderr.strip()) if part
    )
    summary_lines = [line.strip() for line in combined.splitlines() if line.strip()]
    tail = summary_lines[-1] if summary_lines else f"exit code {proc.returncode}"

    if proc.returncode == 0:
        return PreflightCheck(name="unit_tests", status="PASS", detail=tail)
    if proc.returncode == 5:
        return PreflightCheck(
            name="unit_tests", status="SKIPPED", detail="No pytest tests collected"
        )

    missing_mods = sorted(set(_MISSING_MOD_RE.findall(combined)))
    non_local_missing = [m for m in missing_mods if not _is_local_module(task, m)]
    has_other_failure = bool(
        re.search(
            r"\b(AssertionError|SyntaxError|AttributeError|NameError|ValueError|TypeError|KeyError|RuntimeError)\b"
            r"|ImportError:\s+cannot import name",
            combined,
        )
    )
    if non_local_missing and not has_other_failure:
        return PreflightCheck(
            name="unit_tests",
            status="SKIPPED",
            detail=f"Optional host dependency missing: {', '.join(non_local_missing)}",
        )

    snippet = " | ".join(summary_lines[-3:]) if summary_lines else tail
    return PreflightCheck(
        name="unit_tests",
        status="FAIL",
        detail=snippet[:360],
    )


def run_preflight(
    task: Path,
    *,
    params: dict[str, Any] | None = None,
    rubric: Rubric | None = None,
    lint_error: str | None = None,
    unit_test_timeout_s: int = 120,
) -> tuple[PreflightResult, Rubric | None, str | None]:
    """Run all deterministic Gate 1 preflight checks ($0 LLM cost)."""
    lint_check, resolved_rubric, resolved_lint_error = check_cua_lint(
        task, params=params, rubric=rubric, lint_error=lint_error
    )
    checks = [
        lint_check,
        check_reference_key(task),
        check_dockerfile_sanity(task),
        check_unit_tests(task, timeout_s=unit_test_timeout_s),
    ]
    status = "FAIL" if any(c.status == "FAIL" for c in checks) else "PASS"
    return (
        PreflightResult(status=status, checks=checks),
        resolved_rubric,
        resolved_lint_error,
    )


def git_head(task: Path) -> str | None:
    """Return the current git HEAD commit SHA for task, or None outside a git repo."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(task), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = proc.stdout.strip()
    return (
        sha if proc.returncode == 0 and re.fullmatch(r"[0-9a-f]{7,64}", sha) else None
    )


def git_diff_since(
    task: Path, prior_revision: str | None, *, max_diff_chars: int = 12_000
) -> tuple[list[str], str]:
    """Return (changed_files, unified_diff_excerpt) under task since prior_revision.

    Returns ([], "") if prior_revision is None, invalid, or task is not in a git repo.
    """
    if not prior_revision or not re.fullmatch(r"[0-9a-fA-F]{7,64}", prior_revision):
        return [], ""
    try:
        verify = subprocess.run(
            [
                "git",
                "-C",
                str(task),
                "rev-parse",
                "--verify",
                "--quiet",
                f"{prior_revision}^{{commit}}",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if verify.returncode != 0:
            return [], ""

        names_proc = subprocess.run(
            [
                "git",
                "-C",
                str(task),
                "diff",
                "--name-only",
                "--relative",
                prior_revision,
                "--",
                ".",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        untracked_proc = subprocess.run(
            [
                "git",
                "-C",
                str(task),
                "ls-files",
                "--others",
                "--exclude-standard",
                "--",
                ".",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        diff_proc = subprocess.run(
            [
                "git",
                "-C",
                str(task),
                "diff",
                "--unified=3",
                "--relative",
                prior_revision,
                "--",
                ".",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return [], ""

    changed = sorted(
        {
            line.strip()
            for line in (
                names_proc.stdout.splitlines() + untracked_proc.stdout.splitlines()
            )
            if line.strip() and "__pycache__" not in line.split("/")
        }
    )
    excerpt = diff_proc.stdout
    if len(excerpt) > max_diff_chars:
        excerpt = excerpt[:max_diff_chars] + "\n... (diff truncated)"
    return changed, excerpt
