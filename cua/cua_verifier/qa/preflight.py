"""Gate 1 deterministic preflight checks ($0 LLM cost)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cua_verifier.qa.desktop import (
    DEFAULT_PYTHON_IMAGE,
    resolve_python_image,
    run_isolated_pytest,
)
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
_CACHE_ENTRIES = frozenset({".ruff_cache", ".pytest_cache", ".mypy_cache", ".DS_Store"})
_PROVENANCE_TOP_ENTRIES = frozenset(
    {"README.md", "scripts", "checks", "experiment", "review", ".gitignore"}
)
_AUTHOR_TEST_RE = re.compile(r"^test_(?:.*_qa|verifier_.*)\.py$")
_ADVISORY_CHECKS = frozenset({"packaging"})


def validate_task_dir(task: Path) -> str | None:
    """Validate that task exists, is a directory, and contains core task markers."""
    resolved = task.resolve()
    if not resolved.exists():
        return f"Task path does not exist: {task}"
    if not resolved.is_dir():
        return f"Task path is not a directory: {task}"
    steps_dir = resolved / "steps"
    if steps_dir.is_dir():
        step_dirs = [
            p
            for p in sorted(steps_dir.iterdir(), key=lambda p: p.name)
            if p.is_dir() and not p.name.startswith(".")
        ]
        has_step_tasks = any(
            (p / "instruction.md").is_file()
            or (p / "tests").is_dir()
            or (p / "task.toml").is_file()
            or has_cua_rubric(p)
            for p in step_dirs
        )
        if has_step_tasks or (
            not (resolved / "instruction.md").is_file()
            and not (resolved / "tests").is_dir()
            and not has_cua_rubric(resolved)
        ):
            step_names = [p.name for p in step_dirs]
            if step_names:
                preview = ", ".join(step_names[:6])
                more = f" (+{len(step_names) - 6} more)" if len(step_names) > 6 else ""
                hint = f" (available steps: {preview}{more})"
            else:
                hint = ""
            return (
                f"Path is a multi-step task root containing steps/{hint}; "
                f"pass a specific step directory (e.g. {task}/steps/<step>)."
            )
    has_marker = (
        (resolved / "instruction.md").is_file()
        or (resolved / "task.toml").is_file()
        or has_cua_rubric(resolved)
    )
    if not has_marker:
        return (
            "Directory does not look like a task "
            f"(missing instruction.md, task.toml, and tests/cua/): {task}"
        )
    return None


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

    parsed_digests: list[tuple[str, str]] = []
    for sha_path in sha_files:
        rel_sha = sha_path.relative_to(task).as_posix()
        lines = [
            line.strip()
            for line in sha_path.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if not lines:
            return PreflightCheck(
                name="reference_key",
                status="FAIL",
                detail=f"{rel_sha} is empty",
            )
        for line in lines:
            digest = line.split()[0].lower()
            if not _SHA256_RE.fullmatch(digest):
                return PreflightCheck(
                    name="reference_key",
                    status="FAIL",
                    detail=f"{rel_sha} does not contain a valid 64-hex SHA-256 digest",
                )
            parsed_digests.append((rel_sha, digest))

    unique_digests = sorted({d for _, d in parsed_digests})
    if len(unique_digests) > 1 and len(key_files) == 1:
        sources = ", ".join(sorted({s for s, _ in parsed_digests}))
        return PreflightCheck(
            name="reference_key",
            status="FAIL",
            detail=f"Conflicting reference digests in {sources}",
        )

    expected_set = set(unique_digests)
    rel_shas = ", ".join(sorted({s for s, _ in parsed_digests}))
    mismatches: list[str] = []
    matched: list[str] = []
    seen_digests: set[str] = set()
    for key_path in key_files:
        rel_key = key_path.relative_to(task).as_posix()
        actual = hashlib.sha256(key_path.read_bytes()).hexdigest()
        if actual in expected_set:
            matched.append(rel_key)
            seen_digests.add(actual)
        else:
            expected_preview = ", ".join(f"{d[:12]}…" for d in unique_digests[:3])
            mismatches.append(f"{rel_key} ({actual[:12]}… != {expected_preview})")
    unmatched = [d for d in unique_digests if d not in seen_digests]
    if unmatched:
        mismatches.append(
            "unmatched digest(s) in "
            f"{rel_shas}: {', '.join(f'{d[:12]}…' for d in unmatched[:3])}"
        )
    if mismatches:
        return PreflightCheck(
            name="reference_key",
            status="FAIL",
            detail=f"SHA-256 mismatch against {rel_shas}: {'; '.join(mismatches)}",
        )
    preview = ", ".join(f"{d[:12]}…" for d in unique_digests[:3])
    return PreflightCheck(
        name="reference_key",
        status="PASS",
        detail=f"{', '.join(matched)} matches {rel_shas} ({preview})",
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
            norm = src.lstrip("/").removeprefix("./")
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


UnitTestRunner = Callable[
    [Path, list[Path], str, int], subprocess.CompletedProcess[str]
]


def check_unit_tests(
    task: Path,
    *,
    timeout_s: int = 120,
    image: str | None = None,
    runner: UnitTestRunner | None = None,
) -> PreflightCheck:
    """Run bundled pytest unit tests inside an isolated --network=none Docker container."""
    resolved_task = task.resolve()
    test_files = _discover_unit_test_files(resolved_task)
    if not test_files:
        return PreflightCheck(
            name="unit_tests",
            status="SKIPPED",
            detail="No bundled unit tests (tests/test_*.py or checks/test_*.py)",
        )

    try:
        if runner is not None:
            proc = runner(
                resolved_task,
                test_files,
                image or DEFAULT_PYTHON_IMAGE,
                timeout_s,
            )
        else:
            resolved_image = resolve_python_image(image)
            if resolved_image is None:
                return PreflightCheck(
                    name="unit_tests",
                    status="SKIPPED",
                    detail=(
                        "Isolated Docker Python runtime unavailable "
                        "(pull python:3.13-slim or set CUA_QA_PYTHON_IMAGE); "
                        "refusing to run untrusted unit tests on host"
                    ),
                )
            proc = run_isolated_pytest(
                resolved_task,
                test_files,
                image=resolved_image,
                timeout_s=timeout_s,
            )
    except subprocess.TimeoutExpired:
        return PreflightCheck(
            name="unit_tests",
            status="FAIL",
            detail=f"pytest timed out after {timeout_s}s",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return PreflightCheck(
            name="unit_tests",
            status="SKIPPED",
            detail=f"Isolated Docker pytest unavailable: {exc}",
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
    if runner is None and proc.returncode == 125 and "docker:" in proc.stderr.lower():
        return PreflightCheck(
            name="unit_tests",
            status="SKIPPED",
            detail=f"Isolated Docker container could not start: {tail[:240]}",
        )

    missing_mods = sorted(set(_MISSING_MOD_RE.findall(combined)))
    non_local_missing = [
        m for m in missing_mods if not _is_local_module(resolved_task, m)
    ]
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
            detail=f"Optional container dependency missing: {', '.join(non_local_missing)}",
        )

    snippet = " | ".join(summary_lines[-3:]) if summary_lines else tail
    return PreflightCheck(
        name="unit_tests",
        status="FAIL",
        detail=snippet[:360],
    )


def _only_contains_ignored(path: Path, ignored: tuple[Path, ...]) -> bool:
    """True when `path` is itself ignored or contains nothing outside `ignored`."""
    resolved = path.resolve()
    if any(resolved == ig or resolved.is_relative_to(ig) for ig in ignored):
        return True
    if not path.is_dir() or path.is_symlink():
        return False
    relevant = tuple(ig for ig in ignored if ig.is_relative_to(resolved))
    if not relevant:
        return False
    for child in path.iterdir():
        if not _only_contains_ignored(child, relevant):
            return False
    return True


def check_packaging_hygiene(
    task: Path, *, ignore_paths: tuple[Path, ...] = ()
) -> PreflightCheck:
    """Warn about local caches or authoring provenance files that should be stripped before upload."""
    resolved = task.resolve()
    ignored = tuple(p.resolve() for p in ignore_paths)
    flagged: list[str] = []
    top_flagged_dirs: set[Path] = set()
    for entry in sorted(resolved.iterdir(), key=lambda p: p.name):
        name = entry.name
        if name in _CACHE_ENTRIES or name in _PROVENANCE_TOP_ENTRIES:
            if ignored and _only_contains_ignored(entry, ignored):
                continue
            flagged.append(f"{name}/" if entry.is_dir() else name)
            if entry.is_dir() and not entry.is_symlink():
                top_flagged_dirs.add(entry.resolve())
    tests_dir = resolved / "tests"
    if tests_dir.is_dir() and not tests_dir.is_symlink():
        for child in sorted(tests_dir.iterdir(), key=lambda p: p.name):
            if (
                not child.is_symlink()
                and child.is_file()
                and _AUTHOR_TEST_RE.match(child.name)
            ):
                flagged.append(f"tests/{child.name}")
    nested_caches: dict[str, int] = {}
    nested_cache_names = _CACHE_ENTRIES | {"__pycache__"}
    for root_str, dirnames, filenames in os.walk(resolved, followlinks=False):
        root_path = Path(root_str)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            child = root_path / dname
            if child.is_symlink():
                continue
            child_resolved = child.resolve()
            if child_resolved in top_flagged_dirs:
                continue
            if ignored and any(
                child_resolved == ig or child_resolved.is_relative_to(ig)
                for ig in ignored
            ):
                continue
            if dname in nested_cache_names:
                key = f"{dname}/"
                nested_caches[key] = nested_caches.get(key, 0) + 1
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs
        if root_path != resolved:
            for fname in sorted(filenames):
                if fname in _CACHE_ENTRIES:
                    child = root_path / fname
                    if child.is_symlink():
                        continue
                    child_resolved = child.resolve()
                    if ignored and any(
                        child_resolved == ig or child_resolved.is_relative_to(ig)
                        for ig in ignored
                    ):
                        continue
                    nested_caches[fname] = nested_caches.get(fname, 0) + 1
    for cache_name in sorted(nested_caches):
        if cache_name in flagged:
            continue
        count = nested_caches[cache_name]
        flagged.append(f"{cache_name} ({count})" if count > 1 else cache_name)
    if not flagged:
        has_bundle = (
            (resolved / "task.toml").is_file()
            or (resolved / "tests").is_dir()
            or (resolved / "environment").is_dir()
            or (resolved / "solution").is_dir()
        )
        if not has_bundle:
            return PreflightCheck(
                name="packaging",
                status="SKIPPED",
                detail="No Harbor task bundle structure yet",
            )
        return PreflightCheck(
            name="packaging",
            status="PASS",
            detail="Clean Harbor task layout (no caches or authoring provenance)",
        )
    preview = ", ".join(flagged[:8])
    extra = f" (+{len(flagged) - 8} more)" if len(flagged) > 8 else ""
    return PreflightCheck(
        name="packaging",
        status="WARN",
        detail=f"Strip before upload: {preview}{extra}",
    )


def run_preflight(
    task: Path,
    *,
    params: dict[str, Any] | None = None,
    rubric: Rubric | None = None,
    lint_error: str | None = None,
    unit_test_timeout_s: int = 120,
    image: str | None = None,
    unit_test_runner: UnitTestRunner | None = None,
    ignore_paths: tuple[Path, ...] = (),
) -> tuple[PreflightResult, Rubric | None, str | None]:
    """Run all deterministic Gate 1 preflight checks ($0 LLM cost)."""
    resolved_task = task.resolve()
    path_error = validate_task_dir(resolved_task)
    if path_error is not None:
        return (
            PreflightResult(
                status="FAIL",
                checks=[
                    PreflightCheck(
                        name="task_path",
                        status="FAIL",
                        detail=path_error,
                    )
                ],
            ),
            None,
            None,
        )

    lint_check, resolved_rubric, resolved_lint_error = check_cua_lint(
        resolved_task, params=params, rubric=rubric, lint_error=lint_error
    )
    checks = [
        lint_check,
        check_reference_key(resolved_task),
        check_dockerfile_sanity(resolved_task),
        check_packaging_hygiene(resolved_task, ignore_paths=ignore_paths),
        check_unit_tests(
            resolved_task,
            timeout_s=unit_test_timeout_s,
            image=image,
            runner=unit_test_runner,
        ),
    ]
    substantive = [c for c in checks if c.name not in _ADVISORY_CHECKS]
    if any(c.status == "FAIL" for c in checks):
        status = "FAIL"
    elif not substantive or all(c.status == "SKIPPED" for c in substantive):
        status = "SKIPPED"
    else:
        status = "PASS"
    return (
        PreflightResult(status=status, checks=checks),
        resolved_rubric,
        resolved_lint_error,
    )
