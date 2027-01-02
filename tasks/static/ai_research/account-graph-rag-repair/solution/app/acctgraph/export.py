"""The graph export for the graph explorer (REQUESTS.md, "The graph export")."""

from __future__ import annotations

import json
import os

from .model import Model, prev_day


def contract_edges(m: Model, no: str):
    final = m.terms(no)
    start, end = final["start"], final["end"]
    if end < start:
        return []
    cuts = sorted(
        {
            a["effective"]
            for a in m.amendments.get(no, [])
            if start < a["effective"] <= end
        }
    )
    bounds = [start] + cuts
    tiers, spans = [], {}
    for i, b in enumerate(bounds):
        to = prev_day(bounds[i + 1]) if i + 1 < len(bounds) else end
        t = m.terms(no, b)
        if tiers and tiers[-1][0] == t["tier"]:
            tiers[-1] = (t["tier"], tiers[-1][1], to)
        else:
            tiers.append((t["tier"], b, to))
        for s in t["services"]:
            spans.setdefault(s, []).append((b, to))
    out = [("tier", no, tier, frm, to) for tier, frm, to in tiers]
    for s, lst in spans.items():
        cur = None
        for frm, to in sorted(lst):
            if cur and cur[1] == prev_day(frm):
                cur = (cur[0], to)
            else:
                if cur:
                    out.append(("covers", no, s, cur[0], cur[1]))
                cur = (frm, to)
        out.append(("covers", no, s, cur[0], cur[1]))
    return out


def write(m: Model, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    customers = sorted(
        ({"key": m.key[c], "records": sorted(rows)} for c, rows in m.members.items()),
        key=lambda c: c["key"],
    )
    edges = set()
    for no, c in m.contracts.items():
        cust = m.customer(c["crm_id"])
        final = m.terms(no)
        if cust is not None:
            edges.add(("holds", m.key[cust], no, final["start"], final["end"]))
        edges.update(contract_edges(m, no))
    for sid in m.catalog:
        for team, frm, to in m.ownership_periods(sid):
            edges.add(("owns", team, sid, frm, to))
    for tid, (cust, _ev) in m.ticket_owner.items():
        if cust is not None:
            edges.add(("raised", tid, m.key[cust], None, None))
    for iid, inc in m.incidents.items():
        for cust in inc["customers"]:
            edges.add(("affected", iid, m.key[cust], None, None))
    with open(os.path.join(out_dir, "customers.jsonl"), "w", encoding="utf-8") as f:
        for c in customers:
            f.write(json.dumps(c) + "\n")
    with open(os.path.join(out_dir, "edges.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(
            json.dumps(
                {
                    "type": e[0],
                    "from": e[1],
                    "to": e[2],
                    "from_date": e[3],
                    "to_date": e[4],
                }
            )
            + "\n"
            for e in sorted(
                edges, key=lambda e: tuple("" if x is None else x for x in e)
            )
        )
