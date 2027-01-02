"""Schema and fixture generator.

A GSchema keeps the generator's own view of every column (kind, range, enumeration, nullability, collation), which
the reference templates use. The DDL text is what a witness program sees.
"""

import datetime
import json

import domains
import rules

DEC = "DECIMAL(10,2)"


class Col:
    def __init__(self, name, kind, params):
        self.name, self.kind, self.params = name, kind, params
        self.nullable = True
        self.nocase = False
        self.unique = False
        self.check = None  # SQL text of the column CHECK, or None
        self.lo = self.hi = None  # effective bounds (numbers, or ISO dates)
        self.values = None  # enumeration
        self.parent = None  # fk target table

    @property
    def sqltype(self):
        return {
            "pk": "INTEGER",
            "fk": "INTEGER",
            "int": "INTEGER",
            "money": DEC,
            "enum": "VARCHAR",
            "text": "VARCHAR",
            "code": "VARCHAR",
            "date": "DATE",
            "ts": "TIMESTAMP",
            "flag": "BOOLEAN",
        }[self.kind]

    @property
    def numeric(self):
        return self.kind in ("int", "money")


class Table:
    def __init__(self, name):
        self.name = name
        self.cols = []
        self.checks = []  # ("le", a, b)

    def col(self, name):
        for c in self.cols:
            if c.name == name:
                return c
        return None


class GSchema:
    def __init__(self, sid, domain):
        self.sid, self.domain = sid, domain
        self.tables = []
        self.assertions = []  # (name, sql, spec)

    def table(self, name):
        for t in self.tables:
            if t.name == name:
                return t
        return None

    def fk_edges(self):
        """(child table, fk column, parent table)."""
        out = []
        for t in self.tables:
            for c in t.cols:
                if c.kind == "fk":
                    out.append((t, c, self.table(c.parent)))
        return out

    def ddl(self):
        parts = ["-- %s" % self.sid]
        for t in self.tables:
            lines = []
            for c in t.cols:
                s = "    %s %s" % (c.name, c.sqltype)
                if c.kind == "pk":
                    s += " PRIMARY KEY"
                else:
                    if c.nocase:
                        s += " COLLATE NOCASE"
                    if not c.nullable:
                        s += " NOT NULL"
                    if c.unique:
                        s += " UNIQUE"
                    if c.check:
                        s += " CHECK (%s)" % c.check
                    if c.kind == "fk":
                        s += " REFERENCES %s (id)" % c.parent
                lines.append(s)
            for kind, a, b in t.checks:
                lines.append("    CHECK (%s <= %s)" % (a, b))
            parts.append("CREATE TABLE %s (\n%s\n);" % (t.name, ",\n".join(lines)))
        for name, sql, _ in self.assertions:
            parts.append("--@assert %s: %s" % (name, sql))
        return "\n".join(parts) + "\n"

    def meta(self):
        return {
            "sid": self.sid,
            "domain": self.domain,
            "tables": [
                {
                    "name": t.name,
                    "checks": t.checks,
                    "cols": [
                        {
                            "name": c.name,
                            "kind": c.kind,
                            "nullable": c.nullable,
                            "nocase": c.nocase,
                            "unique": c.unique,
                            "lo": c.lo,
                            "hi": c.hi,
                            "values": c.values,
                            "parent": c.parent,
                            "check": c.check,
                        }
                        for c in t.cols
                    ],
                }
                for t in self.tables
            ],
            "assertions": [[n, s, list(spec)] for n, s, spec in self.assertions],
        }


