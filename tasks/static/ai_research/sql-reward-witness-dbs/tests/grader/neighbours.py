"""A second way to expose wrong queries: a deterministic walk over single edits of a set of databases.

Given at most MAX_DBS valid databases, the wrong queries they already expose and the ones still to expose, every
single edit of every database is tried in a fixed order: one cell set to NULL or to one of its column's listed values
(the reference's constants and their neighbours, CHECK bounds, enumerations, date edges, case variants, fixture
values; for a foreign key, every key of the parent table), a row copied under a new key, a row removed together with
the rows that depend on it, or a new row built from the listed values. Only tables the reference reads are edited.

An edit is kept when every database stays valid under the reference's load orders and the databases expose strictly
more of the queries while still exposing everything they exposed before; the walk then starts again from the new
databases. While a database slot is free, an edited copy that exposes a query still to expose is added as a new
database instead. Unlike the search in search.py nothing here is sampled: the edits are enumerated, and the work is
bounded by a fixed number of tried edits.
"""

import json

import rules

VALUES_PER_COLUMN = 8
NEW_ROW_VARIANTS = 3


def _copy(obj):
    return json.loads(json.dumps(obj))


def _key(info, v):
    return v.lower() if isinstance(v, str) and info["nocase"] else v


def _present(sch, obj):
    """Values already in obj, by column type, in a fixed order."""
    out = {}
    for t in sch.order:
        for r in obj.get(t, []):
            for c in sch.columns[t]:
                v = r.get(c)
                vals = out.setdefault(sch.types[t][c], [])
                if v is not None and v not in vals:
                    vals.append(v)
    return out


def edits(gen, obj):
    """Single edits of obj, in a fixed order: (kind, table, row index, column, value). A cell can take NULL, one of
    its column's listed values, or a value of the same type already in another cell of the database, which makes the
    coincidences (equal values across columns, ties, duplicates) that a comparison change needs."""
    s = gen.s
    sch = s.schema
    present = _present(sch, obj)
    for t in sch.order:
        if not any((t, c) in s.query_cols for c in sch.columns[t]):
            continue
        rows = obj.get(t, [])
        pk = sch.pk[t][0] if len(sch.pk[t]) == 1 else None
        for i, r in enumerate(rows):
            for c in sch.columns[t]:
                if c == pk:
                    continue
                if c in s.parents[t]:
                    pt = s.parents[t][c]
                    ppk = sch.pk[pt][0] if len(sch.pk[pt]) == 1 else None
                    vals = [x.get(ppk) for x in obj.get(pt, [])] if ppk else []
                else:
                    vals = list(gen.pool.get((t, c)) or [])[:VALUES_PER_COLUMN]
                    for v in present.get(sch.types[t][c], [])[:VALUES_PER_COLUMN]:
                        if v not in vals:
                            vals.append(v)
                if s.info[(t, c)]["nullable"]:
                    vals = [None, *vals]
                for v in vals:
                    if r.get(c) != v or (v is None) != (r.get(c) is None):
                        yield ("set", t, i, c, v)
            if pk is not None and len(rows) < rules.MAX_ROWS:
                yield ("copy", t, i, None, None)
            yield ("drop", t, i, None, None)
        if pk is not None and len(rows) < rules.MAX_ROWS:
            for j in range(NEW_ROW_VARIANTS):
                yield ("new", t, j, None, None)


def apply(gen, obj, edit):
    """The edited copy of obj, or None when the edit cannot keep keys distinct."""
    kind, t, i, c, v = edit
    s = gen.s
    sch = s.schema
    new = _copy(obj)
    rows = new.setdefault(t, [])
    pk = sch.pk[t][0] if len(sch.pk[t]) == 1 else None
    if kind == "set":
        rows[i][c] = v
        return new
    if kind == "drop":
        r = rows.pop(i)
        gen._cascade(new, t, r.get(pk))
        return new
    if kind == "copy":
        row = dict(rows[i])
    else:
        row = {}
        for col in sch.columns[t]:
            if col in s.parents[t]:
                pt = s.parents[t][col]
                ppk = sch.pk[pt][0] if len(sch.pk[pt]) == 1 else None
                keys = [x.get(ppk) for x in new.get(pt, [])] if ppk else []
                row[col] = keys[i % len(keys)] if keys else None
            else:
                vals = list(gen.pool.get((t, col)) or [])
                row[col] = vals[i % len(vals)] if vals else None
    row[pk] = max([x[pk] for x in rows if isinstance(x.get(pk), int)] + [0]) + 1
    for u in sch.unique[t]:
        if len(u) != 1 or u[0] == pk:
            continue
        col = u[0]
        info = s.info[(t, col)]
        taken = {_key(info, x.get(col)) for x in rows if x.get(col) is not None}
        if row.get(col) is None or _key(info, row[col]) not in taken:
            continue
        free = [
            x
            for x in gen.pool.get((t, col)) or []
            if x is not None and _key(info, x) not in taken
        ]
        if free:
            row[col] = free[0]
        elif info["nullable"]:
            row[col] = None
        else:
            return None
    rows.append(row)
    return new


def extend(gen, ev, dbs, cover, targets, budget):
    """Walk single edits of dbs (valid databases, each with the set of target indexes it exposes under every load
    order, in cover) toward exposing every index in targets. Returns (dbs, cover, edits tried)."""
    dbs, cover = list(dbs), [set(x) for x in cover]
    tried = 0
    while tried < budget:
        left = set(targets) - set().union(*cover)
        if not left:
            break
        improved = False
        for i in range(len(dbs)):
            for e in edits(gen, dbs[i]):
                tried += 1
                if tried > budget:
                    return dbs, cover, tried - 1
                new = apply(gen, dbs[i], e)
                if new is None:
                    continue
                valid, ks, _ = ev.kills(new, sorted(left), repair=False)
                if not valid or not ks:
                    continue
                if len(dbs) < rules.MAX_DBS:
                    ok, apart = ev.full_check(new, sorted(ks))
                    if ok and apart & left:
                        dbs.append(new)
                        cover.append(apart)
                        improved = True
                        break
                    continue
                others = set().union(*(cover[j] for j in range(len(dbs)) if j != i))
                need = cover[i] - others
                ok, apart = ev.full_check(new, sorted(need | ks))
                if ok and need <= apart and (apart - others) & left:
                    dbs[i] = new
                    cover[i] = apart
                    improved = True
                    break
            if improved:
                break
        if not improved:
            break
    return dbs, cover, tried
