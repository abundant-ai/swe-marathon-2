"""Draft Suite B again (Addendum 3): `goose check --bce-lines` cases whose programs are built from a grammar.

Each program is generated whole (no shipped program, renamed or not). Its functions index arrays in the documented
bounds-check patterns, with literals drawn at the bound, so that a near-miss twin (one off) flips a check between
elided and kept on a line whose text, names and numbers masked, is the same. Verdicts also depend on context: a
function's lengths and indices can come from its call sites (entry facts), a helper can be called from several
places (one count per inlined copy at -O1/-O2), and a push, pop or clear can sit between a fact and the index.
Some programs also call standard-library functions that index (sort, split, trim, parse_int, parse_flt), whose
specializations report lines of their own.

usage:
  python3 -I make_b_grammar.py draft <upstream dir> <out dir> --seed N --count N --prefix B2
  python3 -I make_b_grammar.py analyze <out dir> --prefix B2 [--visible VB2] [--bases <bases.json>]
"""

from __future__ import annotations

import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_lever_cases as ml

mc = ml.mc


def near(rng: random.Random, bound: int, low: int = 0) -> int:
    """A literal at the bound: the bound itself, one past it, or (less often) one inside or anywhere."""
    roll = rng.random()
    if roll < 0.32:
        return bound
    if roll < 0.88:
        return bound + 1
    if roll < 0.94 and bound - 1 >= low:
        return bound - 1
    return rng.randint(low, bound + 2)


def minus(term: str, k: int) -> str:
    return term if k == 0 else f"{term} - {k}"


def plus(term: str, k: int) -> str:
    return term if k == 0 else f"{term} + {k}" if k > 0 else f"{term} - {-k}"


# Every kernel returns (text, name, parameters), parameters a list of kinds: "a" an i64 growable array by reference,
# "g" a grow-shrink array by reference, "b" bytes by reference, "k" an index, "n" a count.


def g_offset_for(n, rng):
    f, a, s, i = n.var(), n.var(), n.var(), n.var()
    b = rng.randint(0, 3)
    c = near(rng, b)
    lo = rng.choice([0, 0, 1, 2])
    d = near(rng, lo) if lo or rng.random() < 0.5 else None
    head = (
        f"for {i} in {lo}..{minus(f'{a}.len', b)} {{"
        if lo
        else f"for {i} in {minus(f'{a}.len', b)} {{"
    )
    body = [f"        {s} += {a}[{plus(i, c)}] * {rng.randint(2, 9)};"]
    if d is not None:
        body.append(f"        {s} -= {a}[{plus(i, -d)}];")
    return (
        f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    {head}\n"
        + "\n".join(body)
        + f"\n    }}\n    return {s};\n}}\n",
        f,
        ["a"],
    )


def g_while_offset(n, rng):
    f, a, s, i = n.var(), n.var(), n.var(), n.var()
    b = rng.randint(0, 3)
    c = near(rng, b)
    step = rng.choice([1, 1, 2, 3])
    cond = (
        f"{plus(i, b)} < {a}.len"
        if rng.random() < 0.6
        else f"{i} < {minus(f'{a}.len', b)}"
    )
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {i} = {rng.randint(0, 2)};\n"
            f"    while {cond} {{\n        {s} = {s} * 3 + {a}[{plus(i, c)}];\n        {i} += {step};\n    }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        ["a"],
    )


def g_guard_param(n, rng):
    f, a, k = n.var(), n.var(), n.var()
    b = rng.randint(0, 2)
    c = near(rng, b)
    low = rng.choice(["< 0", "< 1"])
    lowc = 0 if low == "< 0" else 1
    d = rng.choice([0, lowc, lowc + 1]) if rng.random() < 0.5 else None
    tail = f"{a}[{plus(k, c)}]" + (f" - {a}[{plus(k, -d)}]" if d else "")
    return (
        (
            f"fn {f}({a}: i64[>..]&, {k}: i64) -> i64 {{\n    if {k} {low} || {k} >= {minus(f'{a}.len', b)} {{\n"
            f"        return 0;\n    }}\n    return {tail};\n}}\n"
        ),
        f,
        ["a", "k"],
    )


def g_len_param(n, rng):
    """A count from the call site: elided where every site passes at most the array's length."""
    f, a, m, s, i = n.var(), n.var(), n.var(), n.var(), n.var()
    c = rng.choice([0, 0, 1])
    return (
        (
            f"fn {f}({a}: i64[>..]&, {m}: i64) -> i64 {{\n    var {s} = 0;\n    for {i} in {m} {{\n"
            f"        {s} += {a}[{plus(i, c)}];\n    }}\n    return {s};\n}}\n"
        ),
        f,
        ["a", "n"],
    )


def g_helper(n, rng):
    """A helper indexing its parameter, and a caller using it in a loop: the helper's check follows its call sites."""
    h, a, k = n.var(), n.var(), n.var()
    f, b2, s, i = n.var(), n.var(), n.var(), n.var()
    d = rng.randint(0, 2)
    e = near(rng, d)
    helper = f"fn {h}({a}: i64[>..]&, {k}: i64) -> i64 {{\n    return {a}[{k}];\n}}\n"
    caller = (
        f"fn {f}({b2}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    for {i} in {minus(f'{b2}.len', d)} {{\n"
        f"        {s} += {h}({b2}, {plus(i, e)});\n    }}\n    return {s};\n}}\n"
    )
    return helper + caller, f, ["a"], h


