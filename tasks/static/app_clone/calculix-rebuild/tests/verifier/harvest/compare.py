#!/usr/bin/env python3
"""Compare a candidate's outputs with the gold's, file by file.

Rules (all after normalize.masked):
  .frd   Record structure must match line for line. Node coordinates (block 2C) and result
         values (each -4 ... -3 dataset block) must be within TOL of their column's largest
         absolute value in the block (a component's own scale), plus FLOOR of the block's largest
         value (round-off of components that are zero in exact arithmetic); node, element and
         connectivity numbers, record codes and texts exact; numbers inside header records (e.g.
         100CL step value) within TOL relative to themselves. Binary .frd files (format flags 2
         and 3) are decoded record by record into the same form and compared the same way.
  text   (.dat, cgx files and terminal, anything else that is text) Blocks are separated by
         blank lines (upstream datcheck.pl). Same number of lines and tokens, each token in the
         same place on its line (its first or last column as in the gold: the layout); words and
         integers exact; real numbers within TOL of the largest absolute real in the same token
         position of the block (the column), plus FLOOR of the block's largest absolute real.
  stdout of ccx  the message blocks: each line containing ERROR, WARNING or "*INFO" with the
         lines that continue it (up to the next blank line or message, at most 12), in order,
         compared as stripped lines; the candidate's block must hold the gold's lines, and lines
         it adds after them (progress text printed without a blank line) are not compared.
  .frd values  each fixed-width value must be spelled as a plain decimal number (what C's atof
         reads whole), unless it is the gold's text exactly.
  other binary files are not compared (restart and .eig files only need to work with the
         candidate's own programs).
TOL is upstream's 0.1 %; FLOOR is 1e-4.

    compare.py <gold_file> <cand_file> [--kind frd|text|ccx-stdout]   (prints ok / the first difference)
"""
import argparse, math, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from normalize import masked  # noqa: E402

TOL = 1e-3
FLOOR = 1e-4   # of the block's largest value: the allowance of components that are zero but for round-off
ZERO = 1e-10   # a block whose largest |value| is at most this is numerical zero (upstream's rule)
REAL = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+)([eEdD][-+]?\d+)?$", re.ASCII)
INT = re.compile(r"^[-+]?\d+$", re.ASCII)
# A number as cgx's .frd reader (C atof) reads it whole: no Fortran D exponent, no digit separators,
# and strictly ASCII digits/whitespace (non-ASCII whitespace such as \xa0 makes C atof return 0.0).
FRDNUM = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?$", re.ASCII)
_FRD_WS = " \t"
_FRD_FIELD_RE = re.compile(
    r"^[ \t]*[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?[ \t]*$",
    re.ASCII,
)


def is_binary(b: bytes) -> bool:
    return b"\0" in b[:65536]


def gradable_binary(name: str, b: bytes) -> bool:
    """A binary output that is compared: an .frd, .vtu or .stm file that decodes."""
    if name.endswith(".vtu"):
        return _parse_vtu(b) is not None
    if name.endswith(".stm"):
        return _parse_stm(b) is not None
    if not name.endswith(".frd"):
        return False
    try:
        frd_binary_to_text(b)
        return True
    except FrdError:
        return False


def kind_of(name: str) -> str:
    if name == "stdout":
        return "ccx-stdout"
    if name.endswith(".frd"):
        return "frd"
    if name.endswith(".vtu"):
        return "vtu"
    if name.endswith(".mtx"):
        return "mtx"
    if name.endswith(".dof"):
        return "dof"
    if name.endswith(".stm"):
        return "stm"
    return "text"


# Run outputs besides files: "stdout" and "stderr" of the case's last program run, and for each
# earlier run (the index of its step in the case's "steps") "stdout@<k>", "stderr@<k>", "rc@<k>".
STREAMS = ("stdout", "stderr")


def is_stream(name: str) -> bool:
    return name.split("@")[0] in STREAMS or name.startswith("rc@")


def step_of(name: str, case: dict):
    steps = case.get("steps", [{"job": case.get("id")}])
    if "@" in name:
        k = int(name.split("@")[1])
        return steps[k] if 0 <= k < len(steps) else {}
    runs = [s for s in steps if "copy" not in s]
    return runs[-1] if runs else {}


def _is_ascii_digits(s: str) -> bool:
    return bool(s) and s.isascii() and s.isdigit()


def _safe_int(s: str) -> int | None:
    """Parse an ASCII integer token bounded in length so 5,000-digit or Unicode superscript
    tokens never raise ValueError from Python's int_max_str_digits limit."""
    t = s.strip()
    if not t or len(t) > 64 or not t.isascii():
        return None
    if t[0] in "+-":
        if len(t) == 1 or not t[1:].isdigit():
            return None
    elif not t.isdigit():
        return None
    try:
        return int(t)
    except ValueError:
        return None


def output_kind(name: str, case: dict) -> str:
    """How an output is compared: the graded case's "kinds" first, then the stream rules (a cgx
    run's terminal output and command-line cases graded whole are text, ccx's output is graded on
    its message blocks), then kind_of(name)."""
    k = case.get("kinds", {}).get(name)
    if k:
        if k == "text" and name.endswith(".dof"):
            return "dof"
        return k
    if name.startswith("rc@"):
        return "text"
    if name.split("@")[0] in STREAMS:
        st = step_of(name, case)
        return "text" if ("cgx" in st or "cgx_argv" in st or case.get("stdout_kind") == "text") else "ccx-stdout"
    return kind_of(name)


# ------------------------------------------------------------------ text

