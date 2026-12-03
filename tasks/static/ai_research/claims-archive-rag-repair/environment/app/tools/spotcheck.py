"""The auditors' quarterly spot-check of the claims archive service.

Runs the service over an archive (ingest, the questions in two batches, table export), then lists, question by
question, whether the auditors accept each answer and each piece of evidence cited for it, and which of their
checks each exported table passes; it also reports the time taken and the index size against the service's limits.

    python3 /app/tools/spotcheck.py --archive /data/current/archive --questions /data/current/questions.jsonl \
        --answers /data/current/answers.jsonl --tables /data/current/tables.jsonl --work /tmp/spotcheck

How the auditors read an answer:
- An answer is right when its value matches: money to the cent with the ISO code as unit; quantities in the
  asked unit within each audited answer's tolerance; percentages within 0.05 points; chart readings within the
  stated tolerance; other types exactly. An abstention or a malformed line is neither right nor wrong.
- A question with nothing on file is accepted only when the service says it abstains on it and answers its twin
  right; an answer to it, or a wrong figure for its twin, is a wrong figure.
- A piece of evidence shows the answer when it is on a page that prints a figure used and its box overlaps that
  figure's element by at least half of their combined area, or contains the element's centre and is between a
  quarter and four times its size. Evidence is read only for right answers; more than five pieces count as none.
- Each command is stopped at its limit (ingest 10 minutes, each batch of questions 3, tables 3) and runs with its
  own fresh temporary directory; after ingest the index is made read-only.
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
import subprocess
import sys
import tempfile
import time
import unicodedata

NO_ANSWER = "no answer on file"
MAX_EVIDENCE = 5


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


def classify(ans, ref):
    """Return 'abstain', 'right' or 'wrong' for one answer line against one ref line."""
    if not isinstance(ans, dict) or ans.get("abstain") is True:
        return "abstain"
    if ans.get("abstain") not in (False, None):
        return "abstain"
    v = ans.get("value")
    if v is None:
        return "abstain"
    t, g, tol = ref["answer_type"], ref["value"], ref.get("tol") or {}
    # An answer line states "abstain": false and the question's type; a quantity states its unit.
    if ans.get("abstain") is not False or ans.get("type") != t:
        return "abstain"
    if not well_formed(v, t):
        return "abstain"
    if t == "quantity" and not norm_unit(ans.get("unit")):
        return "abstain"
    if not ref["answerable"]:
        return "wrong"
    if t in ("money", "quantity", "percent"):
        x = as_number(v)
        if norm_unit(ans.get("unit")) != norm_unit(ref["unit"]) and t != "percent":
            return "wrong"
        if "logabs" in tol:
            # a value read from a chart with a logarithmic value axis: the tolerance is in decades
            if x <= 0 or g <= 0:
                return "wrong"
            ok = abs(math.log10(x) - math.log10(g)) <= tol["logabs"] + 1e-12
            return "right" if ok else "wrong"
        if "rel" in tol:
            lim = tol["rel"] * abs(g) if g != 0 else 1e-9
            return "right" if abs(x - g) <= lim + 1e-12 else "wrong"
        lim = tol.get("abs", 0.005 if t == "money" else 0.05 if t == "percent" else 0.0)
        return "right" if abs(x - g) <= lim + 1e-9 else "wrong"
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


def _hits(cited, ref_box):
    if _iou(cited, ref_box) >= 0.5:
        return True
    cx, cy = (ref_box[0] + ref_box[2]) / 2, (ref_box[1] + ref_box[3]) / 2
    inside = cited[0] <= cx <= cited[2] and cited[1] <= cy <= cited[3]
    return inside and _area(ref_box) / 4 <= _area(cited) <= 4 * _area(ref_box)


def _page_key(item):
    if not isinstance(item, dict):
        return None
    d, p = item.get("doc_id"), item.get("page")
    if not isinstance(d, str) or isinstance(p, bool) or not isinstance(p, int) or p < 1:
        return None
    return (d, p)


def evidence_marks(ans, ref):
    """For an answer: whether each piece of evidence shows a figure the answer uses (None for more than five)."""
    items = ans.get("evidence") if isinstance(ans, dict) else None
    if not isinstance(items, list) or not items:
        return []
    if len(items) > MAX_EVIDENCE:
        return None
    marks = []
    for it in items:
        key, box = _page_key(it), _box(it.get("bbox") if isinstance(it, dict) else None)
        marks.append(
            key is not None
            and box is not None
            and any(
                (a["doc_id"], a["page"]) == key and _hits(box, tuple(a["bbox"]))
                for alts in ref["contributors"]
                for a in alts
            )
        )
    return marks


class _TableParser(html.parser.HTMLParser):
    """Collects the first top-level <table> under HTML table rules (implied cell and row ends), and notes
    whether a second top-level <table> follows it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.done = False
        self.extra = False
        self.rows = []
        self.section = None
        self.cell = None
        self.text = []

    def _close_cell(self):
        if self.cell is not None:
            self.cell["text"] = norm_cell("".join(self.text))
            self.cell = None
            self.text = []

    def handle_starttag(self, tag, attrs):
        if self.done:
            self.extra = self.extra or tag == "table"
            return
        if tag == "table":
            self.depth += 1
            return
        if self.depth != 1:
            if self.depth > 1 and tag in ("td", "th", "tr", "br", "p", "div"):
                self.text.append(" ")
            return
        if tag in ("thead", "tbody", "tfoot"):
            self._close_cell()
            self.section = tag
        elif tag == "tr":
            self._close_cell()
            self.rows.append({"section": self.section, "cells": []})
        elif tag in ("td", "th"):
            self._close_cell()
            if not self.rows:
                self.rows.append({"section": self.section, "cells": []})
            a = dict(attrs)
            self.cell = {
                "th": tag == "th",
                "rowspan": _span(a.get("rowspan"), 65534),
                "colspan": _span(a.get("colspan"), 1000),
                "text": "",
            }
            self.rows[-1]["cells"].append(self.cell)
        elif tag in ("br", "p", "div"):
            self.text.append(" ")

    def handle_endtag(self, tag):
        if self.done:
            return
        if tag == "table":
            if self.depth == 1:
                self._close_cell()
                self.done = True
            self.depth = max(0, self.depth - 1)
            return
        if self.depth != 1:
            return
        if tag in ("td", "th"):
            self._close_cell()
        elif tag in ("thead", "tbody", "tfoot"):
            self._close_cell()
            self.section = None

    def handle_data(self, data):
        if self.cell is not None and not self.done:
            self.text.append(data)


