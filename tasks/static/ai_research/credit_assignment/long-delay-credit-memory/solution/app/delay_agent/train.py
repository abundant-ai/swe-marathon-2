"""Training loop: collect episodes, rebuild the model on a schedule, return the policy."""

from __future__ import annotations

import numpy as np

from delay_agent.config import CONFIG, AgentConfig
from delay_agent.explore import Explorer
from delay_agent.memory import EventTrie, Tracker
from delay_agent.planner import Model, solve
from delay_agent.policy import EventPolicy
from delay_agent.store import TERMINAL, TransitionStore
from delay_agent.tokens import SymbolTable
from delay_lab.types import BudgetExhausted, TaskSpec, VecEnv


def _schedule(config: AgentConfig, budget: int) -> list[int]:
    points = [p for p in config.rebuild_episodes if p < budget]
    nxt = (points[-1] if points else 0) + config.rebuild_every
    while nxt < budget:
        points.append(nxt)
        nxt += config.rebuild_every
    return points


def train(spec: TaskSpec, env: VecEnv, seed: int, config: AgentConfig = CONFIG) -> EventPolicy:
    """Train on one instance until the episode budget is used; return the greedy policy.

    Args:
        spec: What the agent may know about the instance.
        env: The training environment handle.
        seed: Seed of every random choice the agent makes.
        config: Agent settings; the default is used for every instance.
    """
    rng = np.random.default_rng([seed, 2024])
    n, num_actions = env.num_envs, spec.num_actions
    symbols = SymbolTable(spec.obs_dim)
    trie = EventTrie(num_actions)
    store = TransitionStore(num_actions)
    tracker = Tracker(n, trie, config.max_events, grow=True)
    explorer = Explorer(n, num_actions, rng, config.event_epsilon, config.run_epsilon, config.tie_tolerance)
    schedule = _schedule(config, spec.episode_budget)
    explore_until = config.explore_fraction * spec.episode_budget

    def rebuild(optimism: int) -> Model:
        return solve(store, trie, config.max_events, len(symbols), config.z_thresholds,
                     config.min_cell_count, config.prior_weight, config.tie_tolerance, optimism)

    model: Model | None = None
    obs = env.reset()
    prev_actions = np.full(n, -1, np.int64)
    last: tuple[np.ndarray, ...] | None = None
    finished = 0
    while True:
        sym = symbols.lookup(obs, grow=True)
        keys, event = tracker.keys(sym, prev_actions)
        if last is not None:
            prev_keys, acts, rewards, dones, prev_event = last
            store.add(prev_keys, acts, np.where(dones, TERMINAL, keys), rewards, prev_event)
        if schedule and finished >= schedule[0]:
            while schedule and finished >= schedule[0]:
                schedule.pop(0)
            model = rebuild(config.optimism_visits)
        if finished >= spec.episode_budget:
            break
        actions = explorer.choose(model, keys, event, prev_actions, exploring=finished < explore_until)
        try:
            obs, rewards, dones = env.step(actions)
        except BudgetExhausted:
            break
        dones = np.asarray(dones, bool)
        last = (keys, actions, np.asarray(rewards, np.float64), dones, event)
        finished += int(dones.sum())
        prev_actions = np.where(dones, -1, actions)
    model = rebuild(0)
    return EventPolicy(symbols, trie, model, num_actions, config.max_events)
