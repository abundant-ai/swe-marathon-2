"""Public cross-visit memory contract."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

from strawberry_sdk import MemoryContext, ObservationBatch, RecallRequest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from strawberry.archive import Archive
from strawberry.catalog import facets
from strawberry.evidence import cards_for
from strawberry.retrieval import prefix_context, working_memory


class MemoryStore:
    def __init__(self, state_dir: Path) -> None:
        self.archive = Archive(state_dir)

    def observe(self, batch: ObservationBatch) -> None:
        deadline = time.monotonic() + 95
        fresh = self.archive.save(batch)
        if fresh:
            labels = facets(fresh, deadline)
            if labels:
                self.archive.add_labels(batch.user_id, batch.batch_id, labels)

    def recall(self, request: RecallRequest) -> MemoryContext:
        deadline = time.monotonic() + 277
        third_party = bool(
            re.search(
                r"\b(?:forwarded|quoted|someone shared|exchange between)\b",
                request.query,
                re.IGNORECASE,
            )
        )
        live = cards_for(request.messages, request.session_id, request.query)
        if not third_party:
            live = [
                card for card in live if card.kind not in ("quoted", "unattributed")
            ]
        prefix = prefix_context(live)
        history = self.archive.load(
            request.user_id,
            request.timestamp.timestamp(),
            third_party,
            request.query + " " + prefix,
            request.session_id,
        )
        seen = set()
        cards = []
        for card in history + live:
            key = (card.session, card.pos, card.text, card.result)
            if key not in seen:
                seen.add(key)
                cards.append(card)
        return MemoryContext(text=working_memory(cards, request, deadline, prefix))
