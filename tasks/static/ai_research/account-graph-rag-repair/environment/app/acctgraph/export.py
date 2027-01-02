"""The graph export for the graph explorer."""

from __future__ import annotations

import json
import os

from .index import Index


def export(path, out_dir):
    idx = Index.load(path)
    g = idx.build()
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "customers.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(
            json.dumps({"key": g.key(node), "records": sorted(g.nodes[node])}) + "\n"
            for node in sorted(g.nodes, key=lambda n: g.key(n))
        )
    edges = []
    for no, c in sorted(g.contracts.items()):
        crm = idx.tables["contracts"][no]["crm_id"]
        node = g.node(crm)
        if node:
            edges.append(
                {
                    "type": "holds",
                    "from": g.key(node),
                    "to": no,
                    "from_date": c["start"],
                    "to_date": c["end"],
                }
            )
        edges.append(
            {
                "type": "tier",
                "from": no,
                "to": c["tier"],
                "from_date": c["start"],
                "to_date": c["end"],
            }
        )
        for s in c["services"][:1]:
            edges.append(
                {
                    "type": "covers",
                    "from": no,
                    "to": s,
                    "from_date": c["start"],
                    "to_date": c["end"],
                }
            )
    for sid, (team, _src) in sorted(g.owner_of.items()):
        edges.append(
            {
                "type": "owns",
                "from": team,
                "to": sid,
                "from_date": g.services[sid]["since"],
                "to_date": None,
            }
        )
    for tid, t in sorted(g.tickets.items()):
        if t["node"]:
            edges.append(
                {
                    "type": "raised",
                    "from": tid,
                    "to": g.key(t["node"]),
                    "from_date": None,
                    "to_date": None,
                }
            )
    for iid, inc in sorted(g.incidents.items()):
        for node in sorted(inc["nodes"]):
            edges.append(
                {
                    "type": "affected",
                    "from": iid,
                    "to": g.key(node),
                    "from_date": None,
                    "to_date": None,
                }
            )
    with open(os.path.join(out_dir, "edges.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(e) + "\n" for e in edges)
