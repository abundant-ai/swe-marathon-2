"""Draft version 8's new Goose cases: type-checker cases (Suite N), the first `--bce-lines` draft (Suite B, replaced
by make_b_grammar.py before recording) and the F5 cases (Suite F).

Programs come only from what the task ships (its samples and the complete programs in its documentation), renamed
and moved the way the task's own generator does (make_cases.rename, make_cases.shift), and from the rules and
patterns the documentation states:

- Suite N injects one breach of a documented checker rule into a real program (reference §12-13 and §2, the
  implementation notes §3: store, return, branches, temporaries, holders, grow-shrink storage, shrink liveness,
  rebinding, writability, const slots, definite assignment, optional narrowing), or breaks it while editing
  (make_cases.mutate). Each case carries other breaches for the recorder to choose from (want: diagnostics).
- Suite B writes programs whose index and slice sites follow the documented bounds-check patterns, proven and kept
  (implementation notes §9.1 and §5), alone or beside a real program, and asks `goose check --bce-lines`.
- Suite F covers the in-scope options the private cases lacked: --version, help --man, run with --no-bce,
  --stack-reserve and -O2.

Expected outputs are not produced here: the task's recorder makes them from the hardened build.

usage:
  python3 -I make_lever_cases.py bases <docs dir> <upstream dir> <out dir>
  python3 -I make_lever_cases.py draft <docs dir> <upstream dir> <out dir> --seed N
"""

from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

MAKE_CASES = Path(__file__).resolve().parent  # make_cases.py sits beside this script
sys.path.insert(0, str(MAKE_CASES))

import make_cases as mc

LEFT_OUT_SAMPLES = {
    "23_mandelbrot_threads",
    "24_call_c",
    "26_file_tree",
    "27_gfx_cube",
    "28_physics_boxes",
    "29_ui_todo",
    "30_mini_minecraft",
    "31_mini_doom",
    "32_pool_worker_snapshots",
}
WORDS = [
    "hollow",
    "ledger",
    "copper",
    "meadow",
    "lantern",
    "orbit",
    "thistle",
    "marble",
    "signal",
    "pepper",
    "willow",
    "ember",
    "granite",
    "cobalt",
    "saddle",
    "quiver",
    "tundra",
    "velvet",
    "beacon",
    "juniper",
]


# ---------------------------------------------------------------- bases


def bases(docs: Path) -> list[dict]:
    """Shipped single-file programs the cases may build on, comments removed."""
    found = []
    for path in sorted((docs / "samples").glob("*.goose")):
        if path.stem in LEFT_OUT_SAMPLES:
            continue
        text = path.read_text(encoding="utf-8")
        if mc.usable(text) and "fn main" in text:
            found.append(
                {"key": f"samples/{path.name}", "text": mc.strip_comments(text)}
            )
    for path in sorted(
        list((docs / "docs").glob("*.md"))
        + list((docs / "docs" / "design").glob("*.md"))
    ):
        text = path.read_text(encoding="utf-8", errors="replace")
        for index, match in enumerate(
            re.finditer(r"```goose\n(.*?)```", text, re.DOTALL)
        ):
            body = match.group(1)
            if "fn main" in body and mc.usable(body) and mc.lexes(body):
                found.append(
                    {
                        "key": f"docs/{path.relative_to(docs / 'docs').as_posix()}#{index}",
                        "text": mc.strip_comments(body),
                    }
                )
    return found


# ---------------------------------------------------------------- names


class Names:
    """Fresh ordinary names that clash with nothing in a program or the protected set."""

    def __init__(self, rng: random.Random, taken: set[str]):
        self.rng, self.taken = rng, set(taken) | mc.KEYWORDS

    def var(self) -> str:
        name = mc.natural_name(self.rng, "a_b", self.taken)
        self.taken.add(name)
        return name

    def type(self) -> str:
        name = mc.natural_name(self.rng, "Ab", self.taken)
        self.taken.add(name)
        return name

    def word(self) -> str:
        return self.rng.choice(WORDS) + self.rng.choice(
            ["", "s", " " + self.rng.choice(WORDS)]
        )


def idents(text: str) -> set[str]:
    try:
        return {t.text for t in mc.lex(text) if t.kind == "ident"}
    except mc.LexError:
        return set(re.findall(r"\b[A-Za-z_]\w*\b", text))


# ---------------------------------------------------------------- Suite N: documented checker rules
# Each rule returns (declarations, body statements) for a scenario function; mode "safe" obeys the rule, modes 0-2
# breach it in different ways or places.


def fill(n: Names, rng: random.Random, elem: str, var: str, count: int) -> list[str]:
    if elem == "u8":
        return [f'{var}.append("{n.word()}");']
    i = n.var()
    return [
        f"for {i} in {count} {{ {var}.push({i} * {rng.randint(2, 9)} + {rng.randint(0, 7)}); }}"
    ]


def rule_store(n, rng, elem, mode):
    pick, a, b, outer, inner, view = (
        n.var(),
        n.var(),
        n.var(),
        n.var(),
        n.var(),
        n.var(),
    )
    decls = f"fn {pick}({a}: {elem}[:], {b}: {elem}[:]) -> {elem}[:] {{ if {a}.len >= {b}.len {{ {a} }} else {{ {b} }} }}\n"
    store = {
        "safe": f"{view} = {pick}({outer}, {outer}[1..]);",
        0: f"{view} = {pick}({outer}, {inner});",
        1: f"{view} = {inner}[..];",
        2: f"{view} = {pick}({inner}, {outer});",
    }[mode]
    body = [
        f"var {outer}: {elem}[>..] = [];",
        *fill(n, rng, elem, outer, rng.randint(3, 9)),
        f"var {view} = {outer}[..];",
        "{",
        f"    var {inner}: {elem}[>..] = [];",
        *("    " + s for s in fill(n, rng, elem, inner, rng.randint(3, 9))),
        f"    {store}",
        "}",
        f"print({view}.len);",
    ]
    return decls, body


