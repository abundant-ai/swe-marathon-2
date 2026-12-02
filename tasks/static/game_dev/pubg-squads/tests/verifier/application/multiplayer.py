"""Run independent requirements against the same freshly cooked submission."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from verifier.application.artifacts import inspect_delivery
from verifier.application.build import Build
from verifier.application.controller import private_room
from verifier.application.gameplay_failure import (
    IncompleteInteraction,
    review_interaction,
)
from verifier.application.room import NativeRuntimeUnavailable
from verifier.checks.test_live import test_capacity, test_native_play
from verifier.checks.test_manual import test_manual
from verifier.checks.test_routes import test_routes
from verifier.context import NativeScenario, VerificationContext
from verifier.judging.pilot import pilot_agent
from verifier.judging.telemetry import configure_judging
from verifier.judging.visual import visual_agent
from verifier.scoring import CheckResult, Group


def evaluate(
    build: Build, source: Path, output: Path, groups: tuple[Group, ...]
) -> tuple[CheckResult, ...]:
    """Collect evidence from independent native clients for every published part of the game.

    Args:
        build: Clean ordinary package and separately compiled copy with engine measurements.
        source: Original transfer, including actual submitted recordings and written routes.
        output: Verifier-private logs and session output.
        groups: Validated, fixed scoring partitions.

    Returns:
        Every criterion's verdict when evidence acquisition finishes successfully.

    Raises:
        RuntimeError: Some required measurement could not be established on the runner.
            Completed independent findings survive in the private progress report.
    """
    rubric = json.loads(
        (Path(__file__).resolve().parents[2] / "rubric.json").read_text()
    )
    rules = {
        row["id"]: row["description"]
        for group in rubric["groups"]
        for row in group["checks"]
    }
    registry: dict[str, Callable[[VerificationContext], CheckResult]] = {
        "room.join": test_native_play,
        "room.seats": test_native_play,
        "room.countdown": test_native_play,
        "room.capacity": test_capacity,
        "room.during": test_native_play,
        "world.terrain": test_native_play,
        "world.starts": test_native_play,
        "world.movement": test_native_play,
        "world.sedans": test_native_play,
        "items.catalog": test_native_play,
        "items.compatibility": test_native_play,
        "items.swap": test_native_play,
        "items.contested": test_native_play,
        "items.controls": test_native_play,
        "combat.use": test_native_play,
        "combat.reload": test_native_play,
        "combat.cover": test_native_play,
        "combat.teams": test_native_play,
        "combat.projectile": test_native_play,
        "zone.schedule": test_native_play,
        "zone.motion": test_native_play,
        "zone.exposure": test_native_play,
        "zone.worldwall": test_native_play,
        "zone.closure": test_native_play,
        "bodies.death": test_native_play,
        "bodies.reach": test_native_play,
        "bodies.obstruction": test_native_play,
        "bodies.persistence": test_native_play,
        "bodies.exchange": test_native_play,
        "result.survivor": test_native_play,
        "result.tie": test_native_play,
        "result.dinner": test_native_play,
        "result.reset": test_native_play,
        "presentation.body": test_native_play,
        "presentation.actions": test_native_play,
        "presentation.maphud": test_native_play,
        "delivery.linux": test_native_play,
        "delivery.documentation": test_manual,
        "delivery.routes": test_routes,
    }
    declared = {key for group in groups for key in group.checks}
    if set(registry) != declared or set(rules) != declared:
        missing = sorted(declared - set(registry))
        extra = sorted(set(registry) - declared)
        raise ValueError(
            f"Rubric and check registry disagree. Unregistered: {missing}. Unexpected: {extra}."
        )

    traces = configure_judging(output)
    pilot, judge = pilot_agent(), visual_agent()
    delivery = inspect_delivery(source)
    results: dict[str, CheckResult] = {}
    pending: dict[str, str] = {}
    ordered = (
        "delivery.linux",
        "room.capacity",
        *(k for k in registry if k not in {"delivery.linux", "room.capacity"}),
    )
    measured = {"bodies.reach"}
    if any(p.suffix.lower() in {".replay", ".demo"} for p in delivery.recordings):
        measured.add("delivery.routes")
    for index, check in enumerate(ordered):
        unavailable = None
        project = (
            (build.instrumented or build.project)
            if check in measured
            else build.project
        )
        try:
            with private_room(
                project,
                output / (check + "-room"),
                observe_engine=project == build.instrumented,
                ordinary_guests=build.project if check == "bodies.reach" else None,
            ) as room:
                scenario = NativeScenario(
                    check, rules[check], room, pilot, judge, delivery
                )
                context = VerificationContext(build.project, output, scenario)
                try:
                    results[check] = registry[check](context)
                except IncompleteInteraction as error:
                    results[check] = review_interaction(
                        room, judge, check, rules[check], error, output
                    )
        except RuntimeError as error:
            results.pop(check, None)
            pending[check] = str(error)
            if check == "delivery.linux" and isinstance(
                error, NativeRuntimeUnavailable
            ):
                unavailable = error
        (output / "progress.json").write_text(
            json.dumps(
                {
                    "observed": {k: asdict(v) for k, v in results.items()},
                    "unresolved": pending,
                    "unattempted": list(ordered[index + 1 :]),
                },
                indent=2,
            )
        )
        if unavailable is not None:
            traces.verify()
            raise unavailable
    traces.verify()
    if pending:
        raise RuntimeError(
            f"Unresolved native measurements for {', '.join(pending)}; see progress.json"
        )
    return tuple(results[key] for group in groups for key in group.checks)
