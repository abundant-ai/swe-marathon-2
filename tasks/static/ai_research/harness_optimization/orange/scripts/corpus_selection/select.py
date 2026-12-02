"""Choose balanced, screened hard negatives and save an auditable selection plan."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
from collections import Counter, deque
from collections.abc import Iterator, Sequence
from contextlib import aclosing
from itertools import batched
from pathlib import Path

from openai import AsyncOpenAI
from private_cases import read_source_cases
from pydantic_ai.exceptions import UnexpectedModelBehavior
from task_paths import TASK_ROOT

from corpus_selection.mining import (
    build_search_index,
    embed_candidates,
    mine_candidates,
    mining_identity,
    open_cache,
    rank_candidates,
    source_hash,
)
from corpus_selection.models import (
    DocumentAssessment,
    Policy,
    Question,
    fingerprint,
    load_policy,
)
from corpus_selection.reviewed import load_reviewed_exclusions
from corpus_selection.screening import Candidate, Screener, accepted
from corpus_selection.screening_pool import ordered_screens


def ranked_round_robin(
    db: sqlite3.Connection,
    question_ids: Sequence[str],
    minimum_similarity: float,
    excluded: set[str],
) -> Iterator[tuple[str, str, str, float]]:
    """Interleave each question's hardest remaining candidates without duplication.

    Args:
        db: Completed semantic rankings.
        question_ids: Stable order of questions eligible to supply distractors.
        minimum_similarity: Explicit floor below which no candidate is accepted.
        excluded: Evidence and already selected IDs that cannot enter this pass.

    Yields:
        Document ID, primary question ID, chunk hash and cosine similarity. Each
        document appears once, keeping the first question to select it.
    """
    queues = deque(
        (
            identity,
            deque(
                db.execute(
                    "SELECT doc_id,chunk_hash,similarity FROM candidates WHERE question_id=? AND similarity>=? ORDER BY similarity DESC,doc_id",
                    (identity, minimum_similarity),
                ).fetchall()
            ),
        )
        for identity in question_ids
    )
    seen = set(excluded)
    while queues:
        question, rows = queues.popleft()
        while rows:
            identity, chunk, score = rows.popleft()
            if identity not in seen:
                seen.add(identity)
                yield identity, question, chunk, score
                break
        if rows:
            queues.append((question, rows))


def candidate_batches(
    screener: Screener,
    ranked: Iterator[tuple[str, str, str, float]],
    rejected: Counter[str],
) -> Iterator[tuple[Candidate, ...]]:
    """Apply global evidence exclusions before filling ranked screening batches.

    Args:
        screener: Full-source loader and conservative prechecks.
        ranked: Unique candidate records in their predetermined semantic order.
        rejected: Mutable author diagnostics counting each precheck exclusion.

    Yields:
        Nonempty batches within the configured documents-per-request limit.
    """
    for rows in batched(ranked, screener.policy.screen_documents_per_request):
        candidates = []
        for row in rows:
            candidate = screener.candidate(*row)
            reason = screener.precheck(candidate)
            if reason:
                rejected[reason] += 1
            else:
                candidates.append(candidate)
        if candidates:
            yield tuple(candidates)


def save_progress(
    destination: Path,
    selected: list[dict[str, object]],
    rejected: Counter[str],
    attempted: int,
    target: int,
) -> None:
    """Checkpoint an author's selection and print counts without source text.

    Args:
        destination: Author-only progress JSON path.
        selected: Accepted records in their original ranking order.
        rejected: Counts of precheck and model rejections so far.
        attempted: Number of records with validated model decisions processed.
        target: Exact requested number of distractors.
    """
    report = {
        "accepted": len(selected),
        "target": target,
        "screened": attempted,
        "rejected_reasons": dict(rejected),
    }
    temporary = destination.with_suffix(".pending.json")
    temporary.write_text(json.dumps(report | {"records": selected}, indent=2) + "\n")
    temporary.replace(destination)
    print(json.dumps({"stage": destination.stem, **report}), flush=True)


async def select_negatives(
    screener: Screener,
    question_ids: Sequence[str],
    count: int,
    excluded: set[str],
    destination: Path,
) -> list[dict[str, object]]:
    """Screen ranked batches until the exact quota is met or the pool is exhausted.

    Args:
        screener: Configured full-document semantic judge with durable cache.
        question_ids: Public-only queries for development; held-out queries later.
        count: Required number of unique screened distractor documents.
        excluded: All 722 evidence IDs and any previously selected distractors.
        destination: Author-only JSON progress and final selection decisions.

    Returns:
        Deterministically ordered accepted records with primary query, similarity,
        assessed query IDs, and cache fingerprints for full raw decisions.

    Raises:
        ValueError: Too few screened negatives; no random or unscreened fill occurs.
    """
    policy = screener.policy
    ranked = iter(
        ranked_round_robin(
            screener.db, question_ids, policy.minimum_similarity, excluded
        )
    )
    selected: list[dict[str, object]] = []
    rejected: Counter[str] = Counter()
    attempted = processed = 0
    interval = policy.screen_concurrency * policy.screen_documents_per_request
    next_checkpoint = interval
    batches = candidate_batches(screener, ranked, rejected)
    async with aclosing(ordered_screens(screener, batches)) as screens:
        async for batch, decisions in screens:
            processed += len(batch)
            if isinstance(decisions, UnexpectedModelBehavior):
                screener.record_failed_screen(batch, decisions)
                rejected["structured_output_failure"] += len(batch)
                continue
            for candidate, decision in zip(batch, decisions, strict=True):
                attempted += 1
                if accepted(decision, candidate.primary_question):
                    if len(selected) < count:
                        selected.append(
                            {
                                "doc_id": candidate.document.doc_id,
                                "primary_question": candidate.primary_question,
                                "similarity": candidate.similarity,
                                "assessed_questions": [
                                    q.question_id for q in candidate.questions
                                ],
                                "screen_key": screener.cache_key(candidate),
                            }
                        )
                else:
                    rejected.update(
                        {
                            item.verdict
                            for item in decision.assessments
                            if item.verdict != "related_no_answer"
                        }
                    )
            if processed >= next_checkpoint:
                save_progress(destination, selected, rejected, attempted, count)
                next_checkpoint = processed + interval
            if len(selected) == count:
                break
    save_progress(destination, selected, rejected, attempted, count)
    if len(selected) != count:
        raise ValueError(
            f"Only {len(selected)} screened hard negatives for quota {count}; expand the candidate pool rather than silently relaxing screening"
        )
    return selected


def load_questions(task: Path) -> tuple[list[Question], set[str]]:
    """Read the existing split without resampling or changing references.

    Args:
        task: Author task root with prepared private cases and the author copy
            of the public source records.

    Returns:
        All original questions in stable ID order and public upstream IDs.
    """
    public = json.loads((task / "scripts/public_cases.json").read_text())
    rows = read_source_cases(task / "tests/private") + public
    questions = sorted(
        (Question.model_validate(row) for row in rows), key=lambda row: row.question_id
    )
    return questions, {row["question_id"] for row in public}


async def prepare_selection(
    task: Path, output: Path, policy: Policy, api_key: str
) -> None:
    """Mine, screen and checkpoint a complete plan before touching runtime inputs.

    Args:
        task: Existing task with unchanged 50/450 split.
        output: Ignored author directory containing full/corpus.json and its index.
        policy: Explicit selection and model settings.
        api_key: Authorized model credential, used in memory and never logged.
    """
    questions, public_questions = load_questions(task)
    corpus = output / "full/corpus.json"
    identity = mining_identity(source_hash(corpus), questions, policy)
    db = open_cache(output / "mining.sqlite", identity)
    try:
        build_search_index(db, corpus)
        mine_candidates(db, corpus, questions, policy)
        async with AsyncOpenAI(
            api_key=api_key, timeout=policy.request_timeout_seconds, max_retries=3
        ) as client:
            await embed_candidates(db, questions, policy, client)
            rank_candidates(db, questions)
            screener = Screener(db, corpus, questions, policy, client)
            reviews = load_reviewed_exclusions(
                Path(__file__).with_name("reviewed_exclusions.json"),
                db,
                corpus,
                source_hash(corpus),
                questions,
            )
            db.executemany(
                "INSERT OR REPLACE INTO disqualified VALUES (?,?)",
                [(review.doc_id, "author_review_partial_answer") for review in reviews],
            )
            calibration = json.loads((output / "screen-calibration.json").read_text())
            if (
                calibration.get("passed") is not True
                or calibration.get("screen_identity") != screener.identity
            ):
                raise ValueError("Run matching live screening calibration first")
            for control in calibration["cases"]:
                decision = DocumentAssessment.model_validate(control["output"])
                if (
                    any(
                        item.verdict in {"answer_bearing", "uncertain"}
                        for item in decision.assessments
                    )
                    and db.execute(
                        "SELECT 1 FROM documents WHERE doc_id=?", (decision.doc_id,)
                    ).fetchone()
                ):
                    db.execute(
                        "INSERT OR REPLACE INTO disqualified VALUES (?,?)",
                        (decision.doc_id, "calibration_answer_support"),
                    )
            db.commit()
            evidence = {identity for q in questions for identity in q.expected_doc_ids}
            public_evidence = {
                identity
                for q in questions
                if q.question_id in public_questions
                for identity in q.expected_doc_ids
            }
            public_rows = await select_negatives(
                screener,
                sorted(public_questions),
                policy.public_documents - len(public_evidence),
                evidence,
                output / "public-selection.json",
            )
            public_negatives = {str(row["doc_id"]) for row in public_rows}
            private_rows = await select_negatives(
                screener,
                [
                    q.question_id
                    for q in questions
                    if q.question_id not in public_questions
                ],
                policy.evaluation_documents - len(evidence) - len(public_negatives),
                evidence | public_negatives,
                output / "private-selection.json",
            )
            selected = (
                evidence
                | public_negatives
                | {str(row["doc_id"]) for row in private_rows}
            )
            plan = {
                "version": 1,
                "policy": policy.model_dump(),
                "source_sha256": source_hash(corpus),
                "questions_sha256": fingerprint([q.model_dump() for q in questions]),
                "screen_identity": screener.identity,
                "reviewed_exclusions_sha256": fingerprint(
                    [review.model_dump() for review in reviews]
                ),
                "public_doc_ids": sorted(public_evidence | public_negatives),
                "evaluation_doc_ids": sorted(selected),
                "referenced_doc_ids": sorted(evidence),
                "public_evidence_doc_ids": sorted(public_evidence),
                "distractor_records": public_rows + private_rows,
                "screening_scope": "Full documents screened against their primary retrieval question plus the nearest other questions to the selected chunk; not an exhaustive proof of absence against all 500 questions.",
                "questions_without_references": [
                    q.question_id for q in questions if not q.expected_doc_ids
                ],
            }
            (output / "selection.json").write_text(json.dumps(plan, indent=2) + "\n")
            print(
                json.dumps(
                    {
                        "stage": "selection_complete",
                        "public": len(plan["public_doc_ids"]),
                        "evaluation": len(selected),
                        "distractors": len(public_rows) + len(private_rows),
                    }
                ),
                flush=True,
            )
    finally:
        db.close()


def main() -> None:
    """Run author-side selection using an explicit policy and credential environment.

    Runtime inputs are not overwritten here. prepare_data installs a complete,
    validated plan in a separate step after screening and review finish.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=TASK_ROOT / "experiment/corpus-selection"
    )
    parser.add_argument(
        "--policy", type=Path, default=Path(__file__).with_name("policy.toml")
    )
    args = parser.parse_args()
    asyncio.run(
        prepare_selection(
            TASK_ROOT,
            args.output,
            load_policy(args.policy),
            os.environ["OPENAI_API_KEY"],
        )
    )


if __name__ == "__main__":
    main()
