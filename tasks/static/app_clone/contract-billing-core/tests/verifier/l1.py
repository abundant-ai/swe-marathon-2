"""Replay the organisation timelines on one clock and score every checkpoint read and near-miss write.

Units and weights (fixed before the replay from the recorded answers):
- a near-miss write: weight 1, exact status and body. A customer's near-miss writes count only once the service
  has accepted that customer's valid base contract (so a service that refuses everything earns nothing here);
- at each checkpoint: the customer's invoice pages (number, issuing date, payment status, overdue flag, total and the
  page metadata), weight 1, exact, once the customer has invoices; each contract read, weight 1, exact; each
  current-usage read of an active contract, weight 1 + its lines, exact;
- at the customer's last checkpoint: each recorded invoice, weight 1 + its fees, scored by compare.invoice_score
  (its number 1, the rest all or nothing); each credit note, weight 1 + its items, compare.note_score. Each invoice
  or credit note the service lists that matches none recorded takes its own weight off the customer's points
  (never below zero).
A family's score is its customers' points over their weights.
"""

from __future__ import annotations

import time
import traceback
from collections import defaultdict

from . import compare
from .service import NoAnswer, Service

FAMILY_WEIGHTS = {"C1": 0.12, "C2": 0.14, "C3": 0.14, "C5": 0.17, "C6": 0.43}
PAGE_CAP = 200
SILENT_LIMIT = 50  # consecutive requests without an answer after which the service is taken as gone
FAULTS = (
    TypeError,
    KeyError,
    AttributeError,
    ValueError,
    IndexError,
    RecursionError,
    compare.TooDeep,
)


class Tally:
    def __init__(self, golden: dict):
        self.family = {}
        self.weight = defaultdict(float)
        self.points = defaultdict(float)
        self.penalty = defaultdict(float)
        self.failures: list[str] = []
        self.faults: list[str] = []
        for c in golden["customers"]:
            self.family[(c["org"], c["cust"])] = c["family"]
        for oi, org in enumerate(golden["orgs"]):
            for a in org["actions"]:
                if a["cust"] < 0:
                    continue
                self.weight[(oi, a["cust"])] += unit_weight(a)

    def add(self, who: tuple, points: float) -> None:
        self.points[who] += points

    def fail(self, note: str) -> None:
        if len(self.failures) < 300:
            self.failures.append(note)

    def scores(self) -> dict:
        fam_w, fam_p = defaultdict(float), defaultdict(float)
        for who, weight in list(self.weight.items()):
            fam = self.family[who]
            fam_w[fam] += weight
            fam_p[fam] += max(0.0, self.points[who] - self.penalty[who])
        return {
            f: (fam_p[f] / fam_w[f] if fam_w[f] else 0.0) for f in FAMILY_WEIGHTS
        } | {"_weights": dict(fam_w), "_points": dict(fam_p)}


def usage_units(want: dict) -> int:
    """A current-usage read is a unit only for an active contract (recorded answer 200)."""
    return 1 + len(want["body"]["usage"]["fees"]) if want["status"] == 200 else 0


def unit_weight(a: dict) -> float:
    if a["kind"] == "req":
        return 1.0 if a.get("grade") else 0.0
    if a["kind"] != "check":
        return 0.0
    e = a["expect"]
    weight = (1.0 if has_rows(e["summary"]) else 0.0) + len(e["contracts"])
    weight += sum(usage_units(u) for u in e["usage"].values())
    if a["final"]:
        weight += sum(1 + len(i["fees"]) for i in e["invoices"])
        weight += sum(1 + len(n["items"]) for n in e["credit_notes"])
    return weight


def has_rows(summary_pages: list) -> bool:
    """Invoice pages count as a unit only once the customer has invoices."""
    return any(p["rows"] for p in summary_pages)


def pages(ask, route: str, name: str, customer: str, per_page: int):
    """The candidate's pages for one customer, or None when a page could not be read."""
    out = []
    for page in range(1, PAGE_CAP + 1):
        status, body = ask(
            "GET",
            f"{route}?external_customer_id={customer}&page={page}&per_page={per_page}",
        )
        if (
            status != 200
            or not isinstance(body, dict)
            or not isinstance(body.get(name), list)
        ):
            return None
        meta = body.get("meta")
        out.append({"meta": meta, name: body[name]})
        if not isinstance(meta, dict) or meta.get("next_page") is None:
            return out
    return out


def summary(got_pages) -> list | None:
    if got_pages is None:
        return None
    out = []
    for p in got_pages:
        rows = []
        for i in p["invoices"]:
            if not isinstance(i, dict):
                return None
            rows.append(
                [
                    i.get("number"),
                    i.get("issuing_date"),
                    i.get("payment_status"),
                    i.get("payment_overdue"),
                    i.get("total_amount_cents"),
                ]
            )
        out.append({"meta": p["meta"], "rows": rows})
    return out


