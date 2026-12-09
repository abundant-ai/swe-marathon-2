"""Greedy evaluation of saved policies, as the grader does it.

A policy is evaluated on a fresh batch of env.json's eval.n_agents agents, reset from a fixed seed,
for eval.n_steps steps of greedy play. Its score is the mean of every value the target metric
emits in that window (the env sets a metric at episode ends or at events; unset values are NaN
and are skipped). The policy is on target when the score is >= target.threshold and the metric emitted
at least eval.min_values values (default MIN_VALUES), so that a score is never one or two episodes.

    python -m rlspeed.evaluate RUN_DIR                    # policies kept by rlspeed.run, in order,
                                                          # stopping at the first on target

In a RUN_DIR, a policy counts only if its weights are a committed state's (rlspeed.record) and every
record wanted for an epoch before that state was delivered; others are reported with the reason.
    python -m rlspeed.evaluate --env ENV_DIR --net NET_JSON POLICY.pt [...]
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import torch

from .env import Env, load_env_json
from .method import digest
from .nets import load_policy

EVAL_SEED = 12345
MIN_VALUES = 256


@torch.no_grad()
def greedy_actions(env, output):
    acts = []
    if env.n_cont_acts:
        acts.append(output[:, :env.n_cont_acts])
    if env.n_disc_acts:
        logits = output[:, 2 * env.n_cont_acts:-1]
        for logits_h in logits.split(env.disc_acts, -1):
            acts.append(logits_h.argmax(-1, keepdim=True).float())
    return torch.cat(acts, 1)


@torch.no_grad()
def score_policy(env_dir, net_json, policy_pt, device=None, seed=EVAL_SEED, n_agents=None, n_steps=None):
    info = load_env_json(env_dir)
    n_agents = n_agents or info['eval']['n_agents']
    n_steps = n_steps or info['eval']['n_steps']
    env = Env(env_dir, n_agents=n_agents, device=device)
    net = load_policy(env, net_json, policy_pt)
    metric = info['target']['metric']
    gen = torch.Generator(device=env.device).manual_seed(seed)

    def rand():
        return torch.rand(env.n_envs, env.n_rands, generator=gen, device=env.device)

    env.reset(rand())
    reward = torch.zeros(n_agents, device=env.device)
    done = torch.zeros(n_agents, dtype=torch.int8, device=env.device)
    metrics = torch.full((max(1, len(env.env_metrics)), n_agents), math.nan, device=env.device)
    returns = torch.full((1, n_agents), math.nan, device=env.device)
    rnn_h = torch.zeros(n_agents, net.n_layers, net.n_hidden, device=env.device) if net.is_rnn else None
    total = torch.zeros((), dtype=torch.float64, device=env.device)
    count = torch.zeros((), dtype=torch.int64, device=env.device)
    row = None if metric == 'return' else env.env_metrics.index(metric)
    t0 = time.perf_counter()
    for _ in range(n_steps):
        obs = env.get_obs(embed=net.embed)
        if net.is_rnn:
            output, rnn_h = net(obs, rnn_h)
        else:
            output = net(obs)
        act = greedy_actions(env, output).contiguous()
        env.step(act, rand(), reward, done, metrics)
        if row is None:
            env.update_returns(reward[None], done[None], returns)
            values = returns[0]
        else:
            values = metrics[row]
        ok = ~values.isnan()
        total += values.where(ok, 0).double().sum()
        count += ok.sum()
        if net.is_rnn:
            rnn_h = rnn_h * (1 - done.float()).view(-1, 1, 1)
    n = int(count)
    score = float(total) / n if n else math.nan
    min_values = info['eval'].get('min_values', MIN_VALUES)
    return {'score': score, 'n_values': n, 'on_target': n >= min_values and score >= info['target']['threshold'],
            'threshold': info['target']['threshold'], 'metric': metric, 'n_agents': n_agents,
            'n_steps': n_steps, 'eval_s': round(time.perf_counter() - t0, 3)}


def evaluate_run(run_dir, device=None, stop_at_target=True):
    run_dir = Path(run_dir)
    run = json.loads((run_dir / 'run.json').read_text())
    results, first = [], None
    net_json = run_dir / 'kept' / 'net.json'
    env_dir = run_dir / 'env' if (run_dir / 'env' / 'env.json').exists() else run['env']
    first_epoch = {}
    for k, c in enumerate(run.get('commits', [])):
        first_epoch.setdefault(c['digests'][0], k)
    missing = sorted(set(run.get('wanted', [])) - {int(t) for t in run.get('records', {})})
    first_missing = missing[0] if missing else len(run.get('commits', []))
    for p in run['policies']:
        if not net_json.exists():
            results.append({'file': p['file'], 't': p['t'], 'error': 'no net.json before this policy'})
            continue
        try:
            epoch = first_epoch.get(digest(torch.load(run_dir / 'kept' / p['file'], map_location='cpu',
                                                      weights_only=True)))
        except Exception:  # noqa: BLE001
            epoch = None
        if epoch is None or epoch > first_missing:
            why = 'its weights are not a committed state' if epoch is None else \
                f'the record of epoch {first_missing} was wanted and not delivered'
            results.append({'file': p['file'], 't': p['t'], 'epoch': epoch, 'error': why})
            print(json.dumps(results[-1]), flush=True)
            continue
        try:
            r = score_policy(env_dir, net_json, run_dir / 'kept' / p['file'], device=device)
        except Exception as e:  # noqa: BLE001 - an unreadable policy scores nothing
            r = {'error': f'{type(e).__name__}: {e}'[:500], 'on_target': False}
        r |= {'file': p['file'], 't': p['t'], 'epoch': epoch}
        results.append(r)
        print(json.dumps(r), flush=True)
        if r.get('on_target') and first is None:
            first = r
            if stop_at_target:
                break
    summary = {'env': run['env'], 'time_limit_s': run['time_limit_s'], 'n_policies': len(run['policies']),
               'time_to_target_s': None if first is None else first['t'], 'evaluated': results}
    (run_dir / 'eval.json').write_text(json.dumps(summary, indent=1))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('target', nargs='+', help='RUN_DIR, or policy files with --env and --net')
    ap.add_argument('--env')
    ap.add_argument('--net')
    ap.add_argument('--device')
    ap.add_argument('--all', action='store_true', help='with RUN_DIR: evaluate every kept policy')
    a = ap.parse_args(argv)
    if a.env:
        if not a.net:
            ap.error('--env needs --net')
        for pt in a.target:
            print(json.dumps({'file': pt} | score_policy(a.env, a.net, pt, device=a.device)))
        return 0
    if len(a.target) != 1:
        ap.error('give one RUN_DIR')
    s = evaluate_run(a.target[0], device=a.device, stop_at_target=not a.all)
    t = s['time_to_target_s']
    print(f"time to target: {'not reached' if t is None else f'{t:.2f} s'} "
          f"(limit {s['time_limit_s']} s, {s['n_policies']} policies kept)")
    return 0


if __name__ == '__main__':
    sys.exit(main())
