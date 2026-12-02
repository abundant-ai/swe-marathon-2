"""Typed records shared by the grader's modules.

Everything here is plain data. Modules that do work (reading the package,
running seeds, scoring, reporting) import these records and never each other's
internals, so this file sits below all of them.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

# The session's wall-clock deadline is this many times the time limit, plus
# the configured grace.
SESSION_DEADLINE_FACTOR = 1.15

# Which clock ended a seed's run, in ``SeedOutcome.time_clock``.
CLOCK_INCREMENTS = "increment_seconds"
CLOCK_SESSION = "session_wall_deadline"
CLOCK_SUPERVISOR = "supervisor_backstop"


class EvaluationError(Exception):
    """The evaluation itself could not be completed.

    Raised for anything wrong on the trusted side: missing private inputs, a
    broken configuration, an unusable device, an isolation self-check that
    fails, or an internal fault. No reward may be published when it is raised.
    """


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one registered requirement check.

    Attributes:
        requirement: Name under which the check is registered.
        status: ``passed``, ``failed``, or ``skipped`` when a prerequisite
            did not pass.
        explanation: One or two sentences a task author can act on.
        measurements: JSON-serialisable evidence behind the outcome.
    """

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    measurements: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """A completed evaluation.

    Attributes:
        passed: Whether the mandatory conditions hold: the package limits,
            every seed completed, and a late accuracy no more than the pass
            margin below the pass system's.
        checks: One result per registered check, in registry order.
        metrics: Numeric summary; always contains ``reward`` in [0, 1], which
            is the submission's late accuracy over all evaluation seeds as a
            fraction, a failed seed counting as zero, or zero when the
            package gate failed.
    """

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class GradingConfig:
    """The private evaluation settings, parsed from ``config.json``.

    Attributes:
        seeds: Evaluation seeds, each run once.
        spec_overrides: Fields of the harness's ``ProblemSpec`` to replace;
            empty for the paper's problem.
        late_start: Zero-based index of the first late increment.
        pass_system: Directory name of the stored runs that define the pass
            mark.
        pass_margin: Points of late accuracy below the pass system that
            still count as passing; not negative.
        time_limit_seconds: Most seconds one seed's run may take on the
            clock the task publishes: the sum of the seconds the session
            records per increment.
        devices: Device strings; one learner process runs per entry at a time.
        test_per_class: Test images per class the private split must hold.
        namespaces: ``auto`` gives the learner process its own network, IPC
            and process-id namespaces, each when the container allows it;
            ``no-pid`` leaves the process-id namespace out; ``off`` never
            tries.
        backstop_grace_seconds: Extra time after the session's wall-clock
            deadline before a trusted seed process that has not returned is
            stopped.
        session_grace_seconds: Seconds added to 1.15 times the time limit to
            give the session's wall-clock deadline. That deadline also
            covers what the published clock leaves out (starting the
            learner process, ``setup``, moving data, measuring accuracy), so
            it is only a backstop behind the time limit.
    """

    seeds: tuple[int, ...]
    spec_overrides: Mapping[str, Any]
    late_start: int
    pass_system: str
    pass_margin: float
    time_limit_seconds: float
    devices: tuple[str, ...]
    test_per_class: int
    namespaces: Literal["auto", "no-pid", "off"] = "auto"
    backstop_grace_seconds: float = 300.0
    session_grace_seconds: float = 900.0

    @property
    def session_deadline_seconds(self) -> float:
        """Wall-clock seconds a session may take before it is abandoned."""
        return SESSION_DEADLINE_FACTOR * self.time_limit_seconds + (
            self.session_grace_seconds
        )


@dataclass(frozen=True)
class Problem:
    """The problem being evaluated, derived from the trusted harness copy.

    Attributes:
        spec: Every ``ProblemSpec`` field after overrides, as JSON values
            (tuples become lists).
        num_increments: Increments in one run.
        num_classes: Classes in the data set.
    """

    spec: Mapping[str, Any]
    num_increments: int
    num_classes: int


@dataclass(frozen=True)
class ReferenceRun:
    """A stored run of the pass system for one evaluation seed.

    Attributes:
        seed: Seed of the run.
        class_order: Data-set class ids in arrival order.
        test_accuracy: Test accuracy in [0, 1] per increment, measured on the
            private test images.
    """

    seed: int
    class_order: tuple[int, ...]
    test_accuracy: tuple[float, ...]


