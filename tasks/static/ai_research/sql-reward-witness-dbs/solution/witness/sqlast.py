"""SQL tree mutation through DuckDB's json_serialize_sql / json_deserialize_sql.

Operators come in two groups:
  "g"  generic: comparison, logic, constant, join type, aggregate, DISTINCT, set operation, quantifier, ORDER BY and
       LIMIT, window, NULL and arithmetic changes, and column swaps;
  "a"  structural rewrites that analysts get wrong (ON vs WHERE, NOT IN vs NOT EXISTS, ALL vs MAX, frame and default
       changes, tiebreak removal, De Morgan slips, COALESCE around aggregates ...).
Every mutant is printed back to SQL by DuckDB; mutants that fail to parse or bind are dropped by the caller.
"""

import copy
import json

import duckdb

CMP = [
    "COMPARE_EQUAL",
    "COMPARE_NOTEQUAL",
    "COMPARE_LESSTHAN",
    "COMPARE_GREATERTHAN",
    "COMPARE_LESSTHANOREQUALTO",
    "COMPARE_GREATERTHANOREQUALTO",
]
FLIP = {
    "COMPARE_LESSTHAN": [
        "COMPARE_LESSTHANOREQUALTO",
        "COMPARE_GREATERTHAN",
        "COMPARE_NOTEQUAL",
    ],
    "COMPARE_LESSTHANOREQUALTO": [
        "COMPARE_LESSTHAN",
        "COMPARE_GREATERTHANOREQUALTO",
        "COMPARE_EQUAL",
    ],
    "COMPARE_GREATERTHAN": [
        "COMPARE_GREATERTHANOREQUALTO",
        "COMPARE_LESSTHAN",
        "COMPARE_NOTEQUAL",
    ],
    "COMPARE_GREATERTHANOREQUALTO": [
        "COMPARE_GREATERTHAN",
        "COMPARE_LESSTHANOREQUALTO",
        "COMPARE_EQUAL",
    ],
    "COMPARE_EQUAL": [
        "COMPARE_NOTEQUAL",
        "COMPARE_LESSTHANOREQUALTO",
        "COMPARE_GREATERTHANOREQUALTO",
    ],
    "COMPARE_NOTEQUAL": ["COMPARE_EQUAL", "COMPARE_LESSTHAN", "COMPARE_GREATERTHAN"],
}
_con = None


def con():
    global _con
    if _con is None:
        _con = duckdb.connect(
            ":memory:",
            config={
                "threads": 1,
                "enable_external_access": False,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            },
        )
    return _con


