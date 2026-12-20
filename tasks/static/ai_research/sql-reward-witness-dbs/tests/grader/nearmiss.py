"""Hand-written near-miss queries: for a reference, the other ways an analyst answering the same question often writes
it, each of which gives the reference's answer on most data and a different answer on particular data.

These are whole-construct rewrites, written separately from the single edits in sqlast.py (which change one operator,
constant, keyword or clause in place); a rewrite that sqlast.py also produces is attributed to the edits by the case
builder, so the two sources do not overlap.

  semi_join       EXISTS (correlated) or IN (subquery) written as an inner join, with or without DISTINCT: duplicate
                  matches repeat rows, and DISTINCT merges equal outer rows;
  anti_join       NOT EXISTS or NOT IN written as LEFT JOIN ... WHERE <column> IS NULL: a NULL in the tested column,
                  in the subquery's column or in the probe value goes the other way;
  antijoin_notin  LEFT JOIN ... WHERE <right column> IS NULL written as NOT IN: a NULL key on the right empties it;
  outer_or_null   a filter on the right side of a LEFT JOIN moved between ON and "WHERE filter OR <right key> IS
                  NULL": a left row whose matches all fail the filter is dropped or kept;
  quant_exists    x op ALL (subquery) written as NOT EXISTS (... WHERE x op' c): NULLs among c or a NULL x differ;
  count_nullable  EXISTS, NOT EXISTS and COUNT(*) subqueries counted over a nullable column;
  agg_nulls       COUNT(c) written as a SUM of ones (NULL on empty input), AVG(c) and SUM(c) over COALESCE(c, 0);
  case_negated    CASE WHEN c THEN x ELSE y END written as CASE WHEN (not c) THEN y ELSE x END: a NULL condition takes
                  the other branch;
  case_collapse   the last WHEN of a CASE folded into its ELSE: rows that meet no WHEN take that branch;
  empty_input     a whole-table aggregate written with GROUP BY on its filtered key, with HAVING COUNT(*) > 0, or (for a
                  lone MIN or MAX) as ORDER BY ... LIMIT 1: empty input gives no row instead of one;
  distinct_null   COUNT(DISTINCT c) with NULLs mapped to a stand-in value;
  setop_in        EXCEPT and INTERSECT written as DISTINCT with NOT IN or IN: NULLs compare differently;
  window_corr     window aggregates, LAG / LEAD and FIRST_VALUE written as correlated subqueries over the same table:
                  NULL partition or order keys, peers, and NULL values behind a LAG default differ; a SUM over a
                  two-row frame written as the value plus its LAG or LEAD;
  limit_ties      ORDER BY ... LIMIT n written as "fewer than n rows sort ahead of it": ties at the cut are all kept;
  text_case       equality on a case-sensitive text column written with ILIKE, or on a case-insensitive one with LIKE;
  ts_day          a timestamp compared at day resolution;
  range_between   a half-open range written with BETWEEN;
  or_grouping     (a OR b) AND c written without the parentheses.
"""

import copy
import re

import sqlast
from sqlast import (
    cmp,
    colref,
    conj,
    const_int,
    const_null,
    func,
    get,
    op,
    replaced,
    walk,
)

AGGS = ("count_star", "count", "sum", "avg", "min", "max")
NEG = {
    "COMPARE_LESSTHAN": "COMPARE_GREATERTHANOREQUALTO",
    "COMPARE_LESSTHANOREQUALTO": "COMPARE_GREATERTHAN",
    "COMPARE_GREATERTHAN": "COMPARE_LESSTHANOREQUALTO",
    "COMPARE_GREATERTHANOREQUALTO": "COMPARE_LESSTHAN",
    "COMPARE_EQUAL": "COMPARE_NOTEQUAL",
    "COMPARE_NOTEQUAL": "COMPARE_EQUAL",
}
LOWER = ("COMPARE_GREATERTHAN", "COMPARE_GREATERTHANOREQUALTO")
UPPER = ("COMPARE_LESSTHAN", "COMPARE_LESSTHANOREQUALTO")
FRESH = ("zz", "zy", "zx", "zw")
NULLABLE_TESTS = 2

_PARSED = {}


def _parsed(sql):
    if sql not in _PARSED:
        _PARSED[sql] = sqlast.parse(sql)["statements"][0]["node"]
    return copy.deepcopy(_PARSED[sql])


def _fill(e, parts):
    if isinstance(e, dict):
        if (
            e.get("class") == "COLUMN_REF"
            and len(e["column_names"]) == 1
            and e["column_names"][0] in parts
        ):
            return copy.deepcopy(parts[e["column_names"][0]])
        return {k: _fill(v, parts) for k, v in e.items()}
    if isinstance(e, list):
        return [_fill(x, parts) for x in e]
    return e


def _expr(text, **parts):
    """The expression of `SELECT text`, with each column reference named like a key of parts replaced by that node."""
    return _fill(_parsed("SELECT " + text)["select_list"][0], parts)


def _base(table, alias):
    ft = _parsed("SELECT 1 FROM t0 AS a0")["from_table"]
    ft["table_name"] = table
    ft["alias"] = alias
    return ft


def _body(table, alias, select_list, where, modifiers=()):
    node = _parsed("SELECT 1 FROM t0 AS a0")
    node["from_table"] = _base(table, alias)
    node["select_list"] = select_list
    node["where_clause"] = where
    node["modifiers"] = list(modifiers)
    return node


def _scalar(node, alias=""):
    e = _expr("(SELECT 1)")
    e["subquery"]["node"] = node
    e["alias"] = alias
    return e


def _join(left, right, condition, join_type):
    j = _parsed("SELECT 1 FROM t0 AS a0 JOIN t1 AS a1 ON TRUE")["from_table"]
    j["left"], j["right"], j["condition"], j["join_type"] = (
        left,
        right,
        condition,
        join_type,
    )
    return j


