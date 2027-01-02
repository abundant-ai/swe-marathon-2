"""Size and compute limits every learner has to meet."""

from __future__ import annotations

from runner.compiled import Description

STATE_MULTIPLE = 4
COST_PER_PARAMETER = 120.0
MAX_CONSTANTS = 16_384
MAX_OTHER_VALUES = 64
MAX_PROGRAM_BYTES = 16 * 1024 * 1024
SMALL_DTYPES = ("int32", "uint32", "bool")


def cost_budget(param_budget: int) -> float:
    """Return the largest allowed compiled cost of one ``act`` plus one ``update``."""
    return COST_PER_PARAMETER * param_budget


def limit_violations(description: Description, param_budget: int) -> list[str]:
    """List the limits a compiled learner breaks.

    Args:
        description: Sizes, operations and cost read from the compiled learner.
        param_budget: Trainable-parameter budget for the task shape.

    Returns:
        One sentence per violated limit; empty when the learner is within all
        of them.
    """
    problems: list[str] = list(description.operations)
    if not description.parameter_leaves:
        problems.append(
            "the state has no 'params' entry holding the trainable parameters"
        )
    parameters = sum(description.parameter_leaves.values())
    if parameters > param_budget:
        problems.append(
            f"{parameters} trainable parameters exceed the budget of {param_budget}"
        )
    total = sum(description.state_leaves.values())
    if total > STATE_MULTIPLE * param_budget:
        problems.append(
            f"state holds {total} values, more than {STATE_MULTIPLE} x {param_budget}"
        )
    other = 0
    for path, dtype in description.state_dtypes.items():
        if dtype == "float32":
            continue
        if dtype not in SMALL_DTYPES:
            problems.append(
                f"state{path} has dtype {dtype}; only float32, int32, uint32 and bool are allowed"
            )
        other += description.state_leaves[path]
    if other > MAX_OTHER_VALUES:
        problems.append(
            f"state holds {other} values that are not float32, more than {MAX_OTHER_VALUES}"
        )
    if not description.fixed_state:
        problems.append(
            "act or update returns a state whose structure, shapes or dtypes differ from init's"
        )
    if description.constants > MAX_CONSTANTS:
        problems.append(
            f"{description.constants} embedded constant values exceed the limit of {MAX_CONSTANTS}"
        )
    for name, size in description.program_bytes.items():
        if size > MAX_PROGRAM_BYTES:
            problems.append(
                f"exported {name} program is {size} bytes, more than {MAX_PROGRAM_BYTES}"
            )
    if not description.operations and description.cost > cost_budget(param_budget):
        problems.append(
            f"estimated cost per step is {description.cost:.0f} operations, "
            f"more than {COST_PER_PARAMETER:g} x {param_budget}"
        )
    return problems
