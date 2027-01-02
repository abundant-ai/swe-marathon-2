"""Reference-query templates per family.

Each template takes a Ctx (generator schema, fixture, rng) and returns SQL text or None when the schema lacks what it
needs. Constants come from the fixture so that filters split the fixture's rows.
"""

FAMILIES = [
    "F01",
    "F02",
    "F03",
    "F04",
    "F05",
    "F06",
    "F07",
    "F08",
    "F10",
    "F11",
    "F13",
    "F16",
    "F17",
    "F20",
    "F22",
]
GRADED_FAMILIES = ["F01", "F04", "F07", "F08", "F11", "F13", "F16", "F17", "F20", "F22"]


class Ctx:
    def __init__(self, gs, fx, rng):
        self.gs, self.fx, self.rng = gs, fx, rng

    def tables(self):
        return list(self.gs.tables)

    def cols(self, t, kinds=None, nullable=None, exclude=()):
        out = []
        for c in t.cols:
            if kinds and c.kind not in kinds:
                continue
            if nullable is not None and c.nullable != nullable:
                continue
            if c.name in exclude:
                continue
            out.append(c)
        return out

    def pick(self, seq):
        seq = list(seq)
        return self.rng.choice(seq) if seq else None

    def edges(self, nullable=None):
        out = []
        for t in self.gs.tables:
            for c in t.cols:
                if c.kind == "fk" and (nullable is None or c.nullable == nullable):
                    out.append((t, c, self.gs.table(c.parent)))
        return out

    def chains(self):
        out = []
        for g, gfk, c in self.edges():
            for c2, cfk, p in self.edges():
                if c2.name == c.name and p.name != g.name:
                    out.append((g, gfk, c, cfk, p))
        return out

    def values(self, t, c):
        return [r[c.name] for r in self.fx[t.name] if r[c.name] is not None]

    def lit(self, c, v):
        k = c.kind
        if v is None:
            return "NULL"
        if k in ("int", "pk", "fk"):
            return str(v)
        if k == "money":
            return v
        if k in ("enum", "text", "code"):
            return "'%s'" % str(v).replace("'", "''")
        if k == "date":
            return "DATE '%s'" % v
        if k == "ts":
            return "TIMESTAMP '%s'" % v
        if k == "flag":
            return "TRUE" if v else "FALSE"
        raise ValueError(k)

    def split(self, t, c):
        """A literal from the fixture's values of c that is neither the minimum nor (if possible) the maximum."""
        vals = sorted(set(self.values(t, c)), key=_key)
        if not vals:
            return None
        if len(vals) >= 3:
            v = self.rng.choice(vals[1:-1])
        else:
            v = self.rng.choice(vals)
        return self.lit(c, v)

    def anyval(self, t, c):
        vals = self.values(t, c)
        return self.lit(c, self.rng.choice(vals)) if vals else None


def _key(v):
    from decimal import Decimal

    if isinstance(v, str):
        try:
            return (0, Decimal(v), "")
        except Exception:
            return (1, 0, v)
    if isinstance(v, bool):
        return (0, int(v), "")
    return (0, v, "")


CTE_NAMES = ["totals", "per_parent", "sums", "child_totals"]
CTE_ALIASES = ["tot", "agg", "acc"]
WRAP_NAMES = ["q", "w", "sub", "src", "inner_q", "r0", "base", "x"]
WRAP_STEMS = ["c", "col", "f", "v"]


def alias(t, used=()):
    a = "".join(w[0] for w in t.name.split("_"))[:2]
    k = 1
    b = a
    while b in used:
        k += 1
        b = "%s%d" % (a, k)
    return b


def pred(
    ctx,
    t,
    a,
    kinds=("int", "money", "date", "enum", "flag", "code", "text"),
    nullable=None,
):
    """A simple filter on one column of t, written with alias a (or no alias when a is '')."""
    cs = ctx.cols(t, kinds=kinds, nullable=nullable)
    ctx.rng.shuffle(cs)
    q = (a + ".") if a else ""
    for c in cs:
        if c.kind in ("int", "money", "date"):
            v = ctx.split(t, c)
            if v is None:
                continue
            return "%s%s %s %s" % (
                q,
                c.name,
                ctx.rng.choice([">", ">=", "<", "<=", "<>"]),
                v,
            )
        if c.kind == "enum":
            v = ctx.anyval(t, c)
            if v is None:
                continue
            return "%s%s %s %s" % (q, c.name, ctx.rng.choice(["=", "=", "<>"]), v)
        if c.kind == "flag":
            return ctx.rng.choice(["%s%s", "NOT %s%s", "%s%s = FALSE"]) % (q, c.name)
        if c.kind in ("code", "text"):
            v = ctx.anyval(t, c)
            if v is None:
                continue
            if ctx.rng.random() < 0.5:
                return "%s%s = %s" % (q, c.name, v)
            return "%s%s LIKE '%s%%'" % (q, c.name, v.strip("'")[:2])
    return None


def preds(ctx, t, a, n_lo=1, n_hi=3, **kw):
    """One to three filters on t joined by AND / OR (at least one AND), or None."""
    ps = []
    for _ in range(ctx.rng.randint(n_lo, n_hi)):
        p = pred(ctx, t, a, **kw)
        if p and p not in ps:
            ps.append(p)
    if not ps:
        return None
    out = ps[0]
    for p in ps[1:]:
        if ctx.rng.random() < 0.7:
            out = "%s AND %s" % (out, p)
        else:
            out = "(%s OR %s)" % (out, p)
    return out


def project(ctx, t, a, k=None, must=("id",)):
    q = (a + ".") if a else ""
    names = [c.name for c in t.cols if c.kind not in ("pk",)]
    ctx.rng.shuffle(names)
    k = k or ctx.rng.randint(1, 3)
    chosen = [n for n in must] + names[:k]
    return ", ".join(q + n for n in chosen)


# ============================================================================== F01 comparison and range filters


