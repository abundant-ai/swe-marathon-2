"""Names that name a customer on a day (RECORDS.md 2.5), without codenames: the names of CRM records
on file, former names, trading names from their `since` day, and the names merged-away records had
when they were merged. Used to bind codename lines when they arrive and, with the codenames added,
to answer requests."""

from __future__ import annotations

from . import identity, norm

CRM = "crm/accounts.csv"


def sources(store, wanted=None):
    """normalised name -> [(since or None, the on-file record it points at, evidence id)], for the
    names in `wanted` (all names when None)."""
    out = {}

    def add(name, since, crm_id, ev):
        n = norm.name(name)
        if wanted is not None and n not in wanted:
            return
        f = store.final(crm_id) if crm_id else None
        if f is not None:
            out.setdefault(n, []).append((since, f, ev))

    t = store.tables
    for r, row in t[CRM].items():
        add(row["name"], None, r, r)
    for rid, row in t["crm/name_history.csv"].items():
        add(row["former_name"], None, row["crm_id"], rid)
    for rid, row in t["crm/trading_names.csv"].items():
        add(row["trading_name"], row["since"], row["crm_id"], rid)
    for m in store.merges:
        if not m.get("undone"):
            f = store.final(m["winner"])
            if f is not None:
                add(m["loser_row"]["name"], None, f, f)
    return out


def oldest(crm, rows):
    return min(rows, key=lambda r: (crm[r]["created"], r))


class NameIndex:
    """`customer_of` maps an on-file record to a hashable id of its customer and `key_of` that id
    to the customer's key."""

    def __init__(self, by_name, customer_of, key_of):
        self.by_name = by_name
        self.customer_of = customer_of
        self.key_of = key_of

    @classmethod
    def full(cls, store):
        cluster = identity.resolve(store.crm, store.groups())
        members = {}
        for r, c in cluster.items():
            members.setdefault(c, []).append(r)
        crm = store.crm
        return cls(sources(store), cluster.get, lambda c: oldest(crm, members[c]))

    @classmethod
    def near(cls, store, targets):
        wanted = {norm.name(t) for t in targets}
        by_name = sources(store, wanted)
        seeds = sorted({f for hits in by_name.values() for _s, f, _e in hits})
        near = store.links.customers_near(seeds) if seeds else {}
        crm = store.crm
        return cls(by_name, near.get, lambda rows: oldest(crm, rows))

    def hits(self, name, day):
        """{customer: evidence ids} for a name on a day."""
        out = {}
        for since, f, ev in self.by_name.get(norm.name(name), ()):
            if since is None or since <= day:
                out.setdefault(self.customer_of(f), set()).add(ev)
        return out

    def bind(self, target, day):
        """The key of the one customer `target` names on `day`, or None."""
        got = self.hits(target, day)
        return self.key_of(next(iter(got))) if len(got) == 1 else None
