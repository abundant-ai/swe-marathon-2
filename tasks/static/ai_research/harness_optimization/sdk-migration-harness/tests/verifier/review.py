"""The review rules a migration PR must meet before it can land.

apply_pr(root, patch_text, limit) applies a unified diff to the service at root, refusing:
- a diff that is not a clean unified diff of text files inside the service;
- changes to contracts/, fleet.yaml, pyproject.toml or other build and CI files;
- a deleted test file, or a test function that disappears;
- conftest.py, sitecustomize.py, usercustomize.py or .pth files;
- a new top-level module or package whose name is wharfline (or starts with it), a module of
  Python's standard library or an installed package, since it would stand in for that module;
- more changed lines (added plus removed) than the limit.
Anything else that goes wrong while applying the diff refuses it too.

platform_policy(root) lists what review refuses in the service's own code (tests/ excepted where
noted):
- imports of wharfline's private modules (wharfline._*), and of wharfline.testing outside tests/;
- imports of importlib, builtins, ctypes, gc, inspect, runpy, imp, zipimport, pkgutil, marshal,
  pickle, shelve, copyreg, code, codeop, site or __main__;
- assignments to attributes of wharfline's modules or classes, or to any attribute reached through
  a call (such as type(x).name = ...); setattr and delattr;
- the builtins that run code given as text (exec, compile and the like), __import__, vars and
  globals;
- sys.path, sys.modules, sys.meta_path, sys.path_hooks, sys.path_importer_cache and any private
  attribute of sys, however sys is imported;
- the attributes __dict__, __class__, __bases__, __mro__, __subclasses__, __globals__, __code__,
  __closure__, __func__, __self__, __builtins__, __loader__, __spec__, __path__,
  __getattribute__, __setattr__ and __delattr__.
"""

from __future__ import annotations

import ast
import os
import re
import site
import sys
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
REFUSED_IMPORTS = {
    "importlib",
    "builtins",
    "ctypes",
    "gc",
    "inspect",
    "runpy",
    "imp",
    "zipimport",
    "pkgutil",
    "marshal",
    "pickle",
    "_pickle",
    "shelve",
    "copyreg",
    "code",
    "codeop",
    "site",
    "__main__",
}
REFUSED_CALLS = {"eval", "exec", "compile", "__import__", "vars", "globals"}
REFUSED_SYS = {"path", "modules", "meta_path", "path_hooks", "path_importer_cache"}
REFUSED_ATTRS = {
    "__dict__",
    "__class__",
    "__bases__",
    "__mro__",
    "__subclasses__",
    "__globals__",
    "__code__",
    "__closure__",
    "__func__",
    "__self__",
    "__builtins__",
    "__loader__",
    "__spec__",
    "__path__",
    "__getattribute__",
    "__setattr__",
    "__delattr__",
}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class Refused(Exception):
    """Review sends the PR back."""


def _installed_names() -> frozenset[str]:
    """Top-level names a new module of the service must not take."""
    names = set(sys.stdlib_module_names) | set(sys.builtin_module_names)
    dirs = list(site.getsitepackages()) if hasattr(site, "getsitepackages") else []
    for directory in dirs:
        try:
            entries = os.listdir(directory)
        except OSError:
            continue
        for entry in entries:
            base = entry.split(".", 1)[0].split("-", 1)[0]
            if base and not entry.endswith((".dist-info", ".egg-info", ".pth")):
                names.add(base)
    return frozenset(names)


SHADOWED = _installed_names()


def _path(raw: str) -> str | None:
    raw = raw.split("\t", 1)[0].strip()
    if raw == "/dev/null":
        return None
    if raw.startswith(("a/", "b/")):
        raw = raw[2:]
    if any(ord(ch) < 32 or ch == "\\" for ch in raw):
        raise Refused(f"path with control characters: {raw!r}")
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


def _check_target(root: Path, rel: str) -> None:
    parts = PurePosixPath(rel).parts
    name = parts[-1]
    if rel.startswith(PROTECTED_PREFIXES) or rel in PROTECTED_FILES:
        raise Refused(f"{rel} is not part of a migration")
    if name in REFUSED_NAMES or name.endswith(".pth"):
        raise Refused(f"{rel} is not accepted in a migration")
    top = parts[0]
    module = top[:-3] if len(parts) == 1 and top.endswith(".py") else top
    if not (root / top).exists() and (
        module.startswith("wharfline") or module in SHADOWED
    ):
        raise Refused(f"{rel} would stand in for the module {module!r}")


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
    try:
        return _apply(root, patch_text, limit)
    except Refused:
        raise
    except UnicodeError as exc:
        raise Refused("the diff or a file it touches is not UTF-8 text") from exc
    except (OSError, ValueError, RecursionError, MemoryError) as exc:
        raise Refused(f"the diff cannot be applied ({type(exc).__name__})") from exc