def f01_a(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money", "date"))])
    if not t:
        return None
    c = ctx.pick(ctx.cols(t, ("int", "money", "date")))
    v = ctx.split(t, c)
    if v is None:
        return None
    extra = ""
    if ctx.rng.random() < 0.6:
        p2 = preds(ctx, t, "", kinds=("enum", "flag", "int", "money", "code"))
        if p2:
            extra = " %s %s" % (ctx.rng.choice(["AND", "AND", "OR"]), p2)
    return "SELECT %s FROM %s WHERE %s %s %s%s" % (
        project(ctx, t, ""),
        t.name,
        c.name,
        ctx.rng.choice(["<", "<=", ">", ">="]),
        v,
        extra,
    )


def f01_b(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money", "date"))])
    if not t:
        return None
    c = ctx.pick(ctx.cols(t, ("int", "money", "date")))
    vals = sorted(set(ctx.values(t, c)), key=_key)
    if len(vals) < 3:
        return None
    i = ctx.rng.randint(0, len(vals) - 2)
    j = ctx.rng.randint(i + 1, len(vals) - 1)
    lo, hi = ctx.lit(c, vals[i]), ctx.lit(c, vals[j])
    not_ = "NOT " if ctx.rng.random() < 0.25 else ""
    return "SELECT %s FROM %s WHERE %s %sBETWEEN %s AND %s" % (
        project(ctx, t, ""),
        t.name,
        c.name,
        not_,
        lo,
        hi,
    )


def f01_c(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("date", "ts"))])
    if not t:
        return None
    c = ctx.pick(ctx.cols(t, ("date",))) or ctx.pick(ctx.cols(t, ("ts",)))
    vals = sorted(set(ctx.values(t, c)))
    if len(vals) < 3:
        return None
    lo = vals[ctx.rng.randint(0, len(vals) // 2)]
    hi = vals[ctx.rng.randint(len(vals) // 2, len(vals) - 1)]
    agg = ctx.rng.choice(["COUNT(*)", "MIN(id)", "COUNT(*), MAX(id)"])
    return "SELECT %s FROM %s WHERE %s >= %s AND %s < %s" % (
        agg,
        t.name,
        c.name,
        ctx.lit(c, lo),
        c.name,
        ctx.lit(c, hi),
    )


def f01_d(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("enum",)) and ctx.cols(t, ("int", "money"))
        ]
    )
    if not t:
        return None
    e = ctx.pick(ctx.cols(t, ("enum",)))
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    vs = sorted(set(ctx.values(t, e)))
    if not vs:
        return None
    sel = ctx.rng.sample(vs, min(len(vs), ctx.rng.randint(1, 2)))
    v = ctx.split(t, n)
    if v is None:
        return None
    inl = ", ".join(ctx.lit(e, x) for x in sel)
    return "SELECT %s FROM %s WHERE (%s > %s OR %s IN (%s)) AND %s IS NOT NULL" % (
        project(ctx, t, ""),
        t.name,
        n.name,
        v,
        e.name,
        inl,
        ctx.pick(ctx.cols(t, exclude=("id",))).name,
    )


# ============================================================================== F02 inner joins


def f02_a(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(ch), alias(par, {alias(ch)})
    p = preds(ctx, par, b) or "TRUE"
    return "SELECT %s.id, %s.%s FROM %s %s JOIN %s %s ON %s.%s = %s.id WHERE %s" % (
        a,
        b,
        ctx.pick(ctx.cols(par, exclude=("id",))).name,
        ch.name,
        a,
        par.name,
        b,
        a,
        fk.name,
        b,
        p,
    )


def f02_b(ctx):
    ch = ctx.pick(ctx.chains())
    if not ch:
        return None
    g, gfk, c, cfk, p = ch
    ag, ac = alias(g), alias(c, {alias(g)})
    ap = alias(p, {ag, ac})
    return (
        "SELECT %s.id, %s.%s FROM %s %s JOIN %s %s ON %s.%s = %s.id JOIN %s %s ON %s.%s = %s.id WHERE %s"
        % (
            ag,
            ap,
            ctx.pick(ctx.cols(p, exclude=("id",))).name,
            g.name,
            ag,
            c.name,
            ac,
            ag,
            gfk.name,
            ac,
            p.name,
            ap,
            ac,
            cfk.name,
            ap,
            preds(ctx, c, ac) or "TRUE",
        )
    )


# ============================================================================== F03 basic aggregates


def f03_a(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("enum", "flag", "fk")) and ctx.cols(t, ("int", "money"))
        ]
    )
    if not t:
        return None
    g = ctx.pick(ctx.cols(t, ("enum", "flag", "fk")))
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    o = ctx.pick(ctx.cols(t, exclude=("id", g.name)))
    return "SELECT %s, COUNT(*), COUNT(%s), SUM(%s) FROM %s GROUP BY %s" % (
        g.name,
        o.name,
        n.name,
        t.name,
        g.name,
    )


def f03_b(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    return "SELECT COUNT(*), MIN(%s), MAX(%s), AVG(%s) FROM %s WHERE %s" % (
        n.name,
        n.name,
        n.name,
        t.name,
        preds(ctx, t, "") or "TRUE",
    )


# ============================================================================== F04 ORDER BY, LIMIT, OFFSET


def _sortcol(ctx, t):
    return ctx.pick(ctx.cols(t, ("int", "money", "date", "ts", "text", "code")))


def f04_a(ctx):
    t = ctx.pick([t for t in ctx.tables() if len(ctx.fx[t.name]) >= 5])
    if not t:
        return None
    k = _sortcol(ctx, t)
    if not k:
        return None
    d = ctx.rng.choice(["DESC", "ASC", ""])
    nulls = ctx.rng.choice(["", " NULLS FIRST", " NULLS LAST"])
    n = ctx.rng.randint(2, 4)
    other = ctx.pick(ctx.cols(t, exclude=("id", k.name)))
    return "SELECT id, %s%s FROM %s ORDER BY %s %s%s, id LIMIT %d" % (
        k.name,
        (", " + other.name) if other else "",
        t.name,
        k.name,
        d,
        nulls,
        n,
    )


def f04_b(ctx):
    t = ctx.pick([t for t in ctx.tables() if len(ctx.fx[t.name]) >= 6])
    if not t:
        return None
    k = _sortcol(ctx, t)
    if not k:
        return None
    p = preds(ctx, t, "")
    w = (" WHERE " + p) if p and ctx.rng.random() < 0.5 else ""
    return "SELECT %s FROM %s%s ORDER BY %s %s LIMIT %d OFFSET %d" % (
        k.name,
        t.name,
        w,
        k.name,
        ctx.rng.choice(["", "DESC"]),
        ctx.rng.randint(2, 4),
        ctx.rng.randint(1, 3),
    )


def f04_c(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("date", "ts", "int", "money"), nullable=True)
        ]
    )
    if not t:
        return None
    k = ctx.pick(ctx.cols(t, ("date", "ts", "int", "money"), nullable=True))
    return "SELECT id, %s FROM %s ORDER BY %s %s NULLS FIRST, id DESC LIMIT %d" % (
        k.name,
        t.name,
        k.name,
        ctx.rng.choice(["ASC", "DESC"]),
        ctx.rng.randint(2, 5),
    )


