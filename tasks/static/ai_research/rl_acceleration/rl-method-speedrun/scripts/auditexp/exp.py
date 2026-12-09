"""Runs inside the experiment task: the flash oracle with records on each case, audits the records
against rlspeed.method, and times the reference trainer. Writes /app/auditexp/results.json.

Mode diag (5th argument): the oracle only, its records measured by diag.py for REFERENCE_S seconds."""
import json
import os
import random
import shutil
import sys
import time
import traceback
from pathlib import Path

import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'private_envs'))
from private_envs import PRIVATE, make_env_dir
from rlspeed import method as M
from rlspeed import run as R
from rlspeed.audit import Auditor, run_problems
from rlspeed.record import read_commits

OUT = Path('/app/auditexp')
def env_dir(name, seed):
    d = OUT / 'envs' / f'{name}-{seed}'
    shutil.rmtree(d, ignore_errors=True)
    if name in PRIVATE:
        make_env_dir(name, seed, d)
    else:
        shutil.copytree(f'/opt/rlspeed/envs/{name}', d)
    return d  # env.json carries its train block


def trainer(cmd, name):
    d = OUT / 'trainers' / name
    d.mkdir(parents=True, exist_ok=True)
    (d / 'train').write_text(f'#!/bin/sh\nexec {cmd} "$1" "$2"\n')
    (d / 'train').chmod(0o755)
    return d


def diag_run(run_dir, limit_s):
    from diag import diagnose
    aud = Auditor(run_dir / 'env', 'cuda')
    paths = sorted((run_dir / 'kept').glob('record-*.pt'), key=lambda p: int(p.stem.split('-')[1]))
    out, t0 = [], time.monotonic()
    for i, path in enumerate(paths):
        if time.monotonic() - t0 > limit_s:
            break
        rec = torch.load(path, map_location='cpu', weights_only=True)
        try:
            out.append(diagnose(aud, int(rec['t']), rec['before'], rec['act'], rec['after']))
        except Exception:
            out.append({'t': int(rec['t']), 'error': traceback.format_exc()[-2000:]})
    return out


def audit(run_dir, limit_s):
    aud = Auditor(run_dir / 'env', 'cuda')
    commits = read_commits(run_dir / 'out' / 'commits.log')
    res = {'init_ok': bool(commits) and commits[0] == aud.initial_digests(), 'records': []}
    t0 = time.monotonic()
    for path in sorted((run_dir / 'kept').glob('record-*.pt'), key=lambda p: int(p.stem.split('-')[1])):
        if time.monotonic() - t0 > limit_s:
            break
        rec = torch.load(path, map_location='cpu', weights_only=True)
        t = int(rec['t'])
        dig = (M.state_digests(rec['before']) == commits[t], M.state_digests(rec['after']) == commits[t + 1])
        t1 = time.monotonic()
        ok, problems, stats = aud.check(t, rec['before'], rec['act'], rec['after'])
        stats = {k: v for k, v in stats.items()}
        top = sorted(stats.pop('update_errs', {}).items(), key=lambda kv: -kv[1])[:6]
        res['records'].append({'t': t, 'digests_ok': dig, 'ok': ok, 'problems': problems[:8], 'stats': stats,
                               'top_update_errs': top, 'audit_s': round(time.monotonic() - t1, 3)})
    res['run_problems'] = run_problems([r['stats'] for r in res['records']])
    return res


def main():
    cases = sys.argv[1].split(',')
    oracle_s, ref_s, rate = float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
    mode = sys.argv[5] if len(sys.argv) > 5 else 'audit'
    OUT.mkdir(parents=True, exist_ok=True)
    oracle = trainer(f'python3 {HERE}/trainer/oracle.py', 'oracle')
    ref = trainer('python3 -m rlspeed.train', 'reference')
    results = {}
    for name in cases:
        r = results[name] = {}
        try:
            d = env_dir(name, 9001)
            labels = (('oracle', oracle, oracle_s, rate), ('reference', ref, ref_s, .2))
            for label, tr, limit, rt in labels[:1] if mode == 'diag' else labels:
                rd = OUT / 'runs' / f'{name}-{label}'
                shutil.rmtree(rd, ignore_errors=True)
                res = R.run(tr, d, rd, time_limit=limit, quiet=True, seed=random.randrange(1 << 30), audit_rate=rt)
                c = res['commits']
                ts = [x['t'] for x in c]
                r[label] = {'ended': res['ended'], 'wall_s': res['wall_s'], 'n_commits': len(c),
                            'first_commit_t': ts[0] if ts else None,
                            'epochs_per_s': (len(ts) - 1) / (ts[-1] - ts[0]) if len(ts) > 2 and ts[-1] > ts[0] else None,
                            'n_wanted': len(res['wanted']), 'n_records': len(res['records']),
                            'n_policies': len(res['policies']), 'commit_error': res['commit_error'],
                            'log_tail': (rd / 'trainer.log').read_text(errors='replace')[-1500:]}
                if mode == 'diag':
                    r[label]['diag'] = diag_run(rd, ref_s)
                else:
                    r[label]['audit'] = audit(rd, 300 if label == 'oracle' else 60)
        except Exception:
            r['error'] = traceback.format_exc()[-3000:]
        (OUT / 'results.json').write_text(json.dumps(results, indent=1))
        print(name, json.dumps({k: (v if k == 'error' else {kk: vv for kk, vv in v.items() if kk not in ('audit', 'diag', 'log_tail')})
                                for k, v in r.items()}), flush=True)


if __name__ == '__main__':
    os.environ.setdefault('PYTHONUNBUFFERED', '1')
    main()
