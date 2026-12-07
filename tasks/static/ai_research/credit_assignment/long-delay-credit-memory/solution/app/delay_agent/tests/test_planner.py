"""Backward value pass on a hand-built two-branch problem."""

import numpy as np

from delay_agent.memory import EventTrie, encode
from delay_agent.planner import solve
from delay_agent.store import TERMINAL, TransitionStore


def test_values_carry_a_payoff_back_through_a_long_delay():
    delay = 500
    trie = EventTrie(2)
    left, right = trie.child(0, 0, 0, True), trie.child(0, 0, 1, True)
    store = TransitionStore(2)
    start = encode(np.array([0]), np.array([0]), np.array([0]))
    for branch, node, payoff in ((0, left, 1.0), (1, right, 0.0)):
        for _ in range(5):
            keys = encode(np.array([node] * delay), np.array([1] * delay), np.arange(1, delay + 1))
            nxt = np.append(keys[1:], TERMINAL)
            rewards = np.zeros(delay)
            rewards[-1] = payoff
            store.add(start, np.array([branch]), keys[:1], np.zeros(1), np.array([True]))
            store.add(keys, np.zeros(delay, np.int64), nxt, rewards, np.zeros(delay, bool))
    model = solve(store, trie, 8, 2, (4.5,) * 7, 3, 2.0, 1e-6)
    sid = model.lookup(start)[0]
    assert model.greedy[sid] == 0
    assert np.allclose(model.q[sid], [1.0, 0.0])
