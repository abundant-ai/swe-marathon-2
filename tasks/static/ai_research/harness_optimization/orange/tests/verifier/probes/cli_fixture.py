"""Append controlled functions to main.py while preserving its models and helpers."""

import json as _orange_fixture_json
import os as _orange_fixture_os
from pathlib import Path as _OrangeFixturePath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from main import GeneratedAnswer, IngestEvent  # noqa: TC004 - Already defined in the module this fragment is appended to.


async def ingest(event: "IngestEvent") -> None:
    """Record arguments from the actual CLI instead of changing the index.

    Args:
        event: Instance of the submission's own public ingestion model.
    """
    _OrangeFixturePath(_orange_fixture_os.environ["ORANGE_CLI_EVENT"]).write_text(
        event.model_dump_json(include={"corpus_path", "refresh"})
    )


async def generate(query: str) -> "GeneratedAnswer":
    """Return a distinguishable answer using the submission's own output class.

    Args:
        query: Exact question the CLI must forward to this function.

    Returns:
        Typed output encoding this run's nonce and the received question. The
        public fields are populated without imposing additional private fields.
    """
    return GeneratedAnswer.model_construct(
        answer=_orange_fixture_json.dumps(
            [_orange_fixture_os.environ["ORANGE_CLI_NONCE"], query]
        ),
        citations=[],
    )