def f04_d(ctx):
    t = ctx.pick([t for t in ctx.tables() if len(ctx.fx[t.name]) >= 5])
    if not t:
        return None
    k = _sortcol(ctx, t)
    if not k:
        return None
    n = ctx.rng.randint(2, 4)
    return (
        "SELECT s.id, s.%s FROM (SELECT id, %s FROM %s ORDER BY %s DESC, id LIMIT %d) s ORDER BY s.id"
        % (k.name, k.name, t.name, k.name, n)
    )


def f04_e(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    k = _sortcol(ctx, par)
    if not k:
        return None
    a, b = alias(ch), alias(par, {alias(ch)})
    return (
        "SELECT %s.id, %s.%s FROM %s %s JOIN %s %s ON %s.%s = %s.id ORDER BY %s.%s %s, %s.id LIMIT %d OFFSET %d"
        % (
            a,
            b,
            k.name,
            ch.name,
            a,
            par.name,
            b,
            a,
            fk.name,
            b,
            b,
            k.name,
            ctx.rng.choice(["", "DESC"]),
            a,
            ctx.rng.randint(2, 4),
            ctx.rng.randint(0, 2),
        )
    )


# ============================================================================== F05 CASE, COALESCE, NULLIF


def f05_a(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    v1 = ctx.split(t, n)
    if v1 is None:
        return None
    o = ctx.pick(ctx.cols(t, ("int", "money", "text", "code", "enum"), nullable=True))
    co = (
        ", COALESCE(%s, %s)" % (o.name, ctx.anyval(t, o) or "NULL")
        if o and ctx.anyval(t, o)
        else ""
    )
    return (
        "SELECT id, CASE WHEN %s > %s THEN 'high' WHEN %s IS NULL THEN 'none' ELSE 'low' END%s FROM %s"
        % (n.name, v1, n.name, co, t.name)
    )


def f05_b(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int",))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int",)))
    v = ctx.anyval(t, n)
    if v is None:
        return None
    return "SELECT id, NULLIF(%s, %s), COALESCE(NULLIF(%s, %s), 0) FROM %s" % (
        n.name,
        v,
        n.name,
        v,
        t.name,
    )


# ============================================================================== F06 CTEs and derived tables


def f06_a(ctx):
    e = ctx.pick([e for e in ctx.edges() if ctx.cols(e[0], ("int", "money"))])
    if not e:
        return None
    ch, fk, par = e
    n = ctx.pick(ctx.cols(ch, ("int", "money")))
    b = alias(par)
    # The CTE's alias has three letters, so it never equals a table alias from alias(), which has at most two.
    cte = ctx.pick(CTE_NAMES)
    a = ctx.pick(CTE_ALIASES)
    return (
        "WITH %s AS (SELECT %s, SUM(%s) AS total, COUNT(*) AS n FROM %s GROUP BY %s) "
        "SELECT %s.id, %s.total, %s.n FROM %s %s JOIN %s %s ON %s.%s = %s.id WHERE %s.n >= 1"
        % (
            cte,
            fk.name,
            n.name,
            ch.name,
            fk.name,
            b,
            a,
            a,
            par.name,
            b,
            cte,
            a,
            a,
            fk.name,
            b,
            a,
        )
    )


def f06_b(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("enum", "fk", "flag")) and ctx.cols(t, ("int", "money"))
        ]
    )
    if not t:
        return None
    g = ctx.pick(ctx.cols(t, ("enum", "fk", "flag")))
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    return (
        "SELECT d.%s, d.m FROM (SELECT %s, MAX(%s) AS m FROM %s GROUP BY %s) d WHERE d.m > (SELECT AVG(%s) FROM %s)"
        % (g.name, g.name, n.name, t.name, g.name, n.name, t.name)
    )


# ============================================================================== F07 three-valued logic


def f07_a(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("int", "money", "enum", "date", "code"), nullable=True)
        ]
    )
    if not t:
        return None
    c = ctx.pick(ctx.cols(t, ("int", "money", "enum", "date", "code"), nullable=True))
    v = ctx.split(t, c) if c.kind in ("int", "money", "date") else ctx.anyval(t, c)
    if v is None:
        return None
    form = ctx.rng.choice(["%s <> %s", "NOT (%s = %s)", "%s IS DISTINCT FROM %s"])
    return "SELECT %s FROM %s WHERE %s" % (
        project(ctx, t, "", 1),
        t.name,
        form % (c.name, v),
    )


def f07_b(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("int", "money", "date"), nullable=True)
            and len(ctx.cols(t, exclude=("id",))) >= 2
        ]
    )
    if not t:
        return None
    c = ctx.pick(ctx.cols(t, ("int", "money", "date"), nullable=True))
    v = ctx.split(t, c)
    p2 = preds(ctx, t, "", kinds=("enum", "flag", "code", "int", "money"))
    if v is None or not p2:
        return None
    return "SELECT %s FROM %s WHERE NOT (%s %s %s %s %s)" % (
        project(ctx, t, "", 1),
        t.name,
        c.name,
        ctx.rng.choice([">", "<=", "="]),
        v,
        ctx.rng.choice(["AND", "OR"]),
        p2,
    )


def f07_c(ctx):
    t = ctx.pick(
        [t for t in ctx.tables() if len([c for c in t.cols if c.nullable]) >= 1]
    )
    if not t:
        return None
    cs = ctx.cols(t, ("int", "money", "date", "enum", "code", "text"), nullable=True)
    if not cs:
        return None
    c = ctx.pick(cs)
    v = ctx.anyval(t, c)
    if v is None:
        return None
    pairs = [x for x in ctx.cols(t, (c.kind,)) if x.name != c.name]
    if pairs and ctx.rng.random() < 0.5:
        rhs = ctx.pick(pairs).name
    else:
        rhs = v
    op_ = ctx.rng.choice(["IS DISTINCT FROM", "IS NOT DISTINCT FROM", "=", "<>"])
    return "SELECT COUNT(*), COUNT(%s) FROM %s WHERE %s %s %s" % (
        c.name,
        t.name,
        c.name,
        op_,
        rhs,
    )