def make_schema(sid, domain, rng):
    spec = domains.D[domain]
    tdefs = {name: (cols, checks) for name, cols, checks in spec["tables"]}
    names = [n for n, _, _ in spec["tables"]]
    target = rng.randint(4, min(8, len(names)))
    chosen = set()
    order = names[:]
    rng.shuffle(order)
    for n in order:
        if len(chosen) >= target:
            break
        stack = [n]
        while stack:
            x = stack.pop()
            if x in chosen:
                continue
            chosen.add(x)
            for c in tdefs[x][0]:
                if c[1] == "fk":
                    stack.append(c[2])
    gs = GSchema(sid, domain)
    null_share = rng.uniform(0.2, 0.5)
    for n in names:
        if n not in chosen:
            continue
        cols, checks = tdefs[n]
        t = Table(n)
        nuniq = 0
        for cd in cols:
            name, kind = cd[0], cd[1]
            params = cd[2] if len(cd) > 2 else None
            c = Col(name, kind, params)
            c.nullable = kind != "pk"
            if kind == "fk":
                c.parent = params
                c.nullable = rng.random() < null_share
            elif kind in ("int", "money"):
                lo, hi = params
                c.lo, c.hi = lo, hi
                c.nullable = rng.random() < 0.45
                form = rng.choice(["between", "both", "lower", "between"])
                if form == "between":
                    c.check = "%s BETWEEN %s AND %s" % (name, lo, hi)
                elif form == "both":
                    c.check = "%s >= %s AND %s <= %s" % (name, lo, name, hi)
                else:
                    c.check = "%s >= %s" % (name, lo)
                    c.hi = hi  # the generator still keeps values in range; the schema only bounds below
            elif kind == "enum":
                c.values = list(params)
                c.nullable = rng.random() < 0.4
                c.check = "%s IN (%s)" % (name, ", ".join("'%s'" % v for v in params))
            elif kind == "text":
                c.nullable = rng.random() < 0.5
            elif kind == "code":
                c.nullable = rng.random() < 0.35
                c.nocase = rng.random() < 0.6
                if nuniq < 2 and rng.random() < 0.45:
                    c.unique = True
                    nuniq += 1
            elif kind == "date":
                c.lo, c.hi = params
                c.nullable = rng.random() < 0.4
                if rng.random() < 0.6:
                    c.check = "%s BETWEEN DATE '%s' AND DATE '%s'" % (
                        name,
                        params[0],
                        params[1],
                    )
            elif kind == "ts":
                c.lo, c.hi = params
                c.nullable = rng.random() < 0.4
            elif kind == "flag":
                c.nullable = rng.random() < 0.5
            t.cols.append(c)
        for chk in checks:
            if rng.random() < 0.85:
                t.checks.append(tuple(chk))
        nchecks = sum(1 for c in t.cols if c.check) + len(t.checks)
        if nchecks == 0:
            cands = [
                c for c in t.cols if c.kind in ("int", "money") and c.lo is not None
            ]
            if cands:
                c = rng.choice(cands)
                c.check = "%s >= %s" % (c.name, c.lo)
        while sum(1 for c in t.cols if c.check) + len(t.checks) > 6:
            withc = [c for c in t.cols if c.check]
            rng.choice(withc).check = None
        gs.tables.append(t)
    have = {t.name for t in gs.tables}
    for a in spec.get("assertions", []):
        kind = a[0]
        tables = {a[1]} | (
            {a[4]} if kind in ("after_parent", "sum_le_parent") else set()
        )
        if not tables <= have or len(gs.assertions) >= 3 or rng.random() < 0.3:
            continue
        child = gs.table(a[1])
        if child.col(a[2]) is None:
            continue
        gs.assertions.append(_assertion(a))
    return gs


def _assertion(a):
    kind = a[0]
    if kind == "sum_zero":
        _, ch, fk, col = a
        return (
            "%s_balance" % ch,
            "SELECT NOT EXISTS (SELECT 1 FROM %s WHERE %s IS NOT NULL GROUP BY %s "
            "HAVING SUM(%s) <> 0)" % (ch, fk, fk, col),
            a,
        )
    if kind == "max_children":
        _, ch, fk, n = a
        return (
            "at_most_%d_%s_per_%s" % (n, ch, fk.removesuffix("_id")),
            "SELECT NOT EXISTS (SELECT 1 FROM %s WHERE %s IS NOT NULL GROUP BY %s HAVING COUNT(*) > %d)"
            % (ch, fk, fk, n),
            a,
        )
    if kind == "after_parent":
        _, ch, fk, cd, par, pd = a
        return (
            "%s_not_before_%s" % (ch, par),
            "SELECT NOT EXISTS (SELECT 1 FROM %s c JOIN %s p ON c.%s = p.id "
            "WHERE c.%s < p.%s)" % (ch, par, fk, cd, pd),
            a,
        )
    if kind == "sum_le_parent":
        _, ch, fk, col, par, pcol = a
        return (
            "%s_%s_within_%s" % (ch, col, par),
            "SELECT NOT EXISTS (SELECT 1 FROM %s p JOIN %s c ON c.%s = p.id "
            "GROUP BY p.id, p.%s HAVING SUM(c.%s) > p.%s)"
            % (par, ch, fk, pcol, col, pcol),
            a,
        )
    if kind == "one_value":
        _, ch, fk, col, val = a
        return (
            "one_%s_%s_per_%s" % (val, ch, fk.removesuffix("_id")),
            "SELECT NOT EXISTS (SELECT 1 FROM %s WHERE %s IS NOT NULL AND %s = '%s' GROUP BY %s "
            "HAVING COUNT(*) > 1)" % (ch, fk, col, val, fk),
            a,
        )
    raise ValueError(kind)


