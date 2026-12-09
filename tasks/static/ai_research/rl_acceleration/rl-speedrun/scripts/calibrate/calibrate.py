"""Calibrate rl-speedrun on the grading GPU: GPU parity, eval noise and the oracle's time to target.

Runs inside the task image (rlspeed at /opt/rlspeed) with FlashRL at /opt/flashrl and the oracle
trainer at /solution/trainer. Steps:

1. parity: rlspeed's CUDA env layer against FlashRL's (scripts/envpkg/parity_cpu.py --device cuda);
2. oracle: for each public environment and seed, `rlspeed.run` the oracle cold with a generous cap,
   then `rlspeed.evaluate` its kept policies up to the first on target;
3. eval noise: the first on-target policy of the first successful seed, scored under several
   eval seeds, and its eval time.

Writes /app/calibrate/results.json after every run, so a timeout still leaves the finished part.
Usage: python calibrate.py [--seeds 8] [--cap 900] [--budget-s 12600] [--only ENV ...]
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import torch

OUT = Path('/app/calibrate')
ENVS = Path('/opt/rlspeed/envs')
TRAINER = Path('/app/trainer')
SOLUTION = Path('/solution')
ORDER = ['cartpole-state', 'cookie-state', 'cookie-hide', 'cookie-pixels', 'cartpole-pixels', 'selfplay_pong-state',
         'selfplay_pong-pixels', 'snake-8x8', 'atari_pong-ram', 'atari_pong-pixels', 'snake-32x32',
         'atari_breakout-ram', 'atari_breakout-pixels', 'g2048-state']
EVAL_SEEDS = [1, 2, 3, 4, 5]


def sh(cmd, timeout=None, env=None):
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, check=False)
        code, text = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired as e:
        code, text = 'timeout', (e.stdout or b'').decode() if isinstance(e.stdout, bytes) else str(e.stdout)
    except OSError as e:
        code, text = 'oserror', str(e)
    return {'cmd': cmd, 'code': code, 'seconds': round(time.monotonic() - t0, 2), 'tail': text[-6000:]}


def machine():
    smi = sh(['nvidia-smi', '--query-gpu=name,driver_version,compute_cap,memory.total', '--format=csv,noheader'])
    from rlspeed.env import nvcc
    try:
        nv = sh(nvcc().split()[:1] + ['--version'])
    except RuntimeError as e:
        nv = {'tail': str(e)}
    return {'nvidia_smi': smi['tail'].strip(), 'torch': torch.__version__, 'cuda': torch.version.cuda,
            'nvcc': nv['tail'].strip().splitlines()[-1] if nv['tail'] else None, 'cpus': os.cpu_count()}


def trainer_reached_at(log_path):
    """Seconds (trainer's own clock) at which the oracle logged the training metric on target."""
    for line in Path(log_path).read_text(errors='replace').splitlines():
        if 'reached the target' in line and line.startswith('[oracle'):
            return float(line.split()[1].rstrip('s]'))
    return None


def one_run(env_name, seed, cap):
    run_dir = OUT / 'runs' / env_name / f'seed{seed}'
    if run_dir.exists():
        shutil.rmtree(run_dir)
    env = dict(os.environ, ORACLE_SEED=str(seed))
    r = sh([sys.executable, '-m', 'rlspeed.run', '--trainer', str(TRAINER), '--env', str(ENVS / env_name),
            '--out', str(run_dir), '--time-limit', str(cap), '--quiet'], timeout=cap + 300, env=env)
    rec = {'seed': seed, 'run_code': r['code']}
    if not (run_dir / 'run.json').exists():
        return rec | {'error': r['tail'][-2000:]}
    run = json.loads((run_dir / 'run.json').read_text())
    rec |= {'ended': run['ended'], 'wall_s': run['wall_s'], 'n_policies': len(run['policies']),
            'net_json_t': run['net_json_t'],
            'first_policy_t': run['policies'][0]['t'] if run['policies'] else None,
            'trainer_reached_s': trainer_reached_at(run_dir / 'trainer.log')}
    e = sh([sys.executable, '-m', 'rlspeed.evaluate', str(run_dir)], timeout=3600)
    rec['eval_code'] = e['code']
    if (run_dir / 'eval.json').exists():
        ev = json.loads((run_dir / 'eval.json').read_text())
        rec['time_to_target_s'] = ev['time_to_target_s']
        rec['n_evaluated'] = len(ev['evaluated'])
        rec['eval_s_total'] = round(sum(x.get('eval_s', 0) for x in ev['evaluated']), 2)
        rec['scores'] = [(x['t'], x.get('score'), x.get('on_target')) for x in ev['evaluated']]
        first = next((x for x in ev['evaluated'] if x.get('on_target')), None)
        rec['first_on_target_file'] = first and first['file']
    else:
        rec['eval_error'] = e['tail'][-2000:]
    return rec


def eval_noise(env_name, rec):
    from rlspeed.evaluate import score_policy
    run_dir = OUT / 'runs' / env_name / f'seed{rec["seed"]}'
    files = [rec['first_on_target_file']]
    run = json.loads((run_dir / 'run.json').read_text())
    if run['policies'] and run['policies'][-1]['file'] not in files:
        files.append(run['policies'][-1]['file'])
    out = {}
    for f in files:
        rows = [score_policy(ENVS / env_name, run_dir / 'kept' / 'net.json', run_dir / 'kept' / f, seed=s)
                for s in EVAL_SEEDS]
        scores = [r['score'] for r in rows]
        out[f] = {'scores': scores, 'n_values': [r['n_values'] for r in rows],
                  'eval_s': [r['eval_s'] for r in rows], 'on_target': [r['on_target'] for r in rows]}
    return out


def summarize(runs):
    ttt = [r.get('time_to_target_s') for r in runs]
    ok = sorted(t for t in ttt if t is not None)
    s = {'n_runs': len(runs), 'n_on_target': len(ok)}
    if ok:
        s |= {'median_s': round(statistics.median(ok), 3), 'min_s': ok[0], 'max_s': ok[-1],
              'mean_s': round(statistics.mean(ok), 3)}
    reached = [r['trainer_reached_s'] for r in runs if r.get('trainer_reached_s') is not None]
    if reached:
        s['trainer_reached_median_s'] = round(statistics.median(reached), 3)
    firsts = [r['first_policy_t'] for r in runs if r.get('first_policy_t') is not None]
    if firsts:
        s['first_policy_median_s'] = round(statistics.median(firsts), 3)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seeds', type=int, default=8)
    ap.add_argument('--cap', type=float, default=900)
    ap.add_argument('--budget-s', type=float, default=12600)
    ap.add_argument('--only', nargs='*')
    a = ap.parse_args()
    t_start = time.monotonic()
    OUT.mkdir(parents=True, exist_ok=True)
    if TRAINER.exists():
        shutil.rmtree(TRAINER)
    shutil.copytree(SOLUTION / 'trainer', TRAINER)
    res = {'started_unix': time.time(), 'gpu_label': os.environ.get('PROBE_GPU'), 'machine': machine(),
           'args': vars(a), 'envs': {}}

    def save():
        res['elapsed_s'] = round(time.monotonic() - t_start, 1)
        tmp = OUT / '.results.tmp'
        tmp.write_text(json.dumps(res, indent=1))
        tmp.replace(OUT / 'results.json')

    res['parity'] = sh([sys.executable, str(SOLUTION / 'scripts/envpkg/parity_cpu.py'), '/opt/flashrl',
                        '--device', 'cuda', '--agents', '1024', '--steps', '300'], timeout=3600)
    print(res['parity']['tail'][-3000:], flush=True)
    save()
    names = a.only or ORDER
    for seed in range(1, a.seeds + 1):  # seed-major: every env gets its first seeds before the budget runs out
        for name in names:
            if time.monotonic() - t_start > a.budget_s:
                res['stopped'] = f'budget reached before {name} seed {seed}'
                save()
                break
            entry = res['envs'].setdefault(name, {'info': json.loads((ENVS / name / 'env.json').read_text()),
                                                  'runs': []})
            rec = one_run(name, seed, a.cap)
            entry['runs'].append(rec)
            print(name, json.dumps({k: v for k, v in rec.items() if k != 'scores'}), flush=True)
            if 'eval_noise' not in entry and rec.get('first_on_target_file'):
                try:
                    entry['eval_noise'] = eval_noise(name, rec)
                except Exception as e:  # noqa: BLE001 - record and go on
                    entry['eval_noise'] = {'error': f'{type(e).__name__}: {e}'}
            entry['summary'] = summarize(entry['runs'])
            save()
        else:
            continue
        break
    res['finished_unix'] = time.time()
    save()
    with tarfile.open(OUT / 'logs.tgz', 'w:gz') as tar:
        for p in sorted((OUT / 'runs').rglob('*')):
            if p.name in ('trainer.log', 'run.json', 'eval.json', 'net.json'):
                tar.add(p, arcname=str(p.relative_to(OUT)))
    for name, e in res['envs'].items():
        print(f'{name:24} {json.dumps(e.get("summary"))}')


if __name__ == '__main__':
    main()