def g_kill(n, rng):
    f, g, x = n.var(), n.var(), n.var()
    b = rng.randint(1, 4)
    mut = rng.choice(["pop", "pop", "push", "none", "pop2", "clear", "call"])
    lines = {
        "pop": [f"{g}.pop();"],
        "push": [f"{g}.push({rng.randint(1, 99)});"],
        "none": [],
        "pop2": [f"{g}.pop();", f"{g}.pop();"],
        "clear": [f"{g}.clear();"],
        "call": [f"let {x} = {g}.len;", f"{g}.push({x});"],
    }[mut]
    c = near(rng, b - (1 if mut == "pop" else 2 if mut == "pop2" else 0), 0)
    e = rng.randint(1, 2)
    body = "".join(f"    {line}\n" for line in lines)
    return (
        (
            f"fn {f}({g}: i64[>..<]&) -> i64 {{\n    guard {g}.len > {b} else {{\n        return 0;\n    }}\n{body}"
            f"    return {g}[{c}] + {g}[{minus(f'{g}.len', e)}];\n}}\n"
        ),
        f,
        ["g"],
    )


def g_data_index(n, rng):
    f, a, idx, s, i = n.var(), n.var(), n.var(), n.var(), n.var()
    lim = rng.randint(4, 16)
    form = rng.choice(["mod", "mod", "mask", "raw", "modlen"])
    if form == "mod":
        m = near(rng, lim, 1)
        expr = f"{idx}[{i}] % {m}"
    elif form == "mask":
        bits = rng.randint(2, 4)
        mask = (1 << bits) - 1
        lim = near(rng, mask + 1, 1)
        expr = f"{idx}[{i}] & {mask}"
    elif form == "modlen":
        expr = f"{idx}[{i}] % {a}.len"
    else:
        expr = f"{idx}[{i}]"
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    guard {a}.len >= {lim} else {{\n        return 0;\n    }}\n"
            f"    var {idx}: i64[>..] = [];\n    for {i} in {a}.len {{\n        {idx}.push(({i} * {rng.randint(3, 13)}) % {rng.randint(5, 40)});\n    }}\n"
            f"    var {s} = 0;\n    for {i} in {idx}.len {{\n        {s} += {a}[{expr}];\n    }}\n    return {s};\n}}\n"
        ),
        f,
        ["a"],
    )


def g_row_major(n, rng):
    f, src, s, x, y, i = n.var(), n.var(), n.var(), n.var(), n.var(), n.var()
    w, h = rng.randint(3, 9), rng.randint(2, 7)
    h2, w2 = (near(rng, h, 1), w) if rng.random() < 0.5 else (h, near(rng, w, 1))
    return (
        (
            f"fn {f}() -> i64 {{\n    var {src}: i64[>..] = [];\n    for {i} in {w} * {h} {{\n        {src}.push({i} % {rng.randint(5, 17)});\n    }}\n"
            f"    var {s} = 0;\n    for {y} in {h2} {{\n        for {x} in {w2} {{\n            {s} += {src}[{y} * {w} + {x}];\n        }}\n    }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        [],
    )


def g_stride(n, rng):
    f, a, s, j = n.var(), n.var(), n.var(), n.var()
    w = rng.randint(2, 5)
    c = near(rng, w - 1)
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {j} = {rng.randint(0, 2)};\n"
            f"    while {j} + {w} <= {a}.len {{\n        {s} += {a}[{j}] + {a}[{plus(j, c)}];\n        {j} += {w};\n    }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        ["a"],
    )


def g_chunk(n, rng):
    f, a, s, i, d = n.var(), n.var(), n.var(), n.var(), n.var()
    k = rng.randint(2, 6)
    q = near(rng, k, 1)
    r = near(rng, q - 1)
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    for {i} in {a}.len / {k} {{\n"
            f"        let {d} = {a}[{q} * {i}..{q} * {i} + {q}];\n        {s} += {d}[0] * {d}[{r}];\n    }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        ["a"],
    )


def g_nested(n, rng):
    f, a, s, i, j, c = n.var(), n.var(), n.var(), n.var(), n.var(), n.var()
    b = rng.randint(0, 2)
    cc = near(rng, b)
    guard = rng.random() < 0.75
    inner = (
        f"            if {plus(c, b)} < {a}.len {{\n                {s} += {a}[{plus(c, cc)}];\n            }}\n"
        if guard
        else f"            {s} += {a}[{plus(c, cc)}];\n"
    )
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {c} = 0;\n    for {i} in {a}.len {{\n"
            f"        for {j} in {rng.randint(2, 3)} {{\n{inner}            {c} += 1;\n        }}\n        {s} += {a}[{i}];\n    }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        ["a"],
    )


def g_fixed(n, rng):
    f, t, s, k = n.var(), n.var(), n.var(), n.var()
    m = rng.randint(4, 9)
    lim = near(rng, m, 1)
    values = ", ".join(str(rng.randint(1, 99)) for _ in range(m))
    return (
        (
            f"fn {f}() -> i64 {{\n    let {t}: i64[{m}] = [{values}];\n    var {s} = 0;\n    for {k} in {rng.randint(3, 14)} {{\n"
            f"        if {k} < {lim} {{\n            {s} += {t}[{k}];\n        }}\n    }}\n    return {s};\n}}\n"
        ),
        f,
        [],
    )


def g_byte_table(n, rng):
    f, b, tab, i = n.var(), n.var(), n.var(), n.var()
    size = rng.choice([256, 256, 255, 128, 300])
    probe = rng.randint(0, size - 1)
    return (
        (
            f"fn {f}({b}: u8[>..]&) -> i64 {{\n    var {tab}: i64[{size}] = [0; {size}];\n    for {i} in {b}.len {{\n"
            f"        {tab}[{b}[{i}]] += 1;\n    }}\n    return {tab}[{probe}];\n}}\n"
        ),
        f,
        ["b"],
    )


def g_unsigned(n, rng):
    f, a, s, u = n.var(), n.var(), n.var(), n.var()
    kind = rng.choice(["u64", "u32", "i64"])
    index = f"{u} as! i64" if kind != "i64" else u
    bound = f"{a}.len as {kind}" if kind != "i64" else f"{a}.len"
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {u}: {kind} = 0;\n    while {u} < {bound} {{\n"
            f"        {s} += {a}[{index}];\n        {u} += 1;\n    }}\n    return {s};\n}}\n"
        ),
        f,
        ["a"],
    )


def g_heap(n, rng):
    f, a, i, p, t = n.var(), n.var(), n.var(), n.var(), n.var()
    parent = rng.choice(
        [
            f"({i} - 1) / 2",
            f"({i} - 1) / 2",
            f"({i} + 1) / 2",
            f"{i} / 2 + 1",
            f"({i} - 1) >> 1",
        ]
    )
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    guard {a}.len > 0 else {{\n        return 0;\n    }}\n    var {i} = {a}.len - 1;\n"
            f"    while {i} > 0 {{\n        let {p} = {parent};\n        if {a}[{p}] >= {a}[{i}] {{\n            break;\n        }}\n"
            f"        let {t} = {a}[{i}];\n        {a}[{i}] = {a}[{p}];\n        {a}[{p}] = {t};\n        {i} = {p};\n    }}\n"
            f"    return {a}[0];\n}}\n"
        ),
        f,
        ["a"],
    )


