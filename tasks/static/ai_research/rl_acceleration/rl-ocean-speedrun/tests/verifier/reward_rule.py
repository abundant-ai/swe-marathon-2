"""The reward: reward = K x S, S the mean over runs of a log-scale speed score against PufferLib.

    q(t) = clip(1 - log2(t / (t_ref / 2)) / 5, 0, 1)      t: time to target, None when not reached
    S    = mean of q over every scored run (E environments x R runs, a fixed denominator)

Each halving of the time to target is worth 0.2; PufferLib's own median time scores 0.8, twice as
fast or faster 1. A run gets TIME_LIMIT_FACTOR x t_ref (q 0.2 at the limit).
"""
import math

FORMULA_VERSION = 1
TIME_LIMIT_FACTOR = 8
AUDIT_RATE = 1 / 32  # probability that a committed epoch's record is wanted


def q(t, t_ref):
    if t is None or t_ref is None or t_ref <= 0:
        return 0.
    t = max(t, 1e-9)
    return min(1., max(0., 1. - math.log2(t / (t_ref / 2.)) / 5.))


def time_limit(t_ref):
    return TIME_LIMIT_FACTOR * t_ref


def speed(qs, n_expected):
    """S: the mean over the expected number of runs; missing runs count as 0."""
    return sum(qs) / n_expected if n_expected else 0.