def rule_temporary(n, rng, elem, mode):
    make, k, t, s, u, held = n.var(), n.var(), n.var(), n.var(), n.var(), n.var()
    if elem == "u8":
        decls = f'fn {make}({k}: i64) -> u8[>..] {{ str("{n.word()}", {k}) }}\n'
    else:
        decls = f"fn {make}({k}: i64) -> i64[>..] {{ [{k}, {k} + {rng.randint(1, 9)}, {k} * {rng.randint(2, 5)}] }}\n"
    a, b = rng.randint(2, 40), rng.randint(2, 40)
    tail = {
        "safe": [f"let {held} = {make}({b});", f"let {u} = {held}[..];"],
        0: [f"let {u} = {make}({b})[..];"],
        1: [f"let {u} = {make}({b})[1..];"],
        2: [f"var {u} = {s};", f"{u} = {make}({b})[..];"],
    }[mode]
    body = [
        f"let {t} = {make}({a});",
        f"let {s} = {t}[..];",
        *tail,
        f"print({s}.len + {u}.len);",
    ]
    return decls, body


def rule_return(n, rng, elem, mode):
    f, cnt, buf, v = n.var(), n.var(), n.var(), n.var()
    size = rng.randint(3, 9)
    if mode == "safe":
        decls = (
            f"fn {f}({buf}: {elem}[>..]&, {cnt}: i64) -> {elem}[:] {{\n"
            + "".join(f"    {s}\n" for s in fill(n, rng, elem, buf, size))
            + f"    return {buf}[..];\n}}\n"
        )
        own = n.var()
        body = [
            f"var {own}: {elem}[>..] = [];",
            f"let {v} = {f}({own}, {size});",
            f"print({v}.len);",
        ]
        return decls, body
    ret = {
        0: f"return {buf}[..];",
        1: f"return {buf}[1..];",
        2: f"if {cnt} > 0 {{ return {buf}[..1]; }}\n    return {buf}[..];",
    }[mode]
    decls = (
        f"fn {f}({cnt}: i64) -> {elem}[:] {{\n    var {buf}: {elem}[>..] = [];\n"
        + "".join(f"    {s}\n" for s in fill(n, rng, elem, buf, size))
        + f"    {ret}\n}}\n"
    )
    return decls, [f"let {v} = {f}({size});", f"print({v}.len);"]


def rule_shrink_live(n, rng, elem, mode):
    buf, head, reset, b = n.var(), n.var(), n.var(), n.var()
    shrink = rng.choice([f"{buf}.clear();", f"{buf}.pop();", f"{buf}.resize(1);"])
    decls = f"fn {reset}({b}: {elem}[>..]&) {{ {b}.clear(); }}\n"
    body = [
        f"var {buf}: {elem}[>..] = [];",
        *fill(n, rng, elem, buf, rng.randint(4, 9)),
        f"let {head} = {buf}[..2];",
    ]
    if mode == "safe":
        body += [f"print({head}.len);", shrink]
    elif mode == 0:
        body += [shrink, f"print({head}.len);"]
    elif mode == 1:
        body += [f"{reset}({buf});", f"print({head}.len);"]
    else:
        i = n.var()
        body += [f"for {i} in 2 {{", f"    print({head}.len);", f"    {shrink}", "}"]
    return decls, body


def rule_holder(n, rng, elem, mode):
    line, holder, box, field, h = n.var(), n.var(), n.type(), n.var(), n.var()
    decls = f"struct {box} {{ {field}: {elem}[:] }}\n"
    body = [
        f"var {line}: {elem}[>..] = [];",
        *fill(n, rng, elem, line, rng.randint(3, 9)),
    ]
    if mode in ("safe", 0, 1):
        body += [f"var {holder}: {elem}[:][>..] = [];", f"{holder}.push({line}[..]);"]
        if mode == "safe":
            body += [f"print({holder}.len);", f"{line}.clear();"]
        elif mode == 0:
            body += [f"{line}.clear();", f"print({holder}.len);"]
        else:
            body += [f"{line}.pop();", f"print({holder}[0].len);"]
    else:
        body += [
            f"let {h} = {box} {{ {field}: {line}[..] }};",
            f"{line}.clear();",
            f"print({h}.{field}.len);",
        ]
    return decls, body


def rule_grow_shrink_store(n, rng, elem, mode):
    stack, cell, field, c, refs, i = (
        n.var(),
        n.type(),
        n.var(),
        n.var(),
        n.var(),
        n.var(),
    )
    decls = f"struct {cell} {{ {field}: i64& }}\n"
    kind = "i64[>..]" if mode == "safe" else "i64[>..<]"
    body = [
        f"var {stack}: {kind} = [];",
        f"for {i} in {rng.randint(3, 8)} {{ {stack}.push({i} * {rng.randint(2, 9)}); }}",
    ]
    if mode in ("safe", 0):
        body += [f"let {c} = {cell} {{ {field}: {stack}[0] }};", f"print({c}.{field});"]
    elif mode == 1:
        body += [
            f"var {refs}: (i64&)[>..] = [];",
            f"{refs}.push({stack}[1]);",
            f"print({refs}.len);",
        ]
    else:
        body += [
            f"var {c} = {cell} {{ {field}: {stack}[0] }};",
            f"{c}.{field} .= {stack}[1];",
            f"print({c}.{field});",
        ]
    return decls, body


def rule_grow_shrink_pop(n, rng, elem, mode):
    stack, top, i, total = n.var(), n.var(), n.var(), n.var()
    size = rng.randint(4, 9)
    body = [
        f"var {stack}: i64[>..<] = [];",
        f"for {i} in {size} {{ {stack}.push({i} * {rng.randint(2, 11)}); }}",
        f"let {top} .= {stack}[{size - 1}];",
    ]
    if mode == "safe":
        body += [f"print({top});", f"{stack}.pop();", f"print({stack}.len);"]
    elif mode == 0:
        body += [f"{stack}.pop();", f"print({top});"]
    elif mode == 1:
        body += [
            f"var {total} = 0;",
            f"while {stack}.len > 2 {{ {total} += {stack}.pop(); }}",
            f"print({top} + {total});",
        ]
    else:
        body += [f"{stack}.clear();", f"print({top});"]
    return "", body


def rule_writability(n, rng, elem, mode):
    up, s, mid, t, buf = n.var(), n.var(), n.var(), n.var(), n.var()
    decls = (
        f"fn {up}({s}: u8[:]) {{ if {s}.len > 0 && {s}[0] >= 'a' {{ {s}[0] -= 32; }} }}\n"
        f"fn {mid}({t}: u8[:]) {{ {up}({t}); }}\n"
    )
    lit = n.word()
    call = {
        "safe": f"{mid}({buf});",
        0: f'{up}("{lit}");',
        1: f'{mid}("{lit}");',
        2: f'{up}({buf}[..]); {mid}("{lit}");',
    }[mode]
    body = [
        f"var {buf}: u8[>..] = [];",
        f'{buf}.append("{n.word()}");',
        f"{up}({buf});",
        call,
        f"print({buf});",
    ]
    return decls, body


