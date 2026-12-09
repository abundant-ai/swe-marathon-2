"""Sweep oracle configurations on the private environments (development; GPU).

Reads /solution/plan.json: a list of {"env": NAME, "variant": LABEL, "override": {...}, "seeds": [...],
"cap": SECONDS, optional "threshold" and "env_over" (configuration values overriding the drawn ones)}. For each entry and seed it draws the private environment's configuration for that
seed, runs the oracle trainer cold through `rlspeed.run` with ORACLE_OVERRIDE, evaluates the kept
policies with `rlspeed.evaluate --all` (every policy, so the learning curve is visible), and records
the time to target and the curve. Writes /app/sweep/results.json after every run.
"""
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

OUT = Path('/app/sweep')
TRAINER = Path('/app/trainer')
SOLUTION = Path('/solution')
sys.path.insert(0, str(SOLUTION / 'private'))
import private_envs as pe


def sh(cmd, timeout=None, env=None):
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, check=False)
        code, text = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        code, text = 'timeout', ''
    except OSError as e:
        code, text = 'oserror', str(e)
    return {'code': code, 'seconds': round(time.monotonic() - t0, 2), 'tail': text[-3000:]}


def main():
    plan = json.loads((SOLUTION / 'plan.json').read_text())
    budget = float(os.environ.get('SWEEP_BUDGET_S', '12600'))
    t_start = time.monotonic()
    OUT.mkdir(parents=True, exist_ok=True)
    if TRAINER.exists():
        shutil.rmtree(TRAINER)
    shutil.copytree(SOLUTION / 'trainer', TRAINER)
    smi = sh(['nvidia-smi', '--query-gpu=name,driver_version', '--format=csv,noheader'])
    res = {'gpu': smi['tail'].strip(), 'runs': []}

    def save():
        res['elapsed_s'] = round(time.monotonic() - t_start, 1)
        tmp = OUT / '.results.tmp'
        tmp.write_text(json.dumps(res, indent=1))
        tmp.replace(OUT / 'results.json')

    for entry in plan:
        for seed in entry['seeds']:
            if time.monotonic() - t_start > budget:
                res['stopped'] = f"budget reached before {entry['env']} {entry['variant']} seed {seed}"
                save()
                break
            tag = f"{entry['env']}-{entry['variant']}-s{seed}"
            env_dir, run_dir = OUT / 'envs' / tag, OUT / 'runs' / tag
            for d in (env_dir, run_dir):
                if d.exists():
                    shutil.rmtree(d)
            pe.make_env_dir(entry['env'], seed, env_dir, threshold=entry.get('threshold'), over=entry.get('env_over'))
            env = dict(os.environ, ORACLE_SEED=str(seed), ORACLE_OVERRIDE=json.dumps(entry['override']))
            cap = entry.get('cap', 300)
            r = sh([sys.executable, '-m', 'rlspeed.run', '--trainer', str(TRAINER), '--env', str(env_dir),
                    '--out', str(run_dir), '--time-limit', str(cap), '--quiet'], timeout=cap + 300, env=env)
            rec = {'tag': tag, 'env': entry['env'], 'variant': entry['variant'], 'seed': seed,
                   'override': entry['override'], 'run_code': r['code']}
            if (run_dir / 'run.json').exists():
                run = json.loads((run_dir / 'run.json').read_text())
                rec |= {'ended': run['ended'], 'wall_s': run['wall_s'], 'n_policies': len(run['policies']),
                        'first_policy_t': run['policies'][0]['t'] if run['policies'] else None}
                log = (run_dir / 'trainer.log').read_text(errors='replace').splitlines()
                rec['trainer_tail'] = log[-3:]
                rec['train_curve'] = [ln.split(']', 1)[1].strip() for ln in log if 'saved policy' in ln][:120]
                e = sh([sys.executable, '-m', 'rlspeed.evaluate', str(run_dir), '--all'], timeout=3600)
                if (run_dir / 'eval.json').exists():
                    ev = json.loads((run_dir / 'eval.json').read_text())
                    rec['time_to_target_s'] = ev['time_to_target_s']
                    rec['eval_curve'] = [(x['t'], x.get('score')) for x in ev['evaluated']]
                    rec['eval_s'] = round(sum(x.get('eval_s', 0) for x in ev['evaluated']), 1)
                else:
                    rec['eval_error'] = e['tail'][-1500:]
            else:
                rec['error'] = r['tail'][-1500:]
            res['runs'].append(rec)
            print(tag, rec.get('ended'), rec.get('wall_s'), 'ttt', rec.get('time_to_target_s'), flush=True)
            save()
        else:
            continue
        break
    save()
    with tarfile.open(OUT / 'logs.tgz', 'w:gz') as tar:
        for p in sorted((OUT / 'runs').rglob('*')):
            if p.name in ('trainer.log', 'run.json', 'eval.json', 'net.json'):
                tar.add(p, arcname=str(p.relative_to(OUT)))


if __name__ == '__main__':
    main()
