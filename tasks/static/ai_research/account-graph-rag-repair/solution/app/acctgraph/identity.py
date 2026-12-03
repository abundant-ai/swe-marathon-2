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

    # 1. the registration number
    first_with = {}
    for r in ids:
        if reg[r]:
            if reg[r] in first_with:
                ds.union(first_with[reg[r]], r)
            else:
                first_with[reg[r]] = r

    # 2. the web domain
    numbers_on = {}
    for r in ids:
        if reg[r] and dom[r]:
            numbers_on.setdefault(dom[r], set()).add(reg[r])
    attached = set()
    loose = {}
    for r in ids:
        if reg[r] or not dom[r]:
            continue
        numbers = numbers_on.get(dom[r], set())
        if len(numbers) == 1:
            ds.union(first_with[next(iter(numbers))], r)
            attached.add(r)
        elif not numbers:
            loose.setdefault(dom[r], []).append(r)
    for rows in loose.values():
        for r in rows[1:]:
            ds.union(rows[0], r)

    # 3. name and postcode, for records still without a numbered customer
    by_key = {}
    for r in ids:
        if key[r][1]:
            by_key.setdefault(key[r], []).append(r)

    def numbered(root):
        return any(reg[m] for m in members.get(root, ()))

    changed = True
    while changed:
        changed = False
        members = {}
        for r in ids:
            members.setdefault(ds.find(r), []).append(r)
        for r in ids:
            if reg[r] or r in attached or not key[r][1]:
                continue
            mine = ds.find(r)
            if numbered(mine):
                continue
            others = {ds.find(o) for o in by_key[key[r]]} - {mine}
            with_number = [c for c in others if numbered(c)]
            if len(with_number) == 1:
                targets = with_number
            elif not with_number:
                targets = sorted(others)
            else:
                continue
            for t in targets:
                if ds.union(mine, t):
                    changed = True
            if changed:
                break

    # 4. merges are final
    for m in merges:
        live = [r for r in [m["winner"], *m["joined"]] if r in crm]
        for r in live[1:]:
            ds.union(live[0], r)
    return {r: ds.find(r) for r in ids}