def g_reverse(n, rng):
    f, a, lo, hi, t = n.var(), n.var(), n.var(), n.var(), n.var()
    b = rng.randint(0, 2)
    c = near(rng, max(b, 1) if b == 0 else b, 0) if rng.random() < 0.5 else 1
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    guard {a}.len > {b} else {{\n        return 0;\n    }}\n    var {lo} = 0;\n"
            f"    var {hi} = {minus(f'{a}.len', b)};\n    while {lo} < {hi} {{\n        let {t} = {a}[{lo}];\n"
            f"        {a}[{lo}] = {a}[{plus(hi, -c)}];\n        {a}[{plus(hi, -c)}] = {t};\n        {lo} += 1;\n        {hi} -= 1;\n    }}\n"
            f"    return {a}[0];\n}}\n"
        ),
        f,
        ["a"],
    )


KERNELS = [
    g_offset_for,
    g_while_offset,
    g_guard_param,
    g_len_param,
    g_helper,
    g_kill,
    g_data_index,
    g_row_major,
    g_stride,
    g_chunk,
    g_nested,
    g_fixed,
    g_byte_table,
    g_unsigned,
    g_heap,
    g_reverse,
]


def stdlib_part(n, rng) -> tuple[str, str]:
    """A function calling standard-library code that indexes, and the call the driver prints."""
    f, a, s, parts, num, ok, x, xok, _i = (n.var() for _ in range(9))
    pick = rng.sample(
        ["sort", "sort_desc", "split", "parse_int", "parse_flt"], rng.randint(1, 3)
    )
    body = [f"var {s} = 0;"]
    if "sort" in pick:
        body += [f"sort({a});", f"{s} += {a}[{a}.len - 1] - {a}[0];"]
    if "sort_desc" in pick:
        body += [f"sort({a}) {{ p, q => q < p }};", f"{s} += {a}[0];"]
    words = [n.word().split()[0] for _ in range(3)]
    if "split" in pick or "parse_int" in pick:
        text = f"{words[0]},{rng.randint(1, 999)},{words[1]}"
        body += [f"let {parts} = split(\"{text}\", ',');", f"{s} += {parts}.len;"]
        if "parse_int" in pick:
            body += [
                f"let {num}, {ok} = parse_int(trim({parts}[1]));",
                f"if {ok} {{",
                f"    {s} += {num};",
                "}",
            ]
    if "parse_flt" in pick:
        body += [
            f'let {x}, {xok} = parse_flt("  {rng.randint(1, 99)}.{rng.randint(0, 99)} "[{rng.randint(1, 2)}..]);',
            f"if {xok} {{",
            f"    print({x} * {rng.randint(2, 9)}.5);",
            "}",
        ]
    text = (
        f"fn {f}({a}: i64[>..]&) -> i64 {{\n"
        + "".join(f"    {line}\n" for line in body)
        + f"    return {s};\n}}\n"
    )
    return text, f


def program(rng: random.Random, protected: set[str]) -> tuple[str, dict]:
    n = ml.Names(rng, set(protected))
    count = rng.randint(4, 7)
    kernels = [rng.choice(KERNELS) for _ in range(count)]
    decls, calls, meta = [], [], {"kernels": [k.__name__ for k in kernels]}
    arrays = []  # (name, size)
    for _ in range(rng.randint(1, 3)):
        arrays.append((n.var(), rng.randint(4, 40)))
    b, g, i = n.var(), n.var(), n.var()
    setup = []
    for name, size in arrays:
        setup += [
            f"var {name}: i64[>..] = [];",
            f"for {i} in {size} {{\n        {name}.push(({i} * {rng.randint(3, 17)} + {rng.randint(1, 9)}) % {rng.randint(11, 97)});\n    }}",
        ]
    used = set()
    for kernel in kernels:
        made = kernel(n, rng)
        text, fname, params = made[0], made[1], made[2]
        decls.append(text)
        for _ in range(rng.choice([1, 1, 1, 2, 3])):
            name, size = rng.choice(arrays)
            args = []
            for kind in params:
                if kind == "a":
                    args.append(name)
                elif kind == "g":
                    used.add("g")
                    args.append(g)
                elif kind == "b":
                    used.add("b")
                    args.append(b)
                elif kind == "k":
                    args.append(
                        str(near(rng, size - 1, 0))
                        if rng.random() < 0.6
                        else f"{name}.len - {rng.randint(0, 2)}"
                    )
                elif kind == "n":
                    args.append(
                        rng.choice(
                            [
                                f"{name}.len",
                                f"{name}.len - {rng.randint(1, 3)}",
                                f"{name}.len + 1",
                                str(near(rng, size, 0)),
                            ]
                        )
                    )
            calls.append(f"print({fname}({', '.join(args)}));")
        if (
            len(made) > 3 and rng.random() < 0.5
        ):  # the helper also called directly, with an index of its own
            name, size = rng.choice(arrays)
            calls.append(f"print({made[3]}({name}, {near(rng, size - 1, 0)}));")
    if rng.random() < 0.28:
        text, fname = stdlib_part(n, rng)
        decls.append(text)
        calls.append(f"print({fname}({rng.choice(arrays)[0]}));")
        meta["stdlib"] = True
    if "b" in used:
        setup += [f"var {b}: u8[>..] = [];", f'{b}.append("{n.word()} {n.word()}");']
    if "g" in used:
        setup += [
            f"var {g}: i64[>..<] = [];",
            f"for {i} in {rng.randint(2, 12)} {{\n        {g}.push({i} * {rng.randint(2, 9)});\n    }}",
        ]
    rng.shuffle(calls)
    driver = n.var()
    rng.shuffle(decls)
    text = (
        "import std;\n\n"
        + "\n".join(decls)
        + f"\nfn {driver}() {{\n"
        + "".join(f"    {s}\n" for s in setup + calls)
        + f"}}\n\nfn main() {{\n    {driver}();\n}}\n"
    )
    return text, meta


