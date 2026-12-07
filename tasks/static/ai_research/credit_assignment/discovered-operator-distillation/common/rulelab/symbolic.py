"""A small expression language for closed-form target rules.

A closed-form rule is a backward recurrence over an episode with at most four
scalar carries c0 .. c3:

    c_T      = init(v_T, u_T, m_T)
    c_t      = F(z_t, c_{t+1})        carry update
    G_t      = H(z_t, c_{t+1})        target
    w_t      = W(z_t, c_{t+1})        weight

where z_t are the step inputs r, g, pi, mu, q, v, u, m at step t. Inside
``update``, ``target`` and ``weight`` the names c0 .. c3 denote c_{t+1}.
Inside ``init`` only v, u, m (the bootstrap values) and constants may appear.

Expressions are written as text, for example ``r + g * c0`` or
``v + 0.9 * min(1, pi / mu) * (r + g * c0 - q)``. The grammar has numbers,
names, ``+ - * /``, unary minus, parentheses, and the functions
``min(a, b)``, ``max(a, b)``, ``clip(x, lo, hi)``, ``abs``, ``exp``, ``log``
and ``sqrt``. Some operations are protected so that every input has a value:

| Operation | Value |
| --- | --- |
| ``a / b`` | a / b if abs(b) >= 1e-9, else 0 |
| ``log(a)`` | log(max(abs(a), 1e-9)) |
| ``sqrt(a)`` | sqrt(abs(a)) |
| ``exp(a)`` | exp(min(a, 50)) |
| ``clip(x, lo, hi)`` | min(max(x, lo), hi) |

Limits: at most ``MAX_CARRIES`` carries, ``MAX_NODES`` expression nodes over
all expressions of a rule (every number, name and operation is one node; a
negative number literal is one node), and ``MAX_CONSTANTS`` number literals.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .types import BOOTSTRAP, FIELDS, StepInputs

MAX_CARRIES = 4
MAX_NODES = 80
MAX_CONSTANTS = 16
MAX_TEXT = 4000
CARRIES: tuple[str, ...] = tuple(f"c{k}" for k in range(MAX_CARRIES))
FUNCTIONS: dict[str, int] = {"min": 2, "max": 2, "clip": 3, "abs": 1, "exp": 1, "log": 1, "sqrt": 1}
BINARY: dict[str, str] = {"+": "add", "-": "sub", "*": "mul", "/": "div"}
TINY = 1e-9
EXP_CAP = 50.0


class ExpressionError(ValueError):
    """Text that is not a valid expression, or a rule that breaks the language's limits."""


@dataclass(frozen=True)
class Const:
    """A number literal."""

    value: float


@dataclass(frozen=True)
class Var:
    """A step input, a bootstrap value, a carry, or another declared variable."""

    name: str


@dataclass(frozen=True)
class Op:
    """An operation: ``add sub mul div neg`` or one of ``FUNCTIONS``."""

    name: str
    args: tuple[Expr, ...]


Expr = Const | Var | Op

_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([A-Za-z_][A-Za-z_0-9]*)|(.))")


def _tokens(text: str) -> list[tuple[str, str]]:
    """Split expression text into ``(kind, value)`` tokens; kinds are num, name, sym."""
    if len(text) > MAX_TEXT:
        raise ExpressionError("expression text is too long")
    out: list[tuple[str, str]] = []
    pos = 0
    text = text.rstrip()
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            raise ExpressionError(f"cannot read expression at {text[pos:pos + 10]!r}")
        num, name, sym = match.groups()
        if num is not None:
            out.append(("num", num))
        elif name is not None:
            out.append(("name", name))
        elif sym is not None and sym in "+-*/(),":
            out.append(("sym", sym))
        else:
            raise ExpressionError(f"unexpected character {sym!r}")
        pos = match.end()
    return out


