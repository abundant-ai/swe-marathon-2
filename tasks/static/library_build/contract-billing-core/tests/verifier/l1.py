"""Replay the organisation timelines on one clock and score every checkpoint read and near-miss write.

Units and weights, fixed from the recorded answers before the replay:
- a near-miss write: weight 1, exact status and body. It counts only once the service has accepted that customer's
  valid base contract, and only if, at the customer's last checkpoint, the customer's first invoice is exact (so a
  service that refuses everything, or validates without billing, earns nothing here);
- at each checkpoint: the customer's invoice pages (issuing date, payment status, overdue flag and total of each
  row, and the page metadata), weight 1, once the customer has invoices; each contract read, weight 1 (one that
  answers 404 counts only once the service has accepted a contract of that customer); each current-usage read of an
  active contract, weight 1 + its lines; each refused current-usage read, weight 1, counted only when the same
  checkpoint's read of that contract is exact;
- at the customer's last checkpoint: each recorded invoice, weight 1 + its fees, scored by compare.invoice_score
  (its number 1, the rest all or nothing); each credit note, weight 1 + its invoice's fees, compare.note_score. For
  a customer whose invoices gate its near-miss writes, a fixed spread of GATE_SAMPLE of its invoices (the first and
  the last among them) is scored this way, and every credit note. An invoice or credit note earns its points only
  while it keeps the recorded order in its list; listed ones that match none recorded scale the list's points by
  recorded / (recorded + extra) and take their own weight off, down to 0 for that list (compare.document_points);
- also at the last checkpoint: each of the two final lists as a whole (rows, distinct identifiers, order of numbers,
  page metadata), weight 1; the customer read, a few invoices and every credit note read back by the identifier the
  list gave (the answer must carry that identifier), and for one customer of each organisation the organisation's
  taxes, metrics and webhook endpoints, weight 1 each.
A contract read counts only when the contract keeps the identifier it had at its earlier reads. A family's score is
its customers' points over their weights.
"""

from __future__ import annotations

import time
import traceback
from collections import defaultdict
from urllib.parse import quote as url_quote

from . import compare
from .service import NoAnswer, Service

FAMILY_WEIGHTS = {
    "C0": 0.07,
    "C1": 0.13,
    "C2": 0.19,
    "C3": 0.15,
    "C4": 0.09,
    "C5": 0.19,
    "C6": 0.18,
}
PAGE_CAP = 200
GATE_SAMPLE = 6  # invoices scored field by field for a customer whose invoices gate its near-miss writes
SILENT_LIMIT = 50  # consecutive requests without an answer after which the service is taken as gone


class Tally:
    def __init__(self, golden: dict):
        self.family = {}
        self.weight = defaultdict(float)
        self.points = defaultdict(float)
        self.pending = defaultdict(
            float
        )  # near-miss points waiting for the customer's first invoice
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
            fam_p[fam] += min(weight, self.points[who])
        return {
            f: (fam_p[f] / fam_w[f] if fam_w[f] else 0.0) for f in FAMILY_WEIGHTS
        } | {
            "_weights": dict(fam_w),
            "_points": dict(fam_p),
        }


def usage_units(want: dict) -> int:
    """A current-usage read of an active contract weighs 1 + its lines; a refused one weighs 1."""
    return 1 + len(want["body"]["usage"]["fees"]) if want["status"] == 200 else 1


def note_weight(note: dict, invoices: list) -> int:
    """A credit note weighs as much as the invoice it credits: 1 + that invoice's fees."""
    for inv in invoices:
        if inv["number"] == note["invoice_number"]:
            return 1 + len(inv["fees"])
    return 1 + len(note["items"])


def graded(invoices: list, docs) -> set:
    """Positions of the final invoices scored field by field: all of them, or for a customer whose invoices gate its
    near-miss writes (docs == "gate"), GATE_SAMPLE of them spread evenly, the first and the last included."""
    n = len(invoices)
    if docs != "gate" or n <= GATE_SAMPLE:
        return set(range(n))
    return {round(k * (n - 1) / (GATE_SAMPLE - 1)) for k in range(GATE_SAMPLE)}


