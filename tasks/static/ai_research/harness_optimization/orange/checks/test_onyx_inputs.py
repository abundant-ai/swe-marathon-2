"""Authenticate prepared Onyx inputs and the evidence-backed public split."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from prepare_data import public_references, split_questions, write_json
from private_cases import read_source_cases
from task_paths import PUBLIC_CASES, TASK_ROOT
from verifier import inputs
from verifier.contracts import EvaluationError
from verifier.corpus import IndexedCorpus, file_hash
from verifier.dataset import DATASET_ID, DATASET_REVISION


@pytest.fixture
def small_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a hashed two-record input set with the production file formats.

    Args:
        tmp_path: Isolated private data directory.
        monkeypatch: Reduce only expected fixture counts, never runtime defaults.

    Returns:
        Private directory suitable for exercising the real input loader.
    """
    monkeypatch.setattr(inputs, "DOCUMENT_COUNT", 2)
    monkeypatch.setattr(inputs, "QUESTION_COUNT", 2)
    monkeypatch.setattr(inputs, "ORIGINAL_QUESTION_COUNT", 2)
    monkeypatch.setattr(inputs, "EXTENSION_QUESTION_COUNT", 0)
    monkeypatch.setattr(inputs, "PUBLIC_QUESTION_COUNT", 1)
    corpus = tmp_path / "corpus.json"
    rows = [
        {"doc_id": f"d{i}", "source_type": "slack", "title": "Title", "content": "Body"}
        for i in range(2)
    ]
    with (
        corpus.open("wb") as stream,
        sqlite3.connect(corpus.with_suffix(".index.sqlite")) as index,
    ):
        index.execute(
            "CREATE TABLE records (doc_id TEXT PRIMARY KEY, ordinal INTEGER, offset INTEGER, length INTEGER, body_sha256 TEXT)"
        )
        stream.write(b"[")
        for i, row in enumerate(rows):
            if i:
                stream.write(b",")
            encoded = json.dumps(row).encode()
            index.execute(
                "INSERT INTO records VALUES (?,?,?,?,?)",
                (row["doc_id"], i, stream.tell(), len(encoded), "fixture"),
            )
            stream.write(encoded)
        stream.write(b"]")
    cases = [
        {
            "question_id": i,
            "question": "What?",
            "question_type": "basic",
            "gold_answer": "Body",
            "answer_facts": ["Body"],
            "expected_doc_ids": [f"d{i}"],
        }
        for i in range(2)
    ]
    write_json(tmp_path / "cases.json", cases)
    write_json(
        tmp_path / "manifest.json",
        {
            "dataset": DATASET_ID,
            "revision": DATASET_REVISION,
            "corpus_records": 2,
            "questions": 2,
            "public_question_ids": ["public"],
            "source_question_ids": ["q0", "q1"],
            "corpus_sha256": file_hash(corpus),
            "index_sha256": file_hash(corpus.with_suffix(".index.sqlite")),
            "cases_sha256": file_hash(tmp_path / "cases.json"),
        },
    )
    return tmp_path


def test_original_gold_fields_survive_input_adapter(small_private: Path) -> None:
    """Preserve native reference prose, facts, and IDs without custom rubric rewriting.

    Args:
        small_private: Complete synthetic indexed private inputs.
    """
    _, cases, _ = inputs.load_inputs(small_private)
    assert [case.question_id for case in cases] == [0, 1]
    assert cases[0].reference == "Body"
    assert cases[0].answer_facts == ("Body",)
    assert cases[0].expected_doc_ids == ("d0",)
    assert IndexedCorpus(small_private / "corpus.json")["d1"]["content"] == "Body"


@pytest.mark.parametrize(
    "filename", ["corpus.json", "corpus.index.sqlite", "cases.json"]
)
def test_tampered_private_artifact_is_rejected(
    small_private: Path, filename: str
) -> None:
    """Reject a changed corpus, offset index, or gold case file before evaluating.

    Args:
        small_private: Initially valid private input set.
        filename: Artifact whose bytes are changed without updating provenance.
    """
    with (small_private / filename).open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(EvaluationError, match="Hash mismatch"):
        inputs.load_inputs(small_private)


