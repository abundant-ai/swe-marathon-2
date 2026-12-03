"""The index: every record on file, the CRM merges, the codename lines and what each was bound to,
and loading, saving and change application.

The index keeps the records themselves, so a change feed can be applied without the export. A put
replaces one record and a delete removes one; a merge is recorded with every record of both
customers at that moment and the merged-away record as it was; an unmerge restores that record and
drops the merge; a change addressed to a customer by key acts on the customer whose key that id is
at that moment. Each codename line is bound when it arrives to the customer its name then names.
"""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile

from . import identity, names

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
CRM = "crm/accounts.csv"
CONTRACTS = "contracts/contracts.csv"
FILE = "records.json"
VERSION = 3
LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d) (\d\d:\d\d)\] ([^:]+): (.*)$")
ASSIGN = re.compile(r"^(.+?) now refers to (.+)$")
RETIRE = re.compile(r"^(.+?) is retired$")


def bot_lines(text: str):
    """(stamp, index, kind, codename, target name) for each codebot line of a chat thread."""
    out = []
    for i, line in enumerate(text.splitlines()):
        m = LINE.match(line)
        if not m or m.group(3).strip() != "codebot":
            continue
        stamp = f"{m.group(1)}T{m.group(2)}:00Z"
        body = m.group(4).strip()
        a, r = ASSIGN.match(body), RETIRE.match(body)
        if a:
            out.append((stamp, i, "assign", a.group(1).strip(), a.group(2).strip()))
        elif r:
            out.append((stamp, i, "retire", r.group(1).strip(), None))
    return out


class Store:
    def __init__(self):
        self.tables = {s: {} for s in (*CSV_KEYS, *TICKET_KEYS, *TEXT_DIRS, CATALOG)}
        # one entry per CRM merge in feed order: {"winner", "loser", "loser_row", "group", "undone"}
        self.merges = []
        self.redirect = {}  # merged-away crm_id -> the crm_id it went into
        self.bound = {}  # thread id -> {line index: crm id the codename was bound to, or None}
        self._links = None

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
        st.bind_export()
        return st

    def bind_export(self):
        """Bind every codename line of the export, the records on file being the export's."""
        index = names.NameIndex.full(self)
        for tid, text in self.tables["chat"].items():
            self.bound[tid] = {}
            for stamp, i, kind, _code, target in bot_lines(text):
                if kind == "assign":
                    self.bound[tid][str(i)] = index.bind(target, stamp[:10])

    # --- persistence ----------------------------------------------------------------------------

    @classmethod
    def load(cls, index: str) -> Store:
        with open(os.path.join(index, FILE), encoding="utf-8") as f:
            data = json.load(f)
        st = cls()
        st.tables.update(data["tables"])
        st.merges = data["merges"]
        st.redirect = data["redirect"]
        st.bound = data["bound"]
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
                    "bound": self.bound,
                },
                f,
                separators=(",", ":"),
            )
        os.replace(tmp, os.path.join(index, FILE))

    # --- identity --------------------------------------------------------------------------------

    @property
    def crm(self):
        return self.tables[CRM]

    @property
    def links(self) -> identity.Links:
        if self._links is None:
            self._links = identity.Links(self.crm, self.merges)
        return self._links

    def groups(self):
        return [m["group"] for m in self.merges if not m.get("undone")]

    def final(self, crm_id):
        """The record a CRM id stands for now: itself, or where it was merged; None if gone."""
        seen = set()
        while crm_id in self.redirect and crm_id not in seen:
            seen.add(crm_id)
            crm_id = self.redirect[crm_id]
        return crm_id if crm_id in self.crm else None

    def key_now(self, crm_id):
        """The key of the customer an on-file record belongs to at this moment."""
        return self.links.key(self.links.customer_of(crm_id))

    # --- changes ---------------------------------------------------------------------------------

    def apply(self, change: dict) -> None:
        op, source = change["op"], change["source"]
        if op == "merge":
            self.merge(change["winner"], change["loser"])
            return
        if op == "unmerge":
            self.unmerge(change["loser"])
            return
        if op == "move_contracts":
            self.move_contracts(change["customer"], change["to"])
            return
        if op == "erase":
            self.erase(change["customer"])
            return
        table = self.tables.setdefault(source, {})
        if op == "delete":
            if source == CRM:
                self.links.remove(change["id"])
            if source == "chat":
                self.bound.pop(change["id"], None)
            table.pop(change["id"], None)
            return
        if op != "put":
            raise ValueError(f"unknown change {op!r}")
        if "text" in change:
            table[change["id"]] = change["text"]
            if source == "chat":
                self.bind_thread(change["id"])
        elif source in CSV_KEYS:
            rec = {
                k: ("" if v is None else str(v)) for k, v in change["record"].items()
            }
            rid = rec[CSV_KEYS[source]]
            if source == CRM:
                self.links.remove(rid)
                table[rid] = rec
                self.links.add(rid, rec)
            else:
                table[rid] = rec
        elif source in TICKET_KEYS:
            table[change["record"][TICKET_KEYS[source]]] = change["record"]
        elif source == CATALOG:
            table[change["record"]["service_id"]] = change["record"]
        else:
            raise ValueError(f"unknown source {source!r}")

    def merge(self, winner: str, loser: str) -> None:
        winner_f, loser_f = self.final(winner), self.final(loser)
        if winner_f is None or loser_f is None or winner_f == loser_f:
            return
        near = self.links.customers_near([winner_f, loser_f])
        both = (near[winner_f] | near[loser_f]) - {loser_f, winner_f}
        group = [winner_f, *sorted(both)]
        self.merges.append(
            {
                "winner": winner_f,
                "loser": loser_f,
                "loser_row": dict(self.crm[loser_f]),
                "group": group,
                "undone": False,
            }
        )
        self.links.remove(loser_f)
        del self.crm[loser_f]
        self.redirect[loser_f] = winner_f
        self.links.add_merge(len(self.merges) - 1)

    def unmerge(self, loser: str) -> None:
        """Undo the merge in force that took `loser` away (the latest one)."""
        for i in range(len(self.merges) - 1, -1, -1):
            m = self.merges[i]
            if m["loser"] == loser and not m.get("undone"):
                break
        else:
            return
        if loser in self.crm:
            return
        self.links.drop_merge(i)
        m["undone"] = True
        self.redirect.pop(loser, None)
        self.crm[loser] = dict(m["loser_row"])
        self.links.add(loser, self.crm[loser])

    def customer_by_key(self, key):
        """The records of the customer whose key `key` is at this moment, or None."""
        if key not in self.crm:
            return None
        rows = self.links.customer_of(key)
        return rows if self.links.key(rows) == key else None

    def move_contracts(self, key, to) -> None:
        rows = self.customer_by_key(key)
        if rows is None:
            return
        for c in self.tables[CONTRACTS].values():
            if self.final(c["crm_id"]) in rows:
                c["crm_id"] = to

    def erase(self, key) -> None:
        rows = self.customer_by_key(key)
        if rows is None:
            return
        for r in sorted(rows):
            self.links.remove(r)
            del self.crm[r]

    def bind_thread(self, tid):
        """Bind the codename lines of a thread that has just arrived."""
        self.bound[tid] = {}
        lines = [x for x in bot_lines(self.tables["chat"][tid]) if x[2] == "assign"]
        if not lines:
            return
        index = names.NameIndex.near(self, [x[4] for x in lines])
        for stamp, i, _kind, _code, target in lines:
            self.bound[tid][str(i)] = index.bind(target, stamp[:10])
