"""The two closed-form operators, read from ``distilled.json``.

``distill.py`` fits the faithful trace expression to the learned network and
writes it there. Both operators share the return recurrence of the learned
rule; only the trace coefficient differs:

- faithful: c = F(pi, mu, g), the fitted expression;
- safe: c = max(0, min(F(pi, mu, g), pi / mu)), which keeps every trace in [0, pi/mu].
"""

from __future__ import annotations

import json
from pathlib import Path

from rulelab.symbolic import Rule

DISTILLED = Path(__file__).with_name("distilled.json")


def trace_expression() -> str:
    """The fitted trace expression in pi, mu and g."""
    return json.loads(DISTILLED.read_text())["trace"]


def return_rule(trace: str, name: str) -> Rule:
    """The return recurrence with trace coefficient ``trace``: carry c0 = v + c * (G - q)."""
    rule = Rule.parse("r + g * c0", "1", ["v"], [f"v + ({trace}) * (r + g * c0 - q)"], name=name)
    rule.validate()
    return rule


def faithful() -> Rule:
    """The faithful distillation of the learned rule."""
    return return_rule(trace_expression(), "faithful")


def safe() -> Rule:
    """The faithful trace truncated to [0, pi / mu]."""
    return return_rule(f"max(0, min({trace_expression()}, pi / mu))", "safe")
