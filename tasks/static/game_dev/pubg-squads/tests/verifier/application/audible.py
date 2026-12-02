"""Correlate real player inputs with separately recorded game sounds at two seats."""

from __future__ import annotations

import json
import math
import wave
from array import array
from pathlib import Path
from statistics import median

from verifier.application.review import Evidence
from verifier.judging.readouts import read_loadout


def fingerprint(path: Path, at: float) -> tuple[float, ...]:
    """Summarize the audible timbre and envelope in a short onset-aligned PCM sample.

    Args:
        path: Supervisor-owned monaural PCM recording at a known sample rate.
        at: Time of the observed audio onset in seconds.

    Returns:
        Normalized band energies and four relative envelope levels for comparisons.
    """
    with wave.open(str(path), "rb") as stream:
        rate = stream.getframerate()
        stream.setpos(min(stream.getnframes(), max(0, round(at * rate))))
        data = array("h")
        data.frombytes(stream.readframes(round(rate * 0.2)))
    if not data:
        return ()
    bands = []
    for freq in (90, 170, 320, 630, 1200, 2400, 4200):
        factor = 2 * math.cos(math.tau * freq / rate)
        x = y = 0.0
        for v in data:
            acc = v + factor * x - y
            y, x = x, acc
        bands.append(math.sqrt(max(0, x * x + y * y - factor * x * y)))
    scale = max(bands) or 1
    step = max(1, len(data) // 4)
    powers = [
        math.sqrt(sum(v * v for v in data[i : i + step]) / len(data[i : i + step]))
        for i in range(0, len(data), step)
        if data[i : i + step]
    ][:4]
    max_level = max(powers) or 1
    return tuple(v / scale for v in bands) + tuple(v / max_level for v in powers)


def assess_sounds(route: Evidence, directory: Path, output: Path) -> bool:
    """Check audible onset, distinct action families and matched evidence across two perspectives.

    Args:
        route: Actual ordinary controls and synchronized native captures.
        directory: Private directory containing original monitor recordings.
        output: Trusted location for this criterion's quantitative evidence.

    Returns:
        True when four weapon-use sounds and actual switch/reload sounds have paired evidence.
        Missing input coverage or unreadable equipment is an unresolved acquisition.
    """
    actions = {e["sequence"]: e for e in route.inputs}
    types = {}
    demonstrated_inputs = set()
    evidence = []
    for seq in sorted({v["sequence"] for v in route.sounds}):
        event = actions.get(seq, {})
        keys = event.get("input", [])
        actor = event.get("slot")
        if not keys or actor is None:
            continue
        label = (
            "reload"
            if keys == ["key", "r"]
            else "switch"
            if keys in (["key", "1"], ["key", "2"])
            else None
        )
        if label is None and keys[-2:] == ["click", "1"]:
            views = [
                v for v in route.views if v["slot"] == actor and v["sequence"] == seq
            ]
            if len(views) < 2:
                continue
            before, after = (
                read_loadout(directory / v["relative_path"])
                for v in (views[0], views[-1])
            )
            for old, new in (
                (before.first, after.first),
                (before.second, after.second),
            ):
                if old and new and old.name == new.name and new.loaded < old.loaded:
                    label = old.name
        if label is None:
            continue
        clips = [c for c in route.sounds if c["sequence"] == seq]
        if len({c["slot"] for c in clips}) < 2:
            continue
        demonstrated_inputs.add(label)
        sig = None
        offsets = []
        for clip in clips:
            levels = clip["rms"]
            input_ms = clip["input_after_start_ms"]
            baseline = median(levels[: max(1, int(input_ms // 25) - 1)])
            first = max(0, int(input_ms // 25) - 3)
            stop = min(len(levels), int(input_ms // 25) + 33)
            onset = next(
                (
                    i
                    for i in range(first, stop)
                    if levels[i] > max(0.004, baseline + 0.003, baseline * 1.5)
                ),
                None,
            )
            if onset is None:
                break
            offsets.append(onset * 25 - input_ms)
            if clip["slot"] == actor:
                sig = fingerprint(directory / clip["path"], onset * 0.025)
        if len(offsets) == len(clips) and sig and max(offsets) - min(offsets) < 360:
            evidence.append(
                {
                    "type": label,
                    "sequence": seq,
                    "offset_ms": offsets,
                    "clips": [c["path"] for c in clips],
                }
            )
            types.setdefault(label, sig)
    required = {"AK-47", "M16", "SCAR", "RPG", "reload", "switch"}
    (output / "presentation.actions-audio.json").write_text(
        json.dumps({"events": evidence, "signatures": types}, indent=2)
    )
    if not required.issubset(demonstrated_inputs):
        raise RuntimeError(
            "Some required controls were not demonstrated on two native seats; audio acquisition is incomplete"
        )
    if not required.issubset(types):
        return False
    virtual = [types[name] for name in ("AK-47", "M16", "SCAR", "RPG")]
    return all(
        math.dist(a, b) > 0.055 for i, a in enumerate(virtual) for b in virtual[i + 1 :]
    )
