"""Play the private sessions on the delivered game and score each family."""

import gzip
import json
from pathlib import Path

import numpy as np
from PIL import Image

from .compare import judge
from .contracts import (
    FAMILIES,
    CheckResult,
    EvaluationError,
    Outcome,
    VerificationContext,
)
from .sandbox import Player, PlayerFailure

FRAME = (208, 176, 3)
FRAME_BYTES = FRAME[0] * FRAME[1] * FRAME[2]


def load_suite(
    recorded: Path,
) -> tuple[list[dict], list[list[dict]], np.lib.npyio.NpzFile]:
    """Read the private sessions and the original's recorded results.

    Args:
        recorded: Directory written when the image was built.

    Returns:
        Sessions, per-call expected results, and the archive of expected frames.

    Raises:
        EvaluationError: The recording is missing or inconsistent.
    """
    try:
        with gzip.open(recorded / "cases.json.gz", "rt") as handle:
            sessions = json.load(handle)
        with gzip.open(recorded / "expected.json.gz", "rt") as handle:
            expected = json.load(handle)
        frames = np.load(recorded / "frames.npz")
    except (OSError, ValueError) as exc:
        raise EvaluationError("the recorded sessions could not be read") from exc
    if (
        not sessions
        or len(sessions) != len(expected)
        or len(frames.files) != len(sessions)
    ):
        raise EvaluationError("the recorded sessions are inconsistent")
    if {s["family"] for s in sessions} - set(FAMILIES):
        raise EvaluationError("a recorded session has an unknown family")
    return sessions, expected, frames


def save_evidence(
    output: Path, name: str, call: int, want: np.ndarray, got: np.ndarray
) -> str:
    """Save the original's frame, the delivered frame and their difference side by side.

    Args:
        output: Results directory.
        name: Session name.
        call: Index of the mismatching call.
        want: The original's frame.
        got: The delivered game's frame.

    Returns:
        The image's path relative to the results directory.
    """
    folder = output / "frames"
    folder.mkdir(exist_ok=True)
    gap = np.abs(want.astype(np.int16) - got.astype(np.int16)).astype(np.uint8)
    sheet = np.concatenate(
        [want, got, np.minimum(gap * 4, 255).astype(np.uint8)], axis=1
    )
    relative = Path("frames") / f"{name}-call{call:04d}.png"
    Image.fromarray(sheet).save(output / relative)
    return str(relative)


def collect(context: VerificationContext) -> tuple[Outcome, ...]:
    """Run every private session on the delivered game.

    Args:
        context: Paths and settings of this evaluation.

    Returns:
        One outcome per session, in suite order.

    Raises:
        EvaluationError: The recording is unusable or the sandbox failed.
    """
    sessions, expected, recorded_frames = load_suite(context.recorded)
    settings = context.settings
    scratch = Path("/work")
    log = context.output / "player.log"
    outcomes: list[Outcome] = []
    player: Player | None = None
    starts = 0
    saved = 0
    reason_unavailable = ""
    for index, session in enumerate(sessions):
        family, name = session["family"], session["name"]
        if reason_unavailable:
            outcomes.append(Outcome(family, name, False, reason_unavailable))
            continue
        if player is None:
            if starts > settings.restarts:
                reason_unavailable = "the game stopped answering too many times"
                outcomes.append(Outcome(family, name, False, reason_unavailable))
                continue
            starts += 1
            try:
                player = Player(
                    context.game, context.runner, scratch, log, settings.start_seconds
                )
            except PlayerFailure as exc:
                player = None
                reason_unavailable = f"the game could not be started: {exc}"
                outcomes.append(Outcome(family, name, False, reason_unavailable))
                continue
            if not player.ready:
                reason_unavailable = f"the game could not be imported: {player.problem}"
                player.stop()
                player = None
                outcomes.append(Outcome(family, name, False, reason_unavailable))
                continue
        allowed = settings.session_seconds + settings.call_seconds * len(session["ops"])
        try:
            results, payload = player.ask(session["levels"], session["ops"], allowed)
        except PlayerFailure as exc:
            player = None
            outcomes.append(Outcome(family, name, False, f"session abandoned: {exc}"))
            continue
        usable = len(payload) % FRAME_BYTES == 0
        frames = (
            np.frombuffer(payload, dtype=np.uint8).reshape((-1, *FRAME))
            if usable
            else np.zeros((0, *FRAME), np.uint8)
        )
        want_frames = recorded_frames[f"s{index}"]
        passed, reason, call = judge(
            expected[index], want_frames, results, frames, settings
        )
        evidence = ""
        if (
            not passed
            and reason.startswith("frame differs")
            and saved < settings.evidence_frames
        ):
            want = expected[index][call]["frame"]
            got = results[call]["frame"]
            evidence = save_evidence(
                context.output, name, call, want_frames[want], frames[got]
            )
            saved += 1
        outcomes.append(Outcome(family, name, passed, reason, call, evidence))
    if player is not None:
        player.stop()
    return tuple(outcomes)


def test_requirement(context: VerificationContext) -> CheckResult:
    """Score one family from the collected outcomes.

    Args:
        context: The family under test and all session outcomes.

    Returns:
        The share of that family's sessions that matched the original.
    """
    mine = [o for o in context.outcomes if o.family == context.requirement]
    if not mine:
        return CheckResult(
            context.requirement, "skipped", "no sessions in this family", 0.0
        )
    matched = sum(o.passed for o in mine)
    return CheckResult(
        context.requirement,
        "passed" if matched == len(mine) else "failed",
        f"{matched} of {len(mine)} sessions matched",
        matched / len(mine),
    )
