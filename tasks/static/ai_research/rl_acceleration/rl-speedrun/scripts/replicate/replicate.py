"""Replicate FlashRL's published results on this machine's GPU, with FlashRL's own train.py.

Every tuned configuration in FlashRL's env classes (`CONFIGS`) carries the author's result in a
comment, e.g. AtariBreakout pixels: "4.5 s, 45/48 seeds >= 100". This script runs each
configuration through `train.main` unchanged, over the same number of seeds, and records per seed:

- FlashRL's own measure: the target metric of the training batch (sampled actions) at the last
  epoch, plus its mean over the last 10% of epochs and the first epoch on target;
- training time (FlashRL's logged `time`), process launch to train start, and launch to target;
- a greedy evaluation of the saved final policy, which is what this task's verifier will measure.

Seed 1 of each configuration runs in a fresh process with an empty build cache (cold); the other
seeds run in a second process that reuses the build (warm). Results go to RESULTS after every seed.

Usage: python replicate.py [--only Env/config ...] [--seeds-scale F]
"""
import argparse
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

FLASHRL = Path(os.environ.get('FLASHRL_DIR', '/opt/flashrl'))
OUT = Path(os.environ.get('REPLICATE_OUT', '/app/replicate'))
RESULTS = OUT / 'results.json'
CACHE = Path.home() / '.cache' / 'flashrl'
BACKEND = os.environ.get('REPLICATE_BACKEND')  # flash (FlashRL's default) or torch; headroom runs set it

# (env, config, seeds, published claim). Seeds follow the author's counts where the comment gives
# one; otherwise 8. The claim is the CONFIGS comment at commit 64a404b7, verbatim.
CASES = [
    ('Cookie', 'state', 16, '0.011 s, 16/16, web\'s hparams, 2026-10-24 (8/8 seeds within the budget)'),
    ('Cookie', 'hide', 8, '0.4 s (8/8 seeds within the budget)'),
    ('Cookie', 'pixels', 8, '0.26 s, 8/8, 2026-10-26'),
    ('SelfplayPong', 'state', 16, '0.027 s, 16/16, web\'s hparams, 2026-10-24'),
    ('SelfplayPong', 'pixels', 24, '0.084 s, 24/24, web\'s hparams, 2026-10-24'),
    ('Cartpole', 'state', 16, '16/16 seeds solved; 0.012 s, still 8/8 at 800 epochs'),
    ('Cartpole', 'pixels', 8, 'the frame diff only, 8/8 seeds >= 475 (median 498) in 5 s, 2026-10-25'),
    ('Snake', '8x8', 4, '0.24 s, 4/4, web\'s hparams and threshold'),
    ('Snake', '32x32', 4, '6 s, 4/4, heads 1 2026-10-28'),
    ('AtariPong', 'pixels', 48, ('2026-11-05: 41/48 seeds >= 13 points, median 16.3, worst 10; '
                                 'blog: ~1 s on an RTX 5090, median 16 of 16 seeds')),
    ('AtariPong', 'ram', 8, '0.09 s'),
    ('AtariBreakout', 'pixels', 48, '4.5 s, 45/48 seeds >= 100'),
    ('AtariBreakout', 'ram', 8, '19 s, 7/8, median 395'),
    ('G2048', 'state', 3, '~40 s, greedy win .77/.70/.76 (3 seeds), 2026-10-30'),
]
EVAL_SECONDS = {'G2048': 30.0}  # greedy evaluation budget per seed; 2048 games are long
EVAL_DEFAULT_SECONDS = 8.0
EVAL_MAX_EPOCHS = 400
SMI_QUERY = '--query-gpu=name,driver_version,compute_cap,memory.total,clocks.max.sm,power.limit'
TORCH_INFO = 'import torch; print(torch.__version__, torch.version.cuda, torch.cuda.get_device_name())'


