"""Areas, weights and the choice of the checked project pairs.

A pair is a project that checks clean and a counterpart that differs from it in a few places.
Most counterparts are one edit away and have exactly one error. A larger kind (`multi`) joins two
to four such projects of one area, each in its own folder, with clean modules beside them: six to
eight files, where every joined part keeps its own error, so the counterpart has two to four.
A pair counts when both projects come out exactly as Flow 0.343.0 printed them. Each pair belongs
to one area (F0-F10): F0 is a syntax slip in a core-subset script; otherwise the area is the one
of the counterpart's error code (the table below), and a generic code such as
`incompatible-type` takes the area of the topic the pair was written about.

The reward is the weighted sum over the areas of (pairs that count / pairs of the area). The
weights and the number of pairs per area are fixed here.
"""

import json
import re

FAMILIES = ["F0", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10"]

# Points out of 100: F0 fixed at 7; F1-F10 share 93 by the frequency of their error codes in
# Flow's own upstream checks, with objects (F2) and unions and refinements (F5) weighted up.
POINTS = {
    "F0": 7,
    "F1": 12,
    "F2": 16,
    "F3": 9,
    "F4": 10,
    "F5": 15,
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

# Choice limits for the checked set (the pool the images record from uses looser ones).
FINAL_LIMITS = {
    "per_family": PAIRS_PER_FAMILY,
    # pairs reduced from Flow's own upstream checks, per area; generics, unions and classes keep
    # more because few other sources reach their codes
    "upstream": {"default": 15, "F4": 25, "F5": 25, "F6": 25},
    "code": 7,  # one error code per area
    "lifted_code": 20,  # incompatible-* and prop-missing per area
    "shallow": 10,  # scope, lint and hook-rule codes together, per area F1-F9
    "template": 2,  # pairs written from one template
    "base": 2,  # pairs sharing one clean project (with different codes)
    "signature": 6,  # counterparts with the same error signature, over all areas
    "feature": 2,  # pairs using each feature the brief names, over all areas
    "multi": 10,  # larger pairs (several errors, six to eight files), per area F2-F9
}
MULTI_FAMILIES = ["F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9"]

SCOPE_CODES = {
    "cannot-resolve-name",
    "reference-before-declaration",
    "name-already-bound",
    "reassign-const",
}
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

# Every feature above is named in the brief, so the checked set uses each of them.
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


def shallow(code):
    return (
        code in SCOPE_CODES
        or code in LINT_CODES
        or code == "unsupported-syntax"
        or code.startswith(("sketchy-", "react-rule-hook"))
    )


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
    """The brief's named features a project uses."""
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
    """The area of an eligible pair from its counterpart's single error code."""
    if source == "generator" and topic == "F0":
        return "F0" if code == "" else None
    if not code:
        return None
    return code_family(code.split(",")[0]) or topic


def eligible(clean_sig, broken_sig, parts=None):
    """A clean project with no error and a counterpart with exactly one error, or, for the larger
    kind, exactly the errors of its parts: `parts` is the list of their codes, matched as a
    multiset against the counterpart's errors."""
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
    got = sorted(",".join(e[0]) for e in broken_sig["errors"])
    return len(parts) >= 2 and got == sorted(parts)


def broken_code(broken_sig):
    return ",".join(broken_sig["errors"][0][0])


def broken_codes(broken_sig):
    """Every error code the counterpart reports ("" for an error without a code)."""
    out = set()
    for e in broken_sig["errors"]:
        out.update(e[0] or [""])
    return out


def upstream_cap(limits, family):
    cap = limits["upstream"]
    if isinstance(cap, dict):
        return cap.get(family, cap["default"])
    return cap


def choose(cands, limits):
    """Choose pairs per area under the limits. `cands` are eligible pairs, each a dict with
    id, family, code, source, template, base, features (a set), sigkey and prio; the choice depends
    only on these, so it is the same wherever it is made. Returns {family: [pair, ...]}."""
    order = sorted(cands, key=lambda p: (p["prio"], p["id"]))
    chosen = {f: [] for f in FAMILIES}
    taken = set()
    code_used, shallow_used, upstream_used = {}, {}, {}
    tmpl_used, base_used, sig_used = {}, {}, {}
    feat_used = {}

    def ok(p):
        f, c = p["family"], p["code"]
        if p["id"] in taken or len(chosen[f]) >= limits["per_family"]:
            return False
        if f != "F0":
            cap = limits["lifted_code"] if lifted(c) else limits["code"]
            if code_used.get((f, c), 0) >= cap:
                return False
            if (
                f != "F10"
                and shallow(c)
                and shallow_used.get(f, 0) >= limits["shallow"]
            ):
                return False
        if p["source"] == "upstream" and upstream_used.get(f, 0) >= upstream_cap(
            limits, f
        ):
            return False
        if p["template"] and tmpl_used.get(p["template"], 0) >= limits["template"]:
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
        if shallow(c):
            shallow_used[f] = shallow_used.get(f, 0) + 1
        if p["source"] == "upstream":
            upstream_used[f] = upstream_used.get(f, 0) + 1
        if p["template"]:
            tmpl_used[p["template"]] = tmpl_used.get(p["template"], 0) + 1
        base_used.setdefault(p["base"], set()).add(c)
        sig_used[p["sigkey"]] = sig_used.get(p["sigkey"], 0) + 1
        for feat in p["features"]:
            feat_used[feat] = feat_used.get(feat, 0) + 1

    # The brief's named features first, so each is used by some chosen pairs.
    for name in STATED_FEATURES:
        for p in order:
            if feat_used.get(name, 0) >= limits["feature"]:
                break
            if name in p["features"] and ok(p):
                take(p)
    # Then each area round-robin over its codes; incompatible-* and prop-missing take two turns.
    for f in FAMILIES:
        by_code = {}
        for p in order:
            if p["family"] == f and p["id"] not in taken:
                by_code.setdefault(p["code"], []).append(p)
        codes = sorted(by_code, key=lambda c: (0 if lifted(c) else 1, c))
        progress = True
        while len(chosen[f]) < limits["per_family"] and progress:
            progress = False
            for c in codes:
                turns = 2 if lifted(c) else 1
                lst = by_code[c]
                while turns and lst and len(chosen[f]) < limits["per_family"]:
                    p = lst.pop(0)
                    if ok(p):
                        take(p)
                        turns -= 1
                        progress = True
    return chosen


def choose_multi(cands, cap):
    """The larger pairs: per area F2-F9, the first `cap` by (prio, id). Their parts never appear
    in any other pair, so no other limit applies. Returns {family: [pair, ...]}."""
    chosen = {f: [] for f in FAMILIES}
    for p in sorted(cands, key=lambda p: (p["prio"], p["id"])):
        f = p["family"]
        if f in MULTI_FAMILIES and len(chosen[f]) < cap:
            chosen[f].append(p)
    return chosen


def sigkey(broken_sig):
    return json.dumps(broken_sig["errors"], sort_keys=True)
