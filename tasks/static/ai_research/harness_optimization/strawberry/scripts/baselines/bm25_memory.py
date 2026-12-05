"""Reference memory with dated evidence, lexical retrieval and recent decisions."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import tiktoken
from strawberry_sdk import MemoryContext, ObservationBatch, RecallRequest

DECISION = re.compile(
    r"\b(?:I (?:now |still )?(?:need|prefer|require|decided|avoid|want)|no longer|from now on|instead of|please (?:always|never)|I've (?:changed|started|stopped))\b",
    re.IGNORECASE,
)
STOP = frozenset(
    [
        "a",
        "an",
        "is",
        "do",
        "in",
        "of",
        "this",
        "the",
        "my",
        "when",
        "please",
        "as",
        "i",
        "can",
        "to",
        "by",
        "at",
        "use",
        "with",
        "from",
        "me",
        "how",
        "for",
        "and",
        "what",
        "about",
        "are",
        "have",
        "you",
        "your",
        "should",
        "every",
        "any",
        "or",
        "be",
        "that",
        "on",
    ]
)


class MemoryStore:
    """Store the evidence behind a decision alongside its date and speaker."""

    recent_decisions = True

    def __init__(self, state_dir: Path) -> None:
        """Open an on-disk FTS index under the supplied writable directory.

        Args:
            state_dir: Persistent directory assigned to this user.
        """
        state_dir.mkdir(parents=True, exist_ok=True)
        self.path = state_dir / "memory.sqlite"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS batches(user TEXT,id TEXT,PRIMARY KEY(user,id))"
            )
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS notes USING fts5(body, user UNINDEXED, stamp UNINDEXED, speaker UNINDEXED, decision UNINDEXED)"
            )

    def observe(self, batch: ObservationBatch) -> None:
        """Atomically record one completed visit, ignoring a repeated delivery.

        Args:
            batch: Ordered visible messages, tool returns and stable batch identifier.
        """
        with closing(sqlite3.connect(self.path)) as db, db:
            if not db.execute(
                "INSERT OR IGNORE INTO batches VALUES(?,?)",
                (batch.user_id, batch.batch_id),
            ).rowcount:
                return
            for m in batch.messages:
                for start in range(0, len(m.content), 1800):
                    part = m.content[start : start + 1800]
                    db.execute(
                        "INSERT INTO notes VALUES(?,?,?,?,?)",
                        (
                            part,
                            batch.user_id,
                            m.timestamp.isoformat(),
                            m.role,
                            int(m.role == "user" and bool(DECISION.search(part))),
                        ),
                    )

    def recall(self, request: RecallRequest) -> MemoryContext:
        """Retrieve relevant dated text and include recent user decisions in the budget.

        Args:
            request: Current user's question and maximum returned tokens.
        Returns:
            Dated excerpts, deduplicated and bounded by the public tokenizer.
        """
        terms = list(
            dict.fromkeys(
                t
                for t in re.findall(r"[\w]+", request.query.lower())
                if len(t) > 2 and t not in STOP
            )
        )[:35]
        rows = []
        with closing(sqlite3.connect(self.path)) as db:
            if terms:
                match = " OR ".join('"' + t + '"' for t in terms)
                rows = db.execute(
                    "SELECT stamp,speaker,body FROM notes WHERE notes MATCH ? AND user=? ORDER BY rank LIMIT 35",
                    (match, request.user_id),
                ).fetchall()
            if self.recent_decisions:
                recent = db.execute(
                    "SELECT stamp,speaker,body FROM notes WHERE user=? AND decision=1 ORDER BY rowid DESC LIMIT 12",
                    (request.user_id,),
                ).fetchall()
                rows = rows[:5] + recent + rows[5:]
        text = "\n".join(
            f"{date} [{role}] {body}" for date, role, body in dict.fromkeys(rows)
        )
        enc = tiktoken.get_encoding("o200k_base")
        return MemoryContext(
            text=enc.decode(
                enc.encode_ordinary(text)[: request.token_budget], errors="ignore"
            )
        )