def _order_limit(key, direction, n=None):
    sql = "SELECT 1 FROM t0 ORDER BY p_k %s NULLS LAST" % direction
    if n is not None:
        sql += " LIMIT %d" % n
    return _fill(_parsed(sql)["modifiers"], {"p_k": key})


DISTINCT = {"type": "DISTINCT_MODIFIER", "distinct_on_targets": []}


# ------------------------------------------------------------------------------------------------- scopes


def _walk_scope(o, path=()):
    """(path, dict) for every dict of o in the same query scope: subquery bodies are left out, a subquery's probe
    expression (the x of x IN (...)) is kept."""
    if isinstance(o, dict):
        yield path, o
        if o.get("class") == "SUBQUERY":
            if o.get("child") is not None:
                yield from _walk_scope(o["child"], path + ("child",))
            return
        for k, v in o.items():
            yield from _walk_scope(v, path + (k,))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from _walk_scope(v, path + (i,))


def _has_subquery(e):
    return any(n.get("class") == "SUBQUERY" for _, n in walk(e))


def _conjuncts(w):
    if w is None:
        return []
    if w.get("class") == "CONJUNCTION" and w["type"] == "CONJUNCTION_AND":
        return list(w["children"])
    return [w]


def _and(parts):
    parts = [x for x in parts if x is not None]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else conj("CONJUNCTION_AND", parts)


def _tables_of(ft, schema):
    """[(qualifier, table)] for the base tables of a FROM clause through its joins, or None when it reads anything
    else (a derived table, a CTE)."""
    if ft is None:
        return None
    if ft.get("type") == "BASE_TABLE":
        t = ft["table_name"]
        return [(ft.get("alias") or t, t)] if t in schema.columns else None
    if ft.get("type") == "JOIN" and ft.get("ref_type", "REGULAR") == "REGULAR":
        a, b = _tables_of(ft["left"], schema), _tables_of(ft["right"], schema)
        return None if a is None or b is None else a + b
    return None


def _single(select, schema):
    ts = _tables_of(select.get("from_table"), schema)
    return ts[0] if ts and len(ts) == 1 else None


def _qualify(e, tables, schema):
    """Qualify, in place, the unqualified column references of e (in its own scope) that belong to exactly one of
    tables."""
    owner = {}
    for q, t in tables:
        for c in schema.columns[t]:
            owner.setdefault(c, []).append(q)
    for _, n in list(_walk_scope(e)):
        if n.get("class") == "COLUMN_REF" and len(n["column_names"]) == 1:
            qs = owner.get(n["column_names"][0])
            if qs and len(qs) == 1:
                n["column_names"] = [qs[0], n["column_names"][0]]
    return e


def _qualify_select(select, tables, schema):
    for key in ("select_list", "where_clause", "group_expressions", "having"):
        if select.get(key) is not None:
            _qualify(select[key], tables, schema)
    for m in select.get("modifiers") or []:
        if m["type"] == "ORDER_MODIFIER":
            _qualify(m["orders"], tables, schema)
    for _, n in walk(select.get("from_table")):
        if n.get("type") == "JOIN" and n.get("condition") is not None:
            _qualify(n["condition"], tables, schema)


def _requalify(e, old, cols, new):
    """A copy of e with its references to one table moved to qualifier new: those qualified with a name in old and
    the unqualified ones naming a column in cols. None when e holds a subquery."""
    if e is None:
        return None
    if _has_subquery(e):
        return None
    e = copy.deepcopy(e)
    for _, n in list(walk(e)):
        if n.get("class") == "COLUMN_REF":
            names = n["column_names"]
            if len(names) == 2 and names[0] in old:
                n["column_names"] = [new, names[1]]
            elif len(names) == 1 and names[0] in cols:
                n["column_names"] = [new, names[0]]
    return e


def _outer(e, q, cols):
    """A copy of e with its unqualified references to columns in cols qualified with q (for use inside a subquery)."""
    e = copy.deepcopy(e)
    for _, n in list(_walk_scope(e)):
        if (
            n.get("class") == "COLUMN_REF"
            and len(n["column_names"]) == 1
            and n["column_names"][0] in cols
        ):
            n["column_names"] = [q, n["column_names"][0]]
    return e


def _simple_body(node, schema):
    """(qualifier, table) of a subquery body that reads one base table with no grouping or modifiers, else None."""
    if not node or node.get("type") != "SELECT_NODE":
        return None
    ft = node.get("from_table") or {}
    if ft.get("type") != "BASE_TABLE" or ft["table_name"] not in schema.columns:
        return None
    if (
        node.get("group_expressions")
        or node.get("having") is not None
        or node.get("modifiers")
        or (node.get("cte_map") or {}).get("map")
    ):
        return None
    return ft.get("alias") or ft["table_name"], ft["table_name"]


def _nullable_columns(schema, table, avoid=()):
    pk = set(schema.pk.get(table) or [])
    return [
        c
        for c in schema.columns[table]
        if schema.nullable[table].get(c) and c not in pk and c not in avoid
    ][:NULLABLE_TESTS]


def _names_in(e):
    return {n["column_names"][-1] for _, n in walk(e) if n.get("class") == "COLUMN_REF"}


def _is_agg(e):
    return e.get("class") == "FUNCTION" and e["function_name"] in AGGS


class _Ctx:
    def __init__(self, tree, schema):
        self.schema = schema
        self.resolver = sqlast.Resolver(tree, schema)
        self.nocase = _nocase_columns(schema.ddl)
        self.used = set()
        for _, n in walk(tree):
            if n.get("type") == "BASE_TABLE":
                self.used.add(n["table_name"])
                if n.get("alias"):
                    self.used.add(n["alias"])
        self.fresh = next((a for a in FRESH if a not in self.used), "zz_nm")

    def column(self, node):
        """(table, column, type) of a column reference, when it can be resolved."""
        if node.get("class") != "COLUMN_REF":
            return None
        _alias, t = self.resolver.table_of(node["column_names"])
        c = node["column_names"][-1]
        if t is None or c not in self.schema.types.get(t, {}):
            return None
        return t, c, self.schema.types[t][c]


