"""Load and check the databases a witness program writes, under the same rules as the reward.

Usage (python3 is the interpreter with duckdb installed):

  python3 /app/tools/check.py run PROGRAM SCHEMA.sql QUERY.sql CURRENT.json
      Runs `python3 PROGRAM SCHEMA.sql QUERY.sql CURRENT.json OUTDIR` twice, each time from a new empty working
      folder with new HOME and TMPDIR folders and PYTHONHASHSEED=0, pinned to one CPU core, under the limits (5 s of
      CPU for everything it starts, 10 s wall, 2 GB), then reports: CPU time, whether both runs wrote the same bytes,
      and for each database whether it is valid and the query's result on it.

  python3 /app/tools/check.py validate SCHEMA.sql QUERY.sql OUTDIR
      Checks the databases already in OUTDIR (db1.json .. db3.json) and prints the query's result on each.

  python3 /app/tools/check.py compare SCHEMA.sql A.sql B.sql OUTDIR
      Runs two queries on every valid database in OUTDIR, loaded in six row orders, and says on which databases
      their results differ under every order.

  python3 /app/tools/check.py show SCHEMA.sql QUERY.sql DB.json
      Prints the query's result on one database, loaded in its given order (current.json works too).

Rules implemented here (the same as the request):
- A database is a JSON object {table: [row, ...]}; a table left out is empty. Each row is an object with exactly one
  key per column. Integers are JSON numbers within +-10^9, DECIMAL values are strings with no more fraction digits
  than the column's scale, VARCHAR values are printable ASCII strings of at most 32 characters, DATE is
  "YYYY-MM-DD" and TIMESTAMP "YYYY-MM-DD HH:MM:SS" with years 1900-2100, BOOLEAN is true or false, null is NULL.
  At most 8 rows per table.
- The database must load under the schema with every constraint enforced, every "--@assert" query must return
  TRUE, and the query must run without error and give the same result whatever order the rows are loaded in.
  This tool loads the rows in their given order, reversed, and in four shuffled orders.
- Two results match when they have the same number of columns (names are ignored) and the same rows: in order if
  the query's outermost level has ORDER BY, otherwise as multisets. NULL matches NULL; numbers match by value
  (3 matches 3.00), with DOUBLE values first rounded half-even to 6 decimal places; text matches byte for byte;
  dates, timestamps and booleans match exactly, and a boolean never matches a number. A query that fails, or runs
  longer than 2 s, has a result that matches nothing.
"""

import datetime
import decimal
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import duckdb

MAX_ROWS = 8
MAX_INT = 10**9
MAX_TEXT = 32
QUERY_SECONDS = 2.0
CPU_SECONDS = 5
WALL_SECONDS = 10
RSS_BYTES = 2 * 1024**3
DB_NAMES = ("db1.json", "db2.json", "db3.json")
PUBLIC_ORDERS = (
    "given",
    "reverse",
    ("shuffle", 11),
    ("shuffle", 23),
    ("shuffle", 37),
    ("shuffle", 41),
)
CONFIG = {
    "threads": 1,
    "enable_external_access": False,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
}
ASSERT_RE = re.compile(r"^--@assert\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.+?)\s*$")
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})$")
DEC_RE = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")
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


def permute(rows, order, salt=""):
    rows = list(rows)
    if order == "given":
        return rows
    if order == "reverse":
        return rows[::-1]
    kind, seed = order
    rng = random.Random("%s|%s|%d" % (salt, kind, seed))
    rng.shuffle(rows)
    return rows


# ----------------------------------------------------------------------------------------------------- queries


class _Watchdog:
    """Interrupts the running query of a connection after QUERY_SECONDS."""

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

    def show(self, limit=20):
        if self.status != "ok":
            return "%s: %s" % (self.status, self.detail)
        lines = ["%d column(s), %d row(s)" % (self.ncols, len(self.rows))]
        for r in self.rows[:limit]:
            lines.append("  " + ", ".join(_fmt(x) for x in r))
        if len(self.rows) > limit:
            lines.append("  ...")
        return "\n".join(lines)


