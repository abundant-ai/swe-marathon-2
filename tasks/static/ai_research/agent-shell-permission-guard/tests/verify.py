"""Run the shell guard verifier in its clean, offline container."""

import argparse
import json
import os
import signal
import stat
import sys
import tempfile
from dataclasses import replace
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
from verifier.scoring import aggregate_results


def trusted_directory(path: Path) -> None:
    """Close a runner-created log directory before any candidate process can run."""
    path.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        information = os.fstat(descriptor)
        if not stat.S_ISDIR(information.st_mode):
            raise EvaluationError("Protected output is not a directory")
        os.fchown(descriptor, 0, 0)
        os.fchmod(descriptor, 0o700)
    finally:
        os.close(descriptor)


def remove_rewards(logs: Path) -> None:
    """Remove both recognized reward formats so an error cannot leave stale credit."""
    for name in ("reward.txt", "reward.json"):
        path = logs / name
        try:
            if path.is_dir() and not path.is_symlink():
                raise EvaluationError("Reward path unexpectedly names a directory")
            path.unlink(missing_ok=True)
        except OSError as error:
            raise EvaluationError("Cannot remove stale reward output") from error


def write_output(path: Path, value: Any, is_json: bool = True) -> None:
    """Atomically publish a bounded root-owned result in a protected directory."""
    text = (
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2)
        + "\n"
        if is_json
        else str(value) + "\n"
    )
    descriptor, temporary = tempfile.mkstemp(prefix=".output-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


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


def verify(context: VerificationContext) -> VerificationResult:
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
        write_output(context.logs_root / "metrics.json", metrics)
        return VerificationResult(False, tuple(checks), {"reward": 0.0})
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
    write_output(context.logs_root / "metrics.json", metrics)
    return VerificationResult(reward == 1.0, tuple(checks), {"reward": reward})


def expired(signum: int, frame: Any) -> None:
    """Invalidate a verifier deadline, never converting unexecuted work to zeros."""
    raise EvaluationError("Verifier deadline expired before complete accounting")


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
    metadata = platform_metadata()
    print(
        json.dumps({"verifier_infrastructure": metadata}, sort_keys=True),
        file=sys.stderr,
        flush=True,
    )
    logs = Path("/logs/verifier")
    trusted_directory(logs)
    trusted_directory(Path("/logs/artifacts"))
    remove_rewards(logs)
    write_output(logs / "infrastructure.json", metadata)
    work = Path("/work/run")
    context = VerificationContext(
        tests_root, Path("/var/lib/guard-handoff"), work, logs
    )
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(context.outer_timeout_sec)
    try:
        require_platform_metadata(metadata)
        package_stage(tests_root)
        configured_parent = parse_json(
            (tests_root / "package-stage.json").read_bytes()
        )["delegated_cgroup_parent"]
        if configured_parent is not None:
            context = replace(context, cgroup_root=Path(configured_parent))
        with owned_cgroup_root(context.cgroup_root) as owned:
            result = verify(replace(context, cgroup_root=owned))
        write_output(
            logs / "checks.json",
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
        write_output(logs / "reward.txt", result.metrics["reward"], is_json=False)
        return 0
    except Exception as error:  # noqa: BLE001 - all infrastructure failures must remove rewards.
        remove_rewards(logs)
        write_output(
            logs / "metrics.json",
            {
                "valid": False,
                "infrastructure_error": type(error).__name__,
                "detail": str(error)[:1000],
            },
        )
        print(
            f"Verification could not establish a valid result: {type(error).__name__}",
            file=sys.stderr,
        )
        return 1
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    raise SystemExit(main())
