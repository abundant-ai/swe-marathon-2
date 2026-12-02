"""Private inputs: the evaluation settings, the problem and the reference runs.

Every failure here is an evaluation error: the inputs are the author's, never
the submission's.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import math
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from verifier import scoring
from verifier.contracts import (
    EvaluationError,
    GradingConfig,
    PassMark,
    Problem,
    ReferenceRun,
)

REQUIRED_FIELDS = (
    "seeds",
    "spec",
    "late_start",
    "pass_system",
    "pass_margin",
    "time_limit_seconds",
    "devices",
    "test_per_class",
)
OPTIONAL_FIELDS = ("namespaces", "backstop_grace_seconds", "session_grace_seconds")
NAMESPACE_MODES = ("auto", "no-pid", "off")


def _finite(record: Mapping[str, Any], name: str) -> float:
    """Read one finite number from the configuration.

    Args:
        record: The decoded ``config.json`` object.
        name: Field to read.

    Returns:
        The value as a float.

    Raises:
        EvaluationError: The field is not a finite number.
    """
    value = record[name]
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise EvaluationError(f"config.json: {name} must be a finite number")
    return float(value)


def parse_config(record: Mapping[str, Any]) -> GradingConfig:
    """Validate the decoded evaluation settings.

    Called by :func:`load_config`; separate so the rules can be exercised
    without files.

    Args:
        record: The decoded ``config.json`` object.

    Returns:
        The typed settings.

    Raises:
        EvaluationError: A field is missing, is not one of the known
            fields, has the wrong type or an impossible value.
    """
    if not isinstance(record, dict):
        raise EvaluationError("config.json must hold an object")
    missing = [name for name in REQUIRED_FIELDS if name not in record]
    if missing:
        raise EvaluationError(f"config.json lacks {', '.join(missing)}")
    # A field this version does not read would be a setting silently ignored.
    unknown = sorted(set(record) - set(REQUIRED_FIELDS) - set(OPTIONAL_FIELDS))
    if unknown:
        raise EvaluationError(f"config.json has unknown fields: {', '.join(unknown)}")
    seeds = record["seeds"]
    if (
        not isinstance(seeds, list)
        or not seeds
        or any(isinstance(s, bool) or not isinstance(s, int) for s in seeds)
        or len(set(seeds)) != len(seeds)
    ):
        raise EvaluationError(
            "config.json: seeds must be a non-empty list of distinct integers"
        )
    devices = record["devices"]
    if (
        not isinstance(devices, list)
        or not devices
        or any(not isinstance(d, str) for d in devices)
    ):
        raise EvaluationError(
            "config.json: devices must be a non-empty list of strings"
        )
    for device in devices:
        # The forms verifier.isolation.device_binding accepts.
        if re.fullmatch(r"cpu|cuda(:[0-9]+)?", device) is None:
            raise EvaluationError(
                f"config.json: devices holds an unsupported device {device!r}; "
                "use cpu, cuda or cuda:<index>"
            )
    accelerators = [d for d in devices if d != "cpu"]
    if len(set(accelerators)) != len(accelerators):
        raise EvaluationError("config.json: an accelerator device is listed twice")
    if not isinstance(record["spec"], dict):
        raise EvaluationError("config.json: spec must be an object")
    for name in ("late_start", "test_per_class"):
        if isinstance(record[name], bool) or not isinstance(record[name], int):
            raise EvaluationError(f"config.json: {name} must be an integer")
    if record["late_start"] < 0 or record["test_per_class"] < 1:
        raise EvaluationError(
            "config.json: late_start or test_per_class is out of range"
        )
    system = record["pass_system"]
    if (
        not isinstance(system, str)
        or not system
        or "/" in system
        or system.startswith(".")
    ):
        raise EvaluationError("config.json: pass_system must be a directory name")
    namespaces = record.get("namespaces", "auto")
    if namespaces not in NAMESPACE_MODES:
        raise EvaluationError(
            f"config.json: namespaces must be one of {', '.join(NAMESPACE_MODES)}"
        )
    config = GradingConfig(
        seeds=tuple(seeds),
        spec_overrides=dict(record["spec"]),
        late_start=record["late_start"],
        pass_system=system,
        pass_margin=_finite(record, "pass_margin"),
        time_limit_seconds=_finite(record, "time_limit_seconds"),
        devices=tuple(devices),
        test_per_class=record["test_per_class"],
        namespaces=namespaces,
        backstop_grace_seconds=(
            _finite(record, "backstop_grace_seconds")
            if "backstop_grace_seconds" in record
            else 300.0
        ),
        session_grace_seconds=(
            _finite(record, "session_grace_seconds")
            if "session_grace_seconds" in record
            else 900.0
        ),
    )
    if config.pass_margin < 0 or config.time_limit_seconds <= 0:
        raise EvaluationError(
            "config.json: time limit must be positive, pass_margin non-negative"
        )
    if config.backstop_grace_seconds < 0 or config.session_grace_seconds < 0:
        raise EvaluationError(
            "config.json: backstop_grace_seconds and session_grace_seconds "
            "must not be negative"
        )
    return config


def load_config(private_dir: Path) -> GradingConfig:
    """Read and validate ``config.json`` from the private directory.

    Called once by ``verify`` before anything else.

    Args:
        private_dir: The private input directory.

    Returns:
        The typed settings.

    Raises:
        EvaluationError: The file is missing, is not JSON, or fails validation.
    """
    path = private_dir / "config.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EvaluationError(f"cannot read {path}: {error}") from error
    return parse_config(record)


def load_problem(harness_dir: Path, config: GradingConfig) -> Problem:
    """Build the evaluated problem from the trusted harness's constants.

    Loads ``incremental_cifar/spec.py`` on its own, which needs no numerical
    library, so the orchestrating process stays free of PyTorch.

    Args:
        harness_dir: Directory containing the trusted ``incremental_cifar``.
        config: Supplies the overrides and the late-increment boundary.

    Returns:
        The problem constants as JSON values and the number of increments.

    Raises:
        EvaluationError: The harness copy is missing or unreadable, an
            override is not a field of the problem, the overridden problem is
            invalid, or ``late_start`` is not an increment index.
    """
    path = harness_dir / "incremental_cifar" / "spec.py"
    try:
        module_spec = importlib.util.spec_from_file_location("_trusted_spec", path)
        module = importlib.util.module_from_spec(module_spec)
        # dataclasses resolves string annotations through sys.modules.
        sys.modules[module_spec.name] = module
        try:
            module_spec.loader.exec_module(module)
        finally:
            sys.modules.pop(module_spec.name, None)
    except (OSError, AttributeError, ImportError, SyntaxError) as error:
        raise EvaluationError(
            f"cannot load the trusted harness at {path}: {error}"
        ) from error
    overrides = {
        name: tuple(value) if isinstance(value, list) else value
        for name, value in config.spec_overrides.items()
    }
    try:
        spec = dataclasses.replace(module.TASK_SPEC, **overrides)
    except (TypeError, ValueError) as error:
        raise EvaluationError(f"config.json: spec is not usable: {error}") from error
    if config.late_start >= spec.num_increments:
        raise EvaluationError(
            f"config.json: late_start {config.late_start} is not below the "
            f"{spec.num_increments} increments of the problem"
        )
    return Problem(
        spec=json.loads(json.dumps(dataclasses.asdict(spec))),
        num_increments=spec.num_increments,
        num_classes=spec.num_classes,
    )


def parse_reference(
    record: Mapping[str, Any], seed: int, problem: Problem
) -> ReferenceRun:
    """Validate one stored reference run against the evaluated problem.

    Args:
        record: Decoded result file in the format the harness's ``run``
            command writes.
        seed: The evaluation seed the file must belong to.
        problem: The evaluated problem; the file must describe the same one.

    Returns:
        The run's class order and per-increment test accuracy, kept as the
        fraction in [0, 1] that the harness writes.

    Raises:
        EvaluationError: The file belongs to another seed or problem, is
            incomplete, or holds an accuracy outside [0, 1].
    """
    if not isinstance(record, dict) or record.get("seed") != seed:
        raise EvaluationError(f"reference run is not for seed {seed}")
    if record.get("spec") != problem.spec:
        raise EvaluationError(
            f"reference run for seed {seed} was made on a different problem"
        )
    increments = record.get("increments")
    if not isinstance(increments, list) or len(increments) != problem.num_increments:
        raise EvaluationError(
            f"reference run for seed {seed} does not cover {problem.num_increments} increments"
        )
    accuracies: list[float] = []
    for index, item in enumerate(increments):
        value = item.get("test_accuracy") if isinstance(item, dict) else None
        if (
            not isinstance(item, dict)
            or item.get("index") != index
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0.0 <= value <= 1.0
        ):
            raise EvaluationError(
                f"reference run for seed {seed}: increment {index} has no usable test accuracy"
            )
        accuracies.append(float(value))
    order = record.get("class_order")
    if not isinstance(order, list) or sorted(order) != list(range(problem.num_classes)):
        raise EvaluationError(
            f"reference run for seed {seed} has no usable class order"
        )
    return ReferenceRun(seed, tuple(order), tuple(accuracies))


def load_references(
    private_dir: Path, config: GradingConfig, problem: Problem
) -> dict[int, ReferenceRun]:
    """Read the pass system's run for every evaluation seed.

    Called by ``verify`` before any learner process starts, so a missing
    reference costs no compute.

    Args:
        private_dir: The private input directory; runs are read from
            ``reference/<pass_system>/seed<N>.json`` inside it.
        config: Supplies the seeds and the pass system's name.
        problem: The evaluated problem.

    Returns:
        One validated reference run per evaluation seed.

    Raises:
        EvaluationError: A file is missing, is not JSON, or fails validation.
    """
    runs: dict[int, ReferenceRun] = {}
    for seed in config.seeds:
        path = private_dir / "reference" / config.pass_system / f"seed{seed}.json"
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise EvaluationError(
                f"cannot read reference run {path}: {error}"
            ) from error
        runs[seed] = parse_reference(record, seed, problem)
    return runs


def require_private_data(private_dir: Path) -> Path:
    """Locate the private CIFAR-100 directory and require both splits.

    Args:
        private_dir: The private input directory.

    Returns:
        The ``cifar-100-python`` directory holding ``train`` and the private
        ``test`` half.

    Raises:
        EvaluationError: A split file is missing.
    """
    root = private_dir / "data" / "cifar-100-python"
    for name in ("train", "test"):
        if not (root / name).is_file():
            raise EvaluationError(f"private data file {root / name} is missing")
    return root


def pass_mark(
    references: Mapping[int, ReferenceRun], config: GradingConfig
) -> PassMark:
    """Compute ``A_pass`` from the pass system's stored runs.

    Called by ``verify`` before any learner process starts.

    Args:
        references: The stored run of every evaluation seed.
        config: Supplies the late-increment boundary.

    Returns:
        ``A_pass`` in percent and each seed's late mean.

    Raises:
        EvaluationError: ``A_pass`` is not strictly between 0 and 100, so no
            submission could miss it or none could reach it, or
            ``pass_margin`` is not below ``A_pass``, so every submission
            would reach it.
    """
    curves = {seed: run.test_accuracy for seed, run in references.items()}
    try:
        by_seed = scoring.seed_late_means(curves, config.late_start)
        accuracy = scoring.late_accuracy(curves, config.late_start)
        scoring.check_pass_mark(accuracy)
    except ValueError as error:
        raise EvaluationError(
            f"reference runs of {config.pass_system} are unusable: {error}"
        ) from error
    try:
        scoring.check_pass_margin(accuracy, config.pass_margin)
    except ValueError as error:
        raise EvaluationError(f"config.json: {error}") from error
    return PassMark(accuracy=accuracy, by_seed=by_seed)


@dataclass(frozen=True)
class PrivateInputs:
    """Everything the grader reads from its own side before any check runs.

    Attributes:
        config: The evaluation settings.
        problem: The evaluated problem.
        references: The pass system's stored run per evaluation seed.
        pass_mark: ``A_pass`` and each seed's late mean.
    """

    config: GradingConfig
    problem: Problem
    references: Mapping[int, ReferenceRun]
    pass_mark: PassMark


def load_private_inputs(private_dir: Path, harness_dir: Path) -> PrivateInputs:
    """Load and validate every private input the reward depends on.

    Called by ``verify`` before any compute is spent. The packager can call
    it on the directory it is about to ship, so a bundle the grader would
    refuse is refused when it is built.

    Args:
        private_dir: Directory with ``config.json``, ``reference`` and
            ``data``.
        harness_dir: Directory containing the trusted ``incremental_cifar``.

    Returns:
        The settings, the problem, the reference runs and the pass mark.

    Raises:
        EvaluationError: Any input is missing or invalid, including a
            missing data split.
    """
    config = load_config(private_dir)
    problem = load_problem(harness_dir, config)
    references = load_references(private_dir, config, problem)
    mark = pass_mark(references, config)
    require_private_data(private_dir)
    return PrivateInputs(config, problem, references, mark)