# Control line/record delimiters that Python's str.splitlines() treats as line breaks even though
# FRD/.dat/text formats delimit records strictly with LF or CRLF.
_CTRL_DELIM_RE = re.compile(r"[\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def _split_lines(text: str) -> list[str]:
    """Split decoded text strictly on LF or CRLF (never on VT/FF/FS/GS/RS/NEL/LS/PS or bare CR)."""
    if not text:
        return []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def _check_ctrl_delims(g: list[str], c: list[str]) -> str | None:
    """Reject candidate lines containing non-newline control delimiters (VT, FF, bare CR, etc.)
    that do not appear in the corresponding gold line."""
    for i, (a, b) in enumerate(zip(g, c)):
        if _CTRL_DELIM_RE.search(b) and not _CTRL_DELIM_RE.search(a):
            return f"line {i + 1}: unexpected control delimiter character in output"
    return None


def _tokens(line):
    return line.split()


def _num_parts(tok: str):
    """Return (int_digits, frac_digits, has_dot, has_exp) for a numeric token, or None."""
    s = tok.strip()
    if not s or not REAL.match(s):
        return None
    if s[0] in "+-":
        s = s[1:]
    m = re.match(r"^(\d*)(?:\.(\d*))?(?:([eEdD])[-+]?\d+)?$", s)
    if not m:
        return None
    int_p, frac_p, exp_p = m.group(1) or "", m.group(2), m.group(3)
    return int_p, (frac_p or ""), frac_p is not None, exp_p is not None


def _sig_digits(int_p: str, frac_p: str) -> int:
    """Count significant digits in a decimal mantissa (excluding leading zeros)."""
    digits = (int_p + frac_p).lstrip("0")
    return len(digits) if digits else max(1, len(frac_p))


def _num_format_ok(gold_tok: str, cand_tok: str, strict_frd: bool = False,
                   block_max: float | None = None) -> bool:
    """Verify the candidate preserves numeric notation and printed precision of the gold token.
    Allows Fortran 0.XXXXXXE+01 (including 0.000000E+00) vs C X.XXXXXE+00 normalization, as well
    as non-FRD numerical-zero/round-off and %g exponent-switchover regimes, while rejecting
    truncated decimal places or bare integers where gold prints scientific notation."""
    gs, cs = gold_tok.strip(), cand_tok.strip()
    if gs == cs:
        return True
    gp, cp = _num_parts(gs), _num_parts(cs)
    if gp is None or cp is None:
        return True
    g_int, g_frac, g_dot, g_exp = gp
    c_int, c_frac, c_dot, c_exp = cp
    if not strict_frd:
        g_val = abs(_to_float(gs))
        c_val = abs(_to_float(cs))
        zero_thresh = max(ZERO, FLOOR * block_max) if (block_max is not None and block_max == block_max) else ZERO
        if g_val <= zero_thresh and c_val <= zero_thresh:
            return True
        if g_exp != c_exp and (c_dot or c_exp):
            # Near %g's exponent switchover (~1e-4 and ~1e+5..1e+7), allow fixed <-> scientific
            # transition when the candidate preserves comparable significant digits or prints a
            # trailing-zero-stripped exact transition value (e.g. 0.0001 vs 9.99999e-05).
            if 5e-5 <= g_val <= 2e-4 or 5e4 <= g_val <= 2e7:
                if _sig_digits(c_int, c_frac) >= max(1, _sig_digits(g_int, g_frac) - 1):
                    return True
                if not c_exp and c_dot and abs(g_val - c_val) <= TOL * max(g_val, c_val):
                    return True
                return False
    if g_exp:
        if not c_exp or (g_dot and not c_dot):
            return False
        # Treat any Fortran-style 0.xxxxxxE+yy (including 0.000000E+00) as allowing 1 fewer
        # fractional digit when the candidate uses C-style 1-digit integer scientific format
        # (x.xxxxxE+yy or 0.00000E+00), except strict .frd all-zero entries (always C %12.5E).
        g_fortran_zero = g_int in ("0", "")
        c_one_digit_int = len(c_int) == 1
        g_all_zero = g_fortran_zero and not any(ch != "0" for ch in g_frac)
        allow_fortran_shift = g_fortran_zero and c_one_digit_int and not (strict_frd and g_all_zero)
        min_frac = len(g_frac) - (1 if allow_fortran_shift else 0)
        return len(c_frac) >= min_frac
    if strict_frd and g_dot:
        if not c_dot:
            return False
        return len(c_frac) >= len(g_frac) or (not c_exp and _sig_digits(c_int, c_frac) >= _sig_digits(g_int, g_frac))
    if not strict_frd and g_dot and len(g_frac) > 0:
        # Fixed-decimal outputs in text files: a trailing fractional zero (e.g. 1.200000 or
        # 1.000000) or >=7 significant digits (beyond default C %.6g precision) proves the gold
        # used fixed-decimal formatting rather than %g, so require matching decimal places.
        if g_frac.endswith("0") or _sig_digits(g_int, g_frac) >= 7:
            if not c_dot or c_exp:
                return False
            return len(c_frac) >= len(g_frac) or _sig_digits(c_int, c_frac) >= _sig_digits(g_int, g_frac)
    return True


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
BUCKV = "B U C K L I N G   F A C T O R   O U T P U T"
_EIGVAL_NUM_RE = re.compile(
    r"^\s*E\s+I\s+G\s+E\s+N\s+V\s+A\s+L\s+U\s+E\s+N\s+U\s+M\s+B\s+E\s+R\s+(\d+)\s*$"
)
_DAT_SPACED_HDR_RE = re.compile(r"^\s*[A-Z](?:\s+[A-Z]){3,}(?:\s|$)")
_PARTF_FREQ_RE = re.compile(
    r"(?:P\s+A\s+R\s+T\s+I\s+C\s+I\s+P\s+A\s+T\s+I\s+O\s+N\s+F\s+A\s+C\s+T\s+O\s+R\s+S"
    r"\s+F\s+O\s+R\s+F\s+R\s+E\s+Q\s+U\s+E\s+N\s+C\s+Y"
    r"|PARTICIPATION\s+FACTORS\s+FOR\s+FREQUENCY)",
    re.IGNORECASE,
)
CLUSTER_RTOL = 1e-6   # eigenvalues closer than this (relative) form a degenerate cluster

# Linear .dat *NODE PRINT / *EL PRINT / *CONTACT PRINT field names that flip sign uniformly
# with an eigenmode in modal frequency or buckling analyses. Quadratic / non-negative / geometric
# fields (internal energy, equivalent plastic strain, volume, mass, error, etc.) are excluded.
_DAT_MODAL_LINEAR_FIELDS = frozenset({
    "displacements",
    "velocities",
    "accelerations",
    "forces",
    "total force",
    "external forces",
    "moment about origin",
    "moment about center of gravity",
    "stresses",
    "strains",
    "mechanical strains",
    "elastic strains",
    "thermal strains",
    "whole element stresses",
    "section forces",
    "contact displacements",
    "relative contact displacements",
    "contact stresses",
    "total surface force",
    "heat flux",
    "electric field",
    "magnetic field",
    "current density",
})
_DAT_PRINT_HDR_RE = re.compile(
    r"^\s*(?P<field>[a-z][a-z\s]*?)\s*(?:\([^)]*\)\s*)?"
    r"(?:for\s+(?:set|surface)\s+(?P<set>\S+)\s*(?:and|,)\s*|for\s+)"
    r"(?P<kind>time|mode|frequency)\s+(?P<val>[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?)\s*$",
    re.IGNORECASE | re.ASCII,
)
_DAT_ANY_PRINT_HDR_RE = re.compile(
    r"^\s*[a-z].*?\b(?:and|,|for)\s+(?:time|mode|frequency)\s+"
    r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?\s*$",
    re.IGNORECASE | re.ASCII,
)


def _parse_dat_modal_print_header(line: str):
    """If line is a linear .dat *NODE PRINT / *EL PRINT header, return
    (field_name, set_name, kind, float_or_int_val), else None."""
    m = _DAT_PRINT_HDR_RE.match(line)
    if not m:
        return None
    field = " ".join(m.group("field").lower().split())
    if field not in _DAT_MODAL_LINEAR_FIELDS:
        return None
    set_name = (m.group("set") or "").upper()
    kind = m.group("kind").lower()
    raw_val = m.group("val")
    if kind == "mode":
        mv = _safe_int(raw_val)
        return (field, set_name, "mode", mv if mv is not None else raw_val.strip())
    return (field, set_name, "time", _to_float(raw_val))


def _eigen_entries_in_block(lines, s, e, has_eig_col: bool):
    """Extract [(mode_id, freq_hz)] from an EIGENVALUE OUTPUT numeric block."""
    out = []
    for i in range(s, e):
        t = _tokens(lines[i])
        ints = [x for x in (_safe_int(tok) for tok in t if INT.match(tok)) if x is not None]
        reals = [_to_float(tok) for tok in t if _is_real(tok)]
        if not ints or not reals or _safe_int(t[0]) is None:
            continue
        mode_id = (ints[0], ints[-1]) if len(ints) >= 2 else ints[0]
        if has_eig_col:
            hz = reals[2] if len(reals) >= 3 else reals[0]
        else:
            hz = reals[1] if len(reals) >= 2 else reals[0]
        out.append((mode_id, hz))
    return out


def _buckling_entries_in_block(lines, s, e):
    """Extract [(('buckle', mode_no), buckling_factor)] from a BUCKLING FACTOR OUTPUT block."""
    out = []
    for i in range(s, e):
        t = _tokens(lines[i])
        ints = [x for x in (_safe_int(tok) for tok in t if INT.match(tok)) if x is not None]
        reals = [_to_float(tok) for tok in t if _is_real(tok)]
        if not ints or not reals or _safe_int(t[0]) is None:
            continue
        out.append((("buckle", ints[-1]), reals[0]))
    return out


def _split_trailing_comma(tok: str) -> tuple[str, str]:
    """Separate a single trailing comma from a token (e.g. '1.000000e+00,' -> ('1.000000e+00', ','))."""
    if len(tok) > 1 and tok.endswith(","):
        return tok[:-1], ","
    return tok, ""


def _split_key_real(t: str) -> tuple[str, str] | None:
    """Split a 'label:<real>' token (such as CGX 'max:7.143900e-02', 'min:-1.35e-05',
    'calculated:2.000000e-04') into (label, real_str), leaving integers like 'node:75' exact."""
    idx = t.rfind(":")
    if idx <= 0:
        return None
    pfx, val = t[:idx], t[idx + 1:]
    if not (pfx[-1].isalpha() or pfx[-1] in "_)"):
        return None
    if _is_real(val):
        return pfx, val
    return None


_CGX_REC_1PMODE_RE = re.compile(r"^record:\s+1PMODE\b")
_CGX_REC_100C_RE = re.compile(r"^record:\s+100C")
_CGX_READ_DS_RE = re.compile(r"^reading Dataset No:(\d+)\s*$")
_CGX_DS_SELECT_RE = re.compile(r"^\s*(\d+)\s+[A-Z]\s+\S+\s+\S+\s+(\S+)\s+\S+")
_CGX_EXTREMAL_HDR_RE = re.compile(r"^\s*Extremal values from displayed mesh-entities:\s*$")
_CGX_EXTREMAL_LINE_RE = re.compile(r"^(\s*)(max|min):(\S+)(\s+at\s+(?:node|elem):)(\d+)(\s*)$")


def _eigen_clusters_in_block(lines, s, e):
    """Parse one EIGENVALUE OUTPUT block into {mode number: cluster id}."""
    out, cid, prev = {}, 0, None
    for i in range(s, e):
        l = lines[i]
        t = _tokens(l)
        ints = [_safe_int(x) for x in t if INT.match(x)]
        ints = [x for x in ints if x is not None]
        reals = [x for x in t if _is_real(x)]
        if not ints or not reals or _safe_int(t[0]) is None:
            continue
        mode, ev = ints[-1], _to_float(reals[0])
        if prev is None or abs(ev - prev) > CLUSTER_RTOL * max(abs(ev), abs(prev), 1e-30):
            cid += 1
        out[mode], prev = cid, ev
    return out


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
            ints = [_safe_int(x) for x in t if INT.match(x)]
            ints = [x for x in ints if x is not None]
            reals = [x for x in t if _is_real(x)]
            if not ints or not reals or _safe_int(t[0]) is None:
                continue
            mode, ev = ints[-1], _to_float(reals[0])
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
            m = _safe_int(t[0])
            if m is None:
                continue
            rows.append((i, m, [_to_float(x) for x in t[1:]]))
    return rows


def _close(a, b, scale, block=None):
    """Within TOL of the column's scale plus FLOOR of the block's (when given); blocks of
    numerical zero (scale <= ZERO) only need values of at most ZERO."""
    if a != a:                      # NaN in the gold: the candidate must have NaN there too
        return b != b
    if not math.isfinite(b):
        return a == b
    if scale != scale:              # a block containing NaN: compare the other values exactly-ish
        scale = abs(a)
    if block is not None and block == block:
        allow = TOL * scale + FLOOR * block
        if block <= ZERO:
            return abs(b) <= ZERO or a == b
        return abs(a - b) <= allow or a == b
    if scale <= ZERO:
        return abs(b) <= ZERO or a == b
    return abs(a - b) <= TOL * scale or a == b


def _spans(line):
    return [(m.start(), m.end()) for m in re.finditer(r"\S+", line)]


def _layout(i, a, b, allow_shift: bool = True):
    """Each token of the candidate's line starts or ends in the column the gold's does. When
    allow_shift=True (variable-width text formats), column shifts caused strictly by earlier
    variable-width numeric tokens on the same line are tolerated; fixed-column formats pass
    allow_shift=False."""
    shift = 0
    for (s1, e1), (s2, e2) in zip(_spans(a), _spans(b)):
        if allow_shift:
            ok = s1 == s2 or e1 == e2 or (s2 - shift) == s1 or (e2 - shift) == e1
        else:
            ok = s1 == s2 or e1 == e2
        if not ok:
            return f"line {i + 1}: '{b[s2:e2]}' at columns {s2 + 1}-{e2}, gold '{a[s1:e1]}' at {s1 + 1}-{e1}"
        if allow_shift:
            base_a, _ = _split_trailing_comma(a[s1:e1])
            if _is_real(base_a):
                shift += (e2 - s2) - (e1 - s1)
    return None


def _modal_table(g, c, s, e, kind, clusters, section_hdr: str = "", cluster_partf_out: dict | None = None,
                 single_partf_signs_out: dict | None = None, raw_table_out: dict | None = None):
    """Participation factors (sign per mode), effective modal mass, complex participation factors
    (modulus per row); degenerate clusters compared by full Gram matrix / sums.
    Each physical unit group uses its own column/group scale so kHz frequencies or rotational
    moments never drown out dimensionless/translational participation factors."""
    rg, rc = _rows(g, s, e), _rows(c, s, e)
    if [(m, len(v)) for _, m, v in rg] != [(m, len(v)) for _, m, v in rc]:
        return False, f"line {s + 1}: table rows differ"
    lead = 0
    if kind == "complex":   # rows: mode, freq (nherm=1, 3 cols) or freq_re+freq_im (nherm=0, 4 cols), then (re, im) pairs -> moduli
        def mod(v):
            if len(v) < 3:
                return list(v)
            ld = 2 if len(v) >= 4 and len(v) % 2 == 0 else 1
            pairs = [math.hypot(v[k], v[k + 1]) for k in range(ld, len(v) - 1, 2)]
            return [*v[:ld], *pairs]
        if rg and len(rg[0][2]) >= 3:
            lead = 2 if len(rg[0][2]) >= 4 and len(rg[0][2]) % 2 == 0 else 1
        rg = [(i, m, mod(v)) for i, m, v in rg]
        rc = [(i, m, mod(v)) for i, m, v in rc]
    ncol = len(rg[0][2]) if rg else 0
    col_scale = [
        max((abs(v[k]) for _, _, v in rg if k < len(v) and v[k] == v[k]), default=0.0)
        for k in range(ncol)
    ]
    block_scale = list(col_scale)
    n_freq = 0
    if kind == "complex":
        n_freq = lead
        if lead == 2 and ncol >= 2:
            # Pair freq_re and freq_im only when freq_im is all-zero in gold (undamped/rigid-body
            # round-off), so genuine small flutter/damping growth rates are never drowned out.
            freq_scale = max(col_scale[0], col_scale[1])
            block_scale[0] = freq_scale
            if col_scale[1] <= ZERO:
                block_scale[1] = freq_scale
        if ncol - lead == 6:
            tr_scale = max(col_scale[lead:lead + 3])
            rot_scale = max(col_scale[lead + 3:lead + 6])
            for k in range(lead, lead + 3):
                block_scale[k] = tr_scale
            for k in range(lead + 3, lead + 6):
                block_scale[k] = rot_scale
    elif kind == "partf_freq":
        # Steady-state PARTICIPATION FACTORS FOR FREQUENCY:
        # leading frequency column(s) preserved unsigned, followed by signed participation components.
        if ncol >= 2:
            hdr_u = section_hdr.upper()
            if ncol == 3 and "RAD/TIME" in hdr_u and "CYCLES/TIME" in hdr_u and "IMAGINARY" not in hdr_u:
                n_freq = 2
            elif ncol == 6 and "X-COMPONENT" in hdr_u:
                n_freq = 0
            elif ncol == 5 and "RAD/TIME" in hdr_u and "CYCLES/TIME" in hdr_u and "IMAGINARY" in hdr_u:
                n_freq = 3
            else:
                n_freq = 2 if (ncol >= 4 and ncol % 2 == 0) else 1
            if n_freq == 2 and ncol >= 2:
                freq_scale = max(col_scale[0], col_scale[1])
                block_scale[0] = freq_scale
                if col_scale[1] <= ZERO:
                    block_scale[1] = freq_scale
            if ncol - n_freq == 6:
                tr_scale = max(col_scale[n_freq:n_freq + 3])
                rot_scale = max(col_scale[n_freq + 3:n_freq + 6])
                for k in range(n_freq, n_freq + 3):
                    block_scale[k] = tr_scale
                for k in range(n_freq + 3, n_freq + 6):
                    block_scale[k] = rot_scale
            elif ncol - n_freq == 2:
                pf_scale = max(col_scale[n_freq], col_scale[n_freq + 1])
                if col_scale[n_freq] <= ZERO:
                    block_scale[n_freq] = pf_scale
                if col_scale[n_freq + 1] <= ZERO:
                    block_scale[n_freq + 1] = pf_scale
    elif ncol in (6, 7, 8):
        # Real participation factors / effective modal mass:
        # 6 cols -> (X, Y, Z, RX, RY, RZ); 7 cols -> (freq, X..RZ); 8 cols -> (freq_re, freq_im, X..RZ).
        n_freq = ncol - 6
        if n_freq == 2:
            freq_scale = max(col_scale[0], col_scale[1])
            block_scale[0] = freq_scale
            if col_scale[1] <= ZERO:
                block_scale[1] = freq_scale
        tr_scale = max(col_scale[n_freq:n_freq + 3])
        rot_scale = max(col_scale[n_freq + 3:n_freq + 6])
        for k in range(n_freq, n_freq + 3):
            block_scale[k] = tr_scale
        for k in range(n_freq + 3, n_freq + 6):
            block_scale[k] = rot_scale
    groups = {}
    group_modes: dict = {}
    for (i, m, vg), (_, _, vc) in zip(rg, rc):
        key = clusters.get(m, ("solo", m)) if kind != "complex" else ("solo", i)
        groups.setdefault(key, []).append((i, vg, vc))
        group_modes.setdefault(key, []).append(m)
    for key, items in groups.items():
        if len(items) == 1 or kind == "complex":
            for idx_item, (i, vg, vc) in enumerate(items):
                same = all(
                    _close(a, b, col_scale[k], block_scale[k])
                    for k, (a, b) in enumerate(zip(vg, vc))
                )
                flip = kind in ("partf", "partf_freq") and all(
                    _close(a, b if k < n_freq else -b, col_scale[k], block_scale[k])
                    for k, (a, b) in enumerate(zip(vg, vc))
                )
                if not (same or flip):
                    return False, f"line {i + 1}: modal table row differs"
                if single_partf_signs_out is not None and kind == "partf":
                    mode_m = group_modes[key][idx_item]
                    allowed = ({1} if same else set()) | ({-1} if flip else set())
                    single_partf_signs_out[mode_m] = single_partf_signs_out.get(mode_m, {1, -1}) & allowed
        elif kind == "effm":
            for k in range(ncol):
                for i, vg, vc in items:
                    if vg[k] != vg[k]:
                        if vc[k] == vc[k]:
                            return False, f"line {i + 1}: modal table row differs"
                    elif not math.isfinite(vc[k]) or (vg[k] >= -ZERO and vc[k] < -ZERO):
                        return False, f"line {i + 1}: negative or non-finite effective modal mass in column {k + 1}"
                sg = sum(vg[k] for _, vg, _ in items)
                sc = sum(vc[k] for _, _, vc in items)
                if not _close(sg, sc, col_scale[k] * len(items), block_scale[k] * len(items)):
                    return False, f"line {items[0][0] + 1}: cluster column {k + 1} differs"
        else:
            rt_m = math.sqrt(len(items))
            pf_cols: list[int] = []
            for k in range(ncol):
                if any(vg[k] != vg[k] for _, vg, _ in items):
                    for i, vg, vc in items:
                        if (vg[k] != vg[k]) != (vc[k] != vc[k]):
                            return False, f"line {i + 1}: modal table row differs"
                        if vg[k] == vg[k] and not _close(vg[k], vc[k], col_scale[k], block_scale[k]):
                            return False, f"line {i + 1}: cluster column {k + 1} differs"
                    continue
                for i, _, vc in items:
                    if not math.isfinite(vc[k]):
                        return False, f"line {i + 1}: non-finite participation factor in column {k + 1}"
                if k < n_freq:
                    for i, vg, vc in items:
                        if not _close(vg[k], vc[k], col_scale[k], block_scale[k]):
                            return False, f"line {i + 1}: cluster frequency column {k + 1} differs"
                    continue
                pf_cols.append(k)
            # Under any orthogonal rotation C = Q G across the degenerate cluster (Q^T Q = I),
            # the full Gram matrix C^T C == G^T G over all non-frequency participation columns
            # is invariant (diagonal norms alone miss rank loss such as ((1,1),(0,0))).
            for idx_a, a in enumerate(pf_cols):
                sa = max([col_scale[a], block_scale[a]] + [abs(vc[a]) for _, _, vc in items])
                if sa <= ZERO:
                    continue
                da_n = (TOL * col_scale[a] + FLOOR * block_scale[a]) / sa
                na_n = math.sqrt(sum((vg[a] / sa) ** 2 for _, vg, _ in items))
                for b in pf_cols[idx_a:]:
                    sb = max([col_scale[b], block_scale[b]] + [abs(vc[b]) for _, _, vc in items])
                    if sb <= ZERO:
                        continue
                    db_n = (TOL * col_scale[b] + FLOOR * block_scale[b]) / sb
                    nb_n = math.sqrt(sum((vg[b] / sb) ** 2 for _, vg, _ in items))
                    dot_g = sum((vg[a] / sa) * (vg[b] / sb) for _, vg, _ in items)
                    dot_c = sum((vc[a] / sa) * (vc[b] / sb) for _, _, vc in items)
                    lim_n = 2.0 * (na_n * rt_m * db_n + nb_n * rt_m * da_n + len(items) * da_n * db_n) + ZERO
                    if abs(dot_c - dot_g) > lim_n:
                        if a == b:
                            return False, f"line {items[0][0] + 1}: cluster column {a + 1} differs"
                        return False, (
                            f"line {items[0][0] + 1}: cluster participation Gram entry ({a + 1}, {b + 1}) differs"
                        )
            if cluster_partf_out is not None and kind == "partf" and isinstance(key, int) and pf_cols:
                # Record scale-normalized signed participation vectors per mode in this repeated-
                # frequency cluster so compare_text can enforce a single common orthogonal basis
                # across both participation factors and linear modal .dat print blocks.
                col_groups = (
                    [pf_cols[:3], pf_cols[3:6]] if len(pf_cols) == 6 else [[k] for k in pf_cols]
                )
                norm_g = [[] for _ in items]
                norm_c = [[] for _ in items]
                for cg in col_groups:
                    gscale = max((max(col_scale[k], block_scale[k]) for k in cg), default=0.0)
                    if gscale <= ZERO:
                        continue
                    for idx_r, (_, vg, vc) in enumerate(items):
                        for k in cg:
                            norm_g[idx_r].append(vg[k] / gscale)
                            norm_c[idx_r].append(vc[k] / gscale)
                if norm_g and norm_g[0]:
                    modes_in_grp = group_modes[key]
                    cluster_partf_out.setdefault(key, []).append(
                        {m: (norm_g[idx_r], norm_c[idx_r]) for idx_r, m in enumerate(modes_in_grp)}
                    )
    if raw_table_out is not None and kind in ("partf", "effm") and ncol > n_freq:
        raw_table_out["g"] = {m: vg for _, m, vg in rg}
        raw_table_out["c"] = {m: vc for _, m, vc in rc}
        raw_table_out["n_freq"] = n_freq
        raw_table_out["ncol"] = ncol
        raw_table_out["col_scale"] = col_scale
        raw_table_out["block_scale"] = block_scale
    return True, "ok"


def _check_partf_effm_square_consistency(partf_tbl: dict, effm_tbl: dict) -> str | None:
    """When both PARTICIPATION FACTORS and EFFECTIVE MODAL MASS appear for the same real
    eigenvalue table and gold satisfies m_{i,a} ~= p_{i,a}^2 (mass-normalized modes), enforce
    per-mode m_{i,a} ~= p_{i,a}^2 on the candidate too."""
    p_nf, m_nf = partf_tbl["n_freq"], effm_tbl["n_freq"]
    k_cnt = partf_tbl["ncol"] - p_nf
    if k_cnt <= 0 or k_cnt != effm_tbl["ncol"] - m_nf:
        return None
    common_modes = sorted(set(partf_tbl["g"]) & set(effm_tbl["g"]))
    if not common_modes:
        return None
    p_cs, p_bs = partf_tbl["col_scale"], partf_tbl["block_scale"]
    m_cs, m_bs = effm_tbl["col_scale"], effm_tbl["block_scale"]
    has_nonzero_gold = False
    for m in common_modes:
        pg_row, mg_row = partf_tbl["g"][m], effm_tbl["g"][m]
        for a in range(k_cnt):
            pg, mg = pg_row[p_nf + a], mg_row[m_nf + a]
            if not (math.isfinite(pg) and math.isfinite(mg)):
                continue
            if abs(mg) > ZERO:
                has_nonzero_gold = True
            allow_g = max(5.0 * TOL * max(abs(mg), pg * pg), 5.0 * FLOOR * m_bs[m_nf + a], ZERO)
            if abs(mg - pg * pg) > allow_g:
                return None
    if not has_nonzero_gold:
        return None
    for m in common_modes:
        pc_row, mc_row = partf_tbl["c"][m], effm_tbl["c"][m]
        for a in range(k_cnt):
            pc, mc = pc_row[p_nf + a], mc_row[m_nf + a]
            if not (math.isfinite(pc) and math.isfinite(mc)):
                return f"mode {m} effective modal mass column {a + 1} is non-finite"
            dp = TOL * p_cs[p_nf + a] + FLOOR * p_bs[p_nf + a]
            dm = TOL * m_cs[m_nf + a] + FLOOR * m_bs[m_nf + a]
            allow_c = 2.0 * (dm + 2.0 * abs(pc) * dp + dp * dp) + ZERO
            if abs(mc - pc * pc) > allow_c:
                return (
                    f"mode {m} effective modal mass column {a + 1} ({mc:.6g}) "
                    f"does not match squared participation factor ({pc * pc:.6g})"
                )
    return None


def compare_text(gold: bytes, cand: bytes, name: str | None = None):
    g = _split_lines(masked(gold, kind="text", name=name).decode("latin-1"))
    c = _split_lines(masked(cand, kind="text", name=name).decode("latin-1"))
    if len(g) != len(c):
        return False, f"line count {len(c)} != {len(g)}"
    ctrl_err = _check_ctrl_delims(g, c)
    if ctrl_err:
        return False, ctrl_err
    for i, (a, b) in enumerate(zip(g, c)):   # blank lines (block separators) must stay blank
        if not a.strip() and b.strip():
            return False, f"line {i + 1}: '{b.strip()[:40]}' where the gold has a blank line"
    clusters = {}
    in_eigv = False
    in_buckv = False
    eigv_has_eig_col = False
    eigv_saw_hdr = False
    section = None
    section_hdr = ""
    modal_table_id = 0
    active_modal_modes: list[tuple[object, float]] = []
    active_eig_num: int | None = None
    active_eig_time: float | None = None
    dat_mode_signs: dict[tuple, set[int]] = {}
    dat_field_occ: dict[tuple, int] = {}
    pending_modal_meta = None
    cluster_members_by_tbl: dict[tuple[int, int], list[int]] = {}
    degen_dat_blocks: dict[tuple[int, int], dict[int, list[dict]]] = {}
    degen_partf_blocks: dict[tuple[int, int], list[dict[int, tuple[list[float], list[float]]]]] = {}
    raw_partf_by_tbl: dict[int, dict] = {}
    raw_effm_by_tbl: dict[int, dict] = {}
    cgx_modal_ds: set[int] = set()
    cgx_seen_1pmode = False
    cgx_last_100c_modal = False

    def _degen_cluster_for(mkey):
        """Return ((tbl_id, cid), mode_no) if mkey belongs to a repeated-eigenvalue cluster."""
        if not isinstance(mkey, tuple) or len(mkey) != 2:
            return None
        tbl_id, mid = mkey
        if tbl_id != modal_table_id:
            return None
        if isinstance(mid, int):
            mode_no = mid
        elif isinstance(mid, tuple) and len(mid) == 2 and isinstance(mid[1], int):
            mode_no = mid[1]
        else:
            return None
        cid = clusters.get(mode_no)
        if cid is None:
            return None
        ckey = (tbl_id, cid)
        if len(cluster_members_by_tbl.get(ckey, ())) > 1:
            return ckey, mode_no
        return None

    def _resolve_modal_print_key(hdr_info):
        """Map a parsed linear .dat printout header to a mode key, or None if non-modal."""
        field, set_name, kind, val = hdr_info
        if kind == "mode":
            if active_modal_modes and isinstance(val, int):
                matches = [
                    mid for mid, _ in active_modal_modes
                    if mid == val or (isinstance(mid, tuple) and mid[-1] == val)
                ]
                if len(matches) == 1:
                    return (modal_table_id, matches[0])
            return (modal_table_id, "explicit_mode", val)
        if active_eig_num is not None:
            if active_modal_modes:
                matches = [
                    mid for mid, _ in active_modal_modes
                    if mid == active_eig_num or (isinstance(mid, tuple) and mid[-1] == active_eig_num)
                ]
                if len(matches) == 1:
                    return (modal_table_id, matches[0])
            return (modal_table_id, "eig_num", active_eig_num)
        if not active_modal_modes:
            return None
        matches = [
            mid for mid, mval in active_modal_modes
            if _close(mval, val, abs(mval))
        ]
        if not matches:
            return None
        if len(matches) == 1:
            return (modal_table_id, matches[0])
        occ_key = (modal_table_id, field, set_name, matches[0])
        occ = dat_field_occ.get(occ_key, 0)
        dat_field_occ[occ_key] = occ + 1
        return (modal_table_id, matches[min(occ, len(matches) - 1)])

    for s, e in _blocks(g):
        head = " ".join(g[s:e])
        for ln in g[s:e]:
            if _CGX_REC_1PMODE_RE.match(ln):
                cgx_seen_1pmode = True
            elif _CGX_REC_100C_RE.match(ln):
                rec_body = ln[7:] if ln.startswith("record:") else ln
                ictype = rec_body[56:58].strip() if len(rec_body) >= 58 else ""
                cgx_last_100c_modal = ("MODAL" in rec_body) or (ictype in ("2", "3", "4")) or cgx_seen_1pmode
            else:
                rm = _CGX_READ_DS_RE.match(ln)
                if rm is not None:
                    if cgx_last_100c_modal:
                        cgx_modal_ds.add(int(rm.group(1)))
                    cgx_seen_1pmode = False
                    cgx_last_100c_modal = False
        # Detect CGX `ds <n> e <k>` Extremal values block (max:<val> at node:<id> / min:<val> at node:<id>)
        # so numeric values are compared with solver tolerance and modal linear datasets permit
        # consistent eigenvector sign reversal (max <-> -min with swapped extrema node IDs).
        cgx_ext_skip: set[int] = set()
        for idx_l in range(s, e - 2):
            if not _CGX_EXTREMAL_HDR_RE.match(g[idx_l]):
                continue
            gm_max = _CGX_EXTREMAL_LINE_RE.match(g[idx_l + 1])
            gm_min = _CGX_EXTREMAL_LINE_RE.match(g[idx_l + 2])
            if not (gm_max and gm_min and gm_max.group(2) == "max" and gm_min.group(2) == "min"):
                continue
            cm_max = _CGX_EXTREMAL_LINE_RE.match(c[idx_l + 1])
            cm_min = _CGX_EXTREMAL_LINE_RE.match(c[idx_l + 2])
            if not (cm_max and cm_min and cm_max.group(2) == "max" and cm_min.group(2) == "min"):
                continue
            g_max_s, g_min_s = gm_max.group(3), gm_min.group(3)
            c_max_s, c_min_s = cm_max.group(3), cm_min.group(3)
            if not (REAL.match(g_max_s) and REAL.match(g_min_s)):
                continue
            if not (REAL.match(c_max_s) and REAL.match(c_min_s)):
                return False, f"line {idx_l + 2}: non-numeric CGX extremal value"
            if gm_max.group(4) != cm_max.group(4) or gm_min.group(4) != cm_min.group(4):
                return False, f"line {idx_l + 2}: CGX extremal entity label mismatch"
            g_max_v, g_min_v = _to_float(g_max_s), _to_float(g_min_s)
            c_max_v, c_min_v = _to_float(c_max_s), _to_float(c_min_s)
            ext_scale = max(abs(g_max_v), abs(g_min_v))
            is_modal_linear = False
            if idx_l > s:
                ds_m = _CGX_DS_SELECT_RE.match(g[idx_l - 1])
                if ds_m is not None:
                    ds_no = _safe_int(ds_m.group(1))
                    ds_field = ds_m.group(2).upper()
                    if (
                        ds_field in _MODAL_LINEAR_FIELDS
                        and ((ds_no is not None and ds_no in cgx_modal_ds) or "MODAL" in g[idx_l - 1])
                    ):
                        is_modal_linear = True
            direct_fmt_ok = (
                _num_format_ok(g_max_s, c_max_s, strict_frd=False, block_max=ext_scale)
                and _num_format_ok(g_min_s, c_min_s, strict_frd=False, block_max=ext_scale)
            )
            flip_fmt_ok = (
                _num_format_ok(g_max_s, c_min_s, strict_frd=False, block_max=ext_scale)
                and _num_format_ok(g_min_s, c_max_s, strict_frd=False, block_max=ext_scale)
            )
            direct_ok = (
                direct_fmt_ok
                and gm_max.group(5) == cm_max.group(5)
                and gm_min.group(5) == cm_min.group(5)
                and _close(g_max_v, c_max_v, abs(g_max_v), ext_scale)
                and _close(g_min_v, c_min_v, abs(g_min_v), ext_scale)
            )
            flip_ok = (
                is_modal_linear
                and flip_fmt_ok
                and gm_max.group(5) == cm_min.group(5)
                and gm_min.group(5) == cm_max.group(5)
                and _close(g_max_v, -c_min_v, abs(g_max_v), ext_scale)
                and _close(g_min_v, -c_max_v, abs(g_min_v), ext_scale)
            )
            if not (direct_ok or flip_ok):
                if not direct_fmt_ok and not (is_modal_linear and flip_fmt_ok):
                    return False, f"line {idx_l + 2}: CGX extremal numeric format differs from gold"
                if gm_max.group(5) != cm_max.group(5) or gm_min.group(5) != cm_min.group(5):
                    return False, (
                        f"line {idx_l + 2}: CGX extremal node mismatch "
                        f"(max node:{cm_max.group(5)} min node:{cm_min.group(5)} vs "
                        f"gold max node:{gm_max.group(5)} min node:{gm_min.group(5)})"
                    )
                return False, (
                    f"line {idx_l + 2}: CGX extremal values "
                    f"(max:{c_max_s} min:{c_min_s}) vs gold (max:{g_max_s} min:{g_min_s})"
                )
            cgx_ext_skip.add(idx_l + 1)
            cgx_ext_skip.add(idx_l + 2)
        is_eigv_block = False
        eig_num_match = _EIGVAL_NUM_RE.match(g[s])
        if "S T E P" in head:
            in_eigv = False
            in_buckv = False
            active_modal_modes = []
            active_eig_num = None
            active_eig_time = None
            pending_modal_meta = None
        if EIGV in head:
            in_eigv = True
            in_buckv = False
            eigv_has_eig_col = False
            eigv_saw_hdr = False
            clusters = {}
            modal_table_id += 1
            active_modal_modes = []
            active_eig_num = None
            active_eig_time = None
            pending_modal_meta = None
        elif BUCKV in head:
            in_buckv = True
            in_eigv = False
            section = None
            section_hdr = ""
            modal_table_id += 1
            active_modal_modes = []
            active_eig_num = None
            active_eig_time = None
            pending_modal_meta = None
        elif eig_num_match is not None:
            in_eigv = False
            in_buckv = False
            section = None
            section_hdr = ""
            active_eig_num = _safe_int(eig_num_match.group(1))
            active_eig_time = None
            pending_modal_meta = None
        elif active_eig_num is not None and _DAT_SPACED_HDR_RE.match(g[s]):
            active_eig_num = None
            active_eig_time = None
            if "N O D A L   D I A M E T E R" in head:
                modal_table_id += 1
            else:
                active_modal_modes = []
            pending_modal_meta = None
        if PARTF in head and "F O R   M O D E" in head:
            in_eigv = False
            in_buckv = False
            section = "complex"
            section_hdr = head
            active_eig_num = None
            active_eig_time = None
            pending_modal_meta = None
        elif _PARTF_FREQ_RE.search(head):
            in_eigv = False
            in_buckv = False
            section = "partf_freq"
            section_hdr = head
            active_modal_modes = []
            active_eig_num = None
            active_eig_time = None
            pending_modal_meta = None
        elif PARTF in head:
            in_eigv = False
            in_buckv = False
            section = "partf"
            section_hdr = head
            active_eig_num = None
            active_eig_time = None
            pending_modal_meta = None
        elif EFFM in head:
            in_eigv = False
            in_buckv = False
            section = "effm"
            section_hdr = head
            active_eig_num = None
            active_eig_time = None
            pending_modal_meta = None
        elif section and _rows(g, s, e):
            pf_out: dict | None = {} if section == "partf" else None
            single_signs: dict | None = {} if section == "partf" else None
            raw_tbl: dict | None = {} if section in ("partf", "effm") else None
            ok, msg = _modal_table(
                g, c, s, e, section, clusters, section_hdr=section_hdr,
                cluster_partf_out=pf_out, single_partf_signs_out=single_signs, raw_table_out=raw_tbl,
            )
            if not ok:
                return ok, msg
            if pf_out:
                for p_cid, p_maps in pf_out.items():
                    degen_partf_blocks.setdefault((modal_table_id, p_cid), []).extend(p_maps)
            if single_signs:
                for m_id, allowed in single_signs.items():
                    if active_modal_modes:
                        matches = [
                            mid for mid, _ in active_modal_modes
                            if mid == m_id or (isinstance(mid, tuple) and mid[-1] == m_id)
                        ]
                        mkey = (modal_table_id, matches[0]) if len(matches) == 1 else (modal_table_id, m_id)
                    else:
                        mkey = (modal_table_id, m_id)
                    prev_signs = dat_mode_signs.get(mkey, {1, -1})
                    joined = prev_signs & allowed
                    if not joined:
                        return False, (
                            f"line {s + 1}: participation factor sign conflicts with modal .dat fields for mode {m_id}"
                        )
                    dat_mode_signs[mkey] = joined
            if raw_tbl and "g" in raw_tbl:
                if section == "partf":
                    raw_partf_by_tbl[modal_table_id] = raw_tbl
                elif section == "effm":
                    raw_effm_by_tbl[modal_table_id] = raw_tbl
                if modal_table_id in raw_partf_by_tbl and modal_table_id in raw_effm_by_tbl:
                    sq_err = _check_partf_effm_square_consistency(
                        raw_partf_by_tbl[modal_table_id], raw_effm_by_tbl[modal_table_id],
                    )
                    if sq_err:
                        return False, f"line {s + 1}: {sq_err}"
            # the rows' text (mode numbers) must still match; other lines of the block (the TOTAL
            # row of the effective modal mass) are compared with decoupled translation/rotation scales
            rows = {i for i, _, _ in _rows(g, s, e)}
            for i in range(s, e):
                tg, tc = _tokens(g[i]), _tokens(c[i])
                if len(tg) != len(tc):
                    return False, f"line {i + 1}: token count differs"
                bad = _layout(i, g[i], c[i])
                if bad:
                    return False, bad
                if i in rows:
                    if tg[0] != tc[0]:
                        return False, f"line {i + 1}: mode {tc[0]} != gold {tg[0]}"
                    continue
                real_idxs = [idx for idx, a_ in enumerate(tg) if _is_real(a_)]
                real_vals = [abs(_to_float(tg[idx])) for idx in real_idxs]
                xmax_line = max(real_vals, default=0.0)
                line_bmax: dict[int, float] = {}
                if section == "effm" and len(real_idxs) == 6:
                    tr_s = max(real_vals[:3])
                    rot_s = max(real_vals[3:6])
                    for idx in real_idxs[:3]:
                        line_bmax[idx] = tr_s
                    for idx in real_idxs[3:6]:
                        line_bmax[idx] = rot_s
                for idx, (a_, b_) in enumerate(zip(tg, tc)):
                    if _is_real(a_):
                        va = _to_float(a_)
                        bmax_i = line_bmax.get(idx, xmax_line)
                        if not REAL.match(b_) or not _close(va, _to_float(b_), abs(va), bmax_i):
                            return False, f"line {i + 1}: {b_} vs gold {a_}"
                    elif a_ != b_:
                        return False, f"line {i + 1}: '{b_}' != gold '{a_}'"
            section = None
            section_hdr = ""
            pending_modal_meta = None
            continue
        elif section and not any(_is_real(t) for l in g[s:e] for t in _tokens(l)):
            section_hdr = (section_hdr + " " + head).strip()
            pending_modal_meta = None
            pass  # column headers between a section title and its rows
        else:
            section = None
            section_hdr = ""
            if in_eigv:
                if "S T E P" in head:
                    in_eigv = False
                else:
                    if "EIGENVALUE" in head:
                        eigv_has_eig_col = True
                    if any(w in head for w in ("MODE", "EIGENVALUE", "FREQUENCY", "RAD/TIME", "CYCLES/TIME")):
                        eigv_saw_hdr = True
                    blk_cl = _eigen_clusters_in_block(g, s, e)
                    if blk_cl:
                        clusters = blk_cl
                        for m_id, m_cid in blk_cl.items():
                            cluster_members_by_tbl.setdefault((modal_table_id, m_cid), []).append(m_id)
                        is_eigv_block = True
                        active_modal_modes.extend(
                            _eigen_entries_in_block(g, s, e, has_eig_col=(eigv_has_eig_col or not eigv_saw_hdr))
                        )
                    elif (EIGV not in head
                          and not any(w in head for w in (
                              "MODE", "EIGENVALUE", "FREQUENCY", "RAD/TIME",
                              "CYCLES/TIME", "NODAL", "DIAMETER", "REAL", "IMAGINARY",
                          ))):
                        in_eigv = False
            elif in_buckv:
                blk_buck = _buckling_entries_in_block(g, s, e)
                if blk_buck:
                    active_modal_modes.extend(blk_buck)
                elif (BUCKV not in head
                      and not any(w in head for w in ("MODE", "BUCKLING", "FACTOR"))):
                    in_buckv = False
        # Detect *NODE PRINT / *EL PRINT / *CONTACT PRINT headers (either standalone header
        # block preceding the numeric data block, or first line of a combined header+data block).
        # Regardless of modal status, header time/frequency must be compared separately so it
        # never inflates data-row block tolerances (AUD-002).
        hdr_idx = s + 1 if (eig_num_match is not None and e - s > 1) else s
        hdr_m = _DAT_PRINT_HDR_RE.match(g[hdr_idx]) if not is_eigv_block else None
        any_print_hdr = (hdr_m is not None) or (
            not is_eigv_block and _DAT_ANY_PRINT_HDR_RE.match(g[hdr_idx]) is not None
        )
        if any_print_hdr:
            in_eigv = False
            in_buckv = False
            if active_eig_num is not None and hdr_m is not None and hdr_m.group("kind").lower() == "time":
                hdr_time = _to_float(hdr_m.group("val"))
                if active_eig_time is None:
                    active_eig_time = hdr_time
                elif not _close(active_eig_time, hdr_time, abs(active_eig_time)):
                    active_eig_num = None
                    active_eig_time = None
        hdr_info = _parse_dat_modal_print_header(g[hdr_idx]) if hdr_m is not None else None
        modal_dat_key = None
        modal_hdr_info = None
        modal_data_start = s
        if hdr_info is not None:
            resolved_key = _resolve_modal_print_key(hdr_info)
            if hdr_idx == e - 1:
                pending_modal_meta = (resolved_key, hdr_info) if resolved_key is not None else None
            else:
                modal_dat_key = resolved_key
                modal_hdr_info = hdr_info
                modal_data_start = hdr_idx + 1
                pending_modal_meta = None
        elif any_print_hdr:
            # Non-linear printout header (e.g. internal energy, equivalent plastic strain, volume):
            # clear any prior pending linear modal header so it can never leak onto this block.
            pending_modal_meta = None
        elif pending_modal_meta is not None:
            # Apply pending modal key only if this block contains numeric data (not another header).
            if any(_is_real(_split_trailing_comma(t)[0]) for l in g[s:e] for t in _tokens(l)):
                modal_dat_key, modal_hdr_info = pending_modal_meta
                modal_data_start = s
            pending_modal_meta = None
        data_start = (hdr_idx + 1) if (any_print_hdr and hdr_idx < e - 1) else s
        if modal_dat_key is not None and modal_data_start > data_start:
            data_start = modal_data_start
        xmax, col = 0.0, {}
        for ln in g[data_start:e]:
            for k, t in enumerate(_tokens(ln)):
                bt, _ = _split_trailing_comma(t)
                if _is_real(bt):
                    v = abs(_to_float(bt))
                    xmax = max(xmax, v); col[k] = max(col.get(k, 0.0), v)
                elif "," in t:
                    for sub in t.split(","):
                        if _is_real(sub):
                            v = abs(_to_float(sub))
                            xmax = max(xmax, v); col[k] = max(col.get(k, 0.0), v)
                elif ":" in t:
                    kr = _split_key_real(bt)
                    if kr is not None:
                        v = abs(_to_float(kr[1]))
                        xmax = max(xmax, v)
                        col[k] = max(col.get(k, 0.0), v)
        col_block: dict[int, float] | None = None
        if is_eigv_block and col:
            # In EIGENVALUE OUTPUT tables, EIGENVALUE (omega^2) is orders of magnitude larger than
            # FREQUENCY (omega in rad/time and f in cycles/time). Keep each physical unit column on
            # its own scale so eigenvalue magnitude never washes out frequency errors, while still
            # pairing real & imaginary parts of the same frequency unit for rigid-body round-off.
            rcols = sorted(col)
            col_block = {k: col[k] for k in rcols}
            if len(rcols) == 4:
                if eigv_saw_hdr and not eigv_has_eig_col:
                    # Complex frequency table: (rad_re, hz_re, rad_im, hz_im)
                    rad_scale = max(col[rcols[0]], col[rcols[2]])
                    hz_scale = max(col[rcols[1]], col[rcols[3]])
                    col_block[rcols[0]] = rad_scale
                    col_block[rcols[2]] = rad_scale
                    col_block[rcols[1]] = hz_scale
                    col_block[rcols[3]] = hz_scale
                else:
                    # Real / cyclic frequency table: (eigenvalue, rad_re, hz_re, rad_im)
                    rad_scale = max(col[rcols[1]], col[rcols[3]])
                    col_block[rcols[1]] = rad_scale
                    col_block[rcols[3]] = rad_scale
        degen_info = _degen_cluster_for(modal_dat_key) if modal_dat_key is not None else None
        degen_g_vals: list[float] = []
        degen_c_vals: list[float] = []
        degen_entity_sig: list[tuple[str, ...]] = []
        modal_same_ok = True
        modal_flip_ok = True
        modal_first_err = None
        for i in range(s, e):
            if i in cgx_ext_skip:
                continue
            tg, tc = _tokens(g[i]), _tokens(c[i])
            if len(tg) != len(tc):
                return False, f"line {i + 1}: {len(tc)} tokens != {len(tg)}"
            in_modal_data = modal_dat_key is not None and i >= modal_data_start
            line_nonreal: list[str] = []
            for k, (a, b) in enumerate(zip(tg, tc)):
                ba, ca = _split_trailing_comma(a)
                bb, cb = _split_trailing_comma(b)
                bmax = col_block.get(k, xmax) if col_block is not None else xmax
                if ca == cb and _is_real(ba):
                    if not REAL.match(bb):
                        return False, f"line {i + 1}: '{b}' is not a number (gold '{a}')"
                    va, vb = _to_float(ba), _to_float(bb)
                    is_hdr_line = i < data_start
                    eff_col = abs(va) if is_hdr_line else col[k]
                    eff_bmax = abs(va) if is_hdr_line else bmax
                    if not _num_format_ok(ba, bb, strict_frd=False, block_max=eff_bmax):
                        return False, f"line {i + 1}: numeric format/precision of '{b}' does not match gold '{a}'"
                    if in_modal_data:
                        if degen_info is not None:
                            degen_g_vals.append(va)
                            degen_c_vals.append(vb)
                        if not _close(va, vb, eff_col, eff_bmax):
                            modal_same_ok = False
                            if modal_first_err is None:
                                modal_first_err = f"line {i + 1}: {b} vs gold {a} (column max {eff_col:.4g}, block max {eff_bmax:.4g})"
                        if not _close(va, -vb, eff_col, eff_bmax):
                            modal_flip_ok = False
                    else:
                        if not _close(va, vb, eff_col, eff_bmax):
                            return False, f"line {i + 1}: {b} vs gold {a} (column max {eff_col:.4g}, block max {eff_bmax:.4g})"
                elif a != b and "," in a and "," in b:
                    fa, fb = a.split(","), b.split(",")
                    if len(fa) != len(fb) or not any(_is_real(x) for x in fa):
                        return False, _clip(f"line {i + 1}: '{_clip(b, 200)}' != gold '{_clip(a, 200)}'")
                    for x, y in zip(fa, fb):
                        if x == y:
                            if in_modal_data and _is_real(x):
                                vx = _to_float(x)
                                if degen_info is not None:
                                    degen_g_vals.append(vx)
                                    degen_c_vals.append(vx)
                                if not _close(vx, -vx, col.get(k, bmax), bmax):
                                    modal_flip_ok = False
                            elif in_modal_data:
                                line_nonreal.append(x)
                            continue
                        if _is_real(x):
                            if not REAL.match(y):
                                return False, _clip(f"line {i + 1}: '{_clip(y, 200)}' is not a number (gold '{_clip(x, 200)}')")
                            vx, vy = _to_float(x), _to_float(y)
                            is_hdr_line = i < data_start
                            eff_c = abs(vx) if is_hdr_line else col.get(k, bmax)
                            eff_b = abs(vx) if is_hdr_line else bmax
                            if not _num_format_ok(x, y, strict_frd=False, block_max=eff_b):
                                return False, _clip(f"line {i + 1}: numeric format/precision of '{_clip(y, 200)}' does not match gold '{_clip(x, 200)}'")
                            if in_modal_data:
                                if degen_info is not None:
                                    degen_g_vals.append(vx)
                                    degen_c_vals.append(vy)
                                if not _close(vx, vy, eff_c, eff_b):
                                    modal_same_ok = False
                                    if modal_first_err is None:
                                        modal_first_err = _clip(f"line {i + 1}: {y} vs gold {x} (column max {eff_c:.4g}, block max {eff_b:.4g})")
                                if not _close(vx, -vy, eff_c, eff_b):
                                    modal_flip_ok = False
                            elif not _close(vx, vy, eff_c, eff_b):
                                return False, _clip(f"line {i + 1}: {y} vs gold {x} (column max {eff_c:.4g}, block max {eff_b:.4g})")
                        else:
                            return False, _clip(f"line {i + 1}: '{_clip(b, 200)}' != gold '{_clip(a, 200)}'")
                elif a != b and ":" in a and ":" in b and ca == cb:
                    kr_a = _split_key_real(ba)
                    idx_b = bb.rfind(":")
                    if kr_a is not None and idx_b > 0 and bb[:idx_b] == kr_a[0]:
                        va_s, vb_s = kr_a[1], bb[idx_b + 1:]
                        if not REAL.match(vb_s):
                            return False, _clip(f"line {i + 1}: '{_clip(b, 200)}' is not a number (gold '{_clip(a, 200)}')")
                        va, vb = _to_float(va_s), _to_float(vb_s)
                        is_hdr_line = i < data_start
                        eff_c = abs(va) if is_hdr_line else max(col.get(k, 0.0), abs(va))
                        eff_b = abs(va) if is_hdr_line else max(bmax, abs(va))
                        if not _num_format_ok(va_s, vb_s, strict_frd=False, block_max=eff_b):
                            return False, _clip(f"line {i + 1}: numeric format/precision of '{_clip(b, 200)}' does not match gold '{_clip(a, 200)}'")
                        if not _close(va, vb, eff_c, eff_b):
                            return False, _clip(f"line {i + 1}: {b} vs gold {a} (column max {eff_c:.4g}, block max {eff_b:.4g})")
                    else:
                        return False, _clip(f"line {i + 1}: '{_clip(b, 200)}' != gold '{_clip(a, 200)}'")
                elif a != b:
                    return False, _clip(f"line {i + 1}: '{_clip(b, 200)}' != gold '{_clip(a, 200)}'")
                elif in_modal_data:
                    line_nonreal.append(a)
            if in_modal_data and degen_info is not None:
                degen_entity_sig.append(tuple(line_nonreal))
            bad = _layout(i, g[i], c[i])
            if bad:
                return False, bad
        if modal_dat_key is not None:
            if degen_info is not None and degen_g_vals:
                ckey, mode_no = degen_info
                f_label = (modal_hdr_info[0], modal_hdr_info[1]) if modal_hdr_info is not None else ("", "")
                degen_dat_blocks.setdefault(ckey, {}).setdefault(mode_no, []).append({
                    "field": f_label[0],
                    "set": f_label[1],
                    "sig": tuple(degen_entity_sig),
                    "g": degen_g_vals,
                    "c": degen_c_vals,
                    "line": modal_data_start,
                    "same_ok": modal_same_ok,
                    "flip_ok": modal_flip_ok,
                    "first_err": modal_first_err,
                    "mkey": modal_dat_key,
                })
            else:
                if not (modal_same_ok or modal_flip_ok):
                    return False, modal_first_err or f"line {modal_data_start + 1}: modal block differs (also with sign flipped)"
                allowed = ({1} if modal_same_ok else set()) | ({-1} if modal_flip_ok else set())
                prev_signs = dat_mode_signs.get(modal_dat_key, {1, -1})
                joined = prev_signs & allowed
                if not joined:
                    return False, (
                        f"line {modal_data_start + 1}: modal .dat block has inconsistent eigenvector sign across fields"
                    )
                dat_mode_signs[modal_dat_key] = joined
    # Evaluate deferred degenerate-eigenvalue linear .dat print blocks by cluster: require one
    # common orthogonal transformation across all corresponding linear fields (matching FRD).
    for ckey, by_mode in degen_dat_blocks.items():
        expected_modes = cluster_members_by_tbl.get(ckey, [])
        present_modes = [m for m in expected_modes if m in by_mode]
        if len(present_modes) < 2 or len(present_modes) != len(expected_modes):
            # Partial cluster printout: fall back to strict per-mode sign-flip consistency.
            for m in sorted(by_mode):
                for blk in by_mode[m]:
                    if not (blk["same_ok"] or blk["flip_ok"]):
                        return False, blk["first_err"] or f"line {blk['line'] + 1}: modal block differs"
                    allowed = ({1} if blk["same_ok"] else set()) | ({-1} if blk["flip_ok"] else set())
                    prev_signs = dat_mode_signs.get(blk["mkey"], {1, -1})
                    joined = prev_signs & allowed
                    if not joined:
                        return False, f"line {blk['line'] + 1}: modal .dat block has inconsistent eigenvector sign across fields"
                    dat_mode_signs[blk["mkey"]] = joined
            continue
        # Group blocks per mode by (field, set, occurrence_index) and verify matching entity structure.
        per_mode_keyed: dict[int, dict[tuple[str, str, int], dict]] = {}
        for m in present_modes:
            occ_c: dict[tuple[str, str], int] = {}
            km: dict[tuple[str, str, int], dict] = {}
            for blk in by_mode[m]:
                fs = (blk["field"], blk["set"])
                idx = occ_c.get(fs, 0)
                occ_c[fs] = idx + 1
                km[(fs[0], fs[1], idx)] = blk
            per_mode_keyed[m] = km
        ref_keys = list(per_mode_keyed[present_modes[0]].keys())
        if any(list(per_mode_keyed[m].keys()) != ref_keys for m in present_modes[1:]):
            # Modes in this cluster printed different field sets; fall back per-mode.
            for m in present_modes:
                for blk in by_mode[m]:
                    if not (blk["same_ok"] or blk["flip_ok"]):
                        return False, blk["first_err"] or f"line {blk['line'] + 1}: modal block differs"
            continue
        G_joint: list[list[float]] = [[] for _ in present_modes]
        C_joint: list[list[float]] = [[] for _ in present_modes]
        joint_fields: list[str] = []
        for fkey in ref_keys:
            blks = [per_mode_keyed[m][fkey] for m in present_modes]
            if any(b["sig"] != blks[0]["sig"] or len(b["g"]) != len(blks[0]["g"]) for b in blks[1:]):
                for b in blks:
                    if not (b["same_ok"] or b["flip_ok"]):
                        return False, b["first_err"] or f"line {b['line'] + 1}: modal block differs"
                continue
            fscale = max((abs(v) for b in blks for v in b["g"] if math.isfinite(v)), default=0.0)
            if not _subspace_ok([b["g"] for b in blks], [b["c"] for b in blks], fscale):
                return False, f"line {blks[0]['line'] + 1}: degenerate .dat modal {fkey[0]} subspace differs"
            if fscale > ZERO:
                joint_fields.append(fkey[0])
                for j, b in enumerate(blks):
                    G_joint[j].extend(x / fscale for x in b["g"])
                    C_joint[j].extend(y / fscale for y in b["c"])
        if ckey in degen_partf_blocks:
            for p_map in degen_partf_blocks[ckey]:
                if all(m in p_map for m in present_modes):
                    joint_fields.append("participation factors")
                    for j, m in enumerate(present_modes):
                        pg_v, pc_v = p_map[m]
                        G_joint[j].extend(pg_v)
                        C_joint[j].extend(pc_v)
        if len(joint_fields) >= 2 and not _subspace_ok(G_joint, C_joint, 1.0):
            return False, (
                f"line {by_mode[present_modes[0]][0]['line'] + 1}: degenerate .dat modes "
                f"have inconsistent eigenvector basis across fields ({', '.join(joint_fields)})"
            )
    if name:
        lname = name.lower()
        if lname.endswith(".msh"):
            merr = _check_abq_mesh_geometry(g, c)
            if merr:
                return False, merr
        elif lname.endswith(".vtk"):
            verr = _check_legacy_vtk_geometry(g, c)
            if verr:
                return False, verr
        elif lname.endswith(".stl"):
            serr = _check_stl_geometry(g, c)
            if serr:
                return False, serr
        elif lname.endswith((".fbd", ".fbb")):
            ferr = _check_fbd_geometry(g, c)
            if ferr:
                return False, ferr
    return True, "ok"


# ------------------------------------------------------------------ frd

def _frd_start(line):
    """Column where values start: 13 in the long format (I10 numbers, written by ccx), 8 in the
    short format (I5 numbers, written by cgx). Uses strictly ASCII whitespace."""
    f = line[3:13].strip(_FRD_WS)
    return 13 if (f == "" or _is_ascii_digits(f)) else 8


def _frd_slots(line, start=None, width=12):
    """Which fixed-width value slots of a -1/-2 record are filled (blank ones count too).
    Uses strictly ASCII whitespace so non-breaking space (0xa0) counts as occupied."""
    start = _frd_start(line) if start is None else start
    rest = line[start:].rstrip("\n").rstrip(_FRD_WS)
    return [bool(rest[i:i + width].strip(_FRD_WS)) for i in range(0, len(rest), width)]


def _frd_fields(line, start=None, width=12):
    start = _frd_start(line) if start is None else start
    rest = line[start:].rstrip("\n")
    return [rest[i:i + width] for i in range(0, len(rest), width) if rest[i:i + width].strip(_FRD_WS)]


def _subspace_ok(G, C, scale):
    """Every candidate vector lies in span(G) and every gold vector in span(C), within TOL*scale."""
    if any(not math.isfinite(x) for v in C for x in v):
        return False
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
    U = basis(G)
    if not (inside(C, U) and inside(G, basis(C))):
        return False
    # Same span is not enough: an orthogonal rotation within the degenerate cluster (C = Q G, Q^T Q = I)
    # preserves physical-coordinate covariance G^T G == C^T C. Expressed in the orthonormal basis U of
    # span(G) (r x N, r <= k), G = A U and C = B U so G^T G == C^T C iff the r x r matrices A^T A and
    # B^T B match entrywise (strictly stronger than singular-value traces alone).
    if not U:
        return True
    A = [[sum(g * u for g, u in zip(v, q)) for q in U] for v in G]
    B = [[sum(c * u for c, u in zip(v, q)) for q in U] for v in C]
    r = len(U)
    Mg = [[sum(A[m][i] * A[m][j] for m in range(len(A))) for j in range(r)] for i in range(r)]
    Mc = [[sum(B[m][i] * B[m][j] for m in range(len(B))) for j in range(r)] for i in range(r)]
    top = max((abs(Mg[i][j]) for i in range(r) for j in range(r)), default=0.0)
    n = len(G[0]) if G else 1
    lim = max(20 * TOL * top, n * (TOL * max(scale, 1e-30)) ** 2)
    for i in range(r):
        for j in range(r):
            if abs(Mc[i][j] - Mg[i][j]) > lim:
                return False
    return True


_PHASE_COMPS = frozenset({
    "PXX", "PYY", "PZZ", "PXY", "PYZ", "PZX",
    "POPEN", "PSLIP1", "PSLIP2", "PPRESS", "PSHEAR1", "PSHEAR2",
})


def _is_phase_comp(comp_name: str | None) -> bool:
    if not comp_name:
        return False
    u = comp_name.upper()
    return u.startswith("PHA") or u in _PHASE_COMPS


def _polar_n_mag(comps: list[str]) -> int | None:
    """For paired polar FRD blocks (PDISP, PSTRESS, PCONTAC, PFORC, PNDTEMP) whose first half
    are magnitudes and second half are phase angles, return the number of magnitude components."""
    if len(comps) >= 2 and len(comps) % 2 == 0:
        half = len(comps) // 2
        if all(not _is_phase_comp(c) for c in comps[:half]) and all(_is_phase_comp(c) for c in comps[half:]):
            return half
    return None


def _phase_close(gold_deg: float, cand_deg: float, shift: float = 0.0) -> bool:
    """Compare phase angles in degrees modulo 360 (with optional uniform shift, e.g. 180 deg)."""
    if gold_deg != gold_deg:
        return cand_deg != cand_deg
    if not math.isfinite(gold_deg) or not math.isfinite(cand_deg):
        return gold_deg == cand_deg
    diff = abs((gold_deg + shift - cand_deg + 180.0) % 360.0 - 180.0)
    return diff <= TOL * 360.0 + FLOOR * 360.0


def _frd_unit_group(comp_name: str | None) -> str:
    """Group FRD component names by physical unit family so mixed-unit datasets (such as
    magnitude + phase angle in complex DISP/STRESS, or clearance + pressure in CONTACT, or
    velocity + pressure + temperature in CFD) never let one unit's scale wash out another."""
    if not comp_name:
        return "default"
    if _is_phase_comp(comp_name):
        return "phase"
    u = comp_name.upper()
    if u in ("COPEN", "CSLIP1", "CSLIP2", "MOPEN", "MSLIP1", "MSLIP2") or u.startswith("CDIS"):
        return "cdisp"
    if u in ("CPRESS", "CSHEAR1", "CSHEAR2", "MPRESS", "MSHEAR1", "MSHEAR2") or u.startswith("CSTR"):
        return "cstress"
    if u.startswith("CELS"):
        return "cenergy"
    if u in ("PS", "PT", "PRESS"):
        return "press"
    if u in ("T", "TEMP", "TS", "TT", "TSTATIC", "TTOTAL"):
        return "temp"
    if u in ("MACH",):
        return "mach"
    return "default"


# Linear real/imaginary modal fields (actual ccx/src/frd.c -4 block names) that all flip sign
# together when a non-degenerate eigenvector flips sign; even/quadratic/non-negative/magnitude-phase
# blocks (ENER, CELS, ERROR, ERRORI, HERROR, HERRORI, PE, PDISP, PSTRESS, PCONTAC, PFORC,
# MDISP) are intentionally excluded.
_MODAL_LINEAR_FIELDS = frozenset({
    "DISP", "STRESS", "TOSTRAIN", "MESTRAIN", "ELSTRAIN", "FORC", "ZZSTR", "VELO", "ACCE",
    "STRNEG", "STRMID", "STRPOS", "CONTACT",
    "MSTRESS", "MSTRAIN", "THSTRAIN", "NDTEMP", "FLUX", "RFL",
    "EMFE", "EMFEI", "EMFB", "EMFBI", "ELPOT", "CURR",
    "DISPI", "STRESSI", "TOSTRAII", "MESTRAII", "FORCI", "CONTACTI", "ZZSTRI",
})
_MODAL_IMAG_FIELDS = frozenset({
    "DISPI", "STRESSI", "TOSTRAII", "MESTRAII", "FORCI", "CONTACTI", "ZZSTRI", "EMFEI", "EMFBI",
})
_MODAL_COMPLEX_PAIRS = {
    "DISPI": "DISP",
    "STRESSI": "STRESS",
    "TOSTRAII": "TOSTRAIN",
    "MESTRAII": "MESTRAIN",
    "FORCI": "FORC",
    "CONTACTI": "CONTACT",
    "ZZSTRI": "ZZSTR",
    "EMFEI": "EMFE",
    "EMFBI": "EMFB",
}
# Pure quadratic non-negative modal energy fields whose elementwise sum across an orthonormal
# degenerate mode group is invariant under orthogonal eigenvector rotations.
_MODAL_QUAD_SUM_FIELDS = frozenset({"ENER", "CELS"})


def _fit_complex_phase(pairs: list[tuple[dict, dict]]) -> complex:
    """Compute the optimal uniform unit-modulus complex phase u minimizing
    sum ||u * cand - gold||^2 across all (real_blk, imag_blk) pairs of a complex eigenmode,
    normalized per field so fields with different units neither overflow nor drown each other out.
    Falls back to 1+0j when the inner product norm is 0."""
    acc = 0.0j
    for rb, ib in pairs:
        gr, gi = rb["g"], ib["g"]
        cr, ci = rb["c"], ib["c"]
        sg = max(
            (math.hypot(xr, xi) for xr, xi in zip(gr, gi)
             if math.isfinite(xr) and math.isfinite(xi)),
            default=0.0,
        )
        sc = max(
            (math.hypot(yr, yi) for yr, yi in zip(cr, ci)
             if math.isfinite(yr) and math.isfinite(yi)),
            default=0.0,
        )
        if sg <= ZERO or sc <= ZERO:
            continue
        dp = 0.0j
        gn2 = 0.0
        for xr, xi, yr, yi in zip(gr, gi, cr, ci):
            if not (math.isfinite(xr) and math.isfinite(xi)
                    and math.isfinite(yr) and math.isfinite(yi)):
                continue
            gz = complex(xr / sg, xi / sg)
            cz = complex(yr / sc, yi / sc)
            dp += cz.conjugate() * gz
            gn2 += gz.real * gz.real + gz.imag * gz.imag
        if gn2 > 0.0 and math.isfinite(dp.real) and math.isfinite(dp.imag):
            acc += dp / gn2
    norm = abs(acc)
    if norm > 0.0 and math.isfinite(norm):
        return acc / norm
    return 1.0 + 0.0j


def _complex_pair_ok(
    rb: dict,
    ib: dict,
    u: complex,
    step_disp_scale: dict[tuple, float],
) -> bool:
    """Validate one (real_blk, imag_blk) pair of a complex modal eigenvector after applying
    the uniform unit complex phase rotation u to the candidate's complex entries."""
    gr, gi = rb["g"], ib["g"]
    cr, ci = rb["c"], ib["c"]
    if len(gr) != len(gi) or len(cr) != len(ci) or len(gr) != len(cr):
        return False
    comps = rb["comps"]
    ug_scale: dict[str, float] = {}
    for k, xr, xi in zip(rb["k"], gr, gi):
        if math.isfinite(xr) and math.isfinite(xi):
            ug = _frd_unit_group(comps[k] if k < len(comps) else None)
            m = math.hypot(xr, xi)
            if m > ug_scale.get(ug, 0.0):
                ug_scale[ug] = m
    pair_scale = max(ug_scale.values(), default=0.0)
    dkey = (rb["step"], rb["hid"], rb["mode"], rb["kode"])
    disp_scale = step_disp_scale.get(dkey, 0.0)
    if disp_scale == 0.0 and rb["mode"] is not None:
        disp_scale = step_disp_scale.get((rb["step"], rb["hid"], rb["mode"], None), 0.0)
    for k, xr, xi, yr, yi in zip(rb["k"], gr, gi, cr, ci):
        ug = _frd_unit_group(comps[k] if k < len(comps) else None)
        s = max(ug_scale.get("cdisp", 0.0), disp_scale) if ug == "cdisp" else ug_scale.get(ug, pair_scale)
        if (xr != xr) or (xi != xi):
            if (xr != xr) != (yr != yr) or (xi != xi) != (yi != yi):
                return False
            if xr == xr and not _close(xr, yr, s):
                return False
            if xi == xi and not _close(xi, yi, s):
                return False
            continue
        if not (math.isfinite(xr) and math.isfinite(xi)) or not (math.isfinite(yr) and math.isfinite(yi)):
            if not (yr == xr and yi == xi):
                return False
            continue
        rot_r = u.real * yr - u.imag * yi
        rot_i = u.real * yi + u.imag * yr
        if not (_close(xr, rot_r, s) and _close(xi, rot_i, s)):
            return False
    return True


def _modal_polar_ok(
    blk: dict,
    n_mag: int,
    scale: float,
    step_disp_scale: dict[tuple, float],
    forced_shift_deg: float | None = None,
) -> bool:
    """Validate a non-degenerate modal polar block (PDISP, PSTRESS, PCONTAC, PFORC, PNDTEMP):
    magnitudes match within their unit-group scale, and non-zero-magnitude phases match modulo 360
    up to a uniform 0 deg or 180 deg shift across the block (under v -> -v), or forced_shift_deg
    when locked to the mode's uniform complex eigenvector phase rotation."""
    comps = blk["comps"]
    gmax: dict[str, float] = {}
    for k, v in zip(blk["k"], blk["g"]):
        if v == v:
            ug = _frd_unit_group(comps[k] if k < len(comps) else None)
            gmax[ug] = max(gmax.get(ug, 0.0), abs(v))
    dkey = (blk["step"], blk["hid"], blk["mode"], blk["kode"])
    disp_scale = step_disp_scale.get(dkey, 0.0)
    if disp_scale == 0.0 and blk["mode"] is not None:
        disp_scale = step_disp_scale.get((blk["step"], blk["hid"], blk["mode"], None), 0.0)
    shift0_ok = True
    shift180_ok = True
    for idx, (k, x, y) in enumerate(zip(blk["k"], blk["g"], blk["c"])):
        if k < n_mag:
            ug = _frd_unit_group(comps[k] if k < len(comps) else None)
            mag_group_scale = max(gmax.get("cdisp", 0.0), disp_scale) if ug == "cdisp" else gmax.get(ug, scale)
            if not _close(x, y, mag_group_scale):
                return False
        else:
            if idx < n_mag or blk["k"][idx - n_mag] != k - n_mag:
                return False
            mag_k = k - n_mag
            mag_ug = _frd_unit_group(comps[mag_k] if mag_k < len(comps) else None)
            mag_group_scale = max(gmax.get("cdisp", 0.0), disp_scale) if mag_ug == "cdisp" else gmax.get(mag_ug, scale)
            g_mag = blk["g"][idx - n_mag]
            c_mag = blk["c"][idx - n_mag]
            mag_thresh = max(ZERO, FLOOR * mag_group_scale) if mag_group_scale == mag_group_scale else ZERO
            if (x == x and math.isfinite(g_mag) and math.isfinite(c_mag)
                    and abs(g_mag) <= mag_thresh and abs(c_mag) <= mag_thresh):
                if not math.isfinite(y):
                    return False
                continue
            if forced_shift_deg is not None:
                if not _phase_close(x, y, forced_shift_deg):
                    return False
                continue
            if not _phase_close(x, y, 0.0):
                shift0_ok = False
            if not _phase_close(x, y, 180.0):
                shift180_ok = False
            if not (shift0_ok or shift180_ok):
                return False
    return True if forced_shift_deg is not None else (shift0_ok or shift180_ok)


def _modal_mdisp_ok(blk: dict) -> bool:
    """Validate a non-degenerate modal MDISP block (DX, DY, DZ, ANG): allow either exact match
    or (DX, DY, DZ) negated together with ANG shifted by 180 deg mod 360 (ignoring ANG when
    |(DX, DY, DZ)| <= max(ZERO, FLOOR * disp_scale))."""
    g, c, ks = blk["g"], blk["c"], blk["k"]
    if len(g) % 4 != 0:
        return False
    disp_scale = max((abs(v) for k, v in zip(ks, g) if k < 3 and v == v), default=0.0)
    norm_thresh = max(ZERO, FLOOR * disp_scale)
    same_ok = True
    flip_ok = True
    for base in range(0, len(g), 4):
        if ks[base:base + 4] != [0, 1, 2, 3]:
            return False
        gx, gy, gz, ga = g[base:base + 4]
        cx, cy, cz, ca = c[base:base + 4]
        vec_same = _close(gx, cx, disp_scale) and _close(gy, cy, disp_scale) and _close(gz, cz, disp_scale)
        vec_flip = _close(gx, -cx, disp_scale) and _close(gy, -cy, disp_scale) and _close(gz, -cz, disp_scale)
        if not (vec_same or vec_flip):
            return False
        g_fin = math.isfinite(gx) and math.isfinite(gy) and math.isfinite(gz)
        c_fin = math.isfinite(cx) and math.isfinite(cy) and math.isfinite(cz)
        if ga == ga and g_fin and c_fin and math.hypot(gx, gy, gz) <= norm_thresh and math.hypot(cx, cy, cz) <= norm_thresh:
            if not math.isfinite(ca):
                return False
            ang_same = True
            ang_flip = True
        else:
            ang_same = _phase_close(ga, ca, 0.0)
            ang_flip = _phase_close(ga, ca, 180.0)
        if not (vec_same and ang_same):
            same_ok = False
        if not (vec_flip and ang_flip):
            flip_ok = False
        if not (same_ok or flip_ok):
            return False
    return same_ok or flip_ok


def _even_degenerate_ok(name: str, grp: list[dict], scale: float) -> bool:
    """Validate an even/non-linear/complex-magnitude modal field across a degenerate group
    (len(grp) > 1) without allowing -1 sign reversal."""
    if any(not math.isfinite(y) for blk in grp for y in blk["c"]):
        return False
    # Fast path: exact per-mode match in order.
    if all(_close(x, y, scale) for blk in grp for x, y in zip(blk["g"], blk["c"])):
        return True
    # Unsigned bijection (mode permutation only, never sign-flipped).
    k = len(grp)
    adj = [
        [j for j in range(k)
         if len(grp[i]["g"]) == len(grp[j]["c"])
         and all(_close(x, y, scale) for x, y in zip(grp[i]["g"], grp[j]["c"]))]
        for i in range(k)
    ]
    match_c = [-1] * k

    def _augment(u: int, seen: list[bool]) -> bool:
        for v in adj[u]:
            if seen[v]:
                continue
            seen[v] = True
            if match_c[v] == -1 or _augment(match_c[v], seen):
                match_c[v] = u
                return True
        return False

    if all(_augment(i, [False] * k) for i in range(k)):
        return True
    # Quadratic energy fields (ENER, CELS): under an orthogonal rotation of a degenerate
    # eigenspace, the elementwise group sum is invariant. Quadratic elements legitimately
    # extrapolate small negative corner values (< -tol), so enforce non-negativity only when
    # gold itself is non-negative, while always bounding candidate magnitudes.
    if name in _MODAL_QUAD_SUM_FIELDS:
        n = len(grp[0]["g"])
        if not all(len(b["g"]) == n and len(b["c"]) == n for b in grp):
            return False
        tol = TOL * max(scale, 1e-30)
        grp_scale = scale * k
        if not all(math.isfinite(y) and abs(y) <= grp_scale * (1.0 + TOL) + ZERO for b in grp for y in b["c"]):
            return False
        if all(x >= -tol for b in grp for x in b["g"]):
            if not all(y >= -tol for b in grp for y in b["c"]):
                return False
        for idx in range(n):
            g_sum = sum(b["g"][idx] for b in grp)
            c_sum = sum(b["c"][idx] for b in grp)
            if not _close(g_sum, c_sum, max(abs(g_sum), scale), grp_scale):
                return False
        return True
    return False


def _frd_header_num_format_ok(gold_tok: str, cand_tok: str) -> bool:
    """Enforce numeric notation and precision on nonvolatile FRD header float fields (e.g. 100CL
    step time/frequency). Accepts exact matches, signed-zero normalization, Fortran/C scientific
    normalization, and fixed<->scientific transitions right at CalculiX's frdheader.c thresholds
    (0, ~1e-3, ~1e9) when candidate keeps >=5 fractional digits; rejects bare integers ('1') or
    truncated decimals ('1.00') where gold prints full precision ('1.000000000')."""
    if _num_format_ok(gold_tok, cand_tok, strict_frd=True):
        return True
    gp, cp = _num_parts(gold_tok), _num_parts(cand_tok)
    if gp is None or cp is None:
        return True
    _g_int, _g_frac, _g_dot, g_exp = gp
    _c_int, c_frac, c_dot, c_exp = cp
    if not c_dot:
        return False
    g_val = abs(_to_float(gold_tok))
    c_val = abs(_to_float(cand_tok))
    if g_exp != c_exp and len(c_frac) >= 5:
        if (g_val <= ZERO and c_val <= ZERO) or (9e-4 <= g_val <= 1.1e-3) or (9e8 <= g_val <= 1.1e9):
            return True
    return False


def _compare_frd_fixed_header(i: int, a: str, b: str) -> str | None:
    """Validate fixed-column FRD 2C, 3C and 100C header records independently at CalculiX's
    defined column offsets so oversized float spellings cannot displace fixed count/format slots."""
    if a == b:
        return None
    if b[:6] != a[:6]:
        return _clip(f"line {i + 1}: record key '{b[:6]}' != gold '{a[:6]}'")
    if a.startswith(("    2C", "    3C")):
        if len(a) < 74:
            return _clip(f"line {i + 1}: '{_clip(b.strip(), 200)}' != gold '{_clip(a.strip(), 200)}'")
        if len(b) < 74:
            return _clip(f"line {i + 1}: truncated {a[:6].strip()} header (len {len(b)} < 74)")
        if b[6:24] != a[6:24]:
            return _clip(f"line {i + 1}: {a[:6].strip()} header label '{b[6:24]}' != gold '{a[6:24]}'")
        ga_cnt, gb_cnt = a[24:36].strip(_FRD_WS), b[24:36].strip(_FRD_WS)
        if gb_cnt != ga_cnt or _safe_int(gb_cnt) != _safe_int(ga_cnt):
            return _clip(f"line {i + 1}: {a[:6].strip()} count '{gb_cnt}' != gold '{ga_cnt}'")
        if b[36:73] != a[36:73]:
            return _clip(f"line {i + 1}: {a[:6].strip()} reserved columns differ")
        if b[73:75].rstrip(_FRD_WS) != a[73:75].rstrip(_FRD_WS):
            return _clip(f"line {i + 1}: {a[:6].strip()} format '{b[73:75]}' != gold '{a[73:75]}'")
        if b[75:].rstrip(_FRD_WS) != a[75:].rstrip(_FRD_WS):
            return _clip(f"line {i + 1}: {a[:6].strip()} trailing text '{b[75:].rstrip()}' != gold '{a[75:].rstrip()}'")
        return None
    if a.startswith("  100C"):
        if len(a) < 74:
            return _clip(f"line {i + 1}: '{_clip(b.strip(), 200)}' != gold '{_clip(a.strip(), 200)}'")
        if len(b) < 74:
            return _clip(f"line {i + 1}: truncated 100C header (len {len(b)} < 74)")
        if b[6:12] != a[6:12]:
            return _clip(f"line {i + 1}: 100C set/code '{b[6:12]}' != gold '{a[6:12]}'")
        # Fixed 12-character value slot [12:24]: must not bleed across column 24 into count [24:36]
        ga_val, gb_val = a[12:24].strip(_FRD_WS), b[12:24].strip(_FRD_WS)
        if len(b) > 24 and b[23:24].strip(_FRD_WS) and b[24:25].strip(_FRD_WS):
            return _clip(f"line {i + 1}: 100C value overflows fixed column slot [12:24]")
        if _is_real(ga_val):
            if not FRDNUM.match(gb_val):
                return _clip(f"line {i + 1}: 100C value '{gb_val}' is not a valid FRD number (gold '{ga_val}')")
            if not _frd_header_num_format_ok(ga_val, gb_val):
                return _clip(f"line {i + 1}: precision/format of '{gb_val}' does not match gold '{ga_val}'")
            vx, vy = _to_float(ga_val), _to_float(gb_val)
            if not _close(vx, vy, abs(vx)):
                return _clip(f"line {i + 1}: {gb_val} vs gold {ga_val}")
        elif gb_val != ga_val:
            return _clip(f"line {i + 1}: 100C value '{gb_val}' != gold '{ga_val}'")
        # Fixed structural fields at exact FRD column offsets
        ga_cnt, gb_cnt = a[24:36].strip(_FRD_WS), b[24:36].strip(_FRD_WS)
        if gb_cnt != ga_cnt or _safe_int(gb_cnt) != _safe_int(ga_cnt):
            return _clip(f"line {i + 1}: 100C count '{gb_cnt}' != gold '{ga_cnt}'")
        if b[36:56].strip(_FRD_WS) != a[36:56].strip(_FRD_WS):
            return _clip(f"line {i + 1}: 100C text '{b[36:56].strip()}' != gold '{a[36:56].strip()}'")
        if b[56:58].strip(_FRD_WS) != a[56:58].strip(_FRD_WS):
            return _clip(f"line {i + 1}: 100C ictype '{b[56:58].strip()}' != gold '{a[56:58].strip()}'")
        if b[58:63].strip(_FRD_WS) != a[58:63].strip(_FRD_WS):
            return _clip(f"line {i + 1}: 100C step '{b[58:63].strip()}' != gold '{a[58:63].strip()}'")
        if b[63:73].strip(_FRD_WS) != a[63:73].strip(_FRD_WS):
            return _clip(f"line {i + 1}: 100C analys '{b[63:73].strip()}' != gold '{a[63:73].strip()}'")
        if b[73:75].strip(_FRD_WS) != a[73:75].strip(_FRD_WS):
            return _clip(f"line {i + 1}: 100C format '{b[73:75].strip()}' != gold '{a[73:75].strip()}'")
        if b[75:].rstrip(_FRD_WS) != a[75:].rstrip(_FRD_WS):
            return _clip(f"line {i + 1}: 100C trailing text '{b[75:].rstrip()}' != gold '{a[75:].rstrip()}'")
        return None
    return None


def _token_half_ulp(tok: str) -> float:
    """Printed rounding half-ULP for a decimal/scientific coordinate token (0.0 for exact integers)."""
    s = tok.strip().lstrip("+-").replace("D", "E").replace("d", "e")
    if "." not in s and "e" not in s:
        return 0.0
    if "e" in s:
        mant, exp_s = s.split("e", 1)
        try:
            exp = int(exp_s)
        except ValueError:
            return 0.0
    else:
        mant, exp = s, 0
    frac = len(mant.split(".", 1)[1]) if "." in mant else 0
    return 0.5 * (10.0 ** (exp - frac))


def _compare_coords_extent(
    g_vals: list[float],
    c_vals: list[float],
    ks: list[int],
    *,
    prec_rel: float,
    label: str,
    g_toks: list[str] | None = None,
) -> str | None:
    """Compare 3D mesh node coordinates using bounding-box extent rather than absolute coordinate
    magnitude so a translated mesh (e.g. x in [100000, 100001]) cannot collapse to a single point."""
    axis_min: dict[int, float] = {}
    axis_max: dict[int, float] = {}
    axis_abs: dict[int, float] = {}
    for k, v in zip(ks, g_vals):
        if v == v:
            if k not in axis_min or v < axis_min[k]:
                axis_min[k] = v
            if k not in axis_max or v > axis_max[k]:
                axis_max[k] = v
            av = abs(v)
            if av > axis_abs.get(k, 0.0):
                axis_abs[k] = av
    spans = {k: axis_max[k] - axis_min[k] for k in axis_min}
    bbox_span = max(spans.values(), default=0.0)
    max_abs = max(axis_abs.values(), default=0.0)
    if bbox_span <= ZERO:
        # Degenerate single-point / coincident-node reference mesh: fall back to standard _close
        for idx, (k, x, y) in enumerate(zip(ks, g_vals, c_vals)):
            if not _close(x, y, axis_abs.get(k, max_abs), max_abs):
                return f"{label}[{idx}]: {y:.6g} vs gold {x:.6g} (axis max {axis_abs.get(k, 0.0):.4g})"
        return None
    for idx, (k, x, y) in enumerate(zip(ks, g_vals, c_vals)):
        if x != x:
            if y == y:
                return f"{label}[{idx}]: {y:.6g} vs gold NaN"
            continue
        if not math.isfinite(y):
            if x != y:
                return f"{label}[{idx}]: non-finite {y} vs gold {x:.6g}"
            continue
        span_k = spans.get(k, 0.0)
        # Bound printed-precision rounding epsilon strictly below 10% of mesh extent so no mesh can collapse.
        if g_toks is not None and idx < len(g_toks):
            prec_allow = min(5.0 * _token_half_ulp(g_toks[idx]), 0.05 * bbox_span)
        else:
            prec_allow = min(prec_rel * abs(x), 0.10 * bbox_span)
        allow = TOL * span_k + FLOOR * bbox_span + prec_allow
        if abs(x - y) > allow and x != y:
            return (
                f"{label}[{idx}]: {y:.6g} vs gold {x:.6g} "
                f"(axis span {span_k:.4g}, bbox extent {bbox_span:.4g}, allow {allow:.4g})"
            )
    return None


_SOLID_TETS = {
    "tet": ((0, 1, 2, 3),),
    "pyramid": ((0, 1, 2, 4), (0, 2, 3, 4)),
    "wedge": ((0, 1, 2, 3), (1, 2, 3, 4), (2, 5, 3, 4)),
    "hex": ((0, 1, 2, 5), (0, 2, 3, 7), (0, 5, 7, 4), (2, 7, 5, 6), (0, 2, 7, 5)),
}
_SOLID_CORNERS = {"tet": 4, "pyramid": 5, "wedge": 6, "hex": 8}
_FRD_ELEM_SHAPE = {
    1: ("hex", 8),
    2: ("wedge", 6),
    3: ("tet", 4),
    4: ("hex", 8),
    5: ("wedge", 6),
    6: ("tet", 4),
    7: ("tri", 3),
    8: ("tri", 3),
    9: ("quad", 4),
    10: ("quad", 4),
    11: ("line", 2),
    12: ("line", 2),
}
_VTK_CELL_SHAPE = {
    3: ("line", 2),
    21: ("line", 2),
    5: ("tri", 3),
    22: ("tri", 3),
    9: ("quad", 4),
    23: ("quad", 4),
    28: ("quad", 4),
    10: ("tet", 4),
    24: ("tet", 4),
    12: ("hex", 8),
    25: ("hex", 8),
    29: ("hex", 8),
    13: ("wedge", 6),
    26: ("wedge", 6),
    14: ("pyramid", 5),
    27: ("pyramid", 5),
}
_PLANAR_EDGES = {
    "line": ((0, 1),),
    "tri": ((0, 1), (1, 2), (2, 0)),
    "quad": ((0, 1), (1, 2), (2, 3), (3, 0), (0, 2), (1, 3)),
}


def _tet_vol6_and_noise(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
    d: tuple[float, float, float],
    ex: float,
    ey: float,
    ez: float,
) -> tuple[float, float]:
    """Return (6 * signed volume, first-order per-axis cofactor noise bound) for tet (a, b, c, d)
    given per-axis coordinate uncertainties (ex, ey, ez)."""
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    wx, wy, wz = d[0] - a[0], d[1] - a[1], d[2] - a[2]
    # Cross products: vw = v x w, wu = w x u, uv = u x v
    vwx, vwy, vwz = vy * wz - vz * wy, vz * wx - vx * wz, vx * wy - vy * wx
    wux, wuy, wuz = wy * uz - wz * uy, wz * ux - wx * uz, wx * uy - wy * ux
    uvx, uvy, uvz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    vol6 = vwx * ux + vwy * uy + vwz * uz
    noise = 2.0 * (
        (abs(vwx) + abs(wux) + abs(uvx)) * ex
        + (abs(vwy) + abs(wuy) + abs(uvy)) * ey
        + (abs(vwz) + abs(wuz) + abs(uvz)) * ez
    )
    return vol6, noise


def _solid_vol6_and_noise(
    shape: str,
    pts: list[tuple[float, float, float]],
    ex: float,
    ey: float,
    ez: float,
) -> tuple[float, float]:
    vol6 = 0.0
    noise = 0.0
    for i0, i1, i2, i3 in _SOLID_TETS[shape]:
        tv, tn = _tet_vol6_and_noise(pts[i0], pts[i1], pts[i2], pts[i3], ex, ey, ez)
        vol6 += tv
        noise += tn
    return vol6, noise


def _repr_half_ulp(val: float, repr_mode: str) -> float:
    """True half-ULP rounding uncertainty of the stored coordinate representation."""
    av = abs(val)
    if av == 0.0:
        return 0.0
    if repr_mode == "frd5":
        # Fixed 5-fractional-digit scientific format (%12.5E): 0.5 * 10^(floor(log10(|v|)) - 5)
        return 0.5 * (10.0 ** (math.floor(math.log10(av)) - 5))
    if repr_mode == "float64":
        return 1e-15 * av
    return 1e-7 * av


_ABQ_ELEM_SHAPE_PREFIX = (
    ("C3D20", "hex"), ("C3D8", "hex"), ("F3D8", "hex"), ("DC3D8", "hex"), ("DC3D20", "hex"),
    ("C3D15", "wedge"), ("C3D6", "wedge"), ("F3D6", "wedge"), ("DC3D6", "wedge"), ("DC3D15", "wedge"),
    ("C3D13", "pyramid"), ("C3D5", "pyramid"),
    ("C3D10", "tet"), ("C3D4", "tet"), ("F3D4", "tet"), ("DC3D4", "tet"), ("DC3D10", "tet"),
    ("S8", "quad"), ("S4", "quad"), ("CPS8", "quad"), ("CPS4", "quad"), ("CPE8", "quad"), ("CPE4", "quad"),
    ("CAX8", "quad"), ("CAX4", "quad"), ("M3D8", "quad"), ("M3D4", "quad"), ("DS4", "quad"), ("DS8", "quad"),
    ("S6", "tri"), ("S3", "tri"), ("STRI3", "tri"), ("STRI6", "tri"), ("CPS6", "tri"), ("CPS3", "tri"),
    ("CPE6", "tri"), ("CPE3", "tri"), ("CAX6", "tri"), ("CAX3", "tri"), ("M3D6", "tri"), ("M3D3", "tri"),
    ("DS3", "tri"), ("DS6", "tri"),
    ("B32", "line"), ("B31", "line"), ("T3D3", "line"), ("T3D2", "line"),
)


def _abq_elem_shape(etype: str) -> str:
    u = etype.strip().upper()
    for pfx, shp in _ABQ_ELEM_SHAPE_PREFIX:
        if u.startswith(pfx):
            return shp
    return "poly"


def _parse_abq_mesh(lines: list[str]):
    """Parse Abaqus *NODE coordinates and *ELEMENT connectivity from text lines."""
    nodes: dict[int, tuple[float, float, float]] = {}
    node_order: list[int] = []
    elems: list[tuple[int, str, list[int]]] = []
    sec = ""
    cur_shape = "poly"
    buf = ""

    def _flush_elem(rec: str):
        parts = [p.strip() for p in rec.split(",") if p.strip()]
        if len(parts) < 3:
            return
        eid = _safe_int(parts[0])
        if eid is None:
            return
        nids = []
        for p in parts[1:]:
            iv = _safe_int(p)
            if iv is None:
                return
            nids.append(iv)
        elems.append((eid, cur_shape, nids))

    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("**"):
            continue
        if s.startswith("*"):
            if buf and sec == "ELEMENT":
                _flush_elem(buf)
                buf = ""
            u = s.upper()
            if u == "*NODE" or u.startswith("*NODE,"):
                sec = "NODE"
            elif u.startswith("*ELEMENT"):
                sec = "ELEMENT"
                m = re.search(r"\bTYPE\s*=\s*([A-Z0-9_]+)", u)
                cur_shape = _abq_elem_shape(m.group(1)) if m else "poly"
            else:
                sec = ""
            continue
        if sec == "NODE":
            parts = [p.strip() for p in s.split(",")]
            if len(parts) >= 3:
                nid = _safe_int(parts[0])
                if nid is not None and REAL.match(parts[1]) and REAL.match(parts[2]):
                    z_v = _to_float(parts[3]) if len(parts) >= 4 and REAL.match(parts[3]) else 0.0
                    nodes[nid] = (_to_float(parts[1]), _to_float(parts[2]), z_v)
                    node_order.append(nid)
        elif sec == "ELEMENT":
            buf = f"{buf} {s}" if buf else s
            if not s.endswith(","):
                _flush_elem(buf)
                buf = ""
    if buf and sec == "ELEMENT":
        _flush_elem(buf)
    return nodes, node_order, elems


def _check_abq_mesh_geometry(g_lines: list[str], c_lines: list[str]) -> str | None:
    gn, g_order, g_elems = _parse_abq_mesh(g_lines)
    cn, _c_order, _c_elems = _parse_abq_mesh(c_lines)
    if not gn or len(gn) != len(cn):
        return None
    g_flat, c_flat, ks = [], [], []
    for nid in g_order:
        if nid not in cn:
            return f"Abaqus mesh missing node {nid}"
        gx, gy, gz = gn[nid]
        cx, cy, cz = cn[nid]
        g_flat.extend((gx, gy, gz))
        c_flat.extend((cx, cy, cz))
        ks.extend((0, 1, 2))
    cerr = _compare_coords_extent(g_flat, c_flat, ks, prec_rel=1e-6, label="Abaqus *NODE")
    if cerr:
        return cerr
    if g_elems:
        eerr = _check_elements_geometry(gn, cn, g_elems, repr_mode="float32", label="Abaqus mesh")
        if eerr:
            return eerr
    return None


def _parse_legacy_vtk_mesh(lines: list[str]):
    """Parse ASCII legacy VTK POINTS, CELLS/POLYGONS/LINES and optional CELL_TYPES."""
    nodes: dict[int, tuple[float, float, float]] = {}
    raw_cells: list[tuple[str, list[int]]] = []
    cell_types: list[int] = []
    i, n = 0, len(lines)
    dtype = "float64"
    while i < n:
        toks = lines[i].strip().split()
        if not toks:
            i += 1
            continue
        kw = toks[0].upper()
        if kw == "POINTS" and len(toks) >= 3:
            npts = _safe_int(toks[1])
            if npts is None or npts < 0:
                return None, None, dtype
            dtype = "float64" if "DOUBLE" in toks[2].upper() or "64" in toks[2] else "float32"
            vals: list[float] = []
            i += 1
            while i < n and len(vals) < 3 * npts:
                for t in lines[i].strip().split():
                    if not REAL.match(t):
                        break
                    vals.append(_to_float(t))
                i += 1
            if len(vals) < 3 * npts:
                return None, None, dtype
            for idx in range(npts):
                nodes[idx] = (vals[3 * idx], vals[3 * idx + 1], vals[3 * idx + 2])
            continue
        if kw in ("CELLS", "POLYGONS", "LINES") and len(toks) >= 3:
            ncells = _safe_int(toks[1])
            nints = _safe_int(toks[2])
            if ncells is None or nints is None or ncells < 0 or nints < 0:
                i += 1
                continue
            ints: list[int] = []
            i += 1
            while i < n and len(ints) < nints:
                for t in lines[i].strip().split():
                    iv = _safe_int(t)
                    if iv is None:
                        break
                    ints.append(iv)
                i += 1
            pos = 0
            for _ in range(ncells):
                if pos >= len(ints):
                    break
                k = ints[pos]
                pos += 1
                if k < 0 or pos + k > len(ints):
                    break
                raw_cells.append((kw, ints[pos:pos + k]))
                pos += k
            continue
        if kw == "CELL_TYPES" and len(toks) >= 2:
            ncells = _safe_int(toks[1])
            if ncells is None or ncells < 0:
                i += 1
                continue
            i += 1
            while i < n and len(cell_types) < ncells:
                for t in lines[i].strip().split():
                    iv = _safe_int(t)
                    if iv is None:
                        break
                    cell_types.append(iv)
                i += 1
            continue
        i += 1
    elems: list[tuple[int, str, list[int]]] = []
    for cid, (sec_kw, nids) in enumerate(raw_cells):
        if cid < len(cell_types) and cell_types[cid] in _VTK_CELL_SHAPE:
            shp = _VTK_CELL_SHAPE[cell_types[cid]][0]
        elif sec_kw == "LINES" or len(nids) == 2:
            shp = "line"
        elif len(nids) == 3:
            shp = "tri"
        elif len(nids) == 4:
            shp = "quad" if sec_kw == "POLYGONS" else "tet"
        elif len(nids) == 5:
            shp = "pyramid"
        elif len(nids) == 6:
            shp = "wedge"
        elif len(nids) == 8:
            shp = "hex"
        else:
            shp = "poly"
        elems.append((cid, shp, nids))
    return nodes, elems, dtype


def _check_legacy_vtk_geometry(g_lines: list[str], c_lines: list[str]) -> str | None:
    gn, g_elems, dtype = _parse_legacy_vtk_mesh(g_lines)
    cn, _c_elems, _ = _parse_legacy_vtk_mesh(c_lines)
    if not gn or not cn or len(gn) != len(cn):
        return None
    g_flat, c_flat, ks = [], [], []
    for idx in range(len(gn)):
        if idx not in gn or idx not in cn:
            return None
        g_flat.extend(gn[idx])
        c_flat.extend(cn[idx])
        ks.extend((0, 1, 2))
    prec_rel = 1e-12 if dtype == "float64" else 1e-6
    cerr = _compare_coords_extent(g_flat, c_flat, ks, prec_rel=prec_rel, label="VTK POINTS")
    if cerr:
        return cerr
    if g_elems:
        eerr = _check_elements_geometry(gn, cn, g_elems, repr_mode=dtype, label="VTK mesh")
        if eerr:
            return eerr
    return None


def _parse_stl_mesh(lines: list[str]):
    """Parse ASCII STL vertex coordinates and triangle facets."""
    nodes: dict[int, tuple[float, float, float]] = {}
    toks_flat: list[str] = []
    elems: list[tuple[int, str, list[int]]] = []
    cur_facet: list[int] = []
    vid = 0
    fid = 0
    for raw in lines:
        toks = raw.strip().split()
        if not toks:
            continue
        kw = toks[0].lower()
        if kw == "facet":
            cur_facet = []
        elif kw == "vertex" and len(toks) >= 4:
            if REAL.match(toks[1]) and REAL.match(toks[2]) and REAL.match(toks[3]):
                nodes[vid] = (_to_float(toks[1]), _to_float(toks[2]), _to_float(toks[3]))
                toks_flat.extend((toks[1], toks[2], toks[3]))
                cur_facet.append(vid)
                vid += 1
        elif kw in ("endloop", "endfacet") and cur_facet:
            if len(cur_facet) >= 3:
                fid += 1
                shp = "tri" if len(cur_facet) == 3 else ("quad" if len(cur_facet) == 4 else "poly")
                elems.append((fid, shp, cur_facet))
            cur_facet = []
    return nodes, toks_flat, elems


def _check_stl_geometry(g_lines: list[str], c_lines: list[str]) -> str | None:
    """Validate ASCII STL vertex coordinates by local mesh extent and printed precision,
    and reject collapsed facet edges or zero-area / inverted triangles."""
    gn, g_toks, g_elems = _parse_stl_mesh(g_lines)
    cn, _c_toks, _c_elems = _parse_stl_mesh(c_lines)
    if not gn or len(gn) != len(cn):
        return None
    g_flat, c_flat, ks = [], [], []
    for vid in range(len(gn)):
        g_flat.extend(gn[vid])
        c_flat.extend(cn[vid])
        ks.extend((0, 1, 2))
    cerr = _compare_coords_extent(g_flat, c_flat, ks, prec_rel=1e-6, label="STL vertex", g_toks=g_toks)
    if cerr:
        return cerr
    if g_elems:
        xs = [p[0] for p in gn.values()]
        ys = [p[1] for p in gn.values()]
        zs = [p[2] for p in gn.values()]
        bbox_span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
        max_ulp = max((_token_half_ulp(t) for t in g_toks), default=0.0)
        rmode = "float64" if max_ulp <= 1e-5 * max(bbox_span, 1e-12) else "float32"
        eerr = _check_elements_geometry(gn, cn, g_elems, repr_mode=rmode, label="STL facet")
        if eerr:
            return eerr
    return None


def _fbd_chain_loop(edges: list[tuple[int, int]]) -> list[int] | None:
    """Order 3 or 4 undirected line endpoints into a closed polygon loop, or None."""
    if len(edges) not in (3, 4):
        return None
    rem = list(edges)
    u0, v0 = rem.pop(0)
    chain = [u0, v0]
    while rem:
        cur = chain[-1]
        nxt_idx = None
        for idx, (a, b) in enumerate(rem):
            if a == cur:
                chain.append(b)
                nxt_idx = idx
                break
            if b == cur:
                chain.append(a)
                nxt_idx = idx
                break
        if nxt_idx is None:
            return None
        rem.pop(nxt_idx)
    if chain[-1] != chain[0]:
        return None
    verts = chain[:-1]
    return verts if len(set(verts)) == len(edges) else None


def _parse_fbd_geometry(lines: list[str]):
    """Parse FBD valu/pnt coordinates, line segments, and simple 3/4-line surf/gsur polygons."""
    valus: dict[str, float] = {}
    pnts: dict[str, int] = {}
    nodes: dict[int, tuple[float, float, float]] = {}
    toks_flat: list[str] = []
    line_map: dict[str, tuple[int, int]] = {}
    elems: list[tuple[int, str, list[int]]] = []
    pid = 0
    eid = 0

    def _resolve(tok: str) -> float | None:
        if REAL.match(tok):
            return _to_float(tok)
        return valus.get(tok)

    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        toks = s.split()
        head = toks[0].lower()
        if head == "valu" and len(toks) >= 3 and REAL.match(toks[2]):
            valus[toks[1]] = _to_float(toks[2])
        elif head == "pnt" and len(toks) >= 5:
            vx, vy, vz = _resolve(toks[2]), _resolve(toks[3]), _resolve(toks[4])
            if vx is not None and vy is not None and vz is not None:
                pid += 1
                nodes[pid] = (vx, vy, vz)
                pnts[toks[1]] = pid
                toks_flat.extend((
                    toks[2] if REAL.match(toks[2]) else f"{vx:.15g}",
                    toks[3] if REAL.match(toks[3]) else f"{vy:.15g}",
                    toks[4] if REAL.match(toks[4]) else f"{vz:.15g}",
                ))
        elif head == "line" and len(toks) >= 4:
            u, v = pnts.get(toks[2]), pnts.get(toks[3])
            if u is not None and v is not None:
                line_map[toks[1]] = (u, v)
                eid += 1
                elems.append((eid, "line", [u, v]))
        elif head in ("surf", "gsur") and len(toks) >= 5:
            start = 4 if head == "gsur" else 2
            lrefs = [line_map[t] for t in toks[start:] if t in line_map]
            verts = _fbd_chain_loop(lrefs)
            if verts is not None:
                eid += 1
                elems.append((eid, "tri" if len(verts) == 3 else "quad", verts))
    return nodes, toks_flat, elems


def _check_fbd_geometry(g_lines: list[str], c_lines: list[str]) -> str | None:
    """Validate FBD point coordinates by local mesh extent and printed precision,
    and reject collapsed line segments or surface loops."""
    gn, g_toks, g_elems = _parse_fbd_geometry(g_lines)
    cn, _c_toks, _c_elems = _parse_fbd_geometry(c_lines)
    if not gn or len(gn) != len(cn):
        return None
    g_flat, c_flat, ks = [], [], []
    for pid in range(1, len(gn) + 1):
        g_flat.extend(gn[pid])
        c_flat.extend(cn[pid])
        ks.extend((0, 1, 2))
    cerr = _compare_coords_extent(g_flat, c_flat, ks, prec_rel=1e-6, label="FBD pnt", g_toks=g_toks)
    if cerr:
        return cerr
    if g_elems:
        xs = [p[0] for p in gn.values()]
        ys = [p[1] for p in gn.values()]
        zs = [p[2] for p in gn.values()]
        bbox_span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
        max_ulp = max((_token_half_ulp(t) for t in g_toks), default=0.0)
        rmode = "float64" if max_ulp <= 1e-5 * max(bbox_span, 1e-12) else "float32"
        eerr = _check_elements_geometry(gn, cn, g_elems, repr_mode=rmode, label="FBD")
        if eerr:
            return eerr
    return None


def _tri_area2_and_noise(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
    ex: float,
    ey: float,
    ez: float,
) -> tuple[tuple[float, float, float], float]:
    """Return (2 * area vector = (b - a) x (c - a), first-order per-axis Euclidean noise bound)."""
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    ax = uy * vz - uz * vy
    ay = uz * vx - ux * vz
    az = ux * vy - uy * vx
    dax = 2.0 * ((abs(uy) + abs(vy)) * ez + (abs(uz) + abs(vz)) * ey)
    day = 2.0 * ((abs(uz) + abs(vz)) * ex + (abs(ux) + abs(vx)) * ez)
    daz = 2.0 * ((abs(ux) + abs(vx)) * ey + (abs(uy) + abs(vy)) * ex)
    return (ax, ay, az), math.sqrt(dax * dax + day * day + daz * daz)


_SOLID_CORNER_TETS = {
    "hex": (
        (0, 1, 3, 4), (1, 2, 0, 5), (2, 3, 1, 6), (3, 0, 2, 7),
        (4, 7, 5, 0), (5, 4, 6, 1), (6, 5, 7, 2), (7, 6, 4, 3),
    ),
    "wedge": (
        (0, 1, 2, 3), (1, 2, 0, 4), (2, 0, 1, 5),
        (3, 5, 4, 0), (4, 3, 5, 1), (5, 4, 3, 2),
    ),
    "pyramid": (
        (0, 1, 3, 4), (1, 2, 0, 4), (2, 3, 1, 4), (3, 0, 2, 4),
    ),
}
_QUAD_CORNER_TRIS = ((3, 0, 1), (0, 1, 2), (1, 2, 3), (2, 3, 0))
# Quadratic mid-edge node triples (start_corner, end_corner, mid_node) using standard Abaqus/FRD/VTK
# numbering (identical across CalculiX FRD, Abaqus .msh, and VTK quadratic cell types).
_QUAD_EDGE_MIDNODES = {
    ("line", 3): ((0, 1, 2),),
    ("tri", 6): ((0, 1, 3), (1, 2, 4), (2, 0, 5)),
    ("quad", 8): ((0, 1, 4), (1, 2, 5), (2, 3, 6), (3, 0, 7)),
    ("quad", 9): ((0, 1, 4), (1, 2, 5), (2, 3, 6), (3, 0, 7)),
    ("tet", 10): ((0, 1, 4), (1, 2, 5), (2, 0, 6), (0, 3, 7), (1, 3, 8), (2, 3, 9)),
    ("pyramid", 13): (
        (0, 1, 5), (1, 2, 6), (2, 3, 7), (3, 0, 8),
        (0, 4, 9), (1, 4, 10), (2, 4, 11), (3, 4, 12),
    ),
    ("wedge", 15): (
        (0, 1, 6), (1, 2, 7), (2, 0, 8),
        (3, 4, 9), (4, 5, 10), (5, 3, 11),
        (0, 3, 12), (1, 4, 13), (2, 5, 14),
    ),
    ("hex", 20): (
        (0, 1, 8), (1, 2, 9), (2, 3, 10), (3, 0, 11),
        (4, 5, 12), (5, 6, 13), (6, 7, 14), (7, 4, 15),
        (0, 4, 16), (1, 5, 17), (2, 6, 18), (3, 7, 19),
    ),
    ("hex", 27): (
        (0, 1, 8), (1, 2, 9), (2, 3, 10), (3, 0, 11),
        (4, 5, 12), (5, 6, 13), (6, 7, 14), (7, 4, 15),
        (0, 4, 16), (1, 5, 17), (2, 6, 18), (3, 7, 19),
    ),
}


_S8_SAMPLE_PTS = (
    (0.0, 0.0),
    (0.0, -1.0), (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0),
    (-0.5773502691896257, -0.5773502691896257),
    (0.5773502691896257, -0.5773502691896257),
    (0.5773502691896257, 0.5773502691896257),
    (-0.5773502691896257, 0.5773502691896257),
)
_S6_SAMPLE_PTS = (
    (1.0 / 3.0, 1.0 / 3.0),
    (0.5, 0.0), (0.5, 0.5), (0.0, 0.5),
    (1.0 / 6.0, 1.0 / 6.0), (2.0 / 3.0, 1.0 / 6.0), (1.0 / 6.0, 2.0 / 3.0),
)


def _quad2d_shape_derivs(shape: str, xi: float, eta: float):
    if shape == "quad":
        dxi = (
            0.25 * (1.0 - eta) * (2.0 * xi + eta),
            0.25 * (1.0 - eta) * (2.0 * xi - eta),
            0.25 * (1.0 + eta) * (2.0 * xi + eta),
            0.25 * (1.0 + eta) * (2.0 * xi - eta),
            -xi * (1.0 - eta),
            0.5 * (1.0 - eta * eta),
            -xi * (1.0 + eta),
            -0.5 * (1.0 - eta * eta),
        )
        deta = (
            0.25 * (1.0 - xi) * (xi + 2.0 * eta),
            0.25 * (1.0 + xi) * (-xi + 2.0 * eta),
            0.25 * (1.0 + xi) * (xi + 2.0 * eta),
            0.25 * (1.0 - xi) * (-xi + 2.0 * eta),
            -0.5 * (1.0 - xi * xi),
            -eta * (1.0 + xi),
            0.5 * (1.0 - xi * xi),
            -eta * (1.0 - xi),
        )
        return dxi, deta
    zeta = 1.0 - xi - eta
    dxi = (1.0 - 4.0 * zeta, 4.0 * xi - 1.0, 0.0, 4.0 * (zeta - xi), 4.0 * eta, -4.0 * eta)
    deta = (1.0 - 4.0 * zeta, 0.0, 4.0 * eta - 1.0, -4.0 * xi, 4.0 * xi, 4.0 * (zeta - eta))
    return dxi, deta


def _quad2d_jacobian_and_noise(shape: str, pts, xi: float, eta: float, ex: float, ey: float, ez: float):
    dxi, deta = _quad2d_shape_derivs(shape, xi, eta)
    ux = uy = uz = vx = vy = vz = 0.0
    s_dxi = s_deta = 0.0
    for a, b, p in zip(dxi, deta, pts):
        ux += a * p[0]; uy += a * p[1]; uz += a * p[2]
        vx += b * p[0]; vy += b * p[1]; vz += b * p[2]
        s_dxi += abs(a); s_deta += abs(b)
    jx = uy * vz - uz * vy
    jy = uz * vx - ux * vz
    jz = ux * vy - uy * vx
    dux, duy, duz = s_dxi * ex, s_dxi * ey, s_dxi * ez
    dvx, dvy, dvz = s_deta * ex, s_deta * ey, s_deta * ez
    djx = abs(uy) * dvz + abs(uz) * dvy + abs(vy) * duz + abs(vz) * duy
    djy = abs(uz) * dvx + abs(ux) * dvz + abs(vz) * dux + abs(vx) * duz
    djz = abs(ux) * dvy + abs(uy) * dvx + abs(vx) * duy + abs(vy) * dux
    return (jx, jy, jz), math.sqrt(djx * djx + djy * djy + djz * djz)


def _check_elements_geometry(
    g_nodes: dict[int, tuple[float, float, float]],
    c_nodes: dict[int, tuple[float, float, float]],
    elems: list[tuple[int, str, list[int]]],
    *,
    repr_mode: str,
    label: str,
) -> str | None:
    """Verify local element geometry using exact coincidence checks and per-axis true
    representation-precision error propagation:
    1. Any pair of distinct gold element corners (dg > 0) must never become coincident (dc == 0),
       and pairs above representation precision must not collapse (dc < 0.5 * dg).
    2. Non-degenerate 3D solid elements above true representation ULP must preserve signed volume
       (no zero-volume flattening or sign inversion).
    3. Non-degenerate 2D surface elements (tri, quad) above true representation ULP must preserve
       surface area and outward normal orientation (no flattening or normal reversal)."""
    for eid, shape, nids in elems:
        nc = _SOLID_CORNERS.get(shape)
        if nc is not None:
            if len(nids) < nc:
                continue
            corners = nids[:nc]
        elif shape in _PLANAR_EDGES:
            nc = 4 if shape == "quad" else (3 if shape == "tri" else 2)
            if len(nids) < nc:
                continue
            corners = nids[:nc]
        else:
            if len(nids) < 2:
                continue
            corners = nids
        try:
            gp = [g_nodes[nid] for nid in corners]
            cp = [c_nodes[nid] for nid in corners]
        except KeyError:
            continue
        if any(not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)) for x, y, z in gp + cp):
            continue
        ex = max((_repr_half_ulp(x, repr_mode) for x, _, _ in gp), default=0.0)
        ey = max((_repr_half_ulp(y, repr_mode) for _, y, _ in gp), default=0.0)
        ez = max((_repr_half_ulp(z, repr_mode) for _, _, z in gp), default=0.0)
        n_c = len(corners)
        for u in range(n_c):
            gx0, gy0, gz0 = gp[u]
            cx0, cy0, cz0 = cp[u]
            for v in range(u + 1, n_c):
                dx = gp[v][0] - gx0
                dy = gp[v][1] - gy0
                dz = gp[v][2] - gz0
                dg = math.sqrt(dx * dx + dy * dy + dz * dz)
                if dg == 0.0:
                    continue
                dc = math.sqrt(
                    (cp[v][0] - cx0) ** 2 + (cp[v][1] - cy0) ** 2 + (cp[v][2] - cz0) ** 2
                )
                if dc == 0.0:
                    return (
                        f"{label} element {eid} vertices collapsed/merged "
                        f"(cand dist 0 vs gold {dg:.6g})"
                    )
                edge_eps = 2.0 * (ex * abs(dx) + ey * abs(dy) + ez * abs(dz)) / dg
                if dg > max(ZERO, 2.0 * edge_eps) and dc < 0.5 * dg:
                    return (
                        f"{label} element {eid} vertices collapsed/merged "
                        f"(cand dist {dc:.6g} vs gold {dg:.6g})"
                    )
        if shape in _SOLID_TETS:
            vg, v_err = _solid_vol6_and_noise(shape, gp, ex, ey, ez)
            vc, _ = _solid_vol6_and_noise(shape, cp, ex, ey, ez)
            ulp_floor = max(ZERO ** 3, v_err)
            if abs(vg) > ulp_floor:
                if vc * vg <= 0.0:
                    return (
                        f"{label} element {eid} volume collapsed or inverted "
                        f"(cand {vc / 6.0:.6g} vs gold {vg / 6.0:.6g})"
                    )
                if abs(vc - vg) > max(0.5 * abs(vg), 10.0 * ulp_floor):
                    return (
                        f"{label} element {eid} volume distorted "
                        f"(cand {vc / 6.0:.6g} vs gold {vg / 6.0:.6g})"
                    )
            for i0, i1, i2, i3 in _SOLID_CORNER_TETS.get(shape, ()):
                tvg, tverr = _tet_vol6_and_noise(gp[i0], gp[i1], gp[i2], gp[i3], ex, ey, ez)
                tvc, _ = _tet_vol6_and_noise(cp[i0], cp[i1], cp[i2], cp[i3], ex, ey, ez)
                c_floor = max(ZERO ** 3, tverr)
                if abs(tvg) > c_floor and tvc * tvg <= 0.0:
                    return (
                        f"{label} element {eid} local corner Jacobian collapsed or inverted "
                        f"(cand {tvc / 6.0:.6g} vs gold {tvg / 6.0:.6g})"
                    )
        elif shape in ("tri", "quad"):
            tri_list = ((0, 1, 2),) if shape == "tri" else ((0, 1, 2), (0, 2, 3))
            ag = [0.0, 0.0, 0.0]
            ac = [0.0, 0.0, 0.0]
            a_err = 0.0
            for i0, i1, i2 in tri_list:
                tg, terr = _tri_area2_and_noise(gp[i0], gp[i1], gp[i2], ex, ey, ez)
                tc, _ = _tri_area2_and_noise(cp[i0], cp[i1], cp[i2], ex, ey, ez)
                for ax_i in range(3):
                    ag[ax_i] += tg[ax_i]
                    ac[ax_i] += tc[ax_i]
                a_err += terr
            mag_g = math.sqrt(ag[0] ** 2 + ag[1] ** 2 + ag[2] ** 2)
            area_floor = max(ZERO ** 2, a_err)
            if mag_g > area_floor:
                dot = ag[0] * ac[0] + ag[1] * ac[1] + ag[2] * ac[2]
                mag_c = math.sqrt(ac[0] ** 2 + ac[1] ** 2 + ac[2] ** 2)
                if dot <= 0.0:
                    return (
                        f"{label} element {eid} surface area collapsed or normal reversed "
                        f"(cand area {mag_c / 2.0:.6g} vs gold {mag_g / 2.0:.6g})"
                    )
                diff_mag = math.sqrt((ac[0] - ag[0]) ** 2 + (ac[1] - ag[1]) ** 2 + (ac[2] - ag[2]) ** 2)
                if diff_mag > max(0.5 * mag_g, 10.0 * area_floor):
                    return (
                        f"{label} element {eid} surface area/orientation distorted "
                        f"(cand area {mag_c / 2.0:.6g} vs gold {mag_g / 2.0:.6g})"
                    )
            if shape == "quad":
                for i0, i1, i2 in _QUAD_CORNER_TRIS:
                    cg, cerr = _tri_area2_and_noise(gp[i0], gp[i1], gp[i2], ex, ey, ez)
                    cc, _ = _tri_area2_and_noise(cp[i0], cp[i1], cp[i2], ex, ey, ez)
                    cmag_g = math.sqrt(cg[0] ** 2 + cg[1] ** 2 + cg[2] ** 2)
                    if cmag_g > max(ZERO ** 2, cerr):
                        cdot = cg[0] * cc[0] + cg[1] * cc[1] + cg[2] * cc[2]
                        if cdot <= 0.0:
                            return (
                                f"{label} element {eid} local quad corner folded or reversed"
                            )
        # 4. Quadratic mid-edge node check: reject collapsed mid-edge nodes or folded/singular
        #    quadratic edges (tangent reversal at endpoints iff chord projection t <= 0.25 or >= 0.75).
        qedges = _QUAD_EDGE_MIDNODES.get((shape, len(nids)))
        if qedges:
            # Check all distinct node pairs (including midside-to-midside and midside-to-corner).
            if all(nid in g_nodes and nid in c_nodes for nid in nids):
                gp_all = [g_nodes[nid] for nid in nids]
                cp_all = [c_nodes[nid] for nid in nids]
                if all(math.isfinite(x) for pt in gp_all + cp_all for x in pt):
                    aex = max((_repr_half_ulp(p[0], repr_mode) for p in gp_all), default=0.0)
                    aey = max((_repr_half_ulp(p[1], repr_mode) for p in gp_all), default=0.0)
                    aez = max((_repr_half_ulp(p[2], repr_mode) for p in gp_all), default=0.0)
                    na = len(nids)
                    for u in range(na):
                        for v in range(max(u + 1, n_c), na):
                            dx = gp_all[v][0] - gp_all[u][0]
                            dy = gp_all[v][1] - gp_all[u][1]
                            dz = gp_all[v][2] - gp_all[u][2]
                            dg = math.sqrt(dx * dx + dy * dy + dz * dz)
                            if dg == 0.0:
                                continue
                            dc = math.sqrt(
                                (cp_all[v][0] - cp_all[u][0]) ** 2
                                + (cp_all[v][1] - cp_all[u][1]) ** 2
                                + (cp_all[v][2] - cp_all[u][2]) ** 2
                            )
                            if dc == 0.0:
                                return (
                                    f"{label} element {eid} quadratic nodes ({nids[u]}, {nids[v]}) "
                                    f"collapsed/merged (cand dist 0 vs gold {dg:.6g})"
                                )
                            peps = 2.0 * (aex * abs(dx) + aey * abs(dy) + aez * abs(dz)) / dg
                            if dg > max(ZERO, 2.0 * peps) and dc < 0.25 * dg:
                                return (
                                    f"{label} element {eid} quadratic nodes ({nids[u]}, {nids[v]}) "
                                    f"collapsed/merged (cand dist {dc:.6g} vs gold {dg:.6g})"
                                )
                    # 2D quadratic isoparametric Jacobian orientation at center, edges, and Gauss points.
                    if (shape == "quad" and len(nids) in (8, 9)) or (shape == "tri" and len(nids) == 6):
                        n_iso = 8 if shape == "quad" else 6
                        spts = _S8_SAMPLE_PTS if shape == "quad" else _S6_SAMPLE_PTS
                        for xi, eta in spts:
                            jg, jerr = _quad2d_jacobian_and_noise(shape, gp_all[:n_iso], xi, eta, aex, aey, aez)
                            jc, _ = _quad2d_jacobian_and_noise(shape, cp_all[:n_iso], xi, eta, aex, aey, aez)
                            jmag_g = math.sqrt(jg[0] ** 2 + jg[1] ** 2 + jg[2] ** 2)
                            if jmag_g > max(ZERO ** 2, jerr):
                                jdot = jg[0] * jc[0] + jg[1] * jc[1] + jg[2] * jc[2]
                                if jdot <= 0.0:
                                    return (
                                        f"{label} element {eid} quadratic isoparametric Jacobian "
                                        f"collapsed or inverted at ({xi:.3g}, {eta:.3g})"
                                    )
            for i0, i1, im in qedges:
                n0, n1, nm = nids[i0], nids[i1], nids[im]
                if n0 not in g_nodes or n1 not in g_nodes or nm not in g_nodes:
                    continue
                if n0 not in c_nodes or n1 not in c_nodes or nm not in c_nodes:
                    continue
                g0, g1, gm = g_nodes[n0], g_nodes[n1], g_nodes[nm]
                c0, c1, cm = c_nodes[n0], c_nodes[n1], c_nodes[nm]
                if any(not math.isfinite(x) for pt in (g0, g1, gm, c0, c1, cm) for x in pt):
                    continue
                dgx, dgy, dgz = g1[0] - g0[0], g1[1] - g0[1], g1[2] - g0[2]
                lg2 = dgx * dgx + dgy * dgy + dgz * dgz
                if lg2 == 0.0:
                    continue
                lg = math.sqrt(lg2)
                qex = max(_repr_half_ulp(p[0], repr_mode) for p in (g0, g1, gm))
                qey = max(_repr_half_ulp(p[1], repr_mode) for p in (g0, g1, gm))
                qez = max(_repr_half_ulp(p[2], repr_mode) for p in (g0, g1, gm))
                d_m0_g = math.sqrt((gm[0] - g0[0]) ** 2 + (gm[1] - g0[1]) ** 2 + (gm[2] - g0[2]) ** 2)
                d_m1_g = math.sqrt((gm[0] - g1[0]) ** 2 + (gm[1] - g1[1]) ** 2 + (gm[2] - g1[2]) ** 2)
                d_m0_c = math.sqrt((cm[0] - c0[0]) ** 2 + (cm[1] - c0[1]) ** 2 + (cm[2] - c0[2]) ** 2)
                d_m1_c = math.sqrt((cm[0] - c1[0]) ** 2 + (cm[1] - c1[1]) ** 2 + (cm[2] - c1[2]) ** 2)
                if (d_m0_g > 0.0 and d_m0_c == 0.0) or (d_m1_g > 0.0 and d_m1_c == 0.0):
                    return f"{label} element {eid} quadratic midside node {nm} collapsed onto endpoint"
                dcx, dcy, dcz = c1[0] - c0[0], c1[1] - c0[1], c1[2] - c0[2]
                lc2 = dcx * dcx + dcy * dcy + dcz * dcz
                if lc2 == 0.0:
                    return f"{label} element {eid} quadratic edge ({n0}, {n1}) collapsed"
                tg = ((gm[0] - g0[0]) * dgx + (gm[1] - g0[1]) * dgy + (gm[2] - g0[2]) * dgz) / lg2
                tc = ((cm[0] - c0[0]) * dcx + (cm[1] - c0[1]) * dcy + (cm[2] - c0[2]) * dcz) / lc2
                edge_eps = 2.0 * (qex * abs(dgx) + qey * abs(dgy) + qez * abs(dgz)) / lg
                t_err = (2.0 * edge_eps) / lg if lg > 0.0 else 0.0
                margin = max(1e-6, 4.0 * t_err)
                if lg > max(ZERO, 2.0 * edge_eps) and (0.25 + margin) < tg < (0.75 - margin):
                    if tc <= 0.25 or tc >= 0.75:
                        return (
                            f"{label} element {eid} quadratic edge ({n0}, {n1}, {nm}) folded or singular "
                            f"(midside ratio {tc:.4g} vs gold {tg:.4g})"
                        )
    return None