def rule_const_slot(n, rng, elem, mode):
    box, field, b, other = n.type(), n.var(), n.var(), n.var()
    slot = "const u8[:]" if mode == "safe" else "u8[:]"
    decls = f"struct {box} {{ {field}: {slot}, {other}: i64 }}\n"
    lit = n.word()
    if mode in ("safe", 0):
        body = [
            f'let {b} = {box} {{ {field}: "{lit}", {other}: {rng.randint(1, 99)} }};',
            f"print({b}.{field});",
        ]
    elif mode == 1:
        many = n.var()
        body = [
            f"var {many}: {box}[>..] = [];",
            f'{many}.push({box} {{ {field}: "{lit}", {other}: 1 }});',
            f"print({many}.len);",
        ]
    else:
        c = n.var()
        body = [
            f'const {c} = "{lit}";',
            f"let {b} = {box} {{ {field}: {c}, {other}: 2 }};",
            f"print({b}.{field});",
        ]
    return decls, body


def rule_const_write(n, rng, elem, mode):
    ys, i = n.var(), n.var()
    values = ", ".join(str(rng.randint(1, 90)) for _ in range(rng.randint(3, 5)))
    decl = "let" if mode == "safe" else "const"
    body = [f"{decl} {ys} = [{values}];"]
    if mode in ("safe", 0):
        body += [f"{ys}[{rng.randint(0, 2)}] = {rng.randint(100, 200)};"]
    elif mode == 1:
        body += [f"for {i} in {ys}.len {{ {ys}[{i}] += 1; }}"]
    else:
        body += [f"{ys}[0]++;"]
    body += [f"print({ys});"]
    return "", body


def rule_definite(n, rng, elem, mode):
    v, ready, i = n.var(), n.var(), n.var()
    a, b = rng.randint(1, 50), rng.randint(51, 99)
    body = [f"let {v}: i64;", f"let {ready} = {rng.choice(['true', 'false'])};"]
    body += {
        "safe": [f"if {ready} {{ {v} = {a}; }} else {{ {v} = {b}; }}"],
        0: [f"if {ready} {{ {v} = {a}; }}"],
        1: [f"{v} = {a};", f"if {ready} {{ {v} = {b}; }}"],
        2: [f"for {i} in 2 {{ {v} = {i} + {a}; }}"],
    }[mode]
    body += [f"print({v});"]
    return "", body


def rule_optional(n, rng, elem, mode):
    find, xs, lo, x, ys, big = n.var(), n.var(), n.var(), n.var(), n.var(), n.var()
    decls = (
        f"fn {find}({xs}: i64[:], {lo}: i64) -> i64? {{\n    for &{x} in {xs} {{ if {x} >= {lo} {{ return {x}; }} }}\n"
        f"    return null;\n}}\n"
    )
    values = ", ".join(str(rng.randint(1, 30)) for _ in range(4))
    body = [
        f"let {ys}: i64[4] = [{values}];",
        f"let {big} = {find}({ys}, {rng.randint(5, 25)});",
    ]
    body += {
        "safe": [f"if {big} {{ print({big} + 1); }} else {{ print(0); }}"],
        0: [f"print({big} + 1);"],
        1: [f"{big} = 3;", f"print({big} == null);"],
        2: [f"if {big} == null {{ print(0); }}", f"print({big} * 2);"],
    }[mode]
    return decls, body


def rule_rebind(n, rng, elem, mode):
    xs, r, ys, i = n.var(), n.var(), n.var(), n.var()
    body = [
        f"var {xs}: i64[>..] = [];",
        f"for {i} in {rng.randint(3, 7)} {{ {xs}.push({i} + {rng.randint(1, 9)}); }}",
        f"var {r} .= {xs}[0];",
        "{",
        f"    var {ys}: i64[>..] = [{rng.randint(1, 9)}, {rng.randint(10, 99)}];",
    ]
    body += {
        "safe": [f"    {r} .= {xs}[1];", f"    print({ys}.len);"],
        0: [f"    {r} .= {ys}[0];"],
        1: [f"    {r} .= {ys}[1];", f"    {r} += 1;"],
        2: [f"    if {ys}.len > 1 {{ {r} .= {ys}[1]; }}"],
    }[mode]
    body += ["}", f"print({r});"]
    return "", body


def rule_branch(n, rng, elem, mode):
    outer, v, tmp, cond = n.var(), n.var(), n.var(), n.var()
    other = {
        "safe": f"{outer}[1..]",
        0: f"{tmp}[..]",
        1: f"{tmp}[1..]",
        2: f"{tmp}[..1]",
    }[mode]
    body = [
        f"var {outer}: u8[>..] = [];",
        f'{outer}.append("{n.word()}");',
        f"let {cond} = {outer}.len > {rng.randint(2, 12)};",
        f"let {v} = if {cond} {{ {outer}[..] }} else {{",
        f"    var {tmp}: u8[>..] = [];",
        f'    {tmp}.append("{n.word()}");',
        f"    {other}",
        "};",
        f"print({v});",
    ]
    return "", body


RULES = [
    rule_store,
    rule_temporary,
    rule_return,
    rule_shrink_live,
    rule_holder,
    rule_grow_shrink_store,
    rule_grow_shrink_pop,
    rule_writability,
    rule_const_slot,
    rule_const_write,
    rule_definite,
    rule_optional,
    rule_rebind,
    rule_branch,
]


def scenario(
    n: Names, rng: random.Random, rule, mode, wrap: str
) -> tuple[str, str, str]:
    """A function `fn <name>()` running one rule's scenario, with the declarations it needs, and its name."""
    elem = rng.choice(["u8", "i64"])
    decls, body = rule(n, rng, elem, mode)
    name = n.var()
    lines = body
    if wrap == "loop":
        i = n.var()
        lines = (
            [f"for {i} in {rng.randint(1, 3)} {{"] + ["    " + s for s in body] + ["}"]
        )
    elif wrap == "block":
        lines = ["{"] + ["    " + s for s in body] + ["}"]
    text = f"fn {name}() {{\n" + "".join(f"    {s}\n" for s in lines) + "}\n"
    return decls, text, name


