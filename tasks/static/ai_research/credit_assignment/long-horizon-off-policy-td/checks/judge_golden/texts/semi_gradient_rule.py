"""Online Retrace(lambda) with semi-gradient updates."""
import numpy as np


def step(theta, trace, phi_t, phi_bar_next, reward, discount, ratio, lam, alpha):
    """One backward-view step: e = gamma * lam * min(1, rho) * e + phi; theta += alpha * delta * e."""
    trace = discount * lam * min(1.0, ratio) * trace + phi_t
    delta = reward + discount * phi_bar_next @ theta - phi_t @ theta
    return theta + alpha * delta * trace, trace