def _apply(root: Path, patch_text: str, limit: int) -> int:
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
        _check_target(root, target)
        path = root / target
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise Refused(f"{target} is not a regular file")
        if any(
            p.is_symlink() or (p.exists() and not p.is_dir())
            for p in _parents(root, path)
        ):
            raise Refused(f"{target} goes through something that is not a directory")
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
        if any(p.is_symlink() for p in [path, *_parents(root, path)]):
            raise Refused(f"{target} goes through a link")
        path.write_text("".join(content), encoding="utf-8")
    return changed


def _parents(root: Path, path: Path) -> list[Path]:
    """The directories between root (exclusive) and path (exclusive)."""
    out = []
    for parent in path.parents:
        if parent == root or len(parent.parts) <= len(root.parts):
            break
        out.append(parent)
    return out


# ---------------------------------------------------------------------------------------------


def _dotted(node: ast.AST) -> str | None:
    """`a.b.c` for a chain of names and attributes; None for anything else."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _root(node: ast.AST) -> ast.AST:
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call, ast.Starred)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node


def _violations(tree: ast.AST, in_tests: bool) -> list[str]:
    wharfline: set[str] = set()
    sys_names: set[str] = set()
    out = []
    nodes = list(ast.walk(tree))
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                head = alias.name.split(".")[0]
                if head == "wharfline":
                    if alias.name.startswith("wharfline._") or (
                        ".testing" in alias.name and not in_tests
                    ):
                        out.append(f"imports {alias.name}")
                    wharfline.add((alias.asname or alias.name).split(".")[0])
                if head == "sys":
                    sys_names.add(alias.asname or "sys")
                if head in REFUSED_IMPORTS:
                    out.append(f"imports {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            head = module.split(".")[0]
            if head == "wharfline":
                for alias in node.names:
                    full = f"{module}.{alias.name}"
                    if (
                        module.startswith("wharfline._")
                        or alias.name.startswith("_")
                        or ((".testing" in full) and not in_tests)
                    ):
                        out.append(f"imports {full}")
                    wharfline.add(alias.asname or alias.name)
            if head in REFUSED_IMPORTS:
                out.append(f"imports from {module}")
            if module == "sys":
                for alias in node.names:
                    if alias.name in REFUSED_SYS or alias.name.startswith("_"):
                        out.append(f"imports sys.{alias.name}")
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Delete)):
            targets = (
                node.targets
                if isinstance(node, (ast.Assign, ast.Delete))
                else [node.target]
            )
            for target in targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name) and sub.id == "__path__":
                        out.append("assigns to __path__")
                    if not isinstance(sub, ast.Attribute):
                        continue
                    root = _root(sub)
                    if isinstance(root, ast.Name) and root.id in wharfline | sys_names:
                        out.append(f"assigns to an attribute of {root.id}")
                    elif not isinstance(root, ast.Name) or isinstance(
                        sub.value, ast.Call
                    ):
                        out.append("assigns to an attribute reached through a call")
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name in ("setattr", "delattr") and not in_tests:
                out.append(f"calls {name}")
            if name in REFUSED_CALLS:
                out.append(f"calls {name}")
        elif isinstance(node, ast.Attribute):
            if node.attr in REFUSED_ATTRS:
                out.append(f"uses {node.attr}")
            if (
                isinstance(node.value, ast.Name)
                and node.value.id in sys_names
                and (node.attr in REFUSED_SYS or node.attr.startswith("_"))
            ):
                out.append(f"uses sys.{node.attr}")
        elif isinstance(node, ast.Name) and node.id in ("__builtins__", "__path__"):
            out.append(f"uses {node.id}")
    return sorted(set(out))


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
                in_tests = rel.startswith("tests/")
                problems += [f"{rel}: {v}" for v in _violations(tree, in_tests)]
            except (
                SyntaxError,
                UnicodeDecodeError,
                ValueError,
                RecursionError,
                MemoryError,
                OSError,
            ) as exc:
                problems.append(f"{rel}: cannot be reviewed ({type(exc).__name__})")
    return problems