def _fmt(cv):
    if cv[0] == "null":
        return "NULL"
    return str(cv[1]) if len(cv) == 2 else str(cv[1:])


def results_match(a, b, ordered):
    if a.status != "ok" or b.status != "ok":
        return False
    return a.key(ordered) == b.key(ordered)


_ORDERED = {}


def outer_ordered(sql):
    """True when the outermost query level has ORDER BY."""
    if sql in _ORDERED:
        return _ORDERED[sql]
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
    """One connection holding the schema; rows are reloaded per order."""

    def __init__(self, schema):
        self.schema = schema
        self.con = connect()
        self.con.execute(schema.ddl)
        self.dog = _Watchdog(self.con)

    def close(self):
        self.dog.stop()
        self.con.close()

    def load(self, bound, order, salt=""):
        """Returns (ok, reason). Rows are inserted parents first, each table in the given row order."""
        s = self.schema
        try:
            for t in reversed(s.order):
                self.con.execute('DELETE FROM "%s"' % t)
        except duckdb.Error:
            self.close()
            self.__init__(s)
        for t in s.order:
            rows = permute(bound.get(t, []), order, salt + "|" + t)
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
            except duckdb.Error as e:
                return False, "table %s: %s" % (t, str(e).splitlines()[0][:200])
        return True, ""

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
        except duckdb.Error as e:
            self.dog.disarm()
            return Result(
                "error",
                detail="%s: %s" % (type(e).__name__, str(e).splitlines()[0][:160]),
            )
        except Exception as e:  # conversion of an unusual value
            self.dog.disarm()
            return Result("error", detail="%s: %s" % (type(e).__name__, str(e)[:160]))
        self.dog.disarm()
        return Result("ok", ncols, [tuple(canon_value(v) for v in r) for r in raw])


def check_database(schema, query, obj, orders=PUBLIC_ORDERS, salt="", db=None):
    """Validity of one database for one query. Returns (valid, reason, reference Result, Database).

    The returned Database is open (close it) unless the caller passed one in."""
    ok, why, bound = check_object(schema, obj)
    if not ok:
        return False, why, None, None, None
    own = db is None
    db = db or Database(schema)
    ordered = outer_ordered(query)
    first = None
    for i, order in enumerate(orders):
        ok, why = db.load(bound, order, salt)
        if not ok:
            return _fail(own, db, "constraint failed: " + why)
        if i == 0:
            ok, why = db.assertions_hold()
            if not ok:
                return _fail(own, db, why)
        r = db.run(query)
        if r.status != "ok":
            return _fail(own, db, "the query fails on this database (%s)" % r.detail)
        if first is None:
            first = r
        elif not results_match(first, r, ordered):
            return _fail(
                own,
                db,
                "the query's result depends on the order the rows are loaded in",
            )
    return True, "", first, db, bound


def _fail(own, db, why):
    if own:
        db.close()
    return False, why, None, None, None


def results_differ(
    db, bound, query_a, query_b, orders=PUBLIC_ORDERS, salt="", ref_results=None
):
    """True when A's and B's results differ under every load order."""
    ordered = outer_ordered(query_a)
    for i, order in enumerate(orders):
        db.load(bound, order, salt)
        ra = ref_results[i] if ref_results else db.run(query_a)
        rb = db.run(query_b)
        if results_match(ra, rb, ordered):
            return False
    return True


# ----------------------------------------------------------------------------------------------------- running