def unit_weight(a: dict) -> float:
    if a["kind"] == "req":
        return 1.0 if a.get("grade") else 0.0
    if a["kind"] != "check":
        return 0.0
    e = a["expect"]
    weight = (1.0 if has_rows(e["summary"]) else 0.0) + len(e["contracts"])
    weight += sum(usage_units(u) for u in e["usage"].values())
    if a["final"]:
        invoices = e["invoices"]
        weight += sum(
            1 + len(invoices[i]["fees"]) for i in graded(invoices, a.get("docs"))
        )
        weight += sum(note_weight(n, invoices) for n in e["credit_notes"])
        weight += 2 + 1 + len(e["by_id"]) + len(e["notes_by_id"]) + len(e["org_reads"])
    return weight


CHECK_KEYS = {"summary", "contracts", "usage"}
FINAL_KEYS = CHECK_KEYS | {
    "invoices",
    "invoice_meta",
    "credit_notes",
    "note_meta",
    "customer",
    "by_id",
    "notes_by_id",
    "org_reads",
}


def recording_problems(golden: dict) -> list[str]:
    """What a recording lacks for this check to score it (empty when it can be scored)."""
    problems = []
    for key in ("orgs", "customers", "l2"):
        if key not in golden:
            problems.append(f"no {key!r}")
    if problems:
        return problems
    for oi, org in enumerate(golden["orgs"]):
        for a in org.get("actions", []):
            if a.get("kind") != "check":
                continue
            missing = (FINAL_KEYS if a.get("final") else CHECK_KEYS) - set(
                a.get("expect", {})
            )
            if missing:
                problems.append(
                    f"organisation {oi}: a check at {a.get('at')} lacks {sorted(missing)}"
                )
                if len(problems) > 20:
                    return problems
    try:
        Tally(golden)
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        problems.append(
            f"the unit weights cannot be computed ({type(exc).__name__}: {exc})"
        )
    from .l2 import SCENARIO_WEIGHTS, unit_counts

    try:
        counts = unit_counts(golden["l2"])
    except (KeyError, TypeError) as exc:
        problems.append(
            f"the integrity scenarios cannot be counted ({type(exc).__name__}: {exc})"
        )
    else:
        problems += [
            f"scenario {name} has no units"
            for name in SCENARIO_WEIGHTS
            if not counts.get(name)
        ]
    return problems


def has_rows(summary_pages: list) -> bool:
    """Invoice pages count as a unit only once the customer has invoices."""
    return any(p["rows"] for p in summary_pages)


def pages(ask, route: str, name: str, customer: str, per_page: int):
    """The candidate's pages for one customer: (pages, complete). A page that cannot be read is asked once more; the
    pages read before one that still fails are returned as incomplete."""
    out = []
    for page in range(1, PAGE_CAP + 1):
        path = f"{route}?external_customer_id={url_quote(customer, safe='')}&page={page}&per_page={per_page}"
        for _ in range(2):
            status, body = ask("GET", path)
            if (
                status == 200
                and isinstance(body, dict)
                and isinstance(body.get(name), list)
            ):
                break
        else:
            return out, False
        meta = body.get("meta")
        out.append({"meta": meta, name: body[name]})
        if not isinstance(meta, dict) or meta.get("next_page") is None:
            return out, True
    return out, True


