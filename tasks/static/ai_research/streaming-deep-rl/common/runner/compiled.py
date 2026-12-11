"""Compile a learner's three functions into self-contained programs.

The runner never calls a learner's Python code while a run is in progress. It
traces ``init``, ``act`` and ``update`` once, exports each as a serialised
program, and executes those programs. A learner therefore has to be made of
pure JAX functions: no Python side effects, no host callbacks, and all
persistent values inside the state it returns.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import jax
import jax.numpy as jnp
import numpy as np
from jax import export

from runner.specs import ActionSpec, Learner, ObservationSpec

PROGRAMS = ("init", "act", "update")
_CONSTANT = re.compile(
    r"stablehlo\.constant[^\n]*?:\s*tensor<([0-9x]*?)x?[a-z]+[0-9]*>"
)
_OPERATION = re.compile(r"(?<![\w.@\"])((?:stablehlo|chlo)\.[a-z_0-9]+)")
_HEAVY_IN_LOOP = ("stablehlo.dot_general", "stablehlo.convolution", "stablehlo.while")
_CALL = re.compile(r"call @([\w.$-]+)")
_FUNCTION = re.compile(r"func\.func\s+(?:\w+\s+)?@([\w.$-]+)")

ALLOWED_OPERATIONS = frozenset(
    "stablehlo." + name
    for name in [
        "abs",
        "add",
        "and",
        "atan2",
        "bitcast_convert",
        "broadcast_in_dim",
        "case",
        "cbrt",
        "ceil",
        "clamp",
        "compare",
        "concatenate",
        "constant",
        "convert",
        "convolution",
        "cosine",
        "count_leading_zeros",
        "divide",
        "dot_general",
        "dynamic_slice",
        "dynamic_update_slice",
        "exponential",
        "exponential_minus_one",
        "floor",
        "gather",
        "is_finite",
        "iota",
        "log",
        "log_plus_one",
        "logistic",
        "maximum",
        "minimum",
        "multiply",
        "negate",
        "not",
        "or",
        "pad",
        "popcnt",
        "power",
        "reduce",
        "reduce_window",
        "remainder",
        "reshape",
        "return",
        "reverse",
        "round_nearest_afz",
        "round_nearest_even",
        "rsqrt",
        "scatter",
        "select",
        "shift_left",
        "shift_right_arithmetic",
        "shift_right_logical",
        "sign",
        "sine",
        "slice",
        "sort",
        "sqrt",
        "subtract",
        "tan",
        "tanh",
        "transpose",
        "while",
        "xor",
    ]
) | frozenset({"chlo.erf_inv", "chlo.erf", "chlo.top_k", "chlo.lgamma", "chlo.digamma"})


@dataclass(frozen=True)
class Description:
    """Sizes read from a compiled learner.

    Attributes:
        state_leaves: Element count of every state leaf, keyed by its path.
        parameter_leaves: The subset of ``state_leaves`` under ``state["params"]``.
        state_dtypes: Dtype name of every state leaf, keyed by its path.
        constants: Number of constant values embedded across the three programs,
            counting a scalar constant as one value.
        operations: Operations used by the programs that are outside
            ``ALLOWED_OPERATIONS``, or used where they are not allowed.
        cost: Estimated arithmetic operations of one ``act`` plus one ``update``,
            as reported by the compiler for the compiled programs.
        fixed_state: Whether ``act`` and ``update`` return a state with exactly
            the structure, shapes and dtypes that ``init`` produced.
        program_bytes: Serialised size of each program.
        state_keys: Top-level keys of the state dict, in sorted order.
    """

    state_leaves: dict[str, int]
    parameter_leaves: dict[str, int]
    state_dtypes: dict[str, str]
    constants: int
    operations: tuple[str, ...]
    cost: float
    fixed_state: bool
    program_bytes: dict[str, int]
    state_keys: tuple[str, ...] = ()


def example_inputs(obs: ObservationSpec, act: ActionSpec) -> dict[str, Any]:
    """Build zero-valued arguments with the shapes and dtypes the runner passes.

    Args:
        obs: Observation shape as presented to the learner.
        act: Action space as presented to the learner.

    Returns:
        ``key``, ``observation``, ``action``, ``reward`` and ``flag`` examples.
    """
    if act.kind == "discrete":
        action = jnp.zeros((), jnp.int32)
    else:
        action = jnp.zeros(act.shape, jnp.float32)
    return {
        "key": jax.random.PRNGKey(0),
        "observation": jnp.zeros(obs.shape, jnp.float32),
        "action": action,
        "reward": jnp.zeros((), jnp.float32),
        "flag": jnp.zeros((), jnp.bool_),
    }


def export_learner(
    learner: Learner, obs: ObservationSpec, act: ActionSpec
) -> dict[str, bytes]:
    """Trace and serialise a learner's three functions.

    Args:
        learner: The functions returned by ``make_learner``.
        obs: Observation shape as presented to the learner.
        act: Action space as presented to the learner.

    Returns:
        Serialised programs keyed by ``"init"``, ``"act"`` and ``"update"``.

    Raises:
        Exception: Tracing or serialisation failed, for example because a
            function is not pure JAX or uses a host callback.
    """
    example = example_inputs(obs, act)
    state = jax.jit(learner.init)(example["key"])
    transition = (
        example["observation"],
        example["action"],
        example["reward"],
        example["observation"],
        example["flag"],
        example["flag"],
    )
    programs = {
        "init": export.export(jax.jit(learner.init))(example["key"]),
        "act": export.export(jax.jit(learner.act))(state, example["observation"]),
        "update": export.export(jax.jit(learner.update))(state, *transition),
    }
    return {name: bytes(program.serialize()) for name, program in programs.items()}


def _leaf_sizes(tree: Any) -> dict[str, int]:
    """Map each leaf path of a pytree of abstract values to its element count."""
    leaves = jax.tree_util.tree_leaves_with_path(tree)
    return {
        jax.tree_util.keystr(path): int(np.prod(leaf.shape, dtype=np.int64))
        for path, leaf in leaves
    }


def _signature(tree: Any) -> list[tuple[str, tuple[int, ...], str]]:
    """List (path, shape, dtype) for every leaf, in canonical order."""
    leaves = jax.tree_util.tree_leaves_with_path(tree)
    return [
        (jax.tree_util.keystr(path), tuple(leaf.shape), str(leaf.dtype))
        for path, leaf in leaves
    ]


def _constant_elements(mlir: str) -> int:
    """Count the values of every constant in a program's text; a scalar counts as one."""
    total = 0
    for dims in _CONSTANT.findall(mlir):
        total += int(np.prod([int(d) for d in dims.split("x") if d], dtype=np.int64))
    return total


