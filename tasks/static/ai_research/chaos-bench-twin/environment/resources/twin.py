"""Forward model of the bench pendulum: the textbook model with a rough first guess.

Compound double pendulum in relative angles, with the lower link's
inertia about the elbow scaled to 1:

    M(q2) [q1'', q2'']^T + h(q, q') + g(q) = 0
    M11 = a + 1 + 2 b cos q2,  M12 = 1 + b cos q2,  M22 = 1
    h1 = -b sin q2 (2 q1' q2' + q2'^2),  h2 = b sin q2 q1'^2
    g1 = d1 sin q1 + d2 sin(q1 + q2),    g2 = d2 sin(q1 + q2)

a, b are dimensionless and d1, d2 are in s^-2. The values below are a rough first
guess. Integrated with fixed-step RK4 at 240 Hz (8 steps per 30 fps frame).
"""

import numpy as np

P = (2.0, 1.0, 25.0, 10.0)  # a, b, d1, d2


def _acc(q, w):
    a, b, d1, d2 = P
    c2, s2 = np.cos(q[:, 1]), np.sin(q[:, 1])
    m11, m12 = a + 1 + 2 * b * c2, 1 + b * c2
    r1 = -(
        -b * s2 * (2 * w[:, 0] * w[:, 1] + w[:, 1] ** 2)
        + d1 * np.sin(q[:, 0])
        + d2 * np.sin(q[:, 0] + q[:, 1])
    )
    r2 = -(b * s2 * w[:, 0] ** 2 + d2 * np.sin(q[:, 0] + q[:, 1]))
    det = m11 - m12**2
    return np.stack([(r1 - m12 * r2) / det, (-m12 * r1 + m11 * r2) / det], -1)


def predict(q0, w0, T):
    q = np.array(q0, dtype=float).reshape(-1, 2)
    w = np.array(w0, dtype=float).reshape(-1, 2)
    dt, nf = 1 / 240, round(T * 30)
    out = [q.copy()]
    for _ in range(nf - 1):
        for _ in range(8):
            k1q, k1w = w, _acc(q, w)
            k2q, k2w = w + dt / 2 * k1w, _acc(q + dt / 2 * k1q, w + dt / 2 * k1w)
            k3q, k3w = w + dt / 2 * k2w, _acc(q + dt / 2 * k2q, w + dt / 2 * k2w)
            k4q, k4w = w + dt * k3w, _acc(q + dt * k3q, w + dt * k3w)
            q = q + dt / 6 * (k1q + 2 * k2q + 2 * k3q + k4q)
            w = w + dt / 6 * (k1w + 2 * k2w + 2 * k3w + k4w)
        out.append(q.copy())
    out = np.stack(out, 1)
    return (out + np.pi) % (2 * np.pi) - np.pi
