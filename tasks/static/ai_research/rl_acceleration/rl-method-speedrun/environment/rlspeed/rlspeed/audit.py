"""Checking an epoch record against the method (rlspeed.method).

A record is what a trainer reports for one epoch t: the state before it, the actions it took and
the state after it (see rlspeed.record for the file format). The check replays the epoch from the
state before with the reference implementation, stepping the environment with the recorded
actions, and requires:

- environment: replaying the recorded actions from the recorded env state gives exactly the
  recorded env state after (ram byte for byte);
- actions: each recorded action is the one the reference samples from the same observation and
  random number, except where the reference is within TOL of choosing otherwise (a discrete
  choice whose random number lies within TOL['tie'] of a cumulative-probability boundary; a
  continuous action within TOL['cont'] of its scale);
- update: the change of every tensor of the state (weights, statistics, optimiser state) agrees
  with the reference's change from the same state and replayed batch within TOL['update']
  (relative L2 error of the change), the step counters exactly; the recurrent carry within
  TOL['rnn'].

    python -m rlspeed.audit RUN_DIR      # checks every record a run kept
"""
import argparse
import json
import sys
from pathlib import Path

import torch

from . import method as M
from .env import Env, load_env_json

TOL = {'tie': 2e-3, 'cont': 1e-2, 'update': 5e-2, 'rnn': 1e-2, 'max_flip_frac': 1e-3}


class Auditor:
    """Checks records of runs of one environment directory (with its train block)."""

    def __init__(self, env_dir, device=None):
        self.info = load_env_json(env_dir)
        self.cfg = M.config(self.info)
        self.env = Env(env_dir, self.cfg['n_agents'], device)
        self.net, self.act_rand, self.env_rand = M.init(self.env, self.cfg)
        self.opt = M.opt_init(self.net, self.cfg['optim'])

    def initial_digests(self):
        """The digests of the state before epoch 0."""
        net, _, env_rand = M.init(self.env, self.cfg)
        self.env.reset(env_rand[0])
        rnn = torch.zeros(self.env.n_agents, net.n_layers, net.n_hidden if net.is_rnn else 0,
                          device=self.env.device)
        return M.state_digests(M.get_state(self.env, net, M.opt_init(net, self.cfg['optim']), rnn))

    def check(self, t, before, act, after):
        """Checks epoch t. Returns (ok, problems: list of str, stats: dict)."""
        env, net, opt, cfg = self.env, self.net, self.opt, self.cfg
        problems = []
        try:
            _check_layout(self, before, after, act, problems)
        except (KeyError, ValueError, TypeError, RuntimeError) as e:
            problems.append(f'malformed record: {e}')
        if problems:
            return False, problems, {}
        dev = env.device
        before = _to(before, dev)
        after = _to(after, dev)
        act = act.to(dev)
        M.set_state(env, net, opt, before)
        rnn = before['env']['rnn'].clone()
        act_rand, env_rand = M.epoch_rands(self.act_rand, self.env_rand, t)
        stats = {'n_actions': act.shape[0] * act.shape[1] * act.shape[2], 'n_flips': 0, 'n_bad': 0,
                 'max_cont_err': 0.}

        def on_step(i, output, sampled, taken):
            bad, flips, cont_err = action_check(env, output, act_rand[i], sampled, taken)
            stats['n_bad'] += bad
            stats['n_flips'] += flips
            stats['max_cont_err'] = max(stats['max_cont_err'], cont_err)

        batch = M.rollout(env, net, rnn, act_rand, env_rand, actions=act, on_step=on_step)
        if stats['n_bad']:
            problems.append(f"{stats['n_bad']} actions are not the method's")
        if stats['n_flips'] > TOL['max_flip_frac'] * stats['n_actions']:
            problems.append(f"{stats['n_flips']} near-tie action flips, more than {TOL['max_flip_frac']:.0e} of all")
        ram_after = env.ram[:, :env.n_ram_bytes]
        if not torch.equal(ram_after, after['env']['ram']):
            n = int((ram_after != after['env']['ram']).any(1).sum())
            problems.append(f'env state after replay differs in {n} of {len(ram_after)} envs')
        stats['rnn_err'] = rel_err(after['env']['rnn'], batch['rnn'])
        if stats['rnn_err'] > TOL['rnn']:
            problems.append(f"recurrent state differs by {stats['rnn_err']:.2e}")
        with torch.enable_grad():
            M.update(env, net, opt, batch, t, cfg)
        ref = M.get_state(env, net, opt, batch['rnn'])
        errs = {}
        for part in ('weights', 'opt'):
            for k, ref_v in ref[part].items():
                b, a = before[part][k], after[part][k]
                if not ref_v.is_floating_point():
                    if not torch.equal(a, ref_v):
                        problems.append(f'{part}.{k}: {a.tolist()} != {ref_v.tolist()}')
                    continue
                errs[f'{part}.{k}'] = rel_err(a - b, ref_v - b)
        stats['update_errs'] = errs
        stats['max_update_err'] = max(errs.values(), default=0.)
        for k, e in errs.items():
            if not e <= TOL['update']:
                problems.append(f'{k}: change differs from the method by {e:.2e}')
        return not problems, problems, stats


