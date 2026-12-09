"""The reference trainer: rlspeed.method, run one epoch at a time, with records.

    python -m rlspeed.train ENV_DIR OUT_DIR [--policies N]

Reads the run's configuration from ENV_DIR/env.json's train block, writes OUT_DIR/net.json, commits
every epoch (rlspeed.record), answers record requests and saves policy-<k>.pt (the weights after
k epochs) at N evenly spaced epochs (default 256, the most a run keeps), the last after the final
epoch. Correct and slow: it is the definition at work, not a fast implementation.
"""
import argparse
import os
import sys
import time
from pathlib import Path

import torch

from . import method as M
from .env import Env, load_env_json
from .nets import write_net_json
from .record import Recorder


def save_policy(net, out, k):
    tmp = out / f'.policy-{k}.tmp'
    torch.save(net.state_dict(), tmp)
    os.replace(tmp, out / f'policy-{k}.pt')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('env_dir')
    ap.add_argument('out_dir')
    ap.add_argument('--policies', type=int, default=256)
    ap.add_argument('--device')
    args = ap.parse_args(argv)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cfg = M.config(load_env_json(args.env_dir))
    env = Env(args.env_dir, cfg['n_agents'], args.device)
    m = M.Method(env, cfg)
    write_net_json(out, m.net)
    rec = Recorder(args.env_dir, out)
    rec.commit(0, m.state())
    n = cfg['n_epochs']
    save_at = {round((i + 1) * n / args.policies) for i in range(min(args.policies, n))}
    t0 = time.perf_counter()
    for k in range(n):
        batch = m.epoch()
        rec.commit(k + 1, m.state(), batch['act'])
        if k + 1 in save_at:
            save_policy(m.net, out, k + 1)
            target = env.target.get('metric', 'return')
            row = batch['metrics'][env.metrics.index(target)]
            print(f'{time.perf_counter() - t0:8.2f} s  epoch {k + 1}/{n}  {target} {row.nanmean():.3f}', flush=True)
    rec.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
