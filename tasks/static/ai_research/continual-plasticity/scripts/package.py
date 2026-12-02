"""Stage the grader's harness copy and build the runtime bundle of the task.

Run after ``prepare_data.py`` and ``make_reference_runs.py`` and before
preflight or upload::

    python scripts/package.py

Steps:

1. Copy ``environment/resources/incremental_cifar`` to
   ``tests/harness/incremental_cifar`` (the grader image is built from
   ``tests/`` alone), together with the agent image's ``pyproject.toml`` and
   ``uv.lock`` so both images can install the same packages. The staged
   directory is generated and Git-ignored; any previous copy is deleted.
2. Refuse to continue when a solver-readable file uses assessment
   vocabulary, when prepared data, reference runs or grader files are
   missing, or when private inputs leak into the agent's build context.
   ``--allow-unprepared`` skips the missing-input check for dry runs.
3. Copy ``task.toml``, ``instruction.md``, ``environment/`` and ``tests/``,
   and nothing else, to ``experiment/dist/bundles/<digest>/<task slug>/``.
   The README, ``checks/``, ``scripts/`` and ``experiment/`` never enter it.
"""

import argparse
import hashlib
import json
import re
import shutil
import tomllib
from collections.abc import Sequence
from pathlib import Path

from task_paths import (
    PUBLIC_SEEDS,
    SYSTEMS,
    TASK_ROOT,
    TaskPaths,
    task_paths,
)

ROOT_FILES = ("task.toml", "instruction.md")
INPUT_DIRS = ("environment", "tests")
EXCLUDED_PARTS = {
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".DS_Store",
    ".git",
    "experiment",
}
# Files copied beside the staged harness so the grader image installs the
# same Python packages as the agent image.
STAGED_RUNTIME_FILES = ("pyproject.toml", "uv.lock")
# Generated provenance beside the public data; it is not a runtime input.
UNSHIPPED_FILES = {"environment/data/SOURCE.json"}
GRADER_FILES = ("tests/Dockerfile", "tests/test.sh", "tests/verify.py")
CONFIG_KEYS = {
    "seeds",
    "spec",
    "late_start",
    "reference_system",
    "l_best",
    "margin",
    "range",
    "time_limit_seconds",
    "devices",
    "test_per_class",
}
# The same pattern as checks/test_solver_visible.py; a check keeps them equal.
FORBIDDEN = re.compile(
    r"\b(verifier|verif(y|ied|ication)|judge|grad(e|ed|er|ing)|reward|scor(e|ed|es|ing)|"
    r"submission|candidate|hidden (tests?|cases?|seeds?|suite)|private|rubric|oracle|benchmark|harbor|oddish)\b",
    re.IGNORECASE,
)


def is_private_runtime_input(relative: str) -> bool:
    """Tell whether a file under ``tests/private`` is one the grader reads.

    Called by :func:`selected_files`. ``tests/private`` also holds author
    records (noise replicates, calibration numbers, the split manifest);
    only the inputs named in the layout contract are shipped.

    Args:
        relative: Path relative to the task directory, with forward slashes,
            starting with ``tests/private/``.

    Returns:
        True for the private dataset files, ``config.json`` and the
        reference runs.
    """
    return (
        relative
        in {
            "tests/private/config.json",
            "tests/private/data/cifar-100-python/train",
            "tests/private/data/cifar-100-python/test",
        }
        or re.fullmatch(r"tests/private/reference/[a-z_]+/seed\d+\.json", relative)
        is not None
    )


