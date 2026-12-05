#!/usr/bin/env python3
"""Compare a candidate's outputs with the gold's, file by file.

Rules (all after normalize.masked):
  .frd   Record structure must match line for line. Node coordinates (block 2C) and result
         values (each -4 ... -3 dataset block) must be within TOL of the block's largest
         absolute value; node, element and connectivity numbers, record codes and texts exact;
         numbers inside header records (e.g. 100CL step value) within TOL relative to themselves.
  text   (.dat, .sta, .cvg, cgx files and terminal, anything else that is text) Blocks are
         separated by blank lines (upstream datcheck.pl). Same number of lines and tokens; words
         and integers exact; real numbers within TOL of the block's largest absolute real.
  stdout of ccx  only the message lines (containing ERROR, WARNING, or "*INFO"), in order, compared
         as text lines.
  binary files are not compared (they only need to work with the candidate's own programs).
TOL is upstream's 0.1 %.

    compare.py <gold_file> <cand_file> [--kind frd|text|ccx-stdout]   (prints ok / the first difference)
"""
import argparse, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from normalize import masked  # noqa: E402

TOL = 1e-3
ZERO = 1e-10   # a block whose largest |value| is at most this is numerical zero (upstream's rule)
REAL = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+)([eEdD][-+]?\d+)?$")
INT = re.compile(r"^[-+]?\d+$")


def is_binary(b: bytes) -> bool:
    return b"\0" in b[:65536]


def kind_of(name: str) -> str:
    if name == "stdout":
        return "ccx-stdout"
    if name.endswith(".frd"):
        return "frd"
    return "text"


# ------------------------------------------------------------------ text

def _tokens(line):
    return line.split()


def _is_real(t):
    return bool(REAL.match(t)) and not INT.match(t)


def _to_float(t):
    return float(t.replace("D", "E").replace("d", "e"))


def _blocks(lines):
    """Split into blocks at blank lines; return list of (start, end) indices."""
    out, s = [], 0
    for i, l in enumerate(lines):
        if not l.strip():
            if i > s:
                out.append((s, i))
            s = i + 1
    if s < len(lines):
        out.append((s, len(lines)))
    return out


PARTF = "P A R T I C I P A T I O N   F A C T O R S"
EFFM = "E F F E C T I V E   M O D A L   M A S S"
EIGV = "E I G E N V A L U E   O U T P U T"
CLUSTER_RTOL = 1e-6   # eigenvalues closer than this (relative) form a degenerate cluster


def _eigen_clusters(lines):
    """From each EIGENVALUE OUTPUT table: {mode number: cluster id} for every mode; modes with
    (relatively) equal eigenvalues share an id. Later tables overwrite earlier ones."""
    out, cid = {}, 0
    in_table, prev = False, None
    for l in lines:
        if EIGV in l:
            in_table, prev = True, None
            continue
        if in_table:
            if PARTF in l or EFFM in l or "S T E P" in l:
                in_table = False
                continue
            t = _tokens(l)
            ints = [x for x in t if INT.match(x)]
            reals = [x for x in t if _is_real(x)]
            if not ints or not reals or not INT.match(t[0]):
                continue
            mode, ev = int(ints[-1]), _to_float(reals[0])
            if prev is None or abs(ev - prev) > CLUSTER_RTOL * max(abs(ev), abs(prev), 1e-30):
                cid += 1
            out[mode], prev = cid, ev
    return out


def _rows(lines, s, e):
    """Rows of a numeric table: (mode number, [reals])."""
    rows = []
    for i in range(s, e):
        t = _tokens(lines[i])
        if t and INT.match(t[0]) and all(REAL.match(x) for x in t):
            rows.append((i, int(t[0]), [_to_float(x) for x in t[1:]]))
    return rows


def _close(a, b, scale):
    """Within TOL of the block's scale; blocks of numerical zero (scale <= ZERO) only need
    values of at most ZERO."""
    if a != a:                      # NaN in the gold: the candidate must have NaN there too
        return b != b
    if scale != scale:              # a block containing NaN: compare the other values exactly-ish
        scale = abs(a)
    if scale <= ZERO:
        return abs(b) <= ZERO or a == b
    return abs(a - b) <= TOL * scale or a == b