def _nocase_columns(ddl):
    out, table = set(), None
    for line in ddl.splitlines():
        m = re.match(r"\s*CREATE TABLE\s+(\w+)", line, re.IGNORECASE)
        if m:
            table = m.group(1)
            continue
        m = re.match(r"\s*(\w+)\s+VARCHAR\s+COLLATE\s+NOCASE\b", line, re.IGNORECASE)
        if m and table:
            out.add((table, m.group(1)))
    return out


def _selects(tree):
    """(path, SELECT_NODE) for every SELECT_NODE that is not the body of an EXISTS or NOT EXISTS subquery."""
    for p, n in list(walk(tree)):
        if n.get("type") == "SELECT_NODE" and not sqlast._is_exists_body(tree, p):
            yield p, n


# ------------------------------------------------------------------------------------------------- rewrites


def _joins(tree, ctx):
    """semi_join and anti_join."""
    schema, z = ctx.schema, ctx.fresh
    for p, sel in _selects(tree):
        outer = _tables_of(sel.get("from_table"), schema)
        if not outer or sel.get("where_clause") is None:
            continue
        conjs = _conjuncts(sel["where_clause"])
        for i, c in enumerate(conjs):
            sq, neg = c, False
            if (
                c.get("class") == "OPERATOR"
                and c["type"] == "OPERATOR_NOT"
                and c["children"][0].get("class") == "SUBQUERY"
            ):
                sq, neg = c["children"][0], True
            if sq.get("class") != "SUBQUERY":
                continue
            st = sq["subquery_type"]
            if neg and st == "EXISTS":
                st, neg = "NOT_EXISTS", False
            if st == "ANY" and sq.get("comparison_type") != "COMPARE_EQUAL":
                continue
            if st not in ("EXISTS", "NOT_EXISTS", "ANY") or (neg and st != "ANY"):
                continue
            info = _simple_body(sq["subquery"]["node"], schema)
            if not info:
                continue
            qb, u = info
            body = sq["subquery"]["node"]
            cols = schema.columns[u]
            parts, lhs = [], None
            if st == "ANY":
                lhs = _requalify(body["select_list"][0], {qb}, cols, z)
                if lhs is None:
                    continue
                lhs["alias"] = ""
                parts.append(
                    cmp(
                        "COMPARE_EQUAL",
                        lhs,
                        _qualify(copy.deepcopy(sq["child"]), outer, schema),
                    )
                )
            if body.get("where_clause") is not None:
                w = _requalify(body["where_clause"], {qb}, cols, z)
                if w is None:
                    continue
                parts.append(_qualify(w, outer, schema))
            cond = _and(parts)
            if cond is None:
                continue
            rest = [x for j, x in enumerate(conjs) if j != i]
            if st == "EXISTS" or (st == "ANY" and not neg):
                kind = "semi_join" if st == "EXISTS" else "in_join"
                for distinct in (False, True):
                    yield (
                        kind + ("_distinct" if distinct else ""),
                        _joined(
                            tree, p, outer, rest, u, z, cond, "INNER", distinct, schema
                        ),
                    )
                continue
            tests = []
            if lhs is not None and lhs.get("class") == "COLUMN_REF":
                tests.append(lhs)
            used = _names_in(cond) if st == "NOT_EXISTS" else set()
            tests += [colref(z, col) for col in _nullable_columns(schema, u, used)]
            for t in tests:
                yield (
                    "anti_join" if st == "NOT_EXISTS" else "anti_join_notin",
                    _joined(
                        tree,
                        p,
                        outer,
                        rest + [op("OPERATOR_IS_NULL", copy.deepcopy(t))],
                        u,
                        z,
                        cond,
                        "LEFT",
                        False,
                        schema,
                    ),
                )


def _joined(
    tree, p, outer, where_parts, table, alias, cond, join_type, distinct, schema
):
    new = copy.deepcopy(tree)
    sel = get(new, p)
    sel["where_clause"] = None
    _qualify_select(sel, outer, schema)
    wh = _and([copy.deepcopy(x) for x in where_parts])
    if wh is not None:
        _qualify(wh, outer, schema)
    sel["where_clause"] = wh
    sel["from_table"] = _join(
        sel["from_table"], _base(table, alias), copy.deepcopy(cond), join_type
    )
    mods = sel.get("modifiers") or []
    if distinct and not any(m["type"] == "DISTINCT_MODIFIER" for m in mods):
        sel["modifiers"] = mods + [dict(DISTINCT)]
    return new


def _count_nullable(tree, ctx):
    schema = ctx.schema
    for p, n in list(walk(tree)):
        if n.get("class") != "SUBQUERY":
            continue
        st = n["subquery_type"]
        body = n["subquery"]["node"]
        info = _simple_body(body, schema)
        if not info:
            continue
        qb, u = info
        if st == "SCALAR":
            sl = body.get("select_list") or []
            if (
                len(sl) != 1
                or sl[0].get("class") != "FUNCTION"
                or sl[0]["function_name"] != "count_star"
            ):
                continue
        elif st not in ("EXISTS", "NOT_EXISTS"):
            continue
        used = _names_in(body.get("where_clause") or {})
        for col in _nullable_columns(schema, u, used):
            cnt = func("count", [colref(qb, col)])
            if st == "SCALAR":
                cnt["alias"] = body["select_list"][0].get("alias", "")
                yield (
                    "count_nullable",
                    sqlast.edited(
                        tree,
                        p + ("subquery", "node", "select_list"),
                        lambda x, cnt=cnt: x.__setitem__(0, cnt),
                    ),
                )
                continue
            b2 = copy.deepcopy(body)
            b2["select_list"] = [cnt]
            yield (
                "count_nullable",
                replaced(
                    tree,
                    p,
                    cmp(
                        "COMPARE_GREATERTHAN" if st == "EXISTS" else "COMPARE_EQUAL",
                        _scalar(b2),
                        const_int(0),
                    ),
                ),
            )


