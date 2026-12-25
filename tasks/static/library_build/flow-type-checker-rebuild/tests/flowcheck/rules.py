"""The areas of the checked pairs and their points.

A pair is a project that checks clean and a counterpart that differs from it in a few places;
it belongs to one area. A pair counts when both projects come out exactly as Flow 0.343.0
printed them. The reward is the sum over the areas of POINTS[area] * (pairs that count / pairs of
the area), over 100, once at least GATE_PAIRS of the pairs that count are type pairs (the brief
states this); until then it is 0. A type pair is one whose counterpart has an error with a code
outside STRUCTURAL_CODES: an error only checking types finds. The codes listed are the ones a
checker can place from the syntax, names, modules, the forms that need an annotation and the
source text alone; a syntax error has no code.
"""

FAMILIES = ["F0", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10"]

# Points out of 100.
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

GATE_PAIRS = 3

# Codes a checker can place without inferring types (stated in the brief).
STRUCTURAL_CODES = frozenset(
    {
        "cannot-resolve-name",
        "reference-before-declaration",
        "name-already-bound",
        "reassign-const",
        "cannot-reassign",
        "unreachable-code",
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
        "missing-local-annot",
        "missing-empty-array-annot",
        "missing-function-type-param-name",
        "unsupported-syntax",
        "unsupported-variance-annotation",
        "illegal-this",
        "illegal-typeof",
        "invalid-declare-class",
        "duplicate-class-member",
        "unclear-type",
        "deprecated-type",
        "deprecated-utility",
        "internal-type",
        "unsafe-getters-setters",
        "lint-setting",
    }
)
STRUCTURAL_PREFIXES = ("react-rule-hook",)


def is_type_pair(broken_sig):
    """True when the counterpart's expected errors include a code outside STRUCTURAL_CODES."""
    return any(
        not (c in STRUCTURAL_CODES or c.startswith(STRUCTURAL_PREFIXES))
        for e in broken_sig["errors"]
        for c in e[0]
    )
