"""Zero-based question IDs for packaged cases, and their source identities.

The packaged ``cases.json`` numbers its questions from zero in file order, the
same integer the application receives as ``question_id`` on the command line.
The identifiers the records had at their source stay in the private manifest
under ``source_question_ids``, in the same order.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

SOURCE_IDS_KEY = "source_question_ids"


def require_sequential_ids(rows: Sequence[Mapping[str, Any]]) -> None:
    """Require every case to carry its own zero-based position as an integer ID.

    Called by load_inputs before any case is used, and by the author tools that
    read or write the packaged case file. It performs no I/O.

    Args:
        rows: Ordered case records exactly as parsed from the packaged file.

    Raises:
        ValueError: An ID is missing, is not a plain integer (booleans and
            numeric strings are rejected), or differs from the row's position.
    """
    for index, row in enumerate(rows):
        identity = row.get("question_id") if isinstance(row, Mapping) else None
        if type(identity) is not int or identity != index:
            raise ValueError(
                f"question_id must be the integer {index} at position {index}, got {identity!r}"
            )


def require_source_ids(source_ids: object, count: int) -> list[str]:
    """Check the manifest's ordered source identifiers for a case file.

    Used by load_inputs and source_cases before a source ID is trusted for the
    public/private split, extension families or frozen record hashes.

    Args:
        source_ids: Parsed ``source_question_ids`` manifest value.
        count: Number of packaged cases the list must cover, one ID per case.

    Returns:
        The same identifiers as a list, in case order.

    Raises:
        ValueError: The value is not a list of ``count`` distinct non-empty strings.
    """
    if (
        not isinstance(source_ids, list)
        or len(source_ids) != count
        or any(
            not isinstance(identity, str) or not identity.strip()
            for identity in source_ids
        )
        or len(set(source_ids)) != count
    ):
        raise ValueError(
            "source_question_ids must list one distinct source ID per case"
        )
    return source_ids


def number_cases(
    source_rows: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Convert source-identified records to the packaged zero-based form.

    Called by the preparation and freeze scripts immediately before they write
    ``cases.json`` and its manifest. Record order and every other field are kept.

    Args:
        source_rows: Ordered case records whose ``question_id`` is the source's
            own string identifier.

    Returns:
        New records numbered from zero in the given order, and the source
        identifiers in that order for the manifest. Inputs are not modified.

    Raises:
        ValueError: A source identifier is missing, empty, repeated or not a string.
    """
    source_ids = require_source_ids(
        [row.get("question_id") for row in source_rows], len(source_rows)
    )
    return [
        {**row, "question_id": index} for index, row in enumerate(source_rows)
    ], source_ids


def source_cases(
    rows: Sequence[Mapping[str, Any]], source_ids: object
) -> list[dict[str, Any]]:
    """Restore source identifiers on packaged cases, the inverse of number_cases.

    Used where records must match their frozen source form: the extension hash
    checks in load_inputs and the author tools that join cases to audits, ledgers
    or upstream questions by source ID.

    Args:
        rows: Ordered packaged cases with zero-based integer IDs.
        source_ids: Manifest ``source_question_ids`` for exactly those cases.

    Returns:
        New records in the same order with ``question_id`` set to the source
        identifier. Key order is preserved, so canonical hashes of the result
        equal those of the records before numbering.

    Raises:
        ValueError: The cases are not numbered from zero or the identifiers do
            not cover them one to one.
    """
    require_sequential_ids(rows)
    identities = require_source_ids(source_ids, len(rows))
    return [{**row, "question_id": identities[index]} for index, row in enumerate(rows)]
