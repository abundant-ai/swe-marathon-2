"""Scripted partial repairs of the shipped service, each building on the one before, scored on the
grading draw: the rewards a part-way repair earns.

Usage: python3 -I checks/partial.py DRAW_DIR ANCHORS WORK_DIR [--python PYTHON]

(a) one build per night, with deletions applied;
(b) (a), and the answer cache dropped after an update;
(c) (b), with names matched exactly (abstaining on an unknown or shared name) and the request's
    day honoured for contract tiers;
(d) (c), with customers made of merges and registration numbers (identity steps 1 and 2 only);
(e) (d), with both ticket tools read and tickets placed by contact, web site, then typed name.
Prints each reward and fails unless (c) reaches C_MIN and the rewards do not fall from (a) to (e).
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import shutil
import subprocess
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C_MIN = 0.08

UPDATE = "acctgraph/update.py"
ASK = "acctgraph/ask.py"
GRAPH = "acctgraph/graph.py"
SOURCES = "acctgraph/sources.py"

A = [
    (
        UPDATE,
        """        elif change["op"] == "delete":
            deleted.append(change["id"])
            # keep the graph consistent with every deletion as it happens
            idx.learn_names()
            idx.build()
""",
        """        elif change["op"] == "delete":
            deleted.append(change["id"])
            where = TABLE_OF.get(change["source"])
            if where is not None:
                idx.tables[where[0]].pop(change["id"], None)
""",
    ),
]
B = [(ASK, "        if ck in self.cache:\n", "        if False:\n")]
C = [
    (
        GRAPH,
        '''    def lookup(self, name):
        """The customer node a name refers to: the closest known alias."""
        best = matching.closest(name, self.aliases)
        return self.node_of_row.get(self.aliases[best]) if best else None
''',
        '''    def lookup(self, name):
        """The customer node a name refers to, when exactly one does."""
        if not hasattr(self, "_by_alias"):
            self._by_alias = {}
            for alias, crm in self.aliases.items():
                node = self.node_of_row.get(crm)
                if node:
                    self._by_alias.setdefault(customer_name(alias), set()).add(node)
            for crm, row in self.t["accounts"].items():
                self._by_alias.setdefault(customer_name(row["name"]), set()).add(self.node_of_row[crm])
        hits = self._by_alias.get(customer_name(name), set())
        return next(iter(hits)) if len(hits) == 1 else None
''',
    ),
    (
        ASK,
        """    def k_customer(self, a):
        node = self.g.lookup(a["name"])
        return self.g.key(node), self.g.nodes[node][:1]
""",
        """    def k_customer(self, a):
        node = self.g.lookup(a["name"])
        if node is None:
            raise KeyError(a["name"])
        return self.g.key(node), self.g.nodes[node][:1]
""",
    ),
    (
        ASK,
        """    def k_tier(self, a):
        return self.g.contracts[a["contract"]]["tier"], [a["contract"]]
""",
        """    def k_tier(self, a):
        c = self.g.contracts[a["contract"]]
        tier = self.idx.tables["contracts"][a["contract"]]["sla_tier"]
        for am in sorted(self.idx.tables["amendments"].values(), key=lambda x: (x["effective"], x["amendment_no"])):
            if am["contract_no"] == a["contract"] and am["change"] == "tier" and am["effective"] <= a["on"]:
                tier = am["value"]
        if not c["start"] <= a["on"] <= c["end"]:
            raise KeyError(a["contract"])
        return tier, [a["contract"]]
""",
    ),
    (
        GRAPH,
        """    def contracts_of(self, node, day):
        out = []
        for r in self.nodes.get(node, []):
            no = self.contract_of_row.get(r)
            if no and self.contracts[no]["start"] <= day <= self.contracts[no]["end"]:
                out.append(no)
        return sorted(out)
