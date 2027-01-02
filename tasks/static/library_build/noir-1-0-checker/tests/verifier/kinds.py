"""Message kinds of the Noir 1.0.0 front end, as templates.

Each entry: kind id -> (severity, template). Placeholders are written {name}. An id with a
suffix after "/" is another fixed message of the kind before the "/" (TY_BINARY_BOOL has one per
operator). A message is of a kind when it is the template with every placeholder replaced by a non-empty run of characters
other than a line break. The test runs in time linear in the message (each literal part is
found at its earliest place), so any message within the output limits can be classified.
"""

import re

KINDS = {
    # type checking
    "TY_RETURN": ("error", "expected type {expected}, found type {found}"),
    "TY_MISMATCH": ("error", "Expected type {expected}, found type {found}"),
    "TY_INT_WIDTH": (
        "error",
        "Integers must have the same bit width LHS is {lhs}, RHS is {rhs}",
    ),
    "TY_INT_SIGN": (
        "error",
        "Integers must have the same signedness LHS is {lhs}, RHS is {rhs}",
    ),
    "TY_FIELD_CMP": (
        "error",
        "Fields cannot be compared, try casting to an integer first",
    ),
    "TY_FIELD_BITWISE": (
        "error",
        "Bitwise operations are invalid on Field types. Try casting the operands to a sized integer type first.",
    ),
    "TY_ARITY": (
        "error",
        "Function expects {expected} {parameters} but {found} {was} given",
    ),
    "TY_NO_MEMBER": ("error", "Type {type} has no member named {name}"),
    "TY_MISSING_FIELD": ("error", "missing {fields} {names} in struct {struct}"),
    "TY_NO_METHOD": ("error", "No method named '{name}' found for type '{type}'"),
    "TY_NO_IMPL": ("error", "No matching impl found for `{constraint}`"),
    "TY_ANNOTATION": ("error", "Type annotation needed"),
    "TY_FN_GENERICS": (
        "error",
        "Expected {expected} {generics} from this function, but {found} {were} provided",
    ),
    "TY_ITEM_GENERICS": (
        "error",
        "{item} expects {expected} {generics} but {found} {were} given",
    ),
    "TY_CAST_BOOL": ("error", "Cannot cast `{type}` as `bool`"),
    "TY_LITERAL_RANGE": (
        "error",
        "The value `{value}` cannot fit into `{type}` which has range `{range}`",
    ),
    "TY_TUPLE_INDEX": (
        "error",
        "Index {index} is out of bounds for this tuple {type} of length {length}",
    ),
    "TY_TUPLE_PATTERN": (
        "error",
        "Expected a tuple with {expected} elements, found one with {found} elements",
    ),
    "TY_INDEX_TYPE": (
        "error",
        "Indexing arrays and vectors must be done with `u32`, not `{type}`",
    ),
    "TY_UNARY": ("error", "Cannot apply unary operator `{op}` to type `{type}`"),
    "TY_BINARY_BOOL": ("error", "Cannot add a `bool` to a `bool"),
    "TY_BINARY_BOOL/subtract": ("error", "Cannot subtract a `bool` from a `bool"),
    "TY_BINARY_BOOL/multiply": ("error", "Cannot multiply a `bool` by a `bool"),
    "TY_BINARY_BOOL/divide": ("error", "Cannot divide a `bool` by a `bool`"),
    "TY_BINARY_BOOL/remainder": (
        "error",
        "Cannot calculate the remainder of a `bool` divided by a `bool`",
    ),
    "TY_BINARY_BOOL/shift-right": ("error", "No implementation for `bool >> bool`"),
    "TY_BINARY_BOOL/shift-left": ("error", "No implementation for `bool << bool`"),
    "TY_NOT_A_FUNCTION": ("error", "Expected a function, but found a(n) {type}"),
    "TY_MULTIPLE_IMPLS": (
        "error",
        "Multiple trait impls match the object type `{type}`",
    ),
    "TY_ASSIGN_IMMUTABLE": (
        "error",
        "Variable `{name}` must be mutable to be assigned to",
    ),
    "TY_MUTATE_IMMUTABLE": ("error", "Cannot mutate immutable variable `{name}`"),
    "TY_SHARED_REF_WRITE": (
        "error",
        "`{name}` is a `&` reference, so it cannot be written to",
    ),
    "TY_MUT_CAPTURE": (
        "error",
        "Mutable variable {name} captured in lambda must be a mutable reference",
    ),
    "TY_UNCONSTRAINED_CALL": (
        "error",
        "Call to unconstrained function from constrained function is unsafe and must be in an unconstrained function or unsafe block",
    ),
    "TY_REF_TO_CONSTRAINED": (
        "error",
        "Cannot pass a reference from an unconstrained runtime to an constrained runtime",
    ),
    "TY_MUT_REF_TO_UNCONSTRAINED": (
        "error",
        "Cannot pass a mutable reference from a constrained runtime to an unconstrained runtime",
    ),
    "TY_VECTOR_TO_CONSTRAINED": (
        "error",
        "Vectors cannot be returned from an unconstrained runtime to a constrained runtime",
    ),
    "TY_FUNCTION_TO_CONSTRAINED": (
        "error",
        "Functions cannot be returned from an unconstrained runtime to a constrained runtime",
    ),
    "TY_ARRAY_ELEMENTS": (
        "error",
        "Non homogeneous array, different element types found at indices ({first},{second})",
    ),
    "TY_UNKNOWN_OBJECT": ("error", "Object type is unknown in field access"),
    "TY_UNCONSTRAINED_COERCE": (
        "error",
        "Converting an unconstrained fn to a non-unconstrained fn is unsafe",
    ),
    "ENTRY_INVALID_TYPE": (
        "error",
        "Invalid type found in the entry point to a program",
    ),
    "TY_UNUSED_RESULT": ("warning", "Unused expression result of type {type}"),
    # name resolution
    "RES_NOT_FOUND": ("error", "cannot find `{name}` in this scope"),
    "RES_PRIVATE": (
        "error",
        "{name} is private and not visible from the current module",
    ),
    "RES_UNRESOLVED_PATH": ("error", "Could not resolve '{name}' in path"),
    "RES_MORE_PRIVATE": ("error", "Type `{type}` is more private than item `{item}`"),
    "RES_NO_ASSOCIATED_ITEM": (
        "error",
        "no associated item named `{name}` found for `{type}`",
    ),
    "RES_MULTIPLE_ITEMS": ("error", "Multiple applicable items in scope"),
    "RES_TRAIT_BOUND": ("error", "The trait bound `{type}: {trait}` is not satisfied"),
    "RES_COMPTIME_VARIABLE": (
        "error",
        "Non-comptime variable `{name}` referenced in comptime code",
    ),
    "RES_COMPTIME_ONLY_TYPE": (
        "error",
        "Comptime-only type `{type}` cannot be used in non-comptime {item}",
    ),
    "RES_QUOTE_AT_RUNTIME": ("error", "`quote` cannot be used in runtime code"),
    "RES_LOOP_CONSTRAINED": (
        "error",
        "`loop` is only allowed in unconstrained functions",
    ),
    "RES_LOOP_NO_BREAK": ("error", "`loop` must have at least one `break` in it"),
    "RES_WHILE_CONSTRAINED": (
        "error",
        "`while` is only allowed in unconstrained functions",
    ),
    "RES_JUMP_CONSTRAINED": (
        "error",
        "{keyword} is only allowed in unconstrained functions",
    ),
    "RES_MUTABLE_GLOBAL": ("error", "Only `comptime` globals may be mutable"),
    "RES_PUB_PARAM": (
        "error",
        "unnecessary pub keyword on parameter for function {name}",
    ),
    "RES_PUB_RETURN": (
        "error",
        "unnecessary pub keyword on return type for function {name}",
    ),
    "RES_ORACLE_CONSTRAINED": (
        "error",
        "Usage of the `#[oracle]` function attribute is only valid on unconstrained functions",
    ),
    # definition collection
    "DEF_DUPLICATE": (
        "error",
        "Duplicate definitions of {item} with name {name} found",
    ),
    "DEF_OVERLAP": ("error", "Impl for type `{type}` overlaps with existing impl"),
    "DEF_MISSING_METHOD": (
        "error",
        "Method `{name}` from trait `{trait}` is not implemented",
    ),
    # warnings
    "WARN_UNUSED_VARIABLE": ("warning", "unused variable {name}"),
    "WARN_UNUSED_ITEM": ("warning", "unused {item} {name}"),
    "WARN_NEVER_CONSTRUCTED": ("warning", "struct `{name}` is never constructed"),
    "WARN_UNNEEDED_MUT": ("warning", "variable does not need to be mutable"),
    "WARN_UNSAFE_COMMENT": (
        "warning",
        "Unsafe block must have a safety comment above it",
    ),
    "WARN_UNNEEDED_UNSAFE": ("warning", "Unnecessary `unsafe` block"),
}