def _modal_table(g, c, s, e, kind, clusters):
    """Participation factors (sign per mode), effective modal mass, complex participation factors
    (modulus per row); degenerate clusters compared by per-column sums (of squares)."""
    rg, rc = _rows(g, s, e), _rows(c, s, e)
    if [(m, len(v)) for _, m, v in rg] != [(m, len(v)) for _, m, v in rc]:
        return False, f"line {s + 1}: table rows differ"
    if kind == "complex":   # rows: mode, frequency, then (real, imaginary) pairs -> moduli
        def mod(v):
            pairs = [(v[k] ** 2 + v[k + 1] ** 2) ** 0.5 for k in range(1, len(v) - 1, 2)]
            return [v[0], *pairs, *(v[len(v) - 1:] if len(v) % 2 == 0 else [])]
        rg = [(i, m, mod(v)) for i, m, v in rg]
        rc = [(i, m, mod(v)) for i, m, v in rc]
    ncol = len(rg[0][2]) if rg else 0
    top = max((abs(x) for _, _, v in rg for x in v), default=0.0)   # one scale per table
    scale = [top] * ncol
    groups = {}
    for (i, m, vg), (_, _, vc) in zip(rg, rc):
        key = clusters.get(m, ("solo", m)) if kind != "complex" else ("solo", i)
        groups.setdefault(key, []).append((i, vg, vc))
    for key, items in groups.items():
        if len(items) == 1 or kind == "complex":
            for i, vg, vc in items:
                same = all(_close(a, b, scale[k]) for k, (a, b) in enumerate(zip(vg, vc)))
                flip = kind == "partf" and all(_close(a, -b, scale[k]) for k, (a, b) in enumerate(zip(vg, vc)))
                if not (same or flip):
                    return False, f"line {i + 1}: modal table row differs"
        else:
            p = 2 if kind == "partf" else 1
            for k in range(ncol):
                sg = sum(abs(vg[k]) ** p for _, vg, _ in items)
                sc = sum(abs(vc[k]) ** p for _, _, vc in items)
                if not _close(sg, sc, scale[k] ** p * len(items)):
                    return False, f"line {items[0][0] + 1}: cluster column {k + 1} differs"
    return True, "ok"


def compare_text(gold: bytes, cand: bytes):
    g = masked(gold).decode("latin-1").splitlines()
    c = masked(cand).decode("latin-1").splitlines()
    if len(g) != len(c):
        return False, f"line count {len(c)} != {len(g)}"
    for i, (a, b) in enumerate(zip(g, c)):   # blank lines (block separators) must stay blank
        if not a.strip() and b.strip():
            return False, f"line {i + 1}: '{b.strip()[:40]}' where the gold has a blank line"
    clusters = _eigen_clusters(g)
    section = None
    for s, e in _blocks(g):
        head = " ".join(g[s:e])
        if PARTF in head and "F O R   M O D E" in head:
            section = "complex"
        elif PARTF in head:
            section = "partf"
        elif EFFM in head:
            section = "effm"
        elif section and _rows(g, s, e):
            ok, msg = _modal_table(g, c, s, e, section, clusters)
            if not ok:
                return ok, msg
            # the rows' text (mode numbers) must still match; other lines of the block (the TOTAL
            # row of the effective modal mass) are compared like any block
            rows = {i for i, _, _ in _rows(g, s, e)}
            xmax = max((abs(_to_float(t)) for i in range(s, e) if i not in rows
                        for t in _tokens(g[i]) if _is_real(t)), default=0.0)
            for i in range(s, e):
                tg, tc = _tokens(g[i]), _tokens(c[i])
                if len(tg) != len(tc):
                    return False, f"line {i + 1}: token count differs"
                if i in rows:
                    if tg[0] != tc[0]:
                        return False, f"line {i + 1}: mode {tc[0]} != gold {tg[0]}"
                    continue
                for a_, b_ in zip(tg, tc):
                    if _is_real(a_):
                        if not REAL.match(b_) or not _close(_to_float(a_), _to_float(b_), xmax):
                            return False, f"line {i + 1}: {b_} vs gold {a_}"
                    elif a_ != b_:
                        return False, f"line {i + 1}: '{b_}' != gold '{a_}'"
            section = None
            continue
        elif section and not any(_is_real(t) for l in g[s:e] for t in _tokens(l)):
            pass  # column headers between a section title and its rows
        else:
            section = None
        xmax = max((abs(_to_float(t)) for l in g[s:e] for t in _tokens(l) if _is_real(t)), default=0.0)
        for i in range(s, e):
            tg, tc = _tokens(g[i]), _tokens(c[i])
            if len(tg) != len(tc):
                return False, f"line {i + 1}: {len(tc)} tokens != {len(tg)}"
            for a, b in zip(tg, tc):
                if _is_real(a):
                    if not REAL.match(b):
                        return False, f"line {i + 1}: '{b}' is not a number (gold '{a}')"
                    if not _close(_to_float(a), _to_float(b), xmax):
                        return False, f"line {i + 1}: {b} vs gold {a} (block max {xmax:.4g})"
                elif a != b:
                    return False, f"line {i + 1}: '{b}' != gold '{a}'"
    return True, "ok"


