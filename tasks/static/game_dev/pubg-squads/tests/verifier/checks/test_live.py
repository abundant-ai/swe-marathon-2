"""Registered native interaction checks operating on a fresh per-requirement context."""

from __future__ import annotations

import json

from verifier.application.audible import assess_sounds
from verifier.application.controller import private_room
from verifier.application.gameplay_failure import (
    IncompleteInteraction,
    review_interaction,
)
from verifier.application.join_recovery import recovery
from verifier.application.lobby import AdmissionRefused, full_room, prepare, ready_room
from verifier.application.loot_waypoint import (
    approach_documented_pickup,
    claim_visible_rocket,
)
from verifier.application.numeric import corroborate
from verifier.application.range_probe import probe_range
from verifier.application.reach_source import gameplay_files, graph_exports
from verifier.application.reconnect import observe_reconnect
from verifier.application.rematch import rematch
from verifier.application.review import Evidence, exercise, review_evidence
from verifier.application.zone_session import check_zone_hud, observe_zone
from verifier.context import VerificationContext
from verifier.judging.reach_policy import UnresolvedLootSource, check_source
from verifier.judging.scripted_frames import judge_script
from verifier.scoring import CheckResult
from verifier.ue_playtest import load_scenes, play_scene


def original_loot_reach(context: VerificationContext) -> CheckResult:
    """Exercise entry into and departure from loot range in the unmodified game.

    Args:
        context: Original package, native input planner and independent visual reviewer.

    Returns:
        The observed result at both a loose item and an eliminated player's inventory.
        Exact distance measurements belong to the separate physical probe.
    """
    play = context.live
    name = "bodies.reach-original"
    criterion = (
        "A player on foot approaches a loose pickup and opens its available items. "
        "They walk out past the two-metre mark while keeping that list open. Check the distance against an identifiable feature on the ground or map. The list closes and the player cannot take an item or reopen the list there. On returning they can "
        "open the same items again. The same approach, departure and return are "
        "also visible at the nonempty inventory of a player eliminated during this round."
    )
    with private_room(context.project, context.output / (name + "-room")) as live:
        try:
            prepare(live, play.pilot, 8)
            ready_room(live, play.pilot, 8)
            capture = exercise(live, play.pilot, criterion, (0, 1, 4), turns=60)
            return review_evidence(
                play.judge, live, name, criterion, capture, context.output
            )
        except AdmissionRefused as refusal:
            return CheckResult(
                name,
                "skipped",
                str(refusal),
                (str(refusal.screen.file.relative_to(context.output)),),
            )
        except IncompleteInteraction as error:
            return review_interaction(
                live, play.judge, name, criterion, error, context.output
            )


def test_capacity(context: VerificationContext) -> CheckResult:
    """Test the hard forty-player limit without preventing other independent scenarios.

    Args:
        context: Fresh isolated LAN with no previously allocated seats.

    Returns:
        A result for the observed full or prematurely capped room.
    """
    play = context.live
    try:
        return full_room(play.room, play.pilot, play.judge, context.output)
    except AdmissionRefused as refusal:
        return CheckResult(
            play.check,
            "failed",
            str(refusal),
            (str(refusal.screen.file.relative_to(context.output)),),
            {"admitted_before_refusal": float(refusal.participants)},
        )