""",
        """    def terms_on(self, no, day):
        if not hasattr(self, "_ams"):
            self._ams = {}
            for am in sorted(self.t["amendments"].values(), key=lambda x: (x["effective"], x["amendment_no"])):
                self._ams.setdefault(am["contract_no"], []).append(am)
        c = self.t["contracts"][no]
        out = {"end": c["end"], "fee": fee(c["monthly_fee"])}
        for am in self._ams.get(no, []):
            if am["effective"] > day:
                break
            if am["change"] == "end":
                out["end"] = am["value"]
            elif am["change"] == "fee":
                out["fee"] = fee(am["value"])
        return out

    def contracts_of(self, node, day):
        out = []
        for r in self.nodes.get(node, []):
            no = self.contract_of_row.get(r)
            if no and self.contracts[no]["start"] <= day <= self.terms_on(no, day)["end"]:
                out.append(no)
        return sorted(out)

    def owner_on(self, sid, day):
        if sid not in self.services or day < self.services[sid]["since"]:
            return None, None
        best = (self.services[sid]["owner_team"], sid)
        for eff, mid, s, tid in self._moves:
            if s == sid and eff <= day:
                best = (tid, mid)
        return best
""",
    ),
    (
        GRAPH,
        "        for _eff, mid, sid, tid in sorted(moves):\n",
        "        self._moves = sorted(moves)\n        for _eff, mid, sid, tid in sorted(moves):\n",
    ),
    (
        ASK,
        """    def k_monthly_fees(self, a):
        nos = self.g.contracts_of(self.node_of(a["crm_id"]), a["on"])
        total = sum(self.g.contracts[n]["fee"] for n in nos)
        return f"{total:.2f}", nos[:5]

    def k_owner(self, a):
        team, src = self.g.owner_of[a["service"]]
        return team, [src]

    def k_on_call(self, a):
        emp, src, rid = self.g.on_call(a["service"], a["at"])
        return emp, [x for x in (src, rid) if x]
""",
        """    def k_monthly_fees(self, a):
        nos = self.g.contracts_of(self.node_of(a["crm_id"]), a["on"])
        total = sum(self.g.terms_on(n, a["on"])["fee"] for n in nos)
        return f"{total:.2f}", nos[:5]

    def k_owner(self, a):
        team, src = self.g.owner_on(a["service"], a["on"])
        if team is None:
            raise KeyError(a["service"])
        return team, [src]

    def k_on_call(self, a):
        team, src = self.g.owner_on(a["service"], a["at"][:10])
        rows = [(s, rid, emp) for s, e, rid, emp in self.g.rota.get(team, []) if s <= a["at"] < e]
        if team is None or not rows:
            raise KeyError(a["service"])
        return max(rows)[2], [src, max(rows)[1]]
""",
    ),
]
D = [
    (
        GRAPH,
        """    def _customers(self):
        self.nodes = {}
        for crm in sorted(self.t["accounts"]):
            row = self.t["accounts"][crm]
            self.nodes.setdefault(customer_name(row["name"]), []).append(crm)
""",
        """    def _customers(self):
        parent = {r: r for r in self.t["accounts"]}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for group in self.t.get("merge_groups", []):
            live = [r for r in group if r in parent]
            for r in live[1:]:
                parent[find(r)] = find(live[0])
        first = {}
        for crm in sorted(self.t["accounts"]):
            reg = re.sub(r"[\\s.\\-/]", "", self.t["accounts"][crm]["reg_no"]).upper()
            if reg.isdigit() and len(reg) < 8:
                reg = reg.zfill(8)
            if reg:
                if reg in first:
                    parent[find(crm)] = find(first[reg])
                else:
                    first[reg] = crm
        self.nodes = {}
        for crm in sorted(self.t["accounts"]):
            self.nodes.setdefault(find(crm), []).append(crm)
        self.keys.clear()
""",
    ),
    (
        UPDATE,
        """def apply_merge(idx, change):
    accounts = idx.tables["accounts"]
    if change["winner"] in accounts and change["loser"] in accounts:
        accounts[change["loser"]]["name"] = accounts[change["winner"]]["name"]
