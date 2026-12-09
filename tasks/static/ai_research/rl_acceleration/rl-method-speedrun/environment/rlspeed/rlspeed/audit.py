"""Checking an epoch record against the method (rlspeed.method).

A record is what a trainer reports for one epoch t: the state before it, the actions it took and
the state after it (see rlspeed.record for the file format). The check replays the epoch from the
state before with the reference implementation in float32, stepping the environment with the
recorded actions, and again with the reference in bfloat16 (the net's weights, inputs, outputs and
gradients rounded to bfloat16). How far the bfloat16 run lands from the float32 one is the
yardstick for rounding: a trainer may differ from the float32 reference by rounding, but by less
than the bfloat16 reference does. The check requires:

- environment: replaying the recorded actions from the recorded env state gives exactly the
  recorded env state after (ram byte for byte);
- actions: no more of the recorded actions differ from the float32 reference's than the bfloat16
  reference's do (plus TOL['act_slack']), and at most TOL['far_slack'] of them lie further than
  max(TOL['far_ratio'] x the bfloat16 reference's largest, TOL['far_floor']) from the reference's
  decision. The distance: for a discrete choice, how far its random number lies past the
  cumulative-probability boundary between the two choices; for a continuous action, the
  difference over |mean| + std (1 + |randn|), counted as differing beyond TOL['cont_diff'];
- update: the change of the state's float tensors (weights, statistics, optimiser state), pooled
  over the weights and over the optimiser state, differs from the float32 reference's change by
  at most TOL['ratio'] times the bfloat16 reference's difference; each tensor by at most
  TOL['tensor_ratio'] times its own bfloat16 difference or its share of the pooled one (the
  pooled relative difference times its change), whichever is larger; the observation norm's
  statistics within TOL['stat'] (relative) and the step counters exactly; the recurrent carry
  within TOL['rnn'] (relative).

Over all the epochs of a run that are checked, the median of the update ratio and of the
action ratio (differing actions over the bfloat16 reference's) must stay below
TOL['median_ratio'] (see `run_problems`): small systematic changes to the method fail there.

    python -m rlspeed.audit RUN_DIR      # checks every record a run kept
"""
import argparse
import json
import sys
from contextlib import nullcontext
from pathlib import Path

import torch

from . import method as M
from .env import Env, load_env_json

TOL = {'ratio': 5., 'tensor_ratio': 10., 'median_ratio': .5, 'act_slack': 16, 'far_ratio': 2.,
       'far_floor': 5e-3, 'far_slack': 16, 'cont_diff': 3e-3, 'stat': 1e-4, 'rnn': 1e-2}
