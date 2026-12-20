"""Reading the nightly export into records."""

from __future__ import annotations

import csv
import json
import os
import re

CSV_FILES = {
    "accounts": ("crm/accounts.csv", "crm_id"),
    "name_history": ("crm/name_history.csv", "record_id"),
    "trading_names": ("crm/trading_names.csv", "record_id"),
    "contacts": ("crm/contacts.csv", "contact_id"),
    "contracts": ("contracts/contracts.csv", "contract_no"),
    "amendments": ("contracts/amendments.csv", "amendment_no"),
    "teams": ("org/teams.csv", "team_id"),
    "people": ("org/people.csv", "employee_id"),
    "rota": ("org/rota.csv", "rota_id"),
}
TEXT_DIRS = {
    "memos": "org/memos",
    "incidents": "incidents",
    "chat": "chat",
    "summaries": "contracts/summaries",
}
TICKETS = "tickets/deskline.jsonl"


def read_csv(path, key):
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                out[row[key]] = dict(row)
    return out


def read_text_dir(path):
    out = {}
    if os.path.isdir(path):
        for name in sorted(os.listdir(path)):
            with open(os.path.join(path, name), encoding="utf-8") as f:
                out[os.path.splitext(name)[0]] = f.read()
    return out


def read_export(root):
    """Every table of an export, keyed by record id."""
    tables = {}
    for table, (rel, key) in CSV_FILES.items():
        tables[table] = read_csv(os.path.join(root, rel), key)
    for table, rel in TEXT_DIRS.items():
        tables[table] = read_text_dir(os.path.join(root, rel))
    tables["tickets"] = {}
    path = os.path.join(root, TICKETS)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    tables["tickets"][rec["ticketId"]] = rec
    with open(os.path.join(root, "services", "catalog.json"), encoding="utf-8") as f:
        tables["services"] = {s["service_id"]: s for s in json.load(f)}
    return tables


def header_fields(text):
    out = {}
    for line in text.splitlines():
        if not line.strip():
            break
        k, sep, v = line.partition(":")
        if sep:
            out[k.strip().lower()] = v.strip()
    return out


def summary_terms(text, services_by_name):
    """Tier and services from a contract summary."""
    tier = re.search(r"at (\w+) level", text)
    names = re.search(r"for: (.+?)\. The monthly", text, re.DOTALL)
    svcs = []
    if names:
        for n in names.group(1).split(","):
            sid = services_by_name.get(n.strip())
            if sid:
                svcs.append(sid)
    return (tier.group(1) if tier else None), svcs