""",
        """def apply_merge(idx, change):
    accounts = idx.tables["accounts"]
    if change["winner"] in accounts and change["loser"] in accounts:
        import re

        def reg_of(text):
            t = re.sub(r"[\\s.\\-/]", "", text or "").upper()
            return t.zfill(8) if t.isdigit() and len(t) < 8 else t

        if not hasattr(idx, "regs"):
            idx.regs = {}
            for crm, row in accounts.items():
                if reg_of(row["reg_no"]):
                    idx.regs.setdefault(reg_of(row["reg_no"]), set()).add(crm)
        rows = {change["winner"], change["loser"]}
        for r in (change["winner"], change["loser"]):
            rows |= idx.regs.get(reg_of(accounts[r]["reg_no"]), set()) if reg_of(accounts[r]["reg_no"]) else set()
        rows = {x for x in rows if x in accounts}
        idx.tables.setdefault("merge_groups", []).append(
            [change["winner"]] + sorted(rows - {change["winner"], change["loser"]}))
        del accounts[change["loser"]]
""",
    ),
]
E = [
    (
        SOURCES,
        """    tables["tickets"] = {}
    path = os.path.join(root, TICKETS)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    tables["tickets"][rec["ticketId"]] = rec
""",
        """    tables["tickets"] = {}
    path = os.path.join(root, TICKETS)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    tables["tickets"][rec["ticketId"]] = rec
    path = os.path.join(root, "tickets/tracewell.jsonl")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    t = rec["created_at"]
                    tables["tickets"][rec["id"]] = {
                        "ticketId": rec["id"], "opened": f"{t[8:10]}/{t[5:7]}/{t[0:4]} {t[11:16]}",
                        "priority": "P" + rec["severity"][-1], "customer": rec["org"],
                        "requester": rec["reporter"]["email"], "service": rec["component"], "status": rec["state"],
                    }
""",
    ),
    (
        GRAPH,
        """            node = self.node(by_email.get(r["requester"].lower())) or self.lookup(
                r["customer"]
            )""",
        """            node = self.node(by_email.get(r["requester"].lower()))
            if node is None:
                dom = r["requester"].lower().rsplit("@", 1)[-1]
                owners = {self.node(crm) for crm, row in self.t["accounts"].items()
                          if dom and dom in (row.get("website") or "").lower()}
                node = next(iter(owners)) if len(owners) == 1 else self.lookup(r["customer"])""",
    ),
]
STEPS = {"a": A, "b": A + B, "c": A + B + C, "d": A + B + C + D, "e": A + B + C + D + E}


def build(work, name, patch):
    d = os.path.join(work, "partial-" + name)
    if os.path.exists(d):
        shutil.rmtree(d)
    shutil.copytree(os.path.join(TASK, "environment", "app"), d)
    for rel, old, new in patch:
        p = os.path.join(d, rel)
        with open(p) as f:
            s = f.read()
        assert s.count(old) == 1, (name, rel, old[:60])
        with open(p, "w") as f:
            f.write(s.replace(old, new))
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("draw")
    ap.add_argument("anchors")
    ap.add_argument("work")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument(
        "--only",
        help="steps to run, e.g. cde; the others are read from WORK_DIR/results.json",
    )
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    out = {}
    if a.only:
        with open(os.path.join(a.work, "results.json")) as f:
            out = {k: v for k, v in json.load(f)["partial"].items() if k not in a.only}
    for name, patch in STEPS.items():
        if a.only and name not in a.only:
            continue
        app = build(a.work, name, patch)
        got = json.loads(
            subprocess.run(
                [
                    a.python,
                    "-I",
                    os.path.join(TASK, "checks", "session.py"),
                    app,
                    a.draw,
                    app + "-work",
                    "--python",
                    a.python,
                    "--anchors",
                    a.anchors,
                ],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        )
        out[name] = {
            "reward": round(got["reward"], 4),
            "walled": sorted(k for k, v in got["timing"].items() if v["walled"]),
            "raw": {
                m: round(got["raw"][m], 3)
                for m in ("priced_1", "priced_6", "G_er", "G_er_contested", "S")
            },
        }
        print(name, json.dumps(out[name]), flush=True)
    rewards = [out[k]["reward"] for k in "abcde"]
    gates = {
        f"(c) >= {C_MIN:.2f}": out["c"]["reward"] >= C_MIN,
        "(a) to (e) never falls": all(x <= y for x, y in itertools.pairwise(rewards)),
    }
    print(json.dumps({"partial": out, "gates": gates}, indent=1))
    with open(os.path.join(a.work, "results.json"), "w") as f:
        json.dump({"partial": out, "gates": gates}, f, indent=1)
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