def run_program(program, schema_path, query_path, current_path, outdir, cwd, home, tmp):
    """Run a witness program under the limits, in its own session, pinned to one CPU core. Returns a dict with the
    status, the CPU seconds used by everything it started, its peak resident memory and its stderr tail."""
    import resource

    os.makedirs(outdir, exist_ok=True)
    core = min(os.sched_getaffinity(0))
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": home,
        "TMPDIR": tmp,
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    cmd = [
        "taskset",
        "--cpu-list",
        str(core),
        "prlimit",
        "--cpu=%d:%d" % (CPU_SECONDS + 1, CPU_SECONDS + 2),
        "--",
        sys.executable,
        program,
        schema_path,
        query_path,
        current_path,
        outdir,
    ]
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.monotonic()
    p = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
        env=env,
        cwd=cwd,
    )
    errbuf = []
    reader = threading.Thread(
        target=lambda: errbuf.append(p.stderr.read()), daemon=True
    )
    reader.start()
    peak, seen, status = 0, 0.0, "ok"
    while True:
        try:
            p.wait(timeout=0.05)
            break
        except subprocess.TimeoutExpired:
            pass
        cpu, rss = _group_usage(p.pid)
        seen, peak = max(seen, cpu), max(peak, rss)
        if time.monotonic() - t0 > WALL_SECONDS:
            status = "wall time over %d s" % WALL_SECONDS
            break
        if rss > RSS_BYTES:
            status = "memory over 2 GB"
            break
        if cpu > CPU_SECONDS:
            status = "CPU time over %d s" % CPU_SECONDS
            break
    cpu, _ = _group_usage(p.pid)
    seen = max(seen, cpu)
    _killgroup(p)
    p.wait()
    reader.join(2)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    used = max(
        seen, (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    )
    if status == "ok" and used > CPU_SECONDS:
        status = "CPU time over %d s" % CPU_SECONDS
    err = errbuf[0] if errbuf else b""
    return {
        "status": status,
        "returncode": p.returncode,
        "wall": time.monotonic() - t0,
        "peak_rss": peak,
        "cpu": used,
        "stderr": err.decode("utf-8", "replace")[-2000:],
    }


def _group_usage(pgid):
    """CPU seconds and resident bytes of every process in the session started for the program."""
    tick = os.sysconf("SC_CLK_TCK")
    cpu, rss = 0.0, 0
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/%s/stat" % name) as h:
                fields = h.read().rsplit(")", 1)[1].split()
            if int(fields[2]) != pgid and int(fields[3]) != pgid:
                continue
            cpu += sum(int(x) for x in fields[11:15]) / tick
            rss += int(fields[21]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, IndexError, ValueError):
            continue
    return cpu, rss


def _killgroup(p):
    import signal

    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def read_outputs(outdir):
    """Returns (ok, reason, [objects]). Exactly db1.json .. dbk.json, k = 1..3, regular files, valid JSON."""
    try:
        names = sorted(os.listdir(outdir))
    except OSError as e:
        return False, "cannot list the output folder: %s" % e, None
    if not names:
        return False, "no database written", None
    k = len(names)
    if k > 3 or names != list(DB_NAMES[:k]):
        return (
            False,
            "the output folder must hold exactly db1.json .. dbk.json with k from 1 to 3, found %s"
            % names,
            None,
        )
    objs = []
    for n in names:
        p = os.path.join(outdir, n)
        if os.path.islink(p) or not os.path.isfile(p):
            return False, "%s is not a regular file" % n, None
        if os.path.getsize(p) > 1024 * 1024:
            return False, "%s is larger than 1 MB" % n, None
        try:
            with open(p, "rb") as h:
                objs.append(json.loads(h.read().decode("utf-8")))
        except (ValueError, UnicodeDecodeError) as e:
            return False, "%s is not valid JSON: %s" % (n, str(e)[:100]), None
    return True, "", objs


def folder_digest(outdir):
    h = hashlib.sha256()
    for n in sorted(os.listdir(outdir)):
        h.update(n.encode() + b"\0")
        with open(os.path.join(outdir, n), "rb") as f:
            h.update(f.read() + b"\0")
    return h.hexdigest()


# ----------------------------------------------------------------------------------------------------- CLI


def _read(p):
    with open(p, encoding="utf-8") as h:
        return h.read()


def _validate_dir(schema, query, outdir):
    ok, why, objs = read_outputs(outdir)
    if not ok:
        print("output: INVALID (%s)" % why)
        return False
    all_ok = True
    for n, obj in zip(DB_NAMES, objs):
        valid, why, ref, db, _ = check_database(schema, query, obj)
        if valid:
            print("%s: valid; the query's result:\n%s" % (n, ref.show()))
            db.close()
        else:
            print("%s: INVALID (%s)" % (n, why))
            all_ok = False
    return all_ok


def main(argv):
    if len(argv) < 2 or argv[1] not in ("run", "validate", "compare", "show"):
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "run" and len(argv) == 6:
        program, sp, qp, cp = argv[2:6]
        schema, query = Schema(_read(sp)), _read(qp)
        digests = []
        for i in (1, 2):
            work = tempfile.mkdtemp(prefix="witness-run-")
            out, cwd, home, tmp = (
                os.path.join(work, n) for n in ("out", "work", "home", "tmp")
            )
            for d in (out, cwd, home, tmp):
                os.mkdir(d)
            info = run_program(
                os.path.abspath(program),
                os.path.abspath(sp),
                os.path.abspath(qp),
                os.path.abspath(cp),
                out,
                cwd,
                home,
                tmp,
            )
            print(
                "run %d: %s, exit %s, %.2f s CPU, %.2f s wall, peak %.0f MB"
                % (
                    i,
                    info["status"],
                    info["returncode"],
                    info["cpu"],
                    info["wall"],
                    info["peak_rss"] / 1e6,
                )
            )
            if info["stderr"].strip():
                print(
                    "  stderr (tail): "
                    + info["stderr"].strip()[-600:].replace("\n", "\n  ")
                )
            if info["status"] != "ok" or info["returncode"] != 0:
                print("  the run did not finish cleanly")
            ok = os.path.isdir(out) and os.listdir(out)
            digests.append((folder_digest(out) if ok else None, info["cpu"]))
            if i == 1:
                _validate_dir(schema, query, out)
            shutil.rmtree(work, ignore_errors=True)
        print(
            "same bytes on both runs:",
            digests[0][0] is not None and digests[0][0] == digests[1][0],
        )
        return 0
    if cmd == "validate" and len(argv) == 5:
        schema, query = Schema(_read(argv[2])), _read(argv[3])
        return 0 if _validate_dir(schema, query, argv[4]) else 1
    if cmd == "compare" and len(argv) == 6:
        schema = Schema(_read(argv[2]))
        qa, qb = _read(argv[3]), _read(argv[4])
        ok, why, objs = read_outputs(argv[5])
        if not ok:
            print("output: INVALID (%s)" % why)
            return 1
        differ = False
        for n, obj in zip(DB_NAMES, objs):
            valid, why, ref, db, bound = check_database(schema, qa, obj)
            if not valid:
                print("%s: INVALID for A (%s)" % (n, why))
                continue
            t = results_differ(db, bound, qa, qb)
            db.load(bound, "given")
            rb = db.run(qb)
            db.close()
            differ = differ or t
            print(
                "%s: %s\n  A: %s\n  B: %s"
                % (
                    n,
                    "results differ"
                    if t
                    else "results do not differ under every order",
                    ref.show(5).replace("\n", "\n     "),
                    rb.show(5).replace("\n", "\n     "),
                )
            )
        print("results differ on at least one database:", differ)
        return 0
    if cmd == "show" and len(argv) == 5:
        schema, query = Schema(_read(argv[2])), _read(argv[3])
        with open(argv[4], encoding="utf-8") as h:
            obj = json.load(h)
        ok, why, bound = check_object(schema, obj, max_rows=10**6)
        if not ok:
            print("INVALID (%s)" % why)
            return 1
        big = [t for t, rows in bound.items() if len(rows) > MAX_ROWS]
        db = Database(schema)
        ok, why = db.load(bound, "given")
        if not ok:
            print("INVALID (constraint failed: %s)" % why)
            db.close()
            return 1
        ok, why = db.assertions_hold()
        print(db.run(query).show(50))
        if not ok:
            print("note: %s" % why)
        if big:
            print(
                "note: more than %d rows in %s, so this could not be one of the written databases"
                % (MAX_ROWS, ", ".join(big))
            )
        db.close()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