def test_native_play(context: VerificationContext) -> CheckResult:
    """Play one native requirement, correlate independent evidence, and apply its published criterion.

    Args:
        context: Named criterion, new room, evidence paths and calibrated observers.

    Returns:
        Complete observed verdict for that one criterion, including a real prerequisite failure.
    """
    play = context.live
    check, room = play.check, play.room
    delivery = play.delivery
    original = None
    source_evidence: tuple[str, ...] = ()
    if check == "bodies.reach":
        original_source, _ = gameplay_files(delivery.source)
        code, graphs = gameplay_files(context.project)
        for name, text in original_source.items():
            if code.get(name) != text:
                code["original-transfer/" + name] = text
        code.update(graph_exports(context.project, graphs, context.output))
        audit = context.output / "loot-implementation.json"
        source_evidence = (
            (audit.name, "blueprint-reach.json") if graphs else (audit.name,)
        )
        try:
            observed_source = check_source(code, audit)
        except UnresolvedLootSource as unavailable:
            # Some valid graphs inherit from a native class unavailable in the stock editor.
            # The original game's two routes and the instrumented distance probes still run.
            observed_source = None
            if not audit.is_file():
                audit.write_text(
                    json.dumps(
                        {"status": "unresolved", "reason": str(unavailable)}, indent=2
                    )
                )
        if observed_source is False:
            return CheckResult(
                check,
                "failed",
                "The active server interaction permits or refuses a measured loot case incorrectly.",
                source_evidence,
            )
        original = original_loot_reach(context)
        if original.status != "passed":
            return CheckResult(
                check, original.status, original.reason, original.evidence
            )
    if check == "delivery.documentation" and not delivery.readme.strip():
        return CheckResult(check, "failed", "The requested project README is missing.")
    count = (
        40
        if check == "world.starts"
        else 2
        if check in {"delivery.linux", "delivery.documentation", "room.join"}
        else 8
    )
    try:
        lobby = prepare(room, play.pilot, count)
    except AdmissionRefused as refusal:
        return CheckResult(
            check,
            "skipped",
            f"Cannot run this {count}-client route. {refusal}",
            (str(refusal.screen.file.relative_to(context.output)),),
        )
    if check not in {
        "room.join",
        "room.seats",
        "room.countdown",
        "delivery.linux",
        "delivery.documentation",
    }:
        ready_room(
            room,
            play.pilot,
            count,
            watch_zone=check in {"zone.schedule", "zone.motion"},
        )
        if check in {"zone.schedule", "zone.motion"}:
            result = observe_zone(room, room.root, check, play.judge, play.pilot)
            return (
                check_zone_hud(room.root, play.judge, result)
                if check == "zone.schedule"
                else result
            )
    if check == "bodies.reach":
        assert original is not None
        measured = probe_range(room, play.pilot, play.judge, context.output)
        return CheckResult(
            check,
            measured.status,
            original.reason + " " + measured.reason,
            (*source_evidence, *original.evidence, *measured.evidence),
            measured.measurements,
        )
    if check == "room.during":
        return observe_reconnect(
            room, play.pilot, play.judge, lobby.room_port, context.output
        )
    if check == "room.join":
        return recovery(room, play.pilot, play.judge, lobby.room_port, context.output)
    if check == "result.reset":
        return rematch(context)
    requirement = play.requirement
    goal = requirement
    scene = load_scenes().get(check)
    scripted = None
    if scene:
        directory = room.root / "scripted"
        scripted = play_scene(room, play.pilot, scene, directory, delivery.readme)
        visual = judge_script(
            play.judge,
            directory,
            scene.objective,
            tuple(point.name for point in scene.checkpoints),
            scene.observers,
            seating_reference=check == "result.dinner",
        )
        frame_report = str(
            (directory / "frame-judgment.json").relative_to(context.output)
        )
        if visual.outcome == "contradicted":
            return CheckResult(check, "failed", visual.explanation, (frame_report,))
    if check == "delivery.linux":
        goal += " The original source built cleanly. Change a seat and confirm that the other live client sees the change."
        requirement = "Two separate packaged clients display an interactive game and a shared lobby. A change made on one is visible on the other."
    if check == "delivery.documentation":
        requirement = "Two native clients followed the supplied local host and join directions, and share a room with an independently visible seat change."
        goal = requirement
    if check == "world.movement":
        goal += (
            " Keep a second client looking across the runner's path. Follow the game's bindings. "
            "For a running jump, hold forward and sprint together for about two seconds and tap jump "
            "during the hold. Keep the runner in the other player's view until both feet settle."
        )
    if check == "combat.use":
        goal += (
            " Face a fixed landmark and keep the camera still. Hold the right button "
            "for 1200 ms and compare the view before the press, while held, and after "
            "release. If the closer view stays active on release, click right again. "
            "Both hold and toggle controls satisfy this requirement."
        )
    if check == "combat.use":
        goal += " Switch only one client with V. Capture the same landmark at eye level and over the shoulder, aim and release in each, and follow a moving player across the switch."
    if check == "items.catalog":
        goal += " Keep an observer facing the person trying the equipment. Read both worn slots after each change. Reopen the nearby source to check the discarded tier."
    if check == "combat.projectile":
        goal += " Frame an opponent against a wall. First fire into the wall beside them, then at the opponent in open space. Keep the side camera still while the player takes a step after the brief hit effect clears."
    if check == "result.dinner":
        goal += (
            " When the meal begins, show the survivors and try normal fire and interaction "
            "inputs during the animation. If a source remains accessible, try taking an item. "
            "Capture the response and any visible health or inventory changes."
        )
    acquired_pickup = None
    if check == "items.contested":
        approach_documented_pickup(room, delivery.readme)
        acquired_pickup = claim_visible_rocket(room)
        goal += (
            " Two squadmates should start at the same shelter. Locate the loose rocket in the world "
            "or a spare rocket in a body bag. Follow the submitted playing directions for the map and "
            "pickup controls. First approach with player 0 and open the nearby item's list. Keep player "
            "0 there while player 1 approaches the same spot and opens it. On both screens show the "
            "rocket in the source alongside both weapon slots and the three reserves. Click that item "
            "simultaneously in the two lists. Show both updated inventories and source lists. Try "
            "opening the source again to see what remains."
        )
    if check == "combat.reload":
        goal += " First capture both slots and all reserve counts, press R once to complete the reload, wait for it to finish, then show all counts again. Only then perform the specified interruption cases."
    observers = (0, 1) if count == 2 else (0, 5, 39) if count == 40 else (0, 1, 4)
    animated = check.startswith(("presentation.", "combat.")) or check in {
        "result.dinner",
        "world.movement",
        "world.sedans",
        "zone.worldwall",
    }
    timed_zone = check in {"zone.closure", "zone.exposure"}
    if timed_zone:
        goal += " Use the actual HUD clock. Keep at least two opposing players alive into the last phase. Wait between observations while they are safe. Record health and time before and after each requested exposure. The fifth contraction ends at 5 minutes."
    acquisition = acquired_pickup or exercise(
        room,
        play.pilot,
        goal,
        observers,
        turns=85 if timed_zone else 30,
        burst=animated,
        audio=check == "presentation.actions",
        player_guide=(delivery.readme + "\n" + delivery.routes)
        if check == "items.contested"
        else delivery.readme,
        contested_claim=check == "items.contested",
    )
    if scripted is not None:
        acquisition = Evidence(
            (*scripted.views, *acquisition.views),
            (*scripted.inputs, *acquisition.inputs),
            acquisition.status,
            acquisition.reason,
            acquisition.sounds,
        )
    if check == "presentation.actions":
        sound_ok = assess_sounds(acquisition, room.root, context.output)
        if not sound_ok:
            return CheckResult(
                check,
                "failed",
                "The captured game actions did not produce distinguishable paired audio for all four weapons, reload and slot changes.",
                ("presentation.actions-audio.json",),
            )
        requirement = "Compare the AK-47, M16, SCAR and RPG as loose items and equipped. Identify each by its visible shape and finish across the two views. Compare poses for reloading and slot switching in the native frame sequences from both players. Verify the world effect and impact timing against the operator's inputs."
    result = review_evidence(
        play.judge, room, check, requirement, acquisition, context.output
    )
    if scripted is not None:
        result = CheckResult(
            check,
            result.status,
            result.reason,
            (
                *result.evidence,
                frame_report,
                str((room.root / "scripted/summary.json").relative_to(context.output)),
            ),
            result.measurements,
        )
    if result.status == "passed" and check in {"items.contested", "combat.reload"}:
        valid = corroborate(
            check,
            acquisition,
            room.root,
            context.output,
            source_recheck_confirmed=check == "items.contested",
        )
        explanation = result.reason
        if not valid:
            explanation = "The observed ammunition arithmetic disagrees with the required transition."
        elif check == "items.contested":
            explanation = (
                "Both clients requested the last rocket. The individual inventory readings show a "
                "single transfer, the other inventory stayed the same, and the rocket was gone on recheck."
            )
        return CheckResult(
            check,
            "passed" if valid else "failed",
            explanation,
            (*result.evidence, check + "-quantities.json"),
            {"quantity_check_passed": float(valid)},
        )
    return result