def parse(sql):
    j = json.loads(con().execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    if j.get("error"):
        raise ValueError(j.get("error_message", "parse error"))
    return j


def unparse(tree):
    return (
        con()
        .execute("SELECT json_deserialize_sql(?)", [json.dumps(tree)])
        .fetchone()[0]
    )


def _strip(o):
    if isinstance(o, dict):
        return {k: _strip(v) for k, v in o.items() if k != "query_location"}
    if isinstance(o, list):
        return [_strip(x) for x in o]
    return o


def canonical(sql):
    try:
        return json.dumps(_strip(parse(sql)), sort_keys=True)
    except Exception:
        return "unparsed:" + " ".join(sql.split())


# ------------------------------------------------------------------------------------------- node builders


def colref(*names):
    return {
        "class": "COLUMN_REF",
        "type": "COLUMN_REF",
        "alias": "",
        "query_location": 0,
        "column_names": list(names),
    }


def const_int(v):
    return {
        "class": "CONSTANT",
        "type": "VALUE_CONSTANT",
        "alias": "",
        "query_location": 0,
        "value": {
            "type": {"id": "INTEGER", "type_info": None},
            "is_null": False,
            "value": v,
        },
    }


def const_null():
    return {
        "class": "CONSTANT",
        "type": "VALUE_CONSTANT",
        "alias": "",
        "query_location": 0,
        "value": {"type": {"id": "NULL", "type_info": None}, "is_null": True},
    }


def op(kind, *children):
    return {
        "class": "OPERATOR",
        "type": kind,
        "alias": "",
        "query_location": 0,
        "children": list(children),
    }


def conj(kind, children):
    return {
        "class": "CONJUNCTION",
        "type": kind,
        "alias": "",
        "query_location": 0,
        "children": list(children),
    }


def cmp(kind, left, right):
    return {
        "class": "COMPARISON",
        "type": kind,
        "alias": "",
        "query_location": 0,
        "left": left,
        "right": right,
    }


def func(name, children, distinct=False):
    return {
        "class": "FUNCTION",
        "type": "FUNCTION",
        "alias": "",
        "query_location": 0,
        "function_name": name,
        "schema": "",
        "children": list(children),
        "filter": None,
        "order_bys": {"type": "ORDER_MODIFIER", "orders": []},
        "distinct": distinct,
        "is_operator": False,
        "export_state": False,
        "catalog": "",
    }


def is_expr(n):
    return isinstance(n, dict) and "class" in n


def is_query(n):
    return isinstance(n, dict) and n.get("type") in (
        "SELECT_NODE",
        "SET_OPERATION_NODE",
        "CTE_NODE",
    )


# ------------------------------------------------------------------------------------------- traversal


def walk(o, path=()):
    """Yield (path, dict) for every dict in the tree."""
    if isinstance(o, dict):
        yield path, o
        for k, v in o.items():
            yield from walk(v, path + (k,))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from walk(v, path + (i,))


def get(o, path):
    for p in path:
        o = o[p]
    return o


def replaced(tree, path, new):
    t = copy.deepcopy(tree)
    if not path:
        return new
    parent = get(t, path[:-1])
    parent[path[-1]] = new
    return t


def edited(tree, path, fn):
    t = copy.deepcopy(tree)
    fn(get(t, path))
    return t


def query_nodes(tree):
    for p, n in walk(tree):
        if is_query(n):
            yield p, n


def _constants(n):
    return n.get("class") == "CONSTANT" and not n["value"].get("is_null")


# ------------------------------------------------------------------------------------------- nullability

_NN = None  # set by mutants(): function(node, path) -> True when the expression cannot be NULL there


class Resolver:
    """NOT NULL knowledge from the schema, with outer-join padding counted as nullable outside the ON clause."""

    def __init__(self, tree, schema):
        self.schema = schema
        self.amap = {}
        self.padded = set()
        for p, n in walk(tree):
            if n.get("type") == "BASE_TABLE":
                t = n["table_name"]
                self.amap[n.get("alias") or t] = t
                self.amap.setdefault(t, t)
            if n.get("type") == "JOIN" and n.get("join_type") in (
                "LEFT",
                "RIGHT",
                "OUTER",
            ):
                sides = {
                    "LEFT": ["right"],
                    "RIGHT": ["left"],
                    "OUTER": ["left", "right"],
                }[n["join_type"]]
                for sd in sides:
                    for q, m in walk(n[sd]):
                        if m.get("type") == "BASE_TABLE":
                            self.padded.add(m.get("alias") or m["table_name"])
        self.tables = set(self.amap.values())

    def table_of(self, names):
        if len(names) >= 2:
            return names[-2], self.amap.get(names[-2])
        cands = [
            (a, t)
            for a, t in self.amap.items()
            if a == t and names[-1] in self.schema.nullable.get(t, {})
        ]
        if len(cands) == 1:
            return cands[0]
        cands = list(
            {t for t in self.tables if names[-1] in self.schema.nullable.get(t, {})}
        )
        return (None, cands[0]) if len(cands) == 1 else (None, None)

    def nn(self, node, path):
        if node.get("class") == "CONSTANT":
            return not node["value"].get("is_null")
        if node.get("class") == "CAST":
            return self.nn(node["child"], path)
        if node.get("class") != "COLUMN_REF":
            return False
        alias_, t = self.table_of(node["column_names"])
        if t is None:
            return False
        col = node["column_names"][-1]
        if self.schema.nullable.get(t, {}).get(col, True):
            return False
        in_on = "condition" in path
        return not (
            not in_on and (alias_ in self.padded or alias_ is None and t in self.padded)
        )

    def pk_only_table(self, select_node):
        """True when the SELECT reads one base table and projects its primary key."""
        ft = select_node.get("from_table") or {}
        if ft.get("type") != "BASE_TABLE":
            return False
        t = ft["table_name"]
        pk = self.schema.pk.get(t) or []
        for e in select_node.get("select_list") or []:
            if e.get("class") == "COLUMN_REF" and [e["column_names"][-1]] == pk:
                return True
        return False


def _nn(node, path):
    return _NN is not None and _NN.nn(node, path)


# ------------------------------------------------------------------------------------------- operators


def ops_generic(tree):
    """Yield (name, new_tree)."""
    for p, n in list(walk(tree)):
        c = n.get("class")
        t = n.get("type")
        # comparison flips and operand swap
        if c == "COMPARISON" and t in FLIP:
            for nt in FLIP[t]:
                yield (
                    "cmp:%s>%s" % (t[8:], nt[8:]),
                    edited(tree, p, lambda x, nt=nt: x.__setitem__("type", nt)),
                )
        # AND <-> OR, drop one conjunct
        if c == "CONJUNCTION":
            other = "CONJUNCTION_OR" if t == "CONJUNCTION_AND" else "CONJUNCTION_AND"
            yield (
                "conj:swap",
                edited(tree, p, lambda x, o=other: x.__setitem__("type", o)),
            )
            for i in range(len(n["children"])):
                kids = [k for j, k in enumerate(n["children"]) if j != i]
                yield (
                    "conj:drop%d" % i,
                    replaced(
                        tree, p, kids[0] if len(kids) == 1 else dict(n, children=kids)
                    ),
                )
        # NOT removal / IS NULL flips
        if c == "OPERATOR" and t == "OPERATOR_NOT":
            yield "not:drop", replaced(tree, p, n["children"][0])
        if c == "OPERATOR" and t in ("OPERATOR_IS_NULL", "OPERATOR_IS_NOT_NULL"):
            nt = (
                "OPERATOR_IS_NOT_NULL"
                if t == "OPERATOR_IS_NULL"
                else "OPERATOR_IS_NULL"
            )
            yield (
                "isnull:flip",
                edited(tree, p, lambda x, nt=nt: x.__setitem__("type", nt)),
            )
        if c == "OPERATOR" and t in ("COMPARE_IN", "COMPARE_NOT_IN"):
            nt = "COMPARE_NOT_IN" if t == "COMPARE_IN" else "COMPARE_IN"
            yield (
                "inlist:flip",
                edited(tree, p, lambda x, nt=nt: x.__setitem__("type", nt)),
            )
            if len(n["children"]) > 2:
                for i in range(1, len(n["children"])):
                    yield (
                        "inlist:drop%d" % i,
                        edited(tree, p, lambda x, i=i: x["children"].pop(i)),
                    )
        if c == "OPERATOR" and t == "OPERATOR_COALESCE":
            yield "coalesce:drop", replaced(tree, p, n["children"][0])
        # constants (not the select list of an EXISTS subquery, where any constant is equivalent)
        if _constants(n) and not _in_exists_select(tree, p):
            for name, newv in _const_variants(n):
                yield name, replaced(tree, p, newv)
        if (
            c == "CAST"
            and n["child"].get("class") == "CONSTANT"
            and n["cast_type"]["id"] in ("DATE", "TIMESTAMP")
        ):
            for name, nv in _date_variants(n["child"]["value"].get("value")):
                yield (
                    name,
                    edited(
                        tree,
                        p + ("child", "value"),
                        lambda x, nv=nv: x.__setitem__("value", nv),
                    ),
                )
        # BETWEEN -> half-open
        if c == "BETWEEN":
            yield (
                "between:lt_hi",
                replaced(
                    tree,
                    p,
                    conj(
                        "CONJUNCTION_AND",
                        [
                            cmp("COMPARE_GREATERTHANOREQUALTO", n["input"], n["lower"]),
                            cmp(
                                "COMPARE_LESSTHAN",
                                copy.deepcopy(n["input"]),
                                n["upper"],
                            ),
                        ],
                    ),
                ),
            )
            yield (
                "between:gt_lo",
                replaced(
                    tree,
                    p,
                    conj(
                        "CONJUNCTION_AND",
                        [
                            cmp("COMPARE_GREATERTHAN", n["input"], n["lower"]),
                            cmp(
                                "COMPARE_LESSTHANOREQUALTO",
                                copy.deepcopy(n["input"]),
                                n["upper"],
                            ),
                        ],
                    ),
                ),
            )
        # functions: aggregates, arithmetic, LIKE
        if c == "FUNCTION":
            fn = n["function_name"]
            if fn == "count_star":
                yield (
                    "agg:count_star>sum1",
                    edited(
                        tree,
                        p,
                        lambda x: (
                            x.__setitem__("function_name", "sum"),
                            x.__setitem__("children", [const_int(1)]),
                        ),
                    ),
                )
            if fn == "count" and n["children"]:
                yield (
                    "agg:count>count_star",
                    edited(
                        tree,
                        p,
                        lambda x: (
                            x.__setitem__("function_name", "count_star"),
                            x.__setitem__("children", []),
                            x.__setitem__("distinct", False),
                        ),
                    ),
                )
                yield (
                    "agg:count_distinct_toggle",
                    edited(
                        tree, p, lambda x: x.__setitem__("distinct", not x["distinct"])
                    ),
                )
            for a, b in (
                ("sum", "avg"),
                ("avg", "sum"),
                ("min", "max"),
                ("max", "min"),
                ("sum", "max"),
                ("avg", "max"),
            ):
                if fn == a:
                    yield (
                        "agg:%s>%s" % (a, b),
                        edited(
                            tree, p, lambda x, b=b: x.__setitem__("function_name", b)
                        ),
                    )
            if fn in ("sum", "avg", "min", "max") and n["children"]:
                yield (
                    "agg:distinct_toggle",
                    edited(
                        tree, p, lambda x: x.__setitem__("distinct", not x["distinct"])
                    ),
                )
            for a, b in (
                ("+", "-"),
                ("-", "+"),
                ("*", "+"),
                ("/", "//"),
                ("//", "/"),
                ("%", "//"),
            ):
                if fn == a and n.get("is_operator"):
                    yield (
                        "arith:%s>%s" % (a, b),
                        edited(
                            tree, p, lambda x, b=b: x.__setitem__("function_name", b)
                        ),
                    )
            for a, b in (("~~", "~~*"), ("~~*", "~~"), ("~~", "!~~"), ("!~~", "~~")):
                if fn == a:
                    yield (
                        "like:%s>%s" % (a, b),
                        edited(
                            tree, p, lambda x, b=b: x.__setitem__("function_name", b)
                        ),
                    )
        # subqueries
        if c == "SUBQUERY":
            st = n["subquery_type"]
            if st == "EXISTS":
                yield (
                    "exists:negate",
                    edited(
                        tree, p, lambda x: x.__setitem__("subquery_type", "NOT_EXISTS")
                    ),
                )
            if st == "NOT_EXISTS":
                yield (
                    "exists:unnegate",
                    edited(tree, p, lambda x: x.__setitem__("subquery_type", "EXISTS")),
                )
            if st == "ANY" and n.get("comparison_type") in FLIP:
                for nt in FLIP[n["comparison_type"]]:
                    yield (
                        "any:%s" % nt[8:],
                        edited(
                            tree,
                            p,
                            lambda x, nt=nt: x.__setitem__("comparison_type", nt),
                        ),
                    )
        # window functions
        if c == "WINDOW":
            yield from _window_generic(tree, p, n)
    # query-level: DISTINCT, ORDER BY, LIMIT, set operations, joins
    for p, n in list(walk(tree)):
        if n.get("type") == "SELECT_NODE" and not _is_exists_body(tree, p):
            mods = n.get("modifiers") or []
            if any(m["type"] == "DISTINCT_MODIFIER" for m in mods):
                yield (
                    "distinct:drop",
                    edited(
                        tree,
                        p,
                        lambda x: x.__setitem__(
                            "modifiers",
                            [
                                m
                                for m in x["modifiers"]
                                if m["type"] != "DISTINCT_MODIFIER"
                            ],
                        ),
                    ),
                )
            elif not (_NN is not None and _NN.pk_only_table(n)):
                yield (
                    "distinct:add",
                    edited(
                        tree,
                        p,
                        lambda x: x.__setitem__(
                            "modifiers",
                            (x.get("modifiers") or [])
                            + [
                                {"type": "DISTINCT_MODIFIER", "distinct_on_targets": []}
                            ],
                        ),
                    ),
                )
        if n.get("type") in ("SELECT_NODE", "SET_OPERATION_NODE"):
            for i, m in enumerate(n.get("modifiers") or []):
                if m["type"] == "ORDER_MODIFIER":
                    for j, o in enumerate(m["orders"]):
                        nd = "ASCENDING" if o["type"] == "DESCENDING" else "DESCENDING"
                        yield (
                            "order:dir%d" % j,
                            edited(
                                tree,
                                p + ("modifiers", i, "orders", j),
                                lambda x, nd=nd: x.__setitem__("type", nd),
                            ),
                        )
                        nn = (
                            "NULLS LAST"
                            if o["null_order"] == "NULLS FIRST"
                            else "NULLS FIRST"
                        )
                        if not _nn(
                            o["expression"],
                            p + ("modifiers", i, "orders", j, "expression"),
                        ):
                            yield (
                                "order:nulls%d" % j,
                                edited(
                                    tree,
                                    p + ("modifiers", i, "orders", j),
                                    lambda x, nn=nn: x.__setitem__("null_order", nn),
                                ),
                            )
                if m["type"] == "LIMIT_MODIFIER":
                    for key in ("limit", "offset"):
                        v = m.get(key)
                        if (
                            v
                            and v.get("class") == "CONSTANT"
                            and isinstance(v["value"].get("value"), int)
                        ):
                            for d in (-1, 1):
                                nv = v["value"]["value"] + d
                                if nv >= 0:
                                    yield (
                                        "%s:%+d" % (key, d),
                                        edited(
                                            tree,
                                            p + ("modifiers", i, key, "value"),
                                            lambda x, nv=nv: x.__setitem__("value", nv),
                                        ),
                                    )
        if n.get("type") == "SET_OPERATION_NODE":
            yield (
                "setop:all_toggle",
                edited(
                    tree,
                    p,
                    lambda x: x.__setitem__("setop_all", not x.get("setop_all")),
                ),
            )
            for alt in ("UNION", "INTERSECT", "EXCEPT"):
                if alt != n["setop_type"]:
                    yield (
                        "setop:%s" % alt,
                        edited(
                            tree, p, lambda x, alt=alt: x.__setitem__("setop_type", alt)
                        ),
                    )
        if n.get("type") == "SELECT_NODE":
            if n.get("where_clause") is not None:
                yield (
                    "clause:drop_where",
                    edited(tree, p, lambda x: x.__setitem__("where_clause", None)),
                )
            if n.get("having") is not None:
                yield (
                    "clause:drop_having",
                    edited(tree, p, lambda x: x.__setitem__("having", None)),
                )
        if n.get("type") == "JOIN" and n.get("join_type") in (
            "INNER",
            "LEFT",
            "RIGHT",
            "OUTER",
        ):
            for jt in ("INNER", "LEFT", "RIGHT", "OUTER"):
                if jt != n["join_type"]:
                    yield (
                        "join:%s>%s" % (n["join_type"], jt),
                        edited(
                            tree, p, lambda x, jt=jt: x.__setitem__("join_type", jt)
                        ),
                    )


def ops_colswap(tree, per_site=6):
    """Replace a column reference by another one with the same qualifier used in the query."""
    refs = {}
    for p, n in walk(tree):
        if n.get("class") == "COLUMN_REF":
            names = n["column_names"]
            q = tuple(names[:-1])
            refs.setdefault(q, [])
            if names[-1] not in refs[q]:
                refs[q].append(names[-1])
    for p, n in list(walk(tree)):
        if n.get("class") != "COLUMN_REF":
            continue
        names = n["column_names"]
        q = tuple(names[:-1])
        k = 0
        for other in refs.get(q, []):
            if other == names[-1] or k >= per_site:
                continue
            k += 1
            yield (
                "col:%s>%s" % (names[-1], other),
                edited(
                    tree, p, lambda x, o=other: x["column_names"].__setitem__(-1, o)
                ),
            )


def _is_exists_body(tree, p):
    """True when the SELECT_NODE at path p is the body of an EXISTS / NOT EXISTS subquery."""
    if len(p) >= 2 and p[-1] == "node" and p[-2] == "subquery":
        sq = get(tree, p[:-2])
        return isinstance(sq, dict) and sq.get("subquery_type") in (
            "EXISTS",
            "NOT_EXISTS",
        )
    return False


def _in_exists_select(tree, p):
    for k in range(len(p) - 1, 0, -1):
        if p[k] == "select_list":
            return _is_exists_body(tree, p[:k])
    return False


def _const_variants(n):
    v = n["value"]
    tid = v["type"]["id"]
    val = v.get("value")
    out = []
    if tid in ("INTEGER", "BIGINT", "SMALLINT", "TINYINT", "HUGEINT") and isinstance(
        val, int
    ):
        for d in (-1, 1, -2, 2):
            m = copy.deepcopy(n)
            m["value"]["value"] = val + d
            out.append(("const:%+d" % d, m))
        if val != 0:
            m = copy.deepcopy(n)
            m["value"]["value"] = 0
            out.append(("const:zero", m))
    elif tid == "DECIMAL" and isinstance(val, int):
        scale = (v["type"].get("type_info") or {}).get("scale", 0)
        for d, name in (
            (-1, "-ulp"),
            (1, "+ulp"),
            (-(10**scale), "-1"),
            (10**scale, "+1"),
        ):
            m = copy.deepcopy(n)
            m["value"]["value"] = val + d
            out.append(("dconst:%s" % name, m))
    elif tid == "VARCHAR" and isinstance(val, str):
        for name, nv in (
            ("upper", val.upper()),
            ("lower", val.lower()),
            ("trail_space", val + " "),
            ("strip_pct", val.replace("%", "")),
        ):
            if nv != val:
                m = copy.deepcopy(n)
                m["value"]["value"] = nv
                out.append(("sconst:%s" % name, m))
    return out


def _date_variants(s):
    import datetime

    out = []
    if not isinstance(s, str) or len(s) < 10:
        return out
    try:
        d = datetime.date.fromisoformat(s[:10])
    except ValueError:
        return out
    rest = s[10:]
    for name, nd in (
        ("-1d", d - datetime.timedelta(days=1)),
        ("+1d", d + datetime.timedelta(days=1)),
    ):
        out.append(("date:%s" % name, nd.isoformat() + rest))
    return out


def _window_generic(tree, p, n):
    fn = n.get("function_name")
    st, en = n.get("start"), n.get("end")
    if st and st.endswith("_ROWS") or (en and en.endswith("_ROWS")):
        yield (
            "win:rows>range",
            edited(
                tree,
                p,
                lambda x: (
                    x.__setitem__("start", x["start"].replace("_ROWS", "_RANGE")),
                    x.__setitem__("end", x["end"].replace("_ROWS", "_RANGE")),
                ),
            ),
        )
    elif (
        n.get("orders")
        and (st or "").endswith(("_RANGE", "PRECEDING"))
        and n.get("type") == "WINDOW_AGGREGATE"
    ):
        yield (
            "win:range>rows",
            edited(
                tree,
                p,
                lambda x: (
                    x.__setitem__("start", x["start"].replace("_RANGE", "_ROWS")),
                    x.__setitem__("end", x["end"].replace("_RANGE", "_ROWS")),
                ),
            ),
        )
    if n.get("partitions"):
        yield (
            "win:drop_partition",
            edited(tree, p, lambda x: x.__setitem__("partitions", [])),
        )
    for j, o in enumerate(n.get("orders") or []):
        nd = "ASCENDING" if o["type"] == "DESCENDING" else "DESCENDING"
        yield (
            "win:dir%d" % j,
            edited(tree, p + ("orders", j), lambda x, nd=nd: x.__setitem__("type", nd)),
        )
        nn = "NULLS LAST" if o["null_order"] == "NULLS FIRST" else "NULLS FIRST"
        if not _nn(o["expression"], p + ("orders", j, "expression")):
            yield (
                "win:nulls%d" % j,
                edited(
                    tree,
                    p + ("orders", j),
                    lambda x, nn=nn: x.__setitem__("null_order", nn),
                ),
            )
    if fn in ("lag", "lead"):
        other = "lead" if fn == "lag" else "lag"
        yield (
            "win:%s>%s" % (fn, other),
            edited(
                tree,
                p,
                lambda x, o=other: (
                    x.__setitem__("function_name", o),
                    x.__setitem__("type", "WINDOW_" + o.upper()),
                ),
            ),
        )
    for key in ("start_expr", "end_expr", "offset_expr"):
        e = n.get(key)
        if (
            e
            and e.get("class") == "CONSTANT"
            and isinstance(e["value"].get("value"), int)
        ):
            for d in (-1, 1):
                nv = e["value"]["value"] + d
                if nv >= 0:
                    yield (
                        "win:%s%+d" % (key, d),
                        edited(
                            tree,
                            p + (key, "value"),
                            lambda x, nv=nv: x.__setitem__("value", nv),
                        ),
                    )
    for a, b in (("sum", "avg"), ("min", "max"), ("max", "min"), ("count_star", "sum")):
        if fn == a:
            yield (
                "win:%s>%s" % (a, b),
                edited(
                    tree,
                    p,
                    lambda x, b=b: (
                        x.__setitem__("function_name", b),
                        x.__setitem__("children", x["children"] or [const_int(1)]),
                    ),
                ),
            )
    for a, b in (
        ("rank", "dense_rank"),
        ("dense_rank", "rank"),
        ("row_number", "rank"),
        ("rank", "row_number"),
    ):
        if fn == a:
            yield (
                "win:%s>%s" % (a, b),
                edited(
                    tree,
                    p,
                    lambda x, b=b: (
                        x.__setitem__("function_name", b),
                        x.__setitem__("type", "WINDOW_" + b.upper()),
                    ),
                ),
            )


# ------------------------------------------------------------------------------------------- structural rewrites


def ops_structural(tree):
    for p, n in list(walk(tree)):
        c, t = n.get("class"), n.get("type")
        # F07: <> vs IS DISTINCT FROM, = vs IS NOT DISTINCT FROM, NULL-tolerant comparisons
        if c == "COMPARISON" and not (
            _nn(n["left"], p + ("left",)) and _nn(n["right"], p + ("right",))
        ):
            if t == "COMPARE_NOTEQUAL":
                yield (
                    "a7:ne>distinct",
                    edited(
                        tree,
                        p,
                        lambda x: x.__setitem__("type", "COMPARE_DISTINCT_FROM"),
                    ),
                )
            if t == "COMPARE_EQUAL":
                yield (
                    "a7:eq>notdistinct",
                    edited(
                        tree,
                        p,
                        lambda x: x.__setitem__("type", "COMPARE_NOT_DISTINCT_FROM"),
                    ),
                )
            if t == "COMPARE_DISTINCT_FROM":
                yield (
                    "a7:distinct>ne",
                    edited(
                        tree, p, lambda x: x.__setitem__("type", "COMPARE_NOTEQUAL")
                    ),
                )
            if t == "COMPARE_NOT_DISTINCT_FROM":
                yield (
                    "a7:notdistinct>eq",
                    edited(tree, p, lambda x: x.__setitem__("type", "COMPARE_EQUAL")),
                )
            if (
                t in FLIP
                and n["left"].get("class") == "COLUMN_REF"
                and not _nn(n["left"], p + ("left",))
            ):
                yield (
                    "a7:or_null",
                    replaced(
                        tree,
                        p,
                        conj(
                            "CONJUNCTION_OR",
                            [
                                copy.deepcopy(n),
                                op("OPERATOR_IS_NULL", copy.deepcopy(n["left"])),
                            ],
                        ),
                    ),
                )
                yield (
                    "a7:coalesce0",
                    edited(
                        tree,
                        p,
                        lambda x: x.__setitem__(
                            "left", op("OPERATOR_COALESCE", x["left"], const_int(0))
                        ),
                    ),
                )
        # F07: NOT (a AND b) -> NOT a AND NOT b (slip); NOT (a OR b) -> NOT a OR NOT b (slip)
        if (
            c == "OPERATOR"
            and t == "OPERATOR_NOT"
            and n["children"][0].get("class") == "CONJUNCTION"
        ):
            inner = n["children"][0]
            slip = conj(
                inner["type"],
                [op("OPERATOR_NOT", copy.deepcopy(k)) for k in inner["children"]],
            )
            yield "a7:demorgan_slip", replaced(tree, p, slip)
            yield (
                "a7:demorgan_is_not_true",
                replaced(
                    tree,
                    p,
                    conj(
                        "CONJUNCTION_OR"
                        if inner["type"] == "CONJUNCTION_AND"
                        else "CONJUNCTION_AND",
                        [
                            cmp("COMPARE_DISTINCT_FROM", copy.deepcopy(k), _bool(True))
                            for k in inner["children"]
                        ],
                    ),
                ),
            )
        if (
            c == "OPERATOR"
            and t == "OPERATOR_NOT"
            and n["children"][0].get("class") == "COMPARISON"
        ):
            yield (
                "a7:not_is_not_true",
                replaced(
                    tree,
                    p,
                    cmp(
                        "COMPARE_DISTINCT_FROM",
                        copy.deepcopy(n["children"][0]),
                        _bool(True),
                    ),
                ),
            )
        # F07/F05: CASE branch order, ELSE dropped
        if c == "CASE":
            if len(n["case_checks"]) >= 2:
                yield (
                    "a5:case_swap",
                    edited(
                        tree,
                        p,
                        lambda x: x.__setitem__("case_checks", x["case_checks"][::-1]),
                    ),
                )
            if n.get("else_expr") and not (
                n["else_expr"].get("class") == "CONSTANT"
                and n["else_expr"]["value"].get("is_null")
            ):
                yield (
                    "a5:case_else_null",
                    edited(tree, p, lambda x: x.__setitem__("else_expr", const_null())),
                )
        # F17: COALESCE(agg, k) <-> agg; COUNT(*) <-> COUNT(col)
        if c == "FUNCTION" and n["function_name"] in ("sum", "avg", "max", "min"):
            yield (
                "a17:coalesce_agg",
                replaced(
                    tree, p, op("OPERATOR_COALESCE", copy.deepcopy(n), const_int(0))
                ),
            )
        if c == "FUNCTION" and n["function_name"] == "avg" and n["children"]:
            yield (
                "a17:avg>sum_div_count_star",
                replaced(
                    tree,
                    p,
                    func(
                        "/",
                        [
                            func("sum", [copy.deepcopy(n["children"][0])]),
                            func("count_star", []),
                        ],
                    ),
                ),
            )
        if c == "FUNCTION" and n["function_name"] == "count_star":
            for q, qn in _enclosing_columns(tree, p):
                if _nn(qn, q):
                    continue
                yield (
                    "a17:count_star>count_%s" % "_".join(qn["column_names"]),
                    replaced(tree, p, func("count", [copy.deepcopy(qn)])),
                )
        # F16: x NOT IN (subq) / x <op> ALL (subq) / x <op> ANY (subq)
        if (
            c == "OPERATOR"
            and t == "OPERATOR_NOT"
            and n["children"][0].get("class") == "SUBQUERY"
            and n["children"][0]["subquery_type"] == "ANY"
        ):
            sq = n["children"][0]
            yield from _all_rewrites(tree, p, sq, negated=True)
        if c == "SUBQUERY" and t == "SUBQUERY" and n["subquery_type"] == "ANY":
            yield from _all_rewrites(tree, p, n, negated=False)
            sl = (n["subquery"]["node"].get("select_list") or [None])[0]
            if sl is not None and not _NN_sub(sl, n["subquery"]["node"]):
                yield (
                    "a16:subq_not_null",
                    edited(tree, p, lambda x: _add_not_null(x["subquery"]["node"])),
                )
        # F13: EXISTS / NOT EXISTS correlated -> IN / NOT IN, correlation dropped or moved
        if c == "SUBQUERY" and n["subquery_type"] in ("EXISTS", "NOT_EXISTS"):
            yield from _exists_rewrites(tree, p, n)
    for p, n in list(walk(tree)):
        # F08: ON vs WHERE, anti-join column
        if (
            n.get("type") == "JOIN"
            and n.get("condition")
            and n.get("join_type") in ("LEFT", "RIGHT", "OUTER", "INNER")
        ):
            yield from _join_rewrites(tree, p, n)
        # F04: drop the last ORDER BY term (the tiebreak), drop LIMIT/OFFSET
        if n.get("type") in ("SELECT_NODE", "SET_OPERATION_NODE"):
            for i, m in enumerate(n.get("modifiers") or []):
                if m["type"] == "ORDER_MODIFIER" and len(m["orders"]) >= 2:
                    yield (
                        "a4:drop_tiebreak",
                        edited(tree, p + ("modifiers", i), lambda x: x["orders"].pop()),
                    )
                    yield (
                        "a4:swap_keys",
                        edited(
                            tree,
                            p + ("modifiers", i),
                            lambda x: x.__setitem__(
                                "orders",
                                [x["orders"][1], x["orders"][0]] + x["orders"][2:],
                            ),
                        ),
                    )
                if m["type"] == "LIMIT_MODIFIER" and m.get("offset"):
                    yield (
                        "a4:drop_offset",
                        edited(
                            tree,
                            p + ("modifiers", i),
                            lambda x: x.__setitem__("offset", None),
                        ),
                    )
        # F20: frames
        if n.get("class") == "WINDOW":
            yield from _window_a(tree, p, n)


def _NN_sub(expr, node):
    if _NN is None:
        return False
    r = Resolver({"n": node}, _NN.schema)
    return r.nn(expr, ())


def _bool(v):
    return {
        "class": "CONSTANT",
        "type": "VALUE_CONSTANT",
        "alias": "",
        "query_location": 0,
        "value": {
            "type": {"id": "BOOLEAN", "type_info": None},
            "is_null": False,
            "value": v,
        },
    }


def _enclosing_columns(tree, p):
    """Column refs used as aggregate arguments or join keys elsewhere in the same SELECT (candidates for COUNT(col))."""
    seen = set()
    for q, n in walk(tree):
        if n.get("class") == "COLUMN_REF":
            key = tuple(n["column_names"])
            if key not in seen and len(seen) < 4:
                seen.add(key)
                yield q, n


def _add_not_null(node):
    if node.get("type") != "SELECT_NODE" or not node.get("select_list"):
        return
    e = copy.deepcopy(node["select_list"][0])
    cond = op("OPERATOR_IS_NOT_NULL", e)
    w = node.get("where_clause")
    node["where_clause"] = cond if w is None else conj("CONJUNCTION_AND", [w, cond])


def _all_rewrites(tree, p, sq, negated):
    """x op ANY (S) and NOT (x op ANY (S)) rewritten as MAX/MIN comparisons or NOT EXISTS."""
    node = sq["subquery"]["node"]
    ct = sq.get("comparison_type")
    if node.get("type") != "SELECT_NODE" or not node.get("select_list"):
        return
    col = node["select_list"][0]
    x = sq["child"]
    # NOT (x = ANY (S))  is  x NOT IN (S); rewrite as NOT EXISTS (S WHERE col = x)
    if negated and ct == "COMPARE_EQUAL":
        inner = copy.deepcopy(node)
        cond = cmp("COMPARE_EQUAL", copy.deepcopy(col), copy.deepcopy(x))
        inner["where_clause"] = (
            cond
            if inner.get("where_clause") is None
            else conj("CONJUNCTION_AND", [inner["where_clause"], cond])
        )
        yield (
            "a16:notin>notexists",
            replaced(
                tree,
                p,
                {
                    "class": "SUBQUERY",
                    "type": "SUBQUERY",
                    "alias": "",
                    "query_location": 0,
                    "subquery_type": "NOT_EXISTS",
                    "subquery": {"node": inner, "named_param_map": []},
                    "comparison_type": "INVALID",
                },
            ),
        )
    if ct in (
        "COMPARE_LESSTHANOREQUALTO",
        "COMPARE_LESSTHAN",
        "COMPARE_GREATERTHAN",
        "COMPARE_GREATERTHANOREQUALTO",
    ):
        # NOT (x <= ANY S) == x > ALL S  ~>  x > (SELECT MAX(col) ...)
        agg = (
            "max" if ct in ("COMPARE_LESSTHANOREQUALTO", "COMPARE_LESSTHAN") else "min"
        )
        if not negated:
            agg = "min" if agg == "max" else "max"
            newcmp = ct
        else:
            newcmp = {
                "COMPARE_LESSTHANOREQUALTO": "COMPARE_GREATERTHAN",
                "COMPARE_LESSTHAN": "COMPARE_GREATERTHANOREQUALTO",
                "COMPARE_GREATERTHAN": "COMPARE_LESSTHANOREQUALTO",
                "COMPARE_GREATERTHANOREQUALTO": "COMPARE_LESSTHAN",
            }[ct]
        inner = copy.deepcopy(node)
        inner["select_list"] = [func(agg, [copy.deepcopy(col)])]
        scal = {
            "class": "SUBQUERY",
            "type": "SUBQUERY",
            "alias": "",
            "query_location": 0,
            "subquery_type": "SCALAR",
            "subquery": {"node": inner, "named_param_map": []},
            "comparison_type": "INVALID",
        }
        yield (
            "a16:quant>%s" % agg,
            replaced(tree, p, cmp(newcmp, copy.deepcopy(x), scal)),
        )
    # ALL <-> ANY confusion: NOT (x op ANY S) -> NOT-free x op' ANY S
    if negated and ct in FLIP:
        inv = {
            "COMPARE_LESSTHANOREQUALTO": "COMPARE_GREATERTHAN",
            "COMPARE_LESSTHAN": "COMPARE_GREATERTHANOREQUALTO",
            "COMPARE_GREATERTHAN": "COMPARE_LESSTHANOREQUALTO",
            "COMPARE_GREATERTHANOREQUALTO": "COMPARE_LESSTHAN",
            "COMPARE_EQUAL": "COMPARE_NOTEQUAL",
            "COMPARE_NOTEQUAL": "COMPARE_EQUAL",
        }[ct]
        yield (
            "a16:all>any",
            replaced(tree, p, dict(copy.deepcopy(sq), comparison_type=inv)),
        )


def _exists_rewrites(tree, p, n):
    node = n["subquery"]["node"]
    if node.get("type") != "SELECT_NODE":
        return
    w = node.get("where_clause")
    conjs = (
        w["children"]
        if (w and w.get("class") == "CONJUNCTION" and w["type"] == "CONJUNCTION_AND")
        else ([w] if w else [])
    )
    for i, cnd in enumerate(conjs):
        if (
            cnd.get("class") == "COMPARISON"
            and cnd["type"] == "COMPARE_EQUAL"
            and cnd["left"].get("class") == "COLUMN_REF"
            and cnd["right"].get("class") == "COLUMN_REF"
        ):
            rest = [k for j, k in enumerate(conjs) if j != i]
            for inner_col, outer_col in (
                (cnd["left"], cnd["right"]),
                (cnd["right"], cnd["left"]),
            ):
                inner = copy.deepcopy(node)
                inner["select_list"] = [copy.deepcopy(inner_col)]
                inner["where_clause"] = (
                    None
                    if not rest
                    else rest[0]
                    if len(rest) == 1
                    else conj("CONJUNCTION_AND", copy.deepcopy(rest))
                )
                anyq = {
                    "class": "SUBQUERY",
                    "type": "SUBQUERY",
                    "alias": "",
                    "query_location": 0,
                    "subquery_type": "ANY",
                    "subquery": {"node": inner, "named_param_map": []},
                    "child": copy.deepcopy(outer_col),
                    "comparison_type": "COMPARE_EQUAL",
                }
                if n["subquery_type"] == "EXISTS":
                    yield "a13:exists>in", replaced(tree, p, anyq)
                else:
                    yield (
                        "a13:notexists>notin",
                        replaced(tree, p, op("OPERATOR_NOT", anyq)),
                    )
            # correlation dropped
            nn = copy.deepcopy(n)
            nn["subquery"]["node"]["where_clause"] = (
                None
                if not rest
                else rest[0]
                if len(rest) == 1
                else conj("CONJUNCTION_AND", copy.deepcopy(rest))
            )
            yield "a13:drop_correlation", replaced(tree, p, nn)
            # inequality correlation
            nn = copy.deepcopy(n)
            sub = nn["subquery"]["node"]
            tgt = (
                sub["where_clause"] if not rest else sub["where_clause"]["children"][i]
            )
            tgt["type"] = "COMPARE_NOTEQUAL"
            yield "a13:corr_ne", replaced(tree, p, nn)
    if len(conjs) >= 2:
        for i in range(len(conjs)):
            nn = copy.deepcopy(n)
            kids = [k for j, k in enumerate(conjs) if j != i]
            nn["subquery"]["node"]["where_clause"] = (
                kids[0]
                if len(kids) == 1
                else conj("CONJUNCTION_AND", copy.deepcopy(kids))
            )
            yield "a13:drop_inner%d" % i, replaced(tree, p, nn)


def _join_rewrites(tree, p, n):
    cond = n["condition"]
    conjs = (
        cond["children"]
        if (cond.get("class") == "CONJUNCTION" and cond["type"] == "CONJUNCTION_AND")
        else [cond]
    )
    # find the enclosing SELECT_NODE (path prefix ending before "from_table")
    sel_path = None
    for k in range(len(p), -1, -1):
        node = get(tree, p[:k])
        if isinstance(node, dict) and node.get("type") == "SELECT_NODE":
            sel_path = p[:k]
            break
    if sel_path is None:
        return
    if len(conjs) >= 2 and n["join_type"] in ("LEFT", "RIGHT", "OUTER"):
        for i in range(len(conjs)):
            keep = [k for j, k in enumerate(conjs) if j != i]
            moved = conjs[i]
            t = copy.deepcopy(tree)
            jn = get(t, p)
            jn["condition"] = (
                copy.deepcopy(keep[0])
                if len(keep) == 1
                else conj("CONJUNCTION_AND", copy.deepcopy(keep))
            )
            sel = get(t, sel_path)
            w = sel.get("where_clause")
            sel["where_clause"] = (
                copy.deepcopy(moved)
                if w is None
                else conj("CONJUNCTION_AND", [w, copy.deepcopy(moved)])
            )
            yield "a8:on>where%d" % i, t
    sel = get(tree, sel_path)
    w = sel.get("where_clause")
    if w is not None and n["join_type"] in ("LEFT", "RIGHT", "OUTER"):
        wc = (
            w["children"]
            if (w.get("class") == "CONJUNCTION" and w["type"] == "CONJUNCTION_AND")
            else [w]
        )
        for i, cnd in enumerate(wc):
            if cnd.get("class") == "OPERATOR" and cnd["type"] == "OPERATOR_IS_NULL":
                continue
            t = copy.deepcopy(tree)
            jn = get(t, p)
            jn["condition"] = conj(
                "CONJUNCTION_AND", [jn["condition"], copy.deepcopy(cnd)]
            )
            s2 = get(t, sel_path)
            rest = [k for j, k in enumerate(wc) if j != i]
            s2["where_clause"] = (
                None
                if not rest
                else rest[0]
                if len(rest) == 1
                else conj("CONJUNCTION_AND", copy.deepcopy(rest))
            )
            yield "a8:where>on%d" % i, t
        # anti-join: c.id IS NULL -> c.<join key> IS NULL
        for i, cnd in enumerate(wc):
            if (
                cnd.get("class") == "OPERATOR"
                and cnd["type"] == "OPERATOR_IS_NULL"
                and cnd["children"][0].get("class") == "COLUMN_REF"
            ):
                ref = cnd["children"][0]["column_names"]
                for q, k in walk(n["condition"]):
                    if (
                        k.get("class") == "COLUMN_REF"
                        and k["column_names"][:1] == ref[:1]
                        and k["column_names"] != ref
                    ):
                        t = copy.deepcopy(tree)
                        s2 = get(t, sel_path)
                        w2 = s2["where_clause"]
                        tgt = w2 if len(wc) == 1 else w2["children"][i]
                        tgt["children"][0] = copy.deepcopy(k)
                        yield "a8:antijoin_key", t
                        break


def _window_a(tree, p, n):
    fn = n.get("function_name")
    if n.get("start") not in (None, "UNBOUNDED_PRECEDING") or n.get("end") not in (
        None,
        "CURRENT_ROW_RANGE",
    ):
        yield (
            "a20:default_frame",
            edited(
                tree,
                p,
                lambda x: (
                    x.__setitem__("start", "UNBOUNDED_PRECEDING"),
                    x.__setitem__("end", "CURRENT_ROW_RANGE"),
                    x.__setitem__("start_expr", None),
                    x.__setitem__("end_expr", None),
                ),
            ),
        )
    if (
        n.get("orders")
        and n.get("type") == "WINDOW_AGGREGATE"
        and n.get("start") == "UNBOUNDED_PRECEDING"
    ):
        yield (
            "a20:whole_partition",
            edited(tree, p, lambda x: x.__setitem__("end", "UNBOUNDED_FOLLOWING")),
        )
        yield (
            "a20:rows_current",
            edited(tree, p, lambda x: x.__setitem__("end", "CURRENT_ROW_ROWS")),
        )
    if fn in ("lag", "lead") and n.get("default_expr"):
        yield (
            "a20:drop_default",
            edited(tree, p, lambda x: x.__setitem__("default_expr", None)),
        )
    if fn in ("lag", "lead") and not n.get("default_expr"):
        yield (
            "a20:add_default0",
            edited(
                tree,
                p,
                lambda x: (
                    x.__setitem__("default_expr", const_int(0)),
                    x.__setitem__("offset_expr", x.get("offset_expr") or const_int(1)),
                ),
            ),
        )
    if len(n.get("orders") or []) >= 2:
        yield "a20:drop_order_tiebreak", edited(tree, p, lambda x: x["orders"].pop())
    if fn in ("first_value", "last_value"):
        other = "last_value" if fn == "first_value" else "first_value"
        yield (
            "a20:%s>%s" % (fn, other),
            edited(
                tree,
                p,
                lambda x, o=other: (
                    x.__setitem__("function_name", o),
                    x.__setitem__("type", "WINDOW_" + o.upper()),
                ),
            ),
        )


# ------------------------------------------------------------------------------------------- entry point


def _first_order(tree, which):
    if "g" in which:
        yield from ops_generic(tree)
        yield from ops_colswap(tree)
    if "a" in which:
        yield from ops_structural(tree)


def mutants(
    sql, which=("g", "a"), limit=400, order2=0, rng=None, order2_from=None, schema=None
):
    global _NN
    _NN = Resolver(parse(sql), schema) if schema is not None else None
    try:
        return _mutants(sql, which, limit, order2, rng, order2_from)
    finally:
        _NN = None


def _mutants(sql, which, limit, order2, rng, order2_from):
    """[(operator name, mutant sql)], unique by canonical form, excluding the reference itself.

    order2 > 0 adds up to that many second-order mutants (two operators at different places), sampled with rng
    from first-order trees (or from the first-order mutants named in order2_from, a set of sql texts)."""
    tree = parse(sql)
    seen = {canonical(sql)}
    out = []
    trees = []
    for name, t in _first_order(tree, which):
        try:
            s = unparse(t)
        except Exception:
            continue
        k = canonical(s)
        if k in seen:
            continue
        seen.add(k)
        out.append((name, s))
        trees.append((name, t, s))
        if len(out) >= limit:
            break
    if order2 and rng is not None and trees:
        base = [x for x in trees if order2_from is None or x[2] in order2_from] or trees
        out += _grow([(n, t) for n, t, _ in base], which, order2, rng, seen, "2:")
    return out


PER_BASE = 4


def _grow(bases, which, n, rng, seen, prefix):
    """Up to n mutants, each one operator applied to a base (name, tree) drawn with rng: a drawn base gives up to
    PER_BASE of its operator results before the next base is drawn, so only one base's results are held at a time.
    Unique by canonical form against seen, which is updated."""
    out = []
    draws = 0
    while len(out) < n and bases and draws < n * 2:
        draws += 1
        n1, t1 = bases[rng.randrange(len(bases))]
        opts = list(_first_order(t1, which))
        if not opts:
            continue
        for n2, t2 in rng.sample(opts, min(PER_BASE, len(opts))):
            try:
                s2 = unparse(t2)
            except Exception:
                continue
            k = canonical(s2)
            if k in seen:
                continue
            seen.add(k)
            out.append(("%s%s+%s" % (prefix, n1, n2), s2))
            if len(out) >= n:
                break
    return out


def grow(ref, bases, n, rng, schema=None, which=("g", "a"), seen=None):
    """Up to n mutants of the reference ref made by one more operator on queries from bases (sql texts, for example
    second-order mutants), unique by canonical form against the reference, the bases and seen."""
    global _NN
    seen = set() if seen is None else seen
    seen.add(canonical(ref))
    trees = []
    for b in sorted(set(bases)):
        seen.add(canonical(b))
        try:
            trees.append(("", parse(b)))
        except ValueError:
            continue
    _NN = Resolver(parse(ref), schema) if schema is not None else None
    try:
        return _grow(trees, which, n, rng, seen, "3:")
    finally:
        _NN = None


# ------------------------------------------------------------------------------------------- sound rewrites

SWAP_SIDES = {
    "COMPARE_LESSTHAN": "COMPARE_GREATERTHAN",
    "COMPARE_GREATERTHAN": "COMPARE_LESSTHAN",
    "COMPARE_LESSTHANOREQUALTO": "COMPARE_GREATERTHANOREQUALTO",
    "COMPARE_GREATERTHANOREQUALTO": "COMPARE_LESSTHANOREQUALTO",
    "COMPARE_EQUAL": "COMPARE_EQUAL",
    "COMPARE_NOTEQUAL": "COMPARE_NOTEQUAL",
}


def _eq_ops(tree):
    for p, n in list(walk(tree)):
        c, t = n.get("class"), n.get("type")
        if c == "COMPARISON" and t in SWAP_SIDES:
            yield (
                "eq:swap_sides",
                False,
                replaced(
                    tree,
                    p,
                    cmp(
                        SWAP_SIDES[t],
                        copy.deepcopy(n["right"]),
                        copy.deepcopy(n["left"]),
                    ),
                ),
            )
        if c == "COMPARISON" and t == "COMPARE_NOTEQUAL":
            yield (
                "eq:ne_as_not_eq",
                False,
                replaced(
                    tree,
                    p,
                    op(
                        "OPERATOR_NOT",
                        cmp(
                            "COMPARE_EQUAL",
                            copy.deepcopy(n["left"]),
                            copy.deepcopy(n["right"]),
                        ),
                    ),
                ),
            )
        if c == "CONJUNCTION" and len(n["children"]) >= 2:
            yield (
                "eq:reorder",
                False,
                edited(
                    tree, p, lambda x: x.__setitem__("children", x["children"][::-1])
                ),
            )
        if c == "BETWEEN":
            yield (
                "eq:between_spelled",
                False,
                replaced(
                    tree,
                    p,
                    conj(
                        "CONJUNCTION_AND",
                        [
                            cmp(
                                "COMPARE_GREATERTHANOREQUALTO",
                                copy.deepcopy(n["input"]),
                                copy.deepcopy(n["lower"]),
                            ),
                            cmp(
                                "COMPARE_LESSTHANOREQUALTO",
                                copy.deepcopy(n["input"]),
                                copy.deepcopy(n["upper"]),
                            ),
                        ],
                    ),
                ),
            )
        if c == "OPERATOR" and t == "OPERATOR_COALESCE" and len(n["children"]) == 2:
            a, b = n["children"]
            yield (
                "eq:coalesce_as_case",
                False,
                replaced(
                    tree,
                    p,
                    {
                        "class": "CASE",
                        "type": "CASE_EXPR",
                        "alias": "",
                        "query_location": 0,
                        "case_checks": [
                            {
                                "when_expr": op(
                                    "OPERATOR_IS_NOT_NULL", copy.deepcopy(a)
                                ),
                                "then_expr": copy.deepcopy(a),
                            }
                        ],
                        "else_expr": copy.deepcopy(b),
                    },
                ),
            )
        if (
            c == "FUNCTION"
            and n["function_name"] == "count"
            and n["children"]
            and not n.get("distinct")
            and _nn(n["children"][0], p + ("children", 0))
        ):
            yield (
                "eq:count_notnull_as_star",
                True,
                replaced(tree, p, func("count_star", [])),
            )
    for p, n in list(walk(tree)):
        if (
            n.get("type") == "SELECT_NODE"
            and _NN is not None
            and _NN.pk_only_table(n)
            and not any(
                m["type"] == "DISTINCT_MODIFIER" for m in n.get("modifiers") or []
            )
            and not n.get("group_expressions")
            and not any(
                k.get("class") in ("FUNCTION", "WINDOW")
                and k.get("function_name")
                in ("count_star", "count", "sum", "avg", "min", "max")
                for k in n.get("select_list") or []
            )
        ):
            yield (
                "eq:distinct_on_pk",
                True,
                edited(
                    tree,
                    p,
                    lambda x: x.__setitem__(
                        "modifiers",
                        (x.get("modifiers") or [])
                        + [{"type": "DISTINCT_MODIFIER", "distinct_on_targets": []}],
                    ),
                ),
            )


def eq_rewrites(sql, schema, rng, k=6):
    """[(name, sql, constraint_dependent)]: up to k sound rewrites, half constraint-dependent when available."""
    global _NN
    tree = parse(sql)
    _NN = Resolver(tree, schema)
    try:
        seen = {canonical(sql)}
        free, dep = [], []
        for name, cd, t in _eq_ops(tree):
            try:
                s = unparse(t)
            except Exception:
                continue
            key = canonical(s)
            if key in seen:
                continue
            seen.add(key)
            (dep if cd else free).append((name, s, cd))
    finally:
        _NN = None
    rng.shuffle(free)
    rng.shuffle(dep)
    out = dep[: k // 2]
    out += free[: k - len(out)]
    return out