@pytest.mark.parametrize(
    "change",
    [
        "overlap",
        "duplicate",
        "string_id",
        "numeric_string_id",
        "boolean_id",
        "one_based",
        "reordered",
        "missing_source_ids",
        "duplicate_source_id",
        "unknown_evidence",
        "missing_fact",
        "wrong_revision",
    ],
)
def test_invalid_split_or_gold_metadata_is_rejected(
    small_private: Path, change: str
) -> None:
    """Validate semantic input structure even when the manifest hashes match.

    Args:
        small_private: Initially valid private inputs.
        change: Invalid split or gold structure to introduce.
    """
    manifest = json.loads((small_private / "manifest.json").read_text())
    cases = json.loads((small_private / "cases.json").read_text())
    if change == "overlap":
        manifest["public_question_ids"] = ["q0"]
    elif change == "duplicate":
        cases[1]["question_id"] = 0
    elif change == "string_id":
        cases[0]["question_id"] = "q0"
    elif change == "numeric_string_id":
        cases[0]["question_id"] = "0"
    elif change == "boolean_id":
        cases[1]["question_id"] = True
    elif change == "one_based":
        for index, case in enumerate(cases):
            case["question_id"] = index + 1
    elif change == "reordered":
        cases.reverse()
    elif change == "missing_source_ids":
        del manifest["source_question_ids"]
    elif change == "duplicate_source_id":
        manifest["source_question_ids"] = ["q0", "q0"]
    elif change == "unknown_evidence":
        cases[0]["expected_doc_ids"] = ["absent"]
    elif change == "missing_fact":
        cases[0]["answer_facts"] = [None]
    else:
        manifest["revision"] = "another-version"
    manifest["cases_sha256"] = write_json(small_private / "cases.json", cases)
    write_json(small_private / "manifest.json", manifest)
    with pytest.raises(EvaluationError):
        inputs.load_inputs(small_private)


def test_actual_public_split_is_reproducible() -> None:
    """Recreate the same 50/450 IDs without access to any model or hidden rubric."""
    private = TASK_ROOT / "tests/private/cases.json"
    if not private.is_file():
        pytest.skip("Prepare Onyx data first")
    public = json.loads(PUBLIC_CASES.read_text())
    all_cases = sorted(
        read_source_cases()[: inputs.ORIGINAL_QUESTION_COUNT] + public,
        key=lambda row: row["question_id"],
    )
    selected, held_out = split_questions(all_cases)
    assert len(selected) == 50 and len(held_out) == 450
    assert {row["question_id"] for row in selected} == {
        row["question_id"] for row in public
    }


def test_public_references_do_not_identify_their_source() -> None:
    """Keep source IDs, categories and source field names out of candidate files."""
    examples = TASK_ROOT / "environment/resources/examples"
    references = json.loads((examples / "references.json").read_text())
    questions = json.loads((examples / "questions.json").read_text())
    public = json.loads(PUBLIC_CASES.read_text())
    # The candidate file is exactly the renderer's output for the author copy.
    assert references == public_references(public)
    assert [row["question"] for row in questions] == [row["question"] for row in public]
    assert all(
        set(row)
        == {
            "question_id",
            "question",
            "reference_answer",
            "expected_facts",
            "supporting_doc_ids",
        }
        for row in references
    )
    visible = (examples / "references.json").read_text() + (
        examples / "questions.json"
    ).read_text()
    resources = TASK_ROOT / "environment/resources"
    visible += (resources / "README.md").read_text() + (
        resources / "resources.json"
    ).read_text()
    source_ids = {row["question_id"] for row in public}
    # Category values such as "basic" are ordinary words, so check the field name.
    for marker in (
        *source_ids,
        "question_type",
        "upstream_question_id",
        "gold_answer",
        "answer_facts",
        "expected_doc_ids",
        DATASET_ID,
        "EnterpriseRAG",
    ):
        assert marker not in visible, marker


def test_all_colliding_source_records_are_retained() -> None:
    """Confirm every merged ID retains both original titles and content fields."""
    private = TASK_ROOT / "experiment/corpus-selection/full"
    source = TASK_ROOT / "experiment/onyx-upstream"
    if not (private / "manifest.json").is_file() or not source.is_dir():
        pytest.skip("Prepared corpus and source checkout required")
    manifest = json.loads((private / "manifest.json").read_text())
    assert manifest["source_records"] - manifest["corpus_records"] == 4
    corpus = IndexedCorpus(private / "corpus.json")
    for collision in manifest["id_collisions"]:
        merged = corpus[collision["doc_id"]]
        for key in ("first_path", "second_path"):
            original = json.loads((source / collision[key]).read_text())
            assert str(original[original["title_field_name"]]) in merged["title"]
            for field in original["content_field_names"]:
                value = original[field]
                pieces = value if isinstance(value, list) else [value]
                assert all(str(piece) in merged["content"] for piece in pieces)
