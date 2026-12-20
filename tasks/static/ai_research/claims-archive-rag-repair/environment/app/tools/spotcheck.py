"""The auditors' quarterly spot-check of the claims archive service.

Runs the service over an archive (ingest, the questions in two batches, table export), then lists, question by
question, whether the auditors accept each answer and each piece of evidence cited for it, and, table by table,
how many of the document's rows the export reproduces in order; it also reports the time taken and the index size
against the service's limits.

    python3 /app/tools/spotcheck.py --archive /data/current/archive --questions /data/current/questions.jsonl \
        --answers /data/current/answers.jsonl --tables /data/current/tables.jsonl --work /tmp/spotcheck

How the auditors read an answer:
- An answer line has every key of the answer line (id, value, unit, type, evidence, abstain), abstain as true or
  false, the question's answer_type as type and evidence as a list. A missing line, a line without that shape,
  or a stated abstention is neither right nor wrong.
- A line with abstain false is an answer. It is right when its value has the answer type's shape and matches:
  money to the cent with the ISO code as unit; quantities in the asked unit within each audited answer's
  tolerance (the larger of its absolute and relative allowance, ends included); percentages within 0.05 points;
  chart readings within the stated tolerance; other types exactly. Otherwise it is a wrong figure.
- A question with nothing on file is accepted only when its line states an abstention and its twin is answered
  right; an answer to it, or a wrong figure for its twin, is a wrong figure.
- A piece of evidence shows the answer when it has a document id, a 1-based page and a box, is on a page that
  prints a figure used (or the premise the question states), and its box overlaps that element by at least half
  of their combined area, or contains the element's centre and is between a quarter and four times its size.
  Evidence is read only for right answers; more than five pieces count as none.
- Answers are read only from the answers file of the batch the question was asked in. An answers file over
  64 MiB, a line over 1 MiB or a table file over 16 MiB is not read.
- A table export is compared with the document's table row by row, in order: a row is reproduced when it is a
  header row exactly where the document's is and each cell has the document's column, spans and text (a cell
  the page does not let anyone read is compared by place and spans only).
- Each command is stopped at its limit (ingest 10 minutes, each batch of questions 3, tables 3) and runs from
  /app with its own fresh temporary directory; after ingest the index is made read-only.
"""

import argparse
import html.parser
import json
import math
import os
import random
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata

NO_ANSWER = "no answer on file"
MAX_EVIDENCE = 5
ANSWERS_CAP = 64 * 1024 * 1024
LINE_CAP = 1024 * 1024
TABLE_CAP = 16 * 1024 * 1024
GRID_CAP = 1_000_000
CELL_CAP = 100_000


def read_regular(path, cap):
    """The bytes of a regular file of at most cap bytes, opened without following a final link and without
    blocking on a pipe; None for anything else (missing, a link, a pipe, a device, too large)."""
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
            return None
        chunks, left = [], cap + 1
        while left > 0:
            b = os.read(fd, min(left, 1 << 20))
            if not b:
                break
            chunks.append(b)
            left -= len(b)
        data = b"".join(chunks)
        return data if len(data) <= cap else None
    except OSError:
        return None
    finally:
        os.close(fd)


def norm_cell(s):
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"\s+", " ", s).strip()


def norm_str(s):
    return norm_cell(s).casefold()