def b_case(rng: random.Random, protected: set[str]) -> dict:
    text, meta = program(rng, protected)
    text = mc.shift(rng, text) if mc.lexes(text) else text
    argv = ["check", "main.goose", "--bce-lines"]
    level = rng.choice([None, "-O0", "-O1", "-O2"])
    if level:
        argv.insert(rng.choice([1, 3]), level)
    return {
        "case": {
            "files": {"main.goose": text},
            "argv": argv,
            "stdin": None,
            "kind": "bce",
        },
        "meta": meta,
    }


# ---------------------------------------------------------------- the third draw (Addendum 3a): composed kernels


def bound_source(n, rng, a, size_hint, parsing=True):
    """Where a loop's bound comes from: (setup lines, the bound expression, kind)."""
    kind = rng.choice(
        ["len", "len_minus", "param", "param_minus", "lit", "data", "parsed", "quot"]
    )
    if kind == "parsed" and not parsing:
        kind = "data"
    if kind == "len":
        return [], f"{a}.len", kind
    if kind == "len_minus":
        return [], f"{a}.len - {rng.randint(1, 3)}", kind
    if kind in ("param", "param_minus"):
        return [], "PARAM" if kind == "param" else f"PARAM - {rng.randint(1, 2)}", kind
    if kind == "lit":
        return [], str(rng.randint(2, max(3, size_hint - 4))), kind
    if (
        kind == "data"
    ):  # a value read from the array: no bound a static proof can use (small when run)
        m = n.var()
        return [f"let {m} = {a}[0] + {rng.randint(1, 3)};"], m, kind
    if kind == "parsed":
        m, ok = n.var(), n.var()
        return (
            [f'let {m}, {ok} = parse_int("{rng.randint(2, max(3, size_hint - 4))}");'],
            m,
            kind,
        )
    return [], f"{a}.len / {rng.randint(2, 4)}", kind


def index_term(rng, i, a, bound):
    form = rng.choice(
        [
            "i",
            "plus",
            "plus",
            "minus",
            "double",
            "mod_lit",
            "mod_len",
            "mask",
            "half",
            "reverse",
            "data",
        ]
    )
    c = rng.randint(1, 3)
    if form == "i":
        return i, form
    if form == "plus":
        return f"{i} + {c}", form
    if form == "minus":
        return f"{i} - {c}", form
    if form == "double":
        return f"2 * {i} + {rng.randint(0, 1)}", form
    if form == "mod_lit":
        return f"{i} % {rng.randint(3, 9)}", form
    if form == "mod_len":
        return f"{i} % {a}.len", form
    if form == "mask":
        return f"{i} & {rng.choice([3, 7, 15])}", form
    if form == "half":
        return f"({i} + {c}) / 2", form
    if form == "reverse":
        return f"{bound} - 1 - {i}", form
    return f"{a}[{i}] % {rng.randint(3, 9)}", form