def _loop_bodies(mlir: str) -> list[str]:
    """Return the text of every ``while`` operation, including its condition and body."""
    bodies = []
    for match in re.finditer(r"stablehlo\.while", mlir):
        index, blocks = match.end(), 0
        while (
            index < len(mlir) and blocks < 2
        ):  # the condition block, then the body block
            depth = 0
            while index < len(mlir):
                char = mlir[index]
                index += 1
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        break
            blocks += 1
        bodies.append(mlir[match.end() : index])
    return bodies


def _reachable(text: str, functions: dict[str, str]) -> str:
    """Return ``text`` followed by the text of every function it calls, transitively."""
    seen: set[str] = set()
    pending = _CALL.findall(text)
    parts = [text]
    while pending:
        name = pending.pop()
        if name in seen or name not in functions:
            continue
        seen.add(name)
        parts.append(functions[name])
        pending.extend(_CALL.findall(functions[name]))
    return "\n".join(parts)


def _operation_problems(name: str, mlir: str) -> list[str]:
    """List operations in one program that a learner may not use.

    Loops are allowed for cheap integer work such as random number
    generation. Inside a loop of ``act`` or ``update``, including the
    functions the loop calls, there may be no matrix product, convolution or
    nested loop, so that the compiler's cost estimate, which counts a loop
    body once, stays meaningful.
    """
    problems = [
        f"{name} uses {op}"
        for op in sorted(set(_OPERATION.findall(mlir)) - ALLOWED_OPERATIONS)
    ]
    for word in ("custom_call", "composite"):
        if re.search(rf"\b(?:stablehlo|chlo|vhlo)\.{word}\b", mlir):
            problems.append(f"{name} uses a {word} operation")
    if name != "init":
        starts = [(match.start(), match.group(1)) for match in _FUNCTION.finditer(mlir)]
        ends = [start for start, _ in starts[1:]] + [len(mlir)]
        functions = {
            label: mlir[start:end] for (start, label), end in zip(starts, ends)
        }
        for body in _loop_bodies(mlir):
            reached = _reachable(body, functions)
            for heavy in _HEAVY_IN_LOOP:
                if heavy in reached:
                    problems.append(
                        f"{name} has a loop containing {heavy.split('.')[-1]}"
                    )
    return sorted(set(problems))


