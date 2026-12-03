"""Areas, weights and the choice of the checked project pairs.

A pair is a project that checks clean and a counterpart that differs from it in a few places. It
belongs to one area (F0-F10): F0 is a syntax slip in a core-subset script; otherwise the area is
the one of the counterpart's error code (the table below), and a generic code such as
`incompatible-type` takes the area of the topic the pair was written about. Pairs come in three
kinds:
- single: the counterpart has exactly one error;
- multi: two to four single pairs of one area joined into a six- to eight-file project, each part
  in its own folder, with clean modules beside them and an index module that imports every part;
  the counterpart has exactly the parts' errors;
- dense: five to eight single pairs of one area joined into one project of at most eight files,
  some of them sharing one file; the counterpart has exactly the parts' errors.
A pair counts when both projects come out exactly as Flow 0.343.0 printed them. The reward is the
weighted sum over the areas of (pairs that count / pairs of the area).

Where a pair comes from (its source) is one of: `upstream` (reduced from Flow's own upstream
checks), `mutation` (a seeded edit of such a reduction's clean project), `generator` (a generated
program), `template` (a short targeted program), `deep` (a 40- to 120-line generated program in
which the wrong value reaches the error through inferred types), `multi` and `dense`. The choice
limits each area's share of upstream lineage (upstream, mutation, and larger pairs with such a
part), of short template singles, and of STRUCTURAL codes, which a checker can place from the
syntax and name resolution alone.
"""

import json
import re

from flowcheck.slips import pragmas  # noqa: F401 - the checked set uses only pragmas examples show

