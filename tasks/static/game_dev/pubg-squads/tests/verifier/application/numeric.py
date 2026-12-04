"""Corroborate inventory and simultaneous claim outcomes with exact quantities from live views."""

from __future__ import annotations

import json
import re
from pathlib import Path

from verifier.application.desktop import visible_text
from verifier.application.gameplay_failure import IncompleteInteraction
from verifier.application.review import Evidence
from verifier.checks.test_loot import reload_conserves, rocket_race
from verifier.judging.readouts import Loadout, read_loadout


def panel_dismissals(route: Evidence, directory: Path) -> frozenset[int]:
    """Identify clicks on a visible dismiss button followed by the closed panel.

    Args:
        route: Supervisor-recorded inputs and timed native screenshots.
        directory: Private directory holding the original frames.

    Returns:
        Sequence numbers of verified inventory dismissals. Ambiguous clicks keep
        their normal status as possible item changes.
    """
    dismissed = set()
    panel_title = re.compile(
        r"(?:inventory|body inventory|nearby(?: loot)?|loot(?: crate)?|equipment|backpack|vicinity)",
        re.IGNORECASE,
    )
    for action in route.inputs:
        keys = action.get("input", [])
        if len(keys) != 5 or keys[0] != "mousemove" or keys[3:] != ["click", "1"]:
            continue
        when = action.get("input_ns")
        if when is None or not action.get("delivered"):
            continue
        frames = sorted(
            (
                row
                for row in route.views
                if row["slot"] == action["slot"]
                and row["sequence"] == action["sequence"]
            ),
            key=lambda row: row["elapsed_ns"],
        )
        if not frames or not frames[0]["elapsed_ns"] <= when < frames[-1]["elapsed_ns"]:
            continue
        x, y = int(keys[1]), int(keys[2])
        for enlarged in (False, True):
            before = visible_text(
                directory / frames[0]["relative_path"], enlarge=enlarged
            )
            hit = any(
                line.text.strip().casefold()
                in {"close", "back", "back to match", "x", "×"}
                and line.left - 6 <= x <= line.right + 6
                and line.top - 6 <= y <= line.bottom + 6
                for line in before
            )
            if not hit or not any(
                panel_title.fullmatch(line.text.strip()) for line in before
            ):
                continue
            after = visible_text(
                directory / frames[-1]["relative_path"], enlarge=enlarged
            )
            if after and not any(
                panel_title.fullmatch(line.text.strip()) for line in after
            ):
                dismissed.add(action["sequence"])
                break
    return frozenset(dismissed)


def inventory_window(
    route: Evidence, slot: int, sequence: int, dismissals: frozenset[int] = frozenset()
) -> tuple[tuple[dict, ...], tuple[dict, ...]]:
    """Find the complete before and settled-after window for one inventory-changing input.

    Args:
        route: Host-captured frames and input sequence from the live interaction.
        slot: Independent client whose inventory is being compared.
        sequence: Event under examination. UI toggles can reveal counts without changing them.
        dismissals: Clicks confirmed to close a visible panel on their own native desktop.

    Returns:
        Before and after captures in descending time order within the adjacent material inputs.
        The latest settled view on each side has priority. No result value selects the windows.
    """
    boundaries = []
    pivot = None
    for action in route.inputs:
        if action["sequence"] == sequence and action.get("slot") == slot:
            pivot = action.get("input_ns")
        if action["sequence"] in dismissals:
            continue
        if any(member["slot"] == slot for member in action.get("paired_inputs", [])):
            boundaries.append(action["sequence"])
        elif action.get("slot") == slot:
            pressed = action.get("input") or []
            if pressed and pressed not in (
                ["key", "Tab"],
                ["key", "Escape"],
                ["key", "e"],
                ["key", "m"],
            ):
                boundaries.append(action["sequence"])
    start = max((i for i in boundaries if i < sequence), default=-1)
    end = min((i for i in boundaries if i > sequence), default=float("inf"))
    frames = sorted(
        (row for row in route.views if row["slot"] == slot),
        key=lambda row: (row["sequence"], row.get("elapsed_ns", 0)),
        reverse=True,
    )
    return (
        tuple(
            row
            for row in frames
            if start < row["sequence"] < sequence
            or (
                pivot is not None
                and row["sequence"] == sequence
                and row["elapsed_ns"] < pivot
            )
        ),
        tuple(
            row
            for row in frames
            if sequence < row["sequence"] < end
            or (
                pivot is not None
                and row["sequence"] == sequence
                and row["elapsed_ns"] > pivot
            )
        ),
    )