def _parts(template):
    """The literal parts of a template, around its placeholders."""
    return re.split(r"\{[a-z_]+\}", template)


PARTS = {k: _parts(t) for k, (_, t) in KINDS.items()}
LITERAL = {k: sum(map(len, p)) for k, p in PARTS.items()}


def matches(parts, message):
    """True when message is parts[0] x1 parts[1] ... xn parts[n] with every x non-empty and
    without a line break. Placing each middle part at its earliest possible position is optimal:
    it leaves the most room for the parts after it."""
    if len(parts) == 1:
        return message == parts[0]
    first, last = parts[0], parts[-1]
    if "\n" in message or not message.startswith(first) or not message.endswith(last):
        return False
    end = len(message) - len(last)
    pos = len(first)
    for part in parts[1:-1]:
        at = message.find(part, pos + 1, end)
        if at < 0:
            return False
        pos = at + len(part)
    return end - pos >= 1


def classify(severity, message):
    """Return the kind id of a message, or None. The template with the most literal text wins
    (then the kind id), so the result never depends on the order of KINDS."""
    hits = [
        k
        for k, parts in PARTS.items()
        if KINDS[k][0] == severity and matches(parts, message)
    ]
    if not hits:
        return None
    return max(hits, key=lambda k: (LITERAL[k], k)).split("/")[0]
