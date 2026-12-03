"""Answers to console requests (REQUESTS.md)."""

from __future__ import annotations

from . import norm
from .model import Model, day_of

CAP = 5


class Abstain(Exception):
    pass


def cite(ids):
    return sorted({i for i in ids if i})[:CAP]


class Answerer:
    def __init__(self, model: Model):
        self.m = model

    def key(self, cust):
        return self.m.key[cust]

    def cust(self, crm_id):
        cust = self.m.customer(crm_id)
        if cust is None:
            raise Abstain
        return cust

    def answer(self, req: dict) -> dict:
        handler = getattr(self, "k_" + str(req.get("kind")), None)
        try:
            if handler is None:
                raise Abstain
            value, evidence = handler(req.get("args") or {})
        except (Abstain, KeyError, ValueError, TypeError):
            return {"id": req.get("id"), "value": None, "evidence": [], "abstain": True}
        return {
            "id": req.get("id"),
            "value": value,
            "evidence": evidence,
            "abstain": False,
        }

    def k_customer(self, a):
        cust, ev = self.m.resolve_name(a["name"], a["on"])
        if cust is None:
            raise Abstain
        return self.key(cust), [min(ev)]

    def k_ticket_customer(self, a):
        cust, ev = self.m.ticket_owner.get(a["ticket"], (None, None))
        if cust is None:
            raise Abstain
        return self.key(cust), cite([a["ticket"], ev])

    def k_contracts(self, a):
        nos = self.m.contracts_of(self.cust(a["crm_id"]), a["on"])
        return nos, cite(nos)

    def k_tier(self, a):
        no = a["contract"]
        if no not in self.m.contracts:
            raise Abstain
        ok, t = self.m.active(no, a["on"])
        if not ok:
            raise Abstain
        return t["tier"], cite([no, t["tier_src"]])

    def k_monthly_fees(self, a):
        total, nos = self.m.fees_of(self.cust(a["crm_id"]), a["on"])
        return norm.money_text(total), cite(nos)

    def k_owner(self, a):
        if a["service"] not in self.m.catalog:
            raise Abstain
        team, src = self.m.owner(a["service"], a["on"])
        if team is None:
            raise Abstain
        return team, [src]

    def k_on_call(self, a):
        if a["service"] not in self.m.catalog:
            raise Abstain
        emp, src, rid = self.m.on_call(a["service"], norm.iso_time(a["at"]))
        if emp is None:
            raise Abstain
        return emp, cite([src, rid])

    def k_incident_customers(self, a):
        inc = self.m.incidents.get(a["incident"])
        if inc is None:
            raise Abstain
        return sorted(self.key(c) for c in inc["customers"]), [a["incident"]]

    def k_customer_incidents(self, a):
        cust = self.cust(a["crm_id"])
        got = sorted(
            i
            for i, inc in self.m.incidents.items()
            if cust in inc["customers"]
            and inc["severity"] == a["severity"]
            and a["from"] <= day_of(inc["started"]) <= a["to"]
        )
        return got, cite(got)

    def k_ticket_count(self, a):
        cust = self.cust(a["crm_id"])
        n = sum(
            1
            for tid, tk in self.m.tickets.items()
            if self.m.ticket_owner[tid][0] == cust
            and tk["priority"] == a["priority"]
            and a["from"] <= day_of(tk["opened"]) <= a["to"]
        )
        return n, []

    def k_gold_breach(self, a):
        counts = {}
        for tid, tk in self.m.tickets.items():
            cust = self.m.ticket_owner[tid][0]
            day = day_of(tk["opened"])
            if (
                cust is None
                or tk["priority"] != "P1"
                or not (a["from"] <= day <= a["to"])
            ):
                continue
            for no in self.m.contracts_of(cust, day):
                t = self.m.terms(no, day)
                if t["tier"] == "Gold" and tk["service"] in t["services"]:
                    counts[cust] = counts.get(cust, 0) + 1
                    break
        return sorted(self.key(c) for c, n in counts.items() if n >= 2), []

    def k_same_customer(self, a):
        return self.cust(a["crm_a"]) == self.cust(a["crm_b"]), []

    def k_ticket_escalation(self, a):
        got = self.m.escalation(a["ticket"])
        if got is None:
            raise Abstain
        return got, []

    def k_customer_services(self, a):
        cust, _ev = self.m.resolve_name(a["name"], a["on"])
        if cust is None:
            raise Abstain
        return self.m.services_of(cust, a["on"]), []

    def k_incident_gold_customers(self, a):
        if a["incident"] not in self.m.incidents:
            raise Abstain
        return self.m.gold_hit(a["incident"]), []