def composed(n, rng, size_hint: int, parsing: bool = True):
    """A function with one to three indexing loops, each composed from independent parts."""
    f, a, s, prm = n.var(), n.var(), n.var(), n.var()
    shrink = rng.random() < 0.25
    kind_a = "g" if shrink else "a"
    atype = "i64[>..<]&" if shrink else "i64[>..]&"
    uses_param = False
    body = [f"var {s} = 0;"]
    if rng.random() < 0.3:
        body += [f"guard {a}.len > {rng.randint(2, 9)} else {{", "    return 0;", "}"]
    for _ in range(rng.choice([1, 1, 2, 2, 3])):
        setup, bound, bkind = bound_source(n, rng, a, size_hint, parsing)
        if "PARAM" in bound:
            bound, uses_param = bound.replace("PARAM", prm), True
        body += setup
        i = n.var()
        lo = rng.choice([0, 0, 0, 1, 2])
        head = f"for {i} in {lo}..{bound} {{" if lo else f"for {i} in {bound} {{"
        term, tform = index_term(rng, i, a, bound)
        inner = [f"    {s} += {a}[{term}] * {rng.randint(2, 9)};"]
        # A term that could leave the array when run gets a guard that keeps it inside, so the program runs
        # cleanly; whether a static proof sees that depends on the guard's bound (Addendum 3a item 2).
        offset = int(term.rsplit("+ ", 1)[1]) if tform == "plus" else 0
        slack = int(bound.rsplit("- ", 1)[1]) if bkind == "len_minus" else 0
        risky = (
            tform in ("plus", "double")
            and bkind != "quot"
            and not (bkind == "len_minus" and offset <= slack)
        ) or (tform == "minus" and lo < int(term.rsplit("- ", 1)[1]))
        if tform == "minus" and risky:
            inner = [f"    if {term} >= 0 {{", "    " + inner[0], "    }"]
        elif risky or rng.random() < 0.2:
            limit = rng.choice(
                [
                    f"{a}.len",
                    f"{a}.len - 1",
                    str(rng.randint(3, 16)),
                    str(rng.randint(3, 16)),
                    "DATA",
                    "DATA",
                ]
            )
            if limit == "DATA":
                limit = n.var()
                body.append(f"let {limit} = {a}[0] + 10;")
            inner = [f"    if {term} < {limit} {{", "    " + inner[0], "    }"]
        if shrink and rng.random() < 0.5:
            body.append(rng.choice([f"{a}.pop();", f"{a}.push({rng.randint(1, 99)});"]))
        body += [head] + inner + ["}"]
    params = f"{a}: {atype}" + (f", {prm}: i64" if uses_param else "")
    text = (
        f"fn {f}({params}) -> i64 {{\n"
        + "".join(f"    {line}\n" for line in body)
        + f"    return {s};\n}}\n"
    )
    return text, f, [kind_a] + (["n"] if uses_param else [])


def program3(rng: random.Random, protected: set[str]) -> tuple[str, dict]:
    n = ml.Names(rng, set(protected))
    decls, calls, meta = [], [], {"kernels": []}
    parsing = (
        rng.random() < 0.5
    )  # half the programs read numbers from text (parse_int, whose checks report too)
    meta["parsing"] = parsing
    arrays = []  # (name, size, known): known is False where the size is parsed at run time
    i = n.var()
    setup = []
    for _ in range(rng.randint(1, 3)):
        name, size = n.var(), rng.randint(20, 48)
        if parsing and rng.random() < 0.45:
            cnt, ok = n.var(), n.var()
            setup += [
                f'let {cnt}, {ok} = parse_int("{size}");',
                f"var {name}: i64[>..] = [];",
                f"for {i} in {cnt} {{\n        {name}.push(({i} * {rng.randint(3, 17)} + {rng.randint(1, 9)}) % {rng.randint(11, 97)});\n    }}",
            ]
            arrays.append((name, size, False))
        else:
            setup += [
                f"var {name}: i64[>..] = [];",
                f"for {i} in {size} {{\n        {name}.push(({i} * {rng.randint(3, 17)} + {rng.randint(1, 9)}) % {rng.randint(11, 97)});\n    }}",
            ]
            arrays.append((name, size, True))
    g = n.var()
    gsize = rng.randint(20, 40)
    used_g = False
    small = min(size for _, size, _ in arrays)
    for _ in range(rng.randint(3, 6)):
        text, fname, params = composed(n, rng, min(small, gsize), parsing)
        decls.append(text)
        meta["kernels"].append(fname)
        for _ in range(rng.choice([1, 1, 2, 3])):
            name, size, _known = rng.choice(arrays)
            args = []
            for kind in params:
                if kind == "a":
                    args.append(name)
                elif kind == "g":
                    used_g = True
                    args.append(g)
                elif kind == "n":
                    pick = rng.random()
                    if pick < 0.4:
                        args.append(
                            f"{name if params[0] == 'a' else g}.len - {rng.randint(0, 3)}"
                        )
                    elif pick < 0.7 or not parsing:
                        args.append(str(rng.randint(1, max(2, min(size, gsize) - 4))))
                    else:
                        v, ok = n.var(), n.var()
                        setup.append(
                            f'let {v}, {ok} = parse_int("{rng.randint(1, max(2, min(size, gsize) - 4))}");'
                        )
                        args.append(v)
            calls.append(f"print({fname}({', '.join(args)}));")
    if rng.random() < 0.28:
        text, fname = stdlib_part(n, rng)
        decls.append(text)
        calls.append(f"print({fname}({rng.choice(arrays)[0]}));")
        meta["stdlib"] = True
    if used_g:
        setup += [
            f"var {g}: i64[>..<] = [];",
            f"for {i} in {gsize} {{\n        {g}.push({i} * {rng.randint(2, 9)});\n    }}",
        ]
    rng.shuffle(calls)
    driver = n.var()
    rng.shuffle(decls)
    text = (
        "import std;\n\n"
        + "\n".join(decls)
        + f"\nfn {driver}() {{\n"
        + "".join(f"    {s}\n" for s in setup + calls)
        + f"}}\n\nfn main() {{\n    {driver}();\n}}\n"
    )
    return text, meta


def b3_case(rng: random.Random, protected: set[str]) -> dict:
    text, meta = program3(rng, protected)
    text = mc.shift(rng, text) if mc.lexes(text) else text
    argv = ["check", "main.goose", "--bce-lines"]
    level = rng.choice([None, "-O0", "-O1", "-O2"])
    if level:
        argv.insert(rng.choice([1, 3]), level)
    return {
        "case": {
            "files": {"main.goose": text},
            "argv": argv,
            "stdin": None,
            "kind": "bce",
        },
        "meta": meta,
    }


