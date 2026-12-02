"""Freeze reviewed private slots without using any solver performance."""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

TASK = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(TASK / "scripts"),
    str(TASK / "tests"),
    str(TASK / "environment/resources"),
    str(TASK / "environment/broker"),
]

from private_cases import read_source_cases
from verifier.corpus import IndexedCorpus, file_hash
from verifier.identities import SOURCE_IDS_KEY, number_cases

from multihop.evidence import (
    canonical_citations,
    source_ids,
    validate_draft,
    validate_review,
)
from multihop.limits import EvidenceLimits
from multihop.models import Draft, ReviewDecision


def encoded(value: object) -> bytes:
    """Serialize a release artifact deterministically.

    Args:
        value: JSON-compatible private data.

    Returns:
        UTF-8 JSON bytes with a final newline.
    """
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def freeze(directory: Path, version: str) -> dict[str, Any]:
    """Revalidate all predetermined slots and write an immutable frozen pack.

    Args:
        directory: Author run with preregistration and all 60 reviewed drafts.
        version: Explicit release identity, retained in the immutable manifest.

    Returns:
        Freeze metadata with hashes, source counts, and admission limitations.

    Raises:
        ValueError: Inputs changed, a slot is missing, or source review fails.
    """
    registration = json.loads((directory / "preregistered-slots.json").read_text())
    private = TASK / "tests/private"
    if file_hash(private / "corpus.json") != registration["corpus_sha256"]:
        raise ValueError("The registered corpus changed")
    original_path = directory / "original-cases.json"
    if not original_path.exists():
        original_path.write_bytes((private / "cases.json").read_bytes())
    if file_hash(original_path) != registration["original_cases_sha256"]:
        raise ValueError("Original gold records do not match preregistration")
    corpus = IndexedCorpus(private / "corpus.json")
    # The limits in force when the extension was frozen. Scored answers no
    # longer have citation limits; these only bound a reference's own evidence.
    limits = EvidenceLimits(citation_entries=64, source_documents=20)
    prior_records = {}
    if version == "dependent-retrieval-v4":
        source = directory.parent / "difficult-questions-v3/frozen"
        revision = json.loads((directory / "revision.json").read_text())
        previous_manifest = json.loads((source / "manifest.json").read_text())
        if (
            file_hash(source / "manifest.json") != revision["source_manifest_sha256"]
            or file_hash(source / "ledger.json")
            != previous_manifest["files"]["ledger.json"]
        ):
            raise ValueError("Previous release ledger identity changed")
        prior_records = {
            r["question_id"]: r
            for r in json.loads((source / "ledger.json").read_text())
        }
    ledger, cases, answers, calibration = [], [], [], []
    for slot in registration["slots"]:
        path = directory / f"{slot['question_id']}.accepted.json"
        if not path.exists():
            raise ValueError(f"Unresolved preregistered slot: {slot['question_id']}")
        record = json.loads(path.read_text())
        if any(record[key] != value for key, value in slot.items()):
            raise ValueError(f"Slot identity changed: {path.name}")
        draft = Draft.model_validate(record["draft"])
        validate_review(draft, ReviewDecision.model_validate(record["review"]))
        if version in {"dependent-retrieval-v2", "dependent-retrieval-v3"}:
            revision = record.get("correction_revision", record["reference_revision"])[
                "review"
            ]
            indices = list(range(len(draft.facts)))
            if (
                revision["problems"]
                or not revision["scope_preserved"]
                or sorted(revision["gold_entails_fact_indices"]) != indices
                or sorted(revision["question_requires_fact_indices"]) != indices
            ):
                raise ValueError(
                    "Revised references lack complete entailment and necessity review"
                )
        if prior_records:
            previous = prior_records[slot["question_id"]]
            if slot["role"] != "private" and record != previous:
                raise ValueError("Reserved calibration record changed")
            old = Draft.model_validate(previous["draft"])
            if draft.transitions != old.transitions or {
                s.doc_id for s in draft.necessary_sources
            } != {s.doc_id for s in old.necessary_sources}:
                raise ValueError(
                    "A dependency changed relative to the frozen source graph"
                )
        if version == "dependent-retrieval-v4" and slot["role"] == "private":
            audit = record["rewrite_audit"]
            if (
                audit["source_review"] != record["review"]
                or audit["incidental_or_missing_facts"]
                or audit["question_or_answer_issues"]
            ):
                raise ValueError(
                    f"Question rewrite lacks an affirmative source review: {path.name}"
                )
        evidence = validate_draft(draft, corpus, limits)
        if evidence != record["evidence"]:
            raise ValueError(f"Source provenance changed: {path.name}")
        expected_case = {
            "question_id": slot["question_id"],
            "question_type": "multi_hop",
            "question": draft.question,
            "gold_answer": draft.gold_answer,
            "answer_facts": [fact.fact for fact in draft.facts],
            "expected_doc_ids": source_ids(draft),
        }
        if record["case"] != expected_case:
            raise ValueError(f"Case differs from reviewed draft: {path.name}")
        expected_answer = {
            "question_id": int(slot["question_id"].removeprefix("qst_")),
            "question": draft.question,
            "answer": draft.gold_answer,
            "citations": canonical_citations(draft, corpus, limits),
        }
        if record["canonical_answer"] != expected_answer:
            raise ValueError(
                f"Canonical answer differs from the reviewed draft: {path.name}"
            )
        ledger.append(record)
        if slot["role"] == "private":
            cases.append(record["case"])
            answers.append(record["canonical_answer"])
        else:
            calibration.append(record)
    counts = collections.Counter(
        row["family"] for row in ledger if row["role"] == "private"
    )
    if (
        len(cases) != 50
        or len(calibration) != 10
        or len(counts) != 5
        or set(counts.values()) != {10}
    ):
        raise ValueError("Need 10 private and 2 calibration slots per family")
    if len({row["question"].strip().casefold() for row in cases}) != 50:
        raise ValueError("Duplicate private question text")
    files = {
        "cases.json": cases,
        "canonical-answers.json": answers,
        "calibration.json": calibration,
        "ledger.json": ledger,
    }
    manifest = {
        "version": version,
        "questions": len(cases),
        "original_cases_sha256": registration["original_cases_sha256"],
        "corpus_sha256": registration["corpus_sha256"],
        "families": {
            row["question_id"]: row["family"]
            for row in ledger
            if row["role"] == "private"
        },
        "family_counts": dict(counts),
        "files": {
            name: hashlib.sha256(encoded(value)).hexdigest()
            for name, value in files.items()
        },
        "selection": "Preregistered slots; source-quality review only; no solver outputs used.",
        "review_limitations": "Independent LLM source review is not human adjudication. Actual initial-batch coverage, solver difficulty and judge calibration require separate validation.",
    }
    revision_path = directory / "revision.json"
    if revision_path.exists():
        manifest["reference_revision"] = json.loads(revision_path.read_text())
    if version == "dependent-retrieval-v3":
        manifest["selection"] = (
            "Preregistered membership unchanged. Six user-approved source corrections after v2 testing; "
            "no case selection by solver score. Correction reviewers receive sources and references, not solver answers or scores."
        )
    if version == "dependent-retrieval-v4":
        manifest["selection"] = (
            "Same 50 scored cases and source graphs as v3. Rewritten prompts and essential "
            "answer facts reviewed against the originals. Ten reserved v3 cases retained."
        )
    destination = directory / "frozen"
    destination.mkdir(exist_ok=True)
    for name, value in {**files, "manifest.json": manifest}.items():
        path, content = destination / name, encoded(value)
        if path.exists() and path.read_bytes() != content:
            raise ValueError("Frozen pack changed; use a new version instead")
        path.write_bytes(content)
    return manifest


