"""Greedy evaluation of one run's kept policies; runs in its own process (the GPU is free otherwise).

    python -I score_run.py ENV_DIR KEPT_DIR RUN_JSON OUT_JSON EVAL_SEED [--all | --first-valid]

Plays the kept policies in arrival order on the verifier's own build of ENV_DIR, with the verifier's
copy of rlspeed, and stops at the first whose target metric reaches the threshold (unless --all).
A policy or net.json that does not load scores nothing. Exit code 3 means the verifier itself could
not build or step the environment: an evaluation error, not the trainer's.
"""
import json
import os
import sys
import traceback
from pathlib import Path

import torch


def main(argv):
    env_dir, kept, run_json, out_json, seed = Path(argv[0]), Path(argv[1]), Path(argv[2]), Path(argv[3]), int(argv[4])
    every = '--all' in argv
    first_valid = '--first-valid' in argv  # the gate: one policy that loads and plays is enough
    device = os.environ.get('SCORE_DEVICE', 'cuda')  # cpu only for the authors' local tests
    from rlspeed.env import Env, load_env_json
    from rlspeed.evaluate import score_policy
    from rlspeed.nets import build_from_json
    info = load_env_json(env_dir)
    try:  # the verifier's own build: failing here is an evaluation error
        probe = Env(env_dir, n_agents=info['eval']['n_agents'], device=device)
        del probe
    except Exception:  # noqa: BLE001
        out_json.write_text(json.dumps({'error': 'environment build failed', 'trace': traceback.format_exc()}))
        return 3
    run = json.loads(run_json.read_text())
    results, first = [], None
    net_json = kept / 'net.json'
    net_doc, net_error = None, None
    if not net_json.exists():
        net_error = 'no net.json'
    else:
        try:
            net_doc = json.loads(net_json.read_text())
            build_from_json(Env(env_dir, n_agents=info['eval']['n_agents'], device=device), net_doc)
        except Exception as e:  # noqa: BLE001 - the trainer's net.json
            net_error = f'net.json: {type(e).__name__}: {e}'[:400]
    for p in run['policies']:
        rec = {'file': p['file'], 't': p['t']}
        if net_error or not p['net_json_before']:
            rec['error'] = net_error or 'net.json arrived after this policy'
        else:
            try:
                rec |= score_policy(env_dir, net_doc, kept / p['file'], device=device, seed=seed)
            except Exception as e:  # noqa: BLE001 - the trainer's weights
                rec['error'] = f'{type(e).__name__}: {e}'[:400]
        rec['on_target'] = bool(rec.get('on_target'))
        results.append(rec)
        torch.cuda.empty_cache()
        if first_valid and 'error' not in rec:
            break
        if rec['on_target'] and first is None:
            first = rec
            if not every:
                break
    out_json.write_text(json.dumps({'net_error': net_error, 'evaluated': results,
                                    'time_to_target_s': None if first is None else first['t'],
                                    'n_valid': sum('error' not in r for r in results)}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
