"""Candidate databases built from what a witness program is given: the DDL, the reference and current.json.

Values are drawn per column from the reference's constants and their neighbours, CHECK bounds, enumerations, the
fixture's own values, date edges (month ends, leap days, week starts, year ends), case variants on NOCASE columns and
NULLs; rows respect primary keys, UNIQUE columns, foreign keys and column-order CHECKs, and a share of tables gets a
duplicated row to make ties, peers and duplicate groups.

Three styles of database: random_db (values from the lists above), from_fixture (a subsample of current.json with a
few edits) and small_domain_db (each column restricted to one to three values, plus NULL).
"""

import datetime
import json
import re

import rules

DAY = datetime.timedelta(days=1)


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def _parse_expr(expr):
    con = rules.connect()
    try:
        j = json.loads(
            con.execute("SELECT json_serialize_sql(?)", ["SELECT " + expr]).fetchone()[
                0
            ]
        )
    finally:
        con.close()
    if j.get("error"):
        return None
    return j["statements"][0]["node"]["select_list"][0]


def _const(n):
    """Python value of a constant node (int, Decimal string, date string, str, bool) or None."""
    if n is None:
        return None
    if n.get("class") == "CONSTANT":
        v = n["value"]
        if v.get("is_null"):
            return None
        tid = v["type"]["id"]
        if tid == "DECIMAL":
            scale = (v["type"].get("type_info") or {}).get("scale", 0)
            raw = v["value"]
            s = str(abs(raw)).rjust(scale + 1, "0")
            out = s[:-scale] + "." + s[-scale:] if scale else s
            return ("-" if raw < 0 else "") + out
        return v.get("value")
    if n.get("class") == "CAST" and n["child"].get("class") == "CONSTANT":
        return n["child"]["value"].get("value")
    return None


def _colname(n):
    if n and n.get("class") == "COLUMN_REF":
        return n["column_names"][-1]
    return None


