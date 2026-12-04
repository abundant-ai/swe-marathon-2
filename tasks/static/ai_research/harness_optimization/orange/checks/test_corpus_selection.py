"""Exercise evidence retention, screened-only admission and raw subset integrity."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from corpus_selection.materialize import SelectionPlan, validate_plan, write_subset
from corpus_selection.mining import (
    TokenPacer,
    best_chunk,
    embed_candidates,
    mining_identity,
    open_cache,
)
from corpus_selection.models import (
    Assessment,
    DocumentAssessment,
    Policy,
    Question,
    ScreeningOutput,
    Source,
    fingerprint,
    load_policy,
)
from corpus_selection.reviewed import load_reviewed_exclusions
from corpus_selection.screening import Candidate, accepted, validate_assessments
from corpus_selection.select import ranked_round_robin, select_negatives
from pydantic_ai import ModelRetry
from task_paths import TASK_ROOT
from verifier.corpus import IndexedCorpus


@pytest.fixture
def policy() -> Policy:
    """Use production policy with small explicit counts for controlled tests.

    Returns:
        Two public and four evaluation records with two screening questions.
    """
    return load_policy(TASK_ROOT / "scripts/corpus_selection/policy.toml").model_copy(
        update={
            "public_documents": 2,
            "evaluation_documents": 4,
            "screen_nearest_questions": 2,
        }
    )


@pytest.fixture
def questions() -> list[Question]:
    """Build two evidence-backed questions and one question without source IDs.

    Returns:
        Stable original IDs, facts and referenced documents for split tests.
    """
    return [
        Question(
            question_id=f"q{i}",
            question=f"Who owns release {i}?",
            question_type="basic" if i < 2 else "high_level",
            gold_answer=f"Owner {i}",
            answer_facts=[f"Owner {i}"],
            expected_doc_ids=[f"d{i}"] if i < 2 else [],
        )
        for i in range(3)
    ]


@pytest.fixture
def plan(policy: Policy, questions: list[Question]) -> SelectionPlan:
    """Build a complete plan whose public subset includes only public evidence.

    Args:
        policy: Reduced production settings.
        questions: Fixed questions with known evidence identities.

    Returns:
        Plan containing all evidence and exactly two screened distractors.
    """
    return SelectionPlan(
        version=1,
        policy=policy,
        source_sha256="fixture",
        questions_sha256=fingerprint([q.model_dump() for q in questions]),
        screen_identity="screen",
        reviewed_exclusions_sha256=fingerprint([]),
        public_doc_ids=["d0", "d2"],
        evaluation_doc_ids=["d0", "d1", "d2", "d3"],
        referenced_doc_ids=["d0", "d1"],
        public_evidence_doc_ids=["d0"],
        distractor_records=[
            {
                "doc_id": f"d{i}",
                "primary_question": f"q{i - 2}",
                "similarity": 0.7,
                "assessed_questions": ["q0", "q1"],
                "screen_key": str(i),
            }
            for i in (2, 3)
        ],
        screening_scope="fixture",
        questions_without_references=["q2"],
    )


def test_plan_preserves_evidence_and_public_nesting(
    plan: SelectionPlan, questions: list[Question]
) -> None:
    """Accept exact sizes with all annotated evidence and a nested public corpus.

    Args:
        plan: Internally consistent small release plan.
        questions: Fixed source questions.
    """
    validate_plan(plan, questions, {"q0"}, {"d0", "d1", "d2", "d3", "d4"})


@pytest.mark.parametrize(
    "change", ["none", "quote", "question", "revision", "duplicate"]
)
def test_reviewed_exclusions_require_matching_evidence(
    tmp_path: Path, questions: list[Question], change: str
) -> None:
    """Retain source-scoped author decisions and reject stale or invented evidence.

    Args:
        tmp_path: Isolated author source and review ledger.
        questions: Trusted original questions used to fingerprint the review.
        change: Independent provenance or quotation condition to exercise.
    """
    source = Source(
        doc_id="d2", source_type="document", title="Owner", content="Owner 0"
    )
    raw = source.model_dump_json().encode()
    corpus = tmp_path / "corpus.json"
    corpus.write_bytes(b"[" + raw + b"]")
    review = {
        "source_sha256": "fixture",
        "doc_id": "d2",
        "question_id": "q0",
        "question_sha256": fingerprint(questions[0].model_dump()),
        "quotes": ["Owner 0"],
        "reason": "Supplies the requested owner.",
        "reviewer": "controlled fixture",
        "reviewed_at": "2026-11-26T00:00:00Z",
    }
    if change == "quote":
        review["quotes"] = ["Invented owner"]
    elif change == "question":
        questions[0] = questions[0].model_copy(update={"gold_answer": "Changed"})
    elif change == "revision":
        review["source_sha256"] = "other-revision"
    ledger = tmp_path / "reviewed.json"
    ledger.write_text(
        json.dumps([review, review] if change == "duplicate" else [review])
    )
    db = open_cache(tmp_path / "mining.sqlite", "fixture")
    try:
        db.execute("INSERT INTO documents VALUES (?,?,?,?)", ("d2", 0, 1, len(raw)))
        if change in {"quote", "question", "duplicate"}:
            with pytest.raises(ValueError):
                load_reviewed_exclusions(ledger, db, corpus, "fixture", questions)
        else:
            results = load_reviewed_exclusions(ledger, db, corpus, "fixture", questions)
            assert [result.doc_id for result in results] == (
                [] if change == "revision" else ["d2"]
            )
    finally:
        db.close()


@pytest.mark.parametrize(
    "change",
    [
        "missing_evidence",
        "duplicate",
        "public_private_evidence",
        "unscreened",
        "low_similarity",
        "missing_question",
        "changed_reference",
        "unknown_id",
    ],
)
def test_invalid_plan_fails_closed(
    plan: SelectionPlan, questions: list[Question], change: str
) -> None:
    """Reject invalid or unreviewed fills before any runtime corpus is replaced.

    Args:
        plan: Initially valid plan to corrupt.
        questions: Trusted question objects.
        change: Independent violation of the selection contract.
    """
    raw = plan.model_dump()
    if change == "missing_evidence":
        raw["evaluation_doc_ids"] = ["d0", "d2", "d3", "d4"]
    elif change == "duplicate":
        raw["public_doc_ids"] = ["d0", "d0"]
    elif change == "public_private_evidence":
        raw["public_doc_ids"] = ["d0", "d1"]
    elif change == "unscreened":
        raw["distractor_records"] = raw["distractor_records"][:1]
    elif change == "low_similarity":
        raw["distractor_records"][0]["similarity"] = 0.01
    elif change == "missing_question":
        raw["distractor_records"][0]["assessed_questions"] = ["q0"]
    elif change == "changed_reference":
        questions[0] = questions[0].model_copy(
            update={"gold_answer": "Different owner"}
        )
    else:
        raw["evaluation_doc_ids"][-1] = "absent"
    with pytest.raises(ValueError):
        validate_plan(
            SelectionPlan.model_validate(raw),
            questions,
            {"q0"},
            {f"d{i}" for i in range(5)},
        )


def test_secondary_answer_support_rejects_a_primary_negative() -> None:
    """Reject a document if a nearby question has partial answer support."""
    row = DocumentAssessment(
        doc_id="d",
        assessments=[
            Assessment(
                question_id="primary",
                verdict="related_no_answer",
                quote="release",
                reason="Other release",
            ),
            Assessment(
                question_id="nearby",
                verdict="answer_bearing",
                quote="Ada owns it",
                reason="Supplies the owner",
            ),
        ],
    )
    assert not accepted(row, "primary")
    row.assessments[1].verdict = "uncertain"
    assert not accepted(row, "primary")
    row.assessments[1].verdict = "unrelated"
    assert accepted(row, "primary")


@pytest.mark.parametrize(
    ("content", "previously_unsafe", "expected"),
    [
        ("The release owner is Ada. ", False, "duplicate_evidence_body"),
        (
            "Background notes. THE RELEASE OWNER IS ADA! More details.",
            False,
            "verbatim_answer_fact",
        ),
        ("A different release is under discussion.", True, "prior_unsafe_screen"),
        ("A different release is under discussion.", False, None),
    ],
)
def test_global_prefilters_reject_evidence_for_other_questions(
    tmp_path: Path,
    policy: Policy,
    content: str,
    previously_unsafe: bool,
    expected: str | None,
) -> None:
    """Block copied or previously detected answers outside the primary question.

    Args:
        tmp_path: Isolated source and author cache.
        policy: Controlled selection settings.
        content: Candidate body testing copying, normalization, or safe topic overlap.
        previously_unsafe: Whether a prior semantic screen found answer support.
        expected: Rejection reason, or None when semantic screening remains needed.
    """
    import asyncio

    from corpus_selection.screening import Screener
    from openai import AsyncOpenAI

    gold = Source(
        doc_id="gold",
        source_type="slack",
        title="Release owner",
        content="The release owner is Ada.",
    )
    primary = Question(
        question_id="primary",
        question="What is the release date?",
        question_type="basic",
        gold_answer="December 1",
        answer_facts=["December 1"],
        expected_doc_ids=[],
    )
    other = primary.model_copy(
        update={
            "question_id": "other",
            "question": "Who owns the release?",
            "gold_answer": gold.content,
            "answer_facts": [gold.content],
            "expected_doc_ids": [gold.doc_id],
        }
    )
    corpus = tmp_path / "source.json"
    payload = gold.model_dump_json().encode()
    corpus.write_bytes(b"[" + payload + b"]")
    db = open_cache(tmp_path / "mining.sqlite", "fixture")
    client = AsyncOpenAI(api_key="unused-test-key")
    try:
        db.execute(
            "INSERT INTO documents VALUES (?,?,?,?)",
            (gold.doc_id, 0, 1, len(payload)),
        )
        screener = Screener(db, corpus, [primary, other], policy, client)
        if previously_unsafe:
            db.execute(
                "INSERT INTO disqualified VALUES (?,?)",
                ("candidate", "prior_unsafe_screen"),
            )
        candidate = Candidate(
            gold.model_copy(update={"doc_id": "candidate", "content": content}),
            (primary,),
            primary.question_id,
            0.8,
        )
        assert screener.precheck(candidate) == expected
    finally:
        asyncio.run(client.close())
        db.close()


@pytest.mark.parametrize(
    "change",
    [
        "missing_document",
        "duplicate_question",
        "unknown_question",
        "invented_quote",
        "empty_quote",
    ],
)
def test_screen_output_requires_complete_grounded_decisions(
    questions: list[Question], change: str
) -> None:
    """Treat malformed structured output as repairable failure, never admission.

    Args:
        questions: Two questions to require for this candidate.
        change: Coverage or provenance failure introduced into a valid response.
    """
    source = Source(
        doc_id="d",
        source_type="slack",
        title="Release",
        content="A different release is delayed.",
    )
    candidate = Candidate(source, tuple(questions[:2]), "q0", 0.7)
    decisions = [
        Assessment(
            question_id=q.question_id,
            verdict="related_no_answer",
            quote="different release",
            reason="No owner given",
        )
        for q in questions[:2]
    ]
    output = ScreeningOutput(
        documents=[DocumentAssessment(doc_id="d", assessments=decisions)]
    )
    if change == "missing_document":
        output.documents.clear()
    elif change == "duplicate_question":
        decisions[1].question_id = "q0"
    elif change == "unknown_question":
        decisions[1].question_id = "absent"
    elif change == "invented_quote":
        decisions[0].quote = "Ada owns it"
    else:
        decisions[0].quote = ""
    with pytest.raises(ModelRetry):
        validate_assessments((candidate,), output)


def test_round_robin_retains_hardest_hits_and_deduplicates(tmp_path: Path) -> None:
    """Interleave query rankings without evidence, duplicate IDs, or weak fill.

    Args:
        tmp_path: Isolated SQLite mining cache.
    """
    db = open_cache(tmp_path / "cache.sqlite", "fixture")
    try:
        db.executemany(
            "INSERT INTO candidates VALUES (?,?,?,?,?)",
            [
                ("q0", "gold", "x", 0, 0.99),
                ("q0", "shared", "x", 1, 0.9),
                ("q0", "weak", "x", 2, 0.1),
                ("q1", "shared", "x", 0, 0.95),
                ("q1", "other", "x", 1, 0.8),
            ],
        )
        assert [
            row[0] for row in ranked_round_robin(db, ["q0", "q1"], 0.3, {"gold"})
        ] == ["shared", "other"]
    finally:
        db.close()
    with pytest.raises(ValueError, match="inputs changed"):
        open_cache(tmp_path / "cache.sqlite", "different")


def test_subset_preserves_raw_documents_and_rebuilds_offsets(tmp_path: Path) -> None:
    """Preserve complete Unicode bodies, original IDs and exact source body hashes.

    Args:
        tmp_path: Isolated full source and output subset directory.
    """
    source = tmp_path / "full.json"
    records = [
        Source(
            doc_id=f"d{i}",
            source_type="slack",
            title=f"Record {i}",
            content="évidence\n" * 20 + str(i),
        ).model_dump()
        for i in range(4)
    ]
    with (
        source.open("wb") as stream,
        sqlite3.connect(source.with_suffix(".index.sqlite")) as index,
    ):
        index.execute(
            "CREATE TABLE records (doc_id TEXT PRIMARY KEY, ordinal INTEGER, offset INTEGER, length INTEGER, body_sha256 TEXT)"
        )
        stream.write(b"[\n")
        for i, row in enumerate(records):
            if i:
                stream.write(b",\n")
            payload = json.dumps(row, ensure_ascii=False).encode()
            index.execute(
                "INSERT INTO records VALUES (?,?,?,?,?)",
                (
                    row["doc_id"],
                    i,
                    stream.tell(),
                    len(payload),
                    hashlib.sha256(row["content"].encode()).hexdigest(),
                ),
            )
            stream.write(payload)
        stream.write(b"\n]")
    target = tmp_path / "subset.json"
    assert write_subset(source, {"d1", "d3"}, target, indexed=True) == {"slack": 2}
    corpus = IndexedCorpus(target)
    assert list(corpus) == ["d1", "d3"]
    assert corpus["d1"] == records[1] and corpus["d3"] == records[3]
    assert json.loads(target.read_text()) == [records[1], records[3]]
    assert (
        corpus.body_hashes()["d3"]
        == hashlib.sha256(records[3]["content"].encode()).hexdigest()
    )


def test_mining_chunk_does_not_replace_full_screening_document(policy: Policy) -> None:
    """Choose a matching later chunk while keeping complete source content intact.

    Args:
        policy: Reduced production selection policy.
    """
    source = Source(
        doc_id="d",
        source_type="slack",
        title="Notes",
        content="Background. " * 1000
        + "Multipart upload validation rejects broken boundaries.",
    )
    chunk = best_chunk(source, {"multipart", "upload", "validation"}, policy)
    assert "Multipart upload" in chunk
    assert len(chunk) < len(source.content)
    assert source.content.startswith("Background.")


def test_empty_screened_pool_never_uses_random_fill(
    tmp_path: Path, policy: Policy, questions: list[Question]
) -> None:
    """Fail before installing data when no sufficiently similar candidates exist.

    Args:
        tmp_path: Empty author cache and progress destination.
        policy: Small explicit quota policy.
        questions: Fixed question metadata; no API requests should occur.
    """
    import asyncio

    from corpus_selection.screening import Screener
    from openai import AsyncOpenAI

    db = open_cache(tmp_path / "cache.sqlite", "fixture")
    client = AsyncOpenAI(api_key="unused-test-key")
    try:
        screener = Screener(db, tmp_path / "absent.json", questions, policy, client)
        with pytest.raises(ValueError, match="Only 0 screened hard negatives"):
            asyncio.run(
                select_negatives(screener, ["q0"], 1, set(), tmp_path / "progress.json")
            )
        assert json.loads((tmp_path / "progress.json").read_text())["accepted"] == 0
    finally:
        asyncio.run(client.close())
        db.close()


def test_failed_screen_is_excluded_without_losing_valid_batches(
    tmp_path: Path,
    policy: Policy,
    questions: list[Question],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject malformed model output while retaining a separately validated batch.

    Args:
        tmp_path: Isolated author cache and progress ledger.
        policy: Small quota settings, adjusted to one document per request.
        questions: Original question metadata for the controlled candidates.
        monkeypatch: Replaces only model-dependent candidate construction and calls.
    """
    import asyncio

    from corpus_selection.screening import Screener
    from openai import AsyncOpenAI
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    policy = policy.model_copy(
        update={"screen_concurrency": 2, "screen_documents_per_request": 1}
    )
    db = open_cache(tmp_path / "mining.sqlite", "fixture")
    db.executemany(
        "INSERT INTO candidates VALUES (?,?,?,?,?)",
        [("q0", "bad", "chunk", 0, 0.9), ("q0", "good", "chunk", 1, 0.8)],
    )
    client = AsyncOpenAI(api_key="unused-test-key")
    screener = Screener(db, tmp_path / "unused.json", questions, policy, client)

    def candidate(identity: str, primary: str, chunk: str, score: float) -> Candidate:
        """Construct a complete controlled document without embedding calls.

        Args:
            identity: Candidate ID from the ranking.
            primary: Associated question ID.
            chunk: Unused cached chunk identifier.
            score: Recorded semantic similarity.

        Returns:
            A full source paired with its primary question.
        """
        return Candidate(
            Source(
                doc_id=identity,
                source_type="slack",
                title="Notes",
                content="Related release",
            ),
            (questions[0],),
            primary,
            score,
        )

    def precheck(candidate: Candidate) -> None:
        """Let both controlled records reach the structured-output boundary.

        Args:
            candidate: Controlled record with no copied evidence.
        """

    async def screen(candidates: tuple[Candidate, ...]) -> list[DocumentAssessment]:
        """Fail one request while returning a valid independent assessment.

        Args:
            candidates: One-record model request.

        Returns:
            A grounded decision for the good record; the bad request raises.
        """
        row = candidates[0]
        if row.document.doc_id == "bad":
            raise UnexpectedModelBehavior("Structured-output retries exhausted")
        return [
            DocumentAssessment(
                doc_id="good",
                assessments=[
                    Assessment(
                        question_id="q0",
                        verdict="related_no_answer",
                        quote="Related release",
                        reason="Different release; no owner given",
                    )
                ],
            )
        ]

    monkeypatch.setattr(screener, "candidate", candidate)
    monkeypatch.setattr(screener, "precheck", precheck)
    monkeypatch.setattr(screener, "screen", screen)
    try:
        records = asyncio.run(
            select_negatives(screener, ["q0"], 1, set(), tmp_path / "progress.json")
        )
        assert [row["doc_id"] for row in records] == ["good"]
        assert db.execute("SELECT doc_id,reason FROM disqualified").fetchall() == [
            ("bad", "structured_output_failure")
        ]
        assert db.execute("SELECT doc_id FROM screen_failures").fetchall() == [("bad",)]
        assert db.execute("SELECT count(*) FROM screens").fetchone()[0] == 0
    finally:
        asyncio.run(client.close())
        db.close()