def _case_negated(tree, ctx):
    for p, n in list(walk(tree)):
        if n.get("class") != "CASE" or len(n.get("case_checks") or []) != 1:
            continue
        cc = n["case_checks"][0]
        when = cc["when_expr"]
        wp = p + ("case_checks", 0, "when_expr")
        if when.get("class") == "COMPARISON" and when["type"] in NEG:
            if ctx.resolver.nn(when["left"], wp + ("left",)) and ctx.resolver.nn(
                when["right"], wp + ("right",)
            ):
                continue
            new_when = dict(copy.deepcopy(when), type=NEG[when["type"]])
        elif when.get("class") == "CONJUNCTION" or (
            when.get("class") == "COLUMN_REF" and not ctx.resolver.nn(when, wp)
        ):
            new_when = op("OPERATOR_NOT", copy.deepcopy(when))
        else:
            continue
        els = n.get("else_expr") or const_null()
        new = dict(
            copy.deepcopy(n),
            case_checks=[{"when_expr": new_when, "then_expr": copy.deepcopy(els)}],
            else_expr=copy.deepcopy(cc["then_expr"]),
        )
        yield "case_negated", replaced(tree, p, new)


def _empty_input(tree, ctx):
    for p, sel in _selects(tree):
        if sel.get("group_expressions") or sel.get("having") is not None:
            continue
        sl = sel.get("select_list") or []
        if not any(_is_agg(e) for e in sl):
            continue
        if any(n.get("class") == "WINDOW" for e in sl for _, n in _walk_scope(e)):
            continue
        for c in _conjuncts(sel.get("where_clause")):
            if c.get("class") == "COMPARISON" and c["type"] == "COMPARE_EQUAL":
                sides = (c["left"], c["right"])
                cols = [s for s in sides if s.get("class") == "COLUMN_REF"]
                if len(cols) == 1 and not _has_subquery(c):
                    yield (
                        "group_by_key",
                        sqlast.edited(
                            tree,
                            p,
                            lambda x, k=cols[0]: x.__setitem__(
                                "group_expressions", [copy.deepcopy(k)]
                            ),
                        ),
                    )
                    break
        yield (
            "having_nonempty",
            sqlast.edited(
                tree,
                p,
                lambda x: x.__setitem__(
                    "having",
                    cmp("COMPARE_GREATERTHAN", func("count_star", []), const_int(0)),
                ),
            ),
        )
        e = sl[0]
        if (
            len(sl) == 1
            and e.get("class") == "FUNCTION"
            and e["function_name"] in ("min", "max")
            and not e.get("distinct")
            and len(e["children"]) == 1
            and e["children"][0].get("class") == "COLUMN_REF"
            and not sel.get("modifiers")
        ):
            key = dict(copy.deepcopy(e["children"][0]), alias=e.get("alias", ""))

            def top(x, key=key, fn=e["function_name"]):
                x["select_list"] = [key]
                x["modifiers"] = _order_limit(
                    dict(key, alias=""), "DESC" if fn == "max" else "ASC", 1
                )

            yield "top_row", sqlast.edited(tree, p, top)


def _sentinel(typ):
    if typ.startswith("DECIMAL") or typ in ("INTEGER", "BIGINT", "SMALLINT", "TINYINT"):
        return const_int(-1)
    if typ == "VARCHAR":
        return _expr("'~'")
    if typ == "DATE":
        return _expr("DATE '1900-01-01'")
    if typ == "TIMESTAMP":
        return _expr("TIMESTAMP '1900-01-01 00:00:00'")
    if typ == "BOOLEAN":
        return _expr("FALSE")
    return None


def _distinct_null(tree, ctx):
    for p, n in list(walk(tree)):
        if not (
            n.get("class") == "FUNCTION"
            and n["function_name"] == "count"
            and n.get("distinct")
            and len(n["children"]) == 1
        ):
            continue
        ch = n["children"][0]
        info = ctx.column(ch)
        if not info or ctx.resolver.nn(ch, p + ("children", 0)):
            continue
        s = _sentinel(info[2])
        if s is None:
            continue
        yield (
            "distinct_null",
            sqlast.edited(
                tree,
                p + ("children",),
                lambda x, ch=ch, s=s: x.__setitem__(
                    0, op("OPERATOR_COALESCE", copy.deepcopy(ch), s)
                ),
            ),
        )


def _setop_in(tree, ctx):
    for p, n in list(walk(tree)):
        if (
            n.get("type") != "SET_OPERATION_NODE"
            or n.get("setop_type") not in ("EXCEPT", "INTERSECT")
            or n.get("setop_all")
            or n.get("modifiers")
        ):
            continue
        kids = n.get("children") or [n.get("left"), n.get("right")]
        if len(kids) != 2:
            continue
        left, right = kids
        if not (
            left
            and right
            and left.get("type") == "SELECT_NODE"
            and right.get("type") == "SELECT_NODE"
            and len(left.get("select_list") or []) == 1
            and len(right.get("select_list") or []) == 1
            and not left.get("modifiers")
            and not left.get("group_expressions")
            and left.get("having") is None
        ):
            continue
        if any(
            n2.get("class") == "WINDOW" or _is_agg(n2)
            for _, n2 in _walk_scope(left["select_list"])
        ):
            continue
        new = copy.deepcopy(left)
        probe = dict(copy.deepcopy(left["select_list"][0]), alias="")
        sub = _expr("p_x IN (SELECT 1)", p_x=probe)
        sub["subquery"]["node"] = copy.deepcopy(right)
        cond = sub if n["setop_type"] == "INTERSECT" else op("OPERATOR_NOT", sub)
        new["where_clause"] = _and(_conjuncts(new.get("where_clause")) + [cond])
        new["modifiers"] = [dict(DISTINCT)]
        yield "setop_in", replaced(tree, p, new)