class Space:
    """What a generator knows about each column."""

    def __init__(self, schema, query, fixture=None):
        self.schema = schema
        self.query = query
        self.fixture = fixture or {}
        self.info = {}
        nocase = set()
        for m in re.finditer(
            r"CREATE TABLE\s+(\w+)\s*\((.*?)\n\);", schema.ddl, re.DOTALL
        ):
            for line in m.group(2).splitlines():
                mm = re.match(r"\s*(\w+)\s+\w+.*COLLATE NOCASE", line)
                if mm:
                    nocase.add((m.group(1), mm.group(1)))
        for t in schema.order:
            for c in schema.columns[t]:
                self.info[(t, c)] = {
                    "type": schema.types[t][c],
                    "nullable": schema.nullable[t][c],
                    "lo": None,
                    "hi": None,
                    "enum": None,
                    "nocase": (t, c) in nocase,
                    "consts": [],
                    "fx": [],
                }
        self.le = {t: [] for t in schema.order}
        for t in schema.order:
            for text in schema.checks[t]:
                e = (
                    _parse_expr(text[len("CHECK") :].strip())
                    if text.upper().startswith("CHECK")
                    else _parse_expr(text)
                )
                if e is not None:
                    self._read_check(t, e)
        self.parents = {t: {} for t in schema.order}
        for t in schema.order:
            for cols, rt, rcols in schema.fks[t]:
                if len(cols) == 1:
                    self.parents[t][cols[0]] = rt
        self.unique = {
            t: [u for u in schema.unique[t] if len(u) == 1] for t in schema.order
        }
        for t, rows in self.fixture.items():
            for r in rows:
                for c, v in r.items():
                    if (t, c) in self.info and v is not None:
                        self.info[(t, c)]["fx"].append(v)
        self.query_cols = set()
        self._read_query(query)

    def _read_check(self, t, e):
        cls = e.get("class")
        if cls == "CONJUNCTION" and e["type"] == "CONJUNCTION_AND":
            for k in e["children"]:
                self._read_check(t, k)
        elif cls == "BETWEEN":
            c = _colname(e["input"])
            if c and (t, c) in self.info:
                self.info[(t, c)]["lo"] = _const(e["lower"])
                self.info[(t, c)]["hi"] = _const(e["upper"])
        elif cls == "COMPARISON":
            lhs, rhs = _colname(e["left"]), _colname(e["right"])
            if (
                lhs
                and rhs
                and e["type"] in ("COMPARE_LESSTHANOREQUALTO", "COMPARE_LESSTHAN")
            ):
                self.le[t].append((lhs, rhs))
            elif lhs and (t, lhs) in self.info:
                v = _const(e["right"])
                if e["type"] in ("COMPARE_GREATERTHANOREQUALTO", "COMPARE_GREATERTHAN"):
                    self.info[(t, lhs)]["lo"] = v
                elif e["type"] in ("COMPARE_LESSTHANOREQUALTO", "COMPARE_LESSTHAN"):
                    self.info[(t, lhs)]["hi"] = v
        elif cls == "OPERATOR" and e["type"] == "COMPARE_IN":
            c = _colname(e["children"][0])
            if c and (t, c) in self.info:
                self.info[(t, c)]["enum"] = [_const(k) for k in e["children"][1:]]

    def _read_query(self, sql):
        con = rules.connect()
        try:
            j = json.loads(
                con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0]
            )
        finally:
            con.close()
        if j.get("error"):
            return
        names = {}
        used_tables = {
            n.get("table_name") for n in _walk(j) if n.get("type") == "BASE_TABLE"
        }
        for t in self.schema.order:
            if t not in used_tables:
                continue
            for c in self.schema.columns[t]:
                names.setdefault(c, []).append(t)
        for n in _walk(j):
            if n.get("class") == "COLUMN_REF":
                for t in names.get(n["column_names"][-1], []):
                    self.query_cols.add((t, n["column_names"][-1]))
            pairs = []
            if n.get("class") == "COMPARISON":
                pairs = [
                    (n.get("left"), n.get("right")),
                    (n.get("right"), n.get("left")),
                ]
            elif n.get("class") == "BETWEEN":
                pairs = [(n["input"], n["lower"]), (n["input"], n["upper"])]
            elif n.get("class") == "OPERATOR" and n.get("type") in (
                "COMPARE_IN",
                "COMPARE_NOT_IN",
            ):
                pairs = [(n["children"][0], k) for k in n["children"][1:]]
            elif (
                n.get("class") == "FUNCTION"
                and n.get("function_name")
                in ("~~", "~~*", "!~~", "!~~*", "starts_with", "contains")
                and len(n["children"]) == 2
            ):
                pairs = [(n["children"][0], n["children"][1])]
            for a, b in pairs:
                c = _colname(a)
                v = _const(b)
                if c is None or v is None:
                    continue
                for t in names.get(c, []):
                    self.info[(t, c)]["consts"].append(v)


# ------------------------------------------------------------------------------------------------ values


def _is_int(typ):
    return typ in rules.INT_TYPES


def _dec_scale(typ):
    m = rules.DECTYPE_RE.match(typ)
    return int(m.group(2)) if m else None


def _num(v):
    from decimal import Decimal

    try:
        return Decimal(str(v))
    except Exception:
        return None


def _fmt_dec(d, scale):
    from decimal import ROUND_HALF_EVEN, Decimal

    q = Decimal(1).scaleb(-scale)
    d = Decimal(d).quantize(q, rounding=ROUND_HALF_EVEN)
    s = format(d, "f")
    if s.startswith("-0") and Decimal(s) == 0:
        s = s[1:]
    return s


def _clampnum(info, d):
    from decimal import Decimal

    lo, hi = _num(info["lo"]), _num(info["hi"])
    if lo is not None and d < lo:
        d = lo
    if hi is not None and d > hi:
        d = hi
    return max(Decimal(-rules.MAX_INT), min(Decimal(rules.MAX_INT), d))


