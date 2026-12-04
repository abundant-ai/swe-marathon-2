"""Code shipped into the images may import only what their locked environment installs."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = {
    # Shared process rules, copied from commons/shared/ and shipped as one file.
    "process_rules",
    "sessions",
    "strawberry_sdk",
    "verifier",
    "praxismembench",
    "workapps",
    "verify",
}
# Import name -> distribution name in environment/uv.lock.
DISTRIBUTIONS = {
    "pydantic": "pydantic",
    "pydantic_ai": "pydantic-ai-slim",
    "openai": "openai",
    "tiktoken": "tiktoken",
    "yaml": "pyyaml",
    "logfire": "logfire",
}


def imports(path: Path) -> set[str]:
    """Collect the top-level module names a source file imports.

    Args:
        path: Python source shipped into an image.
    Returns:
        Absolute top-level import names.
    """
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_shipped_code_imports_only_locked_packages() -> None:
    """Catch an import that works in the author environment but not in the image."""
    locked = set(
        re.findall(
            r'^name = "([^"]+)"',
            (ROOT / "environment/uv.lock").read_text(),
            re.MULTILINE,
        )
    )
    shipped = [
        *(ROOT / "common").rglob("*.py"),
        *(ROOT / "tests/verifier").rglob("*.py"),
        ROOT / "tests/verify.py",
    ]
    unknown = {}
    for path in shipped:
        for name in imports(path) - LOCAL - set(sys.stdlib_module_names):
            distribution = DISTRIBUTIONS.get(name)
            if distribution is None or distribution not in locked:
                unknown[name] = path.relative_to(ROOT).as_posix()
    assert not unknown, f"Imports missing from the locked image environment: {unknown}"
