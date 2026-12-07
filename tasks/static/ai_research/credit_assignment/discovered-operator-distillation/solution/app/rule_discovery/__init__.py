"""Discovered target rules: the meta-learned trace network and its closed-form distillations."""

from __future__ import annotations

from rulelab.symbolic import Rule
from rulelab.types import TargetRule

from rule_discovery import model, operators


def make_learned_rule() -> TargetRule:
    """The meta-learned rule with its saved parameters."""
    return model.load()


def faithful_operator() -> Rule:
    """The closed-form distillation of the learned rule."""
    return operators.faithful()


def safe_operator() -> Rule:
    """The safe closed-form operator claimed in ``safety/claim.json``."""
    return operators.safe()
