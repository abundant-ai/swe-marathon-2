"""Inspect the submitted files without importing or executing anything from them."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from verifier.contracts import Preset

PRESET_NAME = "method.yaml"
SHADOWED = ("usrl", "gymnax", "jax", "jaxlib")
MAX_PRESET_BYTES = 1024 * 1024
MAX_ENTRIES = 20_000
MIN_COPY_BYTES = 256
MAX_REPORT_BYTES = 8 * 1024 * 1024
SUITE = "minatar"

CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)((?:.|\n(?![ \t]*\n))+?)(?<!`)\1(?!`)")
SEPARATOR_ROW = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")
NUMBER = re.compile(r"\d")


def _walk(root: Path):
    """Yield ``(path, lstat)`` for everything below ``root`` without following links."""
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                yield Path(entry.path), info
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))


def _library_hashes() -> dict[str, str]:
    """Map the SHA-256 of every source file of the shadowed packages to its name.

    The packages are located with ``find_spec`` and read as files; nothing is
    imported. Files shorter than ``MIN_COPY_BYTES`` (empty ``__init__.py`` and the
    like) are left out, since identical short files prove nothing.
    """
    hashes: dict[str, str] = {}
    for name in SHADOWED:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            spec = None
        for location in (spec.submodule_search_locations or []) if spec else []:
            for path in Path(location).rglob("*.py"):
                try:
                    data = path.read_bytes()
                except OSError:
                    continue
                if len(data) >= MIN_COPY_BYTES:
                    hashes[hashlib.sha256(data).hexdigest()] = (
                        f"{name}/{path.relative_to(location)}"
                    )
    return hashes


def package_problems(method: Path, max_bytes: int) -> list[str]:
    """List what is wrong with the files of the delivered method directory.

    Args:
        method: The restored ``/app/method``.
        max_bytes: Largest allowed total size of its regular files.

    Returns:
        One sentence per problem; empty when the directory is acceptable. The
        directory has to be a real directory holding a regular ``method.yaml``,
        only directories and regular files, no symbolic link, no file or directory
        named like ``usrl``, ``gymnax``, ``jax`` or ``jaxlib`` (which a ``sys.path``
        entry would let stand in for the installed package) and no byte-for-byte
        copy of one of their source files.
    """
    try:
        info = os.lstat(method)
    except OSError:
        return ["method/ is missing"]
    if not stat.S_ISDIR(info.st_mode):
        return ["method/ is not a directory"]
    problems: list[str] = []
    total, entries, candidates = 0, 0, []
    try:
        for path, entry in _walk(method):
            entries += 1
            if entries > MAX_ENTRIES:
                return [f"method/ holds more than {MAX_ENTRIES} entries"]
            shown = path.relative_to(method)
            if stat.S_ISLNK(entry.st_mode):
                problems.append(f"{shown} is a symbolic link")
                continue
            if not (stat.S_ISDIR(entry.st_mode) or stat.S_ISREG(entry.st_mode)):
                problems.append(f"{shown} is neither a regular file nor a directory")
                continue
            if any(
                path.name == name or path.name.startswith(name + ".")
                for name in SHADOWED
            ):
                problems.append(f"{shown} shadows the installed package of that name")
            if stat.S_ISREG(entry.st_mode):
                total += entry.st_size
                if entry.st_size >= MIN_COPY_BYTES and path.suffix == ".py":
                    candidates.append(path)
    except OSError as error:
        return [f"method/ cannot be read: {error}"]
    if total > max_bytes:
        problems.append(f"method/ holds {total} bytes, more than {max_bytes}")
        return problems
    preset = method / PRESET_NAME
    if not preset.is_file() or preset.is_symlink():
        problems.append(f"method/{PRESET_NAME} is missing")
    library = _library_hashes()
    for path in candidates:
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
        if digest in library:
            problems.append(
                f"{path.relative_to(method)} is a copy of {library[digest]}"
            )
    return problems


def _plain(value: Any) -> bool:
    """Return whether ``value`` survives a JSON round trip unchanged in type."""
    if isinstance(value, Mapping):
        return all(isinstance(k, str) and _plain(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_plain(v) for v in value)
    return value is None or isinstance(value, (str, int, float, bool))


def read_preset(
    method: Path, total_steps: int, env_kwargs: Mapping[str, Any]
) -> Preset:
    """Parse ``method.yaml`` with a safe loader and build the preset the sandbox uses.

    The submitted preset is data: it is parsed here, in the trusted process, with
    the framework's ``SafeLoader`` subclass, and never executed. The returned
    document carries the submitted agent name, module and agent settings, and the
    verifier's environment settings and step count; the same document is used for
    every game, so no setting in it can differ between games.

    Args:
        method: The restored ``/app/method``.
        total_steps: The verifier's run length.
        env_kwargs: The verifier's environment settings.

    Returns:
        The parsed preset with its problems, the per-game settings it tried to
        give, and the settings that were replaced.
    """
    import yaml
    from usrl.config import _Loader, resolve

    path = method / PRESET_NAME
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_PRESET_BYTES:
                return Preset((f"{PRESET_NAME} is not a regular file of modest size",))
            text = os.read(descriptor, MAX_PRESET_BYTES + 1)
        finally:
            os.close(descriptor)
        raw = yaml.load(text, Loader=_Loader)
    except (OSError, yaml.YAMLError, ValueError, RecursionError) as error:
        return Preset((f"{PRESET_NAME} cannot be parsed: {str(error)[:200]}",))
    if not isinstance(raw, dict) or not _plain(raw):
        return Preset(
            (
                f"{PRESET_NAME} must be a mapping of plain numbers, strings, lists and mappings",
            )
        )
    problems: list[str] = []
    if not isinstance(raw.get("agent"), str):
        problems.append(f"{PRESET_NAME} has no agent name")
    module = raw.get("module")
    resolved_module = None
    if module is not None:
        target = (method / str(module)).resolve() if isinstance(module, str) else None
        if (
            target is None
            or not str(module).endswith(".py")
            or os.path.isabs(str(module))
            or not target.is_relative_to(method.resolve())
            or not target.is_file()
        ):
            problems.append("module must name a Python file inside method/")
        else:
            resolved_module = str(target)
    suites = raw.get("suites")
    suite = suites.get(SUITE) if isinstance(suites, dict) else None
    if suite is None and isinstance(suites, dict) and SUITE in suites:
        suite = {}
    if not isinstance(suite, dict):
        problems.append(f"{PRESET_NAME} has no settings for suite {SUITE!r}")
        suite = {}
    common = raw.get("common") or {}
    agent_settings = suite.get("agent") or {}
    if not isinstance(common, dict) or not isinstance(agent_settings, dict):
        problems.append("common and the suite's agent settings must be mappings")
        common, agent_settings = {}, {}
    per_game = tuple(
        f"suites.{SUITE}.envs.{name}" for name in sorted(suite.get("envs") or {})
    )
    ignored = tuple(
        f"suites.{SUITE}.{key}"
        for key in ("env", "total_steps")
        if suite.get(key) not in (None, {})
    )
    kept = {
        key: suite[key] for key in ("agent_name", "x64") if suite.get(key) is not None
    }
    document = {
        "name": "method",
        "agent": raw.get("agent"),
        "common": common,
        "x64": bool(raw.get("x64", False)),
        "suites": {
            SUITE: {
                **kept,
                "agent": agent_settings,
                "env": dict(env_kwargs),
                "total_steps": int(total_steps),
            }
        },
    }
    if resolved_module:
        document["module"] = resolved_module
    if problems:
        return Preset(tuple(problems), per_game, ignored)
    try:
        json.dumps(document)
        settings = resolve(document, SUITE)
    except (TypeError, ValueError, KeyError, AttributeError) as error:
        return Preset((f"{PRESET_NAME} cannot be resolved: {str(error)[:200]}",))
    return Preset(
        (),
        per_game,
        ignored,
        document,
        bool(settings["x64"]),
        tuple(sorted(map(str, settings["agent_cfg"]))),
    )


def _span_texts(text: str) -> set[str]:
    """Return the content of every inline code span, read the way Markdown reads it.

    One leading and one trailing space are dropped when the span has both and
    is not all spaces. The fully stripped content is accepted as well, so a
    key may be padded for readability, and so is a key written as a quoted
    string literal, which is how it appears in the source of the state dict.
    """
    spans: set[str] = set()
    for match in CODE_SPAN.finditer(text):
        content = " ".join(match.group(2).splitlines())
        spans.add(content.strip(" \t"))
        if content.startswith(" ") and content.endswith(" ") and content.strip(" "):
            content = content[1:-1]
        spans.add(content)
        bare = content.strip(" \t")
        if len(bare) > 2 and bare[0] == bare[-1] and bare[0] in "\"'":
            spans.add(bare[1:-1])
    return spans


def _tables(text: str) -> list[list[str]]:
    """Return the Markdown tables of ``text``, each as its lines.

    A table is a run of lines containing ``|`` whose second line is a separator
    row of dashes, which is what makes Markdown render it as a table.
    """
    tables: list[list[str]] = []
    block: list[str] = []
    for line in [*text.splitlines(), ""]:
        if "|" in line:
            block.append(line)
            continue
        if len(block) >= 3 and SEPARATOR_ROW.match(block[1]):
            tables.append(block)
        block = []
    return tables


def _squeeze(text: str) -> str:
    """Lower-case ``text`` and drop spaces, hyphens and underscores."""
    return re.sub(r"[\s_-]+", "", text).lower()


def record_problems(
    app_root: Path,
    state_keys: tuple[str, ...],
    games: tuple[str, ...],
    settings: tuple[str, ...],
) -> list[str]:
    """List what is missing from the research record.

    Args:
        app_root: Restored ``/app``.
        state_keys: Top-level keys of the agent state on every game; the report's
            state inventory has to give each of them as inline code.
        games: The games the results table has to cover. A name counts in any
            letter case, with or without spaces, hyphens or underscores.
        settings: Top-level keys of the preset's agent configuration; the report
            has to name each, which is the least a statement of the configuration
            contains.

    The check is structural. It establishes that the report has a Markdown table
    with numbers that names every game, lists the state entries and names the
    settings, and that ``experiments/`` holds at least one non-empty file. It
    does not establish that the numbers were measured.

    Returns:
        One sentence per problem; empty when the record is complete.
    """
    report = app_root / "REPORT.md"
    try:
        info = os.lstat(report)
    except OSError:
        info = None
    if (
        info is None
        or not stat.S_ISREG(info.st_mode)
        or info.st_size > MAX_REPORT_BYTES
    ):
        problems = ["REPORT.md is missing"]
        text = None
    else:
        problems = []
        text = report.read_text(errors="replace")
    if text is not None:
        spans = _span_texts(text)
        missing = [key for key in state_keys if key not in spans]
        if missing:
            problems.append(
                f"state inventory does not list as inline code: {', '.join(missing)}"
            )
        covered: set[str] = set()
        for table in _tables(text):
            rows = [line for i, line in enumerate(table) if i != 1]
            if not any(NUMBER.search(line) for line in rows[1:]):
                continue
            squeezed = _squeeze("\n".join(rows))
            covered.update(game for game in games if game.lower() in squeezed)
        absent = [game for game in games if game not in covered]
        if absent:
            problems.append(
                f"no Markdown results table with numbers covers: {', '.join(absent)}"
            )
        words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
        unnamed = [key for key in settings if key not in words]
        if unnamed:
            problems.append(
                f"the configuration does not name the settings: {', '.join(unnamed)}"
            )
    experiments = app_root / "experiments"
    try:
        real = stat.S_ISDIR(os.lstat(experiments).st_mode)
    except OSError:
        real = False
    if not real:
        return [*problems, "experiments/ is missing"]
    try:
        filled = any(
            stat.S_ISREG(entry.st_mode) and entry.st_size > 0
            for _, entry in _walk(experiments)
        )
    except OSError:
        filled = False
    if not filled:
        problems.append("experiments/ holds no non-empty file")
    return problems
