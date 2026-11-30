"""Your reconstruction of the lab's plasticity operator goes here.

The grader imports Operator from this file and constructs it once per training run as

    Operator(net, init, optimizer, seed=...)

where net is a stream.Net, init is net.state() taken before the first update, optimizer is the
stream.Adam driving the run, and seed is an integer you may use for any randomness. Training is
stream.train(..., op=operator): after every Adam step it calls observe(acts) with the minibatch's
hidden activations (one array per hidden layer, shape (batch, width)), then step().

step() returns None when nothing happened at that step. When the operator acts on one or more
layers it returns a dict mapping each layer index it acted on to the list of unit indices it
replaced there (an empty list when it acted on the layer without replacing any unit).
"""

from __future__ import annotations


class Operator:
    def __init__(self, net, init, optimizer=None, seed: int = 0):
        self.net = net
        self.init = init
        self.opt = optimizer
        self.seed = seed

    def observe(self, acts) -> None:
        pass

    def step(self):
        return None
