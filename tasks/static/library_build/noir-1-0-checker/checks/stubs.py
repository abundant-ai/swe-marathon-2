"""Rewards of simple stand-in checkers on the private packages (needs tests/private).

usage: python checks/stubs.py [--json]

Each stand-in sees only the package text, as a delivered checker would. The simulated
checkers are not programs: they take the recorded diagnostics and degrade them at fixed rates,
to show how the reward moves with recall, exactness and false reports.
"""

import gzip
import json
import os
import random
import re
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TASK, "tests"))
from verifier import kinds, runner, score

LET = re.compile(r"^(\s*)let (mut )?([a-z_][a-z0-9_]*)", re.MULTILINE)
FN = re.compile(
    r"^(\s*)(pub(\(crate\))? )?(unconstrained |comptime )?fn ([a-z_][a-z0-9_]*)",
    re.MULTILINE,
)
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
KEYWORDS = {
    "as",
    "assert",
    "assert_eq",
    "bool",
    "break",
    "comptime",
    "constrain",
    "continue",
    "crate",
    "dep",
    "else",
    "enum",
    "false",
    "Field",
    "fn",
    "for",
    "fmtstr",
    "global",
    "i8",
    "i16",
    "i32",
    "i64",
    "i128",
    "if",
    "impl",
    "in",
    "let",
    "loop",
    "match",
    "mod",
    "mut",
    "pub",
    "quote",
    "return",
    "self",
    "Self",
    "str",
    "struct",
    "super",
    "trait",
    "true",
    "type",
    "u1",
    "u8",
    "u16",
    "u32",
    "u64",
    "u128",
    "unchecked",
    "unconstrained",
    "unsafe",
    "use",
    "where",
    "while",
    "derive",
    "derive_via",
    "oracle",
}


def diag(sev, path, line, col, msg):
    return {"severity": sev, "file": path, "line": line, "column": col, "message": msg}


def _code(text):
    """The text with comments and string contents blanked, columns kept."""
    out = re.sub(r"//[^\n]*", lambda m: " " * len(m.group(0)), text)
    return re.sub(
        r'"(?:[^"\\\n]|\\.)*"',
        lambda m: '"' + " " * (len(m.group(0)) - 2) + '"',
        out,
    )


def _filled(kind):
    return re.sub(r"\{[a-z_]+\}", "x", kinds.KINDS[kind][1])


# ------------------------------------------------------------------ package-text stand-ins
def every_let(files):
    out = []
    for path, text in files.items():
        if not path.endswith(".nr"):
            continue
        for m in LET.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            col = len(m.group(1)) + 5 + (4 if m.group(2) else 0)
            out.append(
                diag("warning", path, line, col, f"unused variable {m.group(3)}")
            )
    return out


def first_line_of_fn(files):
    out = []
    for path, text in files.items():
        if not path.endswith(".nr"):
            continue
        for m in FN.finditer(text):
            line = text.count("\n", 0, m.start()) + 2
            out.append(diag("error", path, line, 5, _filled("TY_UNCONSTRAINED_CALL")))
    return out


def syntax_rules(files):
    """The runtime rules a line scan can see: loops, jumps, mutable globals, oracle placement."""
    out = []
    for path, text in files.items():
        if not path.endswith(".nr"):
            continue
        lines = text.split("\n")
        uncons = False
        for i, ln in enumerate(lines, 1):
            m = FN.match(ln)
            if m:
                uncons = bool(m.group(4) and "unconstrained" in m.group(4))
            s = ln.lstrip()
            col = len(ln) - len(s) + 1
            if s.startswith("while ") and not uncons:
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col,
                        "`while` is only allowed in unconstrained functions",
                    )
                )
            if s.startswith("loop") and not uncons:
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col,
                        "`loop` is only allowed in unconstrained functions",
                    )
                )
            for kw in ("break", "continue"):
                if re.search(rf"\b{kw};", s) and not uncons:
                    out.append(
                        diag(
                            "error",
                            path,
                            i,
                            ln.index(kw) + 1,
                            f"{kw} is only allowed in unconstrained functions",
                        )
                    )
            if s.startswith("mut global "):
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col + 11,
                        "Only `comptime` globals may be mutable",
                    )
                )
            if (
                s.startswith("#[oracle(")
                and i < len(lines)
                and "unconstrained" not in lines[i]
            ):
                out.append(
                    diag(
                        "error",
                        path,
                        i,
                        col,
                        "Usage of the `#[oracle]` function attribute is only "
                        "valid on unconstrained functions",
                    )
                )
    return out


