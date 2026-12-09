"""Applying a night's change feed to the index."""

from __future__ import annotations

import json
import logging
import os

from .index import Index

log = logging.getLogger("acctgraph.update")

TABLE_OF = {
    "crm/accounts.csv": ("accounts", "crm_id"),
    "crm/name_history.csv": ("name_history", "record_id"),
    "crm/trading_names.csv": ("trading_names", "record_id"),
    "crm/contacts.csv": ("contacts", "contact_id"),
    "contracts/contracts.csv": ("contracts", "contract_no"),
    "contracts/amendments.csv": ("amendments", "amendment_no"),
    "org/rota.csv": ("rota", "rota_id"),
    "tickets/deskline.jsonl": ("tickets", "ticketId"),
    "org/memos": ("memos", None),
    "incidents": ("incidents", None),
    "chat": ("chat", None),
    "contracts/summaries": ("summaries", None),
}


def read_changes(changes_dir):
    with open(os.path.join(changes_dir, "changes.jsonl"), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def apply_put(idx, change):
    where = TABLE_OF.get(change["source"])
    if where is None:
        return
    table, key = where
    if key is None:
        idx.tables[table][change["id"]] = change["text"]
    else:
        idx.tables[table][change["record"][key]] = change["record"]


def apply_merge(idx, change):
    accounts = idx.tables["accounts"]
    if change["winner"] in accounts and change["loser"] in accounts:
        accounts[change["loser"]]["name"] = accounts[change["winner"]]["name"]


def update(changes_dir, path):
    idx = Index.load(path)
    deleted = []
    for change in sorted(read_changes(changes_dir), key=lambda c: c["seq"]):
        if change["op"] == "put":
            apply_put(idx, change)
        elif change["op"] == "merge":
            apply_merge(idx, change)
        elif change["op"] == "delete":
            deleted.append(change["id"])
            # keep the graph consistent with every deletion as it happens
            idx.learn_names()
            idx.build()
    log.info("%d records deleted", len(deleted))
    idx.learn_names()
    idx.build()
    idx.save()