class L1:
    def __init__(self, svc: Service, golden: dict, tally: Tally, deadline: float):
        self.svc = svc
        self.g = golden
        self.t = tally
        self.deadline = deadline
        self.keys: list[str | None] = []
        self.clock_failures = 0
        self.silent = 0
        self.gate: dict[tuple, bool] = {}

    def over(self) -> bool:
        return time.monotonic() > self.deadline or self.silent >= SILENT_LIMIT

    def ask(self, method, path, body=None, key=None):
        if self.over():
            return None, None
        try:
            answer = self.svc.request(method, path, body, key=key)
        except NoAnswer:
            self.silent += 1
            if not self.svc.alive():
                self.t.fail("the service stopped; started again")
                self.svc.start()
            return None, None
        self.silent = 0
        return answer

    def run(self) -> None:
        for org in self.g["orgs"]:
            status, body = self.ask(
                "POST", "/_ops/organizations", {"name": org["name"]}
            )
            try:
                self.keys.append(
                    body["organization"]["api_key"] if status == 200 else None
                )
            except (TypeError, KeyError):
                self.keys.append(None)
        queue = []
        for oi, org in enumerate(self.g["orgs"]):
            for n, a in enumerate(org["actions"]):
                queue.append((a["at"], oi, n, a))
        queue.sort(key=lambda item: item[:3])
        clock = None
        for at, oi, _, a in queue:
            if self.over():
                self.t.fail("time ran out, or the service stopped answering")
                return
            if clock is None or at > clock:
                status, _ = self.ask("PUT", "/_ops/clock", {"now": instant(at)})
                if status != 200:
                    self.clock_failures += 1
                    self.t.fail(f"clock move to {instant(at)} answered {status}")
                clock = at
            try:
                self.act(oi, a)
            except FAULTS:
                if len(self.t.faults) < 20:
                    self.t.faults.append(traceback.format_exc(limit=4))
                self.t.fail(f"an answer could not be read at {instant(a['at'])}")

    def act(self, oi: int, a: dict) -> None:
        key = self.keys[oi]
        who = (oi, a["cust"])
        kind = a["kind"]
        if kind == "req":
            status, body = self.ask(a["method"], a["path"], a["body"], key=key)
            if a.get("gate"):
                self.gate[who] = status == 200
            if a.get("grade"):
                if self.gate.get(who) and compare.exact(a["expect"], status, body):
                    self.t.add(who, 1.0)
                else:
                    self.t.fail(
                        f"near-miss {a['method']} {a['path']} at {instant(a['at'])}"
                    )
        elif kind == "pay":
            if not a["applies"]:
                return
            got = pages(
                self.reader(key), "/api/v2/invoices", "invoices", a["customer"], 100
            )
            items = [i for p in got or [] for i in p["invoices"]]
            if (
                a["ordinal"] < len(items)
                and isinstance(items[a["ordinal"]], dict)
                and isinstance(items[a["ordinal"]].get("id"), str)
            ):
                self.ask(
                    "PUT",
                    f"/api/v2/invoices/{quote(items[a['ordinal']]['id'])}",
                    {"invoice": {"payment_status": a["status"]}},
                    key=key,
                )
        elif kind == "check":
            self.check(key, who, a)

    def reader(self, key):
        return lambda method, path: self.ask(method, path, key=key)

    def check(self, key, who, a) -> None:
        e = a["expect"]
        read = self.reader(key)
        if has_rows(e["summary"]):
            got = summary(
                pages(
                    read, "/api/v2/invoices", "invoices", a["customer"], a["per_page"]
                )
            )
            if got is not None and compare.same(e["summary"], got):
                self.t.add(who, 1.0)
            else:
                self.t.fail(f"invoice pages of {a['customer']} at {instant(a['at'])}")
        for ext, want in e["contracts"].items():
            status, body = read("GET", f"/api/v2/contracts/{quote(ext)}")
            if compare.exact(want, status, body):
                self.t.add(who, 1.0)
            else:
                self.t.fail(f"contract {ext} at {instant(a['at'])}")
        for ext, want in e["usage"].items():
            weight = usage_units(want)
            if not weight:
                continue
            status, body = read("GET", f"/api/v2/contracts/{quote(ext)}/current_usage")
            if compare.exact(want, status, body):
                self.t.add(who, float(weight))
            else:
                self.t.fail(f"current usage of {ext} at {instant(a['at'])}")
        if not a["final"]:
            return
        listed = pages(read, "/api/v2/invoices", "invoices", a["customer"], 100)
        invoices = [i for p in listed or [] for i in p["invoices"]]
        pairs, extra = compare.match_by_date(e["invoices"], invoices)
        for want, have in pairs:
            score = compare.invoice_score(want, have)
            self.t.add(who, (1 + len(want["fees"])) * score)
            if score < 1:
                self.t.fail(f"invoice {want['number']} of {a['customer']}")
        for item in extra:
            fees = item.get("fees") if isinstance(item, dict) else None
            self.t.penalty[who] += 1 + min(
                len(fees) if isinstance(fees, list) else 0, 200
            )
        listed = pages(read, "/api/v2/credit_notes", "credit_notes", a["customer"], 100)
        notes = [n for p in listed or [] for n in p["credit_notes"]]
        pairs, extra = compare.match_by_date(e["credit_notes"], notes)
        for want, have in pairs:
            score = compare.note_score(want, have)
            self.t.add(who, (1 + len(want["items"])) * score)
            if score < 1:
                self.t.fail(f"credit note {want['number']} of {a['customer']}")
        for item in extra:
            items = item.get("items") if isinstance(item, dict) else None
            self.t.penalty[who] += 1 + min(
                len(items) if isinstance(items, list) else 0, 200
            )


def instant(ms: int) -> str:
    import datetime as dt

    moment = dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=ms)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{ms % 1000:03d}Z"


def quote(text: str) -> str:
    from urllib.parse import quote as q

    return q(text, safe="")
