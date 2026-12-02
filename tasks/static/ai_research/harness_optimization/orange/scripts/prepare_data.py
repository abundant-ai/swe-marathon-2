"""Prepare pinned sources and install a screened 2,000/50,000-document release."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

from task_paths import TASK_ROOT
from vendor_onyx import REVISION

sys.path.insert(0, str(TASK_ROOT / "tests"))

from verifier.identities import SOURCE_IDS_KEY, number_cases

SAMPLE_SEED: Final = 20261112
PUBLIC_QUESTION_COUNT: Final = 50
# Author-only source records for the public examples; never packaged.
PUBLIC_CASES: Final = Path("scripts/public_cases.json")
SOURCE_KEYS: Final = (
    "confluence",
    "fireflies",
    "github",
    "gmail",
    "google_drive",
    "hubspot",
    "jira",
    "linear",
    "slack",
)


def file_hash(path: Path) -> str:
    """Hash large prepared inputs without loading them into memory.

    Args:
        path: Existing source or generated file.

    Returns:
        SHA-256 of the exact bytes.
    """
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, value: Any) -> str:
    """Write a deterministic JSON artifact and return its byte hash.

    Args:
        path: Destination, whose parent is created when needed.
        value: JSON-serializable public or private data.

    Returns:
        SHA-256 of the generated file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    return file_hash(path)


