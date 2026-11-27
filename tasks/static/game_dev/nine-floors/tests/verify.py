"""Private entry point for a fresh, offline replay and two-stage visual assessment."""

import json
import os
import shutil
import signal
import sys
import tempfile
import time
from dataclasses import asdict, replace
from pathlib import Path

# Read no Python from the submitted directory in this privileged process.
sys.path.insert(0, "/tests")
sys.path.insert(0, "/tests/upstream")
from expedition import state as schema

sys.modules["craftax.craftax.craftax_state"] = schema
from verifier.contracts import (
    WEIGHTS,
    VerificationContext,
    VerificationResult,
)
from verifier.session import CandidateError, Session
from verifier.test_accuracy import collect_replays, test_compiled, test_replay
from verifier.test_gameplay import test_gameplay


def verify(context: VerificationContext) -> VerificationResult:
    """Collect registered player observations, preserving fixed component denominators.

    Args:
        context: Private results directory and scenario seed.

    Returns:
        All checked dimensions and their weighted score. Infrastructure failures raise.
    """
    context.output.mkdir(parents=True, exist_ok=True)
    try:
        with Session(context.output) as player:
            observations, samples, scenes = collect_replays(context, player)
        context = replace(
            context, observations=observations, samples=samples, scenes=scenes
        )
    except CandidateError as exc:
        context = replace(context, unavailable=str(exc))
    registry = {key: test_replay for key in WEIGHTS}
    registry.update(compiled=test_compiled, gameplay=test_gameplay)
    checks = [
        grade(replace(context, requirement=key)) for key, grade in registry.items()
    ]
    if len(checks) != len(WEIGHTS) or {r.requirement for r in checks} != set(WEIGHTS):
        raise RuntimeError("requirement registry mismatch")
    score = sum(WEIGHTS[r.requirement] * r.score for r in checks)
    return VerificationResult(
        all(r.status == "passed" for r in checks),
        tuple(checks),
        {"reward": round(score, 8)},
    )


def close_player_processes() -> None:
    """End processes of the dedicated submission UID before publishing any evidence.

    Raises:
        RuntimeError: A player process survives cleanup and publishing would expose results.
    """
    for _ in range(40):
        running = []
        for path in Path("/proc").glob("[0-9]*/status"):
            try:
                fields = dict(
                    line.split(":", 1)
                    for line in path.read_text().splitlines()
                    if ":" in line
                )
                if (
                    int(fields["Uid"].split()[0]) == 11001
                    and fields["State"].strip()[0] != "Z"
                ):
                    os.kill(int(path.parent.name), signal.SIGKILL)
                    running.append(path.parent.name)
            except (FileNotFoundError, ProcessLookupError):
                continue
        if not running:
            return
        time.sleep(0.1)
    raise RuntimeError("Player UID is still active, withholding score publication")


def publish(source: Path, output: Path) -> None:
    """Publish completed native-storage evidence after all submission processes exit.

    Args:
        source: Private directory on the verifier's native filesystem.
        output: Harbor's artifact mount, which can use different permission semantics.
    """
    close_player_processes()
    for name in ("reward.txt", "reward.json"):
        (output / name).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix=".publishing-", dir=output) as work:
        stage = Path(work)
        for item in sorted(source.iterdir(), key=lambda p: p.name == "reward.txt"):
            pending = stage / item.name
            target = output / item.name
            if item.is_dir():
                shutil.copytree(item, pending)
            else:
                shutil.copy2(item, pending)
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            os.replace(pending, target)


if __name__ == "__main__":
    output = Path("/logs/verifier")
    with tempfile.TemporaryDirectory(
        prefix="nine-floors-private-", dir="/var/tmp"
    ) as work:
        private = Path(work)
        try:
            result = verify(VerificationContext(private))
            (private / "results.json").write_text(json.dumps(asdict(result), indent=2))
            (private / "reward.txt").write_text(f"{result.metrics['reward']:.8f}\n")
        finally:
            publish(private, output)