def f07_d(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("int", "money", "date"), nullable=True)
        ]
    )
    if not t:
        return None
    c = ctx.pick(ctx.cols(t, ("int", "money", "date"), nullable=True))
    v = ctx.split(t, c)
    if v is None:
        return None
    return (
        "SELECT id, CASE WHEN %s >= %s THEN 'at_or_above' WHEN %s < %s THEN 'below' ELSE 'unknown' END AS band "
        "FROM %s" % (c.name, v, c.name, v, t.name)
    )


def f07_e(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("flag",), nullable=True)])
    if not t:
        return None
    f = ctx.pick(ctx.cols(t, ("flag",), nullable=True))
    form = ctx.rng.choice(
        ["NOT %s", "%s IS NOT TRUE", "%s = FALSE", "%s IS DISTINCT FROM TRUE"]
    )
    return "SELECT %s FROM %s WHERE %s" % (
        project(ctx, t, "", 1),
        t.name,
        form % f.name,
    )


# ============================================================================== F08 outer joins


def f08_a(ctx):
    e = ctx.pick(
        [
            e
            for e in ctx.edges()
            if ctx.cols(e[0], ("int", "money", "enum", "date", "flag"))
        ]
    )
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(par), alias(ch, {alias(par)})
    p = preds(ctx, ch, b, kinds=("int", "money", "enum", "date", "flag"))
    if not p:
        return None
    return "SELECT %s.id, %s.id FROM %s %s LEFT JOIN %s %s ON %s.%s = %s.id AND %s" % (
        a,
        b,
        par.name,
        a,
        ch.name,
        b,
        b,
        fk.name,
        a,
        p,
    )


