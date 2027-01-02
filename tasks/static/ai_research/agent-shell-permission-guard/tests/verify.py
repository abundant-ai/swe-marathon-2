"""Run the shell guard verifier in its clean, offline container."""

import argparse
import json
import os
import secrets
import signal
import stat
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifier.artifact import reconstruct_source
from verifier.cgroups import check_cpu_quota, owned_cgroup_root
from verifier.contracts import (
    CandidateError,
    CheckResult,
    EvaluationError,
    VerificationContext,
    VerificationResult,
)
from verifier.corpus import Corpus, parse_json
from verifier.platform import platform_metadata, require_platform_metadata
from verifier.runner import parallel_sessions
from verifier.sandbox import (
    check_build_boundary,
    check_runtime_boundary,
    freeze_install,
    mounted_build_volume,
    run_build,
    unmount_build_volume,
)
from verifier.scoring import aggregate_results, source_failure_report


@dataclass(frozen=True)
class ScoredVerificationResult(VerificationResult):
    """Hold aggregate counts in memory until isolation cleanup succeeds."""

    raw_score: dict[str, Any]
    details: dict[str, Any]


LOGS_ROOT = Path("/logs")
LOG_OWNER_UID = 0
# The verifier process owns one rollback descriptor until exit. A repeated
# in-process grade replaces it after binding and invalidating its own output.
_retained_rollback_fd: int | None = None


@contextmanager
def log_directory(name: Path | str, parent: int | None = None) -> Iterator[int]:
    """Open an image/runner-owned directory without following its final component."""
    descriptor = os.open(
        name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
    )
    try:
        information = os.fstat(descriptor)
        if not stat.S_ISDIR(information.st_mode) or information.st_uid != LOG_OWNER_UID:
            raise EvaluationError("Untrusted log directory owner or type")
        if parent is None and information.st_mode & 0o022:
            raise EvaluationError("Untrusted write access to log parent")
        yield descriptor
    except BaseException as original:
        try:
            os.close(descriptor)
        except BaseException as close_error:  # noqa: BLE001 - preserve the original interruption.
            original.add_note(f"Log directory close reported {close_error!r}")
        raise
    else:
        os.close(descriptor)


def require_log_binding(parent: int, name: str, child: int) -> None:
    """Verify that the runner-facing path still designates the two open directories."""
    if not os.path.samestat(
        os.stat(LOGS_ROOT, follow_symlinks=False), os.fstat(parent)
    ):
        raise EvaluationError("Runner log parent changed")
    if not os.path.samestat(
        os.stat(name, dir_fd=parent, follow_symlinks=False), os.fstat(child)
    ):
        raise EvaluationError("Runner log directory changed")


def harden_directory(descriptor: int) -> None:
    os.fchown(descriptor, 0, 0)
    os.fchmod(descriptor, 0o700)


def remove_rewards(logs: int) -> None:
    """Invalidate every published score, even if one stale path cannot be removed."""
    failure = None
    for name in ("reward.txt", "reward.json", "score_raw.json"):
        try:
            os.unlink(name, dir_fd=logs)
        except FileNotFoundError:
            continue
        except OSError as error:
            failure = error
    if failure is not None:
        raise EvaluationError("Cannot remove stale score output") from failure


def write_output(logs: int, name: str, value: Any, is_json: bool = True) -> None:
    """Atomically publish a bounded root-owned result in a protected directory."""
    text = (
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2)
        + "\n"
        if is_json
        else str(value) + "\n"
    )
    temporary = ".output-" + secrets.token_hex(16)
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=logs,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=logs, dst_dir_fd=logs)
    finally:
        try:
            os.unlink(temporary, dir_fd=logs)
        except FileNotFoundError:
            pass


def package_stage(tests_root: Path) -> str:
    """Read the build-time stage; a submitted environment cannot choose it."""
    try:
        configuration = parse_json((tests_root / "package-stage.json").read_bytes())
    except OSError as error:
        raise EvaluationError("This image has no bound package stage") from error
    if (
        not isinstance(configuration, dict)
        or set(configuration) != {"stage", "corpus_sha256", "delegated_cgroup_parent"}
        or configuration.get("stage")
        not in ("gold_validated", "ready_for_platform_baselines")
    ):
        raise EvaluationError("Malformed trusted package stage")
    parent = configuration["delegated_cgroup_parent"]
    if parent is not None and (
        not isinstance(parent, str)
        or not parent.startswith("/")
        or ".." in Path(parent).parts
        or "\x00" in parent
    ):
        raise EvaluationError("Malformed trusted platform cgroup configuration")
    return configuration["stage"]


