"""Citation checks against the original corpus records."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from verifier.checks.support import require
from verifier.contracts import SourceDocument


def validate_citations(
    passages: list[dict[str, Any]],
    corpus: Mapping[str, SourceDocument],
    *,
    required: bool,
) -> None:
    """Require real document IDs and nonempty quotations.

    A quotation does not have to be an exact copy of the document text.

    Args:
        passages: Structurally validated candidate passages.
        corpus: Trusted original records, never candidate database contents.
        required: Whether at least one citation must be present.

    Raises:
        CandidateFailure: A required citation is absent, or one names an unknown
            document or has an empty quotation. Whether the quotation supports
            the claim is not checked here.
    """
    require(
        bool(passages) or not required, "A nonempty factual answer requires citations"
    )
    for item in passages:
        require(item["doc_id"] in corpus, "Citation refers to an unknown document")
        require(bool(item["quote"].strip()), "Citation quote must be nonempty")
