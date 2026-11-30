"""The true bench (author and grader only).

Compound double pendulum in relative joint angles with viscous + Coulomb joint friction and an
asymmetric rigid elbow bumper: the lower link stops at q2 = QHI and q2 = QLO with Newton restitution
E on the relative rate, the impulse acts on q2 only (p1 = M11 w1 + M12 w2 is kept), and impacts
slower than 0.1 rad/s are plastic (the link rests on the bumper until it lifts off).
Model form and integrator: stopdp.py (RK4 at 240 Hz with event location by bisection).

P = (a, b, d1, d2, v1, v2, f1, f2, qhi, qlo, e)
"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stopdp import FPS, Stats, simulate, tip  # noqa: F401

FRICTION = [2.6, 0.9, 30.0, 9.0, 0.05, 0.03, 0.15, 0.08]
QHI, QLO, E = 2.30, -2.15, 0.60
TRUE = np.array(FRICTION + [QHI, QLO, E])
# the parts-list guess in the textbook model (no friction, no bumper)
TEXTBOOK = np.array([2.0, 1.0, 25.0, 10.0, 0, 0, 0, 0, np.inf, -np.inf, 0.0])

L1, L2 = 1.0, 0.8  # pivot to elbow, elbow to tip (m)
CLIP_SEED = 7  # the shipped footage
N_CLIPS = 10
CLIP_SECONDS = 8


def test_set(rng, n=40):
    """Energetic starting states, lower link inside the bumpers."""
    q0 = np.stack(
        [
            rng.uniform(1.2, 2.6, n) * rng.choice([-1, 1], n),
            rng.uniform(QLO + 0.1, QHI - 0.1, n),
        ],
        -1,
    )
    w0 = rng.normal(0, 1.0, (n, 2))
    return q0, w0


def clip_states():
    """Starting states of the shipped clips (the same draw as the v2 pre-check packs)."""
    return test_set(np.random.default_rng(CLIP_SEED), N_CLIPS)


def rollout(q0, w0, p, nframes, st=None):
    return simulate(q0, w0, tuple(p), nframes, st)