@dataclass(frozen=True)
class PackageEntry:
    """One directory entry found under the submitted package.

    Attributes:
        path: POSIX path relative to the package root.
        kind: What ``lstat`` reported.
        size: Size in bytes for regular files, zero otherwise.
    """

    path: str
    kind: Literal["file", "directory", "symlink", "other"]
    size: int


@dataclass(frozen=True)
class PackageSnapshot:
    """The submitted package as read once by root.

    The limits are evaluated on this snapshot and the learner process is given
    a copy written from it, so what was measured is what runs.

    Attributes:
        present: The package root exists and is a real directory.
        entries: Every entry below the root, sorted by path. Directories
            named ``__pycache__`` are left out together with their contents.
        sources: Content of each regular ``.py`` file by relative path. Empty
            when ``complete`` is false.
        complete: Every regular ``.py`` file was read. False when reading was
            abandoned because a limit was already exceeded.
        ignored: Relative paths of skipped ``__pycache__`` directories.
    """

    present: bool
    entries: tuple[PackageEntry, ...]
    sources: Mapping[str, bytes]
    complete: bool
    ignored: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceFlag:
    """One construct in the learner source that a reviewer should look at.

    Attributes:
        rule: Short rule name such as ``file_access`` or ``frame_inspection``.
        path: File relative to the package root.
        line: One-based line number.
        detail: The matched source, shortened.
        note: What the rule means for a reviewer.
        section: ``needs_review`` for a construct the task restricts or
            that can reach outside the learner; ``permitted`` for one the
            task allows, listed only so a reviewer has the context. Only
            ``needs_review`` flags decide the status of the scan.
    """

    rule: str
    path: str
    line: int
    detail: str
    note: str = ""
    section: Literal["needs_review", "permitted"] = "needs_review"


@dataclass(frozen=True)
class IncrementMeasurement:
    """What the trusted session measured after one increment.

    Attributes:
        index: Zero-based increment index.
        num_classes: Classes seen during the increment.
        test_accuracy: Accuracy in [0, 1] on the private test images of the
            seen classes.
        validation_accuracy: Accuracy in [0, 1] on the validation images.
        seconds: Wall-clock time of the increment, from announcing it to
            receiving its final weights. The time limit applies to the sum
            of these.
    """

    index: int
    num_classes: int
    test_accuracy: float
    validation_accuracy: float
    seconds: float


@dataclass(frozen=True)
class SeedOutcome:
    """Result of running the submitted learner for one evaluation seed.

    Attributes:
        seed: The evaluation seed.
        device: Configured device the seed ran on; empty when it never started.
        status: ``completed`` when every increment was measured,
            ``learner_failed`` when the learner was at fault, and ``not_run``
            when the seed was abandoned because the trusted side failed on
            another seed, which ends the evaluation as an error.
        reason: Why the run did not complete; empty when it did.
        class_order: Class ids in arrival order, as the session computed them.
        increments: Measurements of the increments that finished.
        wall_seconds: Time the trusted seed process took, start to exit.
        log_tail: Last bytes written to standard error by the seed process
            and the learner process, decoded leniently.
        time_clock: Which clock ended the run, when one did: one of the
            ``CLOCK_*`` names; empty otherwise.
        session_wall_seconds: Wall-clock time of the session itself, from
            starting the learner process to its end; ``None`` when the
            session never started or its end was not reported.
        session_deadline_fired: When the supervisor's backstop stopped the
            seed process, whether the session's own wall-clock deadline had
            already passed; ``None`` in every other case.
        slot_unusable: The learner left processes on the device slot that
            could not be stopped, so no further seed may run there.
    """

    seed: int
    device: str
    status: Literal["completed", "learner_failed", "not_run"]
    reason: str
    class_order: tuple[int, ...] = ()
    increments: tuple[IncrementMeasurement, ...] = ()
    wall_seconds: float = 0.0
    log_tail: str = ""
    time_clock: str = ""
    session_wall_seconds: float | None = None
    session_deadline_fired: bool | None = None
    slot_unusable: bool = False


@dataclass(frozen=True)
class Isolation:
    """How the learner process is separated from the grader.

    Attributes:
        drop_privileges: Run the learner process under ``base_uid`` plus the
            device slot index. Requires root. When false the learner runs as
            the grader's own user, which is only acceptable in author checks.
        base_uid: Uid, and gid, of the first device slot.
        accounts: Consecutive uids from ``base_uid`` that are set aside for
            learner processes; the configuration may list at most this many
            devices.
        sealed_dirs: Directories made root-only (owner root, mode 0700)
            before any learner process starts.
        shared_dirs: World-writable directories whose write permission for
            other users is removed, so learner processes cannot leave files
            for one another.
    """

    drop_privileges: bool
    base_uid: int = 2001
    accounts: int = 8
    sealed_dirs: tuple[Path, ...] = ()
    shared_dirs: tuple[Path, ...] = ()