def corpus_for_image(tests_root: Path) -> Corpus:
    """Require the staged corpus digest to equal the package's independent evidence binding."""
    stage = package_stage(tests_root)
    corpus = Corpus(tests_root / "private", stage=stage)
    configuration = parse_json((tests_root / "package-stage.json").read_bytes())
    if (
        configuration["corpus_sha256"]
        != corpus.manifest["validation"]["content_sha256"]
    ):
        raise EvaluationError("Image stage refers to a different frozen corpus")
    return corpus


def verify(context: VerificationContext) -> ScoredVerificationResult:
    """Check trusted prerequisites, build source and aggregate every planned conversation.

    Candidate faults produce a valid result with fixed denominators. Missing
    transferred inputs, failed isolation, corrupt truth and interrupted grading
    raise EvaluationError and must leave no reward file.
    """
    if os.geteuid() != 0:
        raise EvaluationError("Separate verification requires root for isolation")
    cpus = tuple(sorted(os.sched_getaffinity(0)))[: context.workers]
    if len(cpus) != context.workers:
        raise EvaluationError(
            "Fewer CPU cores are available than the declared allocation"
        )
    check_cpu_quota(context.workers, context.cgroup_root)
    corpus = corpus_for_image(context.tests_root)
    corpus_metrics = corpus.validate(context.workers, context.outer_timeout_sec)
    checks: list[CheckResult] = [
        CheckResult(
            "trusted-corpus",
            "passed",
            "Frozen input hashes, fixed populations and capacity checks passed",
            {"graded_requests": float(corpus_metrics["graded_count"])},
        )
    ]
    context.work_root.mkdir(mode=0o700)
    (context.work_root / "jails").mkdir(mode=0o700)
    boundary = check_runtime_boundary(context, cpus[0])
    checks.append(
        CheckResult(
            "runtime-boundary",
            "passed",
            "The exact launcher denied every required boundary diagnostic",
            {"denials": float(len(boundary))},
        )
    )
    build_boundary = check_build_boundary(context, cpus[0])
    checks.append(
        CheckResult(
            "build-boundary",
            "passed",
            "Trusted Rust and Python sources built, installed and ran through the exact launcher",
            {"toolchains": float(len(build_boundary))},
        )
    )
    metrics: dict[str, Any] = {
        "valid": True,
        "corpus": corpus_metrics,
        "boundary": boundary,
        "build_boundary": build_boundary,
        "package_stage": package_stage(context.tests_root),
    }
    build_tree: Path | None = None
    try:
        build_tree = mounted_build_volume(context.work_root)
        metrics["handoff"] = reconstruct_source(context.artifact_root, build_tree)
        checks.append(
            CheckResult(
                "source-handoff",
                "passed",
                "Archive contents, paths, hashes and modes match the collection manifest",
                {},
            )
        )
        metrics["build"] = run_build(build_tree, context, cpus[0])
        checks.append(
            CheckResult(
                "offline-build",
                "passed",
                "The source built under the unprivileged bounded build identity",
                {"elapsed_sec": float(metrics["build"]["elapsed_sec"])},
            )
        )
        install_tree = context.work_root / "installed"
        metrics["installation"] = freeze_install(build_tree, install_tree)
    except CandidateError as error:
        metrics.update(
            {"reward_p1": 0.0, "reward_p0.5": 0.0, "candidate_failure": str(error)}
        )
        checks.append(CheckResult("source-build", "failed", str(error), {}))
        raw_score = source_failure_report(
            corpus.families,
            corpus.manifest["control_counts"],
            corpus_metrics["constant_baselines"]["cells"],
        )
        return ScoredVerificationResult(
            False, tuple(checks), {"reward": 0.0}, raw_score, metrics
        )
    finally:
        if build_tree is not None:
            unmount_build_volume(build_tree)
    results = parallel_sessions(corpus, install_tree, context, cpus)
    scoring = aggregate_results(
        results,
        corpus.families,
        corpus.manifest["control_policy"],
        corpus.manifest["control_counts"],
    )
    raw_score = scoring.pop("raw_score_report")
    metrics.update(scoring)
    reward = float(scoring["reward_p1"])
    checks.append(
        CheckResult(
            "guard-behavior",
            "passed" if reward == 1.0 else "failed",
            "Every planned graded request retained its original family denominator",
            {"reward": reward},
        )
    )
    return ScoredVerificationResult(
        reward == 1.0, tuple(checks), {"reward": reward}, raw_score, metrics
    )


