"""Event memory: the sequence model of the agent.

An *event* is the first step of an episode or a step whose observation symbol
differs from the previous step's. The memory of a history is the sequence of
``(symbol, action)`` pairs at its first ``max_events`` events, stored as a node
of a trie. The agent's information state at a step is the triple

    (memory node before this step, current symbol, steps since the last event)

encoded as one int64 key. Within a run of identical symbols the key changes
only through the step count, so a run of 2,000 distractor steps adds no
memory, while a cue or a decision seen once is kept for the whole episode.
"""

from __future__ import annotations

import numpy as np

TAU_BITS = 16
SYM_BITS = 18
TAU_CAP = (1 << TAU_BITS) - 1
UNKNOWN = -1


def encode(nodes: np.ndarray, symbols: np.ndarray, taus: np.ndarray) -> np.ndarray:
    """Int64 state keys; ``UNKNOWN`` where the node or the symbol is unknown."""
    key = (nodes.astype(np.int64) << (TAU_BITS + SYM_BITS)) | (symbols.astype(np.int64) << TAU_BITS) \
        | np.minimum(taus, TAU_CAP).astype(np.int64)
    return np.where((nodes < 0) | (symbols < 0), UNKNOWN, key)


def decode(keys: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Inverse of :func:`encode`: memory nodes, symbols, and step counts."""
    keys = np.asarray(keys, np.int64)
    return (keys >> (TAU_BITS + SYM_BITS), (keys >> TAU_BITS) & ((1 << SYM_BITS) - 1), keys & TAU_CAP)


class EventTrie:
    """Trie of event sequences. Node 0 is the empty memory.

    Args:
        num_actions: Number of actions, used to pack child keys.
    """

    def __init__(self, num_actions: int) -> None:
        self.num_actions = num_actions
        self.children: dict[int, int] = {}
        self.depth: list[int] = [0]
        self.parent: list[int] = [0]

    def __len__(self) -> int:
        return len(self.depth)

    def child(self, node: int, symbol: int, action: int, grow: bool) -> int:
        """Node reached from ``node`` by the event ``(symbol, action)``; ``UNKNOWN`` if absent and not grown."""
        if node < 0 or symbol < 0:
            return UNKNOWN
        code = (node << SYM_BITS | symbol) * self.num_actions + action
        found = self.children.get(code)
        if found is None:
            if not grow:
                return UNKNOWN
            found = len(self.depth)
            self.children[code] = found
            self.depth.append(self.depth[node] + 1)
            self.parent.append(node)
        return found

    def depths(self, nodes: np.ndarray) -> np.ndarray:
        """Depth of each node (number of recorded events)."""
        return np.asarray(self.depth, np.int64)[nodes]

    def ancestors(self, nodes: np.ndarray, max_depth: int) -> np.ndarray:
        """``(max_depth + 1, len(nodes))``: row ``j`` is each node's ancestor at depth ``min(j, depth)``."""
        depth = np.asarray(self.depth, np.int64)
        parent = np.asarray(self.parent, np.int64)
        out = np.zeros((max_depth + 1, len(nodes)), np.int64)
        current = np.asarray(nodes, np.int64).copy()
        for j in range(max_depth, -1, -1):
            current = np.where(depth[current] > j, parent[current], current)
            out[j] = current
        return out


class Tracker:
    """Per-copy event memory for ``n`` parallel episodes.

    Call :meth:`keys` once per step with the current symbols and the previous
    actions (-1 at the first step of an episode). It returns each copy's state
    key and whether the step is an event.

    Args:
        n: Number of copies.
        trie: Shared trie of memory nodes.
        max_events: Events recorded per episode.
        grow: Whether new event sequences add trie nodes (training) or map to
            ``UNKNOWN`` (a trained policy).
    """

    def __init__(self, n: int, trie: EventTrie, max_events: int, grow: bool) -> None:
        self.trie, self.max_events, self.grow = trie, max_events, grow
        self.node = np.zeros(n, np.int64)
        self.tau = np.zeros(n, np.int64)
        self.events = np.zeros(n, np.int64)
        self.prev_symbol = np.full(n, -2, np.int64)
        self.pending = np.zeros(n, bool)
        self.started = np.zeros(n, bool)

    def keys(self, symbols: np.ndarray, prev_actions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Advance every copy by one step; return state keys and event flags."""
        prev_actions = np.asarray(prev_actions, np.int64)
        first = (prev_actions < 0) | ~self.started
        cont = ~first
        recorded = cont & self.pending
        for i in np.flatnonzero(recorded):
            self.node[i] = self.trie.child(int(self.node[i]), int(self.prev_symbol[i]), int(prev_actions[i]),
                                           self.grow)
        self.events[recorded] += 1
        self.tau[recorded] = 1
        self.tau[cont & ~self.pending] += 1
        self.node[first], self.tau[first], self.events[first] = 0, 0, 0
        self.prev_symbol[first] = -2
        self.started[:] = True
        event = (symbols != self.prev_symbol) & (self.events < self.max_events) & (self.node >= 0)
        keys = encode(self.node, symbols, self.tau)
        self.pending = event
        self.prev_symbol = symbols.astype(np.int64).copy()
        return keys, event
