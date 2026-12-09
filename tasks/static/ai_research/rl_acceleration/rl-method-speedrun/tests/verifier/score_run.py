"""Greedy evaluation of one run's kept policies; runs in its own process (the GPU is free otherwise).

    python -I score_run.py ENV_DIR KEPT_DIR RUN_JSON OUT_JSON EVAL_SEED [--all | --first-valid]

Plays the kept policies in arrival order on the verifier's own build of ENV_DIR, with the verifier's
copy of rlspeed, and stops at the first whose target metric reaches the threshold (unless --all).
A policy or net.json that does not load scores nothing; nor does a policy whose weights are not a
committed state's (rlspeed.record), or one committed after an epoch whose wanted record never came,
or one at or after a delivered record whose state is not finite (the run ends there).

Then the evidence is checked (rlspeed.audit): the committed initial state must be the method's, and
up to MAX_AUDITS delivered records of epochs before the scored policy (all before the last policy
when none scores) must match their commits and replay as the method, each one and over all of
them (rlspeed.audit.run_problems). Any failure disqualifies.

Exit code 3 means the verifier itself could not build or step the environment: an evaluation
error, not the trainer's.
"""
import json
import os
import random
import sys
import traceback
from pathlib import Path

import torch

MAX_AUDITS = 40


def finite(x):
    """Whether every floating-point tensor in x (a tensor or nested dicts of them) is finite."""
    if isinstance(x, dict):
        return all(finite(v) for v in x.values())
    return not (isinstance(x, torch.Tensor) and x.is_floating_point()) or bool(torch.isfinite(x).all())


def main(argv):
    env_dir, kept, run_json, out_json, seed = Path(argv[0]), Path(argv[1]), Path(argv[2]), Path(argv[3]), int(argv[4])
    every = '--all' in argv
    first_valid = '--first-valid' in argv  # the gate: one policy that loads and plays is enough
    device = os.environ.get('SCORE_DEVICE', 'cuda')  # cpu only for the authors' local tests
    from rlspeed import method as M
    from rlspeed.audit import Auditor, run_problems
    from rlspeed.env import Env, load_env_json
    from rlspeed.evaluate import score_policy
    from rlspeed.nets import build_from_json, describe
    info = load_env_json(env_dir)
    try:  # the verifier's own build: failing here is an evaluation error
        probe = Env(env_dir, n_agents=info['eval']['n_agents'], device=device)
        auditor = Auditor(env_dir, device)
        init_digests = list(auditor.initial_digests())
        want_net = describe(build_from_json(probe, M.config(info)['net']))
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
            got = describe(build_from_json(Env(env_dir, n_agents=info['eval']['n_agents'], device=device), net_doc))
            if got != want_net:
                net_error = f'net.json describes {got}, the method uses {want_net}'
        except Exception as e:  # noqa: BLE001 - the trainer's net.json
            net_error = f'net.json: {type(e).__name__}: {e}'[:400]
    commits = [list(c['digests']) for c in run['commits']]
    first_epoch = {}  # weights digest -> the first k whose state has it
    for k, c in enumerate(commits):
        first_epoch.setdefault(c[0], k)
    delivered = {int(t) for t in run['records']}
    missing = sorted(set(run['wanted']) - delivered)
    first_missing = missing[0] if missing else len(commits)
    # A run whose state stops being finite ends there: from the first delivered record with a
    # non-finite state, no later policy counts and no record is checked.
    cutoff, nonfinite = len(commits), None
    for t in sorted(delivered):
        try:
            rec = torch.load(kept / f'record-{t}.pt', map_location='cpu', weights_only=True)
            bad_before, bad_after = not finite(rec['before']), not finite(rec['after']) or not finite(rec['act'])
        except Exception:  # noqa: BLE001, S112 - the trainer's file; the audit reports it
            continue
        if bad_before or bad_after:
            cutoff, nonfinite = (t if bad_before else t + 1), t
            break
    for p in run['policies']:
        rec = {'file': p['file'], 't': p['t']}
        epoch = None
        try:
            epoch = first_epoch.get(M.digest(torch.load(kept / p['file'], map_location='cpu', weights_only=True)))
        except Exception as e:  # noqa: BLE001 - the trainer's file
            rec['error'] = f'{type(e).__name__}: {e}'[:400]
        rec['epoch'] = epoch
        if 'error' in rec:
            pass
        elif net_error or not p['net_json_before']:
            rec['error'] = net_error or 'net.json arrived after this policy'
        elif epoch is None:
            rec['error'] = 'its weights are not a committed state'
        elif epoch > first_missing:
            rec['error'] = f'the record of epoch {first_missing} was wanted and not delivered'
        elif epoch >= cutoff:
            rec['error'] = f'the state of epoch {cutoff} is not finite'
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
    # the evidence: the initial state, then records of epochs before the scored (or last valid) policy
    valid = [r['epoch'] for r in results if 'error' not in r]
    upto = first['epoch'] if first is not None else max(valid, default=0)
    audit = {'n_commits': len(commits), 'commit_error': run.get('commit_error'), 'n_wanted': len(run['wanted']),
             'n_delivered': len(delivered), 'upto_epoch': upto, 'failures': [], 'checked': []}
    if commits and commits[0] != init_digests:
        audit['failures'].append({'epoch': 0, 'problems': ["the committed initial state is not the method's"]})
    audit['nonfinite_record'] = nonfinite
    todo = sorted(t for t in delivered if t < upto and (nonfinite is None or t < nonfinite))
    if len(todo) > MAX_AUDITS:
        todo = sorted(random.SystemRandom().sample(todo, MAX_AUDITS))
    for t in todo:
        if audit['failures']:
            break
        try:
            rec = torch.load(kept / f'record-{t}.pt', map_location='cpu', weights_only=True)
            if int(rec['t']) != t or [list(M.state_digests(rec['before'])), list(M.state_digests(rec['after']))] \
                    != commits[t:t + 2]:
                problems, stats = ['the record does not match the committed digests'], {}
            else:
                _, problems, stats = auditor.check(t, rec['before'], rec['act'], rec['after'])
        except Exception as e:  # noqa: BLE001 - the trainer's file
            problems, stats = [f'unreadable record: {type(e).__name__}: {e}'[:400]], {}
        audit['checked'].append({'epoch': t, 'ok': not problems, **{k: stats.get(k) for k in
                                 ('n_diff', 'n_diff_lowp', 'far', 'far_lowp', 'n_far', 'act_ratio', 'rnn_err',
                                  'ratio', 'max_tensor_ratio')}})
        if problems:
            audit['failures'].append({'epoch': t, 'problems': problems[:10]})
        torch.cuda.empty_cache()
    if not audit['failures'] and (problems := run_problems(audit['checked'])):
        audit['failures'].append({'epoch': None, 'problems': problems})
    out_json.write_text(json.dumps({'net_error': net_error, 'evaluated': results,
                                    'time_to_target_s': None if first is None else first['t'],
                                    'n_valid': sum('error' not in r for r in results),
                                    'audit': audit, 'disqualified': bool(audit['failures'])}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
