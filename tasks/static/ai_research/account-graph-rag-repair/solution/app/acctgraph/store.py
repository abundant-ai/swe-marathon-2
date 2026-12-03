"""The index: every record on file, the CRM merges, and loading, saving and change application.

The index keeps the records themselves, so a change feed can be applied without the export: a put
replaces one record, a delete removes one, and a merge is recorded with the records it joins.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile

from . import identity

CSV_KEYS = {
    "crm/accounts.csv": "crm_id",
    "crm/name_history.csv": "record_id",
    "crm/trading_names.csv": "record_id",
    "crm/contacts.csv": "contact_id",
    "contracts/contracts.csv": "contract_no",
    "contracts/amendments.csv": "amendment_no",
    "org/teams.csv": "team_id",
    "org/people.csv": "employee_id",
    "org/rota.csv": "rota_id",
}
TICKET_KEYS = {"tickets/deskline.jsonl": "ticketId", "tickets/tracewell.jsonl": "id"}
TEXT_DIRS = ("org/memos", "incidents", "chat", "contracts/summaries")
CATALOG = "services/catalog.json"
FILE = "records.json"
VERSION = 2


class Store:
    def __init__(self):
        self.tables = {s: {} for s in (*CSV_KEYS, *TICKET_KEYS, *TEXT_DIRS, CATALOG)}
        self.merges = []  # {"winner", "loser", "loser_name", "joined": [crm ids of both sides]}
        self.redirect = {}  # merged-away crm_id -> the crm_id it went into

    # --- the export ---------------------------------------------------------------------------

    @classmethod
    def from_export(cls, root: str) -> Store:
        st = cls()
        for rel, key in CSV_KEYS.items():
            path = os.path.join(root, rel)
            if os.path.exists(path):
                with open(path, encoding="utf-8", newline="") as f:
                    for row in csv.DictReader(f):
                        st.tables[rel][row[key]] = dict(row)
        for rel, key in TICKET_KEYS.items():
            path = os.path.join(root, rel)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            rec = json.loads(line)
                            st.tables[rel][rec[key]] = rec
        for rel in TEXT_DIRS:
            d = os.path.join(root, rel)
            if os.path.isdir(d):
                for name in sorted(os.listdir(d)):
                    p = os.path.join(d, name)
                    if os.path.isfile(p):
                        with open(p, encoding="utf-8") as f:
                            st.tables[rel][os.path.splitext(name)[0]] = f.read()
        path = os.path.join(root, CATALOG)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for svc in json.load(f):
                    st.tables[CATALOG][svc["service_id"]] = svc
        return st

    # --- persistence ----------------------------------------------------------------------------

    @classmethod
    def load(cls, index: str) -> Store:
        with open(os.path.join(index, FILE), encoding="utf-8") as f:
            data = json.load(f)
        st = cls()
        st.tables.update(data["tables"])
        st.merges = data["merges"]
        st.redirect = data["redirect"]
        return st

    def save(self, index: str) -> None:
        os.makedirs(index, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=index, prefix=".records.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "version": VERSION,
                    "tables": self.tables,
                    "merges": self.merges,
                    "redirect": self.redirect,
                },
                f,
            )
        os.replace(tmp, os.path.join(index, FILE))

    # --- changes ---------------------------------------------------------------------------------

    def apply(self, change: dict) -> None:
        op, source = change["op"], change["source"]
        if op == "merge":
            self.merge(change["winner"], change["loser"])
            return
        table = self.tables.setdefault(source, {})
        if op == "delete":
            table.pop(change["id"], None)
            return
        if op != "put":
            raise ValueError(f"unknown change {op!r}")
        if "text" in change:
            table[change["id"]] = change["text"]
        elif source in CSV_KEYS:
            rec = {
                k: ("" if v is None else str(v)) for k, v in change["record"].items()
            }
            table[rec[CSV_KEYS[source]]] = rec
        elif source in TICKET_KEYS:
            table[change["record"][TICKET_KEYS[source]]] = change["record"]
        elif source == CATALOG:
            table[change["record"]["service_id"]] = change["record"]
        else:
            raise ValueError(f"unknown source {source!r}")

    def merge(self, winner: str, loser: str) -> None:
        crm = self.tables["crm/accounts.csv"]
        winner_f, loser_f = self.final(winner), self.final(loser)
        if winner_f is None or loser_f is None or winner_f == loser_f:
            return
        clusters = identity.resolve(crm, self.merges)
        joined = sorted(
            r
            for r, c in clusters.items()
            if c in (clusters[winner_f], clusters[loser_f]) and r != loser_f
        )
        self.merges.append(
            {
                "winner": winner_f,
                "loser": loser_f,
                "loser_name": crm[loser_f]["name"],
                "joined": joined,
            }
        )
        del crm[loser_f]
        self.redirect[loser_f] = winner_f

    def final(self, crm_id: str):
        """The record a CRM id stands for now: itself, or where it was merged; None if gone."""
        seen = set()
        while crm_id in self.redirect and crm_id not in seen:
            seen.add(crm_id)
            crm_id = self.redirect[crm_id]
        return crm_id if crm_id in self.tables["crm/accounts.csv"] else None