class _Parser:
    """Recursive-descent parser over ``_tokens`` output."""

    def __init__(self, text: str, variables: frozenset[str]) -> None:
        self.tokens = _tokens(text)
        self.pos = 0
        self.variables = variables
        self.depth = 0

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self, value: str | None = None) -> tuple[str, str]:
        token = self.peek()
        if token is None or (value is not None and token[1] != value):
            raise ExpressionError(f"expected {value or 'more input'}")
        self.pos += 1
        return token

    def parse(self) -> Expr:
        node = self.expr()
        if self.peek() is not None:
            raise ExpressionError(f"unexpected {self.peek()[1]!r}")  # type: ignore[index]
        return node

    def expr(self) -> Expr:
        node = self.term()
        while (tok := self.peek()) is not None and tok[1] in "+-":
            self.take()
            node = Op(BINARY[tok[1]], (node, self.term()))
        return node

    def term(self) -> Expr:
        node = self.unary()
        while (tok := self.peek()) is not None and tok[1] in "*/":
            self.take()
            node = Op(BINARY[tok[1]], (node, self.unary()))
        return node

    def unary(self) -> Expr:
        self.depth += 1
        if self.depth > 200:
            raise ExpressionError("expression is nested too deeply")
        try:
            tok = self.peek()
            if tok is not None and tok[1] == "-":
                self.take()
                nxt = self.peek()
                if nxt is not None and nxt[0] == "num":
                    return Const(-float(self.take()[1]))  # a negative literal is one node
                return Op("neg", (self.unary(),))
            if tok is not None and tok[1] == "+":
                self.take()
                return self.unary()
            return self.atom()
        finally:
            self.depth -= 1

    def atom(self) -> Expr:
        kind, value = self.take()
        if kind == "num":
            number = float(value)
            if not math.isfinite(number):
                raise ExpressionError("number literals must be finite")
            return Const(number)
        if kind == "name":
            if self.peek() is not None and self.peek()[1] == "(":  # type: ignore[index]
                if value not in FUNCTIONS:
                    raise ExpressionError(f"unknown function {value!r}")
                self.take("(")
                args = [self.expr()]
                while self.peek() is not None and self.peek()[1] == ",":  # type: ignore[index]
                    self.take(",")
                    args.append(self.expr())
                self.take(")")
                if len(args) != FUNCTIONS[value]:
                    raise ExpressionError(f"{value} takes {FUNCTIONS[value]} arguments")
                return Op(value, tuple(args))
            if value not in self.variables:
                raise ExpressionError(f"unknown name {value!r}")
            return Var(value)
        if value == "(":
            node = self.expr()
            self.take(")")
            return node
        raise ExpressionError(f"unexpected {value!r}")


def parse(text: str, variables: Sequence[str]) -> Expr:
    """Parse expression text whose names must come from ``variables``.

    Args:
        text: Expression text, at most ``MAX_TEXT`` characters.
        variables: Allowed variable names.

    Returns:
        The expression tree.

    Raises:
        ExpressionError: The text is not a valid expression over ``variables``.
    """
    if not isinstance(text, str):
        raise ExpressionError("an expression must be a string")
    return _Parser(text, frozenset(variables)).parse()


def to_text(node: Expr) -> str:
    """Canonical text of an expression; ``parse(to_text(e))`` returns an equal tree."""
    if isinstance(node, Const):
        return repr(float(node.value))
    if isinstance(node, Var):
        return node.name
    symbols = {v: k for k, v in BINARY.items()}
    if node.name in symbols:
        return f"({to_text(node.args[0])} {symbols[node.name]} {to_text(node.args[1])})"
    if node.name == "neg":
        return f"(-{to_text(node.args[0])})"
    return f"{node.name}({', '.join(to_text(a) for a in node.args)})"


def count_nodes(node: Expr) -> int:
    """Number of nodes: every literal, name and operation counts one."""
    return 1 if not isinstance(node, Op) else 1 + sum(count_nodes(a) for a in node.args)


def count_constants(node: Expr) -> int:
    """Number of number literals in an expression."""
    if isinstance(node, Const):
        return 1
    return 0 if isinstance(node, Var) else sum(count_constants(a) for a in node.args)


def names(node: Expr) -> set[str]:
    """Variable names used in an expression."""
    if isinstance(node, Var):
        return {node.name}
    return set() if isinstance(node, Const) else set().union(*(names(a) for a in node.args))