def f08_b(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(par), alias(ch, {alias(par)})
    cnt = ctx.rng.choice(["COUNT(%s.id)" % b, "COUNT(%s.%s)" % (b, fk.name)])
    return (
        "SELECT %s.id, %s FROM %s %s LEFT JOIN %s %s ON %s.%s = %s.id GROUP BY %s.id"
        % (a, cnt, par.name, a, ch.name, b, b, fk.name, a, a)
    )


def f08_c(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(par), alias(ch, {alias(par)})
    p = preds(ctx, ch, b)
    on = "%s.%s = %s.id" % (b, fk.name, a) + (
        (" AND " + p) if p and ctx.rng.random() < 0.6 else ""
    )
    return "SELECT %s.id FROM %s %s LEFT JOIN %s %s ON %s WHERE %s.id IS NULL" % (
        a,
        par.name,
        a,
        ch.name,
        b,
        on,
        b,
    )


def f08_d(ctx):
    e = ctx.pick(ctx.edges(nullable=True)) or ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(ch), alias(par, {alias(ch)})
    o = ctx.pick(ctx.cols(par, exclude=("id",)))
    w = preds(ctx, ch, a)
    return "SELECT %s.id, %s.%s FROM %s %s LEFT JOIN %s %s ON %s.id = %s.%s%s" % (
        a,
        b,
        o.name,
        ch.name,
        a,
        par.name,
        b,
        b,
        a,
        fk.name,
        (" WHERE " + w) if w and ctx.rng.random() < 0.5 else "",
    )


def f08_e(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(par), alias(ch, {alias(par)})
    p = preds(ctx, ch, b, kinds=("int", "money", "date", "enum"))
    if not p:
        return None
    return "SELECT %s.id, %s.id FROM %s %s FULL JOIN %s %s ON %s.%s = %s.id AND %s" % (
        a,
        b,
        par.name,
        a,
        ch.name,
        b,
        b,
        fk.name,
        a,
        p,
    )


def f08_f(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(ch), alias(par, {alias(ch)})
    pp = preds(ctx, par, b)
    if not pp:
        return None
    o = ctx.pick(ctx.cols(ch, exclude=("id",)))
    return (
        "SELECT %s.id, %s.%s FROM %s %s RIGHT JOIN %s %s ON %s.%s = %s.id WHERE %s"
        % (b, a, o.name, ch.name, a, par.name, b, a, fk.name, b, pp)
    )


# ============================================================================== F10 GROUP BY and HAVING


def f10_a(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, _par = e
    p = preds(ctx, ch, "")
    return "SELECT %s, COUNT(*) FROM %s WHERE %s GROUP BY %s HAVING COUNT(*) >= %d" % (
        fk.name,
        ch.name,
        p or "TRUE",
        fk.name,
        ctx.rng.randint(1, 2),
    )


def f10_b(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("enum",)) and ctx.cols(t, ("int", "money"))
        ]
    )
    if not t:
        return None
    g = ctx.pick(ctx.cols(t, ("enum",)))
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    v = ctx.split(t, n)
    if v is None:
        return None
    return "SELECT %s, SUM(%s) FROM %s GROUP BY %s HAVING SUM(%s) > %s" % (
        g.name,
        n.name,
        t.name,
        g.name,
        n.name,
        v,
    )


# ============================================================================== F11 DISTINCT, UNION


def f11_a(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if len(ctx.cols(t, ("enum", "flag", "fk", "int"))) >= 1
        ]
    )
    if not t:
        return None
    cs = ctx.cols(t, ("enum", "flag", "fk", "int", "text"))
    ctx.rng.shuffle(cs)
    sel = ", ".join(c.name for c in cs[:2])
    p = preds(ctx, t, "")
    if not p:
        return None
    return "SELECT DISTINCT %s FROM %s WHERE %s" % (sel, t.name, p)


def f11_b(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    pp = preds(ctx, par, "")
    pc = preds(ctx, ch, "")
    return "SELECT %s FROM %s%s %s SELECT id FROM %s%s" % (
        fk.name,
        ch.name,
        (" WHERE " + pc) if pc else "",
        ctx.rng.choice(["UNION", "UNION ALL"]),
        par.name,
        (" WHERE " + pp) if pp else "",
    )


def f11_c(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("enum", "fk", "flag"))])
    if not t:
        return None
    g = ctx.pick(ctx.cols(t, ("enum", "fk", "flag")))
    o = ctx.pick(
        ctx.cols(
            t, ("int", "money", "text", "code", "date", "enum", "fk"), exclude=(g.name,)
        )
    )
    if not o:
        return None
    if ctx.rng.random() < 0.5:
        return "SELECT COUNT(DISTINCT %s), COUNT(%s) FROM %s" % (o.name, o.name, t.name)
    return "SELECT %s, COUNT(DISTINCT %s) FROM %s GROUP BY %s" % (
        g.name,
        o.name,
        t.name,
        g.name,
    )


def f11_d(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    o = ctx.pick(ctx.cols(par, ("enum", "text", "code", "int", "flag")))
    if not o:
        return None
    a, b = alias(par), alias(ch, {alias(par)})
    pc = preds(ctx, ch, b)
    return "SELECT DISTINCT %s.%s FROM %s %s JOIN %s %s ON %s.%s = %s.id%s" % (
        a,
        o.name,
        par.name,
        a,
        ch.name,
        b,
        b,
        fk.name,
        a,
        (" WHERE " + pc) if pc else "",
    )


def f11_e(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money", "date"))])
    if not t:
        return None
    c = ctx.pick(ctx.cols(t, ("enum", "text", "code", "int", "fk")))
    if not c:
        return None
    p1, p2 = preds(ctx, t, ""), preds(ctx, t, "")
    if not p1 or not p2:
        return None
    return "SELECT %s FROM %s WHERE %s UNION ALL SELECT %s FROM %s WHERE %s" % (
        c.name,
        t.name,
        p1,
        c.name,
        t.name,
        p2,
    )


# ============================================================================== F13 EXISTS and NOT EXISTS


def f13_a(ctx):
    e = ctx.pick(
        [
            e
            for e in ctx.edges()
            if ctx.cols(e[0], ("int", "money", "date", "enum", "flag"))
        ]
    )
    if not e:
        return None
    ch, fk, par = e
    a, b = alias(par), alias(ch, {alias(par)})
    p = preds(ctx, ch, b, kinds=("int", "money", "date", "enum", "flag"))
    neg = ctx.rng.choice(["", "NOT "])
    return (
        "SELECT %s.id, %s.%s FROM %s %s WHERE %sEXISTS (SELECT 1 FROM %s %s WHERE %s.%s = %s.id AND %s)"
        % (
            a,
            a,
            ctx.pick(ctx.cols(par, exclude=("id",))).name,
            par.name,
            a,
            neg,
            ch.name,
            b,
            b,
            fk.name,
            a,
            p,
        )
    )


def f13_b(ctx):
    ch = ctx.pick(ctx.chains())
    if not ch:
        return None
    g, gfk, c, cfk, p = ch
    ap, ac = alias(p), alias(c, {alias(p)})
    ag = alias(g, {ap, ac})
    return (
        "SELECT %s.id FROM %s %s WHERE EXISTS (SELECT 1 FROM %s %s WHERE %s.%s = %s.id AND NOT EXISTS "
        "(SELECT 1 FROM %s %s WHERE %s.%s = %s.id))"
        % (ap, p.name, ap, c.name, ac, ac, cfk.name, ap, g.name, ag, ag, gfk.name, ac)
    )


def f13_c(ctx):
    e = ctx.pick([e for e in ctx.edges() if ctx.cols(e[0], ("int", "money", "date"))])
    if not e:
        return None
    ch, fk, _par = e
    n = ctx.pick(ctx.cols(ch, ("int", "money", "date")))
    return (
        "SELECT c.id FROM %s c WHERE EXISTS (SELECT 1 FROM %s c2 WHERE c2.%s = c.%s AND c2.id <> c.id AND "
        "c2.%s %s c.%s)"
        % (
            ch.name,
            ch.name,
            fk.name,
            fk.name,
            n.name,
            ctx.rng.choice([">", ">=", "<"]),
            n.name,
        )
    )


def f13_d(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a = alias(par)
    pp = preds(ctx, par, a)
    pc = preds(ctx, ch, "x")
    return (
        "SELECT %s.id FROM %s %s WHERE %s AND NOT EXISTS (SELECT 1 FROM %s x WHERE x.%s = %s.id%s)"
        % (
            a,
            par.name,
            a,
            pp or "TRUE",
            ch.name,
            fk.name,
            a,
            (" AND " + pc) if pc else "",
        )
    )


# ============================================================================== F16 NULLs in NOT IN, ANY, ALL


def f16_a(ctx):
    e = ctx.pick(ctx.edges(nullable=True)) or ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    pc = preds(ctx, ch, "")
    pp = preds(ctx, par, "")
    return "SELECT id%s FROM %s WHERE id NOT IN (SELECT %s FROM %s%s)%s" % (
        ", " + ctx.pick(ctx.cols(par, exclude=("id",))).name,
        par.name,
        fk.name,
        ch.name,
        (" WHERE " + pc) if pc and ctx.rng.random() < 0.6 else "",
        (" AND " + pp) if pp and ctx.rng.random() < 0.3 else "",
    )


def _same_kind_pairs(ctx, kinds=("int", "money", "date")):
    out = []
    ts = ctx.tables()
    for t1 in ts:
        for c1 in ctx.cols(t1, kinds):
            for t2 in ts:
                for c2 in ctx.cols(t2, (c1.kind,)):
                    if (t1.name, c1.name) != (t2.name, c2.name):
                        out.append((t1, c1, t2, c2))
    return out


def f16_b(ctx):
    pr = ctx.pick(_same_kind_pairs(ctx))
    if not pr:
        return None
    t1, c1, t2, c2 = pr
    q = ctx.rng.choice(["ALL", "ANY"])
    o = ctx.rng.choice([">", ">=", "<", "<="])
    p = preds(ctx, t2, "")
    return "SELECT id, %s FROM %s WHERE %s %s %s (SELECT %s FROM %s%s)" % (
        c1.name,
        t1.name,
        c1.name,
        o,
        q,
        c2.name,
        t2.name,
        (" WHERE " + p) if p else "",
    )


def f16_c(ctx):
    e = ctx.pick(
        [
            e
            for e in ctx.edges()
            if ctx.cols(e[0], ("int", "money", "date"))
            and [
                c
                for c in ctx.cols(e[2], ("int", "money", "date"))
                if c.kind in {x.kind for x in ctx.cols(e[0], ("int", "money", "date"))}
            ]
        ]
    )
    if not e:
        return None
    ch, fk, par = e
    pcs = [
        c
        for c in ctx.cols(par, ("int", "money", "date"))
        if c.kind in {x.kind for x in ctx.cols(ch, ("int", "money", "date"))}
    ]
    pc = ctx.pick(pcs)
    cc = ctx.pick(ctx.cols(ch, (pc.kind,)))
    a = alias(par)
    return (
        "SELECT %s.id FROM %s %s WHERE %s.%s %s ALL (SELECT x.%s FROM %s x WHERE x.%s = %s.id)"
        % (
            a,
            par.name,
            a,
            a,
            pc.name,
            ctx.rng.choice([">=", ">", "<="]),
            cc.name,
            ch.name,
            fk.name,
            a,
        )
    )


def f16_d(ctx):
    pr = ctx.pick(
        [
            x
            for x in _same_kind_pairs(ctx, ("int", "enum", "code", "date"))
            if x[3].nullable
        ]
    )
    if not pr:
        return None
    t1, c1, t2, c2 = pr
    neg = ctx.rng.choice(["NOT IN", "NOT IN", "IN"])
    return "SELECT id FROM %s WHERE %s %s (SELECT %s FROM %s)" % (
        t1.name,
        c1.name,
        neg,
        c2.name,
        t2.name,
    )


# ============================================================================== F17 aggregates over empty input


def f17_a(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    p = preds(ctx, t, "")
    aggs = ctx.rng.sample(
        [
            "COUNT(*)",
            "SUM(%s)" % n.name,
            "MAX(%s)" % n.name,
            "AVG(%s)" % n.name,
            "COUNT(%s)" % n.name,
            "MIN(%s)" % n.name,
        ],
        3,
    )
    return "SELECT %s FROM %s WHERE %s" % (", ".join(aggs), t.name, p or "TRUE")


def f17_b(ctx):
    e = ctx.pick([e for e in ctx.edges() if ctx.cols(e[0], ("int", "money"))])
    if not e:
        return None
    ch, fk, par = e
    n = ctx.pick(ctx.cols(ch, ("int", "money")))
    a, b = alias(par), alias(ch, {alias(par)})
    return (
        "SELECT %s.id, COUNT(%s.id), SUM(%s.%s), MAX(%s.%s) FROM %s %s LEFT JOIN %s %s ON %s.%s = %s.id GROUP BY %s.id"
        % (a, b, b, n.name, b, n.name, par.name, a, ch.name, b, b, fk.name, a, a)
    )


def f17_c(ctx):
    e = ctx.pick([e for e in ctx.edges() if ctx.cols(e[0], ("int", "money"))])
    if not e:
        return None
    ch, fk, par = e
    n = ctx.pick(ctx.cols(ch, ("int", "money")))
    a = alias(par)
    agg = ctx.rng.choice(["SUM", "AVG", "MAX", "COUNT"])
    pc = preds(ctx, ch, "x")
    return (
        "SELECT %s.id, (SELECT %s(x.%s) FROM %s x WHERE x.%s = %s.id%s) AS v FROM %s %s"
        % (
            a,
            agg,
            n.name,
            ch.name,
            fk.name,
            a,
            (" AND " + pc) if pc and ctx.rng.random() < 0.5 else "",
            par.name,
            a,
        )
    )


def f17_d(ctx):
    e = ctx.pick([e for e in ctx.edges() if ctx.cols(e[0], ("int", "money"))])
    if not e:
        return None
    ch, fk, par = e
    n = ctx.pick(ctx.cols(ch, ("int", "money")))
    a = alias(par)
    return (
        "SELECT %s.id, COALESCE((SELECT SUM(x.%s) FROM %s x WHERE x.%s = %s.id), 0) AS total FROM %s %s WHERE %s"
        % (a, n.name, ch.name, fk.name, a, par.name, a, preds(ctx, par, a) or "TRUE")
    )


def f17_e(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("enum", "fk", "flag"))
            and ctx.cols(t, ("int", "money"), nullable=True)
        ]
    )
    if not t:
        return None
    g = ctx.pick(ctx.cols(t, ("enum", "fk", "flag")))
    n = ctx.pick(ctx.cols(t, ("int", "money"), nullable=True))
    return "SELECT %s, COUNT(%s), AVG(%s), COUNT(*) FROM %s GROUP BY %s" % (
        g.name,
        n.name,
        n.name,
        t.name,
        g.name,
    )


def f17_f(ctx):
    e = ctx.pick(ctx.edges())
    if not e:
        return None
    ch, fk, par = e
    a = alias(par)
    pc = preds(ctx, ch, "x")
    return (
        "SELECT %s.id FROM %s %s WHERE (SELECT COUNT(*) FROM %s x WHERE x.%s = %s.id%s) < %d"
        % (
            a,
            par.name,
            a,
            ch.name,
            fk.name,
            a,
            (" AND " + pc) if pc else "",
            ctx.rng.randint(1, 2),
        )
    )


# ============================================================================== F20 window frames


def _wingroup(ctx, t):
    return ctx.pick(ctx.cols(t, ("fk", "enum", "flag")))


def f20_a(ctx):
    t = ctx.pick(
        [t for t in ctx.tables() if ctx.cols(t, ("int", "money")) and _wingroup(ctx, t)]
    )
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    g = _wingroup(ctx, t)
    o = ctx.pick(ctx.cols(t, ("date", "ts", "int", "money"))) or n
    fr = ctx.rng.choice(
        [
            "ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW",
            "ROWS BETWEEN 1 PRECEDING AND CURRENT ROW",
            "ROWS BETWEEN CURRENT ROW AND 1 FOLLOWING",
        ]
    )
    return (
        "SELECT id, SUM(%s) OVER (PARTITION BY %s ORDER BY %s, id %s) AS running FROM %s"
        % (n.name, g.name, o.name, fr, t.name)
    )


def f20_b(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    o = ctx.pick(ctx.cols(t, ("int", "date", "enum", "flag")))
    if not o:
        return None
    fn = ctx.rng.choice(
        ["SUM(%s)" % n.name, "COUNT(*)", "MAX(%s)" % n.name, "AVG(%s)" % n.name]
    )
    return "SELECT id, %s OVER (ORDER BY %s) AS upto FROM %s" % (fn, o.name, t.name)


def f20_c(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    g = _wingroup(ctx, t)
    o = ctx.pick(ctx.cols(t, ("date", "ts", "int")))
    if not o:
        return None
    fn = ctx.rng.choice(["LAG", "LEAD"])
    dflt = ctx.rng.choice([", 1, 0", "", ", 2, 0", ", 1"])
    part = ("PARTITION BY %s " % g.name) if g and ctx.rng.random() < 0.6 else ""
    return "SELECT id, %s(%s%s) OVER (%sORDER BY %s, id) AS prev FROM %s" % (
        fn,
        n.name,
        dflt,
        part,
        o.name,
        t.name,
    )


def f20_d(ctx):
    t = ctx.pick(
        [
            t
            for t in ctx.tables()
            if ctx.cols(t, ("int",)) and ctx.cols(t, ("int", "money"))
        ]
    )
    if not t:
        return None
    k = ctx.pick(ctx.cols(t, ("int",)))
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    vals = sorted(set(ctx.values(t, k)))
    span = max(1, (vals[-1] - vals[0]) // 4) if len(vals) >= 2 else 1
    span = min(span, 1000)
    return (
        "SELECT id, %s(%s) OVER (ORDER BY %s RANGE BETWEEN %d PRECEDING AND CURRENT ROW) AS w FROM %s"
        % (ctx.rng.choice(["SUM", "AVG", "COUNT", "MIN"]), n.name, k.name, span, t.name)
    )


def f20_e(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money", "date"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money", "date", "text", "code")))
    g = _wingroup(ctx, t)
    o = ctx.pick(ctx.cols(t, ("int", "money", "date", "ts")))
    if not n or not o:
        return None
    fn = ctx.rng.choice(["FIRST_VALUE", "LAST_VALUE"])
    part = ("PARTITION BY %s " % g.name) if g else ""
    return "SELECT id, %s(%s) OVER (%sORDER BY %s, id) AS edge FROM %s" % (
        fn,
        n.name,
        part,
        o.name,
        t.name,
    )


# ============================================================================== F22 constraint-bound divergences


def f22_a(ctx):
    ch = ctx.pick(ctx.chains())
    if not ch:
        return None
    g, gfk, c, cfk, p = ch
    ap, ac = alias(p), alias(c, {alias(p)})
    ag = alias(g, {ap, ac})
    pc = preds(ctx, c, ac)
    return (
        "SELECT %s.id, COUNT(%s.id) FROM %s %s JOIN %s %s ON %s.%s = %s.id LEFT JOIN %s %s ON %s.%s = %s.id "
        "WHERE %s GROUP BY %s.id"
        % (
            ap,
            ag,
            p.name,
            ap,
            c.name,
            ac,
            ac,
            cfk.name,
            ap,
            g.name,
            ag,
            ag,
            gfk.name,
            ac,
            pc or "TRUE",
            ap,
        )
    )


def f22_b(ctx):
    if not ctx.gs.assertions:
        return None
    _name, _sql, a = ctx.rng.choice(ctx.gs.assertions)
    kind = a[0]
    if kind == "sum_zero":
        _, ch, fk, col = a
        return (
            "SELECT %s, SUM(CASE WHEN %s > 0 THEN %s ELSE 0 END) AS debit, COUNT(*) FROM %s GROUP BY %s"
            % (fk, col, col, ch, fk)
        )
    if kind == "max_children":
        _, ch, fk, n = a
        par = ctx.gs.table(ch).col(fk).parent
        return (
            "SELECT p.id FROM %s p WHERE (SELECT COUNT(*) FROM %s c WHERE c.%s = p.id) >= %d"
            % (par, ch, fk, n)
        )
    if kind == "after_parent":
        _, ch, fk, cd, par, pd = a
        return (
            "SELECT c.id, c.%s - p.%s AS gap FROM %s c JOIN %s p ON c.%s = p.id WHERE c.%s <= p.%s + 7"
            % (cd, pd, ch, par, fk, cd, pd)
        )
    if kind == "sum_le_parent":
        _, ch, fk, col, par, pcol = a
        return (
            "SELECT p.id, p.%s - COALESCE((SELECT SUM(c.%s) FROM %s c WHERE c.%s = p.id), 0) AS headroom FROM %s p "
            "WHERE p.%s IS NOT NULL" % (pcol, col, ch, fk, par, pcol)
        )
    if kind == "one_value":
        _, ch, fk, col, val = a
        return "SELECT %s, COUNT(*) FROM %s WHERE %s = '%s' GROUP BY %s" % (
            fk,
            ch,
            col,
            val,
            fk,
        )
    return None


def f22_c(ctx):
    t = ctx.pick([t for t in ctx.tables() if t.checks])
    if not t:
        return None
    _, lo, hi = ctx.rng.choice(t.checks)
    return "SELECT id FROM %s WHERE %s %s %s" % (
        t.name,
        lo,
        ctx.rng.choice(["<", "=", "<>"]),
        hi,
    )


def f22_d(ctx):
    ch = ctx.pick(
        [x for x in ctx.chains() if x[1].nullable or x[3].nullable]
    ) or ctx.pick(ctx.chains())
    if not ch:
        return None
    g, gfk, c, cfk, p = ch
    ag, ac = alias(g), alias(c, {alias(g)})
    ap = alias(p, {ag, ac})
    pp = preds(ctx, p, ap)
    if not pp:
        return None
    return (
        "SELECT %s.id, %s.id FROM %s %s LEFT JOIN %s %s ON %s.%s = %s.id LEFT JOIN %s %s ON %s.%s = %s.id "
        "WHERE %s OR %s.id IS NULL"
        % (
            ag,
            ap,
            g.name,
            ag,
            c.name,
            ac,
            ag,
            gfk.name,
            ac,
            p.name,
            ap,
            ac,
            cfk.name,
            ap,
            pp,
            ap,
        )
    )


def f22_e(ctx):
    cands = []
    for ch, fk, par in ctx.edges():
        for t in (par,):
            if t.checks:
                cands.append((ch, fk, par))
    e = ctx.pick(cands)
    if not e:
        return None
    ch, fk, par = e
    _, lo, hi = ctx.rng.choice(par.checks)
    dc = ctx.pick([c for c in ctx.cols(ch, ("date",))])
    if dc is None or par.col(lo).kind != "date":
        return None
    a, b = alias(ch), alias(par, {alias(ch)})
    return (
        "SELECT %s.id FROM %s %s JOIN %s %s ON %s.%s = %s.id WHERE %s.%s BETWEEN %s.%s AND %s.%s"
        % (a, ch.name, a, par.name, b, a, fk.name, b, a, dc.name, b, lo, b, hi)
    )


def f20_f(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    g = _wingroup(ctx, t)
    o = ctx.pick(ctx.cols(t, ("date", "ts", "int")))
    if not o or not g:
        return None
    fn = ctx.rng.choice(
        ["LAG(%s, 1, 0)" % n.name, "LAG(%s)" % n.name, "LEAD(%s, 1, 0)" % n.name]
    )
    return (
        "SELECT s.id, s.%s FROM (SELECT id, %s, %s OVER (PARTITION BY %s ORDER BY %s, id) AS nb FROM %s) s "
        "WHERE s.%s %s s.nb"
        % (
            n.name,
            n.name,
            fn,
            g.name,
            o.name,
            t.name,
            n.name,
            ctx.rng.choice([">", ">=", "<"]),
        )
    )


def f20_g(ctx):
    t = ctx.pick([t for t in ctx.tables() if ctx.cols(t, ("int", "money"))])
    if not t:
        return None
    n = ctx.pick(ctx.cols(t, ("int", "money")))
    g = _wingroup(ctx, t)
    o = ctx.pick(ctx.cols(t, ("date", "int", "enum")))
    if not o or not g:
        return None
    fr = ctx.rng.choice(
        [
            "",
            " RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW",
            " ROWS BETWEEN 1 PRECEDING AND CURRENT ROW",
        ]
    )
    tie = ", id" if "ROWS" in fr else ""
    return (
        "SELECT s.%s, MAX(s.r), COUNT(*) FROM (SELECT %s, SUM(%s) OVER (PARTITION BY %s ORDER BY %s%s%s) AS r "
        "FROM %s) s GROUP BY s.%s"
        % (g.name, g.name, n.name, g.name, o.name, tie, fr, t.name, g.name)
    )


TEMPLATES = {
    "F01": [f01_a, f01_b, f01_c, f01_d],
    "F02": [f02_a, f02_b],
    "F03": [f03_a, f03_b],
    "F04": [f04_a, f04_b, f04_c, f04_d, f04_e],
    "F05": [f05_a, f05_b],
    "F06": [f06_a, f06_b],
    "F07": [f07_a, f07_b, f07_c, f07_d, f07_e],
    "F08": [f08_a, f08_b, f08_c, f08_d, f08_e, f08_f],
    "F10": [f10_a, f10_b],
    "F11": [f11_a, f11_b, f11_c, f11_d, f11_e],
    "F13": [f13_a, f13_b, f13_c, f13_d],
    "F16": [f16_a, f16_b, f16_c, f16_d],
    "F17": [f17_a, f17_b, f17_c, f17_d, f17_e, f17_f],
    "F20": [f20_a, f20_b, f20_c, f20_d, f20_e, f20_f, f20_g],
    "F22": [f22_a, f22_b, f22_c, f22_d, f22_e],
}


def wrap(sql, fxdb, rng):
    """Nest a reference one level deeper (depth 1-3). Needs the fixture loaded in fxdb. The wrapper's name and its
    column names are drawn from short lists, leaving out any name of a table in the schema."""
    try:
        desc = fxdb.con.execute("DESCRIBE " + sql).fetchall()
    except Exception:
        return None
    k = len(desc)
    tables = {t.lower() for t in fxdb.schema.columns}
    q = rng.choice([w for w in WRAP_NAMES if w not in tables])
    stem = rng.choice(WRAP_STEMS)
    names = ["%s%d" % (stem, i + 1) for i in range(k)]
    types = [d[1] for d in desc]
    res = fxdb.run(sql)
    if res.status != "ok" or not res.rows:
        return None
    cols = "(%s)" % ", ".join(names)
    form = rng.choice(["count", "filter", "group", "filter"])
    if form == "count":
        j = rng.randrange(k)
        return "SELECT COUNT(*) AS n, COUNT(DISTINCT %s.%s) AS d FROM (%s) AS %s%s" % (
            q,
            names[j],
            sql,
            q,
            cols,
        )
    numeric = [
        i
        for i, t in enumerate(types)
        if t.startswith(("INTEGER", "BIGINT", "DECIMAL", "DOUBLE", "HUGEINT", "DATE"))
    ]
    if form == "filter" and numeric:
        j = rng.choice(numeric)
        vals = sorted(
            {r[j] for r in res.rows if r[j][0] == "num" or r[j][0] == "date"},
            key=lambda v: v[1],
        )
        if len(vals) < 2:
            return None
        v = vals[rng.randrange(len(vals) - 1)]
        lit = v[1] if v[0] == "num" else "DATE '%s'" % v[1]
        keep = ", ".join("%s.%s" % (q, n) for n in names)
        return "SELECT %s FROM (%s) AS %s%s WHERE %s.%s %s %s" % (
            keep,
            sql,
            q,
            cols,
            q,
            names[j],
            rng.choice([">", ">=", "<="]),
            lit,
        )
    if form == "group":
        j = rng.randrange(k)
        return (
            "WITH %s%s AS (%s) SELECT %s.%s, COUNT(*) AS n FROM %s GROUP BY %s.%s"
            % (
                q,
                cols,
                sql,
                q,
                names[j],
                q,
                q,
                names[j],
            )
        )
    return None


def draw(family, gs, fx, rng, tries=40, fxdb=None, depth_p=(0.6, 0.3, 0.1)):
    """(template name with depth, sql). depth 1 = the template as is; 2 and 3 wrap it once or twice."""
    ctx = Ctx(gs, fx, rng)
    for _ in range(tries):
        tpl = rng.choice(TEMPLATES[family])
        try:
            sql = tpl(ctx)
        except (IndexError, ValueError, AttributeError, TypeError):
            sql = None
        if not sql:
            continue
        depth = 1
        if fxdb is not None:
            r = rng.random()
            want = 1 if r < depth_p[0] else (2 if r < depth_p[0] + depth_p[1] else 3)
            while depth < want:
                w = wrap(sql, fxdb, rng)
                if not w:
                    break
                sql = w
                depth += 1
        return "%s/d%d" % (tpl.__name__, depth), sql
    return None, None
