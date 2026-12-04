"""Which CRM records are one customer (RECORDS.md section 2 and the data team's rulings).

`resolve` applies the four steps to a set of records: merges, then registration numbers, then web
domains, then groups of customers linked by name and postcode, each step decided on the customers
the steps before it made. A record's customer depends only on the records it is linked to by a
shared number, web domain, name and postcode, or merge, directly or through others; `Links` keeps
those links as indexes so that one record's customer can be worked out from its linked records
alone, which is what keeps a night of thousands of merges cheap.
"""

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


def signature(row: dict) -> tuple:
    """The normal forms identity decisions use: (number, web domain, (name, postcode) or None)."""
    pc = norm.postcode(row.get("postcode", ""))
    return (
        norm.reg(row.get("reg_no", "")),
        norm.domain(row.get("website", "")),
        (norm.name(row.get("name", "")), pc) if pc else None,
    )


def resolve(crm: dict, groups: list, sig: dict | None = None) -> dict:
    """crm_id -> a representative id of its customer, for the records in `crm` (a mapping of crm_id
    to row). `groups` are the record lists of the merges in force; `sig` may give each record's
    signature already computed."""
    ids = sorted(crm)
    ds = DisjointSet(ids)
    if sig is None:
        sig = {r: signature(crm[r]) for r in ids}
    reg = {r: sig[r][0] for r in ids}
    dom = {r: sig[r][1] for r in ids}

    # 1. merges in force: the records of both customers at the merge stay together
    for group in groups:
        live = [r for r in group if r in ds.parent]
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
        if sig[r][2]:
            holders.setdefault(sig[r][2], set()).add(cust_of[r])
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
        group, stack = set(), [c]
        while stack:
            x = stack.pop()
            if x in group:
                continue
            group.add(x)
            stack.extend(links[x] - group)
        done |= group
        if len(group & with_number) <= 1:
            first, *rest = sorted(group)
            for x in rest:
                ds.union(first, x)
    return {r: ds.find(r) for r in ids}


class Links:
    """Indexes from each normal form, and from each merge, to the records that carry it, kept up to
    date as records are put, deleted, merged away and restored."""

    def __init__(self, crm: dict, merges: list):
        self.crm = crm
        self.merges = merges
        self.sig = {}
        self.by = {}  # (kind, value) -> crm ids on file
        self.in_merges = {}  # crm id -> indexes of the merges in force whose group holds it
        for r, row in crm.items():
            self.add(r, row)
        for i, m in enumerate(merges):
            if not m.get("undone"):
                self.add_merge(i)

    def keys_of(self, s):
        out = []
        if s[0]:
            out.append(("reg", s[0]))
        if s[1]:
            out.append(("dom", s[1]))
        if s[2]:
            out.append(("np", s[2]))
        return out

    def add(self, r, row):
        s = signature(row)
        self.sig[r] = s
        for k in self.keys_of(s):
            self.by.setdefault(k, set()).add(r)

    def remove(self, r):
        s = self.sig.pop(r, None)
        if s is None:
            return
        for k in self.keys_of(s):
            got = self.by.get(k)
            if got is not None:
                got.discard(r)
                if not got:
                    del self.by[k]

    def add_merge(self, i):
        for r in self.merges[i]["group"]:
            self.in_merges.setdefault(r, set()).add(i)

    def drop_merge(self, i):
        for r in self.merges[i]["group"]:
            got = self.in_merges.get(r)
            if got is not None:
                got.discard(i)
                if not got:
                    del self.in_merges[r]

    def component(self, seeds):
        """Every record on file linked to the seeds, directly or through others, and the merges in
        force among them."""
        seen, stack, merges = set(), [r for r in seeds if r in self.crm], set()
        while stack:
            r = stack.pop()
            if r in seen:
                continue
            seen.add(r)
            for k in self.keys_of(self.sig[r]):
                stack.extend(x for x in self.by.get(k, ()) if x not in seen)
            for i in self.in_merges.get(r, ()):
                if i not in merges:
                    merges.add(i)
                    stack.extend(
                        x
                        for x in self.merges[i]["group"]
                        if x in self.crm and x not in seen
                    )
        return seen, sorted(merges)

    def customers_near(self, seeds):
        """{record: frozenset of the records of its customer} for every record linked to the seeds."""
        rows, merges = self.component(seeds)
        got = resolve(
            {r: self.crm[r] for r in rows},
            [self.merges[i]["group"] for i in merges],
            {r: self.sig[r] for r in rows},
        )
        members = {}
        for r, c in got.items():
            members.setdefault(c, set()).add(r)
        return {r: frozenset(members[c]) for r, c in got.items()}

    def customer_of(self, r):
        """The records of the customer that holds an on-file record."""
        if r not in self.crm:
            return frozenset()
        return self.customers_near([r])[r]

    def key(self, rows):
        return min(rows, key=lambda r: (self.crm[r]["created"], r)) if rows else None