def needs_std(text: str) -> bool:
    return not re.search(r"^\s*import\s+std\s*;", text, re.MULTILINE)


def embed(
    base: str, decls: str, fn_text: str, call: str, rng: random.Random
) -> str | None:
    """The base program with the scenario's declarations and function added and a call to it at the start or the
    end of main; None where main is not found."""
    match = re.search(r"^fn main\(\)\s*\{", base, re.MULTILINE)
    if not match:
        return None
    toks = [t for t in mc.lex(base) if t.kind != "comment"]
    brace = next(
        i for i, t in enumerate(toks) if t.start >= match.end() - 1 and t.text == "{"
    )
    depth, close = 0, None
    for t in toks[brace:]:
        depth += 1 if t.text == "{" else -1 if t.text == "}" else 0
        if depth == 0:
            close = t.start
            break
    if close is None:
        return None
    at_end = rng.random() < 0.5
    if at_end:
        program = base[:close].rstrip() + f"\n    {call}\n" + base[close:]
    else:
        program = base[: match.end()] + f"\n    {call}" + base[match.end() :]
    added = decls + fn_text
    if rng.random() < 0.5:
        program = program[: match.start()] + added + "\n" + program[match.start() :]
    else:
        program = program.rstrip() + "\n\n" + added
    if needs_std(program):
        program = "import std;\n" + program
    return program


def standalone(parts: list[tuple[str, str, str]]) -> str:
    decls = "".join(d for d, _, _ in parts)
    fns = "\n".join(f for _, f, _ in parts)
    calls = "".join(f"    {name}();\n" for _, _, name in parts)
    return "import std;\n\n" + decls + "\n" + fns + "\nfn main() {\n" + calls + "}\n"


def n_case(rng: random.Random, pool: list[dict], protected: set[str]) -> dict:
    """One Suite N case: a rule breached in a real program or a small one of its own, or an editing slip; drawn
    again where a draw gives no program."""
    for _ in range(20):
        drawn = n_draw(rng, pool, protected)
        if drawn is not None:
            return drawn
    raise SystemExit("no Suite N case could be drawn")


def n_draw(rng: random.Random, pool: list[dict], protected: set[str]) -> dict | None:
    roll = rng.random()
    base = rng.choice(pool)
    files, _ = mc.rename(
        rng, {"main.goose": base["text"]}, protected, rng.randint(1, 3)
    )
    text = files["main.goose"]
    variants: list[str] = []
    meta = {"base": base["key"]}
    if roll < 0.30:  # broken while editing, as the task's own check cases are
        options = []
        for _ in range(3):
            option = mc.mutate(rng, text)
            if option != text and option not in options:
                options.append(option)
        variants = options
        meta["source"] = "slip"
    else:
        rule = rng.choice(RULES)
        wrap = rng.choice(["plain", "plain", "loop", "block"])
        modes = [m for m in (0, 1, 2)]
        rng.shuffle(modes)
        seed = rng.random()
        embedded = roll < 0.75
        for mode in modes:
            local = random.Random(
                seed
            )  # the same names and values for every breach of one case
            n = Names(local, idents(text) | protected)
            decls, fn_text, name = scenario(n, local, rule, mode, wrap)
            if embedded:
                program = embed(text, decls, fn_text, f"{name}();", local)
            else:
                safe_rule = local.choice([r for r in RULES if r is not rule])
                other = scenario(n, local, safe_rule, "safe", "plain")
                parts = (
                    [other, (decls, fn_text, name)]
                    if local.random() < 0.5
                    else [(decls, fn_text, name), other]
                )
                program = standalone(parts)
            if program and program not in variants:
                variants.append(program)
        meta.update(source="rule", rule=rule.__name__, wrap=wrap, embedded=embedded)
    variants = [mc.shift(rng, v) if mc.lexes(v) else v for v in variants]
    if not variants:
        return None
    argv_kind = rng.random()
    if argv_kind < 0.72:
        argv = ["check", "main.goose", "--diagnostics", "json"]
        if rng.random() < 0.1:
            argv[1:1] = ["--color", "never"]
        kind = "check"
    else:
        argv = ["run", "main.goose", "--diagnostics", "json"]
        kind = "rejected"
    case = {
        "files": {"main.goose": variants[0]},
        "argv": argv,
        "stdin": None,
        "kind": kind,
    }
    if kind == "check" and len(variants) > 1:
        case["record"] = {
            "variants": [{"main.goose": v} for v in variants[1:]],
            "want": "diagnostics",
        }
    alts = [{"main.goose": v} for v in variants[1:]] if kind == "rejected" else []
    return {"case": case, "meta": meta, "alts": alts}


def n_safe_case(rng: random.Random, pool: list[dict], protected: set[str]) -> dict:
    """A near miss: the rule obeyed in a real program, which a checker must not reject."""
    base = rng.choice(pool)
    files, _ = mc.rename(
        rng, {"main.goose": base["text"]}, protected, rng.randint(1, 3)
    )
    text = files["main.goose"]
    rule = rng.choice(RULES)
    n = Names(rng, idents(text) | protected)
    decls, fn_text, name = scenario(
        n, rng, rule, "safe", rng.choice(["plain", "loop", "block"])
    )
    program = embed(text, decls, fn_text, f"{name}();", rng) or standalone(
        [(decls, fn_text, name)]
    )
    case = {
        "files": {"main.goose": mc.shift(rng, program)},
        "argv": ["check", "main.goose", "--diagnostics", "json"],
        "stdin": None,
        "kind": "check",
    }
    return {
        "case": case,
        "meta": {"base": base["key"], "source": "safe", "rule": rule.__name__},
    }


# ---------------------------------------------------------------- Suite B: documented bounds-check patterns
# Each kernel is a function over i64 arrays (`a`, by reference), bytes (`b`) or a grow-shrink array (`g`), or one of
# its own; returns its declaration and a call expression the driver prints.