def expired(signum: int, frame: Any) -> None:
    """Invalidate a verifier deadline, never converting unexecuted work to zeros."""
    raise EvaluationError("Verifier deadline expired before complete accounting")


@contextmanager
def score_transaction(logs: int) -> Iterator[int]:
    """Roll back an incomplete grade on ordinary errors and catchable interruptions."""
    global _retained_rollback_fd
    complete = False
    rollback = logs
    try:
        remove_rewards(logs)
        rollback = os.dup(logs)
        previous = _retained_rollback_fd
        _retained_rollback_fd = rollback
        if previous is not None:
            os.close(previous)
        yield rollback
        complete = True
    finally:
        if not complete:
            original = sys.exception()
            try:
                try:
                    signal.alarm(0)
                finally:
                    remove_rewards(rollback)
            except BaseException as cleanup_error:
                if original is None:
                    raise
                original.add_note(f"Score rollback reported {cleanup_error!r}")


def grade_and_publish(tests_root: Path, parent: int, logs: int) -> None:
    """Publish through the bound verifier directory after candidate isolation ends."""
    with log_directory("artifacts", parent) as artifacts:
        require_log_binding(parent, "artifacts", artifacts)
        harden_directory(artifacts)
    metadata = platform_metadata()
    print(
        json.dumps({"verifier_infrastructure": metadata}, sort_keys=True),
        file=sys.stderr,
        flush=True,
    )
    write_output(logs, "infrastructure.json", metadata)
    context = VerificationContext(
        tests_root,
        Path("/var/lib/guard-handoff"),
        Path("/work/run"),
        LOGS_ROOT / "verifier",
    )
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(context.outer_timeout_sec)
    require_platform_metadata(metadata)
    package_stage(tests_root)
    configured_parent = parse_json((tests_root / "package-stage.json").read_bytes())[
        "delegated_cgroup_parent"
    ]
    if configured_parent is not None:
        context = replace(context, cgroup_root=Path(configured_parent))
    with owned_cgroup_root(context.cgroup_root) as owned:
        result = verify(replace(context, cgroup_root=owned))
    require_log_binding(parent, "verifier", logs)
    write_output(logs, "metrics.json", result.details)
    write_output(
        logs,
        "checks.json",
        [
            {
                "requirement": item.requirement,
                "status": item.status,
                "explanation": item.explanation,
                "measurements": dict(item.measurements),
            }
            for item in result.checks
        ],
    )
    write_output(logs, "score_raw.json", result.raw_score)
    require_log_binding(parent, "verifier", logs)
    write_output(logs, "reward.txt", result.metrics["reward"], is_json=False)
    signal.alarm(0)
    require_log_binding(parent, "verifier", logs)


def main() -> int:
    """Validate an image during construction or run it with protected result publication."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--validate-corpus", action="store_true")
    arguments = parser.parse_args()
    tests_root = Path(__file__).resolve().parent
    if arguments.validate_corpus:
        corpus = corpus_for_image(tests_root)
        print(json.dumps(corpus.validate(), sort_keys=True))
        return 0
    try:
        with ExitStack() as directories:
            parent = directories.enter_context(log_directory(LOGS_ROOT))
            logs = directories.enter_context(log_directory("verifier", parent))
            require_log_binding(parent, "verifier", logs)
            hardened = False
            try:
                # Release the ordinary handles inside the transaction. The
                # independent rollback handle survives even a consuming close error.
                with score_transaction(logs) as rollback, directories.pop_all():
                    harden_directory(logs)
                    hardened = True
                    grade_and_publish(tests_root, parent, logs)
            except Exception as error:
                if hardened:
                    write_output(
                        rollback,
                        "metrics.json",
                        {
                            "valid": False,
                            "infrastructure_error": type(error).__name__,
                            "detail": str(error)[:1000],
                            **(
                                {"cleanup_notes": error.__notes__}
                                if getattr(error, "__notes__", None)
                                else {}
                            ),
                        },
                    )
                raise
        return 0
    except Exception as error:  # noqa: BLE001 - a trusted path or grading failure invalidates the trial.
        print(
            f"Verification could not establish a valid result: {type(error).__name__}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