def _window_corr(tree, ctx):
    schema, z = ctx.schema, ctx.fresh
    for p, sel in _selects(tree):
        info = _single(sel, schema)
        if not info or sel.get("group_expressions"):
            continue
        qo, t = info
        cols = schema.columns[t]
        wz = None
        if sel.get("where_clause") is not None:
            wz = _requalify(sel["where_clause"], {qo}, cols, z)
            if wz is None:
                continue
        for k, item in enumerate(sel.get("select_list") or []):
            for q, w in list(_walk_scope(item)):
                if w.get("class") != "WINDOW":
                    continue
                new = _window_expr(w, qo, t, cols, z, wz)
                if new is not None:
                    yield new[0], replaced(tree, p + ("select_list", k) + q, new[1])


def _lex(keys, z, qo, cols, after):
    """z's row sorts before (after=False) or after (after=True) the outer row under the ORDER BY keys, as a
    comparison of the keys one by one (NULL keys compare to nothing)."""
    ors = []
    for i, o in enumerate(keys):
        e = o["expression"]
        down = (o["type"] == "DESCENDING") != after
        parts = [
            cmp(
                "COMPARE_EQUAL",
                _requalify(k["expression"], {qo}, cols, z),
                _outer(k["expression"], qo, cols),
            )
            for k in keys[:i]
        ]
        parts.append(
            cmp(
                "COMPARE_GREATERTHAN" if down else "COMPARE_LESSTHAN",
                _requalify(e, {qo}, cols, z),
                _outer(e, qo, cols),
            )
        )
        ors.append(_and(parts))
    return ors[0] if len(ors) == 1 else conj("CONJUNCTION_OR", ors)


def _sorted_by(keys, z, qo, cols, reverse):
    """ORDER BY over z's columns with the window's keys (directions reversed when reverse), LIMIT 1."""
    mods = _parsed("SELECT 1 FROM t0 ORDER BY 1 LIMIT 1")["modifiers"]
    orders = []
    for o in keys:
        d = o["type"] if o["type"] != "ORDER_DEFAULT" else "ASCENDING"
        if reverse:
            d = "DESCENDING" if d == "ASCENDING" else "ASCENDING"
        orders.append(
            {
                "type": d,
                "null_order": o["null_order"],
                "expression": _requalify(o["expression"], {qo}, cols, z),
            }
        )
    for m in mods:
        if m["type"] == "ORDER_MODIFIER":
            m["orders"] = orders
    return mods


def _window_expr(w, qo, t, cols, z, wz):
    fn, orders = w.get("function_name"), w.get("orders") or []
    parts = w.get("partitions") or []
    if any(x.get("class") != "COLUMN_REF" for x in parts):
        return None
    if any(o["expression"].get("class") != "COLUMN_REF" for o in orders):
        return None
    if w.get("filter_expr") is not None or w.get("ignore_nulls"):
        return None
    if w.get("exclude_clause") not in (None, "NO_OTHER"):
        return None
    conds = [
        cmp("COMPARE_EQUAL", _requalify(x, {qo}, cols, z), _outer(x, qo, cols))
        for x in parts
    ]
    asc = bool(orders) and orders[0]["type"] != "DESCENDING"
    key = orders[0]["expression"] if orders else None
    start, end = w.get("start"), w.get("end")
    if w.get("type") == "WINDOW_AGGREGATE" and fn in AGGS and not w.get("distinct"):
        args = [_requalify(a, {qo}, cols, z) for a in w.get("children") or []]
        if any(a is None for a in args):
            return None
        if start == "UNBOUNDED_PRECEDING" and end in (
            ("CURRENT_ROW_RANGE", "CURRENT_ROW_ROWS")
            if orders
            else ("CURRENT_ROW_RANGE", "UNBOUNDED_FOLLOWING")
        ):
            # the running aggregate up to the current sort key, the tiebreak keys left out
            if orders:
                conds.append(
                    cmp(
                        "COMPARE_LESSTHANOREQUALTO"
                        if asc
                        else "COMPARE_GREATERTHANOREQUALTO",
                        _requalify(key, {qo}, cols, z),
                        _outer(key, qo, cols),
                    )
                )
        elif (
            start == "EXPR_PRECEDING_RANGE"
            and end == "CURRENT_ROW_RANGE"
            and len(orders) == 1
            and (w.get("start_expr") or {}).get("class") == "CONSTANT"
        ):
            k = w["start_expr"]
            zk, ok = _requalify(key, {qo}, cols, z), _outer(key, qo, cols)
            if asc:
                conds += [
                    cmp("COMPARE_LESSTHANOREQUALTO", zk, ok),
                    cmp(
                        "COMPARE_GREATERTHANOREQUALTO",
                        copy.deepcopy(zk),
                        _expr("p_a - p_b", p_a=ok, p_b=k),
                    ),
                ]
            else:
                conds += [
                    cmp("COMPARE_GREATERTHANOREQUALTO", zk, ok),
                    cmp(
                        "COMPARE_LESSTHANOREQUALTO",
                        copy.deepcopy(zk),
                        _expr("p_a + p_b", p_a=ok, p_b=k),
                    ),
                ]
        elif (
            fn == "sum"
            and len(w.get("children") or []) == 1
            and orders
            and (
                (start == "EXPR_PRECEDING_ROWS" and end == "CURRENT_ROW_ROWS")
                or (start == "CURRENT_ROW_ROWS" and end == "EXPR_FOLLOWING_ROWS")
            )
        ):
            # a two-row frame written as the value plus its neighbour
            k = (
                w.get("start_expr")
                if start == "EXPR_PRECEDING_ROWS"
                else w.get("end_expr")
            )
            if not (
                k and k.get("class") == "CONSTANT" and k["value"].get("value") == 1
            ):
                return None
            nb = _expr(
                ("LAG" if start == "EXPR_PRECEDING_ROWS" else "LEAD") + "(p_a) OVER ()",
                p_a=w["children"][0],
            )
            nb["partitions"] = copy.deepcopy(parts)
            nb["orders"] = copy.deepcopy(orders)
            e = _expr("p_a + COALESCE(p_b, 0)", p_a=w["children"][0], p_b=nb)
            e["alias"] = w.get("alias", "")
            return "frame_lag", e
        else:
            return None
        return "window_corr", _scalar(
            _body(t, z, [func(fn, args)], _and(conds + [wz])), w.get("alias", "")
        )
    if fn in ("lag", "lead") and orders and w.get("children"):
        off = w.get("offset_expr")
        if off is not None and not (
            off.get("class") == "CONSTANT" and off["value"].get("value") == 1
        ):
            return None
        arg = _requalify(w["children"][0], {qo}, cols, z)
        if arg is None:
            return None
        conds.append(_lex(orders, z, qo, cols, after=fn == "lead"))
        body = _body(
            t,
            z,
            [arg],
            _and(conds + [wz]),
            _sorted_by(orders, z, qo, cols, reverse=fn == "lag"),
        )
        e = _scalar(body)
        if w.get("default_expr") is not None:
            e = op("OPERATOR_COALESCE", e, _outer(w["default_expr"], qo, cols))
        e["alias"] = w.get("alias", "")
        return "lag_corr", e
    if (
        fn == "first_value"
        and orders
        and w.get("children")
        and start == "UNBOUNDED_PRECEDING"
        and end in ("CURRENT_ROW_RANGE", "CURRENT_ROW_ROWS", "UNBOUNDED_FOLLOWING")
    ):
        arg = _requalify(w["children"][0], {qo}, cols, z)
        if arg is None:
            return None
        body = _body(
            t,
            z,
            [arg],
            _and(conds + [wz]),
            _sorted_by(orders, z, qo, cols, reverse=False),
        )
        return "first_value_corr", _scalar(body, w.get("alias", ""))
    return None


