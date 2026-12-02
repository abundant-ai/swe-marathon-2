"""Generates the cases: an input folder (a project, possibly with one file edited, or a library) and
one `kicad-cli` command to run in it.

    python3 cases.py OUT.jsonl [--demos DIR] [--templates DIR] [--qa DIR] [--qa-pcb DIR]
                               [--symbols DIR] [--footprints DIR] [--seeds N]

Each line: {"id", "family", "kind", "hidden", "project", "argv", "src"?, "flat"?, "stem"?,
"exclude"?, "keep"?, "copy"?, "patch"?}. The input folder is `src` copied (only its own files with `flat`,
only the files named after `stem` with `stem`), then the files of `copy` ({relative path: source
file}), then `patch` ({relative path: new text, or {"splice": [start, end, text]} to replace that span of the
file's text}). Of `src`, only the files kicad-cli reads are kept (record.INPUT_KEEP); with
"keep": "models" also 3D models, with "keep": "all" every file (legacy projects).

Visible cases use inputs the agent has: the demo projects, the stock symbol and footprint
libraries, usage errors and --help. Hidden cases use inputs it never sees: edited files, the
template projects (left out of its image), the schematics and boards of KiCad's own QA suite
(qa/data/eeschema and qa/data/pcbnew at the 10.0.8 tag), edited library copies and jobsets.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
from pathlib import Path

rng = random.Random(20261125)
MAX_BOARD = (
    5_000_000  # bytes; larger boards (two demos) take minutes to hours per command
)


# ---------- s-expression edits ----------
def top_items(text, depth_of=2):
    """(head, start, end) for each child of the root list (depth 2), or of depth `depth_of`."""
    items, depth, i, n, start, in_str = [], 0, 0, len(text), None, False
    while i < n:
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
            if depth == depth_of:
                start = i
        elif c == ")":
            if depth == depth_of:
                m = re.match(r"\(([A-Za-z_0-9]+)", text[start : start + 40])
                items.append((m.group(1) if m else "", start, i + 1))
            depth -= 1
        i += 1
    return items


def pick(text, heads, where=None):
    c = [
        it
        for it in top_items(text)
        if it[0] in heads and (where is None or where(text[it[1] : it[2]]))
    ]
    return rng.choice(c) if c else None


def m_delete(heads, where=None):
    def f(t):
        it = pick(t, heads, where)
        return None if not it else t[: it[1]] + t[it[2] :]

    return f


def m_sub(heads, pattern, repl, where=None):
    """Replaces the first match of `pattern` in one random top-level item with a head in `heads`."""

    def f(t):
        it = pick(
            t, heads, lambda s: re.search(pattern, s) and (where is None or where(s))
        )
        if not it:
            return None
        s = t[it[1] : it[2]]
        s2 = re.sub(pattern, repl, s, count=1)
        return None if s2 == s else t[: it[1]] + s2 + t[it[2] :]

    return f


def shift(dx, dy=0.0):
    return lambda m: (
        f"(at {_num(float(m.group(1)) + dx)} {_num(float(m.group(2)) + dy)}{m.group(3)}"
    )


def _num(x):
    return (f"{x:.4f}").rstrip("0").rstrip(".")


def m_symbol_prop(prop, newval):
    return m_sub(
        {"symbol"},
        rf'\(property "{prop}" "[^"]*"',
        f'(property "{prop}" "{newval}"',
    )


def m_dup_ref(t):
    syms = [it for it in top_items(t) if it[0] == "symbol"]
    refs = [re.search(r'\(property "Reference" "([^"]*)"', t[a:b]) for _, a, b in syms]
    pairs = [
        (s, r.group(1))
        for s, r in zip(syms, refs)
        if r and not r.group(1).startswith("#")
    ]
    if len(pairs) < 2:
        return None
    (_, a, b), _ = rng.choice(pairs)
    _, ref = rng.choice(pairs)
    s = t[a:b]
    s2 = re.sub(
        r'\(property "Reference" "[^"]*"',
        f'(property "Reference" "{ref}"',
        s,
        count=1,
    )
    s2 = re.sub(r'\(reference "[^"]*"\)', f'(reference "{ref}")', s2)
    return t[:a] + s2 + t[b:]


def m_rename_label(t):
    it = pick(t, {"label", "global_label", "hierarchical_label"})
    if not it:
        return None
    s = t[it[1] : it[2]]
    s2 = re.sub(
        r'^\((\w+) "([^"]*)"',
        lambda m: f'({m.group(1)} "{m.group(2)}_X"',
        s,
        count=1,
    )
    return t[: it[1]] + s2 + t[it[2] :]


def m_add_field(t):
    it = pick(t, {"symbol"})
    if not it:
        return None
    s = t[it[1] : it[2]]
    m = re.search(r'\(property "Value" "[^"]*"', s)
    if not m:
        return None
    s2 = (
        s[: m.start()]
        + f'(property "MPN" "PN-{rng.randint(100, 999)}" (at 0 0 0) (hide yes))\n\t\t'
        + s[m.start() :]
    )
    return t[: it[1]] + s2 + t[it[2] :]


def m_truncate(t):
    return t[: len(t) * 2 // 3]


def _uuid():
    return f"{rng.getrandbits(32):08x}-{rng.getrandbits(16):04x}-4{rng.getrandbits(12):03x}-8{rng.getrandbits(12):03x}-{rng.getrandbits(48):012x}"


def _near(t, heads):
    """A point near a random item with one of `heads`, so added items land on the drawing."""
    it = pick(t, heads, lambda s: re.search(AT, s))
    if not it:
        return None
    m = re.search(AT, t[it[1] : it[2]])
    return float(m.group(1)) + 5.08, float(m.group(2)) + 5.08


def _append(t, item):
    """`t` with `item` added to the root list, before the trailing sections KiCad writes last."""
    tails = [
        m.start()
        for m in re.finditer(
            r"\n\t\((sheet_instances|symbol_instances|embedded_fonts|embedded_files)\b",
            t,
        )
    ]
    end = min(tails) if tails else t.rstrip().rfind(")")
    return (
        None
        if end < 0
        else t[:end].rstrip() + "\n\t" + item + "\n" + t[end:].lstrip("\n")
    )


# Text expressions (@{...}) and variables, with the deterministic functions only (no dates, random
# numbers or version-control lookups).
EXPR = (
    '@{upper(\\"kicad\\")} @{round(3.14159, 2)} @{1 + 2 * 3} @{if(2 > 1, \\"yes\\", \\"no\\")} '
    '@{max(1, 5, 3)} @{fixed(2.5, 3)} @{sqrt(16) + pow(2, 3)} @{concat(\\"a\\", \\"b\\")} '
    '@{beforefirst(\\"x.y.z\\", \\".\\")} ${TITLE} ${REVISION} @{${#} * 10}'
)


def m_text_expr(t):
    p = _near(t, {"symbol", "label", "text"})
    if not p:
        return None
    return _append(
        t,
        '(text "{}" (exclude_from_sim no) (at {} {} 0) (effects (font (size 1.27 1.27)) '
        '(justify left bottom)) (uuid "{}"))'.format(
            EXPR.replace("\\\\", "\\"), _num(p[0]), _num(p[1]), _uuid()
        ),
    )


def m_graphics(t):
    p = _near(t, {"symbol", "wire", "label"})
    if not p:
        return None
    x, y = p
    st = "(stroke (width 0.254) (type default)) (fill (type none))"
    items = [
        f'(circle (center {_num(x)} {_num(y)}) (radius 3.81) {st} (uuid "{_uuid()}"))',
        f'(arc (start {_num(x + 7.62)} {_num(y)}) (mid {_num(x + 10.16)} {_num(y - 2.54)}) (end {_num(x + 12.7)} {_num(y)}) {st} (uuid "{_uuid()}"))',
        f'(bezier (pts (xy {_num(x)} {_num(y + 7.62)}) (xy {_num(x + 2.54)} {_num(y + 2.54)}) (xy {_num(x + 7.62)} {_num(y + 12.7)}) (xy {_num(x + 10.16)} {_num(y + 7.62)})) {st} (uuid "{_uuid()}"))',
    ]
    for it in items:
        t = _append(t, it)
    return t


def m_pcb_text_expr(t):
    p = _near(t, {"footprint"})
    if not p:
        return None
    return _append(
        t,
        '(gr_text "{}" (at {} {} 0) (layer "F.SilkS") (uuid "{}") (effects (font (size 1 1) '
        "(thickness 0.15)) (justify left bottom)))".format(
            EXPR.replace("\\\\", "\\"), _num(p[0]), _num(p[1]), _uuid()
        ),
    )


AT = r"\(at ([-\d.]+) ([-\d.]+)( [-\d.]+)?"

SCH_MUTATIONS = {
    "del_wire": m_delete({"wire"}),
    "del_no_connect": m_delete({"no_connect"}),
    "del_label": m_delete({"label", "global_label", "hierarchical_label"}),
    "del_symbol": m_delete({"symbol"}),
    "value": m_symbol_prop("Value", "4k7"),
    "footprint": m_symbol_prop("Footprint", "Resistor_SMD:R_0603_1608Metric"),
    "dup_ref": m_dup_ref,
    "move_symbol": m_sub({"symbol"}, AT, shift(5.08)),
    "rename_label": m_rename_label,
    "dnp": m_sub({"symbol"}, r"\(dnp no\)", "(dnp yes)"),
    "add_field": m_add_field,
    "in_bom": m_sub({"symbol"}, r"\(in_bom yes\)", "(in_bom no)"),
    "datasheet": m_symbol_prop("Datasheet", "https://example.com/ds.pdf"),
    "text_expr": m_text_expr,
    "value_expr": m_symbol_prop("Value", "@{round(2.2 * 2, 1)}k"),
    "graphics": m_graphics,
    "truncate": m_truncate,
}


def m_fp_dup_ref(t):
    fps = [it for it in top_items(t) if it[0] == "footprint"]
    refs = [re.search(r'\(property "Reference" "([^"]*)"', t[a:b]) for _, a, b in fps]
    pairs = [(f, r.group(1)) for f, r in zip(fps, refs) if r]
    if len(pairs) < 2:
        return None
    (_, a, b), _ = rng.choice(pairs)
    _, ref = rng.choice(pairs)
    s = t[a:b]
    s2 = re.sub(
        r'\(property "Reference" "[^"]*"',
        f'(property "Reference" "{ref}"',
        s,
        count=1,
    )
    return None if s2 == s else t[:a] + s2 + t[b:]


def m_rotate_fp(t):
    def r(m):
        ang = (float(m.group(3) or 0) + 90) % 360
        return f"(at {m.group(1)} {m.group(2)} {_num(ang)}"

    return m_sub({"footprint"}, AT, r)(t)


def on_edge(s):
    return '(layer "Edge.Cuts")' in s


def m_pro_rule(key, value):
    """Sets a design rule of the project file (JSON): board.design_settings.rules[key]."""

    def f(t):
        try:
            j = json.loads(t)
            rules = j["board"]["design_settings"]["rules"]
        except (ValueError, KeyError, TypeError):
            return None
        if key not in rules or rules[key] == value:
            return None
        rules[key] = value
        return json.dumps(j, indent=2) + "\n"

    return f


# Board edits; "pro:" ones edit the project file instead of the board.
PCB_MUTATIONS = {
    "del_segment": m_delete({"segment", "arc"}),
    "del_via": m_delete({"via"}),
    "del_footprint": m_delete({"footprint"}),
    "del_zone": m_delete({"zone"}),
    "del_edge": m_delete(
        {"gr_line", "gr_arc", "gr_rect", "gr_circle", "gr_poly"}, on_edge
    ),
    "move_footprint": m_sub({"footprint"}, AT, shift(1.27)),
    "rotate_footprint": m_rotate_fp,
    "move_via": m_sub({"via"}, AT, shift(0.35)),
    "move_segment": m_sub(
        {"segment"},
        r"\(start ([-\d.]+) ([-\d.]+)\)",
        lambda m: f"(start {_num(float(m.group(1)) + 0.4)} {m.group(2)})",
    ),
    "track_width": m_sub({"segment"}, r"\(width [\d.]+\)", "(width 0.05)"),
    "fp_value": m_sub(
        {"footprint"}, r'\(property "Value" "[^"]*"', '(property "Value" "4k7"'
    ),
    "fp_dup_ref": m_fp_dup_ref,
    "fp_dnp": m_sub({"footprint"}, r"\(attr (smd|through_hole)", r"(attr \1 dnp"),
    "text_expr": m_pcb_text_expr,
    "truncate": m_truncate,
    "pro:clearance": m_pro_rule("min_clearance", 0.5),
    "pro:track_width": m_pro_rule("min_track_width", 0.4),
    "pro:hole": m_pro_rule("min_through_hole_diameter", 0.8),
}


# Library edits: a symbol (in a .kicad_sym) or a footprint (a .kicad_mod).
def in_symbol(name, edit):
    """Applies `edit` to the text of the top-level symbol `name` of a symbol library."""

    def f(t):
        for head, a, b in top_items(t):
            if head == "symbol" and t[a:b].startswith(f'(symbol "{name}"'):
                s2 = edit(t[a:b])
                return None if not s2 or s2 == t[a:b] else t[:a] + s2 + t[b:]
        return None

    return f


def sub_one(pattern, repl):
    def f(s):
        ms = list(re.finditer(pattern, s))
        if not ms:
            return None
        m = rng.choice(ms)
        r = repl(m) if callable(repl) else m.expand(repl)
        return s[: m.start()] + r + s[m.end() :]

    return f


def _delete_one(s, items):
    """s without one of the items (name, start, end), picked at random; None if there are none."""
    if not items:
        return None
    _, a, b = rng.sample(items, 1)[0][:3]
    return s[:a] + s[b:]


SYM_EDITS = {
    "pin_move": sub_one(
        r"(\(pin \w+ \w+\s+)\(at ([-\d.]+) ([-\d.]+)",
        lambda m: f"{m.group(1)}(at {_num(float(m.group(2)) + 2.54)} {m.group(3)}",
    ),
    "pin_name": sub_one(r'\(name "([^"]*)"', r'(name "\1_X"'),
    "pin_type": sub_one(
        r"\(pin (input|output|passive|bidirectional|power_in) ", "(pin tri_state "
    ),
    "pin_delete": lambda s: _delete_one(
        s, [it for it in top_items(s, 2) + top_items(s, 3) if it[0] == "pin"]
    ),
    "value": sub_one(r'\(property "Value" "[^"]*"', '(property "Value" "Edited"'),
}

FP_EDITS = {
    "pad_move": sub_one(
        r"(\(pad \"[^\"]*\" \w+ \w+\s+)\(at ([-\d.]+) ([-\d.]+)",
        lambda m: f"{m.group(1)}(at {_num(float(m.group(2)) + 0.5)} {m.group(3)}",
    ),
    "pad_size": sub_one(
        r"\(size ([\d.]+) ([\d.]+)\)",
        lambda m: f"(size {_num(float(m.group(1)) * 1.5)} {m.group(2)})",
    ),
    "pad_number": sub_one(
        r'\(pad "(\d+)"', lambda m: f'(pad "{int(m.group(1)) + 100}"'
    ),
    "pad_delete": lambda s: _delete_one(
        s, [it for it in top_items(s) if it[0] == "pad"]
    ),
    "silk_line": lambda s: (
        s.rstrip()[:-1]
        + '\t(fp_line (start -2 -2) (end 2 2) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))\n)\n'
    ),
    "value": sub_one(r'\(property "Value" "[^"]*"', '(property "Value" "Edited"'),
}


# ---------- commands ----------
# Schematic commands (the argument is the top sheet).
CORE = [
    ("erc", ["sch", "erc", "--format", "json", "-o", "out/erc.json"]),
    ("erc", ["sch", "erc", "-o", "out/erc.rpt"]),
    ("netlist", ["sch", "export", "netlist", "-o", "out/net.net"]),
    ("bom", ["sch", "export", "bom", "-o", "out/bom.csv"]),
    ("sch-svg", ["sch", "export", "svg", "-o", "out/svg"]),
    ("sch-pdf", ["sch", "export", "pdf", "-o", "out/sch.pdf"]),
    ("sch-dxf", ["sch", "export", "dxf", "-o", "out/dxf"]),
    ("sch-ps", ["sch", "export", "ps", "-o", "out/ps"]),
    ("sch-upgrade", ["sch", "upgrade", "--force"]),
]
BOM_FIELDS = [
    "sch",
    "export",
    "bom",
    "--fields",
    "Reference,Value,Footprint,Datasheet,MPN,${QUANTITY},${DNP}",
    "--labels",
    "Ref,Val,FP,DS,MPN,Qty,DNP",
    "--group-by",
    "Value,Footprint",
    "-o",
    "out/bom.csv",
]
VARIANTS = [
    ("netlist", ["sch", "export", "netlist", "--format", f, "-o", "out/net." + f])
    for f in [
        "kicadxml",
        "cadstar",
        "orcadpcb2",
        "spice",
        "spicemodel",
        "pads",
        "allegro",
    ]
] + [
    (
        "erc",
        [
            "sch",
            "erc",
            "--format",
            "json",
            "--units",
            "mils",
            "--severity-all",
            "-o",
            "out/erc.json",
        ],
    ),
    (
        "erc",
        ["sch", "erc", "--format", "json", "--severity-warning", "-o", "out/erc.json"],
    ),
    (
        "erc",
        [
            "sch",
            "erc",
            "--units",
            "in",
            "--severity-error",
            "--exit-code-violations",
            "-o",
            "out/erc.rpt",
        ],
    ),
    (
        "erc",
        [
            "sch",
            "erc",
            "--format",
            "json",
            "-D",
            "VAR1=pilot",
            "--severity-exclusions",
            "-o",
            "out/erc.json",
        ],
    ),
    (
        "bom",
        [
            "sch",
            "export",
            "bom",
            "--group-by",
            "Value",
            "--ref-range-delimiter",
            "",
            "-o",
            "out/bom.csv",
        ],
    ),
    (
        "bom",
        [
            "sch",
            "export",
            "bom",
            "--fields",
            "Reference,Value,${QUANTITY},Datasheet",
            "--labels",
            "R,V,Q,D",
            "--sort-field",
            "Value",
            "--field-delimiter",
            ";",
            "--string-delimiter",
            "'",
            "-o",
            "out/bom.csv",
        ],
    ),
    (
        "bom",
        [
            "sch",
            "export",
            "bom",
            "--exclude-dnp",
            "--filter",
            "R",
            "--ref-delimiter",
            " ",
            "-o",
            "out/bom.csv",
        ],
    ),
    ("bom", BOM_FIELDS),
    ("sch-svg", ["sch", "export", "svg", "-b", "-e", "-o", "out/svg"]),
    (
        "sch-svg",
        [
            "sch",
            "export",
            "svg",
            "-n",
            "--pages",
            "1",
            "--draw-hop-over",
            "-o",
            "out/svg",
        ],
    ),
    ("sch-svg", ["sch", "export", "svg", "-D", "TITLE=Pilot", "-o", "out/svg"]),
    (
        "sch-pdf",
        ["sch", "export", "pdf", "-b", "--exclude-pdf-metadata", "-o", "out/sch.pdf"],
    ),
    (
        "sch-pdf",
        ["sch", "export", "pdf", "-e", "--pages", "1", "-n", "-o", "out/sch.pdf"],
    ),
    ("sch-dxf", ["sch", "export", "dxf", "-e", "--pages", "1", "-o", "out/dxf"]),
    ("sch-dxf", ["sch", "export", "dxf", "-b", "-o", "out/dxf"]),
    ("sch-ps", ["sch", "export", "ps", "-b", "-e", "-o", "out/ps"]),
    ("sch-upgrade", ["sch", "upgrade"]),
]
# Commands run on every edited schematic: those whose output depends on its content.
ON_EDITS = [CORE[0], CORE[1], CORE[2], CORE[3], VARIANTS[0], VARIANTS[7], VARIANTS[14]]
# Plots of edits that change the drawing, on the first seed only (plots are large).
PLOT_EDITS = {
    "move_symbol",
    "value",
    "del_wire",
    "rename_label",
    "del_symbol",
    "dup_ref",
    "text_expr",
    "value_expr",
    "graphics",
}
PLOTS = [CORE[4], CORE[5], CORE[6], CORE[7]]
# On KiCad's QA schematics: the default commands, every netlist format and a full ERC.
ON_QA = CORE + VARIANTS[0:8]
# Files left out of QA projects: expected outputs of KiCad's own tests, and formats other than
# KiCad's s-expression files (legacy .sch, Altium, Python), which nothing the agent sees uses.
QA_EXCLUDE = r"\.(net|spice|cir|txt|py|sch|lib|dcm|pro|SchDoc|kicad_sch-bak|ibs)$"

# Options the variants above leave out, run on every project or board: colour themes, a drawing
# sheet given on the command line (copied into the project as sheet.kicad_wks), the default
# font, text variables, DNP and fab-layer drawing options, zone refills, compression. KiCad's
# built-in colour themes are _builtin_default and _builtin_classic.
LAYERS = "F.Cu,B.Cu,F.Silkscreen,F.Mask,Edge.Cuts"
SHEET = "sheet.kicad_wks"
SHEET_SRC = (
    "/usr/share/kicad/template/A3_ISO5457-1999_ISO7200-2004-compact_DE.kicad_wks"
)
# A drawing sheet with two embedded bitmaps (KiCad's QA sheet custom_ds plus a small PNG), since
# no stock or demo sheet has one.
LOGO = "logo.kicad_wks"
LOGO_SRC = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "logo_sheet.kicad_wks"
)
SHEETS = {SHEET: SHEET_SRC, LOGO: LOGO_SRC}


def sheet_copy(argv):
    """The drawing sheets an argument list names, to copy into the project."""
    c = {n: src for n, src in SHEETS.items() if n in argv}
    return {"copy": c} if c else {}


TH = ["-t", "_builtin_classic"]
OPTS = [
    (
        "sch-svg",
        ["sch", "export", "svg", *TH, "--drawing-sheet", SHEET, "-o", "out/svg"],
    ),
    (
        "sch-svg",
        [
            "sch",
            "export",
            "svg",
            "--default-font",
            "DejaVu Sans",
            "--draw-hop-over",
            "-o",
            "out/svg",
        ],
    ),
    (
        "sch-pdf",
        [
            "sch",
            "export",
            "pdf",
            *TH,
            "--exclude-pdf-property-popups",
            "--exclude-pdf-hierarchical-links",
            "-D",
            "TITLE=Pilot",
            "-o",
            "out/sch.pdf",
        ],
    ),
    (
        "sch-pdf",
        [
            "sch",
            "export",
            "pdf",
            "--drawing-sheet",
            SHEET,
            "--draw-hop-over",
            "--default-font",
            "DejaVu Sans",
            "-o",
            "out/sch.pdf",
        ],
    ),
    (
        "sch-dxf",
        [
            "sch",
            "export",
            "dxf",
            *TH,
            "--draw-hop-over",
            "--default-font",
            "DejaVu Serif",
            "-D",
            "TITLE=Pilot",
            "--drawing-sheet",
            SHEET,
            "-o",
            "out/dxf",
        ],
    ),
    (
        "sch-ps",
        [
            "sch",
            "export",
            "ps",
            "--pages",
            "1",
            "-n",
            *TH,
            "--drawing-sheet",
            SHEET,
            "-D",
            "TITLE=Pilot",
            "--draw-hop-over",
            "--default-font",
            "DejaVu Sans",
            "-o",
            "out/ps",
        ],
    ),
    ("sch-pdf", ["sch", "export", "pdf", "--drawing-sheet", LOGO, "-o", "out/sch.pdf"]),
    ("sch-svg", ["sch", "export", "svg", "--drawing-sheet", LOGO, "-o", "out/svg"]),
    ("bom", ["sch", "export", "bom", "--format-preset", "CSV", "-o", "out/bom.csv"]),
    (
        "bom",
        [
            "sch",
            "export",
            "bom",
            "--keep-tabs",
            "--keep-line-breaks",
            "--include-excluded-from-bom",
            "--fields",
            "Reference,Value,Footprint,${DNP},${EXCLUDE_FROM_BOM}",
            "-o",
            "out/bom.csv",
        ],
    ),
]
LAYERS_FAB = "F.Fab,B.Fab,F.Silkscreen,Edge.Cuts"
PCB_OPTS = [
    (
        "gerber",
        ["pcb", "export", "gerbers", "--board-plot-params", "-o", "out/gerber/"],
    ),
    (
        "gerber",
        [
            "pcb",
            "export",
            "gerbers",
            "-l",
            "F.Fab,B.Fab,F.Silkscreen",
            "--hdnp",
            "--sdnp",
            "--ibt",
            "--drawing-sheet",
            SHEET,
            "-D",
            "TITLE=Pilot",
            "--check-zones",
            "-o",
            "out/gerber/",
        ],
    ),
    ("gerber", ["pcb", "export", "gerber", "-l", "F.Cu", "-o", "out/f_cu.gbr"]),
    (
        "gerber",
        [
            "pcb",
            "export",
            "gerber",
            "-l",
            "B.Cu,Edge.Cuts",
            "--no-x2",
            "--precision",
            "5",
            "-o",
            "out/b_cu.gbr",
        ],
    ),
    (
        "pcb-pdf",
        [
            "pcb",
            "export",
            "pdf",
            "-l",
            "F.Cu,Edge.Cuts",
            "--mode-single",
            "--ibt",
            "--drawing-sheet",
            LOGO,
            "-o",
            "out/board.pdf",
        ],
    ),
    (
        "drill",
        [
            "pcb",
            "export",
            "drill",
            "--format",
            "gerber",
            "--gerber-precision",
            "5",
            "-o",
            "out/drill/",
        ],
    ),
    ("drc", ["pcb", "drc", "--refill-zones", "--save-board", "-o", "out/drc.rpt"]),
    (
        "ipc2581",
        [
            "pcb",
            "export",
            "ipc2581",
            "--compress",
            "--bom-col-int-id",
            "Reference",
            "--bom-col-dist-pn",
            "MPN",
            "-D",
            "TITLE=Pilot",
            "--drawing-sheet",
            SHEET,
            "-o",
            "out/board.xml",
        ],
    ),
    ("odb", ["pcb", "export", "odb", "--compression", "none", "-o", "out/odb"]),
    (
        "odb",
        [
            "pcb",
            "export",
            "odb",
            "--compression",
            "tgz",
            "--check-zones",
            "-D",
            "TITLE=Pilot",
            "--drawing-sheet",
            SHEET,
            "-o",
            "out/odb.tgz",
        ],
    ),
    ("gencad", ["pcb", "export", "gencad", "-D", "VAR1=pilot", "-o", "out/board.cad"]),
    (
        "pcb-svg",
        [
            "pcb",
            "export",
            "svg",
            "-l",
            LAYERS,
            "--mode-single",
            *TH,
            "--cdnp",
            "--sp",
            "--subtract-soldermask",
            "--drawing-sheet",
            SHEET,
            "--check-zones",
            "-D",
            "TITLE=Pilot",
            "-o",
            "out/board.svg",
        ],
    ),
    (
        "pcb-svg",
        [
            "pcb",
            "export",
            "svg",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "--hdnp",
            "--sdnp",
            "-n",
            "--drill-shape-opt",
            "0",
            "-o",
            "out/board.svg",
        ],
    ),
    (
        "pcb-pdf",
        [
            "pcb",
            "export",
            "pdf",
            "-l",
            LAYERS,
            "--mode-single",
            "--bg-color",
            "#102030",
            "--no-property-popups",
            *TH,
            "--drill-shape-opt",
            "1",
            "--cl",
            "Edge.Cuts",
            "-o",
            "out/board.pdf",
        ],
    ),
    (
        "pcb-pdf",
        [
            "pcb",
            "export",
            "pdf",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "--cdnp",
            "--sdnp",
            "--subtract-soldermask",
            "-n",
            "--drawing-sheet",
            SHEET,
            "--check-zones",
            "-D",
            "TITLE=Pilot",
            "-o",
            "out/board.pdf",
        ],
    ),
    (
        "pcb-dxf",
        [
            "pcb",
            "export",
            "dxf",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "--erd",
            "--ev",
            "--sp",
            "--cdnp",
            "--hdnp",
            "--subtract-soldermask",
            "--scale",
            "2",
            "--drill-shape-opt",
            "2",
            "--cl",
            "Edge.Cuts",
            "-o",
            "out/board.dxf",
        ],
    ),
    (
        "pcb-dxf",
        [
            "pcb",
            "export",
            "dxf",
            "-l",
            "F.Fab,Edge.Cuts",
            "--mode-single",
            "--sdnp",
            "--ibt",
            "--drawing-sheet",
            SHEET,
            "--check-zones",
            "-D",
            "TITLE=Pilot",
            "-o",
            "out/board.dxf",
        ],
    ),
    (
        "pcb-ps",
        [
            "pcb",
            "export",
            "ps",
            "-l",
            "F.Cu,B.Cu",
            "--mode-single",
            "-m",
            "-Y",
            "0.98",
            "--scale",
            "1.5",
            *TH,
            "--drill-shape-opt",
            "2",
            "--cl",
            "Edge.Cuts",
            "-o",
            "out/board.ps",
        ],
    ),
    (
        "pcb-ps",
        [
            "pcb",
            "export",
            "ps",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "--erd",
            "--ev",
            "--ibt",
            "--sp",
            "--hdnp",
            "--sdnp",
            "--cdnp",
            "--subtract-soldermask",
            "-n",
            "--drawing-sheet",
            SHEET,
            "-D",
            "TITLE=Pilot",
            "--check-zones",
            "-o",
            "out/board.ps",
        ],
    ),
]
# Design variants (new in KiCad 10): KiCad's two QA projects that define them, with each variant.
VARIANT_PROJECTS = [
    ("eeschema", "variants", "variants", ["Variant 1", "Variant2"]),
    ("pcbnew", "variant_test", "variant_test", ["Variant A"]),
]
VARIANT_SCH = [
    ("netlist", ["sch", "export", "netlist", "-o", "out/net.net"]),
    (
        "netlist",
        ["sch", "export", "netlist", "--format", "kicadxml", "-o", "out/net.kicadxml"],
    ),
    ("bom", ["sch", "export", "bom", "-o", "out/bom.csv"]),
    ("bom", BOM_FIELDS),
    ("sch-svg", ["sch", "export", "svg", "-o", "out/svg"]),
    ("sch-pdf", ["sch", "export", "pdf", "-o", "out/sch.pdf"]),
    ("sch-dxf", ["sch", "export", "dxf", "-o", "out/dxf"]),
    ("sch-ps", ["sch", "export", "ps", "-o", "out/ps"]),
]
VARIANT_PCB = [
    ("pos", ["pcb", "export", "pos", "--format", "csv", "-o", "out/pos.csv"]),
    ("gerber", ["pcb", "export", "gerbers", "-o", "out/gerber/"]),
    ("ipc2581", ["pcb", "export", "ipc2581", "-o", "out/board.xml"]),
    ("odb", ["pcb", "export", "odb", "-o", "out/odb.zip"]),
    (
        "pcb-svg",
        [
            "pcb",
            "export",
            "svg",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "-o",
            "out/board.svg",
        ],
    ),
    (
        "pcb-pdf",
        [
            "pcb",
            "export",
            "pdf",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "-o",
            "out/board.pdf",
        ],
    ),
    (
        "pcb-dxf",
        [
            "pcb",
            "export",
            "dxf",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "-o",
            "out/board.dxf",
        ],
    ),
    (
        "pcb-ps",
        [
            "pcb",
            "export",
            "ps",
            "-l",
            LAYERS_FAB,
            "--mode-single",
            "-o",
            "out/board.ps",
        ],
    ),
]

# Board commands (the argument is the board).
PCB_CORE = [
    ("drc", ["pcb", "drc", "--format", "json", "-o", "out/drc.json"]),
    ("drc", ["pcb", "drc", "-o", "out/drc.rpt"]),
    ("gerber", ["pcb", "export", "gerbers", "-o", "out/gerber/"]),
    ("drill", ["pcb", "export", "drill", "-o", "out/drill/"]),
    ("pos", ["pcb", "export", "pos", "--format", "csv", "-o", "out/pos.csv"]),
    ("pos", ["pcb", "export", "pos", "-o", "out/pos.txt"]),
    ("ipc2581", ["pcb", "export", "ipc2581", "-o", "out/board.xml"]),
    ("ipcd356", ["pcb", "export", "ipcd356", "-o", "out/board.d356"]),
    ("odb", ["pcb", "export", "odb", "-o", "out/odb.zip"]),
    ("pcb-stats", ["pcb", "export", "stats", "-o", "out/stats.txt"]),
    ("gencad", ["pcb", "export", "gencad", "-o", "out/board.cad"]),
    (
        "pcb-svg",
        ["pcb", "export", "svg", "-l", LAYERS, "--mode-single", "-o", "out/board.svg"],
    ),
    (
        "pcb-pdf",
        ["pcb", "export", "pdf", "-l", LAYERS, "--mode-single", "-o", "out/board.pdf"],
    ),
    (
        "pcb-dxf",
        [
            "pcb",
            "export",
            "dxf",
            "-l",
            "F.Cu,Edge.Cuts",
            "--mode-single",
            "-o",
            "out/board.dxf",
        ],
    ),
    (
        "pcb-ps",
        [
            "pcb",
            "export",
            "ps",
            "-l",
            "F.Cu,Edge.Cuts",
            "--mode-single",
            "-o",
            "out/board.ps",
        ],
    ),
    ("pcb-upgrade", ["pcb", "upgrade", "--force"]),
]
PCB_VARIANTS = [
    (
        "drc",
        [
            "pcb",
            "drc",
            "--format",
            "json",
            "--schematic-parity",
            "--severity-all",
            "-o",
            "out/drc.json",
        ],
    ),
    (
        "drc",
        [
            "pcb",
            "drc",
            "--format",
            "json",
            "--units",
            "mils",
            "--all-track-errors",
            "--severity-warning",
            "-o",
            "out/drc.json",
        ],
    ),
    (
        "drc",
        [
            "pcb",
            "drc",
            "--units",
            "in",
            "--severity-error",
            "--exit-code-violations",
            "-o",
            "out/drc.rpt",
        ],
    ),
    (
        "drc",
        [
            "pcb",
            "drc",
            "--format",
            "json",
            "--severity-exclusions",
            "-D",
            "VAR1=pilot",
            "-o",
            "out/drc.json",
        ],
    ),
    ("drc", ["pcb", "drc", "--format", "json", "--refill-zones", "-o", "out/drc.json"]),
    (
        "gerber",
        [
            "pcb",
            "export",
            "gerbers",
            "--no-x2",
            "--no-netlist",
            "--precision",
            "5",
            "-o",
            "out/gerber/",
        ],
    ),
    (
        "gerber",
        [
            "pcb",
            "export",
            "gerbers",
            "-l",
            "F.Cu,B.Cu,Edge.Cuts",
            "--no-protel-ext",
            "--use-drill-file-origin",
            "-o",
            "out/gerber/",
        ],
    ),
    (
        "gerber",
        [
            "pcb",
            "export",
            "gerbers",
            "-l",
            "F.Silkscreen,F.Fab,B.Fab",
            "--erd",
            "--ev",
            "--sp",
            "--cdnp",
            "--subtract-soldermask",
            "-o",
            "out/gerber/",
        ],
    ),
    (
        "gerber",
        [
            "pcb",
            "export",
            "gerbers",
            "-l",
            "F.Cu",
            "--cl",
            "Edge.Cuts",
            "--disable-aperture-macros",
            "--ibt",
            "-o",
            "out/gerber/",
        ],
    ),
    (
        "drill",
        [
            "pcb",
            "export",
            "drill",
            "--format",
            "gerber",
            "--generate-map",
            "--map-format",
            "gerberx2",
            "-o",
            "out/drill/",
        ],
    ),
    (
        "drill",
        [
            "pcb",
            "export",
            "drill",
            "-u",
            "in",
            "--excellon-zeros-format",
            "suppressleading",
            "--excellon-separate-th",
            "--generate-report",
            "--report-path",
            "out/drill/report.txt",
            "-o",
            "out/drill/",
        ],
    ),
    (
        "drill",
        [
            "pcb",
            "export",
            "drill",
            "--excellon-oval-format",
            "route",
            "--excellon-mirror-y",
            "--excellon-min-header",
            "--drill-origin",
            "plot",
            "-o",
            "out/drill/",
        ],
    ),
    (
        "drill",
        [
            "pcb",
            "export",
            "drill",
            "--generate-map",
            "--map-format",
            "svg",
            "-o",
            "out/drill/",
        ],
    ),
    (
        "drill",
        [
            "pcb",
            "export",
            "drill",
            "--generate-map",
            "--map-format",
            "pdf",
            "--generate-tenting",
            "-o",
            "out/drill/",
        ],
    ),
    (
        "pos",
        [
            "pcb",
            "export",
            "pos",
            "--format",
            "csv",
            "--side",
            "front",
            "--units",
            "mm",
            "-o",
            "out/pos.csv",
        ],
    ),
    (
        "pos",
        [
            "pcb",
            "export",
            "pos",
            "--side",
            "back",
            "--bottom-negate-x",
            "--smd-only",
            "-o",
            "out/pos.txt",
        ],
    ),
    (
        "pos",
        [
            "pcb",
            "export",
            "pos",
            "--format",
            "csv",
            "--exclude-fp-th",
            "--exclude-dnp",
            "--use-drill-file-origin",
            "-o",
            "out/pos.csv",
        ],
    ),
    (
        "pos",
        [
            "pcb",
            "export",
            "pos",
            "--format",
            "gerber",
            "--side",
            "front",
            "--gerber-board-edge",
            "-o",
            "out/pos.gbr",
        ],
    ),
    (
        "ipc2581",
        [
            "pcb",
            "export",
            "ipc2581",
            "--version",
            "B",
            "--units",
            "inch",
            "--precision",
            "3",
            "-o",
            "out/board.xml",
        ],
    ),
    (
        "ipc2581",
        [
            "pcb",
            "export",
            "ipc2581",
            "--bom-col-mfg-pn",
            "MPN",
            "--bom-col-mfg",
            "Manufacturer",
            "--bom-col-dist",
            "Mouser",
            "--bom-rev",
            "B",
            "-o",
            "out/board.xml",
        ],
    ),
    (
        "odb",
        [
            "pcb",
            "export",
            "odb",
            "--precision",
            "4",
            "--units",
            "inch",
            "-o",
            "out/odb.zip",
        ],
    ),
    (
        "pcb-stats",
        ["pcb", "export", "stats", "--format", "json", "-o", "out/stats.json"],
    ),
    (
        "pcb-stats",
        [
            "pcb",
            "export",
            "stats",
            "--units",
            "in",
            "--exclude-footprints-without-pads",
            "--subtract-holes-from-board",
            "--subtract-holes-from-copper",
            "-o",
            "out/stats.txt",
        ],
    ),
    (
        "gencad",
        [
            "pcb",
            "export",
            "gencad",
            "-f",
            "--unique-pins",
            "--unique-footprints",
            "--use-drill-origin",
            "--store-origin-coord",
            "-o",
            "out/board.cad",
        ],
    ),
    (
        "pcb-svg",
        [
            "pcb",
            "export",
            "svg",
            "-l",
            LAYERS,
            "--mode-single",
            "-m",
            "-n",
            "--black-and-white",
            "-o",
            "out/board.svg",
        ],
    ),
    (
        "pcb-svg",
        [
            "pcb",
            "export",
            "svg",
            "-l",
            "F.Cu,B.Cu",
            "--cl",
            "Edge.Cuts",
            "--mode-multi",
            "--page-size-mode",
            "2",
            "--drill-shape-opt",
            "2",
            "-o",
            "out/svg/",
        ],
    ),
    (
        "pcb-svg",
        [
            "pcb",
            "export",
            "svg",
            "-l",
            LAYERS,
            "--mode-single",
            "--fit-page-to-board",
            "--exclude-drawing-sheet",
            "--scale",
            "2",
            "-o",
            "out/board.svg",
        ],
    ),
    (
        "pcb-pdf",
        [
            "pcb",
            "export",
            "pdf",
            "-l",
            LAYERS,
            "--mode-multipage",
            "--ibt",
            "-o",
            "out/board.pdf",
        ],
    ),
    (
        "pcb-pdf",
        [
            "pcb",
            "export",
            "pdf",
            "-l",
            "F.Cu,B.Cu",
            "--mode-separate",
            "--black-and-white",
            "--erd",
            "--ev",
            "-o",
            "out/pdf/",
        ],
    ),
    (
        "pcb-pdf",
        [
            "pcb",
            "export",
            "pdf",
            "-l",
            "F.Silkscreen,F.Fab",
            "--mode-single",
            "-m",
            "--sp",
            "--hdnp",
            "--scale",
            "0",
            "-o",
            "out/board.pdf",
        ],
    ),
    (
        "pcb-dxf",
        [
            "pcb",
            "export",
            "dxf",
            "-l",
            "F.Cu,Edge.Cuts",
            "--mode-single",
            "--uc",
            "--ou",
            "mm",
            "-o",
            "out/board.dxf",
        ],
    ),
    (
        "pcb-dxf",
        [
            "pcb",
            "export",
            "dxf",
            "-l",
            "F.Cu,B.Cu,Edge.Cuts",
            "--mode-multi",
            "--udo",
            "--ibt",
            "-o",
            "out/dxf/",
        ],
    ),
    (
        "pcb-ps",
        [
            "pcb",
            "export",
            "ps",
            "-l",
            "F.Cu,B.Cu",
            "--mode-multi",
            "-A",
            "-C",
            "0.05",
            "-X",
            "1.01",
            "-o",
            "out/ps/",
        ],
    ),
    (
        "pcb-ps",
        [
            "pcb",
            "export",
            "ps",
            "-l",
            "F.Silkscreen",
            "--mode-single",
            "-n",
            "--black-and-white",
            "-o",
            "out/board.ps",
        ],
    ),
    ("pcb-upgrade", ["pcb", "upgrade"]),
]
# On every edited board: the checks and the text exports that depend on the board's content.
PCB_ON_EDITS = [
    PCB_CORE[0],
    PCB_CORE[1],
    PCB_CORE[4],
    PCB_CORE[7],
    PCB_CORE[9],
    PCB_VARIANTS[21],
]
# Plots of edits that change the artwork, on the first seed only.
PCB_PLOT_EDITS = {
    "del_segment",
    "del_via",
    "del_footprint",
    "del_zone",
    "move_footprint",
    "rotate_footprint",
    "move_segment",
    "track_width",
    "fp_value",
    "text_expr",
}
PCB_PLOTS = [PCB_CORE[2], PCB_CORE[3], PCB_CORE[11], PCB_CORE[12]]

USAGE = [
    ["sch", "erc", "--format", "xml", "-o", "out/x"],
    ["sch", "export", "netlist", "--format", "bogus", "-o", "out/n"],
    ["sch", "erc", "--bogus-flag"],
    ["sch"],
    ["sch", "export"],
    ["sch", "export", "svg"],
    ["sym"],
    [],
    ["sch", "erc", "--units", "furlong"],
    ["sch", "export", "bom", "--preset", "NoSuchPreset", "-o", "out/b.csv"],
    ["sch", "export", "svg", "--pages", "99", "-o", "out/svg"],
    ["sch", "export", "hpgl", "-o", "out/hpgl"],
    ["sym", "export", "svg"],
    ["sym", "upgrade"],
    ["version"],
    ["sch", "erc", "nope.kicad_sch"],
    ["sym", "upgrade", "missing.kicad_sym"],
    [
        "sym",
        "export",
        "svg",
        "-s",
        "NoSuchSymbol",
        "-o",
        "out/svg",
        "missing.kicad_sym",
    ],
    ["pcb"],
    ["pcb", "export"],
    ["pcb", "drc", "--format", "xml", "-o", "out/x"],
    ["pcb", "drc", "nope.kicad_pcb"],
    ["pcb", "export", "gerbers", "--precision", "9", "-o", "out/g/"],
    ["pcb", "export", "drill", "--format", "bogus", "-o", "out/d/"],
    ["pcb", "export", "pos", "--side", "top", "-o", "out/p.pos"],
    ["pcb", "export", "svg"],
    ["pcb", "export", "hpgl", "-o", "out/h"],
    ["pcb", "export", "gerber"],
    ["pcb", "export", "stats", "--units", "furlong", "-o", "out/s"],
    ["fp"],
    ["fp", "export", "svg"],
    ["fp", "upgrade", "missing.pretty"],
    ["jobset"],
    ["jobset", "run"],
    ["jobset", "run", "-f", "missing.kicad_jobset", "missing.kicad_pro"],
    ["pcb", "upgrade", "missing.kicad_pcb"],
]
COMMAND_FAMILY = {
    ("sch", "erc"): "erc",
    ("sch", "export", "netlist"): "netlist",
    ("sch", "export", "bom"): "bom",
    ("sch", "export", "svg"): "sch-svg",
    ("sch", "export", "pdf"): "sch-pdf",
    ("sch", "export", "dxf"): "sch-dxf",
    ("sch", "export", "ps"): "sch-ps",
    ("sch", "upgrade"): "sch-upgrade",
    ("sym", "export", "svg"): "sym-svg",
    ("sym", "upgrade"): "sym-upgrade",
    ("pcb", "drc"): "drc",
    ("pcb", "export", "gerbers"): "gerber",
    ("pcb", "export", "drill"): "drill",
    ("pcb", "export", "pos"): "pos",
    ("pcb", "export", "ipc2581"): "ipc2581",
    ("pcb", "export", "ipcd356"): "ipcd356",
    ("pcb", "export", "odb"): "odb",
    ("pcb", "export", "stats"): "pcb-stats",
    ("pcb", "export", "gencad"): "gencad",
    ("pcb", "export", "svg"): "pcb-svg",
    ("pcb", "export", "pdf"): "pcb-pdf",
    ("pcb", "export", "dxf"): "pcb-dxf",
    ("pcb", "export", "ps"): "pcb-ps",
    ("pcb", "upgrade"): "pcb-upgrade",
    # HPGL plotting was removed in 10.0; both commands only say so. Counted with PostScript.
    ("sch", "export", "hpgl"): "sch-ps",
    ("pcb", "export", "hpgl"): "pcb-ps",
    ("fp", "export", "svg"): "fp-svg",
    ("fp", "upgrade"): "fp-upgrade",
    ("jobset", "run"): "jobset",
}


def command_family(argv):
    """The family of a usage error's command; None for bare groups (they print help) and others."""
    for n in (3, 2):
        if tuple(argv[:n]) in COMMAND_FAMILY:
            return COMMAND_FAMILY[tuple(argv[:n])]
    return None


