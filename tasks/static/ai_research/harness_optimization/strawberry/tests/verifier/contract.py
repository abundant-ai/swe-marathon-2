"""Check once, before any visit runs, that the store follows the public contract."""

from __future__ import annotations

import secrets
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from sessions.assistant import Terra
from sessions.errors import CandidateFailure, MemoryTimeout
from sessions.visits import Store, opaque
from sessions.worker import Worker
from strawberry_sdk import Message, ObservationBatch, RecallRequest

from verifier.isolation import copy_state, fresh_scratch

Json = dict[str, Any]
# A worker identity of its own, below the four users' 61001 to 61004.
CONTRACT_UID = 61000
# The brief allows any requested allowance up to 4,096 tokens; this is a small one.
SMALL_ALLOWANCE = 256
STEPS = ("observe", "observe_same_batch_again", "recall", "recall_small_allowance")


def contract_check(store: Store) -> Json:
    """Exercise each rule of the brief's functional contract on one short visit.

    The store saves a visit, is sent the same batch again, and is then asked
    for context twice in a later visit: once with the full allowance and once
    with a small one. Every call is a new process, so a recall that succeeds
    has reopened the saved state. What the store remembers is not judged here.

    Args:
        store: The submitted store behind its process boundary. Its recall
            already rejects a wrong return type and text over the allowance.
    Returns:
        "passed" and one entry per step with outcome "passed", "failed",
        "timed_out" or "not_run". A failed step stops the check and fails it.
        A call that runs past its time limit is recorded and does not fail the
        check: slowness is settled visit by visit, not here.
    """
    # Fresh random IDs each time, like the visits: nothing can be keyed to them.
    salt = secrets.token_hex(16)
    person = opaque("contract/person", salt)
    first = opaque("contract/person/visit-1", salt)
    second = opaque("contract/person/visit-2", salt)
    earlier = datetime.fromisoformat("2026-01-05T09:30:00-08:00")
    later = datetime.fromisoformat("2026-01-12T14:10:00-08:00")
    said = (
        "My meeting preferences in my work calendar include no calls before 10 am "
        "and a 25-minute default length. Please keep that in mind."
    )
    batch = ObservationBatch(
        user_id=person,
        session_id=first,
        batch_id=first,
        timestamp=earlier,
        messages=[
            Message(role="user", content=said, timestamp=earlier),
            Message(
                role="assistant",
                content="Noted. I will keep calls after 10 am and default to 25 minutes.",
                timestamp=earlier,
            ),
        ],
    )
    question = "What are my current meeting preferences?"

    def ask(allowance: int) -> RecallRequest:
        """Build the later visit's request with the given allowance."""
        return RecallRequest(
            user_id=person,
            session_id=second,
            timestamp=later,
            query=question,
            messages=[Message(role="user", content=question, timestamp=later)],
            token_budget=allowance,
        )

    calls: list[Callable[[], object]] = [
        lambda: store.observe(batch),
        lambda: store.observe(batch),
        lambda: store.recall(ask(4096)),
        lambda: store.recall(ask(SMALL_ALLOWANCE)),
    ]
    steps: list[Json] = []
    failed = False
    for name, call in zip(STEPS, calls, strict=True):
        if failed:
            steps.append({"step": name, "outcome": "not_run"})
            continue
        try:
            call()
        except MemoryTimeout as slow:
            steps.append({"step": name, "outcome": "timed_out", "detail": str(slow)})
        except CandidateFailure as broken:
            failed = True
            steps.append(
                {"step": name, "outcome": "failed", "detail": str(broken)[:1500]}
            )
        else:
            steps.append({"step": name, "outcome": "passed"})
    return {"passed": not failed, "steps": steps}


def sandbox_contract(
    jail: Path, out: Path, assistant_factory: Callable[[Path], Terra] = Terra
) -> Json:
    """Run the contract check in the real worker sandbox on throwaway state.

    Args:
        jail: Worker root with the submitted package already installed.
        out: Protected folder for this check's model-usage ledger.
        assistant_factory: Fixed model client, or a controlled test substitute.
            It answers any model request the store makes during the check.
    Returns:
        The contract_check result. The state written here is deleted, so no
        visit starts from it.
    Raises:
        RuntimeError: A model request made by the store failed at the provider.
            That is not the store's fault and ends the run with no reward.
    """
    uid = CONTRACT_UID
    live = jail / "state" / str(uid)
    scratch = jail / "tmp" / str(uid)
    out.mkdir(parents=True, exist_ok=True)

    if live.exists():
        shutil.rmtree(live)
    copy_state(out / "no-earlier-state", live, uid)
    store = Worker(
        ["/usr/local/bin/launch-strawberry-worker", str(jail), str(uid)],
        "/app",
        f"/state/{uid}",
        assistant_factory(out / "usage.jsonl").complete,
        environment={"TMPDIR": f"/tmp/{uid}", "HOME": f"/tmp/{uid}"},
        prepare=lambda: fresh_scratch(jail, uid),
    )
    try:
        return contract_check(store)
    finally:
        shutil.rmtree(live, ignore_errors=True)
        shutil.rmtree(scratch, ignore_errors=True)