def compare_frd(gold: bytes, cand: bytes, name: str | None = None,
                gold_exact: dict[int, tuple[str, list[float]]] | None = None,
                cand_exact: dict[int, tuple[str, list[float]]] | None = None):
    g = _split_lines(masked(gold, kind="frd", name=name).decode("latin-1"))
    c = _split_lines(masked(cand, kind="frd", name=name).decode("latin-1"))
    if len(g) != len(c):
        return False, f"line count {len(c)} != {len(g)}"
    ctrl_err = _check_ctrl_delims(g, c)
    if ctrl_err:
        return False, ctrl_err
    # Walk both files: record lines must match; values are collected per block and compared after.
    blocks, cur, mode = [], None, None
    frd_elems: list[tuple[int, str, list[int]]] = []
    cur_elem: tuple[int, str, list[int]] | None = None
    ctx = {"modal": False, "mode": None, "freq": None, "step": None, "hid": None, "kode": None, "ictype": None}
    for i, (a, b) in enumerate(zip(g, c)):
        if a.startswith("    1PSTEP"):
            t = a.split()
            ctx["step"] = t[3] if len(t) >= 4 else None
        if a.startswith("    1PHID"):
            t = a.split()
            ctx["hid"] = t[-1] if len(t) >= 2 else None
        if a.startswith("    1PMODE"):
            t = a.split()
            ctx["mode"] = t[-1] if len(t) >= 2 else None
        if a.startswith("  100C"):
            t = a.split()
            val_s = a[12:24].strip() if len(a) >= 24 else ""
            if REAL.match(val_s):
                freq = _to_float(val_s)
            elif len(t) > 2 and REAL.match(t[2]):
                freq = _to_float(t[2])
            else:
                freq = None
            ictype = a[56:58].strip() if len(a) >= 58 else ""
            kode_raw = a[58:63].strip() if len(a) >= 63 else ""
            kode = kode_raw if _safe_int(kode_raw) is not None else (a[7:12].strip() or (t[1] if len(t) > 1 else None))
            is_buckle = ictype == "4" and freq is not None and math.isfinite(freq) and freq != 0.0
            # CalculiX Coriolis and flutter writers emit 1PMODE with 100CL ictype == 3 (complex
            # frequency) and no MODAL text label; recognize them as modal complex eigenmodes.
            is_complex_modal = ictype == "3" and ctx["mode"] is not None
            ctx["modal"] = ("MODAL" in a) or is_buckle or is_complex_modal
            ctx["ictype"] = ictype
            ctx["freq"] = freq
            ctx["kode"] = kode
        if a.startswith("    2C") or a.startswith(" -4"):
            bname = a.split()[1] if a.startswith(" -4") else "NODES"
            cur = {"name": bname, "modal": a.startswith(" -4") and ctx["modal"], "mode": ctx["mode"],
                   "step": ctx["step"], "hid": ctx["hid"], "kode": ctx["kode"], "freq": ctx["freq"],
                   "ictype": ctx["ictype"], "g": [], "c": [], "k": [], "ids": [], "comps": [],
                   "repr_mode": "frd5", "line": i}
            col = 0
            blocks.append(cur); mode = "real"
        elif mode == "real" and cur is not None and a.startswith(" -5"):
            exist = a[33:38].strip()
            if exist != "1":
                toks = a.split()
                cur["comps"].append(toks[1] if len(toks) > 1 else "")
        elif a.startswith("    3C"):
            mode = "exact"
            cur_elem = None
        elif a.startswith(" -3"):
            mode, cur, cur_elem = None, None, None
            ctx = {"modal": False, "mode": None, "freq": None, "step": None, "hid": None, "kode": None, "ictype": None}
        if mode == "exact":
            if a.startswith(" -1"):
                etoks = a[3:].split()
                eid = _safe_int(etoks[0]) if len(etoks) >= 2 else None
                etyp = _safe_int(etoks[1]) if len(etoks) >= 2 else None
                if eid is not None and etyp is not None and etyp in _FRD_ELEM_SHAPE:
                    cur_elem = (eid, _FRD_ELEM_SHAPE[etyp][0], [])
                    frd_elems.append(cur_elem)
                else:
                    cur_elem = None
            elif a.startswith(" -2") and cur_elem is not None:
                for tok in a[3:].split():
                    nid = _safe_int(tok)
                    if nid is not None:
                        cur_elem[2].append(nid)
        if mode == "real" and a.startswith((" -1", " -2")):
            k0 = _frd_start(a)
            if a[:k0] != b[:k0] or _frd_start(b) != k0:
                return False, f"line {i + 1}: record '{b[:k0].strip(_FRD_WS)}' != gold '{a[:k0].strip(_FRD_WS)}'"
            fa, fb = _frd_fields(a, start=k0), _frd_fields(b, start=k0)
            if _frd_slots(a, start=k0) != _frd_slots(b, start=k0):   # every value in its own fixed-width slot
                return False, f"line {i + 1}: values not in the gold's columns"
            if len(fa) != len(fb):
                return False, f"line {i + 1}: {len(fb)} values != {len(fa)}"
            for x, y in zip(fa, fb):   # each value spelled so that cgx reads all of it, with gold precision
                xs, ys = x.strip(_FRD_WS), y.strip(_FRD_WS)
                if not _FRD_FIELD_RE.match(y) and ys != xs:
                    return False, f"line {i + 1}: {y!r} is not a number cgx reads whole"
                if not _num_format_ok(xs, ys, strict_frd=True):
                    return False, f"line {i + 1}: precision/format of '{ys}' does not match gold '{xs}'"
            try:
                if gold_exact is not None and cand_exact is not None and i in gold_exact and i in cand_exact:
                    rmode, gvals = gold_exact[i]
                    _cmode, cvals = cand_exact[i]
                    cur["repr_mode"] = rmode
                    cur["g"] += gvals
                    cur["c"] += cvals
                else:
                    cur["g"] += [float(x.strip(_FRD_WS)) for x in fa]
                    cur["c"] += [float(y.strip(_FRD_WS)) for y in fb]
            except ValueError:
                return False, f"line {i + 1}: unreadable value"
            if a.startswith(" -1"):
                col = 0
                if cur["name"] == "NODES":
                    nid = _safe_int(a[3:k0])
                    if nid is not None:
                        cur["ids"].append(nid)
            cur["k"] += range(col, col + len(fa)); col += len(fa)
            continue
        if a.startswith(("    2C", "    3C", "  100C")):
            hdr_err = _compare_frd_fixed_header(i, a, b)
            if hdr_err:
                return False, hdr_err
            continue
        ta = [t for t in re.split(r"[ \t]+", a) if t]
        tb = [t for t in re.split(r"[ \t]+", b) if t]
        if len(ta) != len(tb):
            return False, _clip(f"line {i + 1}: '{_clip(b.strip(), 200)}' != gold '{_clip(a.strip(), 200)}'")
        for x, y in zip(ta, tb):
            if _is_real(x) and FRDNUM.match(y):
                vx, vy = _to_float(x), _to_float(y)
                if not _frd_header_num_format_ok(x, y):
                    return False, _clip(f"line {i + 1}: precision/format of '{y}' does not match gold '{x}'")
                if not _close(vx, vy, abs(vx)):
                    return False, _clip(f"line {i + 1}: {y} vs gold {x}")
            elif x != y:
                return False, _clip(f"line {i + 1}: '{_clip(b.strip(), 200)}' != gold '{_clip(a.strip(), 200)}'")
        bad = _layout(i, a, b, allow_shift=False)
        if bad:
            return False, bad
    # Also recognize 100CL ictype == "3" blocks that carry paired complex result datasets
    # (DISP/DISPI, STRESS/STRESSI, etc.) as modal complex steps even if both MODAL and 1PMODE are absent.
    type3_names: dict[tuple, set[str]] = {}
    for blk in blocks:
        if not blk["modal"] and blk["name"] != "NODES" and blk.get("ictype") == "3":
            t3k = (blk["step"], blk["hid"], blk["mode"], blk["kode"])
            type3_names.setdefault(t3k, set()).add(blk["name"])
    type3_complex_keys = {
        t3k for t3k, names in type3_names.items()
        if any(im in names and re_ in names for im, re_ in _MODAL_COMPLEX_PAIRS.items())
    }
    if type3_complex_keys:
        for blk in blocks:
            if not blk["modal"] and blk["name"] != "NODES" and blk.get("ictype") == "3":
                if (blk["step"], blk["hid"], blk["mode"], blk["kode"]) in type3_complex_keys:
                    blk["modal"] = True
    # Track per-(step, hid, mode, kode) DISP/DISPI max magnitude so CONTACT/CONTACTI cdisp
    # components (COPEN, CSLIP1, CSLIP2, CDIS*) stay decoupled from CPRESS while still getting
    # FLOOR * step_disp_scale against cross-LAPACK round-off noise.
    step_disp_scale: dict[tuple, float] = {}
    for blk in blocks:
        if blk["name"] in ("DISP", "DISPI"):
            dmax = max((abs(v) for v in blk["g"] if v == v), default=0.0)
            dkey = (blk["step"], blk["hid"], blk["mode"], blk["kode"])
            if dmax > step_disp_scale.get(dkey, 0.0):
                step_disp_scale[dkey] = dmax
            if blk["mode"] is not None:
                m_dkey = (blk["step"], blk["hid"], blk["mode"], None)
                if dmax > step_disp_scale.get(m_dkey, 0.0):
                    step_disp_scale[m_dkey] = dmax
    # non-modal blocks: values within TOL of component max + FLOOR of same-unit group max
    # (NODES coordinates use mesh bounding-box extent so translated meshes cannot collapse)
    modal = {}
    for blk in blocks:
        xmax = max((abs(v) for v in blk["g"] if v == v), default=0.0)
        if blk["modal"]:
            modal.setdefault(blk["name"], []).append(blk)
            continue
        if blk["name"] == "NODES":
            rmode = blk.get("repr_mode", "frd5")
            coord_prec = 1e-12 if rmode == "float64" else (1e-6 if rmode == "float32" else 2e-6)
            coord_err = _compare_coords_extent(
                blk["g"], blk["c"], blk["k"],
                prec_rel=coord_prec,
                label=f"block NODES at line {blk['line'] + 1}",
            )
            if coord_err:
                return False, coord_err
            if frd_elems and len(blk["ids"]) * 3 == len(blk["g"]):
                g_nodes = {
                    nid: (blk["g"][3 * idx], blk["g"][3 * idx + 1], blk["g"][3 * idx + 2])
                    for idx, nid in enumerate(blk["ids"])
                }
                c_nodes = {
                    nid: (blk["c"][3 * idx], blk["c"][3 * idx + 1], blk["c"][3 * idx + 2])
                    for idx, nid in enumerate(blk["ids"])
                }
                elem_err = _check_elements_geometry(
                    g_nodes, c_nodes, frd_elems,
                    repr_mode=rmode,
                    label="FRD mesh",
                )
                if elem_err:
                    return False, elem_err
            continue
        cmax = {}
        gmax = {}
        comps = blk["comps"]
        for k, v in zip(blk["k"], blk["g"]):
            if v == v:
                av = abs(v)
                cmax[k] = max(cmax.get(k, 0.0), av)
                ug = _frd_unit_group(comps[k] if k < len(comps) else None)
                gmax[ug] = max(gmax.get(ug, 0.0), av)
        dkey = (blk["step"], blk["hid"], blk["mode"], blk["kode"])
        disp_scale = step_disp_scale.get(dkey, 0.0)
        n_mag = _polar_n_mag(comps)
        for idx, (k, x, y) in enumerate(zip(blk["k"], blk["g"], blk["c"])):
            ug = _frd_unit_group(comps[k] if k < len(comps) else None)
            if n_mag is not None and k >= n_mag and idx >= n_mag and blk["k"][idx - n_mag] == k - n_mag:
                mag_k = k - n_mag
                mag_ug = _frd_unit_group(comps[mag_k] if mag_k < len(comps) else None)
                mag_group_scale = (
                    max(gmax.get("cdisp", 0.0), disp_scale) if mag_ug == "cdisp" else gmax.get(mag_ug, xmax)
                )
                g_mag = blk["g"][idx - n_mag]
                c_mag = blk["c"][idx - n_mag]
                mag_thresh = max(ZERO, FLOOR * mag_group_scale) if mag_group_scale == mag_group_scale else ZERO
                if (x == x and math.isfinite(g_mag) and math.isfinite(c_mag)
                        and abs(g_mag) <= mag_thresh and abs(c_mag) <= mag_thresh):
                    if not math.isfinite(y):
                        return False, (f"block {blk['name']} at line {blk['line'] + 1}: "
                                       f"non-finite phase {y} for component {k + 1}")
                    continue
                if not _phase_close(x, y):
                    return False, (f"block {blk['name']} at line {blk['line'] + 1}: phase {y:.6g} vs gold {x:.6g} "
                                   f"(component {k + 1})")
                continue
            grp_scale = max(gmax.get("cdisp", 0.0), disp_scale) if ug == "cdisp" else gmax.get(ug, xmax)
            if not _close(x, y, cmax.get(k, grp_scale), grp_scale):
                return False, (f"block {blk['name']} at line {blk['line'] + 1}: {y:.6g} vs gold {x:.6g} "
                               f"(component {k + 1} max {cmax.get(k, 0.0):.4g}, group max {grp_scale:.4g})")
    # modal blocks: per mode up to uniform unit-modulus complex phase e^{i*theta} across paired
    # real/imaginary linear fields (or uniform ±1 sign across unpaired real linear fields; even/
    # non-linear fields such as ENER/ERROR never allow sign reversal); modes with equal frequencies
    # within the same (step, hid) as subspaces.
    modal_groups: dict[str, list[list[dict]]] = {}
    blk_mkey: dict[int, tuple] = {}
    solo_linear: dict[tuple[str, tuple], dict] = {}
    for name, bl in modal.items():
        groups, prev, prev_ctx = [], None, None
        for blk in bl:
            f = blk["freq"]
            bctx = (blk["step"], blk["hid"])
            if (prev is not None and f is not None and bctx == prev_ctx
                    and abs(f - prev) <= CLUSTER_RTOL * max(abs(f), abs(prev), 1e-30) and groups):
                groups[-1].append(blk)
            else:
                groups.append([blk])
            prev, prev_ctx = f, bctx
        modal_groups[name] = groups
        occ_counts: dict[tuple, int] = {}
        for grp in groups:
            if len(grp) != 1:
                continue
            blk = grp[0]
            mbase = (blk["step"], blk["hid"], blk["mode"], None if blk["mode"] is not None else blk["kode"])
            occ = occ_counts.get(mbase, 0)
            occ_counts[mbase] = occ + 1
            mkey = (*mbase, occ)
            blk_mkey[id(blk)] = mkey
            if name in _MODAL_LINEAR_FIELDS and not any(_is_phase_comp(c) for c in blk["comps"]):
                solo_linear[(name, mkey)] = blk

    complex_mode_pairs: dict[tuple, list[tuple[str, str, dict, dict]]] = {}
    paired_blks: set[int] = set()
    for imag_name, real_name in _MODAL_COMPLEX_PAIRS.items():
        for (bname, mkey), ib in solo_linear.items():
            if bname != imag_name:
                continue
            rb = solo_linear.get((real_name, mkey))
            if rb is None:
                continue
            if len(rb["g"]) != len(ib["g"]) or rb["k"] != ib["k"]:
                continue
            rf, imf = rb["freq"], ib["freq"]
            if (rf is not None and imf is not None
                    and abs(rf - imf) > CLUSTER_RTOL * max(abs(rf), abs(imf), 1e-30)):
                continue
            complex_mode_pairs.setdefault(mkey, []).append((real_name, imag_name, rb, ib))
            paired_blks.add(id(rb))
            paired_blks.add(id(ib))

    mode_signs: dict[tuple, set[int]] = {}
    mode_phase: dict[tuple, complex] = {}
    for mkey, pairs in complex_mode_pairs.items():
        u = _fit_complex_phase([(rb, ib) for _, _, rb, ib in pairs])
        for rname, iname, rb, ib in pairs:
            if not _complex_pair_ok(rb, ib, u, step_disp_scale):
                return False, (
                    f"mode {rb['mode'] or rb['kode']} complex block pair {rname}/{iname} "
                    f"at line {rb['line'] + 1} differs (after uniform complex phase rotation)"
                )
        has_signal = any(
            max((math.hypot(xr, xi) for xr, xi in zip(rb["g"], ib["g"])
                 if math.isfinite(xr) and math.isfinite(xi)), default=0.0) > ZERO
            for _, _, rb, ib in pairs
        )
        if has_signal:
            mode_phase[mkey] = u
            if abs(u.imag) <= TOL:
                mode_signs[mkey] = {1 if u.real >= 0.0 else -1}

    for name, groups in modal_groups.items():
        for grp in groups:
            scale = max((abs(v) for blk in grp for v in blk["g"] if v == v), default=0.0)
            is_complex = any(_is_phase_comp(c) for blk in grp for c in blk["comps"])
            is_linear = (name in _MODAL_LINEAR_FIELDS) and not is_complex
            if len(grp) == 1:
                blk = grp[0]
                if id(blk) in paired_blks:
                    continue
                mkey = blk_mkey[id(blk)]
                if not is_linear:
                    comps = blk["comps"]
                    n_mag = _polar_n_mag(comps) if is_complex else None
                    if n_mag is not None:
                        u_mode = mode_phase.get(mkey)
                        forced_shift = (
                            -math.degrees(math.atan2(u_mode.imag, u_mode.real))
                            if u_mode is not None else None
                        )
                        if not _modal_polar_ok(blk, n_mag, scale, step_disp_scale, forced_shift):
                            return False, f"mode block {name} at line {blk['line'] + 1} differs"
                        continue
                    if name == "MDISP" and len(comps) == 4 and comps[3].upper() == "ANG":
                        if not _modal_mdisp_ok(blk):
                            return False, f"mode block {name} at line {blk['line'] + 1} differs"
                        continue
                    same = all(_close(x, y, scale) for x, y in zip(blk["g"], blk["c"]))
                    if not same:
                        return False, f"mode block {name} at line {blk['line'] + 1} differs"
                    continue
                same = all(_close(x, y, scale) for x, y in zip(blk["g"], blk["c"]))
                flip = all(_close(x, -y, scale) for x, y in zip(blk["g"], blk["c"]))
                if not (same or flip):
                    return False, f"mode block {name} at line {blk['line'] + 1} differs (also with sign flipped)"
                if blk["mode"] is not None or blk["kode"] is not None:
                    allowed = ({1} if same else set()) | ({-1} if flip else set())
                    prev_signs = mode_signs.get(mkey, {1, -1})
                    joined = prev_signs & allowed
                    if not joined:
                        return False, (f"mode {blk['mode'] or blk['kode']} block {name} at line {blk['line'] + 1} "
                                       "has inconsistent eigenvector sign across fields")
                    mode_signs[mkey] = joined
            elif is_linear:
                if not _subspace_ok([b["g"] for b in grp], [b["c"] for b in grp], scale):
                    return False, f"degenerate modes {name} at line {grp[0]['line'] + 1}: subspaces differ"
            else:
                if not _even_degenerate_ok(name, grp, scale):
                    return False, f"degenerate modes {name} at line {grp[0]['line'] + 1} differ"
    # Cross-field basis consistency for degenerate (repeated-frequency) linear modal clusters:
    # require a SINGLE common orthogonal basis change across all corresponding linear fields
    # (e.g. DISP + STRESS) so swapping only stress vectors between degenerate modes fails.
    degen_clusters: list[tuple[tuple, float | None, tuple, list[tuple[str, float, list[dict]]]]] = []
    for name, groups in modal_groups.items():
        if name not in _MODAL_LINEAR_FIELDS:
            continue
        for grp in groups:
            if len(grp) <= 1 or any(_is_phase_comp(c) for blk in grp for c in blk["comps"]):
                continue
            scale = max((abs(v) for blk in grp for v in blk["g"] if v == v), default=0.0)
            if scale <= ZERO:
                continue
            ctx_key = (grp[0]["step"], grp[0]["hid"], len(grp))
            freq = grp[0]["freq"]
            mode_sig = tuple(b["mode"] for b in grp) if all(b["mode"] is not None for b in grp) else ()
            placed = False
            for c_ctx, c_freq, c_sig, members in degen_clusters:
                if c_ctx != ctx_key:
                    continue
                if mode_sig and c_sig and mode_sig != c_sig:
                    continue
                if freq is not None and c_freq is not None:
                    if abs(freq - c_freq) > CLUSTER_RTOL * max(abs(freq), abs(c_freq), 1e-30):
                        continue
                if any(m_name == name for m_name, _, _ in members):
                    continue
                members.append((name, scale, grp))
                placed = True
                break
            if not placed:
                degen_clusters.append((ctx_key, freq, mode_sig, [(name, scale, grp)]))
    for _c_ctx, _c_freq, _c_sig, members in degen_clusters:
        if len(members) < 2:
            continue
        m_cnt = len(members[0][2])
        G_joint: list[list[float]] = [[] for _ in range(m_cnt)]
        C_joint: list[list[float]] = [[] for _ in range(m_cnt)]
        for _fname, fscale, grp in members:
            for j in range(m_cnt):
                G_joint[j].extend(x / fscale for x in grp[j]["g"])
                C_joint[j].extend(y / fscale for y in grp[j]["c"])
        if not _subspace_ok(G_joint, C_joint, 1.0):
            fnames = ", ".join(fname for fname, _, _ in members)
            return False, (
                f"degenerate modes at line {members[0][2][0]['line'] + 1} "
                f"have inconsistent eigenvector basis across fields ({fnames})"
            )
    return True, "ok"