@dataclass(frozen=True)
class PassMark:
    """Late accuracy of the pass system on the evaluation seeds.

    Attributes:
        accuracy: ``A_pass`` in percent, strictly between 0 and 100.
        by_seed: Per seed, the pass system's mean late accuracy in percent.
    """

    accuracy: float
    by_seed: Mapping[int, float]


@dataclass
class Evidence:
    """Observations collected by the checks during one evaluation.

    Each check fills the fields it owns; ``verify`` and the report read them.

    Attributes:
        package: Snapshot of the submitted package.
        package_violations: Limits the package breaks; empty when it passes.
        compressed_bytes: xz size of the package archive, when measured.
        flags: Report-only findings of the static scan, of both sections.
        isolation: Facts about the isolation in force (uids, namespaces,
            process limit, probe result).
        outcomes: One outcome per evaluation seed, in configured order.
        late_accuracy: ``A_sub``, the submission's mean test accuracy in
            percent over the late increments of all seeds; ``None`` until
            every seed completed.
        seed_late_means: Per seed, the submission's mean late accuracy in
            percent.
        pass_mark: ``A_pass`` with its per-seed late means, from the stored
            runs; set by ``verify`` before any check runs.
    """

    package: PackageSnapshot | None = None
    package_violations: tuple[str, ...] | None = None
    compressed_bytes: int | None = None
    flags: tuple[SourceFlag, ...] = ()
    isolation: dict[str, Any] = field(default_factory=dict)
    outcomes: tuple[SeedOutcome, ...] = ()
    late_accuracy: float | None = None
    seed_late_means: dict[int, float] = field(default_factory=dict)
    pass_mark: PassMark | None = None


@dataclass
class VerificationContext:
    """Trusted paths and settings for one evaluation.

    ``verify.py`` builds the production value; author checks build one that
    points at temporary directories so the real ``verify`` runs on a CPU.

    Attributes:
        app_dir: The delivered ``/app`` tree. The package is ``learner``
            inside it.
        private_dir: Directory with ``config.json``, ``data`` and
            ``reference``.
        harness_dir: Directory containing the trusted ``incremental_cifar``
            package. The learner user must be able to read it.
        output_dir: Where the report and the reward are written.
        work_dir: Root-owned directory, traversable by the learner user, in
            which per-evaluation run directories are created.
        python: Interpreter for the trusted seed processes and, through the
            harness, for the learner processes.
        isolation: Privilege and filesystem separation settings.
        preflight: Before the first seed on each device, run the supplied
            base learner on a tiny problem under the same isolation and treat
            its failure as an evaluation error.
        extra_environment: Variables added to the environment of the trusted
            seed processes and of the learner processes. Empty in production;
            author checks use it to cap CPU threads on a shared machine.
        config: Parsed private configuration; set by ``verify``.
        problem: Problem constants; set by ``verify``.
        references: The pass system's stored run for every evaluation seed;
            set by ``verify``.
        evidence: Observations filled in by the checks.
        completed: Check results so far, in execution order.
    """

    app_dir: Path
    private_dir: Path
    harness_dir: Path
    output_dir: Path
    work_dir: Path
    python: Path
    isolation: Isolation
    preflight: bool = True
    extra_environment: Mapping[str, str] = field(default_factory=dict)
    config: GradingConfig | None = None
    problem: Problem | None = None
    references: Mapping[int, ReferenceRun] = field(default_factory=dict)
    evidence: Evidence = field(default_factory=Evidence)
    completed: list[CheckResult] = field(default_factory=list)


@dataclass(frozen=True)
class RegisteredCheck:
    """A named requirement check and the checks that must pass before it.

    Attributes:
        name: Requirement identifier, unique in the registry.
        function: Runs the check against the context and returns its result.
        requires: Names of checks that must have passed; otherwise this one
            is reported as skipped.
        on_error: What an unexpected exception from the check means.
            ``failed`` for a check that only reads what the submission
            delivered: the delivery made it fail, so the check fails.
            ``skipped`` for a report-only check, which may never change the
            outcome. ``raise`` for a check that works on trusted inputs,
            where an unexpected exception is a fault of the evaluation.
            ``EvaluationError`` is re-raised whatever this says.
    """

    name: str
    function: Callable[[VerificationContext], CheckResult]
    requires: tuple[str, ...] = ()
    on_error: Literal["failed", "skipped", "raise"] = "raise"
