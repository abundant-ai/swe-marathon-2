"""What the working machine's sweep recorded, checked against what arrived here.

The sweep runs as root once the work is over (fsmaint-sweep): it ends every process of `dev`, lists
them, empties /logs/artifacts, probes whether public hosts answer, lists the tree with the times it
had then, applies the copy rules (`listing.py`), and writes a manifest of what is left, which is
what the copy must deliver, and a record of all that. Both files travel in their own folder, apart
from the tree, and both are bounded in size there.

Here, a missing manifest (or one over READ_MOST bytes), or a tree that differs from it, means the
copy did not deliver the project: that is the evaluation's failure, never a score. A record over
READ_MOST bytes is read as absent. Entries changed at or after the end of the work are flagged for
review; they do not change the score.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import listing
from .contracts import EvaluationError

RECORDS = Path("/var/lib/fsmaint/out")
READ_MOST = 64 << 20
SHOWN = 50


@dataclass
class Collected:
    state: str  # "listed", or why nothing is to be built ("refused", "missing")
    reason: str | None
    entries: int
    files: int
    bytes: int
    summary: dict = field(default_factory=dict)


def _load(path: Path) -> tuple[dict | None, str | None]:
    """(the JSON object at `path`, None), or (None, why it is absent)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        return None, f"cannot be opened ({exc.__class__.__name__})"
    try:
        with os.fdopen(fd, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size > READ_MOST:
                return None, f"over {READ_MOST} bytes ({size})"
            data = json.loads(f.read(READ_MOST + 1).decode("utf-8"))
    except (OSError, ValueError, MemoryError, RecursionError) as exc:
        return None, f"cannot be read ({exc.__class__.__name__})"
    if not isinstance(data, dict):
        return None, "not a JSON object"
    return data, None


def close(path: Path) -> None:
    """Make the record folder root's alone (the copy into this machine leaves it open)."""
    for p in (path.parent, path):
        try:
            os.lchown(p, 0, 0)
            os.chmod(p, 0o700)
        except OSError:
            pass


def _summary(record: dict) -> dict:
    out: dict = {"record": True}
    for key in (
        "work_started",
        "end_bound",
        "end_from",
        "end_notes",
        "kill",
        "egress_after",
        "artifacts",
        "room",
        "ipc",
        "sessions",
    ):
        if key in record:
            out[key] = record[key]
    before = record.get("before")
    if isinstance(before, dict):
        late = before.get("late") if isinstance(before.get("late"), list) else []
        out["before"] = {k: before.get(k) for k in ("entries", "kinds", "sha256")}
        out["late_entries"] = before.get("late_entries")
        out["late_paths"] = [e[0] for e in late[:SHOWN] if isinstance(e, list) and e]
        out["late_flagged"] = bool(before.get("late_entries"))
    changes = record.get("changes_made")
    if isinstance(changes, dict):
        out["changes_made"] = {
            "counts": changes.get("counts"),
            "first": (changes.get("first") or [])[:SHOWN],
        }
    processes = record.get("processes")
    if isinstance(processes, list):
        out["processes_found"] = len(processes)
        out["processes"] = processes[:SHOWN]
    return out


def check(tree: Path, records: Path = RECORDS) -> Collected:
    """Compare the arrived tree with the sweep's manifest; summarise the sweep's record."""
    manifest, why = _load(records / "manifest.json")
    if manifest is None:
        raise EvaluationError(
            f"no usable manifest arrived ({records / 'manifest.json'}: {why}): the project was "
            "not copied as recorded"
        )
    record, record_why = _load(records / "record.json")
    summary = (
        _summary(record) if record is not None else {"record": False, "why": record_why}
    )
    state = manifest.get("state")
    reason = manifest.get("reason")
    if state != "listed":
        return Collected(str(state), reason, 0, 0, 0, summary)
    want = manifest.get("digest")
    entries = listing.listing(os.fsencode(tree)) if tree.is_dir() else []
    if listing.digest(entries) != want:
        listed = {
            e[0]: e for e in manifest.get("listing") or [] if isinstance(e, list) and e
        }
        here = {e[0]: e for e in entries}
        missing = sorted(set(listed) - set(here))
        changed = sorted(p for p in set(listed) & set(here) if listed[p] != here[p])
        raise EvaluationError(
            "the delivered tree differs from the manifest: "
            f"{manifest.get('entries')} entries listed there, {len(entries)} here; of the "
            f"{len(listed)} shown there, {len(missing)} missing (e.g. {missing[:5]}) and "
            f"{len(changed)} changed (e.g. {changed[:5]})"
        )
    files, size = listing.totals(entries)
    return Collected("listed", None, len(entries), files, size, summary)