# ------------------------------------------------------------------ ccx stdout

# the three markers as words: ERRORS or WARNINGS in a progress line is not a message
MSG = re.compile(r"(?<![A-Za-z])(?:ERROR|WARNING)(?![A-Za-z])|\*INFO(?![A-Za-z])")
MSG_LINES = 12   # a message and the lines that continue it, at most


# Fixed non-progress stream lines printed by ccx (banner, completion, usage, version) that are
# outside solving progress and must appear on the same stream in order. Decorative asterisk/rule
# separator lines are intentionally excluded so custom solver progress formatting is never rejected.
_CCX_NON_PROGRESS = re.compile(
    r"^(?:"
    r"CalculiX Version [0-9.]+.*"
    r"|CalculiX comes with ABSOLUTELY NO WARRANTY\..*"
    r"|software, and you are welcome to redistribute it under"
    r"|certain conditions, see gpl\.htm"
    r"|Job finished"
    r"|Usage:\s+CalculiX.*"
    r"|This is Version [0-9.]+.*"
    r")$"
)


# Ordinary ccx solver progress / step / banner boundary lines that terminate a preceding
# *WARNING / *INFO / ERROR continuation block even when ccx omits a blank separator line.
# Accepts normalized placeholders (<n>, <t>) produced by normalize.masked().
_CCX_PROGRESS_BOUNDARY = re.compile(
    r"^(?:"
    r"increment\s+(?:\d+|<n>)\s+attempt\s+(?:\d+|<n>)\b"
    r"|increment\s+size\s*="
    r"|sum\s+of\s+previous\s+increments\s*="
    r"|actual\s+(?:step|total)\s+time\s*="
    r"|iteration\s+(?:\d+|<n>)\b"
    r"|[A-Za-z][A-Za-z0-9 ,/-]*\s+analysis\s+was\s+selected\b"
    r"|Nonlinear\s+(?:geometric\s+effects|material\s+laws)\s+are\s+taken\s+into\s+account\b"
    r"|Linear\s+geometric\s+effects\b"
    r"|Newton-Raphson\s+iterative\s+procedure\b"
    r"|Decascading\s+the\s+MPC"
    r"|Determining\s+the\s+structure\s+of\s+the\s+matrix\b"
    r"|Using\s+(?:up\s+to\s+)?(?:\d+|<n>)\s+cpu"
    r"|Factoring\s+the\s+system\s+of\s+equations\b"
    r"|Solving\s+the\s+system\s+of\s+equations\b"
    r"|number\s+of\s+(?:equations|nonzero\s+lower\s+triangular\s+matrix\s+elements)\b"
    r"|Number\s+of\s+contact\s+spring\s+elements\s*="
    r"|(?:average|time\s+avg\.)\s+(?:force|flux)\s*="
    r"|largest\s+(?:residual|increment|correction)\b"
    r"|(?:No\s+)?convergence\s*$"
    r"|divergence[;:]"
    r"|STEP\s+(?:\d+|<n>)\s*$"
    r"|The\s+numbers\s+below\s+are\s+(?:the\s+)?estimated\b"
    r"|You\s+are\s+using\s+an\s+executable\b"
    r"|Job\s+finished\s*$"
    r"|CalculiX\s+Version\s+[0-9.]+"
    r"|CalculiX\s+comes\s+with\s+ABSOLUTELY\s+NO\s+WARRANTY\."
    r"|\*{10,}\s*$"
    r")",
    re.IGNORECASE,
)