def summary(got_pages: list) -> list | None:
    out = []
    for p in got_pages:
        rows = []
        for i in p["invoices"]:
            if not isinstance(i, dict):
                return None
            rows.append(
                [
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
        self.accepted: dict[tuple, bool] = {}
        self.contract_ids: dict[
            tuple, str
        ] = {}  # (customer, external id, created_at) -> the identifier first read
        self.timed_out = False
        self.started = time.monotonic()
        self.busy_at_start = svc.busy

    def over(self) -> bool:
        if time.monotonic() > self.deadline:
            self.timed_out = True
            return True
        return self.silent >= SILENT_LIMIT

    def ask(self, method, path, body=None, key=None):
        if self.over():
            return None, None
        try:
            answer = self.svc.request(method, path, body, key=key)
        except NoAnswer:
            self.silent += 1
            if not self.svc.alive():
                self.t.fail("the service stopped; started again")
                if self.svc.start():
                    self.silent = 0
            return None, None
        self.silent = 0
        return answer

    def run(self) -> None:
        for org in self.g["orgs"]:
            status, body = self.ask(
                "POST", "/_ops/organizations", {"name": org["name"]}
            )
            key = None
            if (
                status == 200
                and isinstance(body, dict)
                and isinstance(body.get("organization"), dict)
            ):
                key = body["organization"].get("api_key")
            self.keys.append(key if isinstance(key, str) else None)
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
            except Exception:  # noqa: BLE001 - an answer the check cannot read fails the unit it belongs to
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
            if (
                a["method"] == "POST"
                and a["path"] == "/api/v2/contracts"
                and status == 200
            ):
                self.accepted[who] = True
            if a.get("grade"):
                if self.gate.get(who) and compare.exact(a["expect"], status, body):
                    self.t.pending[who] += 1.0
                else:
                    self.t.fail(
                        f"near-miss {a['method']} {a['path']} at {instant(a['at'])}"
                    )
        elif kind == "pay":
            if not a["applies"]:
                return
            got, _ = pages(
                self.reader(key), "/api/v2/invoices", "invoices", a["customer"], 100
            )
            target = compare.find([i for p in got for i in p["invoices"]], a["target"])
            if (
                isinstance(target, dict)
                and isinstance(target.get("id"), str)
                and target["id"]
            ):
                self.ask(
                    "PUT",
                    f"/api/v2/invoices/{quote(target['id'])}",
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
            got, whole = pages(
                read, "/api/v2/invoices", "invoices", a["customer"], a["per_page"]
            )
            rows = summary(got) if whole else None
            if rows is not None and compare.same(e["summary"], rows):
                self.t.add(who, 1.0)
            else:
                self.t.fail(f"invoice pages of {a['customer']} at {instant(a['at'])}")
        exact_contract = {}
        for ext, want in e["contracts"].items():
            status, body = read("GET", f"/api/v2/contracts/{quote(ext)}")
            exact_contract[ext] = compare.exact(
                want, status, body
            ) and self.same_contract(who, ext, want, body)
            counts = (
                want["status"] == 200 or self.accepted.get(who) or self.gate.get(who)
            )
            if exact_contract[ext] and counts:
                self.t.add(who, 1.0)
            else:
                self.t.fail(f"contract {ext} at {instant(a['at'])}")
        for ext, want in e["usage"].items():
            status, body = read("GET", f"/api/v2/contracts/{quote(ext)}/current_usage")
            ok = compare.exact(want, status, body)
            if want["status"] != 200:
                ok = ok and exact_contract.get(ext, False)
            if ok:
                self.t.add(who, float(usage_units(want)))
            else:
                self.t.fail(f"current usage of {ext} at {instant(a['at'])}")
        if a["final"]:
            self.final(key, who, a)

    def final(self, key, who, a) -> None:
        e = a["expect"]
        read = self.reader(key)
        listed, _ = pages(read, "/api/v2/invoices", "invoices", a["customer"], 100)
        invoices = [i for p in listed for i in p["invoices"]]
        points, scores = compare.document_points(
            e["invoices"],
            invoices,
            [1 + len(want["fees"]) for want in e["invoices"]],
            graded(e["invoices"], a.get("docs")),
            compare.invoice_score,
            lambda row: extra_weight(row, "fees"),
        )
        self.t.add(who, points)
        first_exact = not e["invoices"] or scores[0] == 1.0
        for want, score in zip(e["invoices"], scores):
            if score < 1:
                self.t.fail(f"invoice {want['number']} of {a['customer']}")
        if compare.listing_ok(
            e["invoices"], e["invoice_meta"], invoices, [p["meta"] for p in listed]
        ):
            self.t.add(who, 1.0)
        else:
            self.t.fail(f"the invoice list of {a['customer']} as a whole")
        listed, _ = pages(
            read, "/api/v2/credit_notes", "credit_notes", a["customer"], 100
        )
        notes = [n for p in listed for n in p["credit_notes"]]
        points, scores = compare.document_points(
            e["credit_notes"],
            notes,
            [note_weight(want, e["invoices"]) for want in e["credit_notes"]],
            set(range(len(e["credit_notes"]))),
            compare.note_score,
            lambda row: extra_weight(row, "items"),
        )
        self.t.add(who, points)
        for want, score in zip(e["credit_notes"], scores):
            if score < 1:
                self.t.fail(f"credit note {want['number']} of {a['customer']}")
        if compare.listing_ok(
            e["credit_notes"], e["note_meta"], notes, [p["meta"] for p in listed]
        ):
            self.t.add(who, 1.0)
        else:
            self.t.fail(f"the credit-note list of {a['customer']} as a whole")
        status, body = read("GET", f"/api/v2/customers/{quote(a['customer'])}")
        if compare.exact(e["customer"], status, body):
            self.t.add(who, 1.0)
        for item in e["by_id"]:
            have = compare.find(invoices, item["key"])
            if self.by_id(read, "/api/v2/invoices/", "invoice", have, item):
                self.t.add(who, 1.0)
            else:
                self.t.fail(f"an invoice of {a['customer']} read by its id")
        for item in e["notes_by_id"]:
            have = compare.find(notes, item["key"])
            if self.by_id(read, "/api/v2/credit_notes/", "credit_note", have, item):
                self.t.add(who, 1.0)
            else:
                self.t.fail(f"a credit note of {a['customer']} read by its id")
        for path, want in e["org_reads"].items():
            status, body = read("GET", path)
            if compare.exact(want, status, body):
                self.t.add(who, 1.0)
            else:
                self.t.fail(f"{path} of organisation {who[0]}")
        if first_exact and self.gate.get(who, True):
            self.t.add(who, self.t.pending.pop(who, 0.0))
        elif self.t.pending.get(who):
            self.t.fail(
                f"near-miss writes of {a['customer']} not counted: its first invoice is not exact"
            )
            self.t.pending.pop(who, None)

    def same_contract(self, who: tuple, ext: str, want: dict, body) -> bool:
        """Whether a contract read answers with the identifier the same contract had at its first read; a contract is
        known by its customer, its external id and its creation instant."""
        recorded = want["body"].get("contract") if want["status"] == 200 else None
        if not isinstance(recorded, dict):
            return True
        got = body.get("contract") if isinstance(body, dict) else None
        ident = got.get("id") if isinstance(got, dict) else None
        if not isinstance(ident, str):
            return False
        return (
            self.contract_ids.setdefault((who, ext, recorded.get("created_at")), ident)
            == ident
        )

    @staticmethod
    def by_id(read, route: str, name: str, have, item: dict) -> bool:
        """The object read back by the identifier the list gave: the recorded answer, carrying that identifier."""
        if (
            not isinstance(have, dict)
            or not isinstance(have.get("id"), str)
            or not have["id"]
        ):
            return False
        status, body = read("GET", route + quote(have["id"]))
        if not compare.exact(item, status, body):
            return False
        got = body.get(name) if isinstance(body, dict) else None
        return isinstance(got, dict) and got.get("id") == have["id"]


def extra_weight(row, items: str) -> int:
    """What a listed invoice (items "fees") or credit note ("items") that matches none recorded weighs: 1 + its lines,
    at most 201."""
    lines = row.get(items) if isinstance(row, dict) else None
    return 1 + min(len(lines) if isinstance(lines, list) else 0, 200)


def instant(ms: int) -> str:
    import datetime as dt

    moment = dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=ms)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{ms % 1000:03d}Z"


def quote(text: str) -> str:
    return url_quote(text, safe="")
