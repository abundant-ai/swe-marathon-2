"""Nothing the solver can read in the image describes how the task is graded."""

from __future__ import annotations

import ast
import re
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parents[1]
RESOURCES = TASK_ROOT / "environment/resources"
BROKER = TASK_ROOT / "environment/broker"
# Sample data and the vendored database reference are not task-authored prose.
DATA = {"examples", "corpus"}
GRADING_WORDS = re.compile(
    r"verif(y|ier|ication)|judg|grader|grading|hold.?out|held.out|exclu(de|sion)"
    r"|/tests\b|submitted|submission|candidate|trusted|evidence of|benchmark|rubric",
    re.IGNORECASE,
)
# The account name is a fact the solver needs; it is the only allowed match.
ALLOWED = ("user `candidate`",)


def readable_files() -> list[Path]:
    """List task-authored text files that ship under /opt/resources.

    Returns:
        Every file below environment/resources except sample data folders.
    """
    return sorted(
        path
        for path in RESOURCES.rglob("*")
        if path.is_file()
        and path.suffix in {".py", ".md", ".sh", ".json", ".txt"}
        and not DATA.intersection(path.relative_to(RESOURCES).parts)
    )


def test_readable_resources_do_not_describe_grading() -> None:
    """Comments, docstrings, names and literals stay silent about evaluation."""
    found: list[str] = []
    for path in readable_files():
        for number, line in enumerate(path.read_text().splitlines(), 1):
            for allowed in ALLOWED:
                line = line.replace(allowed, "")
            if GRADING_WORDS.search(line):
                found.append(f"{path.relative_to(TASK_ROOT)}:{number}: {line.strip()}")
    assert not found, "\n".join(found)


def test_readable_code_never_imports_the_root_only_service() -> None:
    """Code any user can read must run without the root-only package."""
    for path in RESOURCES.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert not [name for name in names if name.startswith("orange_broker")], (
                path
            )


def test_service_code_ships_outside_the_readable_folder() -> None:
    """The service package and the entrypoint live only in the root-only tree."""
    assert (BROKER / "orange_broker/service.py").is_file()
    assert (BROKER / "runtime-entrypoint.sh").is_file()
    assert not (RESOURCES / "orange_runtime/broker").exists()
    assert not (RESOURCES / "runtime-entrypoint.sh").exists()
    assert {
        path.name for path in (RESOURCES / "orange_runtime/worker").glob("*.py")
    } == {
        # process_rules.py is a copy of the shared rules in commons/shared/.
        "__init__.py",
        "command.py",
        "handler.py",
        "process_rules.py",
        "sandbox.py",
    }


def test_both_images_close_the_service_folder_to_other_users() -> None:
    """Each image copies the service to /opt/broker and removes group/other access."""
    for dockerfile, source in (
        ("environment/Dockerfile", "COPY broker/ /opt/broker/"),
        ("tests/Dockerfile", "COPY gpu-runtime/broker/ /opt/broker/"),
    ):
        text = (TASK_ROOT / dockerfile).read_text()
        copy = text.index(source)
        lock = text.index("chmod -R go-rwx /opt/broker")
        # A later recursive a+rX on /opt/resources must not reach /opt/broker.
        assert text.index("chmod -R a+rX /opt/resources") < copy < lock
        assert "a+rX /opt/broker" not in text
        assert 'ENTRYPOINT ["/opt/broker/runtime-entrypoint.sh"]' in text
        assert 'ENV PYTHONPATH="/opt/resources"' in text


def test_images_never_receive_compiled_python_from_the_source_tree() -> None:
    """Stale .pyc files keep old docstrings; both build contexts must drop them."""
    for context in ("environment", "tests"):
        patterns = set((TASK_ROOT / context / ".dockerignore").read_text().split())
        assert {"**/__pycache__", "**/*.pyc"} <= patterns, context
