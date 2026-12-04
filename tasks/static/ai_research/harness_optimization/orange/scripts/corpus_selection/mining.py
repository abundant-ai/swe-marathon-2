"""Mine lexical candidates and rank their chunks with cached semantic embeddings."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import sqlite3
import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import tiktoken
from openai import AsyncOpenAI, RateLimitError

from corpus_selection.models import Policy, Question, Source, fingerprint

STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "their",
        "these",
        "they",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "added",
        "include",
        "introduced",
        "according",
        "document",
        "documents",
        "record",
        "records",
        "company",
        "redwood",
    ]
)


class TokenPacer:
    """Reserve estimated input tokens within a rolling minute before API calls."""

    def __init__(self, capacity: int) -> None:
        """Create a process-local token budget with no initial reservations.

        Args:
            capacity: Maximum estimated input tokens submitted in any minute.
        """
        self.capacity = capacity
        self.events: deque[tuple[float, int]] = deque()
        self.lock = asyncio.Lock()

    async def reserve(self, tokens: int) -> None:
        """Wait until a whole request fits without exhausting the rolling budget.

        Args:
            tokens: Estimated input tokens in the next API attempt.

        Raises:
            ValueError: A single request exceeds the configured minute capacity.
        """
        if tokens > self.capacity:
            raise ValueError("Model request exceeds token pacing capacity")
        while True:
            async with self.lock:
                now = time.monotonic()
                while self.events and self.events[0][0] <= now - 60:
                    self.events.popleft()
                if sum(value for _, value in self.events) + tokens <= self.capacity:
                    self.events.append((now, tokens))
                    return
                delay = max(0.01, self.events[0][0] + 60 - now)
            await asyncio.sleep(delay)


def mining_identity(
    corpus_hash: str, questions: Sequence[Question], policy: Policy
) -> str:
    """Fingerprint semantic mining inputs while allowing transport tuning on resume.

    Args:
        corpus_hash: Exact normalized source file digest.
        questions: Unchanged question and answer metadata.
        policy: Mining policy; only settings affecting candidate content are keyed.

    Returns:
        Cache identity independent of request concurrency, pacing and screen policy.
    """
    settings = policy.model_dump(
        include={
            "lexical_candidates_per_question",
            "chunk_tokens",
            "chunk_overlap",
            "embedding_model",
            "embedding_dimensions",
        }
    )
    return fingerprint(
        {
            "corpus": corpus_hash,
            "policy": settings,
            "questions": [q.model_dump() for q in questions],
        }
    )


def words(text: str) -> set[str]:
    """Extract nontrivial terms for the lexical candidate stage.

    Args:
        text: Question, title, or document chunk.

    Returns:
        Lowercase terms excluding English glue and corpus-wide generic terms.
    """
    return {
        word
        for word in re.findall(r"[a-z0-9_]+", text.lower())
        if len(word) > 2 and word not in STOP_WORDS
    }


def open_cache(path: Path, identity: str) -> sqlite3.Connection:
    """Open a resumable author cache and reject incompatible corpus/policy reuse.

    Args:
        path: SQLite file in the task's ignored experiment directory.
        identity: Hash of source bytes, questions, and mining settings.

    Returns:
        Caller-owned connection containing offsets, FTS postings and model caches.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS documents (doc_id TEXT PRIMARY KEY, ordinal INTEGER UNIQUE, offset INTEGER, length INTEGER);
        CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(title, content, content='');
        CREATE TABLE IF NOT EXISTS texts (hash TEXT PRIMARY KEY, text TEXT, vector BLOB);
        CREATE TABLE IF NOT EXISTS candidates (question_id TEXT, doc_id TEXT, chunk_hash TEXT, lexical_rank INTEGER, similarity REAL, PRIMARY KEY(question_id, doc_id));
        CREATE TABLE IF NOT EXISTS mined (question_id TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS screens (key TEXT PRIMARY KEY, result TEXT);
    """)
    prior = db.execute("SELECT value FROM metadata WHERE key='identity'").fetchone()
    if prior and prior[0] != identity:
        db.close()
        raise ValueError("Mining inputs changed; use a new cache directory")
    db.execute("INSERT OR IGNORE INTO metadata VALUES ('identity', ?)", (identity,))
    db.commit()
    return db


def build_search_index(db: sqlite3.Connection, corpus: Path) -> None:
    """Build contentless FTS postings, retaining original bodies only in the source.

    Called before mining. An interrupted index is rebuilt; a completed matching
    cache is reused. This index is author-only and is never shipped to candidates.

    Args:
        db: Validated mining cache.
        corpus: Full normalized JSON array with a sibling byte-offset index.
    """
    if db.execute("SELECT 1 FROM metadata WHERE key='indexed'").fetchone():
        return
    db.execute("DELETE FROM documents")
    db.execute("INSERT INTO terms(terms) VALUES ('delete-all')")
    with (
        sqlite3.connect(corpus.with_suffix(".index.sqlite")) as index,
        corpus.open("rb") as source,
    ):
        for identity, ordinal, offset, length in index.execute(
            "SELECT doc_id, ordinal, offset, length FROM records ORDER BY ordinal"
        ):
            source.seek(offset)
            row = Source.model_validate_json(source.read(length))
            db.execute(
                "INSERT INTO documents VALUES (?,?,?,?)",
                (identity, ordinal, offset, length),
            )
            db.execute(
                "INSERT INTO terms(rowid,title,content) VALUES (?,?,?)",
                (ordinal + 1, row.title, row.content),
            )
            if ordinal % 25000 == 0:
                db.commit()
                print(
                    json.dumps({"stage": "index", "documents": ordinal + 1}), flush=True
                )
    db.execute("INSERT INTO metadata VALUES ('indexed', 'true')")
    db.commit()


def read_source(db: sqlite3.Connection, corpus: Path, identity: str) -> Source:
    """Resolve one complete original document for mining or semantic screening.

    Args:
        db: Author cache with offsets into corpus.
        corpus: Matching immutable raw JSON source.
        identity: Existing source document ID.

    Returns:
        Complete record; no screening text is shortened or rewritten.
    """
    offset, length = db.execute(
        "SELECT offset,length FROM documents WHERE doc_id=?", (identity,)
    ).fetchone()
    with corpus.open("rb") as stream:
        stream.seek(offset)
        row = Source.model_validate_json(stream.read(length))
    if row.doc_id != identity:
        raise ValueError("Source offset disagrees with document ID")
    return row


def best_chunk(source: Source, query_words: set[str], policy: Policy) -> str:
    """Choose a lexical seed chunk for semantic ranking without changing the record.

    Args:
        source: Full document whose title prefixes the selected chunk.
        query_words: Terms from the original question, never its answer.
        policy: Token window and overlap settings.

    Returns:
        Highest-overlap token window, breaking ties by original position. The
        later semantic screen receives the full source, not only this window.
    """
    encoding = tiktoken.get_encoding("cl100k_base")
    tokens = encoding.encode(source.content, disallowed_special=())
    chunks = [
        encoding.decode(tokens[i : i + policy.chunk_tokens])
        for i in range(0, len(tokens), policy.chunk_tokens - policy.chunk_overlap)
    ] or [""]
    selected = chunks[0]
    best_score = -1
    for chunk in chunks:
        score = len(query_words & words(chunk))
        if score > best_score:
            best_score, selected = score, chunk
    return source.title + "\n" + selected


def mine_candidates(
    db: sqlite3.Connection, corpus: Path, questions: Sequence[Question], policy: Policy
) -> None:
    """Find BM25 candidates per question, excluding every annotated evidence ID.

    Each question commits independently for resume. Lexical retrieval is a broad
    prefilter; later embedding scores determine the actual selection order.

    Args:
        db: Completed author search index and resumable candidate tables.
        corpus: Immutable complete raw source.
        questions: All public and private questions with unchanged gold metadata.
        policy: Candidate pool and chunking limits.
    """
    evidence = {
        identity for question in questions for identity in question.expected_doc_ids
    }
    for number, question in enumerate(questions):
        if db.execute(
            "SELECT 1 FROM mined WHERE question_id=?", (question.question_id,)
        ).fetchone():
            continue
        terms = words(question.question)
        if not terms:
            raise ValueError(f"No query terms for {question.question_id}")
        expression = " OR ".join('"' + term + '"' for term in sorted(terms))
        ordinals = db.execute(
            "SELECT rowid FROM terms WHERE terms MATCH ? AND rank MATCH 'bm25(3.0, 1.0)' ORDER BY rank LIMIT ?",
            (expression, policy.lexical_candidates_per_question + len(evidence)),
        ).fetchall()
        hits = [
            db.execute(
                "SELECT doc_id FROM documents WHERE ordinal=?", (ordinal - 1,)
            ).fetchone()
            for (ordinal,) in ordinals
        ]
        rank = 0
        for (identity,) in hits:
            if identity in evidence:
                continue
            if rank >= policy.lexical_candidates_per_question:
                break
            source = read_source(db, corpus, identity)
            chunk = best_chunk(source, terms, policy)
            key = fingerprint(chunk)
            db.execute(
                "INSERT OR IGNORE INTO texts(hash,text) VALUES (?,?)", (key, chunk)
            )
            db.execute(
                "INSERT OR REPLACE INTO candidates VALUES (?,?,?,?,NULL)",
                (question.question_id, identity, key, rank),
            )
            rank += 1
        db.execute("INSERT INTO mined VALUES (?)", (question.question_id,))
        db.commit()
        if number % 10 == 0:
            print(
                json.dumps(
                    {
                        "stage": "mine",
                        "questions": number + 1,
                        "unique_documents": db.execute(
                            "SELECT count(DISTINCT doc_id) FROM candidates"
                        ).fetchone()[0],
                    }
                ),
                flush=True,
            )


async def embed_candidates(
    db: sqlite3.Connection,
    questions: Sequence[Question],
    policy: Policy,
    client: AsyncOpenAI,
) -> None:
    """Embed missing chunks and questions with bounded requests and durable caching.

    Args:
        db: Candidate texts cache; each successful batch is committed immediately.
        questions: Questions embedded without references or answer facts.
        policy: Model, dimensions, batch size and concurrency.
        client: Caller-owned authenticated asynchronous model client.
    """
    for question in questions:
        db.execute(
            "INSERT OR IGNORE INTO texts(hash,text) VALUES (?,?)",
            (fingerprint(question.question), question.question),
        )
    db.commit()
    missing = db.execute(
        "SELECT hash,text FROM texts WHERE vector IS NULL ORDER BY hash"
    ).fetchall()
    semaphore = asyncio.Semaphore(policy.embedding_concurrency)
    pacer = TokenPacer(policy.embedding_tokens_per_minute)
    encoding = tiktoken.get_encoding("cl100k_base")
    completed = 0

    async def batch(rows: list[tuple[str, str]]) -> None:
        """Cache one API batch after validating all returned vector positions.

        Args:
            rows: Content hashes and complete selected chunks in request order.
        """
        nonlocal completed
        async with semaphore:
            tokens = sum(
                len(encoding.encode(text, disallowed_special=())) for _, text in rows
            )
            for attempt in range(policy.embedding_rate_retries + 1):
                await pacer.reserve(tokens)
                try:
                    result = await client.embeddings.create(
                        model=policy.embedding_model,
                        dimensions=policy.embedding_dimensions,
                        input=[text for _, text in rows],
                    )
                    break
                except RateLimitError:
                    if attempt == policy.embedding_rate_retries:
                        raise
                    print(
                        json.dumps(
                            {"stage": "embedding_rate_wait", "attempt": attempt + 1}
                        ),
                        flush=True,
                    )
                    await asyncio.sleep(60)
            vectors = sorted(result.data, key=lambda item: item.index)
            if [item.index for item in vectors] != list(range(len(rows))):
                raise ValueError("Embedding API returned missing or duplicate indices")
            for (key, _), item in zip(rows, vectors, strict=True):
                vector = np.asarray(item.embedding, dtype=np.float32)
                if (
                    len(vector) != policy.embedding_dimensions
                    or not np.isfinite(vector).all()
                    or np.linalg.norm(vector) == 0
                ):
                    raise ValueError("Embedding API returned an invalid vector")
                vector /= np.linalg.norm(vector)
                db.execute(
                    "UPDATE texts SET vector=? WHERE hash=?", (vector.tobytes(), key)
                )
            db.commit()
            completed += len(rows)
            print(
                json.dumps(
                    {
                        "stage": "embed",
                        "completed": completed,
                        "missing_at_start": len(missing),
                    }
                ),
                flush=True,
            )

    await asyncio.gather(
        *(
            batch(missing[i : i + policy.embedding_batch_size])
            for i in range(0, len(missing), policy.embedding_batch_size)
        )
    )


def rank_candidates(db: sqlite3.Connection, questions: Sequence[Question]) -> None:
    """Record cosine similarities for every mined question/chunk pair.

    Args:
        db: Cache with all required vectors present.
        questions: Original question texts matching the mining pass.
    """
    for question in questions:
        raw = db.execute(
            "SELECT vector FROM texts WHERE hash=?", (fingerprint(question.question),)
        ).fetchone()[0]
        query = np.frombuffer(raw, dtype=np.float32)
        updates = []
        for identity, vector in db.execute(
            "SELECT c.doc_id,t.vector FROM candidates c JOIN texts t ON c.chunk_hash=t.hash WHERE question_id=?",
            (question.question_id,),
        ):
            score = float(query @ np.frombuffer(vector, dtype=np.float32))
            if not math.isfinite(score):
                raise ValueError("Nonfinite cosine similarity")
            updates.append((score, question.question_id, identity))
        db.executemany(
            "UPDATE candidates SET similarity=? WHERE question_id=? AND doc_id=?",
            updates,
        )
    db.commit()


def source_hash(path: Path) -> str:
    """Hash a source without allocating the full corpus in memory.

    Args:
        path: Immutable source artifact.

    Returns:
        SHA-256 of its exact bytes.
    """
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
