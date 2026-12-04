"""Play back the delivered demonstrations and reproduce both routes in fresh native matches."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path

from pydantic_ai import Agent
from verifier.application.controller import Room, private_room
from verifier.application.lobby import AdmissionRefused, prepare, ready_room
from verifier.application.media import Capture
from verifier.application.recordings import UnreadableRecording, sample_movie
from verifier.application.replay_clock import replay_duration
from verifier.application.review import exercise, review_evidence
from verifier.context import VerificationContext
from verifier.judging.sequence import review_sequence
from verifier.judging.visual import VisualDecision
from verifier.scoring import CheckResult

ROUTES = {
    "bag": "Two squads are still playing when a player with two weapons and spare ammunition "
    "is eliminated. Two living players beside the same bag try for its last item. Compare both "
    "inventories. A player with both slots occupied replaces one held weapon with one from the bag. "
    "Walking away closes the list. A player who returns can take what remains.",
    "survivor": "The first blue contraction passes a recognizable landmark on foot. The map "
    "shows the same crossing. The round ends with one survivor on the winning squad. The living "
    "player sees the win and eats chicken. An eliminated teammate sees that same result in the "
    "lobby. The clients start a new round with empty inventories.",
}


def ordinary_replay(
    room: Room,
    slot: int,
    index: int,
    count: int,
    duration: float | None,
    launch_id: str,
) -> tuple[Capture, ...]:
    """Sample what the public player renders when Unreal starts the supplied replay.

    Args:
        room: Supervisor whose private screen captures cannot be modified by the game.
        slot: Player started with the ordinary engine's demoplay and exit flags.
        index: Number of the submitted replay.
        count: Number of observations to select across the recorded timeline.
        duration: Optional duration from a recognized local replay, used to time capture.
        launch_id: Supervisor-assigned identity for this launch and its log.

    Returns:
        Native frames with elapsed playback time from the supervisor's clock.

    Raises:
        UnreadableRecording: The ordinary player produced no changing playback.
    """
    catalog = room.root / f"ordinary-replay-{index}.json"
    if catalog.exists():
        samples = json.loads(catalog.read_text())
    else:
        started = last_change = time.monotonic()
        samples = []
        ready = None
        seen_bytes = 0
        log = room.root / f"client-{slot}-{launch_id}.log"
        while (
            time.monotonic() - started <= 1800 and time.monotonic() - last_change <= 80
        ):
            if duration is not None and ready is None and log.exists():
                with log.open("rb") as stream:
                    stream.seek(seen_bytes)
                    chunk = stream.read(1024 * 1024)
                    # Keep an overlap if the engine writes half a log line in this pass.
                    seen_bytes = max(seen_bytes, stream.tell() - 300)
                if b"ReplayStreamingReady: playing back replay" in chunk:
                    ready = time.monotonic()
            if (
                duration is not None
                and ready is not None
                and time.monotonic() - ready > duration + 3
            ):
                break
            row = room.send(slot, "frame")
            if not row["running"]:
                break
            if not samples or samples[-1]["sha256"] != row["sha256"]:
                last_change = time.monotonic()
                samples.append(
                    {
                        "ms": round((last_change - started) * 1000),
                        "file": row["relative_path"],
                        "sha256": row["sha256"],
                    }
                )
            time.sleep(2)
        catalog.write_text(json.dumps(samples, indent=2))
    if len(samples) < 2:
        raise UnreadableRecording("The native game showed no changing replay frames.")
    selected = min(count, len(samples))
    frames = []
    for step in range(selected):
        row = samples[round(step * (len(samples) - 1) / max(1, selected - 1))]
        raw = (room.root / row["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise RuntimeError("A private native replay frame changed after capture.")
        frames.append(Capture(f"native-replay-{index}", row["ms"], raw))
    return tuple(frames)


def sample_replay(
    room: Room, source: Path, index: int, count: int = 15
) -> tuple[Capture, ...]:
    """Play a submitted replay in its packaged native game and capture the UE playback timeline.

    Args:
        room: Private playback room with no ongoing multiplayer match.
        source: Contained original replay selected from the delivered files.
        index: Supervisor-assigned recording number, independent of its name.
        count: Target number of observations across this replay.

    Returns:
        Hardware-rendered frames observed at distinct replay times.

    Raises:
        RuntimeError: Native playback or the required recording evidence could not be established.
    """
    slot = 1
    staged = room.root / f"play-{slot}.replay"
    shutil.copyfile(source, staged)
    launch = room.send(slot, "launch")
    try:
        if not launch["observed_build"]:
            return ordinary_replay(
                room, slot, index, count, replay_duration(source), launch["launch_id"]
            )
        start = time.monotonic()
        last_progress = start
        images: list[Capture] = []
        next_capture = 0.0
        while time.monotonic() - last_progress < 75:
            data = room.send(slot, "sample").get("engine") or {}
            t, total = data.get("replay_seconds"), data.get("replay_duration")
            if (
                isinstance(t, (float, int))
                and isinstance(total, (float, int))
                and 0 <= t <= total
                and total > 0
            ):
                if t >= next_capture:
                    row = room.send(slot, "frame")
                    measured = (row.get("engine") or {}).get("replay_seconds")
                    if isinstance(measured, (int, float)):
                        raw = (room.root / row["relative_path"]).read_bytes()
                        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
                            raise RuntimeError(
                                "Recorded native replay frame changed after capture"
                            )
                        images.append(
                            Capture(
                                f"native-replay-{index}", round(measured * 1000), raw
                            )
                        )
                        next_capture = measured + max(0.25, total / count)
                        last_progress = time.monotonic()
                if len(images) >= 2 and t >= total - min(0.35, total * 0.03):
                    return tuple(images)
            if time.monotonic() - start > 1800:
                raise UnreadableRecording(
                    "Native replay exceeds the playtest's available observation budget"
                )
            time.sleep(0.2)
        raise UnreadableRecording(
            "Native replay playback stalled or never opened; check its documented streamer"
        )
    finally:
        room.send(slot, "close")
        staged.unlink()


def submitted_replay(
    context: VerificationContext, source: Path, index: int, count: int = 15
) -> tuple[Capture, ...]:
    """Try the original player's replay when the separate build cannot sample its timeline.

    Args:
        context: Native supervisor, clean game, and private evidence directory.
        source: Original submitted file, outside the gameplay process.
        index: Verifier-assigned recording number.
        count: Target number of playback frames to sample.

    Returns:
        Captured gameplay from the submitted replay.

    Raises:
        UnreadableRecording: Available playback methods could not display the replay.
    """
    room = context.live.room
    try:
        return sample_replay(room, source, index, count)
    except UnreadableRecording:
        if not room.observes_engine:
            raise
    with private_room(
        context.project, context.output / f"ordinary-playback-{index}-{count}"
    ) as original:
        return sample_replay(original, source, index, count)


def recorded_route(
    judge: Agent[None, VisualDecision],
    requirement: str,
    frames: list[Capture],
    proof: Path,
) -> VisualDecision:
    """Check whether a continuous match in the submitted recordings demonstrates the route.

    Args:
        judge: Independent visual reviewer of the original frames.
        requirement: The route's complete set of observable events.
        frames: Decoded frames with supervisor-assigned recording and track IDs.
        proof: Destination for the final decision and its frame index.

    Returns:
        The first complete demonstration, or a decision explaining missing or conflicting evidence.
    """
    recordings: dict[str, list[Capture]] = {}
    for frame in frames:
        recording = frame.actor.partition("-track")[0]
        recordings.setdefault(recording, []).append(frame)
    for index, group in enumerate(recordings.values(), 1):
        audit = (
            proof
            if len(recordings) == 1
            else proof.with_stem(f"{proof.stem}-file-{index}")
        )
        decision = review_sequence(
            judge, requirement, tuple(group), (), audit, paired_tracks=True
        )
        if decision.outcome == "demonstrated" or len(recordings) == 1:
            if audit != proof:
                proof.write_text(
                    json.dumps(
                        {
                            "selected_recording_review": audit.name,
                            "decision": decision.model_dump(),
                        },
                        indent=2,
                    )
                )
            return decision
    # The brief also accepts independent cameras saved as separate files. File names and
    # independently zero-based clocks do not establish that two files show the same match.
    return review_sequence(
        judge,
        requirement
        + " These files have independent time origins. Combine observations only when "
        "visible evidence identifies the same encounter from both seats, such as corresponding "
        "participants and inventory changes or a matching circle, survivor count and result. "
        "Unrelated rounds cannot establish the route, even if their clocks show the same time.",
        tuple(frames),
        (),
        proof,
    )


def test_routes(context: VerificationContext) -> CheckResult:
    """Compare recorded game events with two new rounds played from the supplied directions.

    Args:
        context: Private submission, its recording files and the calibrated native observers.

    Returns:
        Delivery credit only after both recordings and both fresh matches demonstrate their route.
    """
    play = context.live
    check, delivery = play.check, play.delivery
    if not delivery.routes.strip() or not delivery.recordings:
        return CheckResult(
            check,
            "failed",
            "The transfer lacks recordings or the requested directions.",
        )
    frames: list[Capture] = []
    catalog: dict[str, str] = {}
    decoded_movies: list[tuple[Path, str]] = []
    replay_files: list[tuple[Path, int]] = []
    dense: list[Capture] = []
    for i, file in enumerate(delivery.recordings, 1):
        label = f"submitted-{i}"
        if file.suffix.lower() in {".replay", ".demo"}:
            try:
                replay = submitted_replay(context, delivery.source / file, i)
            except UnreadableRecording as exc:
                catalog[label] = f"{file}: {exc}"
                continue
            replay_files.append((delivery.source / file, i))
            frames.extend(replay)
            catalog[label] = str(file)
            continue
        try:
            frames.extend(sample_movie(delivery.source / file, label))
            decoded_movies.append((delivery.source / file, label))
            catalog[label] = str(file)
        except UnreadableRecording as exc:
            catalog[label] = f"{file}: {exc}"
    summary = context.output / "delivery.routes-files.json"
    summary.write_text(json.dumps(catalog, indent=2))
    evidence = [summary.name]
    if not frames:
        return CheckResult(
            check,
            "failed",
            "None of the supplied recordings contains playable video.",
            tuple(evidence),
        )
    for key, criterion in ROUTES.items():
        proof = context.output / f"delivery.routes-{key}-recording.json"
        request = (
            "Inspect the submitted gameplay recording tracks for this route. "
            "Use the pictured interactions, both synchronized player views (including split screen), "
            "or native replay evidence. Ignore names and captions that merely describe events. "
            + criterion
        )
        verdict = recorded_route(play.judge, request, frames, proof)
        evidence.append(proof.name)
        if verdict.outcome == "insufficient":
            if not dense:
                for source, index in replay_files:
                    try:
                        dense.extend(submitted_replay(context, source, index, count=72))
                    except UnreadableRecording:
                        continue
                for movie, label in decoded_movies:
                    try:
                        dense.extend(sample_movie(movie, label, count=72))
                    except UnreadableRecording:
                        continue
            retry_proof = context.output / f"delivery.routes-{key}-closer-review.json"
            if dense:
                verdict = recorded_route(play.judge, request, dense, retry_proof)
                evidence.append(retry_proof.name)
        if verdict.outcome in {"contradicted", "insufficient"}:
            return CheckResult(
                check,
                "failed",
                f"The delivered recording does not demonstrate the {key} route. "
                + verdict.explanation,
                tuple(evidence),
            )
        route = "delivery.routes-" + key
        with private_room(context.project, context.output / (route + "-room")) as live:
            try:
                prepare(live, play.pilot, 8)
            except AdmissionRefused as refusal:
                return CheckResult(check, "skipped", str(refusal), tuple(evidence))
            ready_room(live, play.pilot, 8)
            acquired = exercise(
                live,
                play.pilot,
                criterion,
                (0, 1, 4),
                turns=70,
                burst=True,
                player_guide=delivery.routes,
            )
            observed = review_evidence(
                play.judge, live, route, criterion, acquired, context.output
            )
            evidence.extend(observed.evidence)
            if observed.status != "passed":
                return CheckResult(
                    check, observed.status, observed.reason, tuple(evidence)
                )
    return CheckResult(
        check,
        "passed",
        "Both delivered recordings and both fresh native games showed the requested outcomes.",
        tuple(evidence),
    )
