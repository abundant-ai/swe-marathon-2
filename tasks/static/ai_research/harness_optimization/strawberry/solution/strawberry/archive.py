"""A separate transactional ledger for each person; raw deliveries are immutable."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

from .evidence import Card, cards_for


class Archive:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def path(self, person):
        return self.directory / (
            hashlib.sha256(person.encode()).hexdigest() + ".sqlite3"
        )

    def save(self, batch):
        with closing(sqlite3.connect(self.path(batch.user_id), timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS visits (batch TEXT PRIMARY KEY, moment REAL NOT NULL, payload BLOB NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS cards (batch TEXT, stamp TEXT, moment REAL, session TEXT, pos INTEGER, kind TEXT, label TEXT, text TEXT, result TEXT, PRIMARY KEY(batch,pos))"
            )
            db.execute("CREATE INDEX IF NOT EXISTS card_time ON cards(moment DESC)")
            db.execute(
                "CREATE INDEX IF NOT EXISTS card_kind_time ON cards(kind,moment DESC)"
            )
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='lookup'"
            ).fetchone():
                db.execute(
                    "CREATE VIRTUAL TABLE lookup USING fts5(label,text,result,content='cards',tokenize='porter unicode61')"
                )
                db.execute("INSERT INTO lookup(lookup) VALUES('rebuild')")
            db.execute("""CREATE TRIGGER IF NOT EXISTS add_lookup AFTER INSERT ON cards BEGIN
                          INSERT INTO lookup(rowid,label,text,result) VALUES(new.rowid,new.label,new.text,new.result); END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS update_lookup AFTER UPDATE OF label ON cards BEGIN
                          INSERT INTO lookup(lookup,rowid,label,text,result) VALUES('delete',old.rowid,old.label,old.text,old.result);
                          INSERT INTO lookup(rowid,label,text,result) VALUES(new.rowid,new.label,new.text,new.result); END""")
            if db.execute(
                "SELECT 1 FROM visits WHERE batch=?", (batch.batch_id,)
            ).fetchone():
                return
            raw = zlib.compress(batch.model_dump_json().encode(), 2)
            if not db.execute(
                "INSERT OR IGNORE INTO visits VALUES (?,?,?)",
                (batch.batch_id, batch.timestamp.timestamp(), raw),
            ).rowcount:
                return
            cards = cards_for(batch.messages, batch.session_id)
            db.executemany(
                "INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    (
                        batch.batch_id,
                        card.stamp,
                        card.moment,
                        card.session,
                        card.pos,
                        card.kind,
                        card.label,
                        card.text,
                        card.result,
                    )
                    for card in cards
                ),
            )
            return cards

    def add_labels(self, person, batch_id, labels):
        with closing(sqlite3.connect(self.path(person), timeout=30)) as db, db:
            db.executemany(
                "UPDATE cards SET label=? || ' | ' || label WHERE batch=? AND pos=?",
                ((label, batch_id, pos) for pos, label in labels.items()),
            )

    def load(self, person, at, quoted=False, search="", active_session=None):
        path = self.path(person)
        if not path.exists():
            return []
        with closing(sqlite3.connect(path, timeout=30)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cards'"
            ).fetchone():
                return []
            join = " FROM cards c JOIN visits v ON v.batch=c.batch "
            condition = " WHERE v.moment<=? AND c.moment<=? "
            params = [at, at]
            if active_session is not None:
                condition += " AND (c.session != ? OR v.moment < ?) "
                params.extend([active_session, at])
            if not quoted:
                condition += " AND kind NOT IN ('quoted','unattributed') "
            latest = db.execute(
                "SELECT c.rowid"
                + join
                + condition
                + "ORDER BY c.moment DESC,c.pos DESC LIMIT 321",
                params,
            ).fetchall()
            ids = {row[0] for row in latest}
            if len(ids) > 320:
                for kind, cap in [
                    ("instruction/update", 100),
                    ("profile", 180),
                    ("application task", 70),
                ]:
                    ids.update(
                        row[0]
                        for row in db.execute(
                            "SELECT c.rowid"
                            + join
                            + condition
                            + "AND kind=? ORDER BY c.moment DESC LIMIT ?",
                            params + [kind, cap],
                        )
                    )
                words = re.findall(r"[^\W_]+", search.lower())
                skip = {
                    "about",
                    "also",
                    "been",
                    "from",
                    "have",
                    "into",
                    "just",
                    "only",
                    "should",
                    "that",
                    "them",
                    "then",
                    "they",
                    "this",
                    "with",
                    "would",
                    "your",
                    "please",
                    "exactly",
                    "remember",
                    "what",
                    "when",
                    "were",
                    "make",
                    "the",
                    "and",
                    "for",
                    "you",
                }
                keywords = list(
                    dict.fromkeys(
                        word for word in words if len(word) > 2 and word not in skip
                    )
                )[:160]
                if keywords:
                    match = " OR ".join('"' + word + '"' for word in keywords)
                    sql = (
                        "SELECT c.rowid"
                        + join
                        + "JOIN lookup ON lookup.rowid=c.rowid "
                        + condition
                        + " AND lookup MATCH ? ORDER BY bm25(lookup,3,1,0.5) LIMIT 210"
                    )
                    ids.update(row[0] for row in db.execute(sql, params + [match]))
            if not ids:
                return []
            fields = "stamp,c.moment,session,pos,kind,label,text,result"
            sql = (
                f"SELECT {fields}"
                + join
                + "WHERE c.rowid IN ("
                + ",".join("?" for _ in ids)
                + ") ORDER BY c.moment,v.moment,c.batch,pos"
            )
            from .retrieval import source_excerpt

            records = []
            for row in db.execute(sql, list(ids)):
                card = Card(*row)
                if len(card.result) > 20000:
                    card.result = source_excerpt(
                        card.result, 2900, search + " " + card.text[:1000]
                    )
                if len(card.text) > 20000:
                    card.text = source_excerpt(card.text, 2900, search)
                records.append(card)
            return records
