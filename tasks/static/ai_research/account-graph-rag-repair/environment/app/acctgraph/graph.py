"""The account graph: customers, their names, contracts, services, teams, tickets and incidents."""

from __future__ import annotations

import re
from decimal import Decimal

from . import matching
from .sources import header_fields, summary_terms

ASSIGN = re.compile(r"\] codebot: (.+?) now refers to (.+)$")


def customer_name(text):
    """The node name of a customer: its name in lower case without punctuation."""
    return " ".join(re.sub(r"[^0-9a-z&]+", " ", (text or "").lower()).split())


def fee(text):
    return Decimal((text or "0").replace(",", ""))


class Graph:
    """Built from the stored tables, the stored alias list and the stored customer keys."""

    def __init__(self, tables, aliases, keys):
        self.t = tables
        self.aliases = aliases
        self.keys = keys
        self.services = tables["services"]
        self.services_by_name = {v["name"]: k for k, v in self.services.items()}
        self._customers()
        self._contracts()
        self._ownership()
        self._tickets()
        self._incidents()

    # --- customers ------------------------------------------------------------------------------

    def _customers(self):
        self.nodes = {}
        for crm in sorted(self.t["accounts"]):
            row = self.t["accounts"][crm]
            self.nodes.setdefault(customer_name(row["name"]), []).append(crm)
        for name, rows in self.nodes.items():
            if name not in self.keys:
                self.keys[name] = min(
                    rows, key=lambda r: (self.t["accounts"][r]["created"], r)
                )
        self.node_of_row = {r: n for n, rows in self.nodes.items() for r in rows}

    def node(self, crm_id):
        return self.node_of_row.get(crm_id)

    def key(self, node):
        return self.keys.get(node)

    def lookup(self, name):
        """The customer node a name refers to: the closest known alias."""
        best = matching.closest(name, self.aliases)
        return self.node_of_row.get(self.aliases[best]) if best else None

    # --- contracts --------------------------------------------------------------------------------

    def _contracts(self):
        self.contracts = {}
        self.contract_of_row = {}
        for no in sorted(self.t["contracts"]):
            c = self.t["contracts"][no]
            tier, svcs = summary_terms(
                self.t["summaries"].get(no, ""), self.services_by_name
            )
            terms = {
                "start": c["start"],
                "end": c["end"],
                "tier": tier or c["sla_tier"],
                "fee": fee(c["monthly_fee"]),
                "services": svcs,
            }
            for a in sorted(
                self.t["amendments"].values(), key=lambda a: a["amendment_no"]
            ):
                if a["contract_no"] != no:
                    continue
                if a["change"] == "end":
                    terms["end"] = a["value"]
                elif a["change"] == "fee":
                    terms["fee"] = fee(a["value"])
            self.contracts[no] = terms
            self.contract_of_row[c["crm_id"]] = no

    def contracts_of(self, node, day):
        out = []
        for r in self.nodes.get(node, []):
            no = self.contract_of_row.get(r)
            if no and self.contracts[no]["start"] <= day <= self.contracts[no]["end"]:
                out.append(no)
        return sorted(out)

    # --- teams and services -----------------------------------------------------------------------

    def _ownership(self):
        team_by_name = {row["name"]: tid for tid, row in self.t["teams"].items()}
        self.owner_of = {
            sid: (s["owner_team"], sid) for sid, s in self.services.items()
        }
        moves = []
        for mid, text in self.t["memos"].items():
            h = header_fields(text)
            sid = re.search(r"\((SVC-\d+)\)", text)
            team = re.search(
                r"the (.+?) team owns |to the (.+?) team on |passes to the (.+?) team",
                text,
            )
            if sid and team:
                name = next(g for g in team.groups() if g)
                if name in team_by_name:
                    moves.append(
                        (h.get("effective", ""), mid, sid.group(1), team_by_name[name])
                    )
        for _eff, mid, sid, tid in sorted(moves):
            self.owner_of[sid] = (tid, mid)
        self.rota = {}
        for rid, r in self.t["rota"].items():
            self.rota.setdefault(r["team_id"], []).append(
                (r["start"], r["end"], rid, r["employee_id"])
            )

    def on_call(self, sid, at):
        team, src = self.owner_of.get(sid, (None, None))
        for start, end, rid, emp in sorted(self.rota.get(team, [])):
            if start <= at < end:
                return emp, src, rid
        return None, None, None

    # --- tickets and incidents ------------------------------------------------------------------

    def _tickets(self):
        by_email = {
            c["email"].lower(): c["crm_id"] for c in self.t["contacts"].values()
        }
        self.tickets = {}
        for tid, r in self.t["tickets"].items():
            d, _time = r["opened"].split()
            dd, mm, yyyy = d.split("/")
            node = self.node(by_email.get(r["requester"].lower())) or self.lookup(
                r["customer"]
            )
            self.tickets[tid] = {
                "opened": f"{yyyy}-{mm}-{dd}",
                "priority": r["priority"],
                "node": node,
                "service": r["service"],
            }

    def _incidents(self):
        self.incidents = {}
        for iid, text in self.t["incidents"].items():
            h = header_fields(text)
            nodes = set()
            for n in h.get("customers affected", "").split(";"):
                if n.strip() and n.strip() != "none known":
                    node = self.lookup(n.strip())
                    if node:
                        nodes.add(node)
            self.incidents[iid] = {
                "started": h.get("started", "")[:10],
                "severity": h.get("severity"),
                "nodes": nodes,
            }

    def codenames(self):
        out = {}
        for tid in sorted(self.t["chat"]):
            for line in self.t["chat"][tid].splitlines():
                m = ASSIGN.search(line)
                if m:
                    out[m.group(1).strip()] = m.group(2).strip()
        return out