def _date(s):
    try:
        return datetime.date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def date_edges(d):
    """Month end, next month start, leap days, week start, year end near d."""
    out = []
    if d is None:
        return out
    nxt = (d.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    out += [nxt - DAY, nxt, d.replace(day=1), d - DAY, d + DAY]
    for y in (d.year, d.year + 1, d.year - 1):
        if y % 4 == 0 and (y % 100 != 0 or y % 400 == 0):
            out.append(datetime.date(y, 2, 29))
        out.append(datetime.date(y, 12, 31))
        out.append(datetime.date(y, 1, 1))
    out.append(d - datetime.timedelta(days=d.weekday()))
    out.append(d - datetime.timedelta(days=(d.weekday() + 1) % 7))
    return [x for x in out if 1900 <= x.year <= 2100]


class Gen:
    def __init__(self, space, rng):
        self.s = space
        self.rng = rng
        self.pool = {}
        for key, info in space.info.items():
            self.pool[key] = self._pool(key, info)

    def _pool(self, key, info):
        typ = info["type"]
        vals = []
        if _is_int(typ) or _dec_scale(typ) is not None:
            scale = _dec_scale(typ) or 0
            base = []
            for v in info["consts"]:
                d = _num(v)
                if d is not None:
                    step = 1 if scale == 0 else _num("0.01")
                    base += [d, d - 1, d + 1] + ([d - step, d + step] if scale else [])
            for v in (info["lo"], info["hi"]):
                d = _num(v)
                if d is not None:
                    base += [d, d + 1, d - 1]
            base += [_num(x) for x in info["fx"][:12]]
            base += [0, 1]
            for d in base:
                if d is None:
                    continue
                d = _clampnum(info, d)
                vals.append(int(d) if scale == 0 else _fmt_dec(d, scale))
        elif typ == "VARCHAR":
            if info["enum"]:
                vals += [v for v in info["enum"] if v is not None]
            for v in info["consts"]:
                if isinstance(v, str):
                    vals.append(v.replace("%", "")[:32])
                    vals += [
                        v.replace("%", "").upper()[:32],
                        v.replace("%", "").lower()[:32],
                        (v.replace("%", "") + "x")[:32],
                        (v.replace("%", "") + " ")[:32],
                    ]
            vals += [str(x) for x in info["fx"][:12]]
            if info["nocase"]:
                vals += [str(x).swapcase() for x in info["fx"][:6]]
            vals += ["a", "b"]
            if info["enum"]:
                allowed = {v for v in info["enum"] if v is not None}
                if info["nocase"]:
                    vals = [
                        v for v in vals if v.lower() in {a.lower() for a in allowed}
                    ]
                else:
                    vals = [v for v in vals if v in allowed]
        elif typ in ("DATE", "TIMESTAMP"):
            ds = []
            for v in info["consts"] + [info["lo"], info["hi"]]:
                d = _date(v) if v is not None else None
                if d:
                    ds += [d, d - DAY, d + DAY]
                    ds += date_edges(d)
            ds += [_date(x) for x in info["fx"][:12]]
            lo, hi = (
                _date(info["lo"]) if info["lo"] else None,
                _date(info["hi"]) if info["hi"] else None,
            )
            for d in ds:
                if d is None:
                    continue
                if lo and d < lo:
                    d = lo
                if hi and d > hi:
                    d = hi
                if not (1900 <= d.year <= 2100):
                    continue
                vals.append(
                    d.isoformat() if typ == "DATE" else d.isoformat() + " 00:00:00"
                )
            if typ == "TIMESTAMP":
                vals += [str(x) for x in info["fx"][:6]]
        elif typ == "BOOLEAN":
            vals = [True, False]
        uniq = []
        for v in vals:
            if v not in uniq:
                uniq.append(v)
        return uniq

    def value(self, t, c):
        info = self.s.info[(t, c)]
        typ = info["type"]
        rng = self.rng
        if info["nullable"] and rng.random() < 0.15:
            return None
        pool = self.pool[(t, c)]
        if pool and rng.random() < 0.85:
            return rng.choice(pool)
        return self._random(info, typ)

    def _random(self, info, typ):
        rng = self.rng
        if _is_int(typ):
            lo = _num(info["lo"]) if info["lo"] is not None else -5
            hi = _num(info["hi"]) if info["hi"] is not None else lo + 20
            lo, hi = int(lo), int(hi)
            return rng.randint(lo, max(lo, min(hi, lo + 40)))
        sc = _dec_scale(typ)
        if sc is not None:
            lo = _num(info["lo"]) if info["lo"] is not None else _num(-50)
            hi = _num(info["hi"]) if info["hi"] is not None else lo + 200
            span = int(min(hi - lo, 1000) * 100)
            return _fmt_dec(lo + _num(rng.randint(0, max(0, span))) / 100, sc)
        if typ == "VARCHAR":
            if info["enum"]:
                return rng.choice([v for v in info["enum"] if v is not None])
            return rng.choice(["a", "b", "A", "zz", "", "ab", "x y"])
        if typ == "DATE":
            base = _date(info["lo"]) if info["lo"] else datetime.date(2024, 1, 1)
            return (base + datetime.timedelta(days=rng.randint(0, 900))).isoformat()
        if typ == "TIMESTAMP":
            d = datetime.date(2024, 1, 1) + datetime.timedelta(days=rng.randint(0, 900))
            return "%s %02d:00:00" % (d.isoformat(), rng.randint(0, 23))
        if typ == "BOOLEAN":
            return rng.random() < 0.5
        return None

    # -------------------------------------------------------------------------------------------- databases

    def random_db(self, sizes=None):
        s, rng = self.s, self.rng
        obj = {}
        ids = {}
        for t in s.schema.order:
            touched = any((t, c) in s.query_cols for c in s.schema.columns[t])
            if sizes and t in sizes:
                n = sizes[t]
            else:
                n = min(
                    rules.MAX_ROWS,
                    rng.choice(
                        [0, 1, 2, 3, 3, 4, 4, 5, 6, 6] if touched else [0, 0, 1, 2, 3]
                    ),
                )
            for c, par in s.parents[t].items():
                if not s.info[(t, c)]["nullable"] and not ids.get(par):
                    n = 0
            rows = []
            used = {c: set() for c in s.schema.columns[t]}
            for i in range(n):
                r = {}
                for c in s.schema.columns[t]:
                    if s.schema.pk[t] == [c]:
                        r[c] = i + 1 if rng.random() < 0.8 else rng.randint(1, 30)
                    elif c in s.parents[t]:
                        par = ids.get(s.parents[t][c], [])
                        if s.info[(t, c)]["nullable"] and (
                            not par or rng.random() < 0.25
                        ):
                            r[c] = None
                        elif par:
                            r[c] = rng.choice(par)
                        else:
                            r[c] = 1
                    else:
                        r[c] = self.value(t, c)
                    if [c] == s.schema.pk[t] or [c] in s.unique[t]:
                        for _ in range(20):
                            key = (
                                r[c].lower()
                                if (isinstance(r[c], str) and s.info[(t, c)]["nocase"])
                                else r[c]
                            )
                            if r[c] is None or key not in used[c]:
                                break
                            r[c] = (
                                (i + 1 + rng.randint(1, 50))
                                if [c] == s.schema.pk[t]
                                else self.value(t, c)
                            )
                        used[c].add(
                            r[c].lower()
                            if (isinstance(r[c], str) and s.info[(t, c)]["nocase"])
                            else r[c]
                        )
                self._fix_le(t, r)
                rows.append(r)
            if rows and rng.random() < 0.3:
                self._duplicate(t, rows, used)
            obj[t] = rows
            ids[t] = [r[s.schema.pk[t][0]] for r in rows] if s.schema.pk[t] else []
        return obj

    def small_domain_db(self):
        """A database whose values come from a tiny domain per column (one to three values of the column's list, plus
        NULL where the column allows it), with row counts drawn uniformly from 0 to MAX_ROWS, so duplicate values,
        ties, NULL groups and empty tables are common."""
        s, rng = self.s, self.rng
        dom = {}
        for key in sorted(s.info):
            info = s.info[key]
            vals = list(self.pool.get(key) or [])
            if vals:
                pick = rng.sample(vals, min(len(vals), rng.choice([1, 2, 2, 3])))
            else:
                pick = [self._random(info, info["type"])]
            if info["nullable"]:
                pick.append(None)
            dom[key] = pick
        obj, ids = {}, {}
        for t in s.schema.order:
            n = rng.randint(0, rules.MAX_ROWS)
            for c, par in s.parents[t].items():
                if not s.info[(t, c)]["nullable"] and not ids.get(par):
                    n = 0
            rows = []
            used = {c: set() for c in s.schema.columns[t]}
            for i in range(n):
                r = {}
                for c in s.schema.columns[t]:
                    if s.schema.pk[t] == [c]:
                        r[c] = i + 1
                    elif c in s.parents[t]:
                        opts = list(ids.get(s.parents[t][c], []))
                        if s.info[(t, c)]["nullable"]:
                            opts.append(None)
                        r[c] = rng.choice(opts) if opts else None
                    else:
                        r[c] = rng.choice(dom[(t, c)])
                    if [c] in s.unique[t]:
                        for _ in range(20):
                            key = (
                                r[c].lower()
                                if (isinstance(r[c], str) and s.info[(t, c)]["nocase"])
                                else r[c]
                            )
                            if r[c] is None or key not in used[c]:
                                break
                            r[c] = self.value(t, c)
                        used[c].add(
                            r[c].lower()
                            if (isinstance(r[c], str) and s.info[(t, c)]["nocase"])
                            else r[c]
                        )
                self._fix_le(t, r)
                rows.append(r)
            obj[t] = rows
            ids[t] = [r[s.schema.pk[t][0]] for r in rows] if s.schema.pk[t] else []
        return obj

    def _fix_le(self, t, r):
        for a, b in self.s.le[t]:
            if r.get(a) is not None and r.get(b) is not None:
                try:
                    bad = (
                        _num(r[a]) > _num(r[b])
                        if not isinstance(r[a], str) or _num(r[a]) is not None
                        else r[a] > r[b]
                    )
                except TypeError:
                    bad = str(r[a]) > str(r[b])
                if isinstance(r[a], str) and _num(r[a]) is None:
                    bad = r[a] > r[b]
                if bad:
                    r[a], r[b] = r[b], r[a]

    def _duplicate(self, t, rows, used):
        """Copy one row's non-key values onto another (ties, peers, duplicate groups)."""
        s, rng = self.s, self.rng
        if len(rows) < 2:
            return
        a, b = rng.sample(range(len(rows)), 2)
        for c in s.schema.columns[t]:
            if [c] == s.schema.pk[t] or [c] in s.unique[t]:
                continue
            if rng.random() < 0.8:
                rows[b][c] = rows[a][c]

    def from_fixture(self, edits=3):
        """A subsample of current.json (at most MAX_ROWS rows a table, foreign keys kept) with a few random edits."""
        s, rng = self.s, self.rng
        obj = {}
        kept = {}
        for t in s.schema.order:
            rows = [dict(r) for r in self.s.fixture.get(t, [])]
            ok = []
            for r in rows:
                good = True
                for c, par in s.parents[t].items():
                    if r.get(c) is not None and r[c] not in kept.get(par, set()):
                        if s.info[(t, c)]["nullable"]:
                            r[c] = None
                        else:
                            good = False
                if good:
                    ok.append(r)
            rng.shuffle(ok)
            ok = (
                ok[: rng.randint(min(len(ok), 3), min(len(ok), rules.MAX_ROWS))]
                if ok
                else []
            )
            ok.sort(key=lambda r: r.get(s.schema.pk[t][0], 0) if s.schema.pk[t] else 0)
            obj[t] = ok
            kept[t] = {r[s.schema.pk[t][0]] for r in ok} if s.schema.pk[t] else set()
        for _ in range(edits):
            self.edit(obj)
        return obj

    def edit(self, obj):
        s, rng = self.s, self.rng
        cand = [
            t
            for t in s.schema.order
            if any((t, c) in s.query_cols for c in s.schema.columns[t])
        ] or s.schema.order
        t = rng.choice(cand)
        rows = obj.get(t, [])
        kind = rng.random()
        pk = s.schema.pk[t][0] if s.schema.pk[t] else None
        if rows and kind < 0.55:
            r = rng.choice(rows)
            cols = [
                c for c in s.schema.columns[t] if c != pk and (t, c) in s.query_cols
            ] or [c for c in s.schema.columns[t] if c != pk]
            c = rng.choice(cols)
            if c in s.parents[t]:
                par = [
                    x[s.schema.pk[s.parents[t][c]][0]]
                    for x in obj.get(s.parents[t][c], [])
                ]
                r[c] = (
                    None
                    if (s.info[(t, c)]["nullable"] and (rng.random() < 0.5 or not par))
                    else (rng.choice(par) if par else r[c])
                )
            else:
                r[c] = self.value(t, c)
                self._fix_le(t, r)
        elif kind < 0.8 and len(rows) < rules.MAX_ROWS and pk:
            base = (
                dict(rng.choice(rows))
                if rows
                else {c: self.value(t, c) for c in s.schema.columns[t]}
            )
            base[pk] = max([x[pk] for x in rows] + [0]) + 1
            for c in s.schema.columns[t]:
                if [c] in s.unique[t]:
                    base[c] = self.value(t, c)
                if c in s.parents[t]:
                    par = [
                        x[s.schema.pk[s.parents[t][c]][0]]
                        for x in obj.get(s.parents[t][c], [])
                    ]
                    if base.get(c) not in par:
                        base[c] = rng.choice(par) if par else None
            rows.append(base)
            obj[t] = rows
        elif rows:
            r = rows.pop(rng.randrange(len(rows)))
            self._cascade(obj, t, r.get(pk))
        return obj

    def _cascade(self, obj, t, key):
        s = self.s
        for ct in s.schema.order:
            for c, par in s.parents[ct].items():
                if par != t:
                    continue
                keep = []
                for r in obj.get(ct, []):
                    if r.get(c) == key:
                        if s.info[(ct, c)]["nullable"]:
                            r[c] = None
                            keep.append(r)
                        else:
                            ck = s.schema.pk[ct][0] if s.schema.pk[ct] else None
                            self._cascade(obj, ct, r.get(ck))
                    else:
                        keep.append(r)
                obj[ct] = keep


# ------------------------------------------------------------------------------------------------ evaluation


class Evaluator:
    """Loads candidate databases and runs the reference and a set of queries on them.

    kills() looks at the given row order only; full_check() checks validity and differences under every load order in
    `orders`."""

    def __init__(self, schema, ref, queries, orders):
        self.schema = schema
        self.ref = ref
        self.queries = list(queries)
        self.orders = orders
        self.ordered = rules.outer_ordered(ref)
        self.db = rules.Database(schema)
        self.loads = 0
        self.runs = 0

    def close(self):
        self.db.close()

    def bind(self, obj, max_rows=rules.MAX_ROWS):
        ok, _why, bound = rules.check_object(self.schema, obj, max_rows=max_rows)
        return bound if ok else None

    def kills(self, obj, alive_idx, repair=True, rng=None):
        """Returns (valid, set of query indexes whose result differs from the reference's, ref Result)."""
        bound = self.bind(obj)
        if bound is None:
            return False, set(), None
        ok, _ = self.db.load(bound, "given")
        self.loads += 1
        if not ok:
            return False, set(), None
        ok, _why = self.db.assertions_hold()
        if not ok:
            if not repair or not self._repair(obj, rng):
                return False, set(), None
            return self.kills(obj, alive_idx, repair=False, rng=rng)
        ref = self.db.run(self.ref)
        self.runs += 1
        if ref.status != "ok":
            return False, set(), None
        out = set()
        for i in alive_idx:
            r = self.db.run(self.queries[i])
            self.runs += 1
            if not rules.results_match(ref, r, self.ordered):
                out.add(i)
        return True, out, ref

    def _repair(self, obj, rng):
        """Delete rows from tables named in failing assertions until they hold (at most 8 deletions)."""
        for _ in range(8):
            bound = self.bind(obj)
            if bound is None:
                return False
            ok, _ = self.db.load(bound, "given")
            if not ok:
                return False
            failing = None
            for name, q in self.schema.assertions:
                r = self.db.run(q)
                if not (r.status == "ok" and r.rows and r.rows[0][0] == ("bool", True)):
                    failing = q
                    break
            if failing is None:
                return True
            tabs = [
                t
                for t in reversed(self.schema.order)
                if re.search(r"\b%s\b" % re.escape(t), failing) and obj.get(t)
            ]
            if not tabs:
                return False
            t = tabs[0]
            obj[t].pop(rng.randrange(len(obj[t])) if rng else -1)
        return False

    def full_check(self, obj, alive_idx):
        """Validity over every load order, and the queries whose result differs under every order."""
        valid, _why, reference, _db, bound = rules.check_database(
            self.schema, self.ref, obj, orders=self.orders, db=self.db
        )
        if not valid:
            return False, set()
        apart = set(alive_idx)
        for o in self.orders:
            repeated = self.db.replay_reference(
                bound, o, self.ref, reference, self.ordered
            )
            for i in list(apart):
                if rules.results_match(
                    repeated, self.db.run(self.queries[i]), self.ordered
                ):
                    apart.discard(i)
        return True, apart