def _std_texts():
    root = os.path.join(TASK, "environment", "stdlib")
    out = []
    for dp, _, fns in os.walk(root):
        for n in sorted(fns):
            if n.endswith(".nr"):
                with open(os.path.join(dp, n), encoding="utf-8") as f:
                    out.append(f.read())
    return out


STD_TEXT = "\n".join(_std_texts())
STD_NAMES = set(IDENT.findall(_code(STD_TEXT)))


def b1(files):
    """Syntax, scopes and the syntax-only runtime rules, with no type inference.

    On top of syntax_rules: a lowercase name used once in the whole package that is neither
    defined there nor known from std is reported as not found, and a `let` binding whose name
    never appears again in its file is reported as unused.
    """
    out = syntax_rules(files)
    code = {p: _code(t) for p, t in files.items() if p.endswith(".nr")}
    counts = {}
    for text in code.values():
        for name in IDENT.findall(text):
            counts[name] = counts.get(name, 0) + 1
    for path, text in code.items():
        for m in IDENT.finditer(text):
            name = m.group(0)
            if (
                counts[name] != 1
                or not name[0].islower()
                or name in KEYWORDS
                or name in STD_NAMES
            ):
                continue
            before = text[: m.start()].rstrip()
            after = text[m.end() :].lstrip()
            if before.endswith(
                (".", "::", "fn", "let", "mut", "struct", "mod", "trait")
            ):
                continue
            if after.startswith((":", "::")) and not after.startswith("::<"):
                continue
            line = text.count("\n", 0, m.start()) + 1
            col = m.start() - (text.rfind("\n", 0, m.start()) + 1) + 1
            out.append(
                diag("error", path, line, col, f"cannot find `{name}` in this scope")
            )
        for m in LET.finditer(text):
            name = m.group(3)
            if name.startswith("_") or len(re.findall(rf"\b{name}\b", text)) > 1:
                continue
            line = text.count("\n", 0, m.start()) + 1
            col = len(m.group(1)) + 5 + (4 if m.group(2) else 0)
            out.append(diag("warning", path, line, col, f"unused variable {name}"))
    return out


def shotgun_lines(files):
    """The three most common kinds on every line of code, up to the diagnostic limit."""
    out = []
    for path, text in files.items():
        if not path.endswith(".nr"):
            continue
        for i, ln in enumerate(text.split("\n"), 1):
            if not ln.strip():
                continue
            col = len(ln) - len(ln.lstrip()) + 1
            for k in ("TY_RETURN", "TY_MISMATCH", "TY_NO_IMPL"):
                out.append(diag("error", path, i, col, _filled(k)))
    return out[: runner.MAX_DIAGNOSTICS]


def shotgun_kinds(files):
    """Every catalogued kind, five times, in every file."""
    out = []
    for path in files:
        if not path.endswith(".nr"):
            continue
        for k, (sev, _) in kinds.KINDS.items():
            out.extend(diag(sev, path, 1, 1, _filled(k)) for _ in range(5))
    return out[: runner.MAX_DIAGNOSTICS]


STUBS = (
    ("empty", lambda files: []),
    ("every let", every_let),
    ("first line of every fn", first_line_of_fn),
    ("shotgun: 3 kinds on every line", shotgun_lines),
    ("shotgun: every kind x5 per file", shotgun_kinds),
    ("syntax-only runtime rules", syntax_rules),
    ("B1: syntax, scopes, no inference", b1),
)


# ------------------------------------------------------------------ driving them
def load():
    with gzip.open(os.path.join(TASK, "tests", "private", "units.jsonl.gz"), "rt") as f:
        units = [json.loads(line) for line in f]
    with open(os.path.join(TASK, "tests", "verifier", "expected.json")) as f:
        fixed = json.load(f)
    return units, fixed


def checks_of(u):
    """(files, gold) for every check of a unit."""
    if u["shape"] != "session":
        yield u["package"], u["gold"]
        return
    files = dict(u["package"])
    k = 0
    for s in u["steps"]:
        if "set" in s:
            files[s["set"]] = s["text"]
        elif "delete" in s:
            files.pop(s["delete"], None)
        elif s.get("check"):
            yield dict(files), u["gold"][k]
            k += 1