def _limit_ties(tree, ctx):
    schema, z = ctx.schema, ctx.fresh
    for p, sel in _selects(tree):
        info = _single(sel, schema)
        mods = sel.get("modifiers") or []
        if not info or sel.get("group_expressions") or sel.get("having") is not None:
            continue
        order = [m for m in mods if m["type"] == "ORDER_MODIFIER"]
        lim = [m for m in mods if m["type"] == "LIMIT_MODIFIER"]
        if len(order) != 1 or len(lim) != 1 or len(mods) != 2:
            continue
        lim = lim[0]
        n = lim.get("limit")
        if lim.get("offset") is not None or not (
            n
            and n.get("class") == "CONSTANT"
            and isinstance(n["value"].get("value"), int)
        ):
            continue
        orders = order[0]["orders"]
        if len(orders) < 2 or orders[0]["expression"].get("class") != "COLUMN_REF":
            continue
        if any(
            n2.get("class") == "WINDOW" or _is_agg(n2)
            for _, n2 in _walk_scope(sel["select_list"])
        ):
            continue
        qo, t = info
        cols = schema.columns[t]
        wz = _requalify(sel.get("where_clause"), {qo}, cols, z)
        if sel.get("where_clause") is not None and wz is None:
            continue
        key = orders[0]["expression"]
        ahead = cmp(
            "COMPARE_GREATERTHAN"
            if orders[0]["type"] == "DESCENDING"
            else "COMPARE_LESSTHAN",
            _requalify(key, {qo}, cols, z),
            _outer(key, qo, cols),
        )
        count = _scalar(_body(t, z, [func("count_star", [])], _and([wz, ahead])))
        new = copy.deepcopy(tree)
        s2 = get(new, p)
        s2["where_clause"] = _and(
            _conjuncts(s2.get("where_clause"))
            + [cmp("COMPARE_LESSTHAN", count, copy.deepcopy(n))]
        )
        s2["modifiers"] = [m for m in s2["modifiers"] if m["type"] != "LIMIT_MODIFIER"]
        yield "limit_ties", new


def _text_case(tree, ctx):
    for p, n in list(walk(tree)):
        if n.get("class") != "COMPARISON" or n["type"] != "COMPARE_EQUAL":
            continue
        col, val = n["left"], n["right"]
        info = ctx.column(col)
        if not info or info[2] != "VARCHAR":
            continue
        if not (
            val.get("class") == "CONSTANT"
            and isinstance(val["value"].get("value"), str)
            and not re.search(r"[%_\\]", val["value"]["value"])
        ):
            continue
        if (info[0], info[1]) in ctx.nocase:
            yield (
                "text_case",
                replaced(tree, p, _expr("p_a LIKE p_b", p_a=col, p_b=val)),
            )
        else:
            yield (
                "text_case",
                replaced(tree, p, _expr("p_a ILIKE p_b", p_a=col, p_b=val)),
            )


def _ts_day(tree, ctx):
    for p, n in list(walk(tree)):
        if n.get("class") == "COMPARISON" and n["type"] in NEG:
            sides = ("left", "right")
        elif n.get("class") == "BETWEEN":
            sides = ("input", "lower", "upper")
        else:
            continue
        cols = [s for s in sides if (ctx.column(n[s]) or (0, 0, ""))[2] == "TIMESTAMP"]
        if len(cols) != 1 or any(_has_subquery(n[s]) for s in sides):
            continue
        new = copy.deepcopy(n)
        for s in sides:
            new[s] = _expr("CAST(p_a AS DATE)", p_a=n[s])
        yield "ts_day", replaced(tree, p, new)


def _range_between(tree, ctx):
    for p, n in list(walk(tree)):
        if n.get("class") != "CONJUNCTION" or n["type"] != "CONJUNCTION_AND":
            continue
        ch = n["children"]
        for i, a in enumerate(ch):
            for j, b in enumerate(ch):
                if i == j or not (
                    a.get("class") == "COMPARISON"
                    and b.get("class") == "COMPARISON"
                    and a["type"] in LOWER
                    and b["type"] in UPPER
                    and a["left"].get("class") == "COLUMN_REF"
                    and sqlast._strip(a["left"]) == sqlast._strip(b["left"])
                    and a["right"].get("class") in ("CONSTANT", "CAST")
                    and b["right"].get("class") in ("CONSTANT", "CAST")
                ):
                    continue
                if a["type"] == "COMPARE_GREATERTHANOREQUALTO" and b["type"] == (
                    "COMPARE_LESSTHANOREQUALTO"
                ):
                    continue
                btw = _expr(
                    "p_a BETWEEN p_b AND p_c",
                    p_a=a["left"],
                    p_b=a["right"],
                    p_c=b["right"],
                )
                kids = [x for k, x in enumerate(ch) if k not in (i, j)]
                kids.insert(min(i, j), btw)
                yield (
                    "range_between",
                    replaced(
                        tree, p, kids[0] if len(kids) == 1 else dict(n, children=kids)
                    ),
                )


