"""The rules a written database is held to, and how two query results are compared.

A database is a JSON object {table: [row, ...]}; a table left out is empty. Each row is an object with exactly one
key per column. Integers are JSON numbers within +-10^9, DECIMAL values are strings with no more fraction digits than
the column's scale, VARCHAR values are printable ASCII strings of at most 32 characters, DATE is "YYYY-MM-DD" and
TIMESTAMP "YYYY-MM-DD HH:MM:SS" with years 1900-2100, BOOLEAN is true or false, null is NULL. At most 6 rows per
table and at most 2 databases per reference. The database must load under the schema with every constraint
enforced, every "--@assert" query must return TRUE, and the reference must run without error and give the same result
whatever order the rows are loaded in.

Load orders: "given", "reverse", and ("shuffle", k) for k = 1 .. SHUFFLES, where shuffle k permutes each table's rows
with a generator seeded by the table name and k alone, so every copy of these rules loads the same rows in the same
order for the same k.

Two results match when they have the same number of columns (names are ignored) and the same rows: in order if the
reference's outermost level has ORDER BY, otherwise as multisets. NULL matches NULL; numbers match by value (3 matches
3.00), with DOUBLE values first rounded half-even to 6 decimal places; text matches byte for byte; dates, timestamps
and booleans match exactly, and a boolean never matches a number. A query that fails, or runs longer than 2 s, has a
result that matches nothing.
"""

import datetime
import decimal
import hashlib
import json
import math
import os
import random
import re
import stat
import sys
import threading
import time

# DuckDB's client looks for pandas on every call with parameters; it is not installed, so record that once instead of
# searching the import path again on each of the many thousands of calls made here.
sys.modules.setdefault("pandas", None)

import duckdb

MAX_ROWS = 6
MAX_DBS = 2
MAX_INT = 10**9
MAX_TEXT = 32
QUERY_SECONDS = 2.0
DB_NAMES = ("db1.json", "db2.json")
MAX_DB_BYTES = 1024 * 1024
SHUFFLES = 64
ALL_ORDERS = ("given", "reverse") + tuple(
    ("shuffle", k) for k in range(1, SHUFFLES + 1)
)
CONFIG = {
    "threads": 1,
    "enable_external_access": False,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
}
ASSERT_RE = re.compile(r"^--@assert\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+?)\s*$")
DATE_RE = re.compile(r"\A([0-9]{4})-([0-9]{2})-([0-9]{2})\Z", re.ASCII)
TS_RE = re.compile(
    r"\A([0-9]{4})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2})\Z", re.ASCII
)
DEC_RE = re.compile(r"\A-?(0|[1-9][0-9]*)(\.[0-9]+)?\Z", re.ASCII)
DECTYPE_RE = re.compile(r"^DECIMAL\((\d+),\s*(\d+)\)$")
INT_TYPES = {"INTEGER", "BIGINT", "SMALLINT", "TINYINT"}


def connect():
    return duckdb.connect(":memory:", config=dict(CONFIG))


# ----------------------------------------------------------------------------------------------------- schema


