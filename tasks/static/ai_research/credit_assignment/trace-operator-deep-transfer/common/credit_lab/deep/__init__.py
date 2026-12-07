"""Deep part: MinAtar-style games in JAX, long-delay variants, and the replay Q-learning agent."""

from credit_lab.deep.agent import AGENT, AgentConfig, RunResult, env_spec, random_returns, train, train_seeded
from credit_lab.deep.envs import FAMILIES, Env, make_env
from credit_lab.deep.games import GAMES

__all__ = ["AGENT", "AgentConfig", "Env", "FAMILIES", "GAMES", "RunResult", "env_spec", "make_env",
           "random_returns", "train", "train_seeded"]