LOWP = torch.bfloat16
EXACT_STATS = ('norm.running_mean', 'norm.running_var')  # functions of the rollout's observations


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

    def _replay(self, t, before, act, dtype=None, on_step=None):
        """The reference's epoch t from `before` with the recorded actions: (state after, batch)."""
        env, net, opt, cfg = self.env, self.net, self.opt, self.cfg
        M.set_state(env, net, opt, before)
        act_rand, env_rand = M.epoch_rands(self.act_rand, self.env_rand, t)
        with rounded(net, dtype) if dtype is not None else nullcontext():
            batch = M.rollout(env, net, before['env']['rnn'].clone(), act_rand, env_rand, actions=act,
                              on_step=on_step)
        ram = env.ram[:, :env.n_ram_bytes].clone()
        with torch.enable_grad():
            lr, entropy_coef = M.schedule(t, cfg)
            adv = batch['adv'] = M.gae(batch['reward'], batch['done'], batch['value'], cfg['gamma'],
                                       cfg['lambda_'])
            with rounded(net, dtype) if dtype is not None else nullcontext():
                M.loss_backward(env, net, batch, adv, entropy_coef, cfg['value_coef'])
            M.update_statistics(net, batch['obs'], batch['value'] + adv)
            M.opt_step(net, opt, cfg, lr)
        state = M.get_state(env, net, opt, batch['rnn'])
        state = {part: {k: v.clone() for k, v in d.items()} for part, d in state.items()}
        state['env']['ram'] = ram
        return state, batch

    def check(self, t, before, act, after):
        """Checks epoch t. Returns (ok, problems: list of str, stats: dict)."""
        env = self.env
        problems = []
        try:
            _check_layout(self, before, after, act, problems)
        except (KeyError, ValueError, TypeError, RuntimeError) as e:
            problems.append(f'malformed record: {e}')
        if problems:
            return False, problems, {}
        dev = env.device
        before, after, act = _to(before, dev), _to(after, dev), act.to(dev)
        act_rand, _ = M.epoch_rands(self.act_rand, self.env_rand, t)
        outputs, samples, sub, low = [], [], Far(), Far()

        def on_ref(i, output, sampled, taken):
            outputs.append(output)
            samples.append(sampled)
            sub.add(env, output, act_rand[i], sampled, taken)

        def on_low(i, output, sampled, taken):
            low.add(env, outputs[i], act_rand[i], samples[i], sampled)

        ref, _ = self._replay(t, before, act, on_step=on_ref)
        lowp, _ = self._replay(t, before, act, dtype=LOWP, on_step=on_low)
        stats = {'n_actions': act.numel(), 'n_diff': sub.n, 'n_diff_lowp': low.n,
                 'far': sub.max, 'far_lowp': low.max}
        stats['act_ratio'] = sub.n / max(low.n, 1)
        if sub.n > low.n + TOL['act_slack']:
            problems.append(f'{sub.n} actions differ from the method\'s, more than its bfloat16 '
                            f'run\'s {low.n} (+{TOL["act_slack"]})')
        far_tol = max(TOL['far_ratio'] * low.max, TOL['far_floor'])
        stats['n_far'] = sub.beyond(far_tol)
        if stats['n_far'] > TOL['far_slack']:
            problems.append(f"{stats['n_far']} actions differ from the method's by more than {far_tol:.3g} "
                            f"(at most {TOL['far_slack']})")
        if not torch.equal(ref['env']['ram'], after['env']['ram']):
            n = int((ref['env']['ram'] != after['env']['ram']).any(1).sum())
            problems.append(f'env state after replay differs in {n} of {len(ref["env"]["ram"])} envs')
        stats['rnn_err'] = rel_err(after['env']['rnn'], ref['env']['rnn'])
        if stats['rnn_err'] > TOL['rnn']:
            problems.append(f"recurrent state differs by {stats['rnn_err']:.2e}")
        pooled, tensor_ratio = {}, {}
        for part in ('weights', 'opt'):
            num = den = dref = 0.
            errs = []
            for k, r in ref[part].items():
                a, b = after[part][k], before[part][k]
                if not r.is_floating_point():
                    if not torch.equal(a, r):
                        problems.append(f'{part}.{k}: {a.tolist()} != {r.tolist()}')
                    continue
                if k in EXACT_STATS:
                    e = rel_err(a, r)
                    if not e <= TOL['stat']:
                        problems.append(f'{part}.{k} differs from the method\'s by {e:.2e}')
                    continue
                b, d_ref = b.double(), r.double() - b.double()
                e_sub = float((a.double() - b - d_ref).norm())
                e_low = float((lowp[part][k].double() - b - d_ref).norm())
                n_ref = float(d_ref.norm())
                num, den, dref = num + e_sub ** 2, den + e_low ** 2, dref + n_ref ** 2
                errs.append((k, e_sub, e_low, n_ref))
            pooled[part] = (num / max(den, 1e-60)) ** .5 if num else 0.
            rel_low = (den / max(dref, 1e-60)) ** .5
            for k, e_sub, e_low, n_ref in errs:
                tensor_ratio[f'{part}.{k}'] = e_sub / max(e_low, rel_low * n_ref, 1e-30) if e_sub else 0.
        stats['ratio'] = max(pooled.values())
        stats['ratios'] = pooled
        stats['max_tensor_ratio'] = max(tensor_ratio.values(), default=0.)
        for part, x in pooled.items():
            if not x <= TOL['ratio']:
                problems.append(f'{part}: the change differs from the method\'s {x:.3g} times as much as '
                                f'its bfloat16 run\'s (at most {TOL["ratio"]:g})')
        for k, x in sorted(tensor_ratio.items(), key=lambda kv: -kv[1])[:5]:
            if not x <= TOL['tensor_ratio']:
                problems.append(f'{k}: the change differs from the method\'s {x:.3g} times as much as '
                                f'its bfloat16 run\'s (at most {TOL["tensor_ratio"]:g})')
        return not problems, problems, stats