def _zeros(avals: Any, tree: Any) -> Any:
    """Build zero-valued arguments matching a program's abstract inputs."""
    return jax.tree_util.tree_unflatten(
        tree, [np.zeros(aval.shape, aval.dtype) for aval in avals]
    )


class CompiledLearner:
    """A learner loaded from serialised programs, ready to run."""

    def __init__(self, blobs: dict[str, bytes]) -> None:
        """Deserialise the programs and prepare them for execution.

        Args:
            blobs: Output of ``export_learner``.

        Raises:
            Exception: A program cannot be deserialised.
        """
        self._programs = {
            name: export.deserialize(bytearray(blobs[name])) for name in PROGRAMS
        }
        self._bytes = {name: len(blobs[name]) for name in PROGRAMS}
        self.init = jax.jit(self._programs["init"].call)
        self.act = jax.jit(self._programs["act"].call)
        self.update = jax.jit(self._programs["update"].call)

    def describe(self) -> Description:
        """Read state sizes, embedded constants and state stability from the programs."""
        init_state = jax.tree_util.tree_unflatten(
            self._programs["init"].out_tree, self._programs["init"].out_avals
        )
        act_out = jax.tree_util.tree_unflatten(
            self._programs["act"].out_tree, self._programs["act"].out_avals
        )
        update_out = jax.tree_util.tree_unflatten(
            self._programs["update"].out_tree, self._programs["update"].out_avals
        )
        act_in, _ = jax.tree_util.tree_unflatten(
            self._programs["act"].in_tree, self._programs["act"].in_avals
        )
        update_in, _ = jax.tree_util.tree_unflatten(
            self._programs["update"].in_tree, self._programs["update"].in_avals
        )
        reference = _signature(init_state)
        act_state = (
            act_out[1] if isinstance(act_out, tuple) and len(act_out) == 2 else None
        )
        fixed = all(
            _signature(tree) == reference
            for tree in (act_in[0], update_in[0], act_state, update_out)
        )
        leaves = _leaf_sizes(init_state)
        parameters = {}
        if isinstance(init_state, dict) and "params" in init_state:
            parameters = {
                f"['params']{path}": size
                for path, size in _leaf_sizes(init_state["params"]).items()
            }
        texts = {
            name: program.mlir_module() for name, program in self._programs.items()
        }
        constants = sum(_constant_elements(text) for text in texts.values())
        operations = tuple(
            problem
            for name, text in texts.items()
            for problem in _operation_problems(name, text)
        )
        dtypes = {path: dtype for path, _, dtype in reference}
        cost = 0.0
        if not operations:
            for name, function in (("act", self.act), ("update", self.update)):
                args, kwargs = _zeros(
                    self._programs[name].in_avals, self._programs[name].in_tree
                )
                cost += float(
                    function.lower(*args, **kwargs)
                    .compile()
                    .cost_analysis()
                    .get("flops", 0.0)
                )
        keys = (
            tuple(sorted(str(key) for key in init_state))
            if isinstance(init_state, dict)
            else ()
        )
        return Description(
            leaves,
            parameters,
            dtypes,
            constants,
            operations,
            cost,
            fixed,
            dict(self._bytes),
            keys,
        )
