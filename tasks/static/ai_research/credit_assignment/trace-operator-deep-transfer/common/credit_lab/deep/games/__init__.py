"""MinAtar-style games written in JAX. ``GAMES`` maps each name to its :class:`Game`."""

from credit_lab.deep.games import asterix, breakout, freeway, seaquest, space_invaders
from credit_lab.deep.games.base import Game

GAMES: dict[str, Game] = {g.name: g for g in (asterix.GAME, breakout.GAME, freeway.GAME, seaquest.GAME,
                                              space_invaders.GAME)}

__all__ = ["GAMES", "Game"]
