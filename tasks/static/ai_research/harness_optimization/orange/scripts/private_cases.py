"""Read the packaged private cases by the identifiers they had at their source.

The packaged ``tests/private/cases.json`` numbers questions from zero. Author
tools that join cases to upstream questions, audits or frozen ledgers still work
in source-ID space, so they read the cases through this module.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from task_paths import TASK_ROOT

if str(TASK_ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(TASK_ROOT / "tests"))

from verifier.identities import SOURCE_IDS_KEY, source_cases

PRIVATE = TASK_ROOT / "tests/private"


def read_source_cases(private: Path = PRIVATE) -> list[dict[str, Any]]:
    """Load the packaged cases with their source question IDs restored.

    Called by author scripts in place of parsing cases.json directly whenever
    they key records by source ID. It reads two files and writes nothing.

    Args:
        private: Prepared verifier-only directory holding cases.json and the
            manifest.json that lists ``source_question_ids`` in case order.

    Returns:
        New case records in file order, identical to the packaged ones except
        that ``question_id`` is the source string instead of the position.

    Raises:
        OSError: Either file is missing.
        KeyError: The manifest predates zero-based IDs and has no source list.
        ValueError: The cases are not numbered from zero or the source list
            does not cover them one to one.
    """
    rows = json.loads((private / "cases.json").read_text())
    manifest = json.loads((private / "manifest.json").read_text())
    return source_cases(rows, manifest[SOURCE_IDS_KEY])