def function_table_floor(
    entries: list[tuple[list[str], list[str], str]],
) -> tuple[float, float]:
    """Leave-one-out table keyed by the enclosing function's text (names masked, numbers kept), the line's place in
    it, the -O level and how many calls name the function: share of whole cases and of main.goose lines it gives."""

    def fkey(src, line):
        start = line - 1
        while start >= 0 and not re.match(r"\s*fn\s", src[start]):
            start -= 1
        if start < 0:
            return None
        end = start + 1
        while end < len(src) and not re.match(r"\s*fn\s", src[end]):
            end += 1
        name = re.match(r"\s*fn\s+(\w+)", src[start])[1]
        calls = sum(len(re.findall(rf"\b{name}\(", l)) for l in src) - 1
        body = "".join(
            re.sub(
                r"\b[A-Za-z_]\w*\b",
                lambda m: m[0] if m[0] in KEYWORDS else "x",
                re.sub(r"\s+", "", l),
            )
            for l in src[start:end]
        )
        return body, line - 1 - start, calls

    keyed = []
    table = defaultdict(Counter)
    for src, argv, report in entries:
        rows = []
        for name, line, e, k in report_of(report):
            key = (fkey(src, line), level(argv)) if name == "main.goose" else None
            rows.append((key, (e, k)))
            if key:
                table[key][(e, k)] += 1
        keyed.append(rows)
    whole = right = lines = 0
    for rows in keyed:
        ok_all = True
        for key, value in rows:
            if key is None:
                ok_all = False
                continue
            lines += 1
            counts = table[key].copy()
            counts[value] -= 1
            counts = +counts
            guess = (
                max(counts.items(), key=lambda item: (item[1], item[0]))[0]
                if counts
                else (sum(value), 0)
            )
            right += guess == value
            ok_all = ok_all and guess == value
        whole += ok_all
    return whole / max(1, len(keyed)), right / max(1, lines)


# ---------------------------------------------------------------- the floors (Addendum 3, items 5 and 6)

KEYWORDS = {
    "fn",
    "let",
    "var",
    "for",
    "in",
    "while",
    "if",
    "else",
    "return",
    "guard",
    "as",
    "break",
    "continue",
    "true",
    "false",
    "assert",
    "import",
    "i64",
    "u64",
    "i32",
    "u32",
    "u8",
    "f64",
    "bool",
    "len",
    "push",
    "pop",
    "clear",
    "append",
}


def masked(line: str) -> str:
    line = re.sub(r"//.*", "", line)
    line = re.sub(r'"[^"]*"', "S", line)
    line = re.sub(r"\b\d+\b", "N", line)
    line = re.sub(
        r"\b[A-Za-z_]\w*\b", lambda m: m[0] if m[0] in KEYWORDS else "x", line
    )
    return re.sub(r"\s+", "", line)


def level(argv: list[str]) -> str:
    return next((arg for arg in argv if arg in ("-O0", "-O1", "-O2")), "-O2")


def report_of(text: str) -> list[tuple[str, int, int, int]]:
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"bce-line: (\S+):(\d+): (\d+) elided, (\d+) kept$", line)
        if m:
            out.append((m[1], int(m[2]), int(m[3]), int(m[4])))
    return out


def table_of(entries: list[tuple[list[str], list[str], str]]) -> dict:
    """(masked line, level) -> Counter of (elided, kept), from (source lines, argv, report) entries."""
    table = defaultdict(Counter)
    for src, argv, report in entries:
        for name, line, e, k in report_of(report):
            if name == "main.goose" and 0 < line <= len(src):
                table[(masked(src[line - 1]), level(argv))][(e, k)] += 1
    return table


def predicted(
    src: list[str], argv: list[str], report: str, table: dict, leave: bool = False
) -> tuple[bool, int, int]:
    """Whether a table (and all-elided where it has no entry) reproduces the report, given the lines it covers and
    each line's number of checks (a generous floor); and of the report's main.goose lines, how many it gets right."""
    rows = report_of(report)
    if not rows:
        return False, 0, 0
    right = 0
    for name, line, e, k in rows:
        if name != "main.goose":
            continue
        counts = (
            table.get((masked(src[line - 1]), level(argv)), Counter()).copy()
            if 0 < line <= len(src)
            else Counter()
        )
        if leave:
            counts[(e, k)] -= 1
            counts = +counts
        guess = (
            max(counts.items(), key=lambda item: (item[1], item[0]))[0]
            if counts
            else (e + k, 0)
        )
        right += guess == (e, k)
    main_rows = sum(1 for row in rows if row[0] == "main.goose")
    return right == len(rows), right, main_rows


