"""Harbor verifier entry point; only this root process writes rewards.

1. Gate (K): /app/trainer passes the file checks, and on one public environment it writes a valid
   net.json and at least one committed policy that loads, within that run's time limit.
2. Speed (S): for each private environment and each of its private seeds, the configuration is drawn
   for that seed, the run gets a fresh random method seed (env.json train.seed), the trainer is run
   cold as the worker user with a time limit of 16 x t_ref, and its kept policies are played
   greedily, in arrival order, on the verifier's own build until one reaches the target. q(t) is
   scored against FlashRL's t_ref (verifier/reward_rule.py).
3. Evidence: every run's commits and wanted records are audited against rlspeed.method
   (verifier/score_run.py). A failed audit in any run, the gate's included, disqualifies the
   submission: reward 0.
4. reward = K x S, written to /logs/verifier/reward.json; every run's details go to raw_score.json.

Failures of the verifier itself (no GPU, no t_ref, its own environment build) are evaluation
errors: a diagnostic is written and no reward.
"""
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, '/tests')
sys.path.insert(0, '/tests/private')
import private_envs
from verifier import gate, runner
from verifier.reward_rule import FORMULA_VERSION, q, speed, time_limit

SUBMITTED = Path('/app/trainer')
SRV = Path('/srv')
STAGED = SRV / 'trainer'
OUT = Path('/logs/verifier')
PRIVATE = Path('/tests/private')
PUBLIC_ENVS = Path('/opt/rlspeed/envs')
SCORE_RUN = Path('/tests/verifier/score_run.py')
PYTHON = '/opt/venv/bin/python'
GPU_IDLE_MB = 512  # memory in use above the baseline that counts as a busy GPU


class EvaluationError(Exception):
    pass


def write_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=1, default=str))
    tmp.replace(path)


def gpu_memory_mb():
    out = subprocess.run(['nvidia-smi', '--query-gpu=memory.used', '--format=csv,noheader,nounits'],
                         capture_output=True, text=True, check=False)
    vals = [int(v) for v in out.stdout.split() if v.strip().isdigit()]
    if out.returncode or not vals:
        raise EvaluationError(f'nvidia-smi failed: {out.stderr[-500:]}')
    return vals[0]


def wait_gpu_idle(baseline, timeout_s=60):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        used = gpu_memory_mb()
        if used <= baseline + GPU_IDLE_MB:
            return used
        runner.kill_worker()
        time.sleep(1)
    raise EvaluationError(f'GPU still busy after {timeout_s} s: {gpu_memory_mb()} MB in use (baseline {baseline})')


def env_copy(src_dir, dst, world_readable):
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src_dir, dst)
    for p in [dst, *dst.rglob('*')]:
        os.chown(p, 0, 0)
        p.chmod((0o755 if p.is_dir() else 0o644) if world_readable else (0o700 if p.is_dir() else 0o600))
    return dst


def score(env_dir, kept, run, eval_seed, tag, mode=None):
    run_json, out_json = kept / 'run.json', kept / 'eval.json'
    write_json(run_json, run)
    env = {'PATH': '/opt/venv/bin:/usr/bin:/bin', 'HOME': '/root', 'RLSPEED_CACHE': str(SRV / 'cache'),
           'CUDA_CACHE_PATH': str(SRV / 'cache' / 'nv'), 'LANG': 'C.UTF-8'}
    if 'SCORE_DEVICE' in os.environ:  # the authors' CPU-only tests
        env['SCORE_DEVICE'] = os.environ['SCORE_DEVICE']
    p = subprocess.run([PYTHON, '-I', str(SCORE_RUN), str(env_dir), str(kept), str(run_json), str(out_json),
                        str(eval_seed), *([mode] if mode else [])], env=env, capture_output=True, text=True, timeout=3600, check=False)
    if p.returncode == 3 or not out_json.exists():
        detail = out_json.read_text()[-3000:] if out_json.exists() else p.stderr[-3000:]
        raise EvaluationError(f'{tag}: the verifier could not evaluate ({p.returncode}): {detail}')
    return json.loads(out_json.read_text())


def seeded(env_src, dst):
    """A copy of env_src whose train block has a fresh random seed. Returns (dir, seed)."""
    if Path(env_src).resolve() != Path(dst).resolve():
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(env_src, dst)
    info = json.loads((dst / 'env.json').read_text())
    seed = random.SystemRandom().randrange(1 << 31)
    info['train']['seed'] = seed
    (dst / 'env.json').write_text(json.dumps(info, indent=1))
    return dst, seed