def public_references(public: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Render the candidate-visible references without source-dataset markers.

    Args:
        public: Unchanged source question records chosen for the public sample,
            in CLI order.

    Returns:
        One record per example, joined to questions.json by its zero-based ID.
        Answers, facts and document IDs are verbatim. The source question ID,
        question category and source field names are omitted, so the file does
        not identify the dataset it came from.
    """
    return [
        {
            "question_id": index,
            "question": row["question"],
            "reference_answer": row["gold_answer"],
            "expected_facts": row["answer_facts"],
            "supporting_doc_ids": row["expected_doc_ids"],
        }
        for index, row in enumerate(public)
    ]


def split_questions(
    questions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Choose reproducible public examples with finite, explicitly listed evidence.

    Args:
        questions: The 500 unchanged upstream question objects.

    Returns:
        Fifty public cases, stratified across evidence-backed categories using
        largest remainders, and the remaining 450 cases in original order.
        Corpus-wide and no-evidence questions remain private.
    """
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in questions:
        if row["expected_doc_ids"]:
            groups[row["question_type"]].append(row)
    total = sum(map(len, groups.values()))
    allocation = {
        name: len(rows) * PUBLIC_QUESTION_COUNT // total
        for name, rows in groups.items()
    }
    remainder = sorted(
        groups,
        key=lambda name: (-(len(groups[name]) * PUBLIC_QUESTION_COUNT % total), name),
    )
    for name in remainder[: PUBLIC_QUESTION_COUNT - sum(allocation.values())]:
        allocation[name] += 1
    rng = random.Random(SAMPLE_SEED)
    selected = {
        row["question_id"]
        for name in sorted(groups)
        for row in rng.sample(groups[name], allocation[name])
    }
    return (
        [row for row in questions if row["question_id"] in selected],
        [row for row in questions if row["question_id"] not in selected],
    )


def normalized_records(
    upstream: Path, paths: list[str]
) -> Iterator[tuple[str, dict[str, str]]]:
    """Use Onyx's own title/content extraction and preserve original IDs.

    Args:
        upstream: Pinned local repository checkout.
        paths: Deterministically ordered source document JSON paths.

    Yields:
        Original path and normalized Orange record, without truncating content.
    """
    spec = importlib.util.spec_from_file_location(
        "onyx_document_content", upstream / "src/utils/document_content.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    extract: Callable[[dict[str, Any]], tuple[str, str]] = (
        module.extract_document_content
    )
    for name in paths:
        raw = json.loads((upstream / name).read_text())
        title, content = extract(raw)
        yield (
            name,
            {
                "doc_id": raw["dataset_doc_uuid"],
                "source_type": name.split("/")[2],
                "title": title,
                "content": content,
            },
        )


def index_corpus(upstream: Path, paths: list[str], corpus_path: Path) -> dict[str, Any]:
    """Stream records to JSON and an offset index, retaining every colliding record.

    Args:
        upstream: Pinned source checkout.
        paths: All source document paths in Git order.
        corpus_path: Private JSON array destination.

    Returns:
        Counts and collision provenance. Four upstream ID collisions become four
        combined records; all original titles and bodies are retained.
    """
    corpus_path.parent.mkdir(parents=True, exist_ok=True)
    staging = corpus_path.with_suffix(".build.sqlite")
    staging.unlink(missing_ok=True)
    db = sqlite3.connect(staging)
    db.execute(
        "CREATE TABLE documents (doc_id TEXT PRIMARY KEY, ordinal INTEGER, path TEXT, payload TEXT)"
    )
    collisions: list[dict[str, str]] = []
    source_counts: Counter[str] = Counter()
    for ordinal, (path, row) in enumerate(normalized_records(upstream, paths)):
        source_counts[row["source_type"]] += 1
        previous = db.execute(
            "SELECT path, payload FROM documents WHERE doc_id=?", (row["doc_id"],)
        ).fetchone()
        if previous is None:
            db.execute(
                "INSERT INTO documents VALUES (?,?,?,?)",
                (row["doc_id"], ordinal, path, json.dumps(row, ensure_ascii=False)),
            )
        else:
            old = json.loads(previous[1])
            collisions.append(
                {
                    "doc_id": row["doc_id"],
                    "first_path": previous[0],
                    "second_path": path,
                }
            )
            merged = {
                "doc_id": row["doc_id"],
                "source_type": "+".join(
                    dict.fromkeys([old["source_type"], row["source_type"]])
                ),
                "title": old["title"] + " | " + row["title"],
                "content": f"Source record: {previous[0]}\nTitle: {old['title']}\n{old['content']}\n\nSource record: {path}\nTitle: {row['title']}\n{row['content']}",
            }
            db.execute(
                "UPDATE documents SET payload=? WHERE doc_id=?",
                (json.dumps(merged, ensure_ascii=False), row["doc_id"]),
            )
        if ordinal and ordinal % 100000 == 0:
            db.commit()
            print(f"Normalized {ordinal:,} records", flush=True)
    db.commit()
    index_path = corpus_path.with_suffix(".index.sqlite")
    index_path.unlink(missing_ok=True)
    index = sqlite3.connect(index_path)
    index.execute(
        "CREATE TABLE records (doc_id TEXT PRIMARY KEY, ordinal INTEGER UNIQUE, offset INTEGER, length INTEGER, body_sha256 TEXT)"
    )
    with corpus_path.open("wb") as stream:
        stream.write(b"[\n")
        count = 0
        for identity, payload in db.execute(
            "SELECT doc_id, payload FROM documents ORDER BY ordinal"
        ):
            if count:
                stream.write(b",\n")
            encoded = payload.encode()
            body_hash = hashlib.sha256(
                json.loads(payload)["content"].encode()
            ).hexdigest()
            index.execute(
                "INSERT INTO records VALUES (?,?,?,?,?)",
                (identity, count, stream.tell(), len(encoded), body_hash),
            )
            stream.write(encoded)
            count += 1
        stream.write(b"\n]\n")
    index.commit()
    index.close()
    db.close()
    staging.unlink()
    return {
        "source_records": len(paths),
        "corpus_records": count,
        "source_counts": dict(sorted(source_counts.items())),
        "id_collisions": collisions,
    }


def prepare_data(
    onyx_root: Path, task_root: Path, selection_path: Path | None = None
) -> dict[str, Any]:
    """Normalize full sources, preserve the fixed QA split, then install a screened plan.

    Without a plan, prepare only author source artifacts and question files so
    mining can run. Runtime corpus installation requires a complete calibrated
    plan; there is no fallback to random or unreviewed distractors.

    Args:
        onyx_root: Clean checkout at the pinned EnterpriseRAG Git revision.
        task_root: Static Orange task receiving ignored generated artifacts.
        selection_path: Completed author selection plan, or None for source preparation.

    Returns:
        Source-preparation status or complete installed release provenance.

    Raises:
        ValueError: Revision, upstream counts, evidence IDs, or split is invalid,
            or the destination already contains a frozen private extension.
    """
    installed = task_root / "tests/private/manifest.json"
    if installed.exists() and json.loads(installed.read_text()).get("extension"):
        raise ValueError(
            "Base preparation cannot overwrite a frozen private extension; prepare into a fresh task directory"
        )
    revision = subprocess.check_output(
        ["git", "-C", str(onyx_root), "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != REVISION:
        raise ValueError(f"Expected EnterpriseRAG revision {REVISION}")
    dirty = subprocess.run(
        [
            "git",
            "-C",
            str(onyx_root),
            "diff",
            "--quiet",
            REVISION,
            "--",
            "generated_data/sources",
            "questions.jsonl",
            "src/utils/document_content.py",
        ],
        check=False,
    )
    if dirty.returncode != 0:
        raise ValueError("Onyx source files differ from the pinned revision")
    paths = [
        name
        for name in subprocess.check_output(
            [
                "git",
                "-C",
                str(onyx_root),
                "ls-tree",
                "-r",
                "--name-only",
                "HEAD",
                "generated_data/sources",
            ],
            text=True,
        ).splitlines()
        if name.endswith(".json")
    ]
    questions = [
        json.loads(line)
        for line in (onyx_root / "questions.jsonl").read_text().splitlines()
        if line.strip()
    ]
    if (
        len(paths) != 511962
        or len(questions) != 500
        or len({row["question_id"] for row in questions}) != 500
    ):
        raise ValueError("Unexpected upstream corpus or question counts")
    public, private_questions = split_questions(questions)
    private = task_root / "tests/private"
    full = task_root / "experiment/corpus-selection/full"
    full.mkdir(parents=True, exist_ok=True)
    source = full / "corpus.json"
    source_manifest = full / "manifest.json"
    if source_manifest.is_file():
        metadata = json.loads(source_manifest.read_text())
        if (
            metadata.get("revision") != revision
            or metadata["corpus_sha256"] != file_hash(source)
            or metadata["index_sha256"]
            != file_hash(source.with_suffix(".index.sqlite"))
        ):
            raise ValueError(
                "Cached full source corpus does not match its pinned manifest"
            )
    else:
        metadata = index_corpus(onyx_root, paths, source)
        metadata.update(
            {
                "revision": revision,
                "corpus_sha256": file_hash(source),
                "index_sha256": file_hash(source.with_suffix(".index.sqlite")),
            }
        )
        write_json(source_manifest, metadata)
    with sqlite3.connect(source.with_suffix(".index.sqlite")) as index:
        ids = {row[0] for row in index.execute("SELECT doc_id FROM records")}
    if not all(set(row["expected_doc_ids"]) <= ids for row in questions):
        raise ValueError("Question evidence absent from corpus")
    sample = task_root / "environment/data/corpus.json"
    examples = task_root / "environment/resources/examples"
    public_inputs = [
        {"question_id": index, "question": row["question"]}
        for index, row in enumerate(public)
    ]
    write_json(examples / "questions.json", public_inputs)
    write_json(examples / "references.json", public_references(public))
    # Source IDs, categories and field names stay with the author tools.
    write_json(task_root / PUBLIC_CASES, public)
    # Packaged cases are numbered from zero; their source IDs go in the manifest.
    numbered_cases, source_ids = number_cases(private_questions)
    write_json(private / "cases.json", numbered_cases)
    if selection_path is None:
        return {
            "status": "source_prepared_selection_required",
            "full_corpus": str(source),
            "questions": len(questions),
            "public_questions": len(public),
        }
    from corpus_selection.materialize import load_verified_plan, write_subset
    from corpus_selection.models import Question

    typed_questions = sorted(
        (Question.model_validate(row) for row in questions),
        key=lambda row: row.question_id,
    )
    plan = load_verified_plan(
        selection_path, source, typed_questions, {row["question_id"] for row in public}
    )
    size, evidence_count = len(plan.public_doc_ids), len(plan.public_evidence_doc_ids)
    with tempfile.TemporaryDirectory(
        prefix="subset-build-", dir=task_root / "experiment"
    ) as staging_name:
        staging = Path(staging_name)
        counts = write_subset(
            source,
            set(plan.evaluation_doc_ids),
            staging / "private/corpus.json",
            indexed=True,
        )
        write_subset(
            source,
            set(plan.public_doc_ids),
            staging / "public/corpus.json",
            indexed=False,
        )
        sample.parent.mkdir(parents=True, exist_ok=True)
        for staged, target in (
            (staging / "private/corpus.json", private / "corpus.json"),
            (staging / "private/corpus.index.sqlite", private / "corpus.index.sqlite"),
            (staging / "public/corpus.json", sample),
        ):
            os.replace(staged, target)
    hashes = {
        "corpus_sha256": file_hash(private / "corpus.json"),
        "index_sha256": file_hash(private / "corpus.index.sqlite"),
        "cases_sha256": write_json(private / "cases.json", numbered_cases),
        "sample_sha256": file_hash(sample),
        "public_questions_sha256": file_hash(examples / "questions.json"),
        "public_references_sha256": file_hash(examples / "references.json"),
    }
    manifest = {
        "dataset": "onyx-dot-app/EnterpriseRAG-Bench",
        "revision": revision,
        "source_records": metadata["source_records"],
        "full_corpus_records": metadata["corpus_records"],
        "source_counts": metadata["source_counts"],
        "id_collisions": metadata["id_collisions"],
        "corpus_records": len(plan.evaluation_doc_ids),
        "selected_source_counts": counts,
        "referenced_records": len(plan.referenced_doc_ids),
        "distractor_records": len(plan.distractor_records),
        "selection_sha256": file_hash(selection_path),
        "source_corpus_sha256": plan.source_sha256,
        "questions_without_references": plan.questions_without_references,
        **hashes,
        "questions": len(private_questions),
        "source_questions": len(questions),
        "public_questions": len(public),
        "public_question_ids": [row["question_id"] for row in public],
        SOURCE_IDS_KEY: source_ids,
        "sample_records": size,
        "sample_fraction": size / len(plan.evaluation_doc_ids),
        "sample_seed": SAMPLE_SEED,
        "public_evidence_records": evidence_count,
        "source_questions_sha256": file_hash(onyx_root / "questions.jsonl"),
        "public_question_types": dict(Counter(row["question_type"] for row in public)),
        "private_question_types": dict(
            Counter(row["question_type"] for row in private_questions)
        ),
    }
    write_json(private / "manifest.json", manifest)
    write_json(
        task_root / "environment/resources/corpus/manifest.json",
        {
            key: manifest[key]
            for key in (
                "sample_records",
                "sample_sha256",
                "public_questions",
                "public_evidence_records",
                "public_questions_sha256",
                "public_references_sha256",
            )
        },
    )
    # The former dataset's private rubric is not an input to this evaluator.
    (private / "rubrics.json").unlink(missing_ok=True)
    return manifest


def main() -> None:
    """Prepare a pinned checkout and print only dataset counts and provenance."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--onyx", type=Path, required=True)
    parser.add_argument(
        "--selection",
        type=Path,
        help="Completed corpus-selection plan; omit to prepare author sources only",
    )
    args = parser.parse_args()
    manifest = prepare_data(
        args.onyx.resolve(),
        TASK_ROOT,
        args.selection.resolve() if args.selection else None,
    )
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
