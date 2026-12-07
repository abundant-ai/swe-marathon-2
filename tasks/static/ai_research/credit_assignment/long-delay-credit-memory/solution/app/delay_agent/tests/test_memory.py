"""Symbols, event memory, and key encoding."""

import numpy as np

from delay_agent.memory import EventTrie, Tracker, decode, encode
from delay_agent.tokens import UNKNOWN, SymbolTable


def test_symbol_table_assigns_stable_ids():
    rng = np.random.default_rng(0)
    vectors = rng.standard_normal((3, 16)).astype(np.float32)
    table = SymbolTable(16)
    ids = table.lookup(vectors[[0, 1, 0, 2]], grow=True)
    assert ids[0] == ids[2] and len(set(ids.tolist())) == 3
    assert (table.lookup(vectors[[2, 1]], grow=False) == ids[[3, 1]]).all()
    unseen = rng.standard_normal((1, 16)).astype(np.float32)
    assert table.lookup(unseen, grow=False)[0] == UNKNOWN


def test_encode_round_trip():
    nodes, syms, taus = np.array([0, 5, 123456]), np.array([3, 0, 77]), np.array([0, 2000, 3])
    back = decode(encode(nodes, syms, taus))
    for got, want in zip(back, (nodes, syms, taus)):
        assert (got == want).all()
    assert encode(np.array([-1]), np.array([1]), np.array([1]))[0] == -1


def test_tracker_records_only_symbol_changes():
    trie = EventTrie(3)
    tracker = Tracker(1, trie, max_events=8, grow=True)
    # Symbols over one episode: cue 7, corridor 1 x3, junction 2.
    seq = [7, 1, 1, 1, 2]
    acts = [0, 0, 0, 0, 1]
    keys, events, prev = [], [], -1
    for sym, act in zip(seq, acts):
        k, e = tracker.keys(np.array([sym]), np.array([prev]))
        keys.append(decode(k)), events.append(bool(e[0]))
        prev = act
    assert events == [True, True, False, False, True]
    nodes = [int(k[0][0]) for k in keys]
    taus = [int(k[2][0]) for k in keys]
    assert nodes[0] == 0 and nodes[1] != 0 and nodes[2] == nodes[3] == nodes[4] != nodes[1]
    assert taus == [0, 1, 1, 2, 3]
    assert trie.depths(np.array(nodes)).tolist() == [0, 1, 2, 2, 2]
    # A new episode starts from the empty memory.
    k, e = tracker.keys(np.array([7]), np.array([-1]))
    assert decode(k)[0][0] == 0 and e[0]


def test_event_cap_and_unknown_memory():
    trie = EventTrie(2)
    tracker = Tracker(1, trie, max_events=2, grow=True)
    prev = -1
    flags = []
    for sym in [1, 2, 3, 4]:
        _, e = tracker.keys(np.array([sym]), np.array([prev]))
        flags.append(bool(e[0]))
        prev = 0
    assert flags == [True, True, False, False]
    frozen = Tracker(1, trie, max_events=8, grow=False)
    frozen.keys(np.array([1]), np.array([-1]))
    k, _ = frozen.keys(np.array([9]), np.array([1]))  # action 1 after symbol 1 was never seen
    assert k[0] == -1