def _or_grouping(tree, ctx):
    for p, n in list(walk(tree)):
        if n.get("class") != "CONJUNCTION" or n["type"] != "CONJUNCTION_AND":
            continue
        ch = n["children"]
        for i, c in enumerate(ch):
            if c.get("class") != "CONJUNCTION" or c["type"] != "CONJUNCTION_OR":
                continue
            o = c["children"]
            first = _and(copy.deepcopy(ch[:i]) + [copy.deepcopy(o[0])])
            last = _and([copy.deepcopy(o[-1])] + copy.deepcopy(ch[i + 1 :]))
            new = conj("CONJUNCTION_OR", [first] + copy.deepcopy(o[1:-1]) + [last])
            yield "or_grouping", replaced(tree, p, new)


def _enclosing_select(tree, p):
    for k in range(len(p) - 1, -1, -1):
        n = get(tree, p[:k])
        if isinstance(n, dict) and n.get("type") == "SELECT_NODE":
            return p[:k], n
    return None, None


def _only_qualifier(e, q):
    refs = [n for _, n in walk(e) if n.get("class") == "COLUMN_REF"]
    return bool(refs) and all(
        len(r["column_names"]) == 2 and r["column_names"][0] == q for r in refs
    )


def _left_joins(ft, schema):
    """[(path within ft, join node, right qualifier, right table)] for LEFT joins whose right side is a base table."""
    out = []

    def visit(n, q):
        if not n or n.get("type") != "JOIN":
            return
        r = n["right"]
        if (
            n.get("join_type") == "LEFT"
            and n.get("condition") is not None
            and r.get("type") == "BASE_TABLE"
            and r["table_name"] in schema.columns
        ):
            out.append((q, n, r.get("alias") or r["table_name"], r["table_name"]))
        visit(n["left"], q + ("left",))
        visit(r, q + ("right",))

    visit(ft, ())
    return out


def _with_body(e, node):
    for _, n in walk(e):
        if n.get("class") == "SUBQUERY":
            n["subquery"]["node"] = node
            return e
    return None


def _case_collapse(tree, ctx):
    for p, n in list(walk(tree)):
        if n.get("class") != "CASE" or len(n.get("case_checks") or []) < 2:
            continue
        checks = n["case_checks"]
        yield (
            "case_collapse",
            replaced(
                tree,
                p,
                dict(
                    copy.deepcopy(n),
                    case_checks=copy.deepcopy(checks[:-1]),
                    else_expr=copy.deepcopy(checks[-1]["then_expr"]),
                ),
            ),
        )


def _agg_nulls(tree, ctx):
    """COUNT(c) as a SUM of ones, AVG(c) and SUM(c) over COALESCE(c, 0), for a nullable c."""
    for p, n in list(walk(tree)):
        if n.get("class") != "FUNCTION" or n["function_name"] not in (
            "count",
            "avg",
            "sum",
        ):
            continue
        if n.get("distinct") or len(n["children"]) != 1 or n.get("filter") is not None:
            continue
        ch = n["children"][0]
        info = ctx.column(ch)
        if not info or ctx.resolver.nn(ch, p + ("children", 0)):
            continue
        if n["function_name"] == "count":
            e = _expr("SUM(CASE WHEN p_a IS NOT NULL THEN 1 ELSE 0 END)", p_a=ch)
            name = "count_as_sum"
        else:
            if not (
                info[2].startswith("DECIMAL")
                or info[2] in ("INTEGER", "BIGINT", "SMALLINT")
            ):
                continue
            e = func(n["function_name"], [_expr("COALESCE(p_a, 0)", p_a=ch)])
            name = "agg_null_as_zero"
        e["alias"] = n.get("alias", "")
        yield name, replaced(tree, p, e)


def _outer_or_null(tree, ctx):
    """LEFT JOIN b ON key AND p written as LEFT JOIN b ON key WHERE p OR b.<pk> IS NULL, and the reverse."""
    schema = ctx.schema
    for p, sel in _selects(tree):
        ft = sel.get("from_table")
        for q, j, qb, u in _left_joins(ft, schema):
            pk = schema.pk.get(u) or []
            if len(pk) != 1:
                continue
            conds = _conjuncts(j["condition"])
            moved = [c for c in conds if _only_qualifier(c, qb)]
            keep = [c for c in conds if not _only_qualifier(c, qb)]
            if moved and keep:
                new = copy.deepcopy(tree)
                s2 = get(new, p)
                j2 = get(s2["from_table"], q)
                j2["condition"] = _and(copy.deepcopy(keep))
                test = conj(
                    "CONJUNCTION_OR",
                    [
                        _and(copy.deepcopy(moved)),
                        op("OPERATOR_IS_NULL", colref(qb, pk[0])),
                    ],
                )
                s2["where_clause"] = _and(_conjuncts(s2.get("where_clause")) + [test])
                yield "outer_where_or_null", new
            for i, c in enumerate(_conjuncts(sel.get("where_clause"))):
                if (
                    c.get("class") != "CONJUNCTION"
                    or c["type"] != "CONJUNCTION_OR"
                    or len(c["children"]) != 2
                ):
                    continue
                a, b = c["children"]
                for filt, nul in ((a, b), (b, a)):
                    if not (
                        nul.get("class") == "OPERATOR"
                        and nul["type"] == "OPERATOR_IS_NULL"
                        and nul["children"][0].get("class") == "COLUMN_REF"
                        and nul["children"][0]["column_names"][0] == qb
                        and _only_qualifier(filt, qb)
                    ):
                        continue
                    new = copy.deepcopy(tree)
                    s2 = get(new, p)
                    j2 = get(s2["from_table"], q)
                    j2["condition"] = _and(
                        _conjuncts(j2["condition"]) + [copy.deepcopy(filt)]
                    )
                    rest = [
                        x
                        for k, x in enumerate(_conjuncts(s2["where_clause"]))
                        if k != i
                    ]
                    s2["where_clause"] = _and(rest)
                    yield "or_null_to_on", new