# ------------------------------------------------------------------ frd

def _frd_start(line):
    """Column where values start: 13 in the long format (I10 numbers, written by ccx), 8 in the
    short format (I5 numbers, written by cgx)."""
    f = line[3:13].strip()
    return 13 if (f == "" or f.isdigit()) else 8


def _frd_fields(line, start=None, width=12):
    start = _frd_start(line) if start is None else start
    rest = line[start:].rstrip("\n")
    return [rest[i:i + width] for i in range(0, len(rest), width) if rest[i:i + width].strip()]


def _subspace_ok(G, C, scale):
    """Every candidate vector lies in span(G) and every gold vector in span(C), within TOL*scale."""
    def basis(V):
        Q = []
        for v in V:
            w = list(v)
            for q in Q:
                d = sum(x * y for x, y in zip(q, w))
                w = [x - d * y for x, y in zip(w, q)]
            n = sum(x * x for x in w) ** 0.5
            if n > 1e-12 * max(1.0, max((abs(x) for x in v), default=1.0)):
                Q.append([x / n for x in w])
        return Q

    def inside(V, Q):
        for v in V:
            r = list(v)
            for q in Q:
                d = sum(x * y for x, y in zip(q, r))
                r = [x - d * y for x, y in zip(r, q)]
            if max((abs(x) for x in r), default=0.0) > TOL * max(scale, 1e-30):
                return False
        return True
    if not (inside(C, basis(G)) and inside(G, basis(C))):
        return False
    # Same span is not enough: the vectors' sizes must match too. A rotation within the degenerate
    # subspace (the only freedom a correct solver has) keeps the singular values of the set of vectors,
    # so compare those through the traces of the powers of the Gram matrix V V^T (k x k).
    def gram(V):
        return [[sum(x * y for x, y in zip(u, v)) for v in V] for u in V]

    def power_traces(A):
        k, P, out = len(A), A, []
        for _ in range(k):
            out.append(sum(P[i][i] for i in range(k)))
            P = [[sum(P[i][m] * A[m][j] for m in range(k)) for j in range(k)] for i in range(k)]
        return out
    for p, (tg, tc) in enumerate(zip(power_traces(gram(G)), power_traces(gram(C))), start=1):
        if tg <= 0 or tc <= 0:
            if max(abs(tg), abs(tc)) > (TOL * max(scale, 1e-30)) ** (2 * p):
                return False
            continue
        if abs((tc / tg) ** (1 / (2 * p)) - 1) > 10 * TOL:
            return False
    return True


