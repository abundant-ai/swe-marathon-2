"""The slow trainer: rlspeed.method's loop, with the epoch records and policies of rlspeed.record.

    python -m rlspeed.train ENV_DIR OUT_DIR [--device cpu|cuda] [--policy-every N]

Correct and slow: the environments step on CPU threads, the policy runs in plain PyTorch, one
agent step at a time in the rollout.
"""
import argparse
import sys
import time

import torch

from . import config
from .method import Method
from .record import Recorder, save_policy


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('env_dir')
    ap.add_argument('out_dir')
    ap.add_argument('--device')
    ap.add_argument('--policy-every', type=int, default=8, help='save a policy every N epochs (%(default)s)')
    a = ap.parse_args(argv)
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    cfg = config.load(a.env_dir)
    m = Method(a.env_dir, cfg, device=a.device)
    rec = Recorder(a.env_dir, a.out_dir, m.spec)
    rec.commit(0, m.state)
    t0 = time.time()
    for k in range(m.spec.n_epochs):
        act = m.epoch()
        rec.commit(k + 1, m.state, act)
        if (k + 1) % a.policy_every == 0 or k + 1 == m.spec.n_epochs:
            save_policy(a.out_dir, k + 1, m.weights)
        if k % 10 == 0:
            log = m.env.log()
            print(f'epoch {k + 1}/{m.spec.n_epochs} {time.time() - t0:.1f}s '
                  + ' '.join(f'{key}={v:.3f}' for key, v in log.items() if key in ('perf', 'score', 'n')), flush=True)
    rec.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