def stage_harness(paths: TaskPaths) -> list[str]:
    """Replace the grader's copy of the harness with the maintained source.

    Called first by :func:`package`. Deletes ``tests/harness`` and writes it
    again, leaving out bytecode caches.

    Args:
        paths: Locations inside the task directory.

    Returns:
        Task-relative names of the files written.

    Raises:
        ValueError: The harness source directory is missing.
        OSError: A copy failed, possibly leaving a partial staged copy.
    """
    if not paths.harness.is_dir():
        raise ValueError(f"missing harness source {paths.harness}")
    staged_root = paths.staged_harness.parent
    if staged_root.exists():
        shutil.rmtree(staged_root)
    shutil.copytree(
        paths.harness,
        paths.staged_harness,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for name in STAGED_RUNTIME_FILES:
        source = paths.root / "environment" / name
        if source.is_file():
            shutil.copy2(source, staged_root / name)
    return sorted(
        path.relative_to(paths.root).as_posix()
        for path in staged_root.rglob("*")
        if path.is_file()
    )


def solver_readable(task_root: Path) -> list[Path]:
    """List the files a solver can read once the agent image is built.

    Called by :func:`vocabulary_findings` and :func:`leak_findings`.

    Args:
        task_root: The task directory.

    Returns:
        ``instruction.md`` and every file under ``environment/`` except the
        binary dataset under ``environment/data`` and bytecode caches.
    """
    data = task_root / "environment" / "data"
    files = [task_root / "instruction.md"]
    for path in sorted((task_root / "environment").rglob("*")):
        if (
            path.is_file()
            and data not in path.parents
            and path.suffix != ".pyc"
            and not EXCLUDED_PARTS.intersection(path.relative_to(task_root).parts)
        ):
            files.append(path)
    return files


def vocabulary_findings(task_root: Path) -> list[str]:
    """Find assessment vocabulary in solver-readable files.

    Called by :func:`package`, which refuses to build a bundle when the
    result is not empty.

    Args:
        task_root: The task directory.

    Returns:
        One ``file:line: word`` entry per offending line, and one entry for
        each solver-readable file that is missing or not UTF-8 text.
    """
    findings: list[str] = []
    for path in solver_readable(task_root):
        name = path.relative_to(task_root).as_posix()
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as error:
            findings.append(f"{name}: not readable as text ({type(error).__name__})")
            continue
        for number, line in enumerate(lines, start=1):
            match = FORBIDDEN.search(line)
            if match:
                findings.append(f"{name}:{number}: {match.group(0)}")
    return findings


def run_is_complete(path: Path) -> bool:
    """Tell whether a result file holds every increment of its own problem.

    Args:
        path: A result file written by the harness.

    Returns:
        True when the file parses and its number of increments equals the
        number implied by the problem constants stored in it.
    """
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        spec = record["spec"]
        expected = (
            1
            + (spec["num_classes"] - spec["initial_classes"])
            // spec["classes_per_increment"]
        )
        return len(record["increments"]) == expected and all(
            item["test_accuracy"] is not None for item in record["increments"]
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def read_config(paths: TaskPaths) -> dict[str, object] | None:
    """Read the grader configuration if it exists and is a JSON object.

    Args:
        paths: Locations inside the task directory.

    Returns:
        The parsed object, or ``None`` when the file is missing or malformed.
    """
    try:
        config = json.loads(paths.config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return config if isinstance(config, dict) else None


def missing_inputs(paths: TaskPaths) -> list[str]:
    """Name every prepared input the runtime bundle still lacks.

    Called by :func:`package` unless ``--allow-unprepared`` is given.

    Args:
        paths: Locations inside the task directory.

    Returns:
        One line per problem: dataset files, grader files, public reference
        runs for every supplied system and public seed, the grader
        configuration with exactly its contract keys, and the private
        reference runs of the reference system for every evaluation seed.
        Empty when the bundle can be built.
    """
    problems: list[str] = []
    required = [
        *(paths.public_data / name for name in ("train", "test", "meta")),
        *(paths.private_data / name for name in ("train", "test")),
        *(paths.root / name for name in GRADER_FILES),
        *(paths.root / "environment" / name for name in STAGED_RUNTIME_FILES),
        paths.root / "environment" / "Dockerfile",
    ]
    for path in required:
        if not path.is_file():
            problems.append(f"missing {path.relative_to(paths.root).as_posix()}")
    for system in SYSTEMS:
        for seed in PUBLIC_SEEDS:
            run = paths.public_reference / system / f"seed{seed}.json"
            if not run_is_complete(run):
                problems.append(
                    f"missing or incomplete {run.relative_to(paths.root).as_posix()}"
                )
    config = read_config(paths)
    if config is None:
        problems.append("missing or malformed tests/private/config.json")
        return problems
    if set(config) != CONFIG_KEYS:
        problems.append(
            "tests/private/config.json keys differ from the contract: "
            f"{sorted(set(config) ^ CONFIG_KEYS)}"
        )
        return problems
    for seed in config["seeds"]:  # type: ignore[union-attr]
        run = (
            paths.private_reference
            / str(config["reference_system"])
            / f"seed{seed}.json"
        )
        if not run_is_complete(run):
            problems.append(
                f"missing or incomplete {run.relative_to(paths.root).as_posix()}"
            )
    return problems


def file_sha256(path: Path) -> str:
    """Hash a file without holding it in memory.

    Args:
        path: An existing file.

    Returns:
        The hexadecimal SHA-256 digest.

    Raises:
        OSError: The file cannot be read.
    """
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def leak_findings(paths: TaskPaths) -> list[str]:
    """Look for private inputs that the agent's build context would expose.

    Called by :func:`package` in every mode; checks apply only to inputs
    that exist, so a dry run without prepared data reports nothing.

    Args:
        paths: Locations inside the task directory.

    Returns:
        One line per leak: the two test halves being the same file, an
        evaluation seed that is also a public seed, an evaluation seed
        written in a solver-readable text file or used as a reference-run
        file name there, or any private file other than the training set
        duplicated under ``environment/``. Empty when nothing leaks.
    """
    findings: list[str] = []
    environment = paths.root / "environment"
    public_hashes = {
        file_sha256(path): path.relative_to(paths.root).as_posix()
        for path in environment.rglob("*")
        if path.is_file() and not path.is_symlink()
    }
    if paths.private_root.is_dir():
        shared_train = paths.private_data / "train"
        for path in sorted(paths.private_root.rglob("*")):
            if not path.is_file() or path == shared_train:
                continue
            twin = public_hashes.get(file_sha256(path))
            if twin is not None:
                findings.append(
                    f"{path.relative_to(paths.root).as_posix()} is identical to {twin}"
                )
    config = read_config(paths)
    seeds = config.get("seeds", []) if config else []
    if not isinstance(seeds, list):
        seeds = []
    for seed in seeds:
        if seed in PUBLIC_SEEDS:
            findings.append(f"evaluation seed {seed} is a public seed")
            continue
        in_name = re.compile(rf"(?<!\d){seed}(?!\d)")
        in_text = re.compile(rf"(?<![0-9A-Za-z.]){seed}(?![0-9A-Za-z])")
        for path in solver_readable(paths.root):
            name = path.relative_to(paths.root).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if in_name.search(path.name) or in_text.search(text):
                findings.append(f"an evaluation seed appears in {name}")
    return findings


def selected_files(task_root: Path) -> dict[str, Path]:
    """Select the runtime files of the bundle.

    Called by :func:`package` after staging and the refusal checks.

    Args:
        task_root: The task directory.

    Returns:
        Bundle-relative names mapped to source files: ``task.toml``,
        ``instruction.md`` and the contents of ``environment/`` and
        ``tests/`` without caches, generated provenance, or author records
        under ``tests/private``.

    Raises:
        ValueError: A root file is missing or an input is a symlink.
    """
    inputs: dict[str, Path] = {}
    for name in ROOT_FILES:
        if not (task_root / name).is_file():
            raise ValueError(f"missing {name}")
        inputs[name] = task_root / name
    for directory in INPUT_DIRS:
        for path in sorted((task_root / directory).rglob("*")):
            relative = path.relative_to(task_root)
            name = relative.as_posix()
            if EXCLUDED_PARTS.intersection(relative.parts):
                continue
            if path.is_symlink():
                raise ValueError(f"bundle inputs cannot be symlinks: {name}")
            if not path.is_file() or path.suffix == ".pyc" or name in UNSHIPPED_FILES:
                continue
            if name.startswith("tests/private/") and not is_private_runtime_input(name):
                continue
            inputs[name] = path
    return dict(sorted(inputs.items()))


def task_slug(task_root: Path) -> str:
    """Read the bundle directory name from ``task.toml``.

    Args:
        task_root: The task directory.

    Returns:
        The part of ``[task].name`` after its single slash.

    Raises:
        ValueError: The name is not in ``organisation/name`` form or the
            task declares steps.
        OSError: ``task.toml`` cannot be read.
    """
    config = tomllib.loads((task_root / "task.toml").read_text(encoding="utf-8"))
    name = config.get("task", {}).get("name", "")
    if name.count("/") != 1 or not name.split("/")[1]:
        raise ValueError("packaging requires [task].name in org/name form")
    if "steps" in config:
        raise ValueError("expected a single-step task without [[steps]]")
    return name.split("/")[1]


def package(
    task_root: Path, destination: Path, allow_unprepared: bool
) -> dict[str, object]:
    """Stage the harness copy, run the refusal checks and write the bundle.

    Called by :func:`main` and by the packaging checks.

    Args:
        task_root: The task directory to package.
        destination: Output directory, normally ``experiment/dist``; the
            bundle lands in ``bundles/<digest[:12]>/<slug>/`` below it with
            ``BUNDLE_MANIFEST.json`` beside the task folder.
        allow_unprepared: Skip the missing-input check, for dry runs before
            data and reference runs exist. Vocabulary and leak checks still
            apply.

    Returns:
        ``task_path``, ``content_sha256``, ``files`` (a count), ``bytes``
        and ``staged`` (the staged harness files).

    Raises:
        ValueError: A refusal check failed; the message lists every finding.
            The staged harness copy is already refreshed at that point, and
            no bundle is written.
        OSError: A read or write failed.
    """
    paths = task_paths(task_root)
    slug = task_slug(task_root)
    staged = stage_harness(paths)
    problems = vocabulary_findings(task_root) + leak_findings(paths)
    if not allow_unprepared:
        problems += missing_inputs(paths)
    if problems:
        raise ValueError("cannot package:\n" + "\n".join(problems))
    inputs = selected_files(task_root)
    hashes = {name: file_sha256(path) for name, path in inputs.items()}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    bundle = destination / "bundles" / digest[:12] / slug
    if bundle.parent.exists():
        shutil.rmtree(bundle.parent)
    for name, path in inputs.items():
        target = bundle / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    (bundle.parent / "BUNDLE_MANIFEST.json").write_text(
        json.dumps({"sha256": digest, "files": hashes}, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "task_path": str(bundle.resolve()),
        "content_sha256": digest,
        "files": len(inputs),
        "bytes": sum(path.stat().st_size for path in inputs.values()),
        "staged": staged,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Package the task and print the result as JSON.

    Args:
        argv: Arguments without the program name; ``None`` uses ``sys.argv``.

    Returns:
        Zero when the bundle was written.

    Raises:
        ValueError: A refusal check failed or the task identity is malformed.
        OSError: A source cannot be read or an output cannot be written.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--task-root", type=Path, default=TASK_ROOT)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="output directory; default: <task root>/experiment/dist",
    )
    parser.add_argument(
        "--allow-unprepared",
        action="store_true",
        help="dry run: do not require data, reference runs or grader files",
    )
    args = parser.parse_args(argv)
    task_root = args.task_root.resolve()
    output = args.output or task_paths(task_root).experiment / "dist"
    result = package(task_root, output.resolve(), args.allow_unprepared)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