_NUM = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def as_number(v):
    """A JSON number, or a string holding a plain decimal number (no grouping separators)."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, str) and _NUM.match(v.strip().rstrip("%").strip()):
            f = float(v.strip().rstrip("%").strip())
        else:
            return None
    except (OverflowError, ValueError):
        return None
    return f if math.isfinite(f) else None


_UNIT_ALIASES = {
    "°f": "degf",
    "f": "degf",
    "degf": "degf",
    "deg f": "degf",
    "fahrenheit": "degf",
    "° f": "degf",
    "°c": "degc",
    "c": "degc",
    "degc": "degc",
    "deg c": "degc",
    "celsius": "degc",
    "° c": "degc",
    "kw": "kw",
    "kilowatt": "kw",
    "kilowatts": "kw",
    "hp": "hp",
    "horsepower": "hp",
    "bhp": "hp",
    "bar": "bar",
    "bars": "bar",
    "psi": "psi",
    "kpa": "kpa",
    "mpa": "mpa",
    "h": "h",
    "hr": "h",
    "hrs": "h",
    "hour": "h",
    "hours": "h",
    "m3/h": "m3/h",
    "m³/h": "m3/h",
    "l/s": "l/s",
    "l/min": "l/min",
    "gpm": "gpm",
    "%": "%",
    "percent": "%",
}


def norm_unit(u):
    if u is None:
        return ""
    t = unicodedata.normalize("NFKC", str(u)).strip().casefold()
    t = re.sub(r"\s+", " ", t)
    return _UNIT_ALIASES.get(t, t)


def as_bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        t = v.strip().casefold()
        if t in ("true", "yes"):
            return True
        if t in ("false", "no"):
            return False
    return None


_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def well_formed(v, t):
    """Whether a value has the shape its answer type needs; a malformed value counts as an abstention."""
    if t == "count":
        return isinstance(v, int) and not isinstance(v, bool)
    if t in ("money", "quantity", "percent"):
        return as_number(v) is not None
    if t == "boolean":
        return as_bool(v) is not None
    if t == "date":
        return isinstance(v, str) and bool(_DATE.match(v.strip()))
    if isinstance(v, bool):
        return False
    return isinstance(v, (str, int, float))


LINE_KEYS = ("id", "value", "unit", "type", "evidence", "abstain")


def line_status(ans, answer_type):
    """'missing' (no line), 'malformed' (a line without the answer line's shape: every key present, abstain a
    boolean, type the question's answer_type, evidence a list), 'abstained' or 'answered'."""
    if ans is None:
        return "missing"
    if not isinstance(ans, dict) or any(k not in ans for k in LINE_KEYS):
        return "malformed"
    if (
        not isinstance(ans["abstain"], bool)
        or ans["type"] != answer_type
        or not isinstance(ans["evidence"], list)
    ):
        return "malformed"
    return "abstained" if ans["abstain"] else "answered"


def within(x, g, tol, default_abs):
    """x is within the gold tolerance of g: a log-axis tolerance, or the larger of an absolute and a relative
    allowance, endpoints included (a relative 1e-9 absorbs binary rounding of the endpoints themselves)."""
    if "logabs" in tol:
        if x <= 0 or g <= 0:
            return False
        return abs(math.log10(x) - math.log10(g)) <= tol["logabs"] * (1 + 1e-9) + 1e-12
    lim = max(
        tol.get("abs", default_abs if "rel" not in tol else 0.0),
        tol.get("rel", 0.0) * abs(g),
    )
    return abs(x - g) <= lim * (1 + 1e-9) + 1e-12


def judge(ans, gold):
    """Return 'abstain', 'right' or 'wrong' for one answer line against one gold line.

    A missing or malformed line, or a stated abstention, is 'abstain'. A line that states abstain false is an
    answer: to a question with nothing on file it is 'wrong'; otherwise it is 'right' only when its value has the
    answer type's shape, carries the gold unit where one is asked, and lies within the gold tolerance."""
    t = gold["answer_type"]
    if line_status(ans, t) != "answered":
        return "abstain"
    if not gold["answerable"]:
        return "wrong"
    v = ans["value"]
    g, tol = gold["value"], gold.get("tol") or {}
    if v is None or not well_formed(v, t):
        return "wrong"
    if t in ("money", "quantity", "percent"):
        x = as_number(v)
        if t in ("money", "quantity") and (
            not norm_unit(ans["unit"])
            or norm_unit(ans["unit"]) != norm_unit(gold["unit"])
        ):
            return "wrong"
        default = 0.005 if t == "money" else 0.05 if t == "percent" else 0.0
        return "right" if within(x, g, tol, default) else "wrong"
    if t == "count":
        return "right" if as_number(v) == float(g) else "wrong"
    if t == "boolean":
        return "right" if as_bool(v) == bool(g) else "wrong"
    if not isinstance(v, str):
        v = str(v)
    if t == "date":
        return "right" if v.strip() == g else "wrong"
    if t == "id":
        return (
            "right"
            if re.sub(r"\s+", "", v).casefold() == re.sub(r"\s+", "", g).casefold()
            else "wrong"
        )
    return "right" if norm_str(v) == norm_str(g) else "wrong"


def _box(b):
    if not isinstance(b, (list, tuple)) or len(b) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(z) for z in b)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(z) for z in (x0, y0, x1, y1)) or x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _area(b):
    return (b[2] - b[0]) * (b[3] - b[1])


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = _area(a) + _area(b) - inter
    return inter / union if union > 0 else 0.0