def _split_ccx_stream(text: bytes, name: str | None = None):
    """Split a masked ccx stream into (message_blocks, non_message_nonblank_lines)."""
    msgs, other, cur = [], [], None
    for ln in _split_lines(masked(text, kind="ccx-stdout", name=name).decode("latin-1")):
        s = ln.strip()
        if MSG.search(ln):
            cur = [s]
            msgs.append(cur)
        elif cur is not None and s and len(cur) < MSG_LINES and not _CCX_PROGRESS_BOUNDARY.match(s):
            cur.append(s)
        else:
            cur = None
            if s:
                other.append(s)
    return msgs, other


def _messages(text: bytes, name: str | None = None):
    """Message blocks: a line with ERROR, WARNING or *INFO and the non-blank lines after it that
    continue it (up to a blank line or the next message), as stripped lines."""
    return _split_ccx_stream(text, name=name)[0]


def compare_ccx_stdout(gold: bytes, cand: bytes, name: str | None = None):
    """Compare a ccx output stream (stdout or stderr):
    1. Every gold ERROR/WARNING/*INFO message block must appear in order with all its lines; extra
       lines the candidate prints immediately after a gold block (progress text without a blank
       line) are ignored.
    2. If the gold stream has no non-blank lines after masking (e.g. stderr on normal runs), the
       candidate stream must also have no non-blank lines.
    3. Fixed non-progress lines (startup banner, warranty notice, Job finished,
       usage/version lines) must match in order on the same stream. Solving progress lines between
       them are exempt."""
    g_msgs, g_other = _split_ccx_stream(gold, name=name)
    c_msgs, c_other = _split_ccx_stream(cand, name=name)
    for i, (a, b) in enumerate(zip(g_msgs, c_msgs)):
        for k in range(len(a)):
            x = a[k] if k < len(a) else "(nothing)"
            y = b[k] if k < len(b) else "(nothing)"
            if x != y:
                return False, _clip(f"message {i + 1}, line {k + 1}: '{_clip(y, 200)}' != gold '{_clip(x, 200)}'")
    if len(g_msgs) != len(c_msgs):
        return False, f"{len(c_msgs)} messages != {len(g_msgs)}"
    # Empty gold stream (e.g. normal stderr): candidate must not emit stray text on this stream.
    if not g_msgs and not g_other:
        if c_other:
            return False, _clip(f"unexpected output on empty stream: '{_clip(c_other[0], 80)}'")
        return True, "ok"
    g_fixed = [l for l in g_other if _CCX_NON_PROGRESS.match(l)]
    c_fixed = [l for l in c_other if _CCX_NON_PROGRESS.match(l)]
    if g_fixed or c_fixed:
        for i, (a, b) in enumerate(zip(g_fixed, c_fixed)):
            if a != b:
                return False, _clip(f"non-progress line {i + 1}: '{_clip(b, 200)}' != gold '{_clip(a, 200)}'")
        if len(g_fixed) != len(c_fixed):
            if len(c_fixed) < len(g_fixed):
                return False, _clip(f"missing non-progress line: '{_clip(g_fixed[len(c_fixed)], 200)}'")
            return False, _clip(f"extra non-progress line: '{_clip(c_fixed[len(g_fixed)], 200)}'")
    return True, "ok"


