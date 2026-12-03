"""Which CRM records are one customer (RECORDS.md 2.2 and 2.4)."""

from __future__ import annotations

from . import norm


class DisjointSet:
    def __init__(self, items):
        self.parent = {i: i for i in items}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if rb < ra:
            ra, rb = rb, ra
        self.parent[rb] = ra
        return True

    def groups(self):
        out = {}
        for x in self.parent:
            out.setdefault(self.find(x), []).append(x)
        return out


def resolve(crm: dict, merges: list) -> dict:
    """crm_id -> a representative id of its customer."""
    ids = sorted(crm)
    ds = DisjointSet(ids)
    reg = {r: norm.reg(crm[r].get("reg_no", "")) for r in ids}
    dom = {r: norm.domain(crm[r].get("website", "")) for r in ids}
    key = {
        r: (
            norm.name(crm[r].get("name", "")),
            norm.postcode(crm[r].get("postcode", "")),
        )
        for r in ids
    }

    # 1. merges are final: the records of both customers at the merge stay together
    for m in merges:
        live = [r for r in [m["winner"], *m["joined"]] if r in crm]
        for r in live[1:]:
            ds.union(live[0], r)

    # 2. the registration number
    first_with = {}
    for r in ids:
        if reg[r]:
            if reg[r] in first_with:
                ds.union(first_with[reg[r]], r)
            else:
                first_with[reg[r]] = r

    # 3. the web domain, decided on the customers of steps 1 and 2
    after2 = ds.groups()
    numbered = {c for c, rows in after2.items() if any(reg[r] for r in rows)}
    users = {}
    for c in numbered:
        for r in after2[c]:
            if dom[r]:
                users.setdefault(dom[r], set()).add(c)
    unattached = []
    for c, rows in after2.items():
        if c in numbered:
            continue
        points = set()
        for r in rows:
            owners = users.get(dom[r], set())
            if len(owners) == 1:
                points |= owners
        if len(points) == 1:
            ds.union(c, points.pop())
        else:
            unattached.append(c)
    sharing = {}
    for c in unattached:
        for r in after2[c]:
            if dom[r] and dom[r] not in users:
                sharing.setdefault(dom[r], []).append(c)
    for cs in sharing.values():
        for c in cs[1:]:
            ds.union(cs[0], c)

    # 4. name and postcode, by groups of linked customers, decided on the customers of step 3
    after3 = ds.groups()
    cust_of = {r: c for c, rows in after3.items() for r in rows}
    with_number = {c for c, rows in after3.items() if any(reg[r] for r in rows)}
    holders = {}
    for r in ids:
        if key[r][1]:
            holders.setdefault(key[r], set()).add(cust_of[r])
    links = {c: set() for c in after3}
    for cs in holders.values():
        for c in cs:
            if c in with_number:
                continue
            for other in cs - {c}:
                links[c].add(other)
                links[other].add(c)
    done = set()
    for c in sorted(after3):
        if c in done or not links[c]:
            continue
        group, todo = set(), [c]
        while todo:
            x = todo.pop()
            if x in group:
                continue
            group.add(x)
            todo.extend(links[x] - group)
        done |= group
        if len(group & with_number) <= 1:
            first, *rest = sorted(group)
            for x in rest:
                ds.union(first, x)
    return {r: ds.find(r) for r in ids}
