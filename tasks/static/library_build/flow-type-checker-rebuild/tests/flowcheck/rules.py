"""The areas of the checked pairs and their points.

A pair is a project that checks clean and a counterpart that differs from it in a few places;
it belongs to one area. A pair counts when both projects come out exactly as Flow 0.343.0
printed them. The reward is the sum over the areas of POINTS[area] * (pairs that count / pairs of
the area), over 100.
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