def compare_frd(gold: bytes, cand: bytes):
    g = masked(gold).decode("latin-1").splitlines()
    c = masked(cand).decode("latin-1").splitlines()
    if len(g) != len(c):
        return False, f"line count {len(c)} != {len(g)}"
    # Walk both files: record lines must match; values are collected per block and compared after.
    blocks, cur, mode = [], None, None
    ctx = {"modal": False, "mode": None, "freq": None}
    for i, (a, b) in enumerate(zip(g, c)):
        if a.startswith("    1PMODE"):
            ctx["mode"] = a.split()[-1]
        if a.startswith("  100C"):
            t = a.split()
            ctx["modal"] = "MODAL" in a
            ctx["freq"] = _to_float(t[2]) if len(t) > 2 and REAL.match(t[2]) else None
        if a.startswith("    2C") or a.startswith(" -4"):
            name = a.split()[1] if a.startswith(" -4") else "NODES"
            cur = {"name": name, "modal": a.startswith(" -4") and ctx["modal"], "mode": ctx["mode"],
                   "freq": ctx["freq"], "g": [], "c": [], "line": i}
            blocks.append(cur); mode = "real"
        elif a.startswith("    3C"):
            mode = "exact"
        elif a.startswith(" -3"):
            mode, cur = None, None
        if mode == "real" and a.startswith((" -1", " -2")):
            k0 = _frd_start(a)
            if a[:k0] != b[:k0]:
                return False, f"line {i + 1}: record '{b[:k0].strip()}' != gold '{a[:k0].strip()}'"
            fa, fb = _frd_fields(a), _frd_fields(b)
            if len(fa) != len(fb):
                return False, f"line {i + 1}: {len(fb)} values != {len(fa)}"
            try:
                cur["g"] += [float(x) for x in fa]; cur["c"] += [float(y) for y in fb]
            except ValueError:
                return False, f"line {i + 1}: unreadable value"
            continue
        ta, tb = a.split(), b.split()
        if len(ta) != len(tb):
            return False, f"line {i + 1}: '{b.strip()}' != gold '{a.strip()}'"
        for x, y in zip(ta, tb):
            if _is_real(x) and REAL.match(y):
                if not _close(_to_float(x), _to_float(y), abs(_to_float(x))):
                    return False, f"line {i + 1}: {y} vs gold {x}"
            elif x != y:
                return False, f"line {i + 1}: '{b.strip()}' != gold '{a.strip()}'"
    # non-modal blocks: values within TOL of the block's largest value
    modal = {}
    for blk in blocks:
        xmax = max((abs(v) for v in blk["g"] if v == v), default=0.0)
        if blk["modal"]:
            modal.setdefault(blk["name"], []).append(blk)
            continue
        for x, y in zip(blk["g"], blk["c"]):
            if not _close(x, y, xmax):
                return False, f"block {blk['name']} at line {blk['line'] + 1}: {y:.6g} vs gold {x:.6g} (max {xmax:.4g})"
    # modal blocks: per mode up to sign; modes with equal frequencies as subspaces
    for name, bl in modal.items():
        groups, prev = [], None
        for blk in bl:
            f = blk["freq"]
            if prev is not None and f is not None and prev is not None and \
                    abs(f - prev) <= CLUSTER_RTOL * max(abs(f), abs(prev), 1e-30) and groups:
                groups[-1].append(blk)
            else:
                groups.append([blk])
            prev = f
        for grp in groups:
            scale = max((abs(v) for blk in grp for v in blk["g"]), default=0.0)
            if len(grp) == 1:
                blk = grp[0]
                same = all(_close(x, y, scale) for x, y in zip(blk["g"], blk["c"]))
                flip = all(_close(x, -y, scale) for x, y in zip(blk["g"], blk["c"]))
                if not (same or flip):
                    return False, f"mode block {name} at line {blk['line'] + 1} differs (also with sign flipped)"
            elif not _subspace_ok([b["g"] for b in grp], [b["c"] for b in grp], scale):
                return False, f"degenerate modes {name} at line {grp[0]['line'] + 1}: subspaces differ"
    return True, "ok"


# ------------------------------------------------------------------ ccx stdout

MSG = re.compile(r"ERROR|WARNING|\*INFO")


def compare_ccx_stdout(gold: bytes, cand: bytes):
    g = [l.strip() for l in masked(gold).decode("latin-1").splitlines() if MSG.search(l)]
    c = [l.strip() for l in masked(cand).decode("latin-1").splitlines() if MSG.search(l)]
    if g != c:
        for i, (a, b) in enumerate(zip(g, c)):
            if a != b:
                return False, f"message {i + 1}: '{b}' != gold '{a}'"
        return False, f"{len(c)} messages != {len(g)}"
    return True, "ok"


def compare(name: str, gold: bytes, cand: bytes, kind: str = None):
    """-> (ok, detail). Binary files compare as ok (not graded)."""
    kind = kind or kind_of(name)
    if is_binary(gold):
        return True, "binary (not graded)"
    if kind == "frd":
        return compare_frd(gold, cand)
    if kind == "ccx-stdout":
        return compare_ccx_stdout(gold, cand)
    return compare_text(gold, cand)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gold", type=Path); ap.add_argument("cand", type=Path)
    ap.add_argument("--kind", choices=["frd", "text", "ccx-stdout"])
    a = ap.parse_args()
    ok, msg = compare(a.gold.name, a.gold.read_bytes(), a.cand.read_bytes(), a.kind)
    print("ok" if ok else f"DIFF: {msg}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