def _antijoin_notin(tree, ctx):
    """a LEFT JOIN b ON b.k = a.x [AND p] WHERE b.<col> IS NULL written as a.x NOT IN (SELECT b.k FROM b [WHERE p])."""
    schema = ctx.schema
    for p, sel in _selects(tree):
        ft = sel.get("from_table") or {}
        if ft.get("type") != "JOIN" or ft.get("join_type") != "LEFT":
            continue
        left, right = ft["left"], ft["right"]
        if left.get("type") != "BASE_TABLE" or right.get("type") != "BASE_TABLE":
            continue
        qa = left.get("alias") or left["table_name"]
        qb, u = right.get("alias") or right["table_name"], right["table_name"]
        if u not in schema.columns:
            continue
        conds = _conjuncts(ft["condition"])
        keys = [
            c
            for c in conds
            if c.get("class") == "COMPARISON"
            and c["type"] == "COMPARE_EQUAL"
            and {
                (x.get("column_names") or [None])[0]
                for x in (c["left"], c["right"])
                if x.get("class") == "COLUMN_REF"
            }
            == {qa, qb}
        ]
        if len(keys) != 1:
            continue
        k = keys[0]
        inner, probe = (
            (k["left"], k["right"])
            if k["left"]["column_names"][0] == qb
            else (k["right"], k["left"])
        )
        others = [c for c in conds if c is not k]
        if not all(_only_qualifier(c, qb) for c in others):
            continue
        wc = _conjuncts(sel.get("where_clause"))
        tests = [
            i
            for i, c in enumerate(wc)
            if c.get("class") == "OPERATOR"
            and c["type"] == "OPERATOR_IS_NULL"
            and c["children"][0].get("class") == "COLUMN_REF"
            and c["children"][0]["column_names"][0] == qb
        ]
        if len(tests) != 1:
            continue
        rest = [c for i, c in enumerate(wc) if i != tests[0]]
        outside = [
            sel.get("select_list"),
            rest,
            sel.get("group_expressions"),
            sel.get("having"),
            sel.get("modifiers"),
        ]
        if any(
            n.get("class") == "COLUMN_REF" and n["column_names"][0] == qb
            for x in outside
            if x
            for _, n in walk(x)
        ):
            continue
        sub = _expr("p_x IN (SELECT 1)", p_x=probe)
        sub["subquery"]["node"] = _body(
            u, qb, [copy.deepcopy(inner)], _and(copy.deepcopy(others))
        )
        new = copy.deepcopy(tree)
        s2 = get(new, p)
        s2["from_table"] = copy.deepcopy(left)
        s2["where_clause"] = _and(copy.deepcopy(rest) + [op("OPERATOR_NOT", sub)])
        yield "antijoin_notin", new


def _quant_exists(tree, ctx):
    """x op ALL (SELECT c ...) written as NOT EXISTS (SELECT ... WHERE x op' c): NULLs among c, and a NULL x, differ."""
    schema = ctx.schema
    for p, n in list(walk(tree)):
        if not (n.get("class") == "OPERATOR" and n["type"] == "OPERATOR_NOT"):
            continue
        sq = n["children"][0]
        if sq.get("class") != "SUBQUERY" or sq["subquery_type"] != "ANY":
            continue
        ct = sq.get("comparison_type")
        if ct not in NEG or ct == "COMPARE_EQUAL":
            continue
        body = sq["subquery"]["node"]
        if not _simple_body(body, schema) or len(body.get("select_list") or []) != 1:
            continue
        _sp, outer_sel = _enclosing_select(tree, p)
        tables = _tables_of((outer_sel or {}).get("from_table"), schema)
        if not tables:
            continue
        probe = _qualify(copy.deepcopy(sq["child"]), tables, schema)
        b2 = copy.deepcopy(body)
        c = dict(copy.deepcopy(body["select_list"][0]), alias="")
        b2["select_list"] = [const_int(1)]
        b2["where_clause"] = _and(
            _conjuncts(b2.get("where_clause")) + [cmp(ct, probe, c)]
        )
        e = _with_body(_expr("NOT EXISTS (SELECT 1)"), b2)
        if e is not None:
            yield "quant_exists", replaced(tree, p, e)


REWRITES = (
    _joins,
    _antijoin_notin,
    _outer_or_null,
    _quant_exists,
    _case_collapse,
    _agg_nulls,
    _count_nullable,
    _case_negated,
    _empty_input,
    _distinct_null,
    _setop_in,
    _window_corr,
    _limit_ties,
    _text_case,
    _ts_day,
    _range_between,
    _or_grouping,
)


def near_misses(sql, schema, limit=400):
    """[(name, sql)]: the hand-written rewrites of the reference sql, unique by canonical form, the reference left
    out. A rewrite that DuckDB cannot print back is skipped; one that does not bind or run is dropped by the caller."""
    tree = sqlast.parse(sql)
    ctx = _Ctx(tree, schema)
    seen = {sqlast.canonical(sql)}
    out = []
    for rewrite in REWRITES:
        try:
            made = list(rewrite(tree, ctx))
        except (KeyError, IndexError, TypeError, ValueError):
            made = []
        for name, t in made:
            try:
                s = sqlast.unparse(t)
            except Exception:
                continue
            k = sqlast.canonical(s)
            if k in seen:
                continue
            seen.add(k)
            out.append(("n:" + name, s))
            if len(out) >= limit:
                return out
    return out