def sh(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return f'error: {e}'


def save(results):
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS.with_suffix('.tmp')
    tmp.write_text(json.dumps(results, indent=1))
    tmp.replace(RESULTS)


# ---------------------------------------------------------------------------------------------
# worker: runs seeds of one configuration in this process


def parse_log(path):
    sys.path.insert(0, str(FLASHRL))
    from tplt.tqdm import LogReader
    reader = LogReader(str(path))
    series = {}
    for k, _lbl, x, v, _seconds in reader.read():
        series.setdefault(k, {})[int(x)] = v
    return {k: [d[i] for i in sorted(d)] for k, d in series.items()}


def greedy_eval(args, pt_path, i_target, seconds):
    import flashrl as frl
    import torch
    Env = frl.env.ENVS[args.env]
    env_kwargs = dict(args.env_kwargs)
    env_kwargs['device'] = args.device
    env = Env(n_agents=args.n_agents, **env_kwargs)
    torch.manual_seed(10_000 + args.seed)
    Net = {'mlp': frl.MLP, 'mingru': frl.MinGRU}[args.net]
    embed = frl.PatchEmbed(env, **dict(args.embed)) if args.embed else None
    net = Net.from_env(env, args.n_hidden, args.n_layers, embed=embed, **dict(args.net_kwargs))
    net.load_state_dict(torch.load(pt_path, map_location=env.device, weights_only=True))
    bufs = frl.get_buffers(env, net, args.n_steps, greedy=True)
    frl.flash.setup_flash(env, net, bufs, optim=args.optim)
    env.reset(bufs['env_rand'][0])
    t0, values, epochs = time.perf_counter(), [], 0
    while epochs < EVAL_MAX_EPOCHS and time.perf_counter() - t0 < seconds:
        frl.flash.rollout(env, net, bufs, args.gamma, args.lambda_)
        v = bufs['metrics_mean'][i_target, 0].item()
        epochs += 1
        if not math.isnan(v):
            values.append(v)
    return {'greedy_mean': statistics.fmean(values) if values else None,
            'greedy_epochs_with_episodes': len(values), 'greedy_epochs': epochs,
            'greedy_steps_per_agent': epochs * args.n_steps,
            'greedy_s': round(time.perf_counter() - t0, 2)}


def worker(env_name, config, seeds, launch_t):
    t_import0 = time.time()
    sys.path.insert(0, str(FLASHRL))
    import flashrl as frl
    import torch
    import train as train_mod  # FlashRL's train.py, unmodified
    from flashrl.main import CORE_METRICS
    t_import1 = time.time()
    logdir = OUT / 'logs' / f'{env_name}-{config}'
    for seed in seeds:
        argv = ['--env', env_name, '-c', config, '--seed', str(seed), '--plots', 'none',
                '--play_time', 'none', '--log', str(logdir)]
        if BACKEND:
            argv += ['-b', BACKEND]
        args = train_mod.parse_args(argv)
        Env = frl.env.ENVS[env_name]
        metric = Env.TARGET.get('metric', 'return')
        threshold = getattr(args, 'threshold', None)
        if threshold is None:
            threshold = Env.TARGET.get('threshold')
        rec = {'env': env_name, 'config': config, 'seed': seed, 'metric': metric,
               'threshold': threshold, 'n_agents': args.n_agents, 'n_steps': args.n_steps,
               'n_epochs': args.n_epochs, 'net': args.net, 'n_hidden': args.n_hidden,
               'n_layers': args.n_layers, 'optim': args.optim, 'embed': dict(args.embed) or None,
               'env_kwargs': dict(args.env_kwargs) or None, 'backend': args.backend,
               'device': args.device}
        try:
            t0 = time.time()
            pbar = train_mod.main(args)
            if torch.cuda.is_available():
                torch.cuda.synchronize()
            t1 = time.time()
            log = Path(pbar.log_path)
            s = parse_log(log)
            times, target = s['time'], s[metric]
            n = len(target)
            tail = [v for v in target[n - max(1, n // 10):] if not math.isnan(v)]
            first = next((i for i, v in enumerate(target) if v >= threshold), None)
            train_s = times[-1]
            setup_s = (t1 - t0) - train_s  # env build + kernel compile/load + buffers + save
            rec |= {'call_s': round(t1 - t0, 3), 'train_s': round(train_s, 3),
                    'setup_s': round(setup_s, 3),
                    'launch_to_call_s': round(t0 - launch_t, 3),
                    'final': target[-1], 'tail_mean': statistics.fmean(tail) if tail else None,
                    'best': max((v for v in target if not math.isnan(v)), default=None),
                    'first_epoch_on_target': first,
                    'train_s_to_target': None if first is None else round(times[first], 3),
                    'launch_s_to_target': None if first is None else
                    round(t0 - launch_t + setup_s + times[first], 3),
                    'sps': round(args.n_agents * args.n_steps * n / train_s) if train_s else None,
                    'curve_every_10': [round(v, 4) for v in target[::10]] + [round(target[-1], 4)],
                    'log': str(log)}
            i_target = [*CORE_METRICS, *Env.ENV_METRICS].index(metric)
            secs = EVAL_SECONDS.get(env_name, EVAL_DEFAULT_SECONDS)
            rec |= greedy_eval(args, log.with_suffix('.pt'), i_target, secs)
        except Exception as e:  # noqa: BLE001 -- keep going: one failed seed must not hide the others
            import traceback
            rec['error'] = traceback.format_exc()[-3000:]
            print(f'seed {seed} failed: {e!r}', file=sys.stderr)
        rec['import_s'] = round(t_import1 - t_import0, 3)
        print('RESULT ' + json.dumps(rec), flush=True)


# ---------------------------------------------------------------------------------------------
# orchestrator


def run_worker(env_name, config, seeds, timeout):
    launch_t = time.time()
    cmd = [sys.executable, __file__, '--worker', env_name, config, ','.join(map(str, seeds)),
           repr(launch_t)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False,
                           cwd=FLASHRL)
        out, err, code = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        def text(b):
            return b.decode(errors='replace') if isinstance(b, bytes) else (b or '')
        out, err, code = text(e.stdout), text(e.stderr), 'timeout'
    recs = [json.loads(line[7:]) for line in out.splitlines() if line.startswith('RESULT ')]
    return recs, {'code': code, 'wall_s': round(time.time() - launch_t, 2),
                  'stderr_tail': err[-2500:]}


def summarize(env_name, config, claim, recs, threshold):
    ok = [r for r in recs if 'error' not in r]
    def stat(key):
        xs = sorted(r[key] for r in ok if r.get(key) is not None)
        return {'median': statistics.median(xs), 'min': xs[0], 'max': xs[-1]} if xs else None
    def count(key):
        return sum(1 for r in ok if r.get(key) is not None and r[key] >= threshold)
    cold = [r for r in ok if r.get('cold')]
    warm = [r for r in ok if not r.get('cold')]
    return {'env': env_name, 'config': config, 'claim': claim, 'threshold': threshold,
            'seeds': len(recs), 'failed': len(recs) - len(ok),
            'final_on_target': count('final'), 'tail_on_target': count('tail_mean'),
            'greedy_on_target': count('greedy_mean'),
            'reached_during_training': sum(1 for r in ok if r.get('first_epoch_on_target') is not None),
            'final': stat('final'), 'greedy': stat('greedy_mean'), 'train_s': stat('train_s'),
            'train_s_to_target': stat('train_s_to_target'),
            'cold_setup_s': stat_of([r['setup_s'] for r in cold]),
            'warm_setup_s': stat_of([r['setup_s'] for r in warm]),
            'cold_launch_s_to_target': stat_of([r['launch_s_to_target'] for r in cold
                                                if r.get('launch_s_to_target') is not None]),
            'sps': stat('sps')}


def stat_of(xs):
    xs = sorted(xs)
    return {'median': statistics.median(xs), 'min': xs[0], 'max': xs[-1]} if xs else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', nargs='*', help='Env/config entries to run')
    ap.add_argument('--seeds-scale', type=float, default=1.0)
    ap.add_argument('--n-seeds', type=int, help='seeds per configuration, overriding CASES and --seeds-scale')
    a = ap.parse_args()
    results = {'flashrl_commit': os.environ.get('FLASHRL_COMMIT'), 'gpu_label': os.environ.get('PROBE_GPU'),
               'backend': BACKEND or 'flash',
               'started_unix': time.time(),
               'machine': {'nvidia_smi': sh(['nvidia-smi', SMI_QUERY, '--format=csv,noheader']),
                           'torch': sh([sys.executable, '-c', TORCH_INFO]),
                           'cpus': os.cpu_count()},
               'cases': [], 'summary': []}
    save(results)
    for env_name, config, n_seeds, claim in CASES:
        if a.only and f'{env_name}/{config}' not in a.only:
            continue
        n = a.n_seeds or max(1, round(n_seeds * a.seeds_scale))
        shutil.rmtree(CACHE, ignore_errors=True)
        recs, info_cold = run_worker(env_name, config, [1], timeout=1200)
        for r in recs:
            r['cold'] = True
        warm, info_warm = run_worker(env_name, config, list(range(2, n + 1)), timeout=3600) if n > 1 else ([], None)
        recs += warm
        threshold = recs[0]['threshold'] if recs else None
        case = {'env': env_name, 'config': config, 'claim': claim, 'cold_process': info_cold,
                'warm_process': info_warm, 'seeds': recs}
        results['cases'].append(case)
        if recs:
            results['summary'].append(summarize(env_name, config, claim, recs, threshold))
        save(results)
        s = results['summary'][-1] if recs else {}
        print(f'{env_name}/{config}: {s.get("final_on_target")}/{len(recs)} final, '
              f'{s.get("greedy_on_target")} greedy, train {s.get("train_s")}', flush=True)
    results['finished_unix'] = time.time()
    save(results)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--worker':
        _, _, env_name, config, seeds, launch_t = sys.argv
        worker(env_name, config, [int(s) for s in seeds.split(',')], float(launch_t))
    else:
        main()
