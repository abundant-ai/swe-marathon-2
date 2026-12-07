"""Reference agents, all written against the ``train(spec, env, seed) -> Policy`` interface.

* ``ddqn_lstm``: double DQN with an LSTM, trained on whole episodes.
* ``ddqn_gpt``: double DQN with a GPT-2-style transformer over 512-step windows.
* ``retrace``: the LSTM agent with Retrace(lambda) targets.
* ``rbis``: the LSTM agent with recency-bounded importance sampling targets.
* ``ppo_gae``: recurrent PPO with GAE(lambda).

The two DDQN agents follow Ni et al.'s Memory-RL code (MIT license) in
architecture and targets, scaled to the per-run limits. Each agent has one
configuration, ``CONFIGS[name]``, used for every instance.

The agents use a GPU when PyTorch sees one; set ``DELAY_LAB_DEVICE=cpu`` to
force the CPU.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any

REFERENCE_AGENTS = ("ddqn_lstm", "ddqn_gpt", "retrace", "rbis", "ppo_gae")


def load_agent(name: str) -> Callable[..., Any]:
    """The ``train`` function of a reference agent, or of the ``delay_agent`` package for ``delay_agent``.

    Raises:
        KeyError: Unknown name.
        ImportError: PyTorch, or the ``delay_agent`` package, is not importable.
    """
    if name == "delay_agent":
        return importlib.import_module("delay_agent").train
    if name not in REFERENCE_AGENTS:
        raise KeyError(f"unknown agent {name!r}; choose delay_agent or one of {REFERENCE_AGENTS}")
    if name == "ppo_gae":
        from delay_lab.references.ppo import train
        return train
    from delay_lab.references.recurrent_q import make_train
    return make_train(name)