FAMILIES = ["F0", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10"]

# Points out of 100: F0 is a fixed floor for a parser-only submission; F1-F10 follow the frequency
# of their error codes in Flow's own upstream checks, with objects (F2) and unions and
# refinements (F5) weighted up.
POINTS = {
    "F0": 10,
    "F1": 11,
    "F2": 15,
    "F3": 9,
    "F4": 10,
    "F5": 14,
    "F6": 6,
    "F7": 6,
    "F8": 8,
    "F9": 8,
    "F10": 3,
}

AREA_NAMES = {
    "F0": "syntax slips in core-subset scripts",
    "F1": "primitives, literals, operators, names and constant conditions",
    "F2": "objects, exactness, spreads, indexers, utility types and property access",
    "F3": "functions, calls, tuples, arrays and function annotations",
    "F4": "generics, bounds, variance and implicit instantiation",
    "F5": "unions, intersections, refinements and type guards",
    "F6": "classes, interfaces and this",
    "F7": "modules, imports, exports, .js.flow files and library definitions",
    "F8": "React components, hooks and render types",
    "F9": "enums, opaque types, match and declare",
    "F10": "suppressions, lints set to error and strict mode",
}

PAIRS_PER_FAMILY = 50

CODES = {
    "F1": "constant-condition invalid-compare unsafe-arithmetic unsafe-addition reassign-const "
    "cannot-resolve-name reference-before-declaration name-already-bound unreachable-code "
    "illegal-assert-operator bigint-unsupported invalid-bigint cannot-delete invalid-in-lhs "
    "invalid-in-rhs",
    "F2": "prop-missing incompatible-exact illegal-key invalid-computed-prop cannot-write cannot-read "
    "not-an-object object-this-reference deprecated-utility incompatible-indexer "
    "invalid-prop-access",
    "F3": "not-a-function extra-arg invalid-tuple-arity invalid-tuple-index missing-local-annot "
    "invalid-this-arg missing-function-type-param-name invalid-tuple-map",
    "F4": "incompatible-variance underconstrained-implicit-instantiation missing-type-arg "
    "unsupported-variance-annotation recursive-definition invalid-type-arg invalid-mapped-type "
    "invalid-keyof",
    "F5": "function-predicate incompatible-type-guard invalid-type-guard unrecognized-assertion-call",
    "F6": "uninitialized-instance-property uninitialized-property duplicate-class-member "
    "invalid-abstract invalid-override invalid-constructor illegal-this invalid-declare-class",
    "F7": "cannot-resolve-module missing-export invalid-export duplicate-module libdef-override "
    "signature-verification-failure invalid-exported-annotation type-as-value value-as-type "
    "import-type-as-value import-value-as-type missing-platform-support",
    "F8": "invalid-render",
    "F9": "invalid-enum invalid-exhaustive-check",
    "F10": "lint-setting unused-promise unclear-type untyped-import untyped-type-import "
    "unsafe-getters-setters unnecessary-optional-chain unnecessary-invariant deprecated-type "
    "implicit-inexact-object ambiguous-object-type unused-suppression",
}
CODE_FAMILY = {c: f for f, cs in CODES.items() for c in cs.split()}
PREFIX_FAMILY = [
    ("react-", "F8"),
    ("match-", "F9"),
    ("enum-", "F9"),
    ("sketchy-", "F10"),
]

# Codes a checker can place from the syntax and name resolution alone, with no type inference.
STRUCTURAL_CODES = {
    # names and scopes
    "cannot-resolve-name",
    "reference-before-declaration",
    "name-already-bound",
    "reassign-const",
    "cannot-reassign",
    "unreachable-code",
    # modules: what a module exports, imports and declares
    "cannot-resolve-module",
    "missing-export",
    "invalid-export",
    "duplicate-module",
    "import-type-as-value",
    "import-value-as-type",
    "type-as-value",
    "value-as-type",
    "nonstrict-import",
    "untyped-import",
    "untyped-type-import",
    # where an annotation is required, or a form is not allowed
    "missing-local-annot",
    "missing-empty-array-annot",
    "missing-function-type-param-name",
    "unsupported-syntax",
    "unsupported-variance-annotation",
    "illegal-this",
    "illegal-typeof",
    "invalid-declare-class",
    "duplicate-class-member",
    # lints read off the source text
    "unclear-type",
    "deprecated-type",
    "deprecated-utility",
    "internal-type",
    "unsafe-getters-setters",
    "lint-setting",
}
STRUCTURAL_PREFIXES = ("react-rule-hook",)

LINEAGE_SOURCES = {"upstream", "mutation", "multi"}

# Choice limits for the checked set (the pool the images record from uses looser ones).
FINAL_LIMITS = {
    "per_family": PAIRS_PER_FAMILY,  # pairs per area, every kind together
    "code": 7,  # one error code per area
    "lifted_code": 20,  # incompatible-* and prop-missing per area
    "template": 2,  # pairs written from one template
    "deep_template": 8,  # deep programs written from one shape
    "base": 2,  # pairs sharing one clean project (with different codes)
    "signature": 6,  # counterparts with the same error signature, over all areas
    "feature": 2,  # pairs using each listed feature, over all areas
    "multi": 8,  # larger pairs (two to four errors, six to eight files) per area F2-F9
    "dense": 6,  # dense pairs (five to eight errors) per area F1-F9
    "dense_min": 3,  # and at least this many where the recording allows
    # shares of each area's pairs, at most
    "shares": {"lineage": 0.30, "template": 0.15, "structural": 0.25},
}
MULTI_FAMILIES = ["F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9"]
DENSE_FAMILIES = ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9"]
DENSE_ERRORS = (5, 8)
SHARED_FAMILIES = [f for f in FAMILIES if f != "F0"]

LINT_CODES = set(CODES["F10"].split()) | {"nonstrict-import"}

FEATURES = [
    ("opt:react.runtime", None),
    ("opt:no_unchecked_indexed_access", None),
    ("opt:enums", None),
    ("opt:component_syntax", None),
    ("opt:all", None),
    ("section:strict", None),
    ("section:lints", None),
    ("js.flow", None),
    ("flow-strict", re.compile(r"@flow\s+strict")),
    (
        "commonjs",
        re.compile(r"\brequire\(|\bmodule\.exports\b|^\s*exports\.\w", re.MULTILINE),
    ),
    ("suppression", re.compile(r"\$Flow(FixMe|ExpectedError|Ignore|Issue)")),
    (
        "component",
        re.compile(
            r"^\s*(export\s+)?(default\s+)?(declare\s+)?component\s+[A-Za-z_$]",
            re.MULTILINE,
        ),
    ),
    (
        "hook",
        re.compile(
            r"^\s*(export\s+)?(default\s+)?hook\s+use|\buse[A-Z]\w*\(", re.MULTILINE
        ),
    ),
    ("enum", re.compile(r"^\s*(export\s+)?enum\s+[A-Za-z_$]", re.MULTILINE)),
    ("opaque", re.compile(r"\bopaque\s+type\b")),
    ("match", re.compile(r"\bmatch\s*\([^\n]*\)\s*\{")),
    ("es-import", re.compile(r"^\s*import\s", re.MULTILINE)),
    ("multi-file", None),
]

# Every feature above is listed in the instructions, so the checked set uses each of them.
STATED_FEATURES = [name for name, _ in FEATURES]


def code_family(code):
    """The area of a specific error code, or None for a generic one."""
    if code in CODE_FAMILY:
        return CODE_FAMILY[code]
    for prefix, fam in PREFIX_FAMILY:
        if code.startswith(prefix):
            return fam
    return None


def lifted(code):
    return code.startswith("incompatible-") or code == "prop-missing"


def structural(code):
    """True for a code (or every code of a 'multi:'/'dense:' list) placeable without inference."""
    if code.startswith(("multi:", "dense:")):
        parts = code.split(":", 1)[1].split(",")
        return all(structural(c) for c in parts)
    return code in STRUCTURAL_CODES or code.startswith(STRUCTURAL_PREFIXES)


def parse_flowconfig(text):
    sections, cur = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = line[1:-1].strip()
            sections.setdefault(cur, [])
        elif cur is not None:
            sections[cur].append(line)
    return sections


def features(files):
    """The listed features a project uses."""
    got = set()
    sources = {p: t for p, t in files.items() if p != ".flowconfig"}
    cfg = parse_flowconfig(files.get(".flowconfig", ""))
    for line in cfg.get("options", []):
        key = line.split("=", 1)[0].strip()
        got.add("opt:" + key)
    for sec in ("version", "strict", "lints"):
        if cfg.get(sec):
            got.add("section:" + sec)
    if any(p.endswith(".js.flow") for p in sources):
        got.add("js.flow")
    if len(sources) > 1:
        got.add("multi-file")
    text = "\n".join(sources.values())
    for name, rx in FEATURES:
        if rx is not None and rx.search(text):
            got.add(name)
    return got


def pair_family(source, topic, code):
    """The area of an eligible single pair from its counterpart's error code."""
    if source == "generator" and topic == "F0":
        return "F0" if code == "" else None
    if not code:
        return None
    return code_family(code.split(",")[0]) or topic


def kind_of(parts):
    """'single' without parts, 'dense' for five to eight parts, 'multi' otherwise."""
    if not parts:
        return "single"
    return "dense" if len(parts) >= DENSE_ERRORS[0] else "multi"


def eligible(clean_sig, broken_sig, parts=None):
    """A clean project with no error and a counterpart with exactly one error, or, for the larger
    kinds, exactly the errors of its parts: `parts` is the list of their codes, matched as a
    multiset against the counterpart's errors (two to four for `multi`, five to eight for
    `dense`)."""
    if (
        clean_sig is None
        or broken_sig is None
        or clean_sig["passed"] is not True
        or clean_sig["exit"] != 0
        or clean_sig["errors"]
        or broken_sig["exit"] != 2
        or broken_sig["passed"] is not False
    ):
        return False
    if parts is None:
        return len(broken_sig["errors"]) == 1
    if not 2 <= len(parts) <= DENSE_ERRORS[1]:
        return False
    got = sorted(",".join(e[0]) for e in broken_sig["errors"])
    return got == sorted(parts)


def broken_code(broken_sig):
    return ",".join(broken_sig["errors"][0][0])


def broken_codes(broken_sig):
    """Every error code the counterpart reports ("" for an error without a code)."""
    out = set()
    for e in broken_sig["errors"]:
        out.update(e[0] or [""])
    return out


def lineage(p):
    """True for a pair of upstream lineage: reduced from upstream, a mutation of such a
    reduction, a multi pair, or a dense pair with such a part."""
    return bool(p.get("lineage")) or p["source"] in LINEAGE_SOURCES


def template_single(p):
    return p["source"] == "template" and p.get("kind", "single") == "single"


def shares(chosen):
    """{family: {share name: fraction of the family's pairs}} for a choice."""
    out = {}
    for f, ps in chosen.items():
        n = len(ps)
        out[f] = {
            "pairs": n,
            "lineage": round(sum(lineage(p) for p in ps) / n, 4) if n else 0.0,
            "template": round(sum(template_single(p) for p in ps) / n, 4) if n else 0.0,
            "structural": round(sum(structural(p["code"]) for p in ps) / n, 4)
            if n
            else 0.0,
            "near_miss": round(sum(bool(p.get("near_miss")) for p in ps) / n, 4)
            if n
            else 0.0,
            "dense": sum(p.get("kind") == "dense" for p in ps),
            "multi": sum(p.get("kind") == "multi" for p in ps),
            "deep": sum(p["source"] == "deep" for p in ps),
        }
    return out


def _cap(share, budget):
    return int(share * budget + 1e-9)


def _choose_once(order, limits, budget):
    chosen = {f: [] for f in FAMILIES}
    taken = set()
    code_used, tmpl_used, base_used, sig_used, feat_used = {}, {}, {}, {}, {}
    share_used = {}
    caps = {
        f: {k: _cap(v, budget[f]) for k, v in limits["shares"].items()}
        for f in FAMILIES
    }

    def flags(p):
        f = p["family"]
        out = []
        if f in SHARED_FAMILIES:
            if lineage(p):
                out.append("lineage")
            if template_single(p):
                out.append("template")
            if structural(p["code"]):
                out.append("structural")
        return out

    def ok(p):
        f, c, kind = p["family"], p["code"], p.get("kind", "single")
        if p["id"] in taken or len(chosen[f]) >= budget[f]:
            return False
        if kind == "single" and f != "F0":
            cap = limits["lifted_code"] if lifted(c) else limits["code"]
            if code_used.get((f, c), 0) >= cap:
                return False
        if any(share_used.get((f, k), 0) >= caps[f][k] for k in flags(p)):
            return False
        tkey = p.get("template") or ""
        if tkey:
            tcap = (
                limits["deep_template"] if p["source"] == "deep" else limits["template"]
            )
            if tmpl_used.get(tkey, 0) >= tcap:
                return False
        codes_of_base = base_used.get(p["base"], set())
        if len(codes_of_base) >= limits["base"] or (c in codes_of_base and f != "F0"):
            return False
        return not sig_used.get(p["sigkey"], 0) >= limits["signature"]

    def take(p):
        f, c = p["family"], p["code"]
        chosen[f].append(p)
        taken.add(p["id"])
        code_used[(f, c)] = code_used.get((f, c), 0) + 1
        for k in flags(p):
            share_used[(f, k)] = share_used.get((f, k), 0) + 1
        if p.get("template"):
            tmpl_used[p["template"]] = tmpl_used.get(p["template"], 0) + 1
        base_used.setdefault(p["base"], set()).add(c)
        sig_used[p["sigkey"]] = sig_used.get(p["sigkey"], 0) + 1
        for feat in p["features"]:
            feat_used[feat] = feat_used.get(feat, 0) + 1

    # The larger kinds first: dense pairs up to their minimum, then multi pairs, then the rest of
    # the dense pairs, each by (prio, id).
    for kind, fams, cap in (
        ("dense", DENSE_FAMILIES, limits["dense_min"]),
        ("multi", MULTI_FAMILIES, limits["multi"]),
        ("dense", DENSE_FAMILIES, limits["dense"]),
    ):
        for f in fams:
            have = sum(1 for p in chosen[f] if p.get("kind") == kind)
            for p in order:
                if have >= cap:
                    break
                if p["family"] == f and p.get("kind") == kind and ok(p):
                    take(p)
                    have += 1
    singles = [p for p in order if p.get("kind", "single") == "single"]
    # The listed features next, so each is used by some chosen pairs.
    for name in STATED_FEATURES:
        for p in singles:
            if feat_used.get(name, 0) >= limits["feature"]:
                break
            if name in p["features"] and ok(p):
                take(p)
    # Then each area round-robin over its codes; incompatible-* and prop-missing take two turns,
    # and near-miss programs come first within a code.
    for f in FAMILIES:
        by_code = {}
        for p in singles:
            if p["family"] == f and p["id"] not in taken:
                by_code.setdefault(p["code"], []).append(p)
        for lst in by_code.values():
            lst.sort(key=lambda p: (0 if p.get("near_miss") else 1, p["prio"], p["id"]))
        codes = sorted(by_code, key=lambda c: (0 if lifted(c) else 1, c))
        progress = True
        while len(chosen[f]) < budget[f] and progress:
            progress = False
            for c in codes:
                turns = 2 if lifted(c) else 1
                lst = by_code[c]
                while turns and lst and len(chosen[f]) < budget[f]:
                    p = lst.pop(0)
                    if ok(p):
                        take(p)
                        turns -= 1
                        progress = True
    return chosen


def choose(cands, limits):
    """Choose pairs per area under the limits. `cands` are eligible pairs, each a dict with id,
    family, code, kind, source, lineage, template, base, features (a set), sigkey, prio and
    near_miss; the choice depends only on these, so it is the same wherever it is made.

    The shares are fractions of each area's final size, which the choice itself decides: an area
    that cannot be filled is chosen again with its own size as the budget, until every area's
    shares hold. Returns {family: [pair, ...]}."""
    order = sorted(cands, key=lambda p: (p["prio"], p["id"]))
    budget = {f: limits["per_family"] for f in FAMILIES}
    for _ in range(200):
        chosen = _choose_once(order, limits, budget)
        short = {f: len(chosen[f]) for f in FAMILIES if len(chosen[f]) < budget[f]}
        if not short:
            return chosen
        budget.update(short)
    return chosen


def sigkey(broken_sig):
    return json.dumps(broken_sig["errors"], sort_keys=True)