def _apply(name: str, args: Sequence[np.ndarray | float]) -> np.ndarray | float:
    """Apply one operation with the language's protected semantics."""
    if name == "add":
        return args[0] + args[1]
    if name == "sub":
        return args[0] - args[1]
    if name == "mul":
        return args[0] * args[1]
    if name == "div":
        a, b = args
        safe = np.abs(b) >= TINY
        return np.where(safe, a / np.where(safe, b, 1.0), 0.0)
    if name == "neg":
        return -args[0]
    if name == "min":
        return np.minimum(args[0], args[1])
    if name == "max":
        return np.maximum(args[0], args[1])
    if name == "clip":
        return np.minimum(np.maximum(args[0], args[1]), args[2])
    if name == "abs":
        return np.abs(args[0])
    if name == "exp":
        return np.exp(np.minimum(args[0], EXP_CAP))
    if name == "log":
        return np.log(np.maximum(np.abs(args[0]), TINY))
    if name == "sqrt":
        return np.sqrt(np.abs(args[0]))
    raise ExpressionError(f"unknown operation {name}")


def evaluate(node: Expr, env: Mapping[str, np.ndarray | float]) -> np.ndarray | float:
    """Evaluate an expression with NumPy on broadcastable arrays.

    Args:
        node: Expression tree.
        env: Values of every variable the expression uses.

    Returns:
        The value, broadcast over the inputs' shapes; a float for a constant expression.
    """
    if isinstance(node, Const):
        return node.value
    if isinstance(node, Var):
        return env[node.name]
    with np.errstate(all="ignore"):
        return _apply(node.name, [evaluate(a, env) for a in node.args])


_Stage = Callable[[int, list[np.ndarray]], np.ndarray]


def _stage(node: Expr, full: Mapping[str, np.ndarray], carry_index: Mapping[str, int]) -> np.ndarray | _Stage:
    """Precompute carry-free subtrees over ``(B, T)``; return a step function for the rest."""
    if not (names(node) & set(carry_index)):
        value = np.asarray(evaluate(node, full), dtype=np.float64)
        shape = next(iter(full.values())).shape
        return np.broadcast_to(value, shape)
    if isinstance(node, Var):
        k = carry_index[node.name]
        return lambda t, c: c[k]
    parts = [_stage(a, full, carry_index) for a in node.args]  # type: ignore[union-attr]
    getters: list[_Stage] = [p if callable(p) else (lambda t, c, arr=p: arr[:, t]) for p in parts]
    name = node.name  # type: ignore[union-attr]
    return lambda t, c: _apply(name, [g(t, c) for g in getters])  # type: ignore[return-value]


