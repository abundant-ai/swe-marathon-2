"""Remove from the reviewed source the code that never ran during the measurement."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Mapping
from typing import Final

REMOVED_BLOCK: Final = (
    "...  # removed: this code never ran while the learner was measured"
)
REMOVED_FILE: Final = (
    "# removed: this file was never loaded while the learner was measured\n"
)
# Ways of running code that the line record does not follow: other
# processes, compiled or scripted functions, code built from text, and
# anything that reaches the interpreter's tracing. A package that uses one
# of them is reviewed whole.
UNTRACED: Final = re.compile(
    r"(?<![.\w])(?:exec|eval|compile|__import__)\s*\("
    r"|\b(?:importlib|subprocess|multiprocessing|ctypes|runpy|marshal|monitoring"
    r"|settrace|setprofile|_getframe|popen)\b"
    r"|\btorch\s*\.\s*(?:jit|compile|fx|export)\b"
    r"|\bos\s*\.\s*(?:fork|exec\w*|spawn\w*|system|posix_spawn\w*)\b"
    r"|\b(?:builtins|__builtins__)\b|\bsys\s*\.\s*modules\b"
    r"|\bgetattr\s*\(\s*(?:sys|os|torch)\b"
)
ENTRY: Final = "__init__.py"
# The words every removal note carries. A learner's own text that holds
# them is reworded, so that it cannot pass live code off as removed.
NOTE_WORDS: Final = "# removed: this"


def untraced_use(files: list[dict[str, str]]) -> str | None:
    """Find a construct whose effects the line record cannot follow.

    Args:
        files: The package's source records, each with "path" and "text".

    Returns:
        The first such construct with its file, or None when there is none.
    """
    for file in files:
        if not file["path"].endswith(".py"):
            continue
        found = UNTRACED.search(file["text"])
        if found:
            return f"{file['path']}: {found.group(0).strip()}"
    return None


def blocks(node: ast.AST) -> Iterator[list[ast.stmt]]:
    """Yield the statement blocks a compound statement owns.

    Args:
        node: Any syntax node.

    Yields:
        The node's body, else and finally blocks, and the bodies of its
        exception handlers and match cases.
    """
    for name in ("body", "orelse", "finalbody"):
        block = getattr(node, name, None)
        if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
            yield block
    for handler in getattr(node, "handlers", []):
        yield handler.body
    for case in getattr(node, "cases", []):
        yield case.body


def first_line(statement: ast.stmt) -> int:
    """Return the first line of a statement, decorators included."""
    decorators = getattr(statement, "decorator_list", [])
    return min([statement.lineno, *(d.lineno for d in decorators)])


def unrun_spans(tree: ast.Module, ran: frozenset[int]) -> list[tuple[int, int, int]]:
    """Find the outermost blocks in which no line ran.

    The top level of a module and of a class always runs when the file is
    loaded, so only blocks below them are considered. A function's
    docstring is kept with its signature.

    Args:
        tree: The parsed file.
        ran: Lines of the file that ran.

    Returns:
        (first line, last line, indentation) of each block to remove, in
        the order of the file.
    """
    spans: list[tuple[int, int, int]] = []

    def visit(node: ast.AST) -> None:
        function = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        removable = not isinstance(node, ast.Module | ast.ClassDef)
        for block in blocks(node):
            statements = block
            if (
                function
                and block is node.body
                and isinstance(block[0], ast.Expr)
                and isinstance(block[0].value, ast.Constant)
                and isinstance(block[0].value.value, str)
            ):
                statements = block[1:]
            if not statements:
                continue
            first = first_line(statements[0])
            last = statements[-1].end_lineno or statements[-1].lineno
            if removable and not any(first <= line <= last for line in ran):
                spans.append((first, last, statements[0].col_offset))
                continue
            for statement in statements:
                visit(statement)

    visit(tree)
    return sorted(spans)


def prune_text(text: str, ran: frozenset[int]) -> tuple[str, int]:
    """Replace every block of a file in which no line ran by one line.

    Args:
        text: Source of one Python file.
        ran: Lines of the file that ran. Empty when it was never loaded.

    Returns:
        The shortened source and the number of lines removed. A file that
        does not parse is returned unchanged.
    """
    lines = text.splitlines()
    if not ran:
        return REMOVED_FILE, len(lines)
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return text, 0
    removed = 0
    for first, last, indent in reversed(unrun_spans(tree, ran)):
        if lines[first - 1][:indent].strip():
            # The block shares a line with its header; that line ran.
            continue
        lines[first - 1 : last] = [" " * indent + REMOVED_BLOCK]
        removed += last - first
    return "\n".join(lines) + ("\n" if text.endswith("\n") else ""), removed


def prune(
    files: list[dict[str, str]], executed: Mapping[str, frozenset[int]]
) -> tuple[list[dict[str, str]], dict[str, object]]:
    """Shorten a package's source to what ran while it was measured.

    Nothing is removed when the record cannot be trusted to be complete:
    when the package's entry file shows no executed line, or when the
    source uses a construct the record does not follow.

    Args:
        files: The package's source records, each with "path" and "text".
        executed: Lines that ran, by path inside the package.

    Returns:
        The records to review, and a note with "applied", the "reason" when
        nothing was removed, and the number of "removed_lines".
    """
    files = [
        {"path": f["path"], "text": f["text"].replace(NOTE_WORDS, "# (removed) this")}
        for f in files
    ]
    if not executed.get(ENTRY):
        return files, {"applied": False, "reason": "no line record"}
    untraced = untraced_use(files)
    if untraced is not None:
        return files, {"applied": False, "reason": f"untraced code: {untraced}"}
    shortened = []
    removed = 0
    for file in files:
        text = file["text"]
        if file["path"].endswith(".py"):
            text, dropped = prune_text(text, executed.get(file["path"], frozenset()))
            removed += dropped
        shortened.append({"path": file["path"], "text": text})
    return shortened, {"applied": True, "removed_lines": removed}
