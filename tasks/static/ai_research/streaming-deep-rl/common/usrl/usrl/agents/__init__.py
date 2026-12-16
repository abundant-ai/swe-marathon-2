"""Methods.  Importing this package registers the built-in agents.

q.py                q_lambda      worked example: action values, discrete actions
actor_critic.py     ac_lambda     worked example: state-value critic, likelihood-ratio actor
random_policy.py    random        uniform-random policy, the anchor of score normalization

A method defined outside this package registers itself the same way (``register_agent``);
a preset names its module with the top-level ``module:`` key (see config.py).
"""

from ..core.agent import Agent, EnvSpec, available_agents, make_agent, register_agent  # noqa: F401
from . import actor_critic, q, random_policy  # noqa: F401  (registration)
