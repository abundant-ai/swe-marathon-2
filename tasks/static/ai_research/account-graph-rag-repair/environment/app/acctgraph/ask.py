"""Answering console requests from the index."""

from __future__ import annotations

import json
import os

from .graph import customer_name
from .index import Index

CACHE = "answer-cache.json"


class Asker:
    def __init__(self, idx: Index):
        self.idx = idx
        self.g = idx.build()
        try:
            with open(os.path.join(idx.path, CACHE), encoding="utf-8") as f:
                self.cache = json.load(f)
        except (OSError, ValueError):
            self.cache = {}

    def save_cache(self):
        try:
            self.idx.write(CACHE, self.cache)
        except OSError:
            pass

    def answer(self, req):
        ck = json.dumps([req.get("kind"), req.get("args")], sort_keys=True)
        if ck in self.cache:
            value, evidence = self.cache[ck]
        else:
            try:
                value, evidence = getattr(self, "k_" + req["kind"])(
                    req.get("args") or {}
                )
            except Exception:  # noqa: BLE001 - one bad request must not lose the rest of the file
                value, evidence = None, []
            self.cache[ck] = [value, evidence]
        return {
            "id": req.get("id"),
            "value": value,
            "evidence": evidence,
            "abstain": value is None,
        }

    def node_of(self, crm_id):
        node = self.g.node(crm_id)
        if node is None:
            raise KeyError(crm_id)
        return node

    def k_customer(self, a):
        node = self.g.lookup(a["name"])
        return self.g.key(node), self.g.nodes[node][:1]

    def k_ticket_customer(self, a):
        t = self.g.tickets[a["ticket"]]
        if t["node"] is None:
            raise KeyError(a["ticket"])
        return self.g.key(t["node"]), [a["ticket"]]

    def k_contracts(self, a):
        nos = self.g.contracts_of(self.node_of(a["crm_id"]), a["on"])
        return nos, nos[:5]

    def k_tier(self, a):
        return self.g.contracts[a["contract"]]["tier"], [a["contract"]]

    def k_monthly_fees(self, a):
        nos = self.g.contracts_of(self.node_of(a["crm_id"]), a["on"])
        total = sum(self.g.contracts[n]["fee"] for n in nos)
        return f"{total:.2f}", nos[:5]

    def k_owner(self, a):
        team, src = self.g.owner_of[a["service"]]
        return team, [src]

    def k_on_call(self, a):
        emp, src, rid = self.g.on_call(a["service"], a["at"])
        return emp, [x for x in (src, rid) if x]

    def k_incident_customers(self, a):
        inc = self.g.incidents[a["incident"]]
        return sorted(self.g.key(n) for n in inc["nodes"]), [a["incident"]]

    def k_customer_incidents(self, a):
        node = self.node_of(a["crm_id"])
        got = sorted(
            i
            for i, inc in self.g.incidents.items()
            if node in inc["nodes"]
            and inc["severity"] == a["severity"]
            and a["from"] <= inc["started"] <= a["to"]
        )
        return got, got[:5]

    def k_ticket_count(self, a):
        node = self.node_of(a["crm_id"])
        return sum(
            1
            for t in self.g.tickets.values()
            if t["node"] == node
            and t["priority"] == a["priority"]
            and a["from"] <= t["opened"] <= a["to"]
        ), []

    def k_gold_breach(self, a):
        counts = {}
        for t in self.g.tickets.values():
            if (
                t["node"] is None
                or t["priority"] != "P1"
                or not (a["from"] <= t["opened"] <= a["to"])
            ):
                continue
            for no in self.g.contracts_of(t["node"], t["opened"]):
                c = self.g.contracts[no]
                if c["tier"] == "Gold" and c["services"][:1] == [t["service"]]:
                    counts[t["node"]] = counts.get(t["node"], 0) + 1
        return sorted(self.g.key(n) for n, k in counts.items() if k >= 2), []

    def k_same_customer(self, a):
        return customer_name(
            self.idx.tables["accounts"][a["crm_a"]]["name"]
        ) == customer_name(self.idx.tables["accounts"][a["crm_b"]]["name"]), []


def ask(path, requests, out):
    asker = Asker(Index.load(path))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(requests, encoding="utf-8") as f, open(out, "w", encoding="utf-8") as w:
        for line in f:
            if line.strip():
                w.write(json.dumps(asker.answer(json.loads(line))) + "\n")
    asker.save_cache()
