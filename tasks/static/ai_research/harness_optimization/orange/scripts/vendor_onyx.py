"""Vendor the exact EnterpriseRAG scoring functions without its generation stack."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import subprocess
from pathlib import Path

from task_paths import TASK_ROOT

REVISION = "d36685e273713975ee20299bbf1ab64165575b3c"
SELECTION = {
    "src/utils/json_extraction.py": ["extract_json_from_response"],
    "src/utils/eval_utils.py": [
        "_strip_dsid_references",
        "strip_answer_citations",
        "validate_single_fact",
        "dedupe_doc_ids",
    ],
    "src/scripts/answer_evaluation/metrics_based_eval.py": [
        "evaluate_answer_correctness",
        "score_answer",
        "compute_stats_for_group",
    ],
}
HEADER = '''"""Generated upstream excerpts. Do not edit; run scripts/vendor_onyx.py."""
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from verifier.onyx.transport import Message
from verifier.onyx.vendor.prompts import (
    ANSWER_CITATION_STRIPPING_PROMPT, ANSWER_WHOLISTIC_EVALUATION_PROMPT,
    INDIVIDUAL_FACT_VALIDATOR_PROMPT,
)

# The adapter binds a private model transport on each loaded module instance.
get_llm = None
_MAX_LLM_RETRIES = 3
_DSID_PATTERN = re.compile(r"dsid_[a-f0-9]+")
'''


def vendor(upstream: Path, destination: Path) -> None:
    """Extract byte-for-byte function definitions from a pinned Git object.

    Args:
        upstream: Local clone containing the pinned revision.
        destination: Trusted verifier vendor package to regenerate.

    Raises:
        ValueError: The upstream DSID constant or requested functions changed.
    """
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "ruff.toml").write_text(
        "# Keep pinned third-party function definitions and prompts byte-for-byte intact.\n"
        'force-exclude = true\nexclude = ["*.py"]\n'
    )
    bodies: list[str] = []
    provenance: dict[str, object] = {"revision": REVISION, "functions": {}}
    for path, names in SELECTION.items():
        source = subprocess.check_output(
            ["git", "-C", str(upstream), "show", f"{REVISION}:{path}"], text=True
        )
        nodes = {
            node.name: node
            for node in ast.parse(source).body
            if isinstance(node, ast.FunctionDef)
        }
        for name in names:
            body = ast.get_source_segment(source, nodes[name])
            if body is None:
                raise ValueError(f"Missing source for {name}")
            bodies.append(body)
            provenance["functions"][name] = {  # type: ignore[index]
                "path": path,
                "line": nodes[name].lineno,
                "sha256": hashlib.sha256(body.encode()).hexdigest(),
            }
        if path.endswith("eval_utils.py"):
            constant = next(
                node
                for node in ast.parse(source).body
                if isinstance(node, ast.Assign)
                and any(
                    isinstance(t, ast.Name) and t.id == "_DSID_PATTERN"
                    for t in node.targets
                )
            )
            dsid = ast.get_source_segment(source, constant)
    output = HEADER.replace('_DSID_PATTERN = re.compile(r"dsid_[a-f0-9]+")', dsid or "")
    (destination / "scoring.py").write_text(
        output + "\n\n" + "\n\n\n".join(bodies) + "\n"
    )
    prompt = subprocess.check_output(
        [
            "git",
            "-C",
            str(upstream),
            "show",
            f"{REVISION}:src/prompts/answer_evaluation.py",
        ]
    )
    (destination / "prompts.py").write_bytes(prompt)
    provenance["prompts_sha256"] = hashlib.sha256(prompt).hexdigest()
    provenance["scoring_sha256"] = hashlib.sha256(
        (destination / "scoring.py").read_bytes()
    ).hexdigest()
    (destination / "provenance.json").write_text(
        json.dumps(provenance, indent=2) + "\n"
    )
    (destination / "__init__.py").write_text(
        '"""Pinned, unmodified EnterpriseRAG function definitions and prompts."""\n'
    )
    license_text = subprocess.check_output(
        ["git", "-C", str(upstream), "show", f"{REVISION}:LICENSE"], text=True
    )
    (destination / "UPSTREAM.md").write_text(
        f"# EnterpriseRAG-Bench evaluator\n\nSource: https://github.com/onyx-dot-app/EnterpriseRAG-Bench/tree/{REVISION}\n\n"
        "Function definitions are copied verbatim; imports are adapted to our model transport. "
        "Prompts are copied verbatim. The adapter uses the upstream fixed-gold (`--no-correction`) path. "
        "Regenerate with `scripts/vendor_onyx.py`. Function and file hashes are in `provenance.json`.\n\n"
        + license_text
    )


def main() -> None:
    """Regenerate the vendored evaluator from an author-provided upstream clone."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--onyx", type=Path, required=True)
    args = parser.parse_args()
    vendor(args.onyx, TASK_ROOT / "tests/verifier/onyx/vendor")


if __name__ == "__main__":
    main()
