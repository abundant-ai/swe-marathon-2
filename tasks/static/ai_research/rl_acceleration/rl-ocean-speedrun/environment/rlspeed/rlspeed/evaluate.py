"""Score a run's saved policies: each is played greedily on the unmodified environment.

    python -m rlspeed.evaluate RUN_DIR [--all]

A policy plays eval_agents agents ([task] in env.ini; default total_agents) from fresh
environments seeded with the evaluation seed, taking the highest logit of each action head (masked
choices excluded), until every environment instance has finished an episode or for at most
eval_steps steps ([task]; default 16 x horizon). Its score is the mean `perf` over each instance's
first finished episode. Policies are scored in arrival order until one reaches the target (or all, with
--all). A policy counts only if its digest is the weights of a committed state.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch

from . import config, nets
from .digest import digest_bytes
from .env import VecEnv
from .method import Spec, masked_logits

EVAL_SEED = 1_000_003


def greedy(dec, act_sizes, mask):
    lg = masked_logits(dec, act_sizes, mask)
    out, o = [], 0
    for n in act_sizes:
        out.append(lg[:, o:o + n].argmax(-1))
        o += n
    return torch.stack(out, -1)


def score_policy(env_dir, cfg, flat, seed=EVAL_SEED, device=None, stats=None):
    """Mean perf (and the episode count) of greedy play with flat weights. A dict stats receives
    the other episode statistics, the steps played and the instances that finished an episode."""
    device = device or ('cuda' if torch.cuda.is_available() else 'cpu')
    task = cfg.get('task', {})
    n = int(task.get('eval_agents', cfg['vec']['total_agents']))
    steps = int(task.get('eval_steps', 16 * cfg['train']['horizon']))
    env = VecEnv(env_dir, cfg, seed, n_agents=n)
    spec = Spec(cfg, env.obs_size, env.act_sizes)
    w = nets.unflatten(flat.to(device), spec.shapes)
    carry = torch.zeros(spec.layers, env.n_agents, spec.hidden, device=device)
    term = torch.zeros(env.n_agents, device=device)
    env.reset()
    env.log()
    with torch.no_grad():
        for step in range(steps):
            obs = torch.from_numpy(env.obs.astype(np.float32)).to(device)
            mask = torch.from_numpy(env.mask.copy()).to(device)
            carry = torch.where(term[None, :, None] != 0, torch.zeros_like(carry), carry)
            dec, carry = nets.forward(w, obs[:, None], carry, torch.zeros(env.n_agents, 1, device=device))
            env.step(greedy(dec[:, 0], spec.act_sizes, mask).cpu().numpy())
            term = torch.from_numpy(env.terminals.copy()).to(device)
            done = env.track_first()
            if done == env.n_envs:
                break
    log = env.log_first()
    if stats is not None:
        stats.update(log, steps=step + 1, finished=done / env.n_envs)
    return float(log.get('perf', float('nan'))), int(log.get('n', 0))


def evaluate_run(run_dir, device=None, stop_at_target=True, max_k=None):
    """Scores the policies in arrival order; with max_k, those of later states count as invalid."""
    run_dir = Path(run_dir)
    info = json.loads((run_dir / 'run.json').read_text())
    env_dir = run_dir / 'env'
    cfg = config.load(env_dir)
    target = float(cfg['task']['target'])
    commits = [c[0] for c in info['commits']]
    out, reached = [], None
    for p in info['policies']:
        data = (run_dir / 'kept' / p['file']).read_bytes()
        k = p['k']
        ok = k < len(commits) and digest_bytes(data) == commits[k][0] and (max_k is None or k <= max_k)
        r = {'file': p['file'], 'k': k, 't': p['t'], 'committed': ok}
        if ok:
            flat = torch.frombuffer(bytearray(data), dtype=torch.float32)
            st = {}
            r['perf'], r['episodes'] = score_policy(env_dir, cfg, flat, device=device, stats=st)
            r['stats'] = st
            if reached is None and r['perf'] >= target:
                reached = r
        out.append(r)
        if reached is not None and stop_at_target:
            break
    result = {'target': target, 'reached': reached, 'policies': out}
    (run_dir / 'eval.json').write_text(json.dumps(result, indent=1))
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run_dir')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--device')
    a = ap.parse_args(argv)
    r = evaluate_run(a.run_dir, a.device, stop_at_target=not a.all)
    for p in r['policies']:
        print(f"{p['t']:9.3f} s  k={p['k']:<6d} perf={p.get('perf', float('nan')):.4f}"
              f"{'' if p['committed'] else '  (not a committed state)'}")
    hit = r['reached']
    print(f"target {r['target']}: " + (f"reached at {hit['t']:.3f} s (epoch {hit['k']})" if hit else 'not reached'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