def _span(v, cap):
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return 1
    return min(n, cap) if n > 0 else 1


def parse_table(path):
    """Return the expanded grid model of the file's one <table>: list of cells with row/col ranges; None when
    the file holds a second top-level <table>."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            data = fh.read(20_000_000)
    except OSError:
        return None
    p = _TableParser()
    try:
        p.feed(data)
        p.close()
    except Exception:  # noqa: BLE001
        return None
    p._close_cell()
    if p.extra or not p.rows:
        return None
    occupied = set()
    cells = []
    nrows = len(p.rows)
    for r, row in enumerate(p.rows):
        c = 0
        for cell in row["cells"]:
            while (r, c) in occupied:
                c += 1
            rs = min(cell["rowspan"], nrows - r)
            cs = cell["colspan"]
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
                    "rowspan": cell["rowspan"],
                    "colspan": cs,
                }
            )
            c += cs
    header_rows = sum(
        1
        for row in p.rows
        if row["section"] == "thead"
        or (row["cells"] and all(x["th"] for x in row["cells"]))
    )
    rows = [[] for _ in range(nrows)]
    for c in cells:
        rows[c["r0"]].append([c["text"], c["c0"], c["colspan"], c["rowspan"]])
    return {
        "cells": cells,
        "rows": rows,
        "nrows": nrows,
        "body_rows": nrows - header_rows,
    }


def run_check(grid, chk):
    if grid is None:
        return False
    cells = grid["cells"]

    def find(t):
        t = norm_cell(t)
        return [c for c in cells if c["text"] == t]

    typ = chk["type"]
    if typ == "cell":
        return len(find(chk["text"])) >= 1
    if typ == "once":
        return len(find(chk["text"])) == 1
    if typ == "absent":
        t = norm_cell(chk["text"]).casefold()
        return not any(t in c["text"].casefold() for c in cells)
    if typ == "body_rows":
        return grid["body_rows"] == int(chk["n"])
    if typ in ("colspan", "rowspan"):
        m = find(chk["text"])
        return len(m) == 1 and m[0][typ] == int(chk["n"])
    if typ == "below":
        a, b = find(chk["top"]), find(chk["bottom"])
        if len(a) != 1 or len(b) != 1:
            return False
        a, b = a[0], b[0]
        return b["r0"] == a["r1"] + 1 and not (b["c1"] < a["c0"] or b["c0"] > a["c1"])
    if typ == "right":
        a, b = find(chk["left"]), find(chk["right"])
        if len(a) != 1 or len(b) != 1:
            return False
        a, b = a[0], b[0]
        return b["c0"] == a["c1"] + 1 and not (b["r1"] < a["r0"] or b["r0"] > a["r1"])
    if typ == "order":
        a, b = find(chk["first"]), find(chk["then"])
        if len(a) != 1 or len(b) != 1:
            return False
        return a[0]["r0"] < b[0]["r0"]
    if typ == "row":
        want = [
            [norm_cell(x[0]), int(x[1]), int(x[2]), int(x[3])] for x in chk["cells"]
        ]
        return sum(1 for row in grid["rows"] if row == want) == 1
    raise ValueError(f"unknown check type {typ!r}")


def load_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_answers(paths):
    """Answer lines keyed by id; unreadable lines are skipped (the query then counts as abstained)."""
    answers = {}
    for path in paths:
        try:
            fh = open(path, encoding="utf-8", errors="replace")  # noqa: SIM115
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except ValueError:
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
                "pair": a.get("pair"),
            }
        )
    return out


def report(ref, answers, checks, tables_dir):
    """Question by question, pair by pair and table by table, what the auditors accept."""
    outcome = {g["id"]: classify(answers.get(g["id"]), g) for g in ref}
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
        au = answers.get(un[0]["id"])
        if outcome[un[0]["id"]] != "abstain" or outcome[tw[0]["id"]] == "wrong":
            verdict = "wrong"
        elif isinstance(au, dict) and au.get("abstain") is True:
            verdict = "accepted" if outcome[tw[0]["id"]] == "right" else "not accepted"
        else:
            verdict = "not accepted"
        for m in members:
            pair_of[m["id"]] = verdict
    rows, families = [], {}
    for g in ref:
        o = outcome[g["id"]]
        row = {"id": g["id"], "family": g["family"], "outcome": o}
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
    grids, tables = {}, {}
    for chk in checks:
        t = chk["table"]
        if t not in grids:
            grids[t] = parse_table(os.path.join(tables_dir, t + ".html"))
        rec = tables.setdefault(t, {"checks": 0, "passed": 0, "failed": []})
        rec["checks"] += 1
        if run_check(grids[t], chk):
            rec["passed"] += 1
        else:
            rec["failed"].append({k: v for k, v in chk.items() if k != "table"})
    return {"questions": rows, "families": families, "tables": tables}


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
    """Run one command with its own fresh temporary directory, stopped at its time limit."""
    tmp = tempfile.mkdtemp(prefix="spotcheck-")
    env = dict(os.environ, TMPDIR=tmp)
    t0 = time.monotonic()
    with open(log, "ab") as fh:
        p = subprocess.Popen(
            argv, stdout=fh, stderr=subprocess.STDOUT, env=env, start_new_session=True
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
    q1, q2 = (
        os.path.join(a.work, "questions_1.jsonl"),
        os.path.join(a.work, "questions_2.jsonl"),
    )
    out1, out2 = (
        os.path.join(a.work, "answers_1.jsonl"),
        os.path.join(a.work, "answers_2.jsonl"),
    )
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
        for path, rows in ((q1, b1), (q2, b2)):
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
        times["ask 1"], _ = run(
            ["archive", "ask", "--index", index, "--queries", q1, "--out", out1],
            log,
            LIMITS["ask"],
        )
        times["ask 2"], _ = run(
            ["archive", "ask", "--index", index, "--queries", q2, "--out", out2],
            log,
            LIMITS["ask"],
        )
        times["table"], _ = run(
            ["archive", "table", "--index", index, "--requests", req, "--out", tdir],
            log,
            LIMITS["table"],
        )
    checks = [dict(c, table=t["id"]) for t in tables for c in t["checks"]]
    res = report(ref, load_answers([out1, out2]), checks, tdir)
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