@dataclass(frozen=True)
class Rule:
    """A closed-form target rule: initial carries, carry updates, target and weight.

    Build one with ``Rule.parse``. A ``Rule`` is itself a ``TargetRule``: call
    ``targets(steps)``.

    Attributes:
        init: One expression per carry over v, u, m (values at T) and constants.
        update: One expression per carry over the step inputs and c0 .. c{k-1}.
        target: Expression of G_t.
        weight: Expression of w_t.
        name: Label.
    """

    init: tuple[Expr, ...]
    update: tuple[Expr, ...]
    target: Expr
    weight: Expr
    name: str = ""

    @staticmethod
    def parse(target: str, weight: str = "1", init: Sequence[str] = (), update: Sequence[str] = (),
              name: str = "") -> Rule:
        """Parse a rule from expression text and check the language's limits.

        Args:
            target: Text of H(z_t, c_{t+1}).
            weight: Text of W(z_t, c_{t+1}); defaults to the constant 1.
            init: Texts of the initial carries, in terms of v, u, m.
            update: Texts of the carry updates F_k(z_t, c_{t+1}); as many as ``init``.
            name: Label.

        Raises:
            ExpressionError: An expression does not parse or a limit is exceeded.
        """
        init, update = tuple(init), tuple(update)
        if len(init) != len(update):
            raise ExpressionError("init and update must list the same number of carries")
        if len(init) > MAX_CARRIES:
            raise ExpressionError(f"at most {MAX_CARRIES} carries")
        carries = CARRIES[: len(init)]
        step_names = (*FIELDS, *carries)
        rule = Rule(tuple(parse(t, BOOTSTRAP) for t in init), tuple(parse(t, step_names) for t in update),
                    parse(target, step_names), parse(weight, step_names), str(name))
        rule.validate()
        return rule

    @property
    def num_carries(self) -> int:
        """Number of carries."""
        return len(self.init)

    def expressions(self) -> tuple[Expr, ...]:
        """All expressions of the rule: init, update, target, weight."""
        return (*self.init, *self.update, self.target, self.weight)

    def num_nodes(self) -> int:
        """Total expression nodes over the rule."""
        return sum(count_nodes(e) for e in self.expressions())

    def num_constants(self) -> int:
        """Total number literals over the rule."""
        return sum(count_constants(e) for e in self.expressions())

    def validate(self) -> None:
        """Check carries, names, node and constant limits.

        Raises:
            ExpressionError: A limit is exceeded or a name is out of scope.
        """
        if len(self.init) != len(self.update) or len(self.init) > MAX_CARRIES:
            raise ExpressionError("bad number of carries")
        carries = set(CARRIES[: self.num_carries])
        for e in self.init:
            if not names(e) <= set(BOOTSTRAP):
                raise ExpressionError("initial carries may use only v, u, m")
        for e in (*self.update, self.target, self.weight):
            if not names(e) <= set(FIELDS) | carries:
                raise ExpressionError("expressions may use only the step inputs and declared carries")
        if self.num_nodes() > MAX_NODES:
            raise ExpressionError(f"{self.num_nodes()} nodes, above the limit of {MAX_NODES}")
        if self.num_constants() > MAX_CONSTANTS:
            raise ExpressionError(f"{self.num_constants()} constants, above the limit of {MAX_CONSTANTS}")

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Apply the rule to a batch: return ``(G, w)``, each ``(B, T)`` float64, zero on padding."""
        B, T = steps.shape
        G = np.zeros((B, T))
        w = np.zeros((B, T))
        if T == 0:
            return G, w
        full = {n: steps.field(n) for n in FIELDS}
        boot = {n: steps.end(n) for n in BOOTSTRAP}
        carry_index = {f"c{k}": k for k in range(self.num_carries)}
        with np.errstate(all="ignore"):
            init = [np.broadcast_to(np.asarray(evaluate(e, boot), dtype=np.float64), (B,)) for e in self.init]
            target = _stage(self.target, full, carry_index)
            weight = _stage(self.weight, full, carry_index)
            update = [_stage(e, full, carry_index) for e in self.update]
            lengths = steps.lengths
            carry = list(init)
            for t in range(T - 1, -1, -1):
                at_end = t + 1 >= lengths
                carry = [np.where(at_end, i, c) for i, c in zip(init, carry, strict=True)]
                G[:, t] = target(t, carry) if callable(target) else target[:, t]
                w[:, t] = weight(t, carry) if callable(weight) else weight[:, t]
                carry = [np.asarray(f(t, carry) if callable(f) else f[:, t], dtype=np.float64) for f in update]
        G[~steps.mask] = 0.0
        w[~steps.mask] = 0.0
        return G, w

    def to_dict(self) -> dict:
        """JSON-ready description with canonical expression text."""
        return {"name": self.name, "init": [to_text(e) for e in self.init],
                "update": [to_text(e) for e in self.update], "target": to_text(self.target),
                "weight": to_text(self.weight)}

    def to_json(self) -> str:
        """The rule as a JSON string; ``Rule.from_json`` restores it."""
        return json.dumps(self.to_dict())

    @staticmethod
    def from_dict(data: Mapping) -> Rule:
        """Parse a rule from ``to_dict`` output.

        Raises:
            ExpressionError: The description is malformed or breaks a limit.
        """
        if not isinstance(data, Mapping):
            raise ExpressionError("a rule description must be an object")
        try:
            init, update = list(data.get("init", [])), list(data.get("update", []))
            return Rule.parse(data["target"], data.get("weight", "1"), init, update, str(data.get("name", "")))
        except (KeyError, TypeError) as exc:
            raise ExpressionError(f"malformed rule description: {exc}") from exc

    @staticmethod
    def from_json(text: str) -> Rule:
        """Parse a rule from ``to_json`` output."""
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise ExpressionError(f"rule description is not JSON: {exc}") from exc
        return Rule.from_dict(data)

    def __str__(self) -> str:
        """Readable multi-line form."""
        lines = [f"rule {self.name or '(unnamed)'}: {self.num_nodes()} nodes, {self.num_constants()} constants"]
        lines += [f"  c{k}_T = {to_text(e)}" for k, e in enumerate(self.init)]
        lines += [f"  c{k}_t = {to_text(e)}" for k, e in enumerate(self.update)]
        lines += [f"  G_t = {to_text(self.target)}", f"  w_t = {to_text(self.weight)}"]
        return "\n".join(lines)