# ------------------------------------------------------------------ binary/xml vtu

_VTU_STRUCT = {
    "Float64": ("d", False),
    "Float32": ("f", False),
    "Int32": ("i", True),
    "UInt32": ("I", True),
    "Int64": ("q", True),
    "UInt64": ("Q", True),
    "Int16": ("h", True),
    "UInt16": ("H", True),
    "Int8": ("b", True),
    "UInt8": ("B", True),
}


_VTU_PIECE_SECTIONS = frozenset({"Points", "Cells", "PointData", "CellData"})
_VTU_SECTIONS = _VTU_PIECE_SECTIONS | frozenset({"FieldData"})
MAX_VTU_VALUES = 20_000_000   # cumulative decoded values per VTU (blocks appended-data OOM bombs)
MAX_DETAIL_CHARS = 512        # cap comparator diagnostic strings against multi-MiB banner bombs


def _clip(msg: str, limit: int = MAX_DETAIL_CHARS) -> str:
    if len(msg) <= limit:
        return msg
    return msg[:limit - 3] + "..."


_VTU_APPENDED_RE = re.compile(
    rb"<!--.*?(?:-->|\Z)|<!\[CDATA\[.*?(?:\]\]>|\Z)|<\?.*?(?:\?>|\Z)|(<AppendedData\b[^<>]*>)",
    re.DOTALL,
)