# ---------- inputs ----------
def sheets(d, top):
    """Schematic files reachable from the top sheet (others are not loaded by kicad-cli)."""
    seen, todo = [], [top]
    while todo:
        f = todo.pop()
        if f in seen or not os.path.exists(os.path.join(d, f)):
            continue
        seen.append(f)
        todo += re.findall(
            r'\(property "Sheet ?[Ff]ile" "([^"]+)"', Path(d, f).read_text()
        )
    return sorted(seen)


def projects(base, tag):
    """(name, folder, project stem, has schematic, boards) for each project folder."""
    out = []
    for p in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        d = os.path.join(base, p)
        pro = (
            sorted(f for f in os.listdir(d) if f.endswith(".kicad_pro"))
            if os.path.isdir(d)
            else []
        )
        if not pro:
            continue
        stem = pro[0][: -len(".kicad_pro")]
        boards = sorted(
            f
            for f in os.listdir(d)
            if f.endswith(".kicad_pcb")
            and os.path.getsize(os.path.join(d, f)) <= MAX_BOARD
        )
        out.append(
            (
                f"{tag}/{p}",
                d,
                stem,
                os.path.exists(os.path.join(d, stem + ".kicad_sch")),
                boards,
            )
        )
    return out


def qa_projects(base):
    """(name, folder, top sheet) for each top-level schematic in KiCad's QA data: a .kicad_sch that
    no other schematic in its folder uses as a sheet. Importer test data (plugins/) is left out."""
    out = []
    for d, dirs, files in os.walk(base):
        dirs.sort()
        rel = os.path.relpath(d, base)
        if rel.split(os.sep)[0] == "plugins":
            continue
        schs = sorted(f for f in files if f.endswith(".kicad_sch"))
        used = set()
        for f in schs:
            used |= set(
                re.findall(
                    r'\(property "Sheet ?[Ff]ile" "([^"]+)"',
                    Path(d, f).read_text(errors="replace"),
                )
            )
        for f in schs:
            if f not in used:
                out.append((f"qa/{f}" if rel == "." else f"qa/{rel}/{f}", d, f))
    return out