def test_screening_refills_workers_without_changing_rank_order(
    tmp_path: Path,
    policy: Policy,
    questions: list[Question],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep two workers busy while the first result waits for the fourth request.

    Args:
        tmp_path: Isolated cache with no model requests.
        policy: Production settings reduced to two workers and four pending batches.
        questions: Original question metadata for synthetic screening documents.
        monkeypatch: Replace only the model call with an ordering barrier.
    """
    import asyncio

    from corpus_selection.screening import Screener
    from corpus_selection.screening_pool import ordered_screens
    from openai import AsyncOpenAI

    policy = policy.model_copy(
        update={"screen_concurrency": 2, "screen_pending_batches": 4}
    )
    db = open_cache(tmp_path / "cache.sqlite", "fixture")
    client = AsyncOpenAI(api_key="unused-test-key")
    screener = Screener(db, tmp_path / "unused.json", questions, policy, client)
    reached_fourth = asyncio.Event()
    active = peak = 0

    async def screen(candidates: tuple[Candidate, ...]) -> list[DocumentAssessment]:
        """Block the highest-ranked record while later requests use the other slot.

        Args:
            candidates: One complete synthetic candidate in predetermined order.

        Returns:
            One grounded negative assessment after its synchronization condition.
        """
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        identity = candidates[0].document.doc_id
        try:
            if identity == "d0":
                await asyncio.wait_for(reached_fourth.wait(), timeout=2)
            if identity == "d3":
                reached_fourth.set()
            return [
                DocumentAssessment(
                    doc_id=identity,
                    assessments=[
                        Assessment(
                            question_id="q0",
                            verdict="related_no_answer",
                            quote="Related release",
                            reason="No owner given",
                        )
                    ],
                )
            ]
        finally:
            active -= 1

    async def collect() -> list[str]:
        """Exercise the production scheduler and retain the emitted ranking.

        Returns:
            Candidate IDs in scheduler output order, irrespective of completion.
        """
        batches = (
            (
                Candidate(
                    Source(
                        doc_id=f"d{index}",
                        source_type="slack",
                        title="Notes",
                        content="Related release",
                    ),
                    (questions[0],),
                    "q0",
                    0.9,
                ),
            )
            for index in range(4)
        )
        return [
            batch[0].document.doc_id
            async for batch, _ in ordered_screens(screener, batches)
        ]

    monkeypatch.setattr(screener, "screen", screen)
    try:
        assert asyncio.run(collect()) == ["d0", "d1", "d2", "d3"]
        assert peak == 2
    finally:
        asyncio.run(client.close())
        db.close()


def test_installed_release_has_exact_sizes_and_original_evidence() -> None:
    """Check the actual release, including all public evidence and no private spill.

    This check skips only before a reduced release has been installed. Once its
    manifest exists, every count, evidence union and byte hash must agree.
    """
    from verifier.corpus import file_hash

    private = TASK_ROOT / "tests/private"
    if not (private / "manifest.json").is_file():
        pytest.skip("Reduced release has not been installed yet")
    manifest = json.loads((private / "manifest.json").read_text())
    if "selection_sha256" not in manifest:
        pytest.skip("Reduced release has not been installed yet")
    cases = json.loads((private / "cases.json").read_text())
    public = json.loads((TASK_ROOT / "scripts/public_cases.json").read_text())
    from verifier.dataset import ORIGINAL_QUESTION_COUNT, QUESTION_COUNT

    original_evidence = {
        identity
        for row in cases[:ORIGINAL_QUESTION_COUNT] + public
        for identity in row["expected_doc_ids"]
    }
    evidence = {
        identity for row in cases + public for identity in row["expected_doc_ids"]
    }
    public_evidence = {
        identity for row in public for identity in row["expected_doc_ids"]
    }
    public_path = TASK_ROOT / "environment/data/corpus.json"
    sample = json.loads(public_path.read_text())
    sample_ids = {row["doc_id"] for row in sample}
    corpus = IndexedCorpus(private / "corpus.json")
    ids = set(corpus)
    assert len(cases) == QUESTION_COUNT and len(public) == 50
    assert len(sample) == len(sample_ids) == 2000
    assert len(corpus) == len(ids) == 50000
    assert len(original_evidence) == 722 and len(public_evidence) == 87
    assert len(evidence) == manifest["referenced_records"]
    assert evidence <= ids and sample_ids <= ids
    assert sample_ids & original_evidence == public_evidence
    assert len(ids - original_evidence) == 49278
    assert len(ids - evidence) == manifest["distractor_records"]
    assert len(sample_ids - public_evidence) == 1913
    assert manifest["sample_sha256"] == file_hash(public_path)
    assert manifest["corpus_sha256"] == file_hash(private / "corpus.json")


def test_installed_bodies_match_preserved_full_source() -> None:
    """Compare all installed body hashes when the author-only source is available.

    Distribution-only checkouts can run the release count and coverage checks
    above without carrying the full source or mining cache into their environment.
    """
    full = TASK_ROOT / "experiment/corpus-selection/full/corpus.json"
    private = TASK_ROOT / "tests/private/corpus.json"
    if not full.is_file() or not private.is_file():
        pytest.skip("Prepared release and full author source required")
    original = IndexedCorpus(full)
    corpus = IndexedCorpus(private)
    expected_hashes = original.body_hashes()
    assert all(
        expected_hashes[identity] == value
        for identity, value in corpus.body_hashes().items()
    )


def test_transport_tuning_does_not_invalidate_semantic_cache(
    policy: Policy, questions: list[Question]
) -> None:
    """Reuse embeddings after pacing changes but reject changed embedding semantics.

    Args:
        policy: Original mining settings.
        questions: Identical source question inputs for every comparison.
    """
    original = mining_identity("source", questions, policy)
    paced = policy.model_copy(
        update={"embedding_tokens_per_minute": 1000, "screen_concurrency": 1}
    )
    changed = policy.model_copy(update={"embedding_dimensions": 256})
    assert mining_identity("source", questions, paced) == original
    assert mining_identity("source", questions, changed) != original


def test_embedding_rate_limit_retries_without_losing_cached_results(
    tmp_path: Path, policy: Policy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retry one 429, preserve old vectors, and cache only a complete valid response.

    Args:
        tmp_path: Isolated author embedding cache.
        policy: Actual schema and vector dimension settings.
        monkeypatch: Replace retry sleeping with a recorded nonblocking test wait.
    """
    import asyncio

    import httpx
    from openai import AsyncOpenAI

    calls = 0
    waits: list[float] = []

    async def no_wait(seconds: float) -> None:
        """Record retry backoff without making the controlled test wait.

        Args:
            seconds: Delay requested by the production rate-limit path.
        """
        waits.append(seconds)

    def respond(request: httpx.Request) -> httpx.Response:
        """Return one quota error followed by a valid ordered embedding response.

        Args:
            request: Actual SDK request whose input must omit cached text.

        Returns:
            Controlled API JSON with no real credential or network dependency.
        """
        nonlocal calls
        calls += 1
        assert json.loads(request.content)["input"] == ["new chunk"]
        if calls == 1:
            return httpx.Response(
                429,
                json={
                    "error": {
                        "message": "quota",
                        "type": "tokens",
                        "code": "rate_limit",
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": policy.embedding_model,
                "usage": {"prompt_tokens": 2, "total_tokens": 2},
                "data": [
                    {
                        "object": "embedding",
                        "index": 0,
                        "embedding": [1.0] + [0.0] * (policy.embedding_dimensions - 1),
                    }
                ],
            },
        )

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    db = open_cache(tmp_path / "cache.sqlite", "fixture")
    db.executemany(
        "INSERT INTO texts VALUES (?,?,?)",
        [("cached", "old chunk", b"unchanged"), ("new", "new chunk", None)],
    )
    db.commit()
    client = AsyncOpenAI(
        api_key="unused",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    try:
        asyncio.run(
            embed_candidates(
                db, [], policy.model_copy(update={"embedding_rate_retries": 1}), client
            )
        )
        assert calls == 2 and waits == [60]
        assert (
            db.execute("SELECT vector FROM texts WHERE hash='cached'").fetchone()[0]
            == b"unchanged"
        )
        assert (
            len(db.execute("SELECT vector FROM texts WHERE hash='new'").fetchone()[0])
            == policy.embedding_dimensions * 4
        )
        with pytest.raises(ValueError, match="exceeds"):
            asyncio.run(TokenPacer(1).reserve(2))
    finally:
        asyncio.run(client.close())
        db.close()