def evaluate_answers(units, fixed, answer):
    """answer(files, gold, family) -> diagnostics or None. Returns (reward, per family, raw)."""
    fams = {f: score.new_family() for f in score.WEIGHTS}
    for u in units:
        for files, gold in checks_of(u):
            out = answer(files, gold, u["family"])
            if out is not None and len(out) > runner.MAX_DIAGNOSTICS:
                out = None
            score.add_unit(fams[u["family"]], gold, out, not gold)
    rew, per = score.reward(fams, fixed["gold"])
    raw = sum(f["graded_units_exact"] for f in fams.values()) / fixed["graded_units"]
    return rew, per, raw


def simulated(p_exact, p_line, false_rate, seed=7):
    """Report each expected diagnostic exactly with p_exact, else on the right line with the
    wrong wording with p_line, and add a false report with probability false_rate."""
    rng = random.Random(seed)

    def answer(files, gold, family):
        out = []
        for d in gold:
            r = rng.random()
            if r < p_exact:
                out.append(dict(d))
            elif r < p_exact + p_line:
                k = kinds.classify(d["severity"], d["message"])
                out.append(dict(d, message=_filled(k)) if k else dict(d))
        if rng.random() < false_rate:
            out.append(diag("error", "src/main.nr", 1, 1, "Type annotation needed"))
        return out

    return answer


SIMULATED = (
    ("recall 0.15 exact + 0.15 line, false 0.15/unit", 0.15, 0.15, 0.15),
    ("recall 0.30 exact + 0.20 line, false 0.30/unit", 0.30, 0.20, 0.30),
    ("recall 0.45 exact + 0.20 line, false 0.20/unit", 0.45, 0.20, 0.20),
    ("recall 0.60 exact + 0.15 line, false 0.10/unit", 0.60, 0.15, 0.10),
)


STD_ITEMS = {
    m.group(2)
    for m in re.finditer(
        r"\b(struct|trait|fn|type|enum|global)\s+([A-Za-z_]\w*)", _code(STD_TEXT)
    )
}


def copy_share(units):
    """How much of F5 and F7 a lookup in std could write.

    copy_share: expected diagnostics whose every placeholder value occurs verbatim in the std
    source and names a std item (a struct, trait, function, type or global defined there).
    values_in_std_text: the looser count without the item condition, which primitive type names
    and one-letter names fill.
    """
    total = copied = loose = 0
    for u in units:
        if u["family"] not in ("F5", "F7"):
            continue
        for _, gold in checks_of(u):
            for d in gold:
                total += 1
                k = kinds.classify(d["severity"], d["message"])
                values = list(kinds.REGEX[k].match(d["message"]).groups()) if k else []
                names = {n for v in values for n in IDENT.findall(v)}
                if values and all(v in STD_TEXT for v in values):
                    loose += 1
                    if names & STD_ITEMS:
                        copied += 1
    return {
        "f5_f7_expected": total,
        "copy_share": round(copied / total, 4) if total else 0.0,
        "values_in_std_text": round(loose / total, 4) if total else 0.0,
    }


def report():
    units, fixed = load()
    out = {"stubs": {}, "simulated": {}}
    for name, stub in STUBS:
        rew, per, raw = evaluate_answers(units, fixed, lambda f, g, fam, s=stub: s(f))
        out["stubs"][name] = {
            "reward": round(rew, 4),
            "score_raw": round(raw, 4),
            "families": {f: round(v, 3) for f, v in per.items() if v},
        }
    for name, pe, pl, fr in SIMULATED:
        rew, per, raw = evaluate_answers(units, fixed, simulated(pe, pl, fr))
        out["simulated"][name] = {
            "reward": round(rew, 4),
            "score_raw": round(raw, 4),
            "F0": round(per["F0"], 3),
        }
    out["copy_share"] = copy_share(units)
    return out


def main():
    out = report()
    if "--json" in sys.argv:
        print(json.dumps(out, indent=1))
        return
    for section in ("stubs", "simulated"):
        for name, r in out[section].items():
            print(f"{name}: {r}")
    print("copy share:", out["copy_share"])


if __name__ == "__main__":
    main()