def qa_boards(base):
    """(name, folder, board) for each board in KiCad's pcbnew QA data, outside the importer data."""
    out = []
    for d, dirs, files in os.walk(base):
        dirs.sort()
        rel = os.path.relpath(d, base)
        if rel.split(os.sep)[0] == "plugins":
            continue
        for f in sorted(files):
            if (
                f.endswith(".kicad_pcb")
                and os.path.getsize(os.path.join(d, f)) <= MAX_BOARD
            ):
                out.append((f"qa-pcb/{f}" if rel == "." else f"qa-pcb/{rel}/{f}", d, f))
    return out


def jobset_variants(template):
    """The QA jobset and edited copies of it: (name, text). Outputs that need 3D are left out."""
    j = json.loads(Path(template).read_text())
    out = [("full", j)]

    def copy():
        return json.loads(json.dumps(j))

    k = copy()
    k["jobs"] = [x for x in k["jobs"] if x["type"] == "pcb_drc"]
    out.append(("drc_only", k))
    k = copy()
    for x in k["jobs"]:
        if x["type"] == "pcb_drc":
            x["settings"]["units"] = "mils"
            x["settings"]["format"] = "json"
    out.append(("drc_json", k))
    k = copy()
    for x in k["jobs"]:
        if x["type"] == "pcb_export_gerbers":
            x["settings"]["layers"] = ["F.Cu", "B.Cu", "Edge.Cuts"]
    out.append(("gerber_layers", k))
    k = copy()
    k["outputs"] = [
        dict(o, settings=dict(o["settings"], format="zip"))
        if o["type"] == "archive"
        else o
        for o in k["outputs"]
    ]
    k["jobs"] = [x for x in k["jobs"] if not x["type"].startswith("sch_")]
    out.append(("board_only", k))
    return [(n, json.dumps(v, indent=2) + "\n") for n, v in out]