def _to(state, dev):
    return {part: {k: v.to(dev) for k, v in d.items()} for part, d in state.items()}


def _check_layout(aud, before, after, act, problems):
    ref = M.get_state(aud.env, aud.net, aud.opt, torch.zeros(
        aud.env.n_agents, aud.net.n_layers, aud.net.n_hidden if aud.net.is_rnn else 0))
    for name, st in (('before', before), ('after', after)):
        if set(st) != {'weights', 'opt', 'env'}:
            raise ValueError(f'{name}: parts {sorted(st)}')
        for part in ('weights', 'opt', 'env'):
            if set(st[part]) != set(ref[part]):
                raise ValueError(f'{name}.{part}: keys {sorted(set(st[part]) ^ set(ref[part]))} differ')
            for k, v in st[part].items():
                r = ref[part][k]
                if not isinstance(v, torch.Tensor) or v.dtype != r.dtype or v.shape != r.shape:
                    raise ValueError(f'{name}.{part}.{k}: want {r.dtype} {tuple(r.shape)}')
                if v.is_floating_point() and not torch.isfinite(v).all():
                    problems.append(f'{name}.{part}.{k} is not finite')
    want = (aud.cfg['n_steps'], aud.env.n_agents, aud.env.n_act)
    if not isinstance(act, torch.Tensor) or act.dtype != torch.float32 or tuple(act.shape) != want:
        raise ValueError(f'act: want float32 {want}')
    if not torch.isfinite(act).all():
        problems.append('act is not finite')
    for h, n in enumerate(aud.env.disc_acts):  # checked before the env ever steps with them
        a = act[..., aud.env.n_cont_acts + h]
        if not ((a == a.round()) & (a >= 0) & (a < n)).all():
            problems.append(f'act: discrete head {h} has values that are not choices 0..{n - 1}')


def rel_err(x, ref):
    """||x - ref|| / ||ref|| (L2), with a floor of 1e-8 per element on ||ref||."""
    x, ref = x.double(), ref.double()
    floor = 1e-8 * ref.numel() ** .5
    return float((x - ref).norm() / max(float(ref.norm()), floor)) if ref.numel() else 0.


@torch.no_grad()
def action_check(env, output, rand, sampled, taken):
    """(n bad actions, n near-tie flips, max continuous error in units of TOL's scale)."""
    bad = flips = 0
    cont_err = 0.
    if env.n_cont_acts:
        n = env.n_cont_acts
        mean, std = output[:, :n], output[:, n:2 * n].clip(-20, 2).exp()
        randn = ((2 * rand[:, :n] - 1).erfinv() * 2 ** .5)
        scale = mean.abs() + std * (1 + randn.abs()) + 1e-6
        err = (taken[:, :n] - sampled[:, :n]).abs() / scale
        cont_err = float(err.max()) if err.numel() else 0.
        bad += int((err > TOL['cont']).sum())
    if env.n_disc_acts:
        logits = output[:, 2 * env.n_cont_acts:-1]
        for h, logits_h in enumerate(logits.split(env.disc_acts, -1)):
            j = env.n_cont_acts + h
            a_ref, a = sampled[:, j].long(), taken[:, j]
            valid = (a == a.round()) & (a >= 0) & (a < logits_h.shape[-1])
            a = a.long().clamp(0, logits_h.shape[-1] - 1)
            diff = a != a_ref
            cdf = logits_h.softmax(-1).cumsum(-1)
            r = rand[:, j]
            # the boundary farthest from r between the two choices must be within the tie tolerance
            far = torch.where(a > a_ref, cdf.gather(1, (a - 1).clamp(min=0)[:, None])[:, 0] - r,
                              r - cdf.gather(1, a[:, None])[:, 0])
            tie = diff & (far <= TOL['tie'])
            bad += int((~valid).sum() + (diff & ~tie & valid).sum())
            flips += int((tie & valid).sum())
    return bad, flips, cont_err


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('run_dir')
    args = ap.parse_args(argv)
    from .record import read_commits
    run = Path(args.run_dir)
    aud = Auditor(run / 'env')
    commits = read_commits(run / 'out' / 'commits.log')
    ok_all = True
    init = aud.initial_digests()
    if not commits or commits[0] != init:
        print('epoch 0: the initial state is not the method\'s')
        ok_all = False
    for path in sorted((run / 'kept').glob('record-*.pt'), key=lambda p: int(p.stem.split('-')[1])):
        rec = torch.load(path, map_location='cpu', weights_only=True)
        t = int(rec['t'])
        if len(commits) < t + 2 or M.state_digests(rec['before']) != commits[t] \
                or M.state_digests(rec['after']) != commits[t + 1]:
            print(f'epoch {t}: record does not match the committed digests')
            ok_all = False
            continue
        ok, problems, stats = aud.check(t, rec['before'], rec['act'], rec['after'])
        ok_all &= ok
        brief = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in stats.items() if k != 'update_errs'}
        print(f"epoch {t}: {'ok' if ok else 'FAILED'} {json.dumps(brief)}")
        for p in problems:
            print('   ', p)
    sys.exit(0 if ok_all else 1)


if __name__ == '__main__':
    main()