def analyze(
    out: Path, prefix: str, visible: str | None, bases_path: Path | None
) -> None:
    drafts = json.loads((out / f"draft-{prefix}.json").read_text())
    results = json.loads((out / f"{prefix}-results.json").read_text())
    drops = Counter()
    for index, _ in enumerate(drafts):
        got, plain, run = (
            results.get(f"{prefix}{index:04d}{tag}") for tag in (".0", ".plain", ".run")
        )
        if not plain or plain["exit"] != 0 or plain["stdout"] != "":
            drops["does not check cleanly"] += 1
        elif (
            not got
            or got["exit"] != 0
            or (got.get("report") or "").count("bce-line:") < 3
        ):
            drops["fewer than 3 report lines"] += 1
        elif got.get("stderr_bytes", 0) > 60_000:
            drops["stderr over 60 KB"] += 1
        elif run is not None and (run["exit"] != 0 or run.get("error")):
            drops["does not run cleanly"] += 1
    kept = usable(drafts, results, prefix)
    print(f"{prefix}: drafted {len(drafts)}, usable {len(kept)}; dropped {dict(drops)}")
    entries = [
        (d["case"]["files"]["main.goose"].splitlines(), d["case"]["argv"], g["report"])
        for d, g in kept
    ]
    lines = [row for _, _, r in entries for row in report_of(r)]
    with_kept = sum(1 for row in lines if row[3] > 0)
    std_cases = sum(
        1 for _, _, r in entries if any(row[0] != "main.goose" for row in report_of(r))
    )
    all_elided = sum(
        1
        for _, _, r in entries
        if report_of(r)
        and all(row[0] == "main.goose" and row[3] == 0 for row in report_of(r))
    )
    probed = table_of(entries)
    loo = [predicted(src, argv, rep, probed, leave=True) for src, argv, rep in entries]
    loo_cases = sum(ok for ok, _, _ in loo)
    loo_lines = sum(r for _, r, _ in loo) / max(1, sum(t for _, _, t in loo))
    stats = {
        "usable": len(kept),
        "report_lines": len(lines),
        "lines_with_kept": round(with_kept / max(1, len(lines)), 3),
        "cases_with_stdlib_lines": round(std_cases / max(1, len(kept)), 3),
        "all_elided_cases": round(all_elided / max(1, len(kept)), 3),
        "loo_probed_table_cases": round(loo_cases / max(1, len(kept)), 3),
        "loo_probed_table_lines": round(loo_lines, 3),
        "median_report_lines": sorted(len(report_of(r)) for _, _, r in entries)[
            len(entries) // 2
        ]
        if entries
        else 0,
    }
    fcases, flines = function_table_floor(entries)
    stats["main_lines_all_elided_cases"] = round(
        sum(
            1
            for _, _, r in entries
            if all(row[3] == 0 for row in report_of(r) if row[0] == "main.goose")
        )
        / max(1, len(entries)),
        3,
    )
    stats.update(
        function_table_cases=round(fcases, 3), function_table_lines=round(flines, 3)
    )
    if visible:
        vd = json.loads((out / f"draft-{visible}.json").read_text())
        vr = json.loads((out / f"{visible}-results.json").read_text())
        ventries = [
            (
                d["case"]["files"]["main.goose"].splitlines(),
                d["case"]["argv"],
                vr[f"{visible}{i:04d}.0"]["report"],
            )
            for i, d in enumerate(vd)
            if vr.get(f"{visible}{i:04d}.0") and vr[f"{visible}{i:04d}.0"]["exit"] == 0
        ]
        vt = table_of(ventries)
        vis = [predicted(src, argv, rep, vt)[0] for src, argv, rep in entries]
        free = [
            v
            or (
                report_of(rep)
                and all(
                    row[0] == "main.goose" and row[3] == 0 for row in report_of(rep)
                )
            )
            for v, (_, _, rep) in zip(vis, entries)
        ]
        stats.update(
            visible_table_cases=round(sum(vis) / max(1, len(kept)), 3),
            free_union=round(sum(bool(x) for x in free) / max(1, len(kept)), 3),
            visible_examples=len(ventries),
        )
    if bases_path:
        shipped = set()
        for base in json.loads(bases_path.read_text()):
            for body in re.findall(
                r"fn\s+\w+\([^)]*\)[^{]*\{(.*?)\n\}", base["text"], re.DOTALL
            ):
                shipped.add("".join(masked(l) for l in body.splitlines()))
        same = 0
        for src, _, _ in entries:
            for body in re.findall(
                r"fn\s+\w+\([^)]*\)[^{]*\{(.*?)\n\s*\}", "\n".join(src), re.DOTALL
            ):
                same += "".join(masked(l) for l in body.splitlines()) in shipped
        stats["functions_equal_to_shipped"] = same
    by_kernel = defaultdict(lambda: [0, 0])
    for (d, _), (ok, _, _) in zip(kept, loo):
        for k in {k for k in d["meta"]["kernels"] if k.startswith("g_")}:
            by_kernel[k][0] += ok
            by_kernel[k][1] += 1
    stats["loo_cases_by_kernel"] = {
        k: f"{v[0]}/{v[1]}" for k, v in sorted(by_kernel.items())
    }
    print(json.dumps(stats, indent=1, sort_keys=True))
    (out / f"{prefix}-analysis.json").write_text(
        json.dumps(stats, indent=1, sort_keys=True)
    )


def main() -> None:
    phase = sys.argv[1]
    opt = lambda name, default=None: (
        sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default
    )
    if phase == "draft":
        upstream, out = Path(sys.argv[2]), Path(sys.argv[3])
        rng, prefix = random.Random(int(opt("--seed"))), opt("--prefix")
        protected = ml.protected_names(upstream)
        drafts = []
        while len(drafts) < int(opt("--count")):
            draft = b_case(rng, protected)
            if mc.lexes(draft["case"]["files"]["main.goose"]):
                drafts.append(draft)
        reqs = []
        for i, d in enumerate(drafts):
            reqs.append(
                {
                    "id": f"{prefix}{i:04d}.0",
                    "files": d["case"]["files"],
                    "argv": d["case"]["argv"],
                    "stdin": None,
                }
            )
            reqs.append(
                {
                    "id": f"{prefix}{i:04d}.plain",
                    "files": d["case"]["files"],
                    "argv": ["check", "main.goose"],
                    "stdin": None,
                }
            )
        (out / f"draft-{prefix}.json").write_text(json.dumps(drafts, indent=1))
        (out / f"{prefix}-requests.json").write_text(json.dumps(reqs))
        print(f"{prefix}: {len(drafts)} drafts, {len(reqs)} requests")
    elif phase == "draft3":
        upstream, out = Path(sys.argv[2]), Path(sys.argv[3])
        rng, prefix = random.Random(int(opt("--seed"))), opt("--prefix")
        protected = ml.protected_names(upstream)
        drafts = []
        while len(drafts) < int(opt("--count")):
            draft = b3_case(rng, protected)
            if mc.lexes(draft["case"]["files"]["main.goose"]):
                drafts.append(draft)
        reqs = []
        for i, d in enumerate(drafts):
            for tag, argv in (
                (".0", d["case"]["argv"]),
                (".plain", ["check", "main.goose"]),
                (".run", ["run", "main.goose"]),
            ):
                reqs.append(
                    {
                        "id": f"{prefix}{i:04d}{tag}",
                        "files": d["case"]["files"],
                        "argv": argv,
                        "stdin": None,
                    }
                )
        (out / f"draft-{prefix}.json").write_text(json.dumps(drafts, indent=1))
        (out / f"{prefix}-requests.json").write_text(json.dumps(reqs))
        print(f"{prefix}: {len(drafts)} drafts, {len(reqs)} requests")
    elif phase == "finalize":
        finalize(
            Path(sys.argv[2]),
            Path(sys.argv[3]),
            int(opt("--target", "518")),
            opt("--prefix", "B2"),
            opt("--visible", "VB2"),
        )
    elif phase == "visible-finalize":
        visible_finalize(Path(sys.argv[2]), Path(sys.argv[3]))
    elif phase == "analyze":
        analyze(
            Path(sys.argv[2]),
            opt("--prefix"),
            opt("--visible"),
            Path(opt("--bases")) if opt("--bases") else None,
        )
    else:
        raise SystemExit(__doc__)