class Schema:
    """Tables, columns, constraints and assertions of a DDL text, read back from DuckDB itself."""

    def __init__(self, ddl):
        self.ddl = ddl
        self.assertions = []
        for line in ddl.splitlines():
            m = ASSERT_RE.match(line.strip())
            if m:
                self.assertions.append((m.group(1), m.group(2)))
        con = connect()
        con.execute(ddl)
        rows = con.execute(
            "SELECT table_name, table_oid FROM duckdb_tables() ORDER BY table_oid"
        ).fetchall()
        created = [r[0] for r in rows]
        self.columns = {}
        self.types = {}
        self.nullable = {}
        for t in created:
            cols = con.execute(
                "SELECT column_name, data_type, is_nullable FROM duckdb_columns() WHERE table_name = ? "
                "ORDER BY column_index",
                [t],
            ).fetchall()
            self.columns[t] = [c[0] for c in cols]
            self.types[t] = {c[0]: c[1] for c in cols}
            self.nullable[t] = {c[0]: bool(c[2]) for c in cols}
        self.pk, self.unique, self.checks, self.fks = {}, {}, {}, {}
        for t in created:
            self.pk[t], self.unique[t], self.checks[t], self.fks[t] = [], [], [], []
        cons = con.execute(
            "SELECT table_name, constraint_type, constraint_text, constraint_column_names, "
            "referenced_table, referenced_column_names FROM duckdb_constraints() "
            "ORDER BY table_name, constraint_index"
        ).fetchall()
        for t, kind, text, cols, rt, rcols in cons:
            if t not in self.columns:
                continue
            cols = list(cols or [])
            if kind == "PRIMARY KEY":
                self.pk[t] = cols
            elif kind == "UNIQUE":
                self.unique[t].append(cols)
            elif kind == "CHECK":
                self.checks[t].append(text)
            elif kind == "FOREIGN KEY" and rt:
                self.fks[t].append((cols, rt, list(rcols or [])))
            elif kind == "NOT NULL":
                for c in cols:
                    self.nullable[t][c] = False
        con.close()
        self.order = self._fk_order(created)

    def _fk_order(self, created):
        done, out = set(), []
        while len(out) < len(created):
            progress = False
            for t in created:
                if t in done:
                    continue
                parents = {rt for _, rt, _ in self.fks[t] if rt != t}
                if parents <= done:
                    out.append(t)
                    done.add(t)
                    progress = True
            if not progress:
                out.extend(t for t in created if t not in done)
                break
        return out


# ----------------------------------------------------------------------------------------------------- values


def _valid_date(y, m, d):
    try:
        datetime.date(y, m, d)
    except ValueError:
        return False
    return 1900 <= y <= 2100


def check_value(typ, v):
    """Return (ok, reason, value to bind)."""
    if v is None:
        return True, "", None
    if typ in INT_TYPES:
        if isinstance(v, bool) or not isinstance(v, int):
            return False, "integer expected", None
        if abs(v) > MAX_INT:
            return False, "integer outside +-10^9", None
        return True, "", v
    m = DECTYPE_RE.match(typ)
    if m:
        width, scale = int(m.group(1)), int(m.group(2))
        if not isinstance(v, str) or not DEC_RE.match(v):
            return False, 'DECIMAL expected as a string such as "12.50"', None
        whole, _, frac = v.lstrip("-").partition(".")
        if len(frac) > scale:
            return (
                False,
                "more fraction digits than the column's scale %d" % scale,
                None,
            )
        if len(whole.lstrip("0")) > width - scale:
            return False, "too many digits for %s" % typ, None
        if abs(decimal.Decimal(v)) > MAX_INT:
            return False, "decimal outside +-10^9", None
        return True, "", v
    if typ == "VARCHAR":
        if not isinstance(v, str):
            return False, "string expected", None
        if len(v) > MAX_TEXT:
            return False, "text longer than 32 characters", None
        if any(not (32 <= ord(ch) <= 126) for ch in v):
            return False, "text must be printable ASCII", None
        return True, "", v
    if typ == "DATE":
        if not isinstance(v, str):
            return False, "date string expected", None
        m = DATE_RE.match(v)
        if not m or not _valid_date(int(m.group(1)), int(m.group(2)), int(m.group(3))):
            return False, "date must be a real YYYY-MM-DD in 1900-2100", None
        return True, "", v
    if typ == "TIMESTAMP":
        if not isinstance(v, str):
            return False, "timestamp string expected", None
        m = TS_RE.match(v)
        if (
            not m
            or not _valid_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            or int(m.group(4)) > 23
            or int(m.group(5)) > 59
            or int(m.group(6)) > 59
        ):
            return (
                False,
                "timestamp must be a real YYYY-MM-DD HH:MM:SS in 1900-2100",
                None,
            )
        return True, "", v
    if typ == "BOOLEAN":
        if not isinstance(v, bool):
            return False, "true or false expected", None
        return True, "", v
    return False, "unsupported column type %s" % typ, None


