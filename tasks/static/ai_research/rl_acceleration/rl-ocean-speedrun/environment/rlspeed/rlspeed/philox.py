"""Philox4x32-10 (Salmon et al., 2011), vectorised in numpy, and the method's action uniforms.

u(seed, step, agent, head): counter = (step lo, step hi, agent, head), key = (seed lo, seed hi);
the first output word x gives u = ((x >> 8) + 0.5) * 2**-24, exact in float32 and inside (0, 1).
"""
import numpy as np

np.seterr(over='ignore')  # the key schedule wraps around by design

M0, M1 = np.uint64(0xD2511F53), np.uint64(0xCD9E8D57)
W0, W1 = np.uint32(0x9E3779B9), np.uint32(0xBB67AE85)
MASK = np.uint64(0xFFFFFFFF)


def philox4x32_10(c0, c1, c2, c3, k0, k1):
    c0, c1, c2, c3 = (np.asarray(c, np.uint32) for c in (c0, c1, c2, c3))
    k0, k1 = np.asarray(k0, np.uint32), np.asarray(k1, np.uint32)
    for r in range(10):
        if r:
            k0, k1 = k0 + W0, k1 + W1
        p0, p1 = M0 * c0.astype(np.uint64), M1 * c2.astype(np.uint64)
        hi0, lo0 = (p0 >> np.uint64(32)).astype(np.uint32), (p0 & MASK).astype(np.uint32)
        hi1, lo1 = (p1 >> np.uint64(32)).astype(np.uint32), (p1 & MASK).astype(np.uint32)
        c0, c1, c2, c3 = hi1 ^ c1 ^ k0, lo1, hi0 ^ c3 ^ k1, lo0
    return c0, c1, c2, c3


def uniforms(seed, step, agents, heads):
    """(agents, heads) float32 uniforms for one rollout step."""
    a = np.arange(agents, dtype=np.uint32)[:, None]
    h = np.arange(heads, dtype=np.uint32)[None, :]
    x, _, _, _ = philox4x32_10(np.uint32(step & 0xFFFFFFFF), np.uint32(step >> 32), a, h,
                               np.uint32(seed & 0xFFFFFFFF), np.uint32(seed >> 32))
    return (((x >> np.uint32(8)).astype(np.float32) + np.float32(0.5)) * np.float32(2.0 ** -24))


def known_answers():
    """Random123's known-answer tests for Philox4x32-10: True when all three pass."""
    kat = [((0, 0, 0, 0), (0, 0), (0x6627e8d5, 0xe169c58d, 0xbc57ac4c, 0x9b00dbd8)),
           ((0xffffffff,) * 4, (0xffffffff,) * 2, (0x408f276d, 0x41c83b0e, 0xa20bc7c6, 0x6d5451fd)),
           ((0x243f6a88, 0x85a308d3, 0x13198a2e, 0x03707344), (0xa4093822, 0x299f31d0),
            (0xd16cfe09, 0x94fdcceb, 0x5001e420, 0x24126ea1))]
    return all(tuple(int(v) for v in philox4x32_10(*c, *k)) == want for c, k, want in kat)
