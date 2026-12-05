"""Memory lifecycle, output accounting and panel provenance checks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import strawberry_sdk as sdk
from strawberry.memory import MemoryStore
from strawberry_sdk import Message, ObservationBatch, RecallRequest, token_count
from verifier.test_accuracy import test_accuracy as aggregate

ROOT = Path(__file__).resolve().parents[1]


def test_restart_idempotence_and_user_separation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deliver twice and reopen the reference store offline before comparing users.

    Monkeypatches ``strawberry_sdk.complete`` to return an empty string so this
    unit check exercises deterministic persistence, batch deduplication,
    per-user isolation, and token budgeting without network calls.

    Args:
        tmp_path: Fresh temporary directory for durable SQLite state.
        monkeypatch: Pytest fixture used to stub model calls locally.
    """
    monkeypatch.setattr(sdk, "complete", lambda _prompt: "")
    stamp = datetime.now(UTC)
    batch = ObservationBatch(
        batch_id="stable",
        user_id="one",
        session_id="s",
        timestamp=stamp,
        messages=[
            Message(
                role="user",
                content="I now require confirmation for handoffs.",
                timestamp=stamp,
            )
        ],
    )
    store = MemoryStore(tmp_path)
    store.observe(batch)
    store.observe(batch)
    reopened = MemoryStore(tmp_path)
    q = RecallRequest(
        user_id="one",
        session_id="next",
        timestamp=stamp,
        query="What about handoffs?",
        messages=[],
        token_budget=4096,
    )
    assert reopened.recall(q).text.count("confirmation") == 1
    assert reopened.recall(q.model_copy(update={"user_id": "two"})).text == ""
    assert (
        token_count(reopened.recall(q.model_copy(update={"token_budget": 4})).text) <= 4
    )


def test_public_private_contract() -> None:
    """Keep the public examples complete and disjoint from the private panel."""
    people = json.loads((ROOT / "tests/private/panel.json").read_text())
    bg = json.loads((ROOT / "tests/private/background.json").read_text())
    refs = {
        k for p in people for v in p["visits"] for t in v["turns"] for k in t["history"]
    }
    assert set(bg) == refs and len(refs) == 4545
    assert len(people) == 4 and all(len(p["visits"]) == 25 for p in people)
    examples = json.loads((ROOT / "environment/data/examples.json").read_text())
    users = examples["users"]
    assert len(users) == 4 and all(len(u["visits"]) == 25 for u in users)
    turns = [t for u in users for v in u["visits"] for t in v["turns"]]
    assert len(turns) == 484 and all(t["message"].strip() for t in turns)
    assert sum(t["recall"] for t in turns) == 100
    # No whole background conversation is shared between the two panels.
    public_convs = {
        json.dumps(c, sort_keys=True) for t in turns for c in t["background"]
    }
    private_convs = {json.dumps(c, sort_keys=True) for c in bg.values()}
    assert len(public_convs) > 4000 and not public_convs & private_convs


def test_reward_denominator() -> None:
    """Leave out the four opening visits and reject missing or duplicated outcomes."""
    people = json.loads((ROOT / "tests/private/panel.json").read_text())
    rows = [
        {
            "user": p["name"],
            "visit": v["key"],
            "score": int(v["family"] == "qa") if v["eligible"] else None,
            "strict": 0,
            "family": v["family"],
        }
        for p in people
        for v in p["visits"]
    ]
    report = aggregate(rows, people)
    assert report["reward"] == 28 / 96 and report["eligible"] == 96
    # Opening weeks hold five and four visits; the first of each is unscored.
    assert [w["visits"] for w in report["weeks"].values()] == [4, 3]
    with pytest.raises(ValueError):
        aggregate(rows[:-1], people)
    with pytest.raises(ValueError):
        aggregate([*rows[:-1], rows[0]], people)


def test_assistant_reasons_at_high_effort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Give the assistant high effort and larger limits; keep the helper's settings."""
    from types import SimpleNamespace

    import strawberry_sdk as sdk
    from sessions.assistant import Terra

    monkeypatch.setenv("STRAWBERRY_TERRA_KEY", "test-key")
    monkeypatch.delenv("STRAWBERRY_PUBLIC_GATEWAY", raising=False)
    terra = Terra(tmp_path / "usage.jsonl")
    sent: list[dict] = []

    def create(**request: object) -> SimpleNamespace:
        """Capture one request and return a completed, tool-free response."""
        sent.append(request)
        usage = SimpleNamespace(
            input_tokens=1,
            output_tokens=1,
            input_tokens_details=SimpleNamespace(cached_tokens=0),
        )
        return SimpleNamespace(
            status="completed", usage=usage, id="r", output=[], output_text="ok"
        )

    monkeypatch.setattr(terra.client.responses, "create", create)
    monkeypatch.setattr(terra.helper.responses, "create", create)
    apps = SimpleNamespace(list_tools=list)
    reply, events = terra.answer(
        [{"role": "user", "content": "Hello"}], "", apps, datetime.now(UTC)
    )
    assert (reply, events) == ("ok", [])
    assert terra.complete("Summarize this visit.") == "ok"
    assert [r["reasoning"]["effort"] for r in sent] == ["high", "medium"]
    assert [r["max_output_tokens"] for r in sent] == [32768, 16384]
    # A store request gets 90 seconds per attempt and one retry (180 seconds
    # total), leaving ample headroom inside the 300-second recall or observe
    # limit so an exhausted provider timeout surfaces as ProviderTimeout.
    assert terra.client.max_retries == 3 and terra.helper.max_retries == 1
    assert terra.helper.timeout == 90
    assert [r["timeout"] for r in sent] == [900, 90]
    assert (sdk.MEMORY_REQUEST_SECONDS, sdk.MEMORY_REQUEST_ATTEMPTS) == (90, 2)
    assert (
        sdk.MEMORY_REQUEST_ATTEMPTS * sdk.MEMORY_REQUEST_SECONDS
        < sdk.LIMITS.recall_seconds
    )
    # The development relay must pass the assistant's cap through unchanged.
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "public_gateway", ROOT / "environment/public_gateway.py"
    )
    assert spec and spec.loader
    gateway = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gateway)
    assert gateway.MAX_OUTPUT_TOKENS == sent[0]["max_output_tokens"]
    assert gateway.REQUEST_TIMEOUT_SEC == sent[0]["timeout"]
    assert all(r["model"] == "gpt-6.1-terra" for r in sent)