def run_problems(stats_list):
    """Problems over all checked epochs of a run (each epoch's stats from `check`)."""
    problems = []
    for key, name in (('ratio', 'update'), ('act_ratio', 'action')):
        xs = sorted(s[key] for s in stats_list if key in s)
        if xs:
            med = xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2
            if not med <= TOL['median_ratio']:
                problems.append(f'median {name} ratio over {len(xs)} epochs is {med:.3g}, '
                                f'more than {TOL["median_ratio"]:g}')
    return problems


class _Round(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, dtype):
        ctx.dtype = dtype
        return x.to(dtype).to(x.dtype)

    @staticmethod
    def backward(ctx, g):
        return g.to(ctx.dtype).to(g.dtype), None


def _round(x, dtype):
    if isinstance(x, torch.Tensor) and x.is_floating_point():
        return _Round.apply(x, dtype)
    if isinstance(x, tuple):
        return tuple(_round(v, dtype) for v in x)
    return x


class rounded:
    """Within: the net's parameters rounded to dtype, and every leaf module's inputs and outputs
    (forward, and their gradients backward) too. The parameters are restored on exit."""

    def __init__(self, net, dtype):
        self.net, self.dtype = net, dtype

    def __enter__(self):
        d = self.dtype
        self.saved = [(p, p.data) for p in self.net.parameters()]
        for p, data in self.saved:
            p.data = data.to(d).to(data.dtype)
        self.hooks = []
        for m in self.net.modules():
            if m is self.net or any(True for _ in m.children()):
                continue
            self.hooks.append(m.register_forward_pre_hook(lambda m, a: _round(a, d)))
            self.hooks.append(m.register_forward_hook(lambda m, a, o: _round(o, d)))
        return self

    def __exit__(self, *exc):
        for p, data in self.saved:
            p.data = data
        for h in self.hooks:
            h.remove()


class Far:
    """Counts actions that differ from the reference's and the largest distance from its decision:
    discrete, how far the random number lies past the boundary between the two choices'
    cumulative probabilities; continuous, |difference| / (|mean| + std (1 + |randn|))."""

    def __init__(self):
        self.n, self.max, self.fars = 0, 0., []

    def beyond(self, x):
        return sum(int((f > x).sum()) for f in self.fars)

    def _keep(self, far):
        self.n += len(far)
        if len(far):
            self.max = max(self.max, float(far.max()))
            self.fars.append(far)

    @torch.no_grad()
    def add(self, env, output, rand, a_ref, a):
        if env.n_cont_acts:
            n = env.n_cont_acts
            mean, std = output[:, :n], output[:, n:2 * n].clip(-20, 2).exp()
            randn = (2 * rand[:, :n] - 1).erfinv() * 2 ** .5
            scale = mean.abs() + std * (1 + randn.abs()) + 1e-6
            err = ((a[:, :n] - a_ref[:, :n]).abs() / scale).flatten()
            self._keep(err[err > TOL['cont_diff']])
        if env.n_disc_acts:
            logits = output[:, 2 * env.n_cont_acts:-1]
            for h, logits_h in enumerate(logits.split(env.disc_acts, -1)):
                j = env.n_cont_acts + h
                ar, ai = a_ref[:, j].long(), a[:, j].long().clamp(0, logits_h.shape[-1] - 1)
                diff = ai != ar
                if not diff.any():
                    continue
                cdf = logits_h.softmax(-1).cumsum(-1)
                r = rand[:, j]
                far = torch.where(ai > ar, cdf.gather(1, (ai - 1).clamp(min=0)[:, None])[:, 0] - r,
                                  r - cdf.gather(1, ai[:, None])[:, 0])[diff]
                self._keep(far)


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
    checked = []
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
        checked.append(stats)
        brief = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in stats.items() if k != 'ratios'}
        print(f"epoch {t}: {'ok' if ok else 'FAILED'} {json.dumps(brief)}")
        for p in problems:
            print('   ', p)
    for p in run_problems(checked):
        print('run:', p)
        ok_all = False
    sys.exit(0 if ok_all else 1)


if __name__ == '__main__':
    main()