def install(directory: Path, manifest: dict[str, Any]) -> None:
    """Append frozen questions while preserving every original gold record.

    Args:
        directory: Fully frozen author run.
        manifest: Freeze metadata returned by freeze().

    The packaged cases are written with zero-based integer IDs in combined order;
    the source IDs of the same records are stored in the release manifest.

    Raises:
        ValueError: Existing release is neither original, explicitly superseded nor identical.
    """
    private = TASK / "tests/private"
    original = json.loads((directory / "original-cases.json").read_text())
    extension = json.loads((directory / "frozen/cases.json").read_text())
    combined = original + extension
    # Compare in source-ID space; the packaged file itself is numbered from zero.
    current = read_source_cases(private)
    previous_hash = manifest.get("reference_revision", {}).get(
        "supersedes_cases_sha256"
    )
    if (
        current not in (original, combined)
        and file_hash(private / "cases.json") != previous_hash
    ):
        raise ValueError("Refusing to replace a different private release")
    if current[: len(original)] != original:
        raise ValueError("Refusing to overwrite altered original gold records")
    release = json.loads((private / "manifest.json").read_text())
    public = json.loads((TASK / "scripts/public_cases.json").read_text())
    reference_ids = {
        identity for row in combined + public for identity in row["expected_doc_ids"]
    }
    release.setdefault("original_referenced_records", release["referenced_records"])
    release["referenced_records"] = len(reference_ids)
    release["distractor_records"] = release["corpus_records"] - len(reference_ids)
    numbered, source_ids = number_cases(combined)
    # Ship only what the verifier checks; authoring notes stay in the frozen pack.
    shipped = {
        key: manifest[key]
        for key in (
            "version",
            "questions",
            "original_cases_sha256",
            "corpus_sha256",
            "families",
            "family_counts",
        )
    }
    shipped["files"] = {"cases.json": manifest["files"]["cases.json"]}
    release.update(
        questions=len(combined),
        extension=shipped,
        cases_sha256=hashlib.sha256(encoded(numbered)).hexdigest(),
    )
    release[SOURCE_IDS_KEY] = source_ids
    release["private_question_types"] = dict(
        collections.Counter(row["question_type"] for row in combined)
    )
    (private / "cases.json").write_bytes(encoded(numbered))
    (private / "manifest.json").write_bytes(encoded(release))


def main() -> None:
    """Freeze first; install into runtime data only when explicitly requested."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--install", action="store_true")
    parser.add_argument(
        "--version",
        choices=[
            "dependent-retrieval-v1",
            "dependent-retrieval-v2",
            "dependent-retrieval-v3",
            "dependent-retrieval-v4",
        ],
        required=True,
    )
    args = parser.parse_args()
    manifest = freeze(args.directory, args.version)
    if args.install:
        install(args.directory, manifest)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
