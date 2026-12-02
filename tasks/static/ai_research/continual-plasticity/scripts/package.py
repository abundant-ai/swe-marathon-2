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
   missing, when the grader's own parser rejects the configuration, when
   the configuration is not the released one (a ``spec`` override, a late
   window other than increments 9 to 20, another pass system, a test half
   other than 50 images per class, a ``pass_margin`` that is not positive
   and below the pass mark, a missing run of the pass system, a device
   count other than the grader's GPU count in ``task.toml``), or when
   private inputs leak into the agent's build context.
   ``--allow-unprepared`` skips the missing-input and configuration checks
   for dry runs.
3. Copy ``task.toml``, ``instruction.md``, ``environment/``, ``tests/`` and
   ``solution/``, and nothing else, to
   ``experiment/dist/bundles/<digest>/<task slug>/``.
   The README, ``checks/``, ``scripts/`` and ``experiment/`` never enter it.
"""

import argparse
import dataclasses
import hashlib
import importlib.util
import json
import math
import re
import shutil
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

from task_paths import (
    PASS_SYSTEM,
    PUBLIC_SEEDS,
    RELEASE_EPOCHS_PER_INCREMENT,
    SYSTEMS,
    TASK_ROOT,
    TaskPaths,
    task_paths,
)

ROOT_FILES = ("task.toml", "instruction.md")
INPUT_DIRS = ("environment", "tests", "solution")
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
# The fields ``make_reference_runs.py`` writes. Which fields the grader
# requires and accepts is read from its parser, not from this set.
CONFIG_KEYS = {
    "seeds",
    "spec",
    "late_start",
    "pass_system",
    "pass_margin",
    "time_limit_seconds",
    "devices",
    "test_per_class",
}
# The released problem, as the instruction describes it: the harness
# defaults (the paper's constants with 3 epochs per increment), scored from
# the ninth increment (index 8) on 50 withheld test images per class. A configuration that differs is refused.
RELEASE_LATE_START = 8
RELEASE_TEST_PER_CLASS = 50
VOCABULARY_SOURCE = TASK_ROOT / "checks" / "test_solver_visible.py"


def load_forbidden(source: Path = VOCABULARY_SOURCE) -> re.Pattern[str]:
    """Load the assessment vocabulary from the readable-file check.

    Called once at import. The check module is the only definition of the
    pattern, so the packager and the checks cannot drift apart. The module is
    executed by path; it imports nothing beyond the standard library.

    Args:
        source: The check module that defines ``FORBIDDEN``.

    Returns:
        The compiled pattern.

    Raises:
        ValueError: The module is missing or defines no compiled
            ``FORBIDDEN`` pattern.
    """
    spec = importlib.util.spec_from_file_location("_solver_visible_check", source)
    if spec is None or spec.loader is None or not source.is_file():
        raise ValueError(f"missing vocabulary source {source}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pattern = getattr(module, "FORBIDDEN", None)
    if not isinstance(pattern, re.Pattern):
        raise ValueError(f"{source} defines no FORBIDDEN pattern")  # noqa: TRY004
    return pattern


FORBIDDEN = load_forbidden()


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
    again, leaving out bytecode and tool caches.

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
        ignore=shutil.ignore_patterns(*EXCLUDED_PARTS, "*.pyc"),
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


def grader_gpus(task_root: Path) -> int | None:
    """Read the number of GPUs of the grader's container from ``task.toml``.

    Args:
        task_root: The task directory.

    Returns:
        ``[verifier.environment] gpus``, or ``None`` when ``task.toml`` is
        missing, malformed or does not give an integer there.
    """
    try:
        config = tomllib.loads((task_root / "task.toml").read_text(encoding="utf-8"))
        gpus = config["verifier"]["environment"]["gpus"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return gpus if isinstance(gpus, int) and not isinstance(gpus, bool) else None


def problem_constants(
    paths: TaskPaths, overrides: object = None
) -> dict[str, object] | None:
    """Build the constants a result file of the evaluated problem must record.

    Called by :func:`missing_inputs` for the task's problem and by
    :func:`config_findings` with the configuration's overrides. Loads
    ``incremental_cifar/spec.py`` on its own, as the grader does, so no
    numerical library is needed.

    Args:
        paths: Locations inside the task directory.
        overrides: The configuration's ``spec`` object; ``None`` or empty
            for the task's problem.

    Returns:
        The problem constants as JSON values, or ``None`` when the harness
        source cannot be loaded or the overrides do not form a problem.
    """
    if overrides is None:
        overrides = {}
    if not isinstance(overrides, dict):
        return None
    source = paths.harness / "spec.py"
    name = "_packager_problem_spec"
    try:
        module_spec = importlib.util.spec_from_file_location(name, source)
        module = importlib.util.module_from_spec(module_spec)  # type: ignore[arg-type]
        # dataclasses resolves string annotations through sys.modules.
        sys.modules[name] = module
        try:
            module_spec.loader.exec_module(module)  # type: ignore[union-attr]
        finally:
            sys.modules.pop(name, None)
        spec = dataclasses.replace(
            module.TASK_SPEC,
            **{
                key: tuple(value) if isinstance(value, list) else value
                for key, value in overrides.items()
            },
        )
        constants = json.loads(json.dumps(dataclasses.asdict(spec)))
    except (OSError, AttributeError, ImportError, SyntaxError, TypeError, ValueError):
        return None
    return constants


def grader_modules(task_root: Path) -> tuple[ModuleType, ModuleType] | None:
    """Import the grader's configuration parser and scoring from a task tree.

    Called by :func:`config_findings`, so the packager applies the rules of
    the grader it is about to ship and the two cannot drift apart. Both
    modules use only the standard library. Any ``verifier`` modules already
    imported from another tree are set aside for the import and put back.

    Args:
        task_root: The task directory whose ``tests/verifier`` is loaded.

    Returns:
        ``verifier.config`` and ``verifier.scoring`` of that tree, or
        ``None`` when they are missing, fail to import, or lack a name the
        packager calls.
    """
    package_dir = task_root / "tests" / "verifier"
    kept = {
        name: module
        for name, module in sys.modules.items()
        if name == "verifier" or name.startswith("verifier.")
    }
    for name in kept:
        del sys.modules[name]
    bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        # The package is bound to this tree's directory by location, so a
        # ``verifier`` elsewhere on ``sys.path`` can never stand in for it.
        spec = importlib.util.spec_from_file_location(
            "verifier",
            package_dir / "__init__.py",
            submodule_search_locations=[str(package_dir)],
        )
        if spec is None or spec.loader is None:
            return None
        package = importlib.util.module_from_spec(spec)
        sys.modules["verifier"] = package
        spec.loader.exec_module(package)
        config = importlib.import_module("verifier.config")
        scoring = importlib.import_module("verifier.scoring")
    except Exception:  # noqa: BLE001
        return None
    finally:
        sys.dont_write_bytecode = bytecode
        for name in [n for n in sys.modules if n.split(".")[0] == "verifier"]:
            del sys.modules[name]
        sys.modules.update(kept)
    needed = (
        (config, "parse_config"),
        (config, "load_private_inputs"),
        (config, "REQUIRED_FIELDS"),
        (config, "OPTIONAL_FIELDS"),
        (scoring, "late_accuracy"),
        (scoring, "check_pass_mark"),
        (scoring, "check_pass_margin"),
    )
    if not all(hasattr(module, name) for module, name in needed):
        return None
    return config, scoring


def run_curve(
    path: Path, seed: object, constants: dict[str, object] | None
) -> list[float] | None:
    """Read one stored run's test accuracy at every increment.

    Called by :func:`config_findings` for each run of the pass system and by
    :func:`missing_inputs` for the public runs.

    Args:
        path: A result file written by the harness.
        seed: The seed the file must belong to.
        constants: The problem the file must record, from
            :func:`problem_constants`.

    Returns:
        The accuracies as the fractions the harness writes, or ``None``
        when the file is missing, incomplete, for another seed or another
        problem, or holds a value that is not a number.
    """
    if not run_is_complete(path):
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    curve = [item["test_accuracy"] for item in record["increments"]]
    if record.get("seed") != seed:
        return None
    if constants is None or record["spec"] != constants:
        return None
    if not all(
        isinstance(value, (int, float)) and not isinstance(value, bool)
        for value in curve
    ):
        return None
    return curve


def release_findings(config: dict[str, object]) -> list[str]:
    """Check that a configuration evaluates the problem the instruction states.

    Called by :func:`config_findings` after the grader's parser accepted the
    configuration. The grader would run each of these, but the scores would
    be for another problem than the one the solver was given.

    Args:
        config: The decoded ``tests/private/config.json``, already accepted
            by the grader's parser.

    Returns:
        One line per difference from the released problem.
    """
    name = "tests/private/config.json"
    problems: list[str] = []
    if config["spec"] != {}:
        problems.append(
            f"{name}: spec must be {{}} (the task's problem), found {config['spec']!r}"
        )
    if config["late_start"] != RELEASE_LATE_START:
        problems.append(
            f"{name}: late_start must be {RELEASE_LATE_START}, found "
            f"{config['late_start']!r}"
        )
    if config["pass_system"] != PASS_SYSTEM:
        problems.append(
            f"{name}: pass_system must be {PASS_SYSTEM!r}, found "
            f"{config['pass_system']!r}"
        )
    if config["test_per_class"] != RELEASE_TEST_PER_CLASS:
        problems.append(
            f"{name}: test_per_class must be {RELEASE_TEST_PER_CLASS}, found "
            f"{config['test_per_class']!r}"
        )
    return problems


def config_findings(paths: TaskPaths, config: dict[str, object]) -> list[str]:
    """Check that the grader could use a configuration, and that it is released.

    Called by :func:`missing_inputs`. The grader reports most of these as an
    evaluation error after the agent phase has been paid for, so the packager
    stops them first. The grader's own parser and scoring functions, loaded
    from ``tests/verifier`` of the same tree, make the decisions they can;
    the packager adds the conditions of a release.

    Args:
        paths: Locations inside the task directory.
        config: The decoded ``tests/private/config.json``.

    Returns:
        One line per problem. Fields that differ from the grader's; a
        ``pass_margin`` or ``time_limit_seconds`` that is not a positive
        finite number; anything else the grader's parser rejects; a
        difference from the released problem (see :func:`release_findings`);
        a device list whose length is not the grader's GPU count in
        ``task.toml``; a run of the pass system that is missing, incomplete,
        for another seed or for another problem; a pass mark that is not
        strictly between 0 and 100; a ``pass_margin`` that is not below the
        pass mark; and, when nothing else was found, whatever the grader's
        loader of all private inputs still refuses. Empty when the
        configuration is usable.
    """
    name = "tests/private/config.json"
    modules = grader_modules(paths.root)
    if modules is None:
        message = "cannot load the grader's configuration parser and scoring"
        return [f"{message} from tests/verifier"]
    grader_config, scoring = modules
    required = set(grader_config.REQUIRED_FIELDS)
    accepted = required | set(grader_config.OPTIONAL_FIELDS)
    keys = set(config)
    if not required <= keys <= accepted:
        different = sorted((required - keys) | (keys - accepted))
        return [f"{name} keys differ from the contract: {different}"]
    problems: list[str] = []
    for field, advice in (
        ("pass_margin", "; rerun make_reference_runs.py with --replicates 2 or more"),
        ("time_limit_seconds", ""),
    ):
        value = config[field]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            problems.append(
                f"{name}: {field} must be positive, found {value!r}{advice}"
            )
    if problems:
        return problems
    try:
        grader_config.parse_config(config)
    except Exception as error:  # noqa: BLE001
        return [f"the grader refuses {name}: {error}"]
    problems += release_findings(config)
    devices = config["devices"]
    gpus = grader_gpus(paths.root)
    if not isinstance(devices, list) or len(devices) != gpus:
        problems.append(
            f"{name}: devices {devices!r} must list as many devices as "
            f"[verifier.environment] gpus in task.toml ({gpus})"
        )
    seeds = config["seeds"]
    system = config["pass_system"]
    late_start = config["late_start"]
    constants = problem_constants(paths, config["spec"])
    if constants is None:
        problems.append(f"{name}: spec does not describe a problem")
    curves: dict[int, list[float]] = {}
    for seed in seeds:  # type: ignore[attr-defined]
        run = paths.private_reference / system / f"seed{seed}.json"  # type: ignore[operator]
        curve = run_curve(run, seed, constants)
        if curve is None:
            problems.append(
                f"missing or incomplete {run.relative_to(paths.root).as_posix()}"
            )
        else:
            curves[seed] = curve
    if len(curves) == len(seeds):  # type: ignore[arg-type]
        try:
            a_pass = scoring.late_accuracy(curves, late_start)
        except ValueError as error:
            problems.append(
                f"the runs under tests/private/reference/{system} give no late "
                f"accuracy: {error}"
            )
        else:
            for check, arguments in (
                (scoring.check_pass_mark, (a_pass,)),
                (scoring.check_pass_margin, (a_pass, float(config["pass_margin"]))),  # type: ignore[arg-type]
            ):
                try:
                    check(*arguments)
                except ValueError as error:
                    problems.append(
                        f"the pass mark from tests/private/reference/{system} is "
                        f"not usable: {error}"
                    )
    if not problems:
        # Last, the grader's own start-up path over the files as they will ship.
        try:
            grader_config.load_private_inputs(
                paths.private_root, paths.staged_harness.parent
            )
        except Exception as error:  # noqa: BLE001
            problems.append(f"the grader refuses tests/private: {error}")
    return problems


def missing_inputs(paths: TaskPaths) -> list[str]:
    """Name every prepared input the runtime bundle still lacks.

    Called by :func:`package` unless ``--allow-unprepared`` is given.

    Args:
        paths: Locations inside the task directory.

    Returns:
        One line per problem: dataset files, grader files, a harness
        default length other than the released one, a complete
        public reference run of the task's problem for every supplied
        system and public seed, and whatever
        :func:`config_findings` reports about the grader configuration.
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
    released = problem_constants(paths)
    if released is not None and (
        released.get("epochs_per_increment") != RELEASE_EPOCHS_PER_INCREMENT
    ):
        problems.append(
            "environment/resources/incremental_cifar/spec.py: the default "
            f"epochs_per_increment must be {RELEASE_EPOCHS_PER_INCREMENT}, the "
            f"length the instruction states, found "
            f"{released.get('epochs_per_increment')!r}"
        )
    for system in SYSTEMS:
        for seed in PUBLIC_SEEDS:
            run = paths.public_reference / system / f"seed{seed}.json"
            if run_curve(run, seed, released) is None:
                problems.append(
                    f"missing or incomplete {run.relative_to(paths.root).as_posix()}"
                )
    config = read_config(paths)
    if config is None:
        problems.append("missing or malformed tests/private/config.json")
        return problems
    return problems + config_findings(paths, config)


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
        ``instruction.md`` and the contents of ``environment/``, ``tests/``
        and ``solution/`` without caches, generated provenance, or author
        records under ``tests/private``.

    Raises:
        ValueError: A root file is missing or an input is a symlink.
    """
    inputs: dict[str, Path] = {}
    for name in ROOT_FILES:
        if not (task_root / name).is_file():
            raise ValueError(f"missing {name}")
        inputs[name] = task_root / name
    for directory in INPUT_DIRS:
        if not (task_root / directory).is_dir():
            raise ValueError(f"missing {directory}/")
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
        allow_unprepared: Skip the missing-input and configuration checks,
            for dry runs before data and reference runs exist. Vocabulary
            and leak checks still apply.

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
