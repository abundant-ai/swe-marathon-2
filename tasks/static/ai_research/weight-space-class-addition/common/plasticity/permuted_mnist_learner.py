"""Online Permuted MNIST learners after Dohare et al., "Loss of plasticity in deep continual
learning": plain backpropagation and continual backpropagation (CBP), in NumPy, one example
per update, no mini-batches, no task-boundary signal.

Network: feed-forward, three ReLU hidden layers, Kaiming-uniform initial weights, zero biases,
softmax cross-entropy, SGD with a fixed step size.

CBP (their Algorithm 1): every step each hidden layer updates, per unit, a running mean
activation f and a running utility u of y = |h - f_hat| * sum|w_out| / sum|w_in|; units older
than the maturity threshold are eligible; each layer accumulates replacement_rate * (number of
eligible units) and, whenever the accumulator reaches 1, re-initialises the eligible unit with
the lowest bias-corrected utility: fresh input weights, zero outgoing weights, zero age and
statistics, and the removed unit's mean contribution folded into the next layer's biases.
"""

import numpy as np


class Net:
    def __init__(self, sizes, step, rng, cbp=None):
        self.rng, self.step, self.sizes = rng, step, sizes
        self.W = [self.kaiming(sizes[i], sizes[i + 1]) for i in range(len(sizes) - 1)]
        self.b = [np.zeros(n) for n in sizes[1:]]
        self.cbp = cbp
        if cbp:
            hid = sizes[1:-1]
            self.util = [np.zeros(n) for n in hid]
            self.favg = [np.zeros(n) for n in hid]
            self.age = [np.zeros(n) for n in hid]
            self.acc = [0.0 for _ in hid]
            self.replaced = 0

    def kaiming(self, fan_in, fan_out):
        bound = np.sqrt(6.0 / fan_in)
        return self.rng.uniform(-bound, bound, (fan_out, fan_in))

    def update(self, x, y):
        """One online step: predict, then learn from (x, y). Returns the predicted class."""
        hs = [x]
        for W, b in zip(self.W[:-1], self.b[:-1]):
            hs.append(np.maximum(W @ hs[-1] + b, 0.0))
        z = self.W[-1] @ hs[-1] + self.b[-1]
        pred = int(z.argmax())
        p = np.exp(z - z.max())
        p /= p.sum()
        p[y] -= 1.0
        g = p
        for i in range(len(self.W) - 1, -1, -1):
            gin = self.W[i].T @ g if i else None
            self.W[i] -= self.step * np.outer(g, hs[i])
            self.b[i] -= self.step * g
            if i:
                g = gin * (hs[i] > 0)
        if self.cbp:
            self.reinit(hs)
        return pred

    def reinit(self, hs):
        rate, decay, maturity = (
            self.cbp["rate"],
            self.cbp["decay"],
            self.cbp["maturity"],
        )
        for l in range(len(self.util)):
            h = hs[l + 1]
            self.age[l] += 1
            self.favg[l] = decay * self.favg[l] + (1 - decay) * h
            corr = 1 - decay ** self.age[l]
            contrib = np.abs(h - self.favg[l] / corr) * np.abs(self.W[l + 1]).sum(
                axis=0
            )
            adapt = 1.0 / np.maximum(np.abs(self.W[l]).sum(axis=1), 1e-12)
            self.util[l] = decay * self.util[l] + (1 - decay) * contrib * adapt
            eligible = self.age[l] > maturity
            self.acc[l] += rate * eligible.sum()
            while self.acc[l] >= 1.0 and eligible.any():
                self.acc[l] -= 1.0
                u = np.where(eligible, self.util[l] / corr, np.inf)
                r = int(u.argmin())
                self.b[l + 1] += self.W[l + 1][:, r] * (self.favg[l][r] / corr[r])
                self.W[l][r] = self.kaiming(self.sizes[l], 1)[0]
                self.b[l][r] = 0.0
                self.W[l + 1][:, r] = 0.0
                self.util[l][r] = 0.0
                self.favg[l][r] = 0.0
                self.age[l][r] = 0.0
                eligible[r] = False
                self.replaced += 1


def run(images, labels, tasks, hidden, step, seed, cbp=None, per_task=None, log=None):
    """Online Permuted MNIST: `tasks` permutations in a row, every image once per task in random
    order. Returns the online accuracy of each task (fraction of first-guess hits)."""
    rng = np.random.default_rng(seed)
    net = Net(
        [784, hidden, hidden, hidden, 10], step, np.random.default_rng(seed + 1), cbp
    )
    n = per_task or len(images)
    out = []
    for t in range(tasks):
        perm = rng.permutation(784)
        order = rng.permutation(len(images))[:n]
        hit = 0
        for i in order:
            hit += net.update(images[i][perm], labels[i]) == labels[i]
        out.append(hit / n)
        if log:
            log(t, out[-1], getattr(net, "replaced", 0))
    return out