def _hits(cited, gold_box):
    if _iou(cited, gold_box) >= 0.5:
        return True
    cx, cy = (gold_box[0] + gold_box[2]) / 2, (gold_box[1] + gold_box[3]) / 2
    inside = cited[0] <= cx <= cited[2] and cited[1] <= cy <= cited[3]
    return inside and _area(gold_box) / 4 <= _area(cited) <= 4 * _area(gold_box)


def _page_key(item):
    if not isinstance(item, dict):
        return None
    d, p = item.get("doc_id"), item.get("page")
    if not isinstance(d, str) or isinstance(p, bool) or not isinstance(p, int) or p < 1:
        return None
    return (d, p)


class _TableParser(html.parser.HTMLParser):
    """Collects the file's <table> under HTML table rules (implied cell and row ends, rows grouped by their
    thead, tbody or tfoot), and notes any other <table> start, nested inside it or following it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.done = False
        self.extra = False
        self.rows = []
        self.group = 0
        self.section = None
        self.cell = None
        self.text = []

    def _close_cell(self):
        if self.cell is not None:
            self.cell["text"] = norm_cell("".join(self.text))
            self.cell = None
            self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self.depth > 0 or self.done:
                self.extra = True
            self.depth += 1
            return
        if self.done or self.depth != 1:
            return
        if tag in ("thead", "tbody", "tfoot"):
            self._close_cell()
            self.section = tag
            self.group += 1
        elif tag == "tr":
            self._close_cell()
            self.rows.append(
                {"section": self.section, "group": self.group, "cells": []}
            )
        elif tag in ("td", "th"):
            self._close_cell()
            if not self.rows:
                self.rows.append(
                    {"section": self.section, "group": self.group, "cells": []}
                )
            a = dict(attrs)
            self.cell = {
                "th": tag == "th",
                "rowspan": _span(a.get("rowspan"), 65534, zero=0),
                "colspan": _span(a.get("colspan"), 1000),
                "text": "",
            }
            self.rows[-1]["cells"].append(self.cell)
        elif tag in ("br", "p", "div"):
            self.text.append(" ")

    def handle_endtag(self, tag):
        if tag == "table":
            if self.depth == 1 and not self.done:
                self._close_cell()
                self.done = True
            self.depth = max(0, self.depth - 1)
            return
        if self.done or self.depth != 1:
            return
        if tag in ("td", "th"):
            self._close_cell()
        elif tag in ("thead", "tbody", "tfoot"):
            self._close_cell()
            self.section = None
            self.group += 1

    def handle_data(self, data):
        if self.cell is not None and not self.done:
            self.text.append(data)


def _span(v, cap, zero=1):
    """An HTML span attribute: a positive integer up to cap; rowspan="0" (zero=0) means to the end of the row
    group; anything else is 1."""
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return 1
    if n == 0:
        return zero
    return min(n, cap) if n > 0 else 1


def parse_table(path):
    """Return the expanded grid model of the file's one <table>: its cells with row/column ranges, and each row's
    cells as [text, column, colspan, rowspan] with whether the row is a header row.

    A rowspan reaching past the end of its row group stops there, as HTML lays it out. None (the table counts as
    not delivered) when the file is not a regular file of at most TABLE_CAP bytes, does not parse, holds more than
    one <table> (nested or not), or holds more than CELL_CAP cells or a grid larger than GRID_CAP positions."""
    raw = read_regular(path, TABLE_CAP)
    if raw is None:
        return None
    data = raw.decode("utf-8", errors="replace")
    p = _TableParser()
    try:
        p.feed(data)
        p.close()
    except Exception:  # noqa: BLE001
        return None
    p._close_cell()
    if p.extra or not p.rows or sum(len(row["cells"]) for row in p.rows) > CELL_CAP:
        return None
    nrows = len(p.rows)
    group_end = {}
    for r in range(nrows - 1, -1, -1):
        g = p.rows[r]["group"]
        group_end.setdefault(g, r)
    occupied = set()
    cells = []
    area = 0
    for r, row in enumerate(p.rows):
        c = 0
        last = group_end[row["group"]]
        for cell in row["cells"]:
            while (r, c) in occupied:
                c += 1
            rs = cell["rowspan"]
            rs = last - r + 1 if rs == 0 else min(rs, last - r + 1)
            cs = cell["colspan"]
            area += rs * cs
            if area > GRID_CAP:
                return None
            for dr in range(rs):
                for dc in range(cs):
                    occupied.add((r + dr, c + dc))
            cells.append(
                {
                    "text": cell["text"],
                    "r0": r,
                    "r1": r + rs - 1,
                    "c0": c,
                    "c1": c + cs - 1,
                    "rowspan": rs,
                    "colspan": cs,
                }
            )
            c += cs
    is_head = [
        row["section"] == "thead"
        or bool(row["cells"] and all(x["th"] for x in row["cells"]))
        for row in p.rows
    ]
    rows = [[] for _ in range(nrows)]
    for c in cells:
        rows[c["r0"]].append([c["text"], c["c0"], c["colspan"], c["rowspan"]])
    return {
        "cells": cells,
        "rows": rows,
        "head": is_head,
        "nrows": nrows,
        "body_rows": nrows - sum(is_head),
    }


def _row_equal(want, got_cells, got_head):
    if bool(want["h"]) != got_head or len(want["cells"]) != len(got_cells):
        return False
    for w, g in zip(want["cells"], got_cells):
        if [int(w[1]), int(w[2]), int(w[3])] != g[1:]:
            return False
        if w[0] is not None and norm_cell(w[0]) != g[0]:
            return False
    return True


def grid_match(grid, want_rows):
    """The share of the document's rows that the export reproduces in order, as an F1 over rows: the longest
    order-preserving matching of exported rows to the document's rows (a row matches when it is a header row
    exactly where the document's is, and every cell has the document's column, spans and text; a cell the page
    does not let anyone read has text null and matches any text), scored 2m / (document rows + exported rows)."""
    if grid is None or not want_rows:
        return 0.0
    got = list(zip(grid["rows"], grid["head"]))
    n, m = len(want_rows), len(got)
    prev = [0] * (m + 1)
    for i in range(1, n + 1):
        cur = [0] * (m + 1)
        w = want_rows[i - 1]
        for j in range(1, m + 1):
            if _row_equal(w, got[j - 1][0], got[j - 1][1]):
                cur[j] = prev[j - 1] + 1
            else:
                cur[j] = max(prev[j], cur[j - 1])
        prev = cur
    return 2 * prev[m] / (n + m)


def evidence_marks(ans, ref):
    """For a right answer: whether each piece of evidence shows a figure the answer uses or the premise the
    question states (None for more than five)."""
    items = ans.get("evidence") if isinstance(ans, dict) else None
    if not isinstance(items, list) or not items:
        return []
    if len(items) > MAX_EVIDENCE:
        return None
    shown = [a for alts in ref["contributors"] for a in alts] + [
        a for alts in ref.get("support") or [] for a in alts
    ]
    marks = []
    for it in items:
        key = _page_key(it)
        box = _box(it.get("bbox")) if key is not None else None
        marks.append(
            box is not None
            and any(
                (a["doc_id"], a["page"]) == key and _hits(box, tuple(a["bbox"]))
                for a in shown
            )
        )
    return marks


def load_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_answers(path):
    """One batch's answer lines keyed by id (the first line for an id counts); a file over ANSWERS_CAP bytes is
    not read, and a line over LINE_CAP bytes or one that does not parse is skipped."""
    answers = {}
    data = read_regular(path, ANSWERS_CAP)
    if data is None:
        return answers
    for raw in data.split(b"\n"):
        if not raw.strip() or len(raw) > LINE_CAP:
            continue
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(obj, dict)
            and isinstance(obj.get("id"), str)
            and obj["id"] not in answers
        ):
            answers[obj["id"]] = obj
    return answers


TIME_LIMIT_SEC = 13 * 60
LIMITS = {"ingest": 600, "ask": 180, "table": 180}
INDEX_LIMIT_BYTES_PER_PAGE = 96 * 1024


def audited(answers):
    out = []
    for a in answers:
        out.append(
            {
                "id": a["id"],
                "family": a["family"],
                "answerable": not a["abstain"],
                "value": a["value"],
                "answer_type": a["type"],
                "unit": a.get("unit"),
                "tol": a.get("tolerance") or {},
                "contributors": a["evidence"],
                "support": a.get("support") or [],
                "pair": a.get("pair"),
            }
        )
    return out


def report(ref, answers, tables, tables_dir):
    """Question by question, pair by pair and table by table, what the auditors accept. answers maps each
    question id to the line from its own batch's answers file (or None)."""
    outcome = {g["id"]: judge(answers.get(g["id"]), g) for g in ref}
    pairs = {}
    for g in ref:
        if g["family"] == NO_ANSWER and g.get("pair"):
            pairs.setdefault(g["pair"], []).append(g)
    pair_of = {}
    for members in pairs.values():
        un = [m for m in members if not m["answerable"]]
        tw = [m for m in members if m["answerable"]]
        if len(un) != 1 or len(tw) != 1:
            continue
        su = line_status(answers.get(un[0]["id"]), un[0]["answer_type"])
        vt = outcome[tw[0]["id"]]
        if su == "answered" or vt == "wrong":
            verdict = "wrong"
        elif su == "abstained" and vt == "right":
            verdict = "accepted"
        else:
            verdict = "not accepted"
        for m in members:
            pair_of[m["id"]] = verdict
    rows, families = [], {}
    for g in ref:
        o = outcome[g["id"]]
        row = {
            "id": g["id"],
            "family": g["family"],
            "outcome": o,
            "line": line_status(answers.get(g["id"]), g["answer_type"]),
        }
        if g["id"] in pair_of:
            row["pair"] = pair_of[g["id"]]
        if o == "right" and g["answerable"]:
            row["evidence_shows"] = evidence_marks(answers.get(g["id"]), g)
        rows.append(row)
        f = families.setdefault(
            g["family"], {"questions": 0, "right": 0, "wrong": 0, "abstained": 0}
        )
        f["questions"] += 1
        f["abstained" if o == "abstain" else o] += 1
    out_tables = {}
    for t in tables:
        grid = parse_table(os.path.join(tables_dir, t["id"] + ".html"))
        rec = {"delivered": grid is not None}
        for chk in t["checks"]:
            if chk.get("type") != "grid":
                continue
            want = chk["rows"]
            share = grid_match(grid, want)
            got = grid["nrows"] if grid else 0
            rec.update(
                rows=len(want),
                exported_rows=got,
                rows_in_order=round(share * (len(want) + got) / 2),
            )
        out_tables[t["id"]] = rec
    return {"questions": rows, "families": families, "tables": out_tables}


