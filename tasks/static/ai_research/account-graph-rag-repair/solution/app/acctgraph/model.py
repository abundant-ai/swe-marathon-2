"""The account graph, derived from the records on file: customers, names, contracts and their terms,
ownership, the rota, tickets and incidents."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

from . import identity, names, norm
from .store import Store, bot_lines

TICKET_SOURCES = ("tickets/deskline.jsonl", "tickets/tracewell.jsonl")
TIER_RANK = {"Gold": 0, "Silver": 1, "Bronze": 2}


def day_of(stamp: str) -> str:
    return stamp[:10]


def prev_day(day: str) -> str:
    return (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()


def headers(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if not line.strip():
            break
        k, sep, v = line.partition(":")
        if sep:
            out[k.strip().lower()] = v.strip()
    return out


class Model:
    def __init__(self, store: Store):
        self.store = store
        t = store.tables
        self.crm = t["crm/accounts.csv"]
        self.cluster = identity.resolve(self.crm, store.groups())
        self.members = {}
        for r, c in self.cluster.items():
            self.members.setdefault(c, []).append(r)
        self.key = {
            c: min(rows, key=lambda r: (self.crm[r]["created"], r))
            for c, rows in self.members.items()
        }
        self._names()
        self._contracts()
        self._services()
        self._tickets()
        self._incidents()

    # --- customers and names ------------------------------------------------------------------

    def customer(self, crm_id):
        f = self.store.final(crm_id) if crm_id else None
        return self.cluster[f] if f is not None else None

    def _names(self):
        self.base_names = {}
        for n, hits in names.sources(self.store).items():
            for since, f, ev in hits:
                self.base_names.setdefault(n, []).append((since, self.cluster[f], ev))
        events = []
        for tid, text in self.store.tables["chat"].items():
            bound = self.store.bound.get(tid, {})
            for stamp, i, kind, code, _target in bot_lines(text):
                events.append(
                    (
                        stamp,
                        tid,
                        i,
                        norm.name(code),
                        bound.get(str(i)) if kind == "assign" else None,
                    )
                )
        events.sort(key=lambda e: e[:3])
        self.codes = {}
        for stamp, tid, _i, code, bound in events:
            self.codes.setdefault(code, []).append((day_of(stamp), bound, tid))

    def plain_hits(self, name, day):
        hits = {}
        for since, cust, ev in self.base_names.get(norm.name(name), ()):
            if since is None or since <= day:
                hits.setdefault(cust, set()).add(ev)
        return hits

    def code_at(self, name, day):
        """(customer, thread) a codename names at the end of a day: the customer now holding the
        record its last line up to that day was bound to when it arrived."""
        cur = None
        for d, bound, tid in self.codes.get(norm.name(name), []):
            if d <= day:
                cur = (bound, tid)
        if cur is None or cur[0] is None:
            return None
        cust = self.customer(cur[0])
        return (cust, cur[1]) if cust is not None else None

    def name_hits(self, name, day):
        hits = self.plain_hits(name, day)
        cur = self.code_at(name, day)
        if cur is not None:
            hits.setdefault(cur[0], set()).add(cur[1])
        return hits

    def resolve_name(self, name, day):
        hits = self.name_hits(name, day)
        if len(hits) != 1:
            return None, None
        return next(iter(hits.items()))

    # --- contracts ------------------------------------------------------------------------------

    def _contracts(self):
        self.amendments = {}
        for a in self.store.tables["contracts/amendments.csv"].values():
            self.amendments.setdefault(a["contract_no"], []).append(a)
        for lst in self.amendments.values():
            lst.sort(key=lambda a: (a["effective"], a["amendment_no"]))
        self.contracts = self.store.tables["contracts/contracts.csv"]
        self.by_customer = {}
        for no, c in self.contracts.items():
            cust = self.customer(c["crm_id"])
            if cust is not None:
                self.by_customer.setdefault(cust, []).append(no)

    def terms(self, no, day=None):
        c = self.contracts[no]
        t = {
            "start": c["start"],
            "end": c["end"],
            "tier": c["sla_tier"],
            "fee": norm.money(c["monthly_fee"]),
            "services": set(c["services"].split()),
            "tier_src": None,
        }
        for a in self.amendments.get(no, []):
            if day is not None and a["effective"] > day:
                break
            ch, v = a["change"], a["value"]
            if ch == "tier":
                t["tier"], t["tier_src"] = v, a["amendment_no"]
            elif ch == "end":
                t["end"] = v
            elif ch == "fee":
                t["fee"] = norm.money(v)
            elif ch == "add_service":
                t["services"].add(v)
            elif ch == "remove_service":
                t["services"].discard(v)
        return t

    def active(self, no, day):
        t = self.terms(no, day)
        return t["start"] <= day <= t["end"], t

    def contracts_of(self, cust, day):
        return sorted(
            n for n in self.by_customer.get(cust, []) if self.active(n, day)[0]
        )

    def fees_of(self, cust, day):
        nos = self.contracts_of(cust, day)
        return sum((self.terms(n, day)["fee"] for n in nos), Decimal(0)), nos

    # --- teams, services, rota -----------------------------------------------------------------

    def _services(self):
        t = self.store.tables
        self.catalog = t["services/catalog.json"]
        self.service_by_name = {v["name"]: k for k, v in self.catalog.items()}
        memos = {}
        for mid, text in t["org/memos"].items():
            h = headers(text)
            body = text.split("\n\n", 1)[1] if "\n\n" in text else ""
            memos[mid] = (h, body)
        # team names through time: today's names, walked back through the renames
        renames = []
        for mid, (h, body) in memos.items():
            m = re.search(r"the (.+?) team is called (.+?)\.", body) or re.search(
                r"The (.+?) team becomes (.+?) on ", body
            )
            if m:
                renames.append(
                    (
                        h.get("effective", ""),
                        mid,
                        m.group(1).strip(),
                        m.group(2).strip(),
                    )
                )
        renames.sort()
        history = {tid: [] for tid in t["org/teams.csv"]}
        current = {row["name"]: tid for tid, row in t["org/teams.csv"].items()}
        names_now = {tid: row["name"] for tid, row in t["org/teams.csv"].items()}
        for eff, _mid, old, new in reversed(renames):
            tid = current.get(new)
            if tid is None:
                continue
            history[tid].append((eff, new))
            del current[new]
            current[old] = tid
            names_now[tid] = old
        self.team_names = {}
        for tid in t["org/teams.csv"]:
            periods = [("0000-00-00", names_now[tid])] + sorted(history[tid])
            self.team_names[tid] = periods
        self.changes = {}
        for mid, (h, body) in memos.items():
            sid = re.search(r"\((SVC-\d+)\)", body)
            if not sid:
                continue
            sid = sid.group(1)
            m = (
                re.search(r"the (.+?) team owns ", body)
                or re.search(r" to the (.+?) team on ", body)
                or re.search(r"passes to the (.+?) team", body)
            )
            if not m:
                continue
            team = self.team_called(m.group(1).strip(), h.get("date", ""))
            if team is not None:
                self.changes.setdefault(sid, []).append((h["effective"], mid, team))
        for sid, cat in self.catalog.items():
            self.changes.setdefault(sid, []).append(
                (cat["since"], "", cat["owner_team"])
            )
        for lst in self.changes.values():
            lst.sort()
        self.rota = {}
        for rid, r in t["org/rota.csv"].items():
            self.rota.setdefault(r["team_id"], []).append(
                (r["start"], rid, r["end"], r["employee_id"])
            )

    def team_called(self, name, day):
        for tid, periods in self.team_names.items():
            current = None
            for frm, n in periods:
                if frm <= day:
                    current = n
            if current == name:
                return tid
        return None

    def owner(self, sid, day):
        lst = self.changes.get(sid)
        if not lst or day < self.catalog[sid]["since"]:
            return None, None
        best = None
        for eff, mid, team in lst:
            if eff <= day:
                best = (team, mid or sid)
        return best if best else (None, None)

    def ownership_periods(self, sid):
        by_day = {}
        for eff, _mid, team in self.changes.get(sid, []):
            by_day[eff] = team
        days = sorted(by_day)
        out = []
        for i, d in enumerate(days):
            to = prev_day(days[i + 1]) if i + 1 < len(days) else None
            if out and out[-1][0] == by_day[d]:
                out[-1] = (by_day[d], out[-1][1], to)
            else:
                out.append((by_day[d], d, to))
        return out

    def on_call(self, sid, at):
        team, src = self.owner(sid, day_of(at))
        if team is None:
            return None, None, None
        best = None
        for start, rid, end, emp in self.rota.get(team, []):
            if start <= at < end and (best is None or (start, rid) > best[:2]):
                best = (start, rid, emp)
        if best is None:
            return None, None, None
        return best[2], src, best[1]

    # --- composed answers ------------------------------------------------------------------------

    def covering(self, cust, day, sid):
        """The customer's contract covering a service on a day: the best tier, then the smallest
        number, among its contracts active that day whose services that day include it."""
        best = None
        for no in self.contracts_of(cust, day):
            t = self.terms(no, day)
            if sid in t["services"]:
                cand = (TIER_RANK.get(t["tier"], 9), no, t["tier"])
                if best is None or cand < best:
                    best = cand
        return (best[1], best[2]) if best else (None, None)

    def escalation(self, tid):
        cust, _ev = self.ticket_owner.get(tid, (None, None))
        if cust is None:
            return None
        tk = self.tickets[tid]
        sid, at = tk["service"], tk["opened"]
        no, tier = self.covering(cust, day_of(at), sid)
        team, _src = (
            self.owner(sid, day_of(at)) if sid in self.catalog else (None, None)
        )
        emp = self.on_call(sid, at)[0] if sid in self.catalog else None
        return {
            "customer": self.key[cust],
            "contract": no,
            "tier": tier,
            "team": team,
            "on_call": emp,
        }

    def services_of(self, cust, day):
        out = {}
        for no in self.contracts_of(cust, day):
            for sid in self.terms(no, day)["services"]:
                out[sid] = self.owner(sid, day)[0] if sid in self.catalog else None
        return dict(sorted(out.items()))

    def gold_hit(self, iid):
        inc = self.incidents[iid]
        day = inc["started"][:10]
        out = set()
        for cust in inc["customers"]:
            for no in self.contracts_of(cust, day):
                t = self.terms(no, day)
                if t["tier"] == "Gold" and t["services"] & set(inc["services"]):
                    out.add(self.key[cust])
                    break
        return sorted(out)

    # --- tickets and incidents -------------------------------------------------------------------

    def _tickets(self):
        t = self.store.tables
        self.tickets = {}
        for tid, r in t["tickets/deskline.jsonl"].items():
            self.tickets[tid] = {
                "opened": norm.deskline_time(r["opened"]),
                "priority": r["priority"].upper(),
                "typed": r.get("customer") or "",
                "requester": r.get("requester") or "",
                "service": r.get("service"),
            }
        for tid, r in t["tickets/tracewell.jsonl"].items():
            self.tickets[tid] = {
                "opened": norm.iso_time(r["created_at"]),
                "priority": "P" + r["severity"].strip().lower().replace("sev", ""),
                "typed": r.get("org") or "",
                "requester": (r.get("reporter") or {}).get("email") or "",
                "service": self.service_by_name.get(r.get("component")),
            }
        self.contacts_by_email = {}
        for cid, c in t["crm/contacts.csv"].items():
            self.contacts_by_email.setdefault(c["email"].casefold(), []).append(cid)
        self.domains = {}
        for r, row in self.crm.items():
            d = norm.domain(row["website"])
            if d:
                self.domains.setdefault(d, {}).setdefault(self.cluster[r], set()).add(r)
        self.ticket_owner = {tid: self.decide_ticket(tid) for tid in self.tickets}

    def decide_ticket(self, tid):
        tk = self.tickets[tid]
        email = tk["requester"].casefold()
        for cid in sorted(self.contacts_by_email.get(email, [])):
            cust = self.customer(self.store.tables["crm/contacts.csv"][cid]["crm_id"])
            if cust is not None:
                return cust, cid
        hits = self.domains.get(email.rsplit("@", 1)[-1], {})
        if len(hits) == 1:
            cust, rows = next(iter(hits.items()))
            return cust, min(rows)
        cust, ev = self.resolve_name(tk["typed"], day_of(tk["opened"]))
        if cust is not None:
            return cust, min(ev)
        return None, None

    def _incidents(self):
        self.incidents = {}
        for iid, text in self.store.tables["incidents"].items():
            h = headers(text)
            started = h.get("started", "")
            stamp = f"{started[:10]}T{started[11:16]}:00Z" if started else ""
            names = h.get("customers affected", "")
            names = (
                []
                if names.strip().lower() == "none known"
                else [n.strip() for n in names.split(";") if n.strip()]
            )
            custs = set()
            for n in names:
                cust, _ = self.resolve_name(n, stamp[:10])
                if cust is not None:
                    custs.add(cust)
            self.incidents[iid] = {
                "started": stamp,
                "severity": h.get("severity", "").upper(),
                "services": [
                    x.strip() for x in h.get("services", "").split(",") if x.strip()
                ],
                "customers": custs,
            }
