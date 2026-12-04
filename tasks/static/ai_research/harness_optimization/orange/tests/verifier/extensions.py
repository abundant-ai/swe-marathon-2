"""Authenticate appended questions without silently replacing original references."""

from __future__ import annotations

import collections
import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

FAMILIES = frozenset(
    {
        "dependent_chains",
        "branching_decisions",
        "temporal_versions",
        "bounded_aggregation",
        "remediation_outcomes",
    }
)


def record_hash(records: Sequence[Mapping[str, Any]]) -> str:
    """Hash case records using the frozen release's canonical JSON encoding.

    Args:
        records: Ordered original or extension cases from trusted private inputs.

    Returns:
        SHA-256 digest matching the independently frozen case artifact.
    """
    return hashlib.sha256(
        (json.dumps(list(records), ensure_ascii=False, indent=2) + "\n").encode()
    ).hexdigest()


def validate_extension(
    rows: Sequence[Mapping[str, Any]],
    manifest: Mapping[str, Any],
    original_count: int,
    extension_count: int,
) -> Mapping[str, str]:
    """Check immutable originals, extension membership, source identity, and families.

    Args:
        rows: Ordered private cases; original records must remain the prefix.
        manifest: Trusted release metadata with the frozen extension's hashes.
        original_count: Number of original private questions in this release.
        extension_count: Expected appended question count; zero allows small fixtures.

    Returns:
        Stable extension question IDs mapped to their private family names.

    Raises:
        ValueError: Any count, family assignment, source hash, or case hash differs.
    """
    if len(rows) != original_count + extension_count:
        raise ValueError("Incorrect original/extension denominator")
    if extension_count == 0:
        if manifest.get("extension"):
            raise ValueError("Unexpected extension metadata")
        return {}
    extension = manifest.get("extension")
    if not isinstance(extension, dict) or extension.get("version") not in {
        "dependent-retrieval-v1",
        "dependent-retrieval-v2",
        "dependent-retrieval-v3",
        "dependent-retrieval-v4",
    }:
        raise ValueError("Missing or unsupported private extension")
    if extension["original_cases_sha256"] != record_hash(rows[:original_count]):
        raise ValueError("Original reference records changed")
    if extension["files"]["cases.json"] != record_hash(rows[original_count:]):
        raise ValueError("Frozen extension cases changed")
    if extension["corpus_sha256"] != manifest["corpus_sha256"]:
        raise ValueError("Extension uses a different source corpus")
    families = extension["families"]
    identities = {row["question_id"] for row in rows[original_count:]}
    if (
        not isinstance(families, dict)
        or set(families) != identities
        or len(identities) != extension_count
        or extension["questions"] != extension_count
    ):
        raise ValueError("Extension family membership is incomplete")
    counts = dict(collections.Counter(families.values()))
    if (
        set(counts) != FAMILIES
        or set(counts.values()) != {extension_count // len(FAMILIES)}
        or counts != extension["family_counts"]
    ):
        raise ValueError("Extension family distribution changed")
    if any(
        row["question_type"] != "multi_hop"
        or not row["answer_facts"]
        or len(set(row["expected_doc_ids"])) < 4
        for row in rows[original_count:]
    ):
        raise ValueError("Extension lost necessary facts or evidence")
    return families
