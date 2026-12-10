"""Score one run; runs in its own process (the GPU is free otherwise).

    python -I score_run.py RUN_DIR OUT_JSON EVAL_SEED [--first-valid]

RUN_DIR is laid out as rlspeed.run's: env/ (the verifier's copy of the run's environment, with its
seed and [task]), kept/ (policies, records, actions.bin, commits.log) and run.json.

1. Precheck (rlspeed.audit.precheck): the commit log, the committed initial state and actions.bin.
   Policies count only up to the first epoch whose wanted record was not delivered.
2. The kept policies are played greedily in arrival order (rlspeed.evaluate.score_policy) until one
   reaches the target; with --first-valid (the gate), until one is valid. A policy counts only if
   its weights are its committed state's. Play stops after EVAL_BUDGET_S seconds of evaluation;
   the policies left are not scored.
3. Up to MAX_AUDITS delivered records of epochs before the scored policy's state (before the last
   valid policy's when none scores) are checked against the method (rlspeed.audit.check_records).
   Any failure, here or in the precheck, disqualifies.

Exit code 3 means the verifier itself could not build or step the environment: an evaluation error,
not the trainer's.
"""
import json
import random
import sys
import time
import traceback
from pathlib import Path

import torch

MAX_AUDITS = 24


def main(argv):
    run_dir, out_json, seed = Path(argv[0]), Path(argv[1]), int(argv[2])
    first_valid = '--first-valid' in argv
    from rlspeed import config
    from rlspeed.audit import Auditor, check_records, precheck
    from rlspeed.digest import digest_bytes
    from rlspeed.evaluate import EVAL_BUDGET_S, score_policy
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    try:  # the verifier's own build: failing here is an evaluation error
        aud = Auditor(run_dir, device)
        cfg = config.load(run_dir / 'env')
        target = float(cfg['task']['target'])
    except Exception:  # noqa: BLE001
        out_json.write_text(json.dumps({'error': 'environment build failed', 'trace': traceback.format_exc()}))
        return 3
    info = aud.info
    problems, valid_until = precheck(aud)
    commits = aud.commits
    results, first, spent = [], None, 0.
    for p in info['policies']:
        r = {'file': p['file'], 'k': p['k'], 't': p['t']}
        if spent >= EVAL_BUDGET_S:
            r['error'] = 'not scored: the evaluation budget was spent'
            results.append(r)
            continue
        k = p['k']
        try:
            data = (run_dir / 'kept' / p['file']).read_bytes()
        except OSError as e:
            data, r['error'] = None, f'unreadable: {e}'[:200]
        if data is None:
            pass
        elif k >= len(commits) or digest_bytes(data) != commits[k][0]:
            r['error'] = 'its weights are not the committed state'
        elif k > valid_until:
            r['error'] = f'the record of epoch {valid_until} was wanted and not delivered'
        else:
            flat = torch.frombuffer(bytearray(data), dtype=torch.float32)
            if not torch.isfinite(flat).all():
                r['error'] = 'its weights are not finite'
            else:
                t0 = time.monotonic()
                try:
                    r['perf'], r['episodes'] = score_policy(run_dir / 'env', cfg, flat, seed=seed, device=device)
                except Exception:  # noqa: BLE001 - an evaluation error, not the trainer's
                    out_json.write_text(json.dumps({'error': 'evaluation failed', 'trace': traceback.format_exc()}))
                    return 3
                spent += time.monotonic() - t0
                r['on_target'] = bool(r['perf'] >= target)  # nan (no finished episode) is not on target
        results.append(r)
        if device == 'cuda':
            torch.cuda.empty_cache()
        if first_valid and 'error' not in r:
            first = r
            break
        if r.get('on_target'):
            first = r
            break
    valid = [r['k'] for r in results if 'error' not in r]
    upto = first['k'] if first is not None else max(valid, default=0)
    todo = sorted(int(t) for t in info['records'] if int(t) + 1 <= min(upto, valid_until))
    if len(todo) > MAX_AUDITS:
        todo = sorted(random.SystemRandom().sample(todo, MAX_AUDITS))
    checked = []
    if not problems:
        problems, checked = check_records(aud, todo)
    hit = first if (first is not None and first.get('on_target')) else None
    out_json.write_text(json.dumps({
        'target': target, 'evaluated': results, 'time_to_target_s': None if hit is None else hit['t'],
        'n_valid': len(valid), 'disqualified': bool(problems),
        'audit': {'problems': problems[:10], 'valid_until': valid_until, 'n_commits': len(commits),
                  'n_wanted': len(info['wanted']), 'n_delivered': len(info['records']), 'upto': upto,
                  'checked': checked}}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