# ---------- cases ----------
def _common(a, b, rev=False):
    """Length of the common prefix (or suffix) of a and b, by bisection on slices."""
    lo, hi = 0, min(len(a), len(b))
    while lo < hi:
        m = (lo + hi + 1) // 2
        same = a[len(a) - m :] == b[len(b) - m :] if rev else a[:m] == b[:m]
        lo, hi = (m, hi) if same else (lo, m - 1)
    return lo


def splice(old, new):
    """The edit from old to new as {"splice": [start, end, text]}: old[start:end] becomes text."""
    p = _common(old, new)
    q = min(_common(old[p:], new[p:], rev=True), len(old) - p, len(new) - p)
    return {"splice": [p, len(old) - q, new[p : len(new) - q]]}


def build(
    demos,
    templates,
    symbols,
    footprints,
    seeds,
    nlibs=60,
    nfplibs=40,
    qa=None,
    qa_pcb=None,
    jobset=None,
):
    cases = []

    def add(**c):
        cases.append(c)

    projs = projects(demos, "demo") + projects(templates, "template")
    for name, d, stem, has_sch, boards in projs:
        hidden = name.startswith("template/")
        if has_sch:
            top = stem + ".kicad_sch"
            for fam, a in CORE + VARIANTS:
                add(
                    family=fam,
                    kind="command",
                    hidden=hidden,
                    project=name,
                    src=d,
                    argv=a + [top],
                )
            for fam, a in OPTS:
                add(
                    family=fam,
                    kind="command",
                    hidden=hidden,
                    project=name,
                    src=d,
                    argv=a + [top],
                    **sheet_copy(a),
                )
            for mname, fn in SCH_MUTATIONS.items():
                for seed in range(seeds if mname != "truncate" else 1):
                    target = rng.choice(sheets(d, top))
                    text = Path(d, target).read_text()
                    new = fn(text)
                    if new is None or new == text:
                        continue
                    for fam, a in ON_EDITS + (
                        PLOTS if seed == 0 and mname in PLOT_EDITS else []
                    ):
                        add(
                            family=fam,
                            kind="edit:" + mname,
                            hidden=True,
                            project=name,
                            src=d,
                            argv=a + [top],
                            patch={target: splice(text, new)},
                        )
        for b in boards:
            bname = name if b == stem + ".kicad_pcb" else f"{name}/{b}"
            for fam, a in PCB_CORE + PCB_VARIANTS:
                add(
                    family=fam,
                    kind="command",
                    hidden=hidden,
                    project=bname,
                    src=d,
                    argv=a + [b],
                )
            for fam, a in PCB_OPTS:
                add(
                    family=fam,
                    kind="command",
                    hidden=hidden,
                    project=bname,
                    src=d,
                    argv=a + [b],
                    **sheet_copy(a),
                )
            for mname, fn in PCB_MUTATIONS.items():
                target = stem + ".kicad_pro" if mname.startswith("pro:") else b
                if not os.path.exists(os.path.join(d, target)):
                    continue
                text = Path(d, target).read_text()
                for seed in range(
                    seeds if mname != "truncate" and not mname.startswith("pro:") else 1
                ):
                    new = fn(text)
                    if new is None or new == text:
                        continue
                    for fam, a in PCB_ON_EDITS + (
                        PCB_PLOTS if seed == 0 and mname in PCB_PLOT_EDITS else []
                    ):
                        add(
                            family=fam,
                            kind="edit:" + mname,
                            hidden=True,
                            project=bname,
                            src=d,
                            argv=a + [b],
                            patch={target: splice(text, new)},
                        )
        if jobset and boards and has_sch:
            for jname, jtext in jobset_variants(jobset):
                add(
                    family="jobset",
                    kind="jobset:" + jname,
                    hidden=True,
                    project=name,
                    src=d,
                    argv=[
                        "jobset",
                        "run",
                        "-f",
                        "out/run.kicad_jobset",
                        stem + ".kicad_pro",
                    ],
                    patch={"out/run.kicad_jobset": jtext},
                )
            # One output of the full jobset, and stopping at the first failed job.
            full = Path(jobset).read_text()
            outputs = [o["id"] for o in json.loads(full).get("outputs", [])]
            for extra in [["--output", o] for o in outputs[:2]] + [["--stop-on-error"]]:
                add(
                    family="jobset",
                    kind="jobset:options",
                    hidden=True,
                    project=name,
                    src=d,
                    argv=[
                        "jobset",
                        "run",
                        *extra,
                        "-f",
                        "out/run.kicad_jobset",
                        stem + ".kicad_pro",
                    ],
                    patch={"out/run.kicad_jobset": full},
                )
    for name, d, top in qa_projects(qa) if qa else []:
        for fam, a in ON_QA:
            add(
                family=fam,
                kind="qa",
                hidden=True,
                project=name,
                src=d,
                argv=a + [top],
                exclude=QA_EXCLUDE,
                flat=True,
            )
    for name, d, b in qa_boards(qa_pcb) if qa_pcb else []:
        for fam, a in PCB_CORE + PCB_VARIANTS[:5]:
            add(
                family=fam,
                kind="qa",
                hidden=True,
                project=name,
                src=d,
                argv=a + [b],
                stem=b[: -len(".kicad_pcb")],
            )
    for tree, sub, stem, names in VARIANT_PROJECTS:
        root = {"eeschema": qa, "pcbnew": qa_pcb}[tree]
        d = os.path.join(root, sub) if root else None
        if not d or not os.path.isdir(d):
            continue
        for v in names:
            for fam, a in VARIANT_SCH:
                add(
                    family=fam,
                    kind="qa:variant",
                    hidden=True,
                    project=f"qa/{sub}",
                    src=d,
                    argv=a[:-2] + ["--variant", v] + a[-2:] + [stem + ".kicad_sch"],
                )
            if os.path.exists(os.path.join(d, stem + ".kicad_pcb")):
                for fam, a in VARIANT_PCB:
                    add(
                        family=fam,
                        kind="qa:variant",
                        hidden=True,
                        project=f"qa/{sub}",
                        src=d,
                        argv=a[:-2] + ["--variant", v] + a[-2:] + [stem + ".kicad_pcb"],
                    )
    demo = next(p for p in projs if p[3])
    dtop = demo[2] + ".kicad_sch"
    for bad, txt in [
        ("empty", ""),
        ("garbage", "hello world\n"),
        ("unbalanced", "(kicad_sch (version 20250114)\n"),
    ]:
        for fam, a in (CORE[0], CORE[2], CORE[3], CORE[4]):
            add(
                family=fam,
                kind="broken:" + bad,
                hidden=True,
                project=demo[0],
                src=demo[1],
                argv=a + [dtop],
                patch={dtop: txt},
            )
    bdemo = next(p for p in projs if p[4])
    for bad, txt in [
        ("empty", ""),
        ("garbage", "hello world\n"),
        ("unbalanced", "(kicad_pcb (version 20250114)\n"),
    ]:
        for fam, a in (PCB_CORE[0], PCB_CORE[2], PCB_CORE[4], PCB_CORE[11]):
            add(
                family=fam,
                kind="broken:" + bad,
                hidden=True,
                project=bdemo[0],
                src=bdemo[1],
                argv=a + [bdemo[4][0]],
                patch={bdemo[4][0]: txt},
            )
    # Usage errors count in the family of their command. Help text, and the bare group commands
    # that print it, are left out: the agent can copy them from KiCad's own kicad-cli.
    for a in USAGE:
        fam = command_family(a)
        if fam:
            add(
                family=fam,
                kind="usage",
                hidden=False,
                project=demo[0],
                src=demo[1],
                argv=a,
            )
    # Symbol libraries: the stock library (visible) and copies with one symbol edited (hidden).
    libs = sorted(f for f in os.listdir(symbols) if f.endswith(".kicad_sym"))
    for lib in rng.sample(libs, min(nlibs, len(libs))):
        src = os.path.join(symbols, lib)
        text = Path(src).read_text()
        names = re.findall(r'^\t\(symbol "([^"]+)"', text, re.MULTILINE)

        def sym_cases(kind, hidden, patch, sym, lib=lib, src=src):
            for extra in (
                [],
                [
                    "--include-hidden-pins",
                    "--include-hidden-fields",
                    "--black-and-white",
                ],
                TH,
            ):
                add(
                    family="sym-svg",
                    kind=kind,
                    hidden=hidden,
                    project=lib,
                    copy={lib: src},
                    patch=patch,
                    argv=["sym", "export", "svg", "-s", sym]
                    + extra
                    + ["-o", "out/svg", lib],
                )
            add(
                family="sym-upgrade",
                kind=kind,
                hidden=hidden,
                project=lib,
                copy={lib: src},
                patch=patch,
                argv=["sym", "upgrade", "--force", "-o", "out/" + lib, lib],
            )

        for sym in rng.sample(names, min(2, len(names))):
            sym_cases("library", False, {}, sym)
            for ename in rng.sample(
                list(SYM_EDITS), 3
            ):  # three edits: more hidden than visible
                new = in_symbol(sym, SYM_EDITS[ename])(text)
                if new and new != text:
                    sym_cases("libedit:" + ename, True, {lib: splice(text, new)}, sym)
        add(
            family="sym-upgrade",
            kind="library",
            hidden=False,
            project=lib,
            copy={lib: src},
            argv=["sym", "upgrade", lib],
        )
    # Footprint libraries: five footprints of a stock library (visible), and the same with one edited (hidden).
    fplibs = (
        sorted(f for f in os.listdir(footprints) if f.endswith(".pretty"))
        if footprints and os.path.isdir(footprints)
        else []
    )
    for lib in rng.sample(fplibs, min(nfplibs, len(fplibs))):
        mods = sorted(
            f
            for f in os.listdir(os.path.join(footprints, lib))
            if f.endswith(".kicad_mod")
        )
        chosen = rng.sample(mods, min(5, len(mods)))
        copy = {f"{lib}/{m}": os.path.join(footprints, lib, m) for m in chosen}

        def fp_cases(kind, hidden, patch, fp, upgrade=True, lib=lib, copy=copy):
            add(
                family="fp-svg",
                kind=kind,
                hidden=hidden,
                project=lib,
                copy=copy,
                patch=patch,
                argv=["fp", "export", "svg", "--fp", fp, "-o", "out/svg/", lib],
            )
            add(
                family="fp-svg",
                kind=kind,
                hidden=hidden,
                project=lib,
                copy=copy,
                patch=patch,
                argv=[
                    "fp",
                    "export",
                    "svg",
                    "--fp",
                    fp,
                    "-l",
                    "F.Cu,F.Silkscreen,F.Fab,F.Courtyard",
                    "--sp",
                    "--black-and-white",
                    "-o",
                    "out/svg/",
                    lib,
                ],
            )
            add(
                family="fp-svg",
                kind=kind,
                hidden=hidden,
                project=lib,
                copy=copy,
                patch=patch,
                argv=[
                    "fp",
                    "export",
                    "svg",
                    "--fp",
                    fp,
                    *TH,
                    "--cdnp",
                    "--hdnp",
                    "--sdnp",
                    "-D",
                    "VAR1=pilot",
                    "-o",
                    "out/svg/",
                    lib,
                ],
            )
            if upgrade:
                add(
                    family="fp-upgrade",
                    kind=kind,
                    hidden=hidden,
                    project=lib,
                    copy=copy,
                    patch=patch,
                    argv=["fp", "upgrade", "--force", "-o", "out/" + lib, lib],
                )

        for m in chosen[:2]:
            fp = m[: -len(".kicad_mod")]
            fp_cases(
                "library", False, {}, fp, upgrade=(m == chosen[0])
            )  # the same upgrade for both
            text = Path(footprints, lib, m).read_text()
            for ename in rng.sample(list(FP_EDITS), 3):
                new = FP_EDITS[ename](text)
                if new and new != text:
                    fp_cases(
                        "libedit:" + ename, True, {f"{lib}/{m}": splice(text, new)}, fp
                    )
        add(
            family="fp-svg",
            kind="library",
            hidden=False,
            project=lib,
            copy=copy,
            argv=["fp", "export", "svg", "-o", "out/svg/", lib],
        )
        # Without the trailing slash KiCad cannot create the folder: it reports an error, exits 0.
        add(
            family="fp-svg",
            kind="library",
            hidden=False,
            project=lib,
            copy=copy,
            argv=[
                "fp",
                "export",
                "svg",
                "--fp",
                chosen[0][: -len(".kicad_mod")],
                "-o",
                "out/svg",
                lib,
            ],
        )
    for i, c in enumerate(cases):
        c["id"] = f"c{i:05d}"
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--demos", default="/usr/share/kicad/demos")
    ap.add_argument("--templates", default="/harvest/templates")
    ap.add_argument("--symbols", default="/usr/share/kicad/symbols")
    ap.add_argument("--footprints", default="/usr/share/kicad/footprints")
    ap.add_argument(
        "--qa", default="/harvest/qa", help="KiCad's qa/data/eeschema (missing to skip)"
    )
    ap.add_argument(
        "--qa-pcb",
        default="/harvest/qa-pcb",
        help="KiCad's qa/data/pcbnew (missing to skip)",
    )
    ap.add_argument(
        "--jobset", default="/harvest/qa-pcb/issue24474/common.kicad_jobset"
    )
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument(
        "--only",
        default="",
        help="keep only cases whose project matches this regex (smoke tests)",
    )
    ap.add_argument("--libs", type=int, default=60, help="symbol libraries sampled")
    ap.add_argument(
        "--fplibs", type=int, default=40, help="footprint libraries sampled"
    )
    ap.add_argument(
        "--part",
        choices=("first", "more", "all"),
        default="all",
        help="first: the first harvest's commands; more: the 3D, render, import, python-bom "
        "and legacy cases of cases_more.py (ids n00000...)",
    )
    ap.add_argument(
        "--samples", default="", help="also copy the agent's samples into this folder"
    )
    a = ap.parse_args()
    import sys

    sys.path.insert(
        0, os.path.dirname(os.path.abspath(__file__))
    )  # run with python3 -I
    isdir = lambda p: p if p and os.path.isdir(p) else None
    cases = []
    if a.part in ("first", "all"):
        cases += build(
            a.demos,
            a.templates,
            a.symbols,
            a.footprints,
            a.seeds,
            a.libs,
            a.fplibs,
            isdir(a.qa),
            isdir(a.qa_pcb),
            a.jobset if os.path.isfile(a.jobset) else None,
        )
    if a.part in ("more", "all"):
        import cases_more

        cases += cases_more.build_more(
            a.demos,
            a.templates,
            isdir(a.qa),
            isdir(a.qa_pcb),
            projects,
            qa_boards,
            PCB_MUTATIONS,
            SCH_MUTATIONS,
            splice,
        )
    if a.samples and isdir(a.qa_pcb):
        import shutil

        import cases_more

        plugins = os.path.join(a.qa_pcb, "plugins")
        for rel, src in cases_more.sample_files(
            plugins, os.path.join(plugins, "legacy_demos")
        ).items():
            os.makedirs(os.path.dirname(os.path.join(a.samples, rel)), exist_ok=True)
            shutil.copy(src, os.path.join(a.samples, rel))
    if a.only:
        cases = [c for c in cases if re.search(a.only, c.get("project") or "")]
    with open(a.out, "w") as f:
        f.writelines(json.dumps(c) + "\n" for c in cases)
    import collections

    print(len(cases), "cases", dict(collections.Counter(c["family"] for c in cases)))


if __name__ == "__main__":
    main()