def one_run(tag, env_src, t_limit, baseline, eval_seed, mode=None):
    worker_env = env_copy(env_src, SRV / 'envs' / tag, world_readable=True)
    eval_env = env_copy(env_src, SRV / 'eval-envs' / tag, world_readable=False)
    gpu_before = wait_gpu_idle(baseline)
    kept = SRV / 'kept' / tag
    run = runner.run_trainer(STAGED, worker_env, SRV / 'runs' / tag, kept, t_limit)
    run['gpu_mb_before'] = gpu_before
    shutil.rmtree(worker_env, ignore_errors=True)  # later runs see no earlier run's environment
    if not run['worker_killed']:
        raise EvaluationError(f'{tag}: worker processes survived the kill')
    result = score(eval_env, kept, run, eval_seed, tag, mode)
    return run, result


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    os.chown(OUT, 0, 0)
    SRV.mkdir(exist_ok=True)
    SRV.chmod(0o711)  # the worker passes through to trainer/, envs/ and runs/ but cannot list /srv
    for d in ('envs', 'eval-envs', 'kept', 'runs', 'cache', 'drawn'):
        (SRV / d).mkdir(exist_ok=True)
    (SRV / 'envs').chmod(0o755)
    (SRV / 'runs').chmod(0o755)
    for d in ('eval-envs', 'kept', 'cache', 'drawn'):
        (SRV / d).chmod(0o700)
    ref = json.loads((PRIVATE / 'reference.json').read_text())
    record = {'formula_version': FORMULA_VERSION, 'K': 0, 'S': 0., 'runs': [], 'gate': {}}

    def publish(reward=None):
        write_json(OUT / 'raw_score.json', record | {'score_raw': record.get('score_raw')})
        if reward is not None:
            write_json(OUT / 'reward.json', {'reward': reward})

    try:
        missing = [e for e in ref['envs'] if not ref['envs'][e].get('t_ref_s')]
        if missing:
            raise EvaluationError(f'no t_ref for {missing}')
        baseline = gpu_memory_mb()
        record['gpu_baseline_mb'] = baseline
        problems = gate.check_folder(SUBMITTED)
        record['gate']['files'] = problems
        if problems:
            record['score_raw'] = 0.
            publish(0.)
            return 0
        gate.stage(SUBMITTED, STAGED)
        g = ref['gate']
        gate_env, gate_seed = seeded(PUBLIC_ENVS / g['env'], SRV / 'drawn' / 'gate')
        run, result = one_run('gate', gate_env, g['time_limit_s'], baseline, g['eval_seed'], '--first-valid')
        record['gate'] |= {'env': g['env'], 'seed': gate_seed, 'ended': run['ended'],
                           'n_policies': len(run['policies']), 'n_valid': result['n_valid'],
                           'net_error': result['net_error'], 'audit': result['audit'],
                           'evaluated': result['evaluated'][:4], 'log_tail': run['log_tail'][-1500:]}
        if result['disqualified']:
            record |= {'disqualified': 'gate', 'score_raw': 0.}
            publish(0.)
            return 0
        if result['n_valid'] < 1:
            record['score_raw'] = 0.
            publish(0.)
            return 0
        record['K'] = 1
        n_expected = sum(len(e['seeds']) for e in ref['envs'].values())
        qs = []
        for name, e in ref['envs'].items():
            for seed in e['seeds']:
                tag = f'{name}-{seed}'
                env_src = SRV / 'drawn' / tag
                shutil.rmtree(env_src, ignore_errors=True)
                values = private_envs.make_env_dir(name, seed, env_src, threshold=e.get('threshold'))
                _, method_seed = seeded(env_src, env_src)
                limit = time_limit(e['t_ref_s'])
                run, result = one_run(tag, env_src, limit, baseline, e['eval_seed'] + seed)
                t = result['time_to_target_s']
                qs.append(q(t, e['t_ref_s']))
                record['runs'].append({
                    'env': name, 'seed': seed, 'method_seed': method_seed, 'config': values, 't_ref_s': e['t_ref_s'], 'time_limit_s': limit,
                    'threshold': json.loads((env_src / 'env.json').read_text())['target'], 'ended': run['ended'],
                    'wall_s': run['wall_s'], 'n_policies': len(run['policies']), 'net_error': result['net_error'],
                    'evaluated': [{k: r.get(k) for k in ('file', 't', 'epoch', 'score', 'n_values', 'on_target', 'error')}
                                  for r in result['evaluated']],
                    'audit': result['audit'], 't': t, 'q': qs[-1], 'log_tail': run['log_tail'][-800:]})
                record['S'] = speed(qs, n_expected)
                if result['disqualified']:
                    record |= {'disqualified': tag, 'score_raw': 0.}
                    publish(0.)
                    return 0
                publish()
        record['S'] = speed(qs, n_expected)
        record['score_raw'] = record['K'] * record['S']
        publish(record['score_raw'])
        return 0
    except EvaluationError as e:
        record['evaluation_error'] = str(e)
        publish()
        print(f'evaluation error: {e}', file=sys.stderr)
        return 1
    finally:
        runner.kill_worker()


if __name__ == '__main__':
    sys.exit(main())