def check_object(schema, obj, max_rows=MAX_ROWS):
    """Structure and value domains. Returns (ok, reason, {table: [tuple of bound values]})."""
    if not isinstance(obj, dict):
        return False, "a database must be a JSON object", None
    out = {}
    for t in obj:
        if t not in schema.columns:
            return False, "unknown table %r" % t, None
    for t in schema.order:
        rows = obj.get(t, [])
        if not isinstance(rows, list):
            return False, "table %s: a list of rows expected" % t, None
        if len(rows) > max_rows:
            return (
                False,
                "table %s has %d rows (at most %d)" % (t, len(rows), max_rows),
                None,
            )
        cols = schema.columns[t]
        bound = []
        for i, r in enumerate(rows):
            if not isinstance(r, dict) or set(r) != set(cols):
                return (
                    False,
                    "table %s row %d: exactly the keys %s expected" % (t, i, cols),
                    None,
                )
            vals = []
            for c in cols:
                ok, why, b = check_value(schema.types[t][c], r[c])
                if not ok:
                    return False, "table %s row %d column %s: %s" % (t, i, c, why), None
                vals.append(b)
            bound.append(tuple(vals))
        out[t] = bound
    return True, "", out


def permute(rows, order, table):
    rows = list(rows)
    if order == "given":
        return rows
    if order == "reverse":
        return rows[::-1]
    kind, k = order
    rng = random.Random("%s|%s|%d" % (table, kind, k))
    rng.shuffle(rows)
    return rows


# ----------------------------------------------------------------------------------------------------- queries


class _Watchdog:
    """Interrupts the running query of a connection after its time allowance."""

    def __init__(self, con):
        self.con = con
        self.cv = threading.Condition()
        self.due = None
        self.fired = False
        self.alive = True
        self.th = threading.Thread(target=self._loop, daemon=True)
        self.th.start()

    def _loop(self):
        with self.cv:
            while self.alive:
                if self.due is None:
                    self.cv.wait()
                    continue
                left = self.due - time.monotonic()
                if left <= 0:
                    self.fired = True
                    self.due = None
                    try:
                        self.con.interrupt()
                    except Exception:
                        pass
                    continue
                self.cv.wait(left)

    def arm(self, seconds):
        with self.cv:
            self.fired = False
            self.due = time.monotonic() + seconds
            self.cv.notify()

    def disarm(self):
        with self.cv:
            self.due = None
            fired = self.fired
            self.fired = False
            return fired

    def stop(self):
        with self.cv:
            self.alive = False
            self.cv.notify()


_Q = decimal.Decimal("0.000001")
_CTX = decimal.Context(prec=400, rounding=decimal.ROUND_HALF_EVEN)


def _num(d):
    d = d.normalize(_CTX) if isinstance(d, decimal.Decimal) else decimal.Decimal(d)
    if d == 0:
        return "0"
    return format(d, "f")


def canon_value(v):
    if v is None:
        return ("null",)
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, int):
        return ("num", _num(decimal.Decimal(v)))
    if isinstance(v, decimal.Decimal):
        return ("num", _num(v))
    if isinstance(v, float):
        if math.isnan(v):
            return ("num", "nan")
        if v in (float("inf"), float("-inf")):
            return ("num", "inf" if v > 0 else "-inf")
        return ("num", _num(decimal.Decimal(v).quantize(_Q, context=_CTX)))
    if isinstance(v, str):
        return ("text", v)
    if isinstance(v, datetime.datetime):
        return ("timestamp", v.isoformat(sep=" "))
    if isinstance(v, datetime.date):
        return ("date", v.isoformat())
    if isinstance(v, datetime.timedelta):
        return ("interval", v.days, v.seconds, v.microseconds)
    if isinstance(v, datetime.time):
        return ("time", v.isoformat())
    return ("other", repr(v))


class Result:
    __slots__ = ("detail", "ncols", "rows", "status")

    def __init__(self, status, ncols=0, rows=None, detail=""):
        self.status, self.ncols, self.rows, self.detail = status, ncols, rows, detail

    def key(self, ordered):
        if self.status != "ok":
            return None
        return (
            self.ncols,
            tuple(self.rows) if ordered else tuple(sorted(self.rows, key=repr)),
        )


def results_match(a, b, ordered):
    if a.status != "ok" or b.status != "ok":
        return False
    return a.key(ordered) == b.key(ordered)


_ORDERED = {}


def outer_ordered(sql):
    """True when the outermost query level has ORDER BY."""
    if sql not in _ORDERED:
        _ORDERED[sql] = _outer_ordered(sql)
    return _ORDERED[sql]