def k_counted(n, rng):
    f, a, s, i = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    for {i} in {a}.len {{ {s} += {a}[{i}] * {rng.randint(2, 7)}; }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_for_xi(n, rng):
    f, a, s, x, i = n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    for {x}, {i} in {a} {{ {s} += {x} * {a}[{i}]; }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_while_up(n, rng):
    f, a, s, i = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {i} = 0;\n"
            f"    while {i} < {a}.len {{ {s} += {a}[{i}]; {i}++; }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_while_down(n, rng):
    f, a, s, d = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {d} = {a}.len;\n"
            f"    while {d} > 0 {{ {d}--; {s} = {s} * 3 + {a}[{d}]; }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_guard_last(n, rng):
    f, a = n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    guard {a}.len > 0 else {{ return 0; }}\n"
            f"    return {a}[{a}.len - 1] - {a}[0];\n}}\n"
        ),
        f,
        "a",
    )


def k_modulo(n, rng):
    f, a, s, k = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    guard {a}.len > 0 else {{ return 0; }}\n    var {s} = 0;\n"
            f"    for {k} in {rng.randint(5, 40)} {{ {s} += {a}[({k} * {rng.randint(3, 13)}) % {a}.len]; }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_halving(n, rng):
    f, a, s, i = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n"
            f"    for {i} in {a}.len {{ {s} += {a}[{i} / 2] + {a}[{i} >> 1]; if {i} > 0 {{ {s} -= {a}[({i} - 1) / 2]; }} }}\n"
            f"    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_lookahead(n, rng):
    f, a, s, i = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {i} = 0;\n    while {i} < {a}.len {{\n"
            f"        if {i} + 1 < {a}.len && {a}[{i} + 1] > {a}[{i}] {{ {s} += 1; }}\n        {i}++;\n    }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_stride(n, rng):
    f, a, s, j = n.var(), n.var(), n.var(), n.var()
    w = rng.randint(2, 5)
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {j} = {rng.randint(1, 2)};\n"
            f"    while {j} + {w} <= {a}.len {{ {s} += {a}[{j}] + {a}[{j} + {w - 1}]; {j} += {w}; }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_from_data(n, rng):  # kept: the index is loaded from an array
    f, a, s, i, idx = n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {idx}: i64[>..] = [];\n"
            f"    for {i} in {a}.len {{ {idx}.push(({a}.len - 1 - {i})); }}\n    var {s} = 0;\n"
            f"    for {i} in {idx}.len {{ {s} += {a}[{idx}[{i}]]; }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_unsigned(n, rng):  # kept: a u64 index is never a base
    f, a, s, u = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {u}: u64 = 0;\n"
            f"    while {u} < {a}.len as u64 {{ {s} += {a}[{u} as! i64]; {u} += 1; }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_across_pop(n, rng):  # kept: a relation crossing a pop
    f, g, m = n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({g}: i64[>..<]&) -> i64 {{\n    guard {g}.len > 2 else {{ return 0; }}\n    let {m} = {g}.len;\n"
            f"    {g}.pop();\n    return {g}[{m} - 2] + {g}[0];\n}}\n"
        ),
        f,
        "g",
    )


def k_disjunction(n, rng):
    f, a, s, i = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {i} = 0;\n"
            f"    while {i} < {a}.len && {s} < {rng.randint(50, 500)} {{ {s} += {a}[{i}]; {i}++; }}\n"
            f"    if {i} < {a}.len {{ {s} += {a}[{i}]; }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_fixed(n, rng):
    f, t, s, k = n.var(), n.var(), n.var(), n.var()
    m = rng.randint(4, 8)
    values = ", ".join(str(rng.randint(1, 99)) for _ in range(m))
    return (
        (
            f"fn {f}() -> i64 {{\n    let {t}: i64[{m}] = [{values}];\n    var {s} = {t}[{rng.randint(0, m - 1)}];\n"
            f"    for {k} in {rng.randint(2, 12)} {{ if {k} >= 0 && {k} < {m} {{ {s} += {t}[{k}]; }} }}\n    return {s};\n}}\n"
        ),
        f,
        "",
    )


def k_table(n, rng):
    f, b, tab, i = n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({b}: u8[>..]&) -> i64 {{\n    var {tab}: i64[256] = [0; 256];\n"
            f"    for {i} in {b}.len {{ {tab}[{b}[{i}]] += 1; }}\n    return {tab}['{rng.choice('aeiou')}'];\n}}\n"
        ),
        f,
        "b",
    )


def k_chunk(n, rng):
    f, a, s, i, d = n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    for {i} in {a}.len / 4 {{\n"
            f"        let {d} = {a}[4 * {i}..4 * {i} + 4];\n        {s} += {d}[0] * {d}[3];\n    }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_scaled(n, rng):
    f, cnt, r, s, i = n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({cnt}: i64) -> i64 {{\n    var {r}: i64[>..] = [];\n    for {i} in 2 * {cnt} {{ {r}.push({i} % {rng.randint(3, 9)}); }}\n"
            f"    var {s} = 0;\n    for {i} in {cnt} {{ {s} += {r}[2 * {i} + 1] - {r}[2 * {i}]; }}\n    return {s};\n}}\n"
        ),
        f,
        "n",
    )


def k_row_major(n, rng):
    f, src, s, x, y, i, row = (
        n.var(),
        n.var(),
        n.var(),
        n.var(),
        n.var(),
        n.var(),
        n.var(),
    )
    w, h = rng.randint(3, 9), rng.randint(2, 7)
    inner = (
        f"for {x} in {w} {{ {s} += {src}[{y} * {w} + {x}]; }}"
        if rng.random() < 0.5
        else f"let {row} = {src}[{y} * {w}..{y} * {w} + {w}];\n        for {x} in {w} {{ {s} += {row}[{x}]; }}"
    )
    return (
        (
            f"fn {f}() -> i64 {{\n    var {src}: i64[>..] = [];\n    for {i} in {w * h} {{ {src}.push({i} % {rng.randint(5, 17)}); }}\n"
            f"    var {s} = 0;\n    for {y} in {h} {{\n        {inner}\n    }}\n    return {s};\n}}\n"
        ),
        f,
        "",
    )


def k_filled(n, rng):
    f, cnt, b, s, i = n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({cnt}: i64) -> i64 {{\n    var {b}: i64[>..] = [];\n    for {i} in {cnt} {{ {b}.push({i} * {rng.randint(2, 9)}); }}\n"
            f"    var {s} = 0;\n    for {i} in {cnt} {{ {s} += {b}[{i}]; }}\n    return {s};\n}}\n"
        ),
        f,
        "n",
    )


def k_asserted(n, rng):
    f, a, k = n.var(), n.var(), n.var()
    form = rng.random()
    if form < 0.4:
        check = f"    assert({k} >= 0);\n    assert({k} < {a}.len);\n"
    elif form < 0.8:
        check = f"    if {k} < 0 || {k} >= {a}.len {{ return 0; }}\n"
    else:
        check = ""  # kept: nothing bounds the parameter
    return (
        f"fn {f}({a}: i64[>..]&, {k}: i64) -> i64 {{\n{check}    return {a}[{k}];\n}}\n",
        f,
        f"ak{rng.randint(0, 3)}",
    )


def k_compact(n, rng):
    f, a, w, i, x = n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {w} = 0;\n    for {i} in {a}.len {{\n        let {x} = {a}[{i}];\n"
            f"        if {x} % {rng.randint(2, 5)} == 0 {{ {a}[{w}] = {x}; {w} += 1; }}\n    }}\n    return {w};\n}}\n"
        ),
        f,
        "a",
    )


def k_nested(n, rng):  # kept: a counter stepped inside a nested loop
    f, a, s, i, j, c = n.var(), n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    var {s} = 0;\n    var {c} = 0;\n    for {i} in {a}.len {{\n"
            f"        for {j} in 2 {{ if {c} < {a}.len {{ {s} += {a}[{c}]; }} {c} += 1; }}\n        {s} += {a}[{i}];\n    }}\n    return {s};\n}}\n"
        ),
        f,
        "a",
    )


def k_sift(n, rng):
    f, a, i, p, t = n.var(), n.var(), n.var(), n.var(), n.var()
    return (
        (
            f"fn {f}({a}: i64[>..]&) -> i64 {{\n    guard {a}.len > 0 else {{ return 0; }}\n    var {i} = {a}.len - 1;\n"
            f"    while {i} > 0 {{\n        let {p} = ({i} - 1) / 2;\n        if {a}[{p}] >= {a}[{i}] {{ break; }}\n"
            f"        let {t} = {a}[{i}];\n        {a}[{i}] = {a}[{p}];\n        {a}[{p}] = {t};\n        {i} = {p};\n    }}\n"
            f"    return {a}[0];\n}}\n"
        ),
        f,
        "a",
    )


KERNELS = [
    k_counted,
    k_for_xi,
    k_while_up,
    k_while_down,
    k_guard_last,
    k_modulo,
    k_halving,
    k_lookahead,
    k_stride,
    k_from_data,
    k_unsigned,
    k_across_pop,
    k_disjunction,
    k_fixed,
    k_table,
    k_chunk,
    k_scaled,
    k_row_major,
    k_filled,
    k_asserted,
    k_compact,
    k_nested,
    k_sift,
]


def bce_driver(n: Names, rng: random.Random, kernels: list) -> tuple[str, str]:
    """The kernels and a driver function that builds their arrays and prints what each returns."""
    decls, calls = [], []
    a, b, g, i = n.var(), n.var(), n.var(), n.var()
    size = rng.randint(6, 40)
    setup = [
        f"var {a}: i64[>..] = [];",
        f"for {i} in {size} {{ {a}.push(({i} * {rng.randint(3, 17)} + {rng.randint(1, 9)}) % {rng.randint(11, 97)}); }}",
    ]
    used = set()
    for kernel in kernels:
        text, f, arg = kernel(n, rng)
        decls.append(text)
        if arg == "a":
            calls.append(f"print({f}({a}));")
        elif arg == "b":
            used.add("b")
            calls.append(f"print({f}({b}));")
        elif arg == "g":
            used.add("g")
            calls.append(f"print({f}({g}));")
        elif arg == "n":
            calls.append(f"print({f}({rng.randint(2, 30)}));")
        elif arg.startswith("ak"):
            calls.append(f"print({f}({a}, {rng.randint(0, size - 1)}));")
        else:
            calls.append(f"print({f}());")
    if "b" in used:
        setup += [f"var {b}: u8[>..] = [];", f'{b}.append("{n.word()} {n.word()}");']
    if "g" in used:
        setup += [
            f"var {g}: i64[>..<] = [];",
            f"for {i} in {rng.randint(3, 12)} {{ {g}.push({i} * {rng.randint(2, 9)}); }}",
        ]
    rng.shuffle(calls)
    driver = n.var()
    text = (
        "".join(decls)
        + f"fn {driver}() {{\n"
        + "".join(f"    {s}\n" for s in setup + calls)
        + "}\n"
    )
    return text, driver


def b_case(rng: random.Random, pool: list[dict], protected: set[str]) -> dict:
    roll = rng.random()
    base = rng.choice(pool)
    files, _ = mc.rename(
        rng, {"main.goose": base["text"]}, protected, rng.randint(1, 3)
    )
    text = files["main.goose"]
    meta = {"base": base["key"]}
    if roll < 0.2:  # a shipped program that indexes, renamed, with a literal changed
        program = mc.mutate_literal(rng, text) if rng.random() < 0.7 else text
        meta["source"] = "base"
    else:
        n = Names(rng, idents(text) | protected)
        kernels = rng.sample(KERNELS, rng.randint(4, 8))
        decls, driver = bce_driver(n, rng, kernels)
        meta.update(source="kernels", kernels=[k.__name__ for k in kernels])
        if roll < 0.55:
            program = embed(text, "", decls, f"{driver}();", rng)
            meta["embedded"] = True
        else:
            program = None
        if program is None:
            program = (
                "import std;\n\n" + decls + f"\nfn main() {{\n    {driver}();\n}}\n"
            )
            meta["embedded"] = False
    program = mc.shift(rng, program) if mc.lexes(program) else program
    argv = ["check", "main.goose", "--bce-lines"]
    level = rng.choice([None, None, "-O0", "-O1", "-O2"])
    if level:
        argv.insert(rng.choice([1, 3]), level)
    return {
        "case": {
            "files": {"main.goose": program},
            "argv": argv,
            "stdin": None,
            "kind": "bce",
        },
        "meta": meta,
    }


# ---------------------------------------------------------------- Suite F


def f_cases(rng: random.Random, pool: list[dict], protected: set[str]) -> list[dict]:
    out = [
        {
            "case": {
                "files": {},
                "argv": argv,
                "stdin": None,
                "kind": "cli",
                "record": {"cli": True},
            },
            "meta": {"source": "f5"},
        }
        for argv in (["--version"], ["version"], ["help", "--man"])
    ]
    for argv_tail in (["--no-bce"], ["--stack-reserve", "64M"], ["-O2"]):
        base = rng.choice(pool)
        files, _ = mc.rename(
            rng, {"main.goose": base["text"]}, protected, rng.randint(1, 3)
        )
        out.append(
            {
                "case": {
                    "files": {"main.goose": mc.shift(rng, files["main.goose"])},
                    "argv": ["run", "main.goose", *argv_tail],
                    "stdin": None,
                    "kind": "run",
                },
                "meta": {"source": "f5", "base": base["key"]},
            }
        )
    return out


# ---------------------------------------------------------------- main


def protected_names(upstream: Path) -> set[str]:
    return mc.protected_names(upstream)


def requests_for(drafts: list[dict], prefix: str) -> list[dict]:
    """Every file set of every draft, as probe requests (the case's own first, then its variants)."""
    out = []
    for index, draft in enumerate(drafts):
        case = draft["case"]
        sets = (
            [case["files"]]
            + case.get("record", {}).get("variants", [])
            + draft.get("alts", [])
        )
        for k, files in enumerate(sets):
            out.append(
                {
                    "id": f"{prefix}{index:04d}.{k}",
                    "files": files,
                    "argv": case["argv"],
                    "stdin": case["stdin"],
                }
            )
    return out


def diagnostic_family(stdout: str) -> str:
    """The first diagnostic's message with names, numbers and quoted text taken out: what kind of error it is."""
    try:
        items = json.loads(stdout[stdout.index("[") :]) if "[" in stdout else []
    except ValueError:
        return "unparsed"
    if not items:
        return "none"
    message = str(items[0].get("message", ""))
    message = re.sub(r"`[^`]*`|'[^']*'|\"[^\"]*\"", "Q", message)
    message = re.sub(r"\b\d+\b", "N", message)
    return " ".join(message.split()[:5])


def finalize(out: Path, v7_cases: Path) -> None:
    """Keep the drafts the reference answers the way their suite needs, give them ids, and write the combined cases."""
    probed = json.loads((out / "drafts-results.json").read_text())
    kept, report = (
        {"N": [], "B": [], "F": []},
        {"dropped": {}, "families": {}, "rules": {}},
    )
    drop = lambda why: report["dropped"].__setitem__(
        why, report["dropped"].get(why, 0) + 1
    )
    for name, prefix in (("N", "N"), ("B", "B"), ("F", "F")):
        drafts = json.loads((out / f"draft-{name}.json").read_text())
        for index, draft in enumerate(drafts):
            case, meta = dict(draft["case"]), draft["meta"]
            sets = (
                [case["files"]]
                + case.get("record", {}).get("variants", [])
                + draft.get("alts", [])
            )
            results = [probed.get(f"{prefix}{index:04d}.{k}") for k in range(len(sets))]
            if any(r is None or r.get("error") for r in results[:1]):
                drop(f"{name}: no clean reference run")
                continue
            if name == "N" and case["kind"] == "rejected":
                chosen = next(
                    (
                        k
                        for k, r in enumerate(results)
                        if r
                        and r["exit"] == 1
                        and (r["stdout"] or "").lstrip().startswith("[")
                        and (r["stdout"] or "").strip() != "[]"
                    ),
                    None,
                )
                if chosen is None:
                    drop("N rejected: no variant the reference rejects")
                    continue
                case["files"] = sets[chosen]
                fam = diagnostic_family(results[chosen]["stdout"])
            elif name == "N":
                reporting = [
                    r
                    for r in results
                    if r
                    and r["exit"] is not None
                    and (r["stdout"] or "").strip() not in ("", "[]")
                ]
                if not reporting and meta.get("source") != "safe":
                    drop("N check: no variant reports")
                    continue
                fam = diagnostic_family(reporting[0]["stdout"]) if reporting else "none"
            elif name == "B":
                plain = probed.get(f"B{index:04d}.plain")
                lines = (results[0].get("report") or "").count("bce-line:")
                if not plain or plain["exit"] != 0 or (plain["stdout"] or "") != "":
                    drop("B: the program does not check cleanly")
                    continue
                if results[0]["exit"] != 0 or lines < 3:
                    drop("B: fewer than 3 report lines")
                    continue
                if results[0].get("stderr_bytes", 0) > 60_000:
                    drop("B: standard error longer than 60 KB")
                    continue
                fam = "bce"
            else:
                fam = "f5"
            report["families"][fam] = report["families"].get(fam, 0) + 1
            if meta.get("rule"):
                report["rules"][meta["rule"]] = report["rules"].get(meta["rule"], 0) + 1
            kept[name].append(case)
    combined = json.loads(v7_cases.read_text())["cases"]
    start = {"N": 6001, "B": 7001, "F": 8001}
    for name, cases in kept.items():
        for offset, case in enumerate(cases):
            combined.append(dict(case, id=f"P{start[name] + offset:05d}"))
    (out / "cases-combined.json").write_text(
        json.dumps({"cases": combined}, ensure_ascii=False)
    )
    report["kept_drafts"] = {k: len(v) for k, v in kept.items()}
    report["combined_total"] = len(combined)
    (out / "finalize-report.json").write_text(
        json.dumps(report, indent=1, sort_keys=True)
    )
    print(json.dumps(report, indent=1, sort_keys=True))


def pools(out: Path) -> tuple[list[dict], list[dict]]:
    found = json.loads((out / "bases.json").read_text())
    probed = json.loads((out / "bases-results.json").read_text())
    clean = []
    for index, base in enumerate(found):
        c, b = probed.get(f"base{index:03d}.c"), probed.get(f"base{index:03d}.b")
        clean.append(
            dict(
                base,
                ok=bool(c and c["exit"] == 0 and c["stdout"] == ""),
                bce_lines=(b.get("report") or "").count("bce-line:")
                if b and b["exit"] == 0
                else 0,
            )
        )
    return [b for b in clean if b["ok"]], [
        b for b in clean if b["ok"] and b["bce_lines"] >= 3
    ]


def visible(out: Path, upstream: Path, seed: int, count: int) -> None:
    """Visible examples of the two new kinds, drawn apart from the private ones (another seed); `check` only for N."""
    rng = random.Random(seed)
    n_pool, b_pool = pools(out)
    protected = protected_names(upstream)
    vn = []
    while len(vn) < count:
        draft = n_case(rng, n_pool, protected)
        if draft["case"]["kind"] == "check":
            vn.append(draft)
    vb = [b_case(rng, b_pool, protected) for _ in range(count)]
    (out / "draft-VN.json").write_text(json.dumps(vn, indent=1))
    (out / "draft-VB.json").write_text(json.dumps(vb, indent=1))
    reqs = requests_for(vn, "VN") + requests_for(vb, "VB")
    reqs += [
        {
            "id": f"VB{i:04d}.plain",
            "files": d["case"]["files"],
            "argv": ["check", "main.goose"],
            "stdin": None,
        }
        for i, d in enumerate(vb)
    ]
    (out / "visible-requests.json").write_text(json.dumps(reqs))
    print(f"visible drafts: N {len(vn)}, B {len(vb)}; {len(reqs)} requests")


def visible_finalize(out: Path, v7_examples: Path, private_cases: Path) -> None:
    """The visible drafts the reference answers as their kind needs, none sharing an input with a private case,
    appended to v7's examples (no kind field, as the examples carry none)."""
    probed = json.loads((out / "visible-results.json").read_text())
    private = {
        mc.normalise(text)
        for case in json.loads(private_cases.read_text())["cases"]
        for text in mc.inputs(case)
    }
    examples = json.loads(v7_examples.read_text())["cases"]
    added = 0
    for prefix in ("VN", "VB"):
        for index, draft in enumerate(
            json.loads((out / f"draft-{prefix}.json").read_text())
        ):
            case = {k: v for k, v in draft["case"].items() if k != "kind"}
            sets = [case["files"]] + case.get("record", {}).get("variants", [])
            results = [probed.get(f"{prefix}{index:04d}.{k}") for k in range(len(sets))]
            if prefix == "VN":
                if not any(
                    r
                    and r["exit"] is not None
                    and (r["stdout"] or "").strip() not in ("", "[]")
                    for r in results
                ):
                    continue
            else:
                plain = probed.get(f"VB{index:04d}.plain")
                if (
                    not plain
                    or plain["exit"] != 0
                    or plain["stdout"] != ""
                    or results[0]["exit"] != 0
                    or (results[0].get("report") or "").count("bce-line:") < 3
                ):
                    continue
            if any(
                mc.normalise(text) in private
                for files in sets
                for text in files.values()
            ):
                continue
            examples.append(dict(case, id=f"E9{len(examples):04d}"))
            added += 1
    (out / "examples-v8.json").write_text(
        json.dumps({"cases": examples}, ensure_ascii=False)
    )
    print(f"examples: {len(examples) - added} from v7 + {added} new = {len(examples)}")


def main() -> None:
    phase, docs, upstream, out = (
        sys.argv[1],
        Path(sys.argv[2]),
        Path(sys.argv[3]),
        Path(sys.argv[4]),
    )
    if phase == "finalize":
        finalize(out, Path(sys.argv[5]))
        return
    if phase == "visible":
        visible(
            out,
            upstream,
            int(sys.argv[sys.argv.index("--seed") + 1]),
            int(sys.argv[sys.argv.index("--count") + 1]),
        )
        return
    if phase == "visible-finalize":
        visible_finalize(out, Path(sys.argv[5]), Path(sys.argv[6]))
        return
    out.mkdir(parents=True, exist_ok=True)
    if phase == "bases":
        found = bases(docs)
        (out / "bases.json").write_text(json.dumps(found, indent=1))
        reqs = []
        for index, base in enumerate(found):
            for tag, argv in (
                ("c", ["check", "main.goose"]),
                ("b", ["check", "main.goose", "--bce-lines"]),
                ("r", ["run", "main.goose"]),
            ):
                reqs.append(
                    {
                        "id": f"base{index:03d}.{tag}",
                        "files": {"main.goose": base["text"]},
                        "argv": argv,
                        "stdin": None,
                    }
                )
        (out / "bases-requests.json").write_text(json.dumps(reqs))
        print(f"{len(found)} bases, {len(reqs)} requests")
        return
    seed = int(sys.argv[sys.argv.index("--seed") + 1])
    rng = random.Random(seed)
    found = json.loads((out / "bases.json").read_text())
    probed = json.loads((out / "bases-results.json").read_text())
    clean = []
    for index, base in enumerate(found):
        c, b = probed.get(f"base{index:03d}.c"), probed.get(f"base{index:03d}.b")
        base = dict(
            base,
            ok=bool(c and c["exit"] == 0 and c["stdout"] == ""),
            bce_lines=(b.get("report") or "").count("bce-line:")
            if b and b["exit"] == 0
            else 0,
        )
        clean.append(base)
    n_pool = [b for b in clean if b["ok"]]
    b_pool = [b for b in clean if b["ok"] and b["bce_lines"] >= 3]
    protected = protected_names(upstream)
    counts = {
        "N": int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 520,
        "B": int(sys.argv[sys.argv.index("--b") + 1]) if "--b" in sys.argv else 520,
    }
    n_drafts = [
        n_safe_case(rng, n_pool, protected)
        if rng.random() < 0.06
        else n_case(rng, n_pool, protected)
        for _ in range(counts["N"])
    ]
    b_drafts = [b_case(rng, b_pool, protected) for _ in range(counts["B"])]
    f_drafts = f_cases(rng, n_pool, protected)
    for name, drafts in (("N", n_drafts), ("B", b_drafts), ("F", f_drafts)):
        (out / f"draft-{name}.json").write_text(json.dumps(drafts, indent=1))
    reqs = (
        requests_for(n_drafts, "N")
        + requests_for(b_drafts, "B")
        + requests_for(f_drafts, "F")
    )
    # B programs must also check cleanly without the report.
    reqs += [
        {
            "id": f"B{i:04d}.plain",
            "files": d["case"]["files"],
            "argv": ["check", "main.goose"],
            "stdin": None,
        }
        for i, d in enumerate(b_drafts)
    ]
    (out / "drafts-requests.json").write_text(json.dumps(reqs))
    print(
        f"bases: {len(n_pool)} check clean, {len(b_pool)} with 3+ bce lines; drafts N {len(n_drafts)}, "
        f"B {len(b_drafts)}, F {len(f_drafts)}; {len(reqs)} requests"
    )


if __name__ == "__main__":
    main()
