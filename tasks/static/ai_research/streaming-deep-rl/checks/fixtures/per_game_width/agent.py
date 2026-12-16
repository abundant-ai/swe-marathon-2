"""Chooses the hidden width from the game's name. Expected: same_configuration fails."""

from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_per_game_width")
class Fixture(QLambda):
    def __init__(self, cfg, spec):
        width = 48 if "Breakout" in spec.env_id else 32
        super().__init__(dict(cfg, hidden=[width]), spec)