def _parse_vtu(data: bytes):
    """Parse a VTK XML UnstructuredGrid (.vtu) with optional raw AppendedData.
    Returns dict(pieces=..., arrays=[(meta, is_int, values), ...]) or None on invalid VTU."""
    import struct
    import xml.etree.ElementTree as ET
    if not data or b"<VTKFile" not in data[:4096]:
        return None
    m_open = None
    for m in _VTU_APPENDED_RE.finditer(data):
        if m.group(1) is not None:
            m_open = m
            break
    raw = b""
    appended_enc: str | None = None
    has_appended = False
    if m_open:
        if m_open.group(0).endswith(b"/>"):
            return None
        m_close = re.search(rb"</AppendedData>", data[m_open.end():])
        if not m_close:
            return None
        try:
            open_tag = ET.fromstring(m_open.group(0)[:-1] + b"/>")
        except (ET.ParseError, LookupError, UnicodeError, ValueError):
            return None
        if open_tag.tag != "AppendedData":
            return None
        enc = open_tag.attrib.get("encoding", "base64").strip().lower()
        if enc not in ("raw", "base64"):
            return None
        inner = data[m_open.end():m_open.end() + m_close.start()]
        us = inner.find(b"_")
        if us < 0 or inner[:us].strip():
            return None
        raw = inner[us + 1:]
        appended_enc = enc
        has_appended = True
        xml_bytes = data[:m_open.start()] + b"<AppendedData/>" + data[m_open.end() + m_close.end():]
    else:
        xml_bytes = data
    try:
        root = ET.fromstring(xml_bytes)
    except (ET.ParseError, LookupError, UnicodeError, ValueError):
        return None
    if root.tag != "VTKFile" or root.attrib.get("type") != "UnstructuredGrid":
        return None
    if "compressor" in root.attrib:
        return None
    for el in root:
        if el.tag not in ("UnstructuredGrid", "AppendedData"):
            return None
    appended_els = [el for el in root if el.tag == "AppendedData"]
    if len(appended_els) != len(root.findall(".//AppendedData")):
        return None
    if has_appended:
        if len(appended_els) != 1:
            return None
    elif appended_els:
        return None
    byte_order = root.attrib.get("byte_order", "LittleEndian")
    if byte_order == "LittleEndian":
        endian = "<"
    elif byte_order == "BigEndian":
        endian = ">"
    else:
        return None
    hdr_type = root.attrib.get("header_type", "UInt32")
    if hdr_type == "UInt32":
        hdr_code = "I"
    elif hdr_type == "UInt64":
        hdr_code = "Q"
    else:
        return None
    hdr_size = struct.calcsize(endian + hdr_code)
    grids = [el for el in root if el.tag == "UnstructuredGrid"]
    if len(grids) != 1:
        return None
    grid = grids[0]
    for el in grid:
        if el.tag not in ("Piece", "FieldData"):
            return None
    grid_pieces = [el for el in grid if el.tag == "Piece"]
    grid_field_data = [el for el in grid if el.tag == "FieldData"]
    if len(grid_field_data) > 1:
        return None
    if len(grid_pieces) != len(root.findall(".//Piece")):
        return None
    # Points, Cells, PointData, CellData must be direct children of a <Piece> inside <UnstructuredGrid>;
    # FieldData may be a direct child of <UnstructuredGrid> (VTK spec) or of <Piece> (cgx write2vtu.c).
    # Each <Piece> may contain at most one section of each tag (no split or empty duplicate Points/Cells).
    valid_piece_sections = 0
    valid_field_data = len(grid_field_data)
    piece_counts: list[tuple[int, int]] = []
    for piece in grid_pieces:
        npts = _safe_int(piece.attrib.get("NumberOfPoints", ""))
        ncells = _safe_int(piece.attrib.get("NumberOfCells", ""))
        if npts is None or ncells is None or npts < 0 or ncells < 0:
            return None
        piece_counts.append((npts, ncells))
        sec_seen: set[str] = set()
        for sec in piece:
            if sec.tag in _VTU_PIECE_SECTIONS:
                if sec.tag in sec_seen:
                    return None
                sec_seen.add(sec.tag)
                valid_piece_sections += 1
            elif sec.tag == "FieldData":
                if sec.tag in sec_seen:
                    return None
                sec_seen.add(sec.tag)
                valid_field_data += 1
            else:
                return None
        if ncells > 0 and ("Cells" not in sec_seen or (npts > 0 and "Points" not in sec_seen)):
            return None
    total_piece_sections = sum(len(root.findall(f".//{tag}")) for tag in _VTU_PIECE_SECTIONS)
    if valid_piece_sections != total_piece_sections:
        return None
    if valid_field_data != len(root.findall(".//FieldData")):
        return None
    pieces = []
    arrays = []
    total_values = 0

    def _parse_section(piece_idx, section, npts: int = 0, ncells: int = 0) -> bool:
        nonlocal total_values
        sec_arrays: list[tuple[tuple, bool, list]] = []
        for child in section:
            if child.tag != "DataArray":
                return False
            dtype = child.attrib.get("type", "")
            if dtype not in _VTU_STRUCT:
                return False
            code, is_int = _VTU_STRUCT[dtype]
            fmt = child.attrib.get("format", "ascii")
            name = child.attrib.get("Name", "")
            ncomp = child.attrib.get("NumberOfComponents", "1")
            meta = (piece_idx, section.tag, name, dtype, ncomp, fmt)
            if fmt == "ascii":
                toks = (child.text or "").split()
                if len(toks) > MAX_VTU_VALUES - total_values:
                    return False
                try:
                    if is_int:
                        vals = []
                        for t in toks:
                            iv = _safe_int(t)
                            if iv is None:
                                return False
                            vals.append(iv)
                    else:
                        vals = [float(t) for t in toks]
                except ValueError:
                    return False
                total_values += len(vals)
                sec_arrays.append((meta, is_int, vals))
            elif fmt == "appended":
                if not has_appended:
                    return False
                off = _safe_int(child.attrib.get("offset", ""))
                if off is None or off < 0:
                    return False
                item_sz = struct.calcsize(endian + code)
                if appended_enc == "base64":
                    import base64
                    # VTK base64 offsets address the encoded stream after '_' BEFORE decoding.
                    hdr_b64_len = ((hdr_size + 2) // 3) * 4
                    if off + hdr_b64_len > len(raw):
                        return False
                    hdr_tok = raw[off:off + hdr_b64_len]
                    try:
                        hdr_dec = base64.b64decode(hdr_tok, validate=True)
                    except Exception:
                        return False
                    if len(hdr_dec) < hdr_size:
                        return False
                    nbytes = struct.unpack_from(endian + hdr_code, hdr_dec, 0)[0]
                    if nbytes % item_sz != 0:
                        return False
                    cnt = nbytes // item_sz
                    if cnt > MAX_VTU_VALUES - total_values:
                        return False
                    if hdr_tok.endswith(b"=") and len(hdr_dec) == hdr_size:
                        # Standard VTK separate base64 blocks: header block followed by data block
                        data_b64_len = ((nbytes + 2) // 3) * 4
                        if off + hdr_b64_len + data_b64_len > len(raw):
                            return False
                        try:
                            data_dec = base64.b64decode(
                                raw[off + hdr_b64_len:off + hdr_b64_len + data_b64_len], validate=True,
                            )
                        except Exception:
                            return False
                        if len(data_dec) != nbytes:
                            return False
                    else:
                        # Single combined base64 block for header + data starting at off
                        tot_bytes = hdr_size + nbytes
                        tot_b64_len = ((tot_bytes + 2) // 3) * 4
                        if off + tot_b64_len > len(raw):
                            return False
                        try:
                            full_dec = base64.b64decode(raw[off:off + tot_b64_len], validate=True)
                        except Exception:
                            return False
                        if len(full_dec) != tot_bytes:
                            return False
                        data_dec = full_dec[hdr_size:]
                    vals = list(struct.unpack_from(f"{endian}{cnt}{code}", data_dec, 0))
                    total_values += cnt
                    sec_arrays.append((meta, is_int, vals))
                else:
                    if off + hdr_size > len(raw):
                        return False
                    nbytes = struct.unpack_from(endian + hdr_code, raw, off)[0]
                    if nbytes % item_sz != 0 or off + hdr_size + nbytes > len(raw):
                        return False
                    cnt = nbytes // item_sz
                    if cnt > MAX_VTU_VALUES - total_values:
                        return False
                    vals = list(struct.unpack_from(f"{endian}{cnt}{code}", raw, off + hdr_size))
                    total_values += cnt
                    sec_arrays.append((meta, is_int, vals))
            else:
                return False
        if section.tag == "Points":
            if npts > 0:
                if len(sec_arrays) != 1:
                    return False
                meta0, is_int0, vals0 = sec_arrays[0]
                if is_int0 or meta0[4] != "3" or len(vals0) != 3 * npts:
                    return False
            elif len(sec_arrays) > 1 or (len(sec_arrays) == 1 and len(sec_arrays[0][2]) != 0):
                return False
        elif section.tag == "Cells":
            by_name: dict[str, tuple[tuple, bool, list]] = {}
            for item in sec_arrays:
                aname = item[0][2]
                if not aname or aname in by_name:
                    return False
                by_name[aname] = item
            if ncells > 0:
                if not {"connectivity", "offsets", "types"}.issubset(by_name):
                    return False
                conn = by_name["connectivity"][2]
                offs = by_name["offsets"][2]
                typs = by_name["types"][2]
                if not (by_name["connectivity"][1] and by_name["offsets"][1] and by_name["types"][1]):
                    return False
                if len(offs) != ncells or len(typs) != ncells:
                    return False
                prev_off = 0
                for o in offs:
                    if o < prev_off or o > len(conn):
                        return False
                    prev_off = o
                if npts > 0 and any(cid < 0 or cid >= npts for cid in conn):
                    return False
            else:
                for req in ("offsets", "types"):
                    if req in by_name and len(by_name[req][2]) != 0:
                        return False
        arrays.extend(sec_arrays)
        return True

    for fd_sec in grid_field_data:
        if not _parse_section(None, fd_sec):
            return None
    for piece_idx, (piece, (npts, ncells)) in enumerate(zip(grid_pieces, piece_counts)):
        pieces.append((piece.attrib.get("NumberOfPoints"), piece.attrib.get("NumberOfCells")))
        for section in piece:
            if not _parse_section(piece_idx, section, npts=npts, ncells=ncells):
                return None
    if len(arrays) != len(root.findall(".//DataArray")):
        return None
    return {"pieces": pieces, "arrays": arrays, "encoding": appended_enc}


def compare_vtu(gold: bytes, cand: bytes):
    """Compare two VTK XML UnstructuredGrid (.vtu) files structurally and numerically."""
    if not cand:
        return False, "empty VTU file"
    g = _parse_vtu(gold)
    if g is None:
        return False, "gold VTU does not parse"
    c = _parse_vtu(cand)
    if c is None:
        return False, "VTU does not parse"
    if g["encoding"] != c["encoding"]:
        return False, f"VTU AppendedData encoding {c['encoding']} != gold {g['encoding']}"
    if g["pieces"] != c["pieces"]:
        return False, f"VTU pieces {c['pieces']} != gold {g['pieces']}"
    if len(g["arrays"]) != len(c["arrays"]):
        return False, f"VTU has {len(c['arrays'])} DataArrays != gold {len(g['arrays'])}"
    piece_pts_g: dict[int, tuple[str, list[float]]] = {}
    piece_pts_c: dict[int, list[float]] = {}
    piece_cells: dict[int, dict[str, list[int]]] = {}
    for (gm, g_int, gv), (cm, _c_int, cv) in zip(g["arrays"], c["arrays"]):
        if gm != cm:
            return False, f"VTU DataArray {cm} != gold {gm}"
        label = gm[2] or gm[1]
        if len(gv) != len(cv):
            return False, f"VTU DataArray {label} length {len(cv)} != gold {len(gv)}"
        if g_int:
            for idx, (x, y) in enumerate(zip(gv, cv)):
                if x != y:
                    return False, f"VTU DataArray {label}[{idx}] {y} != gold {x}"
            if gm[0] is not None and gm[1] == "Cells" and gm[2] in ("connectivity", "offsets", "types"):
                piece_cells.setdefault(gm[0], {})[gm[2]] = gv
        elif gm[1] == "Points":
            ncomp = _safe_int(gm[4]) or 3
            ks = [idx % ncomp for idx in range(len(gv))]
            prec_rel = 1e-12 if gm[3] == "Float64" else 1e-6
            coord_err = _compare_coords_extent(gv, cv, ks, prec_rel=prec_rel, label=f"VTU DataArray {label}")
            if coord_err:
                return False, coord_err
            if gm[0] is not None and ncomp == 3:
                piece_pts_g[gm[0]] = (gm[3], gv)
                piece_pts_c[gm[0]] = cv
        else:
            top = max((abs(x) for x in gv if x == x), default=0.0)
            for idx, (x, y) in enumerate(zip(gv, cv)):
                if not _close(x, y, top, top):
                    return False, f"VTU DataArray {label}[{idx}] {y:.6g} vs gold {x:.6g} (max {top:.4g})"
    for pidx, (dtype, gv) in piece_pts_g.items():
        cells = piece_cells.get(pidx)
        if not cells or not {"connectivity", "offsets", "types"}.issubset(cells):
            continue
        cv = piece_pts_c[pidx]
        npts = len(gv) // 3
        g_nodes = {idx: (gv[3 * idx], gv[3 * idx + 1], gv[3 * idx + 2]) for idx in range(npts)}
        c_nodes = {idx: (cv[3 * idx], cv[3 * idx + 1], cv[3 * idx + 2]) for idx in range(npts)}
        conn, offs, typs = cells["connectivity"], cells["offsets"], cells["types"]
        vtu_elems: list[tuple[int, str, list[int]]] = []
        start = 0
        for cid, (end, ctyp) in enumerate(zip(offs, typs)):
            shape_info = _VTK_CELL_SHAPE.get(ctyp)
            shape = shape_info[0] if shape_info else "poly"
            vtu_elems.append((cid, shape, conn[start:end]))
            start = end
        repr_mode = "float64" if dtype == "Float64" else "float32"
        elem_err = _check_elements_geometry(
            g_nodes, c_nodes, vtu_elems,
            repr_mode=repr_mode,
            label=f"VTU Piece {pidx}",
        )
        if elem_err:
            return False, elem_err
    return True, "ok"


# ------------------------------------------------------------------ binary frd

_NPE = {1: 8, 2: 6, 3: 4, 4: 20, 5: 15, 6: 10, 7: 3, 8: 6, 9: 4, 10: 8, 11: 2, 12: 3}


class FrdError(ValueError):
    pass


def _frd_flags(data: bytes) -> list[str]:
    """The format flags (columns 74-75) of the 2C, 3C and 100C records of an .frd file, in order."""
    out = []
    for m in re.finditer(rb"(?m)^(    2C|    3C|  100C)[^\n]*", data):
        out.append(m.group(0)[73:75].decode("latin-1").strip())
    return out


def frd_binary_decode(data: bytes) -> tuple[bytes, dict[int, tuple[str, list[float]]]]:
    """Decode an .frd file with binary blocks (format flag 2 or 3 in columns 74-75 of a 2C, 3C or
    100C record, as ccx and cgx write them) into (text_bytes, exact_vals), where exact_vals maps
    0-based line indices of binary -1 value rows to (repr_mode, exact_float_list) so float32/float64
    precision is preserved without 12.5E text rounding. Raises FrdError when the file does not decode."""
    import struct
    out, pos, n = [], 0, len(data)
    exact_vals: dict[int, tuple[str, list[float]]] = {}

    def line():
        nonlocal pos
        e = data.find(b"\n", pos)
        if e < 0:
            e = n
        if e - pos > 4096:
            raise FrdError(f"record at byte {pos} is not a text line")
        l = data[pos:e].decode("latin-1").rstrip("\r")
        pos = e + 1
        return l

    def take(fmt):
        nonlocal pos
        k = struct.calcsize(fmt)
        if pos + k > n:
            raise FrdError("file ends inside a binary block")
        v = struct.unpack_from(fmt, data, pos)
        pos += k
        return v

    def flag(l):
        f = l[73:75].strip()
        v = _safe_int(f)
        return v if v is not None else 0

    def count(l):
        f = l[24:36].strip()
        if not _is_ascii_digits(f):
            raise FrdError(f"no record count in '{l.strip()}'")
        v = _safe_int(f)
        if v is None or v < 0:
            raise FrdError(f"invalid record count in '{l.strip()}'")
        return v

    def vals(nr, v):
        return f" -1{nr:10d}" + "".join(f"{x:12.5E}" for x in v)

    while pos < n:
        l = line()
        out.append(l)
        head = l[:6]
        if head == "    2C" and flag(l) >= 2:
            fl = flag(l)
            rmode = "float32" if fl == 2 else "float64"
            f = "<i3f" if fl == 2 else "<i3d"
            for _ in range(count(l)):
                r = take(f)
                exact_vals[len(out)] = (rmode, list(r[1:]))
                out.append(vals(r[0], r[1:]))
            out.append(" -3")
        elif head == "    3C" and flag(l) >= 2:
            for _ in range(count(l)):
                nr, typ, grp, mat = take("<4i")
                if typ not in _NPE:
                    raise FrdError(f"element {nr}: unknown type {typ}")
                nodes = take(f"<{_NPE[typ]}i")
                out.append(f" -1{nr:10d}{typ:5d}{grp:5d}{mat:5d}")
                for k in range(0, len(nodes), 10):
                    out.append(" -2" + "".join(f"{x:10d}" for x in nodes[k:k + 10]))
            out.append(" -3")
        elif head == "  100C" and flag(l) >= 2:
            fl, nodes, ncomp, exist = flag(l), count(l), None, []
            rmode = "float32" if fl == 2 else "float64"
            while True:   # the -4 record and its -5 component records, then the values
                r = line()
                out.append(r)
                if r.startswith(" -4"):
                    t = r.split()
                    if len(t) < 3 or not _is_ascii_digits(t[2]):
                        raise FrdError(f"bad -4 record '{r.strip()}'")
                    ncomp = _safe_int(t[2])
                    if ncomp is None:
                        raise FrdError(f"bad -4 record '{r.strip()}'")
                elif r.startswith(" -5"):
                    exist.append(r[33:38].strip())
                elif not r.startswith(" -6"):
                    raise FrdError(f"unexpected record '{r.strip()}' in a binary result header")
                if ncomp is not None and len(exist) == ncomp:
                    break
            k = sum(1 for e in exist if e != "1")
            f = f"<i{k}f" if fl == 2 else f"<i{k}d"
            for _ in range(nodes):
                r = take(f)
                exact_vals[len(out)] = (rmode, list(r[1:]))
                out.append(vals(r[0], r[1:]))
            out.append(" -3")
    return ("\n".join(out) + "\n").encode("latin-1"), exact_vals


def frd_binary_to_text(data: bytes) -> bytes:
    """Decode a binary .frd file into text lines (preserving compatibility for callers)."""
    return frd_binary_decode(data)[0]


# ------------------------------------------------------------------ comma-aware mtx

def compare_mtx(gold: bytes, cand: bytes, name: str | None = None):
    """Compare substructure matrix (.mtx) files: comma-separated rows (such as writesubmatrix.f
    format 108/109 where negative e20.13 values have no space after the comma) are split on ',',
    with integer DOF indices exact and float values compared via _close and _num_format_ok."""
    g = _split_lines(masked(gold, kind="mtx", name=name).decode("latin-1"))
    c = _split_lines(masked(cand, kind="mtx", name=name).decode("latin-1"))
    if len(g) != len(c):
        return False, f"line count {len(c)} != {len(g)}"
    ctrl_err = _check_ctrl_delims(g, c)
    if ctrl_err:
        return False, ctrl_err
    xmax = 0.0
    for line in g:
        s = line.strip()
        if not s or s.startswith("*"):
            continue
        fields = [f.strip() for f in line.split(",")] if "," in line else _tokens(line)
        for tok in fields:
            if _is_real(tok):
                xmax = max(xmax, abs(_to_float(tok)))
    for i, (a, b) in enumerate(zip(g, c)):
        if a == b:
            continue
        if "," in a or "," in b:
            fa, fb = [f.strip() for f in a.split(",")], [f.strip() for f in b.split(",")]
            if len(fa) != len(fb):
                return False, f"line {i + 1}: {len(fb)} comma fields != {len(fa)}"
            for k, (x, y) in enumerate(zip(fa, fb), 1):
                if x == y:
                    continue
                if _is_real(x):
                    if not REAL.match(y):
                        return False, f"line {i + 1}, field {k}: '{y}' is not a number (gold '{x}')"
                    if not _num_format_ok(x, y, strict_frd=False, block_max=xmax):
                        return False, f"line {i + 1}, field {k}: numeric format/precision of '{y}' does not match gold '{x}'"
                    if not _close(_to_float(x), _to_float(y), xmax, xmax):
                        return False, f"line {i + 1}, field {k}: {y} vs gold {x} (matrix max {xmax:.4g})"
                else:
                    return False, f"line {i + 1}, field {k}: '{y}' != gold '{x}'"
        else:
            ta, tb = _tokens(a), _tokens(b)
            if len(ta) != len(tb):
                return False, f"line {i + 1}: {len(tb)} tokens != {len(ta)}"
            for x, y in zip(ta, tb):
                if x == y:
                    continue
                if _is_real(x):
                    if not REAL.match(y):
                        return False, f"line {i + 1}: '{y}' is not a number (gold '{x}')"
                    if not _num_format_ok(x, y, strict_frd=False, block_max=xmax):
                        return False, f"line {i + 1}: numeric format/precision of '{y}' does not match gold '{x}'"
                    if not _close(_to_float(x), _to_float(y), xmax, xmax):
                        return False, f"line {i + 1}: {y} vs gold {x} (matrix max {xmax:.4g})"
                else:
                    return False, f"line {i + 1}: '{y}' != gold '{x}'"
    return True, "ok"


# ------------------------------------------------------------------ exact structured dof

_DOF_RE = re.compile(r"^\s*([+-]?\d+)\.(\d+)\s*$")


def compare_dof(gold: bytes, cand: bytes, name: str | None = None):
    """Compare matrix degree-of-freedom (.dof) files as exact structured node.component IDs,
    preserving exact integer node IDs, exact component IDs, order, and multiplicity."""
    g = _split_lines(masked(gold, kind="text", name=name).decode("latin-1"))
    c = _split_lines(masked(cand, kind="text", name=name).decode("latin-1"))
    if len(g) != len(c):
        return False, f"line count {len(c)} != {len(g)}"
    ctrl_err = _check_ctrl_delims(g, c)
    if ctrl_err:
        return False, ctrl_err
    for i, (a, b) in enumerate(zip(g, c)):
        if a == b:
            continue
        ma, mb = _DOF_RE.match(a), _DOF_RE.match(b)
        if ma:
            if not mb:
                return False, f"line {i + 1}: '{b.strip()}' is not a valid node.dof identifier (gold '{a.strip()}')"
            ga_node, ga_comp = _safe_int(ma.group(1)), _safe_int(ma.group(2))
            gb_node, gb_comp = _safe_int(mb.group(1)), _safe_int(mb.group(2))
            if ga_node is None or ga_comp is None or gb_node is None or gb_comp is None:
                return False, f"line {i + 1}: '{b.strip()}' != gold '{a.strip()}'"
            if ga_node != gb_node or ga_comp != gb_comp or ma.group(2) != mb.group(2):
                return False, f"line {i + 1}: DOF '{b.strip()}' != gold '{a.strip()}'"
        else:
            if a.strip() != b.strip():
                return False, _clip(f"line {i + 1}: '{_clip(b.strip(), 200)}' != gold '{_clip(a.strip(), 200)}'")
    return True, "ok"


# ------------------------------------------------------------------ binary stm (stiffness matrix)

_PRIVATE_BINARY_SUFFIXES = (".rout", ".rin", ".eig", ".vwf")
_MAX_STM_DOUBLES = 50_000_000


def _parse_stm(data: bytes):
    """Parse CalculiX 2.24 binary stiffness matrix (.stm) written by linstatic.c / nonlingeo.c:
      nasym (int32), nzs[0..2] (3 x int32), irow[nzs[2]] (int32), jq[neq+1] (int32),
      icol[neq] (int32), ad[neq] (float64), au[au_mult * nzs[2]] (float64)
    where au_mult = nasym + 1 (or 1 in linstatic.c). Returns parsed dict or None if invalid."""
    import struct
    if not data or len(data) < 20:
        return None
    nasym, nzs0, nzs1, nzs2 = struct.unpack_from("<4i", data, 0)
    if nasym not in (0, 1) or nzs0 < 0 or nzs1 < 0 or nzs2 < 0:
        return None
    candidates = [nasym + 1] + ([1] if nasym == 1 else [])
    for au_mult in candidates:
        rem = len(data) - 20 - (4 + 8 * au_mult) * nzs2
        if rem < 0 or rem % 16 != 0:
            continue
        neq = rem // 16
        if neq + au_mult * nzs2 > _MAX_STM_DOUBLES:
            return None
        off = 16
        irow = struct.unpack_from(f"<{nzs2}i", data, off) if nzs2 else ()
        off += 4 * nzs2
        jq = struct.unpack_from(f"<{neq + 1}i", data, off)
        off += 4 * (neq + 1)
        icol = struct.unpack_from(f"<{neq}i", data, off) if neq else ()
        off += 4 * neq
        ad = struct.unpack_from(f"<{neq}d", data, off) if neq else ()
        off += 8 * neq
        au_cnt = au_mult * nzs2
        au = struct.unpack_from(f"<{au_cnt}d", data, off) if au_cnt else ()
        off += 8 * au_cnt
        if off != len(data):
            continue
        if neq > 0 and (jq[0] != 1 or jq[-1] < 1 or jq[-1] > nzs2 + 1):
            continue
        if any(jq[k] > jq[k + 1] for k in range(neq)):
            continue
        return {
            "nasym": nasym,
            "nzs": (nzs0, nzs1, nzs2),
            "neq": neq,
            "au_mult": au_mult,
            "irow": irow,
            "jq": jq,
            "icol": icol,
            "ad": ad,
            "au": au,
        }
    return None


def _stm_is_csc(stm: dict) -> bool:
    """True when an .stm record uses standard CalculiX CSC format: icol[j] == jq[j+1] - jq[j]
    for every column j and every active irow[k] is a 1-based row index in 1..neq."""
    neq, nzs2 = stm["neq"], stm["nzs"][2]
    jq, icol, irow = stm["jq"], stm["icol"], stm["irow"]
    if neq == 0:
        return True
    if any(icol[j] < 0 or icol[j] != jq[j + 1] - jq[j] for j in range(neq)):
        return False
    active_end = jq[neq] - 1
    if active_end > nzs2:
        return False
    return all(1 <= irow[k] <= neq for k in range(active_end))


def _stm_is_preiter_csr(stm: dict) -> bool:
    """True when an .stm record was written by linstatic.c after preiter.c (SOLVER=ITERATIVE
    CHOLESKY / SCALING with iperturb <= 1): preiter shrinks irow to length neq holding strictly
    increasing 0-based CSR row-end offsets (irow[0] >= 0 .. irow[neq-1] == neq + nzs[0] - 1),
    overwrites icol with CSR column indices, and linstatic.c over-reads irow[neq:nzs[2]] from heap."""
    neq, nzs2 = stm["neq"], stm["nzs"][2]
    if stm["nasym"] != 0 or stm["au_mult"] != 1 or neq <= 0 or nzs2 <= 0:
        return False
    if _stm_is_csc(stm):
        return False
    n_valid = min(neq, nzs2)
    irow = stm["irow"]
    if irow[0] < 0 or irow[n_valid - 1] > neq + max(stm["nzs"][0], nzs2):
        return False
    if any(irow[k] >= irow[k + 1] for k in range(n_valid - 1)):
        return False
    if n_valid == neq and irow[neq - 1] != neq + stm["nzs"][0] - 1:
        return False
    return True


def _stm_csc_to_preiter_csr(stm: dict):
    """Convert a valid symmetric CSC .stm into the exact 0-based diagonally scaled CSR arrays
    produced by CalculiX preiter.c + rearrange.f + pcgsolver.c::Scaling, returning
    (csr_irow_neq, csr_icol_neq, csr_au_nzs2) or (None, err_msg) on invalid CSC."""
    neq, nzs2 = stm["neq"], stm["nzs"][2]
    jq, icol, irow, ad, au = stm["jq"], stm["icol"], stm["irow"], stm["ad"], stm["au"]
    rows: list[list[tuple[int, float]]] = [[] for _ in range(neq)]
    for col0 in range(neq):
        lo = jq[col0] - 1
        hi = lo + icol[col0]
        seen: set[int] = set()
        for k in range(lo, hi):
            r1 = irow[k]
            if not (1 <= r1 <= neq):
                return None, f"STM sparse structure 'irow' out of range ({r1}) in column {col0 + 1}"
            if r1 in seen:
                return None, f"STM sparse structure 'irow' has duplicate row {r1} in column {col0 + 1}"
            seen.add(r1)
            val = au[k]
            if not math.isfinite(val):
                return None, f"STM off-diagonal au[{k}] is non-finite"
            rows[r1 - 1].append((col0, val))
        dval = ad[col0]
        if not math.isfinite(dval) or dval <= 0.0:
            return None, f"STM diagonal ad[{col0}] is non-positive or non-finite for iterative scaling"
        rows[col0].append((col0, dval))
    inv_sqrt = [1.0 / math.sqrt(ad[i]) for i in range(neq)]
    csr_irow: list[int] = []
    csr_icol: list[int] = []
    csr_au: list[float] = []
    pos = 0
    for row0, entries in enumerate(rows):
        entries.sort(key=lambda pair: pair[0])
        di = inv_sqrt[row0]
        for col0, val in entries:
            csr_icol.append(col0)
            csr_au.append(val * di * inv_sqrt[col0])
            pos += 1
        csr_irow.append(pos - 1)
    return (tuple(csr_irow), tuple(csr_icol[:neq]), tuple(csr_au[:nzs2])), None


def compare_stm(gold: bytes, cand: bytes):
    """Compare CalculiX binary stiffness matrix (.stm) files structurally and numerically.
    - Standard CSC .stm: requires exact (nasym, nzs, neq, au_mult, jq, icol), exact set of active
      (row, col) entries per column with no duplicate row indices (tolerating within-column order),
      and _close matching on ad and every matched (row, col) entry in au (lower and upper halves).
    - Linear iterative preiter CSR .stm (linstatic.c after preiter.c): compares deterministic
      (nasym, nzs, neq, au_mult, jq, icol, irow[:min(neq, nzs2)], ad, au), ignoring only the
      out-of-bounds heap over-read tail irow[neq:nzs2] from preiter's RENEW(irow, ITG, *neq);
      also accepts a clean-room valid CSC .stm by converting it through the exact preiter CSR +
      diagonal-scaling transform and comparing irow[:min(neq, nzs2)], icol[:neq], ad, and au."""
    if not cand:
        return False, "empty STM file"
    g = _parse_stm(gold)
    if g is None:
        if gold == cand:
            return True, "ok"
        return False, f"STM binary content differs ({len(cand)} bytes vs gold {len(gold)} bytes)"
    if gold == cand:
        return True, "ok"
    c = _parse_stm(cand)
    if c is None:
        return False, f"STM does not parse or has invalid size ({len(cand)} bytes vs gold {len(gold)} bytes)"
    if (g["nasym"], g["nzs"], g["neq"], g["au_mult"]) != (c["nasym"], c["nzs"], c["neq"], c["au_mult"]):
        return False, (
            f"STM header differs: nasym={c['nasym']}, nzs={c['nzs']}, neq={c['neq']} "
            f"!= gold nasym={g['nasym']}, nzs={g['nzs']}, neq={g['neq']}"
        )
    if g["jq"] != c["jq"]:
        return False, "STM sparse structure 'jq' differs"
    top_ad = max((abs(x) for x in g["ad"] if x == x), default=0.0)
    top_au = max((abs(x) for x in g["au"] if x == x), default=0.0)
    top = max(top_ad, top_au)
    is_preiter_g = _stm_is_preiter_csr(g)
    ad_scale = top_ad if is_preiter_g else top
    for idx, (x, y) in enumerate(zip(g["ad"], c["ad"])):
        if not _close(x, y, ad_scale, ad_scale):
            return False, f"STM diagonal ad[{idx}] {y:.6g} vs gold {x:.6g} (max {ad_scale:.4g})"

    neq, nzs2, au_mult = g["neq"], g["nzs"][2], g["au_mult"]
    if _stm_is_csc(g):
        if g["icol"] != c["icol"]:
            return False, "STM sparse structure 'icol' differs"
        jq, icol = g["jq"], g["icol"]
        g_irow, c_irow = g["irow"], c["irow"]
        g_au, c_au = g["au"], c["au"]
        for col in range(neq):
            lo = jq[col] - 1
            hi = lo + icol[col]
            g_col: dict[int, tuple[float, ...]] = {}
            c_col: dict[int, tuple[float, ...]] = {}
            for k in range(lo, hi):
                gr = g_irow[k]
                g_col[gr] = (g_au[k], g_au[nzs2 + k]) if au_mult == 2 else (g_au[k],)
                cr = c_irow[k]
                if not (1 <= cr <= neq):
                    return False, f"STM sparse structure 'irow' out of range ({cr}) in column {col + 1}"
                if cr in c_col:
                    return False, f"STM sparse structure 'irow' has duplicate row {cr} in column {col + 1}"
                c_col[cr] = (c_au[k], c_au[nzs2 + k]) if au_mult == 2 else (c_au[k],)
            if g_col.keys() != c_col.keys():
                return False, f"STM sparse structure 'irow' differs in column {col + 1}"
            for row, gv in g_col.items():
                cv = c_col[row]
                for half_idx, (gx, cx) in enumerate(zip(gv, cv)):
                    if not _close(gx, cx, top, top):
                        half_tag = " (upper)" if half_idx == 1 else ""
                        return False, (
                            f"STM off-diagonal au(row={row}, col={col + 1}){half_tag} "
                            f"{cx:.6g} vs gold {gx:.6g} (max {top:.4g})"
                        )
        return True, "ok"

    if is_preiter_g:
        n_valid = min(neq, nzs2)
        if _stm_is_preiter_csr(c):
            if g["icol"] != c["icol"]:
                return False, "STM sparse structure 'icol' differs"
            if g["irow"][:n_valid] != c["irow"][:n_valid]:
                return False, "STM sparse structure 'irow' differs"
            for idx, (x, y) in enumerate(zip(g["au"], c["au"])):
                if not _close(x, y, top_au, top_au):
                    return False, f"STM off-diagonal au[{idx}] {y:.6g} vs gold {x:.6g} (max {top_au:.4g})"
            return True, "ok"
        if _stm_is_csc(c):
            # Clean-room rebuild saved a valid CSC matrix before preiter: transform it through the
            # exact preiter.c/rearrange.f/pcgsolver.c::Scaling CSR layout and compare every
            # deterministic CSR pointer, column index, and scaled off-diagonal/diagonal value.
            conv, conv_err = _stm_csc_to_preiter_csr(c)
            if conv is None:
                return False, conv_err or "STM CSC conversion failed"
            c_csr_irow, c_csr_icol, c_csr_au = conv
            if g["irow"][:n_valid] != c_csr_irow[:n_valid]:
                return False, "STM sparse structure 'irow' differs (converted CSC vs preiter CSR)"
            if g["icol"] != c_csr_icol:
                return False, "STM sparse structure 'icol' differs (converted CSC vs preiter CSR)"
            for idx, (x, y) in enumerate(zip(g["au"], c_csr_au)):
                if not _close(x, y, top_au, top_au):
                    return False, f"STM scaled CSR au[{idx}] {y:.6g} vs gold {x:.6g} (max {top_au:.4g})"
            return True, "ok"
        return False, "STM sparse structure 'irow' differs"

    for field in ("icol", "irow"):
        if g[field] != c[field]:
            return False, f"STM sparse structure '{field}' differs"
    for idx, (x, y) in enumerate(zip(g["au"], c["au"])):
        if not _close(x, y, top, top):
            return False, f"STM off-diagonal au[{idx}] {y:.6g} vs gold {x:.6g} (max {top:.4g})"
    return True, "ok"


def _compare_raw(name: str, gold: bytes, cand: bytes, kind: str = None):
    kind = kind or kind_of(name)
    if kind == "vtu":
        return compare_vtu(gold, cand)
    if kind == "mtx":
        return compare_mtx(gold, cand, name=name)
    if kind == "dof":
        return compare_dof(gold, cand, name=name)
    if kind == "stm":
        return compare_stm(gold, cand)
    gold_exact = None
    cand_exact = None
    if is_binary(gold):
        if kind != "frd":
            if name.endswith(_PRIVATE_BINARY_SUFFIXES):
                return True, "binary (not graded)"
            if gold == cand:
                return True, "ok"
            return False, f"binary content differs ({len(cand)} bytes vs gold {len(gold)} bytes)"
        gold_flags = _frd_flags(gold)
        gold, gold_exact = frd_binary_decode(gold)   # FrdError: the gold's file does not decode (a grader failure)
        if not is_binary(cand):
            return False, "written as text where the gold's .frd is binary"
        if _frd_flags(cand) != gold_flags:
            return False, "binary .frd blocks in another encoding (float/double) than the gold's"
        try:
            cand, cand_exact = frd_binary_decode(cand) if is_binary(cand) else (cand, None)
        except (FrdError, ValueError, OverflowError) as e:
            return False, f"binary .frd does not decode: {e}"
    if kind == "frd":
        return compare_frd(gold, cand, name=name, gold_exact=gold_exact, cand_exact=cand_exact)
    if kind == "ccx-stdout":
        return compare_ccx_stdout(gold, cand, name=name)
    return compare_text(gold, cand, name=name)


def compare(name: str, gold: bytes, cand: bytes, kind: str = None):
    """-> (ok, detail). Private binary files (.rout/.rin/.eig/.vwf) compare as ok; .frd, .vtu,
    .stm, .dof, .mtx and other binary/text outputs are decoded and compared."""
    ok, detail = _compare_raw(name, gold, cand, kind)
    return ok, _clip(detail)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gold", type=Path); ap.add_argument("cand", type=Path)
    ap.add_argument("--kind", choices=["frd", "text", "ccx-stdout", "vtu", "mtx", "dof", "stm"])
    a = ap.parse_args()
    ok, msg = compare(a.gold.name, a.gold.read_bytes(), a.cand.read_bytes(), a.kind)
    print("ok" if ok else f"DIFF: {msg}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