def _outer_ordered(sql):
    con = connect()
    try:
        j = json.loads(con.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
    finally:
        con.close()
    if j.get("error"):
        return False
    node = j["statements"][0]["node"]
    for m in node.get("modifiers") or []:
        if m.get("type") == "ORDER_MODIFIER" and m.get("orders"):
            return True
    return False


class Database:
    """One connection holding the schema; rows are reloaded for every load order."""

    SYSTEM_ERRORS = (
        duckdb.ConnectionException,
        duckdb.FatalException,
        duckdb.InternalError,
        duckdb.IOException,
        duckdb.OutOfMemoryException,
    )

    def __init__(self, schema):
        self.schema = schema
        self.con = connect()
        self.con.execute(schema.ddl)
        self.dog = _Watchdog(self.con)

    def close(self):
        self.dog.stop()
        self.con.close()

    def load(self, bound, order):
        """Returns (ok, reason). Rows are inserted parents first, each table in the load order's row order."""
        s = self.schema
        try:
            for t in reversed(s.order):
                self.con.execute('DELETE FROM "%s"' % t)
        except self.SYSTEM_ERRORS:
            raise
        except duckdb.Error:
            self.close()
            self.__init__(s)
        for t in s.order:
            rows = permute(bound.get(t, []), order, t)
            if not rows:
                continue
            cols = s.columns[t]
            one = "(" + ", ".join("CAST(? AS %s)" % s.types[t][c] for c in cols) + ")"
            sql = 'INSERT INTO "%s" (%s) VALUES %s' % (
                t,
                ", ".join('"%s"' % c for c in cols),
                ", ".join([one] * len(rows)),
            )
            try:
                self.con.execute(sql, [v for r in rows for v in r])
            except self.SYSTEM_ERRORS:
                raise
            except duckdb.Error as e:
                return False, "table %s: %s" % (t, str(e).splitlines()[0][:200])
        return True, ""

    def replay_reference(
        self,
        bound: dict[str, list[tuple[int | str | bool | None, ...]]],
        order: str | tuple[str, int],
        query: str,
        validated: Result,
        ordered: bool,
    ) -> Result:
        """Reload an already validated order and reproduce its reference answer.

        Call after check_database accepts these rows under every requested order.
        Native engine failures propagate to the caller.

        Args:
            bound: Validated table rows, with values in schema column order.
            order: Given, reverse or a seeded shuffle from the validated orders.
            query: Reference SQL used in the successful validation pass.
            validated: Successful reference result from that pass.
            ordered: Compare in sequence for outer ORDER BY, otherwise as multisets.

        Returns:
            The fresh result on the reloaded database for comparison with targets.

        Raises:
            RuntimeError: The reload fails or the reference no longer agrees.
        """
        loaded, why = self.load(bound, order)
        if not loaded:
            raise RuntimeError(f"previously valid load failed at {order!r}: {why}")
        repeated = self.run(query)
        if not results_match(validated, repeated, ordered):
            raise RuntimeError(
                f"validated reference did not reproduce at {order!r} ({repeated.status})"
            )
        return repeated

    def assertions_hold(self):
        for name, q in self.schema.assertions:
            r = self.run(q)
            if (
                r.status != "ok"
                or r.ncols != 1
                or len(r.rows) != 1
                or r.rows[0][0] != ("bool", True)
            ):
                return False, "assertion %s is not TRUE" % name
        return True, ""

    def run(self, sql, seconds=QUERY_SECONDS):
        self.dog.arm(seconds)
        t0 = time.monotonic()
        try:
            cur = self.con.execute(sql)
            raw = cur.fetchall()
            ncols = len(cur.description or [])
        except duckdb.InterruptException:
            fired = self.dog.disarm()
            if not fired and time.monotonic() - t0 < seconds:
                return self.run(sql, seconds)
            return Result("timeout", detail="longer than %.0f s" % seconds)
        except self.SYSTEM_ERRORS:
            self.dog.disarm()
            raise
        except duckdb.Error as e:
            self.dog.disarm()
            return Result(
                "error",
                detail="%s: %s" % (type(e).__name__, str(e).splitlines()[0][:160]),
            )
        except (
            ValueError,
            OverflowError,
        ) as e:  # a value DuckDB cannot hand back to Python
            self.dog.disarm()
            return Result("error", detail="%s: %s" % (type(e).__name__, str(e)[:160]))
        self.dog.disarm()
        return Result("ok", ncols, [tuple(canon_value(v) for v in r) for r in raw])


def check_database(schema, query, obj, orders, db=None):
    """Validity of one database for one reference under every load order.

    Returns (valid, reason, the reference's Result, Database, bound rows). The Database is open (close it) unless the
    caller passed one in."""
    ok, why, bound = check_object(schema, obj)
    if not ok:
        return False, why, None, None, None
    own = db is None
    db = db or Database(schema)
    ordered = outer_ordered(query)
    first = None
    for i, order in enumerate(orders):
        ok, why = db.load(bound, order)
        if not ok:
            return _fail(own, db, "constraint failed: " + why)
        if i == 0:
            ok, why = db.assertions_hold()
            if not ok:
                return _fail(own, db, why)
        r = db.run(query)
        if r.status != "ok":
            return _fail(
                own, db, "the reference fails on this database (%s)" % r.detail
            )
        if first is None:
            first = r
        elif not results_match(first, r, ordered):
            return _fail(
                own,
                db,
                "the reference's result depends on the order the rows are loaded in",
            )
    return True, "", first, db, bound


def _fail(own, db, why):
    if own:
        db.close()
    return False, why, None, None, None


def judge(schema, query, objs, queries, orders):
    """Returns (valid, reason, apart): every database must be valid for the reference, and apart[i] is True when
    query i's result differs from the reference's under every load order on at least one of the databases."""
    ordered = outer_ordered(query)
    apart = [False] * len(queries)
    db = Database(schema)
    try:
        for n, obj in enumerate(objs):
            valid, why, reference, _, bound = check_database(
                schema, query, obj, orders, db=db
            )
            if not valid:
                return False, "db%d: %s" % (n + 1, why), [False] * len(queries)
            same = [False] * len(queries)
            for o in orders:
                r0 = db.replay_reference(bound, o, query, reference, ordered)
                for i, q in enumerate(queries):
                    if (
                        not apart[i]
                        and not same[i]
                        and results_match(r0, db.run(q), ordered)
                    ):
                        same[i] = True
            for i in range(len(queries)):
                if not same[i]:
                    apart[i] = True
        return True, "", apart
    finally:
        db.close()


# ----------------------------------------------------------------------------------------------------- outputs


def read_outputs(outdir):
    """Returns (ok, reason, [objects]). Exactly db1.json, or db1.json and db2.json: regular files of valid JSON.

    Malformed JSON and inaccessible candidate entries are invalid outputs. Storage and memory failures propagate."""
    try:
        names = sorted(os.listdir(outdir))
    except (FileNotFoundError, NotADirectoryError, PermissionError) as e:
        return False, "cannot list the output folder: %s" % type(e).__name__, None
    if not names:
        return False, "no database written", None
    k = len(names)
    if k > MAX_DBS or names != list(DB_NAMES[:k]):
        return (
            False,
            "the output folder must hold exactly db1.json, or db1.json and db2.json",
            None,
        )
    objs = []
    for n in names:
        p = os.path.join(outdir, n)
        try:
            info = os.lstat(p)
            if not stat.S_ISREG(info.st_mode):
                return False, "%s is not a regular file" % n, None
            if info.st_size > MAX_DB_BYTES:
                return False, "%s is larger than 1 MB" % n, None
            with open(p, "rb") as h:
                objs.append(json.loads(h.read().decode("utf-8")))
        except (
            FileNotFoundError,
            NotADirectoryError,
            PermissionError,
            RecursionError,
            ValueError,
        ) as e:
            return (
                False,
                "%s could not be read as JSON: %s: %s"
                % (n, type(e).__name__, str(e)[:100]),
                None,
            )
    return True, "", objs


def folder_digest(outdir):
    h = hashlib.sha256()
    for n in sorted(os.listdir(outdir)):
        h.update(n.encode() + b"\0")
        with open(os.path.join(outdir, n), "rb") as f:
            h.update(f.read() + b"\0")
    return h.hexdigest()