# ------------------------------------------------------------------------------------------------ values


def _d(s):
    return datetime.date.fromisoformat(s)


def rand_date(rng, lo, hi):
    a, b = _d(lo), _d(hi)
    return a + datetime.timedelta(days=rng.randint(0, (b - a).days))


def rand_value(c, rng, pools=None):
    k = c.kind
    if k == "int":
        if c.hi - c.lo > 40 and rng.random() < 0.5:
            step = max(1, (c.hi - c.lo) // 10)
            return (
                c.lo + step * rng.randint(0, 10)
                if c.lo + step * 10 <= c.hi
                else rng.randint(c.lo, c.hi)
            )
        return rng.randint(c.lo, c.hi)
    if k == "money":
        lo, hi = c.lo, c.hi
        if rng.random() < 0.5:
            v = rng.randint(lo, hi)
            return "%d.00" % v if v >= 0 else "-%d.00" % -v
        cents = rng.randint(lo * 100, hi * 100)
        return "%s%d.%02d" % (
            "-" if cents < 0 else "",
            abs(cents) // 100,
            abs(cents) % 100,
        )
    if k == "enum":
        return rng.choice(c.values)
    if k == "text":
        return rng.choice(domains.WORDS[c.params])
    if k == "code":
        return "%s-%03d" % (c.params, rng.randint(1, 999))
    if k == "date":
        return rand_date(rng, c.lo, c.hi).isoformat()
    if k == "ts":
        d = rand_date(rng, c.lo, c.hi)
        return "%s %02d:%02d:00" % (
            d.isoformat(),
            rng.randint(7, 20),
            rng.choice([0, 15, 30, 45]),
        )
    if k == "flag":
        return rng.random() < 0.5
    raise ValueError(k)


def make_fixture(gs, rng, rows_lo=6, rows_hi=12, null_p=0.12, tries=60):
    """A constraint-valid fixture: no empty tables, sparse NULLs. Validated with DuckDB."""
    schema = rules.Schema(gs.ddl())
    for _ in range(tries):
        obj = _draw(gs, rng, rows_lo, rows_hi, null_p)
        _repair(gs, obj, rng)
        ok, why = validate(schema, obj)
        if ok:
            return obj
    raise RuntimeError("no valid fixture for %s: %s" % (gs.sid, why))


def validate(schema, obj):
    ok, why, bound = rules.check_object(schema, obj, max_rows=1000)
    if not ok:
        return False, why
    db = rules.Database(schema)
    try:
        ok, why = db.load(bound, "given")
        if ok:
            ok, why = db.assertions_hold()
    finally:
        db.close()
    return ok, why


def _draw(gs, rng, lo, hi, null_p):
    obj = {}
    ids = {}
    for t in gs.tables:
        n = rng.randint(lo, hi)
        start = rng.choice([1, 1, 1, 10, 100])
        pk = []
        cur = start
        for _ in range(n):
            pk.append(cur)
            cur += rng.choice([1, 1, 1, 2, 3])
        ids[t.name] = pk
        rows = []
        seen_unique = {c.name: set() for c in t.cols if c.unique}
        for i in range(n):
            r = {}
            for c in t.cols:
                if c.kind == "pk":
                    r[c.name] = pk[i]
                    continue
                if c.kind == "fk":
                    if c.nullable and rng.random() < 0.18:
                        r[c.name] = None
                    else:
                        par = ids[c.parent]
                        r[c.name] = rng.choice(
                            par[: max(2, len(par) - rng.randint(0, 2))]
                        )
                    continue
                if c.nullable and rng.random() < null_p:
                    r[c.name] = None
                    continue
                v = rand_value(c, rng)
                if c.unique:
                    for _ in range(50):
                        key = v.lower() if (c.nocase and isinstance(v, str)) else v
                        if key not in seen_unique[c.name]:
                            break
                        v = rand_value(c, rng)
                    seen_unique[c.name].add(
                        v.lower() if (c.nocase and isinstance(v, str)) else v
                    )
                r[c.name] = v
            for kind, a, b in t.checks:
                if r.get(a) is not None and r.get(b) is not None and _gt(r[a], r[b]):
                    r[a], r[b] = r[b], r[a]
            rows.append(r)
        obj[t.name] = rows
    return obj


def _gt(a, b):
    from decimal import Decimal

    if (
        isinstance(a, str)
        and isinstance(b, str)
        and ("." in a or a.lstrip("-").isdigit())
        and ("." in b or b.lstrip("-").isdigit())
        and len(a) < 14
        and "-" not in a[1:]
    ):
        try:
            return Decimal(a) > Decimal(b)
        except Exception:
            pass
    return a > b


def _money(x):
    return "%s%d.%02d" % ("-" if x < 0 else "", abs(x) // 100, abs(x) % 100)


def _cents(s):
    from decimal import Decimal

    return int(Decimal(s) * 100)


def _repair(gs, obj, rng):
    for _, _, a in gs.assertions:
        kind = a[0]
        if kind == "sum_zero":
            _, ch, fk, col = a
            c = gs.table(ch).col(col)
            groups = {}
            for r in obj[ch]:
                if r[fk] is not None:
                    groups.setdefault(r[fk], []).append(r)
            for rows in groups.values():
                if len(rows) == 1:
                    rows[0][col] = "0.00"
                    continue
                bound = min(abs(c.lo), abs(c.hi)) * 100 // len(rows)
                tot = 0
                for r in rows[:-1]:
                    v = (
                        rng.randint(-bound, bound) // 100 * 100
                        if rng.random() < 0.5
                        else rng.randint(-bound, bound)
                    )
                    r[col] = _money(v)
                    tot += v
                rows[-1][col] = _money(-tot)
        elif kind == "max_children":
            _, ch, fk, n = a
            counts = {}
            fkcol = gs.table(ch).col(fk)
            for r in obj[ch]:
                if r[fk] is None:
                    continue
                counts[r[fk]] = counts.get(r[fk], 0) + 1
                if counts[r[fk]] > n:
                    counts[r[fk]] -= 1
                    free = [
                        p["id"] for p in obj[fkcol.parent] if counts.get(p["id"], 0) < n
                    ]
                    if free:
                        r[fk] = rng.choice(free)
                        counts[r[fk]] = counts.get(r[fk], 0) + 1
                    elif fkcol.nullable:
                        r[fk] = None
        elif kind == "after_parent":
            _, ch, fk, cd, par, pd = a
            pdates = {p["id"]: p[pd] for p in obj[par]}
            ccol = gs.table(ch).col(cd)
            for r in obj[ch]:
                pv = pdates.get(r[fk])
                if pv is None or r[cd] is None:
                    continue
                if r[cd] < pv:
                    hi = _d(ccol.hi)
                    base = _d(pv[:10])
                    room = max(0, (hi - base).days)
                    nd = base + datetime.timedelta(days=rng.randint(0, min(room, 60)))
                    r[cd] = (
                        nd.isoformat()
                        if ccol.kind == "date"
                        else nd.isoformat() + " 12:00:00"
                    )
                    _fix_le(gs.table(ch), r)
        elif kind == "sum_le_parent":
            _, ch, fk, col, par, pcol = a
            cap = {p["id"]: p[pcol] for p in obj[par]}
            groups = {}
            for r in obj[ch]:
                if r[fk] is not None and r[col] is not None:
                    groups.setdefault(r[fk], []).append(r)
            for pid, rows in groups.items():
                if cap.get(pid) is None:
                    continue
                lim = _cents(cap[pid])
                tot = sum(_cents(r[col]) for r in rows)
                if tot > lim:
                    share = lim // len(rows)
                    for r in rows:
                        r[col] = _money(max(0, rng.randint(0, max(0, share))))
        elif kind == "one_value":
            _, ch, fk, col, val = a
            seen = set()
            others = [v for v in gs.table(ch).col(col).values if v != val]
            for r in obj[ch]:
                if r[fk] is not None and r[col] == val:
                    if r[fk] in seen:
                        r[col] = rng.choice(others)
                    seen.add(r[fk])


def _fix_le(t, r):
    for kind, a, b in t.checks:
        if r.get(a) is not None and r.get(b) is not None and _gt(r[a], r[b]):
            r[b] = r[a]


def dumps(obj):
    return json.dumps(obj, indent=1, sort_keys=False) + "\n"