def corroborate(
    check: str,
    route: Evidence,
    directory: Path,
    output: Path,
    *,
    source_recheck_confirmed: bool = False,
) -> bool:
    """Check exact transfers around supervisor-recorded game inputs.

    Args:
        check: Fixed inventory-related rubric identifier.
        route: Frames and inputs collected through real native sessions.
        directory: Private per-room raw capture directory.
        output: Private location for the selected before/after frames and exact readouts.
        source_recheck_confirmed: For a contested claim, the independent visual review
            confirmed that checking the same source again showed the item was gone.

    Returns:
        True if the observed arithmetic matches. Raises for genuinely unmeasurable transitions.
    """
    dismissals = panel_dismissals(route, directory)
    cache: dict[str, Loadout] = {}
    selected = []
    disappeared_on: list[int] = []

    def reading(frame: dict) -> Loadout:
        """Transcribe a unique frame once, keeping the event-to-evidence correspondence.

        Args:
            frame: One trusted frame record from this route.

        Returns:
            Visible numeric data transcribed from that actual screen.
        """
        name = frame["relative_path"]
        if name not in cache:
            cache[name] = read_loadout(directory / name)
        return cache[name]

    def kit(frames: tuple[dict, ...]) -> Loadout:
        """Find a readable inventory in the short preselected evidence window.

        Args:
            frames: Input-correlated captures ordered nearest to the event.

        Returns:
            First complete visible inventory, or raises when none is readable.
        """
        for frame in frames:
            row = reading(frame)
            if row.inventory() is not None:
                selected.append(frame["relative_path"])
                return row
        raise IncompleteInteraction(
            f"{check}: missing a legible inventory for a recorded interaction"
        )

    if check == "items.contested":
        simultaneous = [e for e in route.inputs if "paired_inputs" in e]
        if not simultaneous:
            raise RuntimeError(
                "A contested grab needs two independent overlapping inputs"
            )
        event = simultaneous[-1]
        pair = event["paired_inputs"]
        if abs(pair[0]["ns"] - pair[1]["ns"]) > 100_000_000:
            raise RuntimeError(
                "Paired inventory actions were not delivered closely enough"
            )
        before, after = [], []
        before_stacks, after_stacks = [], []
        for member in pair:
            left, right = inventory_window(
                route, member["slot"], event["sequence"], dismissals
            )
            old, new = kit(left), kit(right)
            before.append(old.inventory())
            after.append(new.inventory())
            for frames, stacks in ((left, before_stacks), (right, after_stacks)):
                observed = next(
                    (
                        reading(f).source_rockets
                        for f in frames
                        if reading(f).source_rockets is not None
                    ),
                    None,
                )
                if (
                    observed is None
                    and stacks is after_stacks
                    and source_recheck_confirmed
                    and old.source in {"loose", "open"}
                    and new.source == "closed"
                ):
                    # Some games remove the entire loose pickup. Its disappearance is
                    # verified by the live recheck; both players' inventories still need
                    # complete, separately readable numbers around the paired input.
                    observed = 0
                    disappeared_on.append(member["slot"])
                if observed is None:
                    raise IncompleteInteraction(
                        "A participant's source quantity could not be measured around the contested claim"
                    )
                stacks.append(observed)
        ok = (
            before_stacks == [1, 1]
            and after_stacks == [0, 0]
            and rocket_race(
                tuple(before), tuple(after), before_stacks[0], after_stacks[0]
            )
        )
    elif check == "combat.reload":
        reloads = [e for e in route.inputs if e.get("input") == ["key", "r"]]
        if not reloads:
            raise RuntimeError("No reload input was captured")
        event = reloads[0]
        left, right = inventory_window(
            route, event["slot"], event["sequence"], dismissals
        )
        old, new = kit(left), kit(right)
        if old.active is None:
            raise IncompleteInteraction("The active reload slot was unreadable")
        ok = reload_conserves(
            old.inventory(), new.inventory(), old.active, completed=True
        )
    else:
        raise ValueError("Unsupported inventory measurement")
    (output / (check + "-quantities.json")).write_text(
        json.dumps(
            {
                "frames": selected,
                "disappeared_loose_source_on": disappeared_on,
                "readouts": {k: v.model_dump() for k, v in cache.items()},
                "consistent": ok,
            },
            indent=2,
        )
    )
    return ok
