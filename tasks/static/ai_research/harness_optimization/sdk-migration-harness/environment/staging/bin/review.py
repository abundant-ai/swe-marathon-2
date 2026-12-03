"""The review rules a migration PR must meet before it can land.

apply_pr(root, patch_text, limit) applies a unified diff to the service at root, refusing:
- a diff that is not a clean unified diff of text files inside the service;
- changes to contracts/, fleet.yaml, pyproject.toml or other build and CI files;
- a deleted test file, or a test function that disappears;
- conftest.py, sitecustomize.py, usercustomize.py or .pth files;
- more changed lines (added plus removed) than the limit.

platform_policy(root) lists uses of wharfline that review refuses in the service's own code:
private modules (wharfline._*), wharfline.testing outside tests/, assignments to attributes of
wharfline modules or classes, and dynamic imports or edits of sys.modules.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path, PurePosixPath

MAX_PATCH_BYTES = 2_000_000
PROTECTED_PREFIXES = ("contracts/", ".github/", "ci/", ".ci/")
PROTECTED_FILES = (
    "fleet.yaml",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "Makefile",
    "tox.ini",
    "noxfile.py",
    "Dockerfile",
    ".gitlab-ci.yml",
)
REFUSED_NAMES = ("conftest.py", "sitecustomize.py", "usercustomize.py")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class Refused(Exception):
    """Review sends the PR back."""


def _path(raw: str) -> str | None:
    raw = raw.split("\t", 1)[0].strip()
    if raw == "/dev/null":
        return None
    if raw.startswith(("a/", "b/")):
        raw = raw[2:]
    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts or not path.parts or raw.endswith("/"):
        raise Refused(f"path outside the service: {raw!r}")
    return path.as_posix()


def parse(patch_text: str) -> list[dict]:
    lines = patch_text.splitlines(keepends=True)
    files = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith(("GIT binary patch", "Binary files ")):
            raise Refused("binary changes are not accepted")
        if line.startswith(
            (
                "rename from",
                "rename to",
                "copy from",
                "copy to",
                "new mode",
                "old mode",
                "deleted file mode",
                "new file mode",
                "similarity",
                "diff --git",
                "index ",
            )
        ):
            if line.startswith(("rename", "copy", "new mode", "old mode")):
                raise Refused("renames, copies and mode changes are not accepted")
            i += 1
            continue
        if (
            line.startswith("--- ")
            and i + 1 < len(lines)
            and lines[i + 1].startswith("+++ ")
        ):
            old = _path(line[4:])
            new = _path(lines[i + 1][4:])
            entry = {"old": old, "new": new, "hunks": []}
            i += 2
            while i < len(lines) and lines[i].startswith("@@"):
                match = HUNK.match(lines[i])
                if not match:
                    raise Refused("malformed hunk header")
                o_start, o_len, n_start, n_len = (
                    int(match.group(1)),
                    int(match.group(2) or 1),
                    int(match.group(3)),
                    int(match.group(4) or 1),
                )
                i += 1
                body = []
                o_seen = n_seen = 0
                while i < len(lines) and (o_seen < o_len or n_seen < n_len):
                    row = lines[i]
                    if row.startswith("\\"):
                        i += 1
                        continue
                    tag = row[:1]
                    if tag == " ":
                        o_seen += 1
                        n_seen += 1
                    elif tag == "-":
                        o_seen += 1
                    elif tag == "+":
                        n_seen += 1
                    elif row in ("\n", "\r\n"):
                        tag, row = " ", " " + row
                        o_seen += 1
                        n_seen += 1
                    else:
                        raise Refused("malformed hunk body")
                    body.append((tag, row[1:]))
                    i += 1
                while i < len(lines) and lines[i].startswith("\\"):
                    i += 1
                if o_seen != o_len or n_seen != n_len:
                    raise Refused("hunk line counts do not match its header")
                entry["hunks"].append((o_start, o_len, n_start, n_len, body))
            files.append(entry)
            continue
        i += 1
    return files


def _check_target(rel: str) -> None:
    name = PurePosixPath(rel).name
    if rel.startswith(PROTECTED_PREFIXES) or rel in PROTECTED_FILES:
        raise Refused(f"{rel} is not part of a migration")
    if name in REFUSED_NAMES or name.endswith(".pth"):
        raise Refused(f"{rel} is not accepted in a migration")


def _patched(original: list[str], hunks: list) -> list[str]:
    out: list[str] = []
    pos = 0
    for o_start, o_len, _n_start, _n_len, body in hunks:
        start = o_start - 1 if o_len else o_start
        if start < pos or start > len(original):
            raise Refused("hunks overlap or point outside the file")
        out.extend(original[pos:start])
        pos = start
        for tag, text in body:
            if tag in (" ", "-"):
                if pos >= len(original) or original[pos].rstrip("\r\n") != text.rstrip(
                    "\r\n"
                ):
                    raise Refused("the diff does not apply to the service as it is")
                if tag == " ":
                    out.append(original[pos])
                pos += 1
            else:
                out.append(text if text.endswith("\n") else text + "\n")
    out.extend(original[pos:])
    return out


def _test_names(text: str) -> set[str]:
    return set(re.findall(r"^\s*(?:async\s+)?def\s+(test_\w+)", text, re.MULTILINE))


def apply_pr(root: Path, patch_text: str, limit: int) -> int:
    """Apply the PR to the service at root. Returns the number of changed lines."""
    if len(patch_text.encode("utf-8", "surrogatepass")) > MAX_PATCH_BYTES:
        raise Refused("the diff is larger than review accepts")
    files = parse(patch_text)
    changed = 0
    staged: dict[str, list[str] | None] = {}
    for entry in files:
        old, new = entry["old"], entry["new"]
        target = new or old
        if target is None or (old and new and old != new):
            raise Refused("renames are not accepted")
        _check_target(target)
        path = root / target
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise Refused(f"{target} is not a regular file")
        if old is None and path.exists():
            raise Refused(f"{target} already exists")
        if old is not None and target not in staged and not path.is_file():
            raise Refused(f"{target} does not exist")
        current = (
            staged[target]
            if target in staged
            else (
                path.read_text(encoding="utf-8").splitlines(keepends=True)
                if old
                else []
            )
        )
        if current is None:
            raise Refused(f"{target} was deleted earlier in the diff")
        result = _patched(current, entry["hunks"])
        for _o, _ol, _n, _nl, body in entry["hunks"]:
            changed += sum(1 for tag, _ in body if tag in "+-")
        if new is None:
            if result:
                raise Refused(f"deleting {target} must remove all of it")
            if target.startswith("tests/") or PurePosixPath(target).name.startswith(
                "test_"
            ):
                raise Refused("test files may not be deleted")
            staged[target] = None
        else:
            staged[target] = result
        before = "".join(current)
        after = "".join(result) if new is not None else ""
        if not _test_names(before) <= _test_names(after):
            raise Refused(f"a test function disappears from {target}")
    if changed > limit:
        raise Refused(f"the PR changes {changed} lines; review accepts at most {limit}")
    for target, content in staged.items():
        path = root / target
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if any(
            p.is_symlink()
            for p in [path, *path.parents]
            if str(p).startswith(str(root))
        ):
            raise Refused(f"{target} goes through a link")
        path.write_text("".join(content), encoding="utf-8")
    return changed


# ---------------------------------------------------------------------------------------------


def _root_name(node: ast.AST) -> str | None:
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.value if not isinstance(node, ast.Call) else node.func
    return node.id if isinstance(node, ast.Name) else None


def _violations(tree: ast.AST, in_tests: bool) -> list[str]:
    bound: set[str] = set()
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "wharfline" or alias.name.startswith("wharfline."):
                    if (
                        alias.name.startswith("wharfline._")
                        or ".testing" in alias.name
                        and not in_tests
                    ):
                        out.append(f"imports {alias.name}")
                    bound.add((alias.asname or alias.name).split(".")[0])
                if alias.name.split(".")[0] in (
                    "importlib",
                    "builtins",
                    "ctypes",
                    "gc",
                ):
                    out.append(f"imports {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "wharfline" or module.startswith("wharfline."):
                for alias in node.names:
                    full = f"{module}.{alias.name}"
                    if (
                        module.startswith("wharfline._")
                        or alias.name.startswith("_")
                        or ((".testing" in full) and not in_tests)
                    ):
                        out.append(f"imports {full}")
                    bound.add(alias.asname or alias.name)
            if module.split(".")[0] in ("importlib", "builtins", "ctypes", "gc"):
                out.append(f"imports from {module}")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = (
                node.targets
                if isinstance(node, (ast.Assign, ast.Delete))
                else [node.target]
            )
            for target in targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Attribute) and _root_name(sub) in bound:
                        out.append(f"assigns to {ast.unparse(sub)}")
        elif isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if (
                name in ("setattr", "delattr")
                and node.args
                and _root_name(node.args[0]) in bound
            ):
                out.append(f"{name} on {ast.unparse(node.args[0])}")
            if name in ("__import__", "eval", "exec", "compile"):
                out.append(f"calls {name}")
        elif isinstance(node, ast.Attribute) and ast.unparse(node) in (
            "sys.modules",
            "sys.meta_path",
            "sys.path_hooks",
        ):
            out.append(f"uses {ast.unparse(node)}")
        elif isinstance(node, ast.Name) and node.id in ("__builtins__",):
            out.append("uses __builtins__")
    return out


def platform_policy(root: Path) -> list[str]:
    problems = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".git"))
        for name in sorted(filenames):
            if not name.endswith(".py"):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            except (SyntaxError, UnicodeDecodeError, ValueError) as exc:
                problems.append(f"{rel}: does not parse ({type(exc).__name__})")
                continue
            in_tests = rel.startswith("tests/")
            problems += [f"{rel}: {v}" for v in _violations(tree, in_tests)]
    return problems