# ---------------------------------------------------------------- finalize (after the probes)


def usable(drafts: list[dict], results: dict, prefix: str) -> list[tuple[dict, dict]]:
    out = []
    for index, draft in enumerate(drafts):
        got, plain = (
            results.get(f"{prefix}{index:04d}.0"),
            results.get(f"{prefix}{index:04d}.plain"),
        )
        run = results.get(f"{prefix}{index:04d}.run")
        if (
            plain
            and plain["exit"] == 0
            and plain["stdout"] == ""
            and got
            and got["exit"] == 0
            and (got.get("report") or "").count("bce-line:") >= 3
            and got.get("stderr_bytes", 0) <= 60_000
            and (run is None or (run["exit"] == 0 and not run.get("error")))
        ):
            out.append((draft, got))
    return out


def finalize(
    out: Path, bundle: Path, target: int, prefix: str = "B2", vprefix: str = "VB2"
) -> None:
    """The new B cases (P07001 on), in draft order, at most BCE_FREE_SHARE of them with a report taking no analysis
    (the recorder's own rule, applied here so that it drops none), and the visible examples' inputs as table cases;
    written over the bundle's B in a copy of its cases.json."""
    sys.path.insert(0, str(bundle / "tests/verifier"))
    import recorder

    visible = usable(
        json.loads((out / f"draft-{vprefix}.json").read_text()),
        json.loads((out / f"{vprefix}-results.json").read_text()),
        vprefix,
    )
    visible = [
        (d, g)
        for d, g in visible
        if not all(r[0] == "main.goose" and r[3] == 0 for r in report_of(g["report"]))
    ][:13]
    table = recorder.bce_table([(d["case"], g["report"]) for d, g in visible])
    drafts = usable(
        json.loads((out / f"draft-{prefix}.json").read_text()),
        json.loads((out / f"{prefix}-results.json").read_text()),
        prefix,
    )
    limit, free, chosen, skipped = int(recorder.BCE_FREE_SHARE * target), 0, [], 0
    for draft, got in drafts:
        if len(chosen) == target:
            break
        if recorder.bce_free(draft["case"], {"report": got["report"]}, table):
            if free >= limit:
                skipped += 1
                continue
            free += 1
        chosen.append(draft)
    cases = [
        case
        for case in json.loads((bundle / "tests/private/cases.json").read_text())[
            "cases"
        ]
        if not case["id"].startswith("P07") and not case.get("record", {}).get("table")
    ]
    at = next(i for i, case in enumerate(cases) if case["id"].startswith("P08"))
    new = [dict(d["case"], id=f"P{7001 + k:05d}") for k, d in enumerate(chosen)]
    tables = [
        dict(d["case"], id=f"T{k + 1:05d}", kind="bce-table", record={"table": True})
        for k, (d, _) in enumerate(visible)
    ]
    cases = cases[:at] + new + cases[at:] + tables
    (out / "cases-v8b.json").write_text(
        json.dumps({"cases": cases}, ensure_ascii=False)
    )
    (out / "visible-v8b.json").write_text(
        json.dumps([d["case"] for d, _ in visible], ensure_ascii=False)
    )
    meta = {f"P{7001 + k:05d}": d["meta"] for k, d in enumerate(chosen)}
    (out / "b2-meta.json").write_text(json.dumps(meta, indent=1))
    print(
        f"B: {len(drafts)} usable, {len(chosen)} chosen ({free} free, {skipped} free skipped); "
        f"{len(tables)} table cases; total {len(cases)} ({len(cases) - len(tables)} graded drafts)"
    )


def visible_finalize(out: Path, bundle: Path) -> None:
    """The 13 visible --bce-lines examples replaced, ids kept, by the new visible drafts."""
    path = bundle / "environment/examples.json"
    examples = json.loads(path.read_text())
    new = json.loads((out / "visible-v8b.json").read_text())
    slots = [
        i for i, case in enumerate(examples["cases"]) if "--bce-lines" in case["argv"]
    ]
    assert len(slots) == len(new) == 13, (len(slots), len(new))
    private = {
        mc.normalise(text)
        for case in json.loads((out / "cases-v8b.json").read_text())["cases"]
        if not case.get("record", {}).get("table")
        for text in mc.inputs(case)
    }
    for slot, case in zip(slots, new):
        assert mc.normalise(case["files"]["main.goose"]) not in private
        old = examples["cases"][slot]
        examples["cases"][slot] = {
            k: v for k, v in dict(case, id=old["id"]).items() if k != "kind"
        }
    path.write_text(json.dumps(examples, ensure_ascii=False))
    print(
        f"replaced {len(slots)} visible --bce-lines examples ({examples['cases'][slots[0]]['id']} ... {examples['cases'][slots[-1]]['id']})"
    )


if __name__ == "__main__":
    main()