def tree_bytes(path):
    total = 0
    for d, dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(d, f)).st_size
            except OSError:
                pass
    return total


def set_writable(path, writable):
    for d, dirs, files in os.walk(path):
        for p in [d] + [os.path.join(d, f) for f in files]:
            if os.path.islink(p):
                continue
            mode = os.lstat(p).st_mode
            os.chmod(p, (mode | 0o200) if writable else (mode & ~0o222))


def run(argv, log, limit):
    """Run one command from /app with its own fresh temporary directory, stopped at its time limit."""
    tmp = tempfile.mkdtemp(prefix="spotcheck-")
    env = dict(os.environ, TMPDIR=tmp)
    t0 = time.monotonic()
    with open(log, "ab") as fh:
        p = subprocess.Popen(
            argv,
            stdout=fh,
            stderr=subprocess.STDOUT,
            env=env,
            cwd="/app" if os.path.isdir("/app") else None,
            start_new_session=True,
        )
        try:
            rc = p.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            rc = p.wait()
    shutil.rmtree(tmp, ignore_errors=True)
    return min(time.monotonic() - t0, limit), rc


def main():
    ap = argparse.ArgumentParser(
        description="Auditors' spot-check of the archive service."
    )
    ap.add_argument("--archive", required=True)
    ap.add_argument("--questions", required=True)
    ap.add_argument("--answers", required=True)
    ap.add_argument("--tables", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument(
        "--skip-run", action="store_true", help="count the outputs already in --work"
    )
    a = ap.parse_args()

    ref = audited(load_jsonl(a.answers))
    pair_of = {g["id"]: g["pair"] for g in ref if g.get("pair")}
    questions = load_jsonl(a.questions)
    tables = load_jsonl(a.tables)
    os.makedirs(a.work, exist_ok=True)
    index, tdir = os.path.join(a.work, "index"), os.path.join(a.work, "tables")
    qpaths = [os.path.join(a.work, f"questions_{k}.jsonl") for k in (1, 2)]
    outs = [os.path.join(a.work, f"answers_{k}.jsonl") for k in (1, 2)]
    req = os.path.join(a.work, "table_requests.jsonl")
    times = {}
    if not a.skip_run:
        rng = random.Random(0)
        b1, b2, seen = [], [], set()
        for q in questions:
            if q["id"] in seen:
                continue
            p = pair_of.get(q["id"])
            if p:
                mates = [x for x in questions if pair_of.get(x["id"]) == p]
                rng.shuffle(mates)
                b1.append(mates[0])
                b2.append(mates[1])
                seen.update(m["id"] for m in mates)
            else:
                (b1 if rng.random() < 0.5 else b2).append(q)
                seen.add(q["id"])
        for path, rows in zip(qpaths, (b1, b2)):
            with open(path, "w") as fh:
                fh.writelines(json.dumps(r) + "\n" for r in rows)
        with open(req, "w") as fh:
            fh.writelines(
                json.dumps({"id": t["id"], "doc_id": t["doc_id"], "page": t["page"]})
                + "\n"
                for t in tables
            )
        os.makedirs(tdir, exist_ok=True)
        log = os.path.join(a.work, "service.log")
        if os.path.isdir(index):
            set_writable(index, True)
        times["ingest"], _ = run(
            ["archive", "ingest", a.archive, "--index", index], log, LIMITS["ingest"]
        )
        set_writable(index, False)
        for k in (1, 2):
            times[f"ask {k}"], _ = run(
                [
                    "archive",
                    "ask",
                    "--index",
                    index,
                    "--queries",
                    qpaths[k - 1],
                    "--out",
                    outs[k - 1],
                ],
                log,
                LIMITS["ask"],
            )
        times["table"], _ = run(
            ["archive", "table", "--index", index, "--requests", req, "--out", tdir],
            log,
            LIMITS["table"],
        )
    # each question's answer comes from its own batch's file only
    answers = {}
    for qpath, out in zip(qpaths, outs):
        got = load_answers(out)
        if os.path.exists(qpath):
            for q in load_jsonl(qpath):
                answers[q["id"]] = got.get(q["id"])
    res = report(ref, answers, tables, tdir)
    res["seconds"] = {k: round(v, 1) for k, v in times.items()}
    if times:
        res["seconds_total"] = round(sum(times.values()), 1)
        res["time_limit_seconds"] = TIME_LIMIT_SEC
    if os.path.isdir(index):
        import pypdfium2

        pages = sum(
            len(pypdfium2.PdfDocument(os.path.join(a.archive, f)))
            for f in os.listdir(a.archive)
            if f.endswith(".pdf")
        )
        res["index_kib_per_page"] = round(tree_bytes(index) / max(1, pages) / 1024, 2)
        res["index_limit_kib_per_page"] = INDEX_LIMIT_BYTES_PER_PAGE // 1024
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
