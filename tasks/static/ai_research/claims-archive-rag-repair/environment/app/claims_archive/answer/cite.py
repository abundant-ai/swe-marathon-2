"""Evidence entries for answers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..retrieve import Hit


def cite_documents(hits: Sequence[Hit], limit: int) -> list[dict[str, Any]]:
    """The documents the answer was drawn from, best first, at most ``limit`` of them."""
    documents: list[str] = []
    for hit in hits:
        if hit.doc_id not in documents:
            documents.append(hit.doc_id)
    return [
        {"doc_id": doc_id, "page": None, "bbox": None} for doc_id in documents[:limit]
    ]
