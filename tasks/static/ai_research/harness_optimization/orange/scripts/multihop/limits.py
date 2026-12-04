"""Citation accounting for drafting the private question extension.

Author-only. Answers scored for accuracy have no citation limits.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class EvidenceLimits:
    """Public maxima for one answer: citation entries and distinct cited documents."""

    citation_entries: int
    source_documents: int

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> EvidenceLimits:
        """Parse positive public limits once at a trusted process boundary.

        Args:
            environment: Configuration containing all ORANGE_LIMIT_* settings.

        Returns:
            Immutable limits suitable for explicit injection into accounting.

        Raises:
            ValueError: A setting is missing, nonintegral, or nonpositive.
        """
        try:
            values = {
                name: int(environment[f"ORANGE_LIMIT_{name.upper()}"])
                for name in cls.__dataclass_fields__
            }
            if any(value < 1 for value in values.values()):
                raise ValueError("Limits must be positive")
            return cls(**values)
        except (KeyError, ValueError) as error:
            raise ValueError("Missing or invalid public evidence limits") from error


@dataclass(frozen=True)
class EvidenceUsage:
    """Counted citations and cited documents, with concrete validation failures."""

    counts: Mapping[str, int]
    violations: tuple[str, ...]


def inspect_evidence(
    answer: Mapping[str, Any],
    documents: Mapping[str, Mapping[str, Any]],
    limits: EvidenceLimits,
) -> EvidenceUsage:
    """Count an answer's citations and distinct cited documents against the maxima.

    Called by the verifier before any judge request is built, and available to
    applications that want to check their own answers. Answer and quotation
    length are not limited here.

    Args:
        answer: JSON answer with doc_id/quote citation objects.
        documents: Original records keyed by ID. A lazy mapping is supported; it
            is consulted only when both counts are within their maxima.
        limits: Public maxima loaded by the caller, not from submitted settings.

    Returns:
        The two counts and any violations. A document cited several times
        counts once. Unknown IDs are violations.
    """
    citations = answer.get("citations", [])
    counts = {
        "citation_entries": len(citations),
        "source_documents": len({item["doc_id"] for item in citations}),
    }
    bounds = asdict(limits)
    violations = [
        f"{name} exceeds {bounds[name]}"
        for name, value in counts.items()
        if value > bounds[name]
    ]
    # Reject citation amplification before looking up even a single original.
    if violations:
        return EvidenceUsage(counts, tuple(violations))
    for identity in dict.fromkeys(item["doc_id"] for item in citations):
        if documents.get(identity) is None:
            violations.append(f"Unknown source document: {identity}")
    return EvidenceUsage(counts, tuple(violations))
