"""How far a trainer's epoch records are from the method, set against two yardsticks:

- the reference itself run at reduced precision (float16 / bfloat16 weights and activations,
  forward and backward, as a low-precision implementation would), and
- small changes of the method (learning rate, entropy coefficient, value coefficient, half batch,
  sampling temperature).

For each record it reports, per state tensor, ||change - reference change|| for the trainer and
for every yardstick, and for actions the distribution of how far each differing action's random
number lies from the reference's decision boundary.
"""
import copy
from contextlib import nullcontext

import torch

from rlspeed import method as M
from rlspeed.audit import _to

QS = (1e-3, 3e-3, 1e-2, 3e-2, 1e-1)


class _Round(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, dtype):
        ctx.dtype = dtype
        return x.to(dtype).to(x.dtype)

    @staticmethod
    def backward(ctx, g):
        return g.to(ctx.dtype).to(g.dtype), None


def _r(x, dtype):
    if isinstance(x, torch.Tensor) and x.is_floating_point():
        return _Round.apply(x, dtype)
    if isinstance(x, tuple):
        return tuple(_r(v, dtype) for v in x)
    return x


class lowp:
    """Within: the net's parameters are rounded to dtype, and every leaf module's inputs and outputs
    (and their gradients) too. The float32 parameters are put back on exit."""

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
            self.hooks.append(m.register_forward_pre_hook(lambda m, a: _r(a, d)))
            self.hooks.append(m.register_forward_hook(lambda m, a, o: _r(o, d)))
        return self

    def __exit__(self, *exc):
        for p, data in self.saved:
            p.data = data
        for h in self.hooks:
            h.remove()


def _update(env, net, opt, batch, epoch, cfg, dtype=None, lr_mul=1., ent_mul=1., vc_mul=1., half=False):
    lr, ent = M.schedule(epoch, cfg)
    adv = batch['adv'] = M.gae(batch['reward'], batch['done'], batch['value'], cfg['gamma'], cfg['lambda_'])
    b = batch
    if half:
        h = env.n_agents // 2
        b = {k: (v[:, :, :h] if k == 'metrics' else v[:h] if k == 'rnn0' else v[:, :h])
             for k, v in batch.items() if k not in ('rnn',)}
    with lowp(net, dtype) if dtype is not None else nullcontext():
        M.loss_backward(env, net, b, b['adv'], ent * ent_mul, cfg['value_coef'] * vc_mul)
    M.update_statistics(net, batch['obs'], batch['value'] + adv)
    M.opt_step(net, opt, cfg, lr * lr_mul)
    for p in net.parameters():
        p.grad = None


def _far(env, output, rand, a_ref, a):
    """For discrete heads: far values of the differing actions (see audit.action_check); for
    continuous actions: |a - a_ref| / scale of every action."""
    far, cont = [], []
    if env.n_cont_acts:
        n = env.n_cont_acts
        mean, std = output[:, :n], output[:, n:2 * n].clip(-20, 2).exp()
        randn = ((2 * rand[:, :n] - 1).erfinv() * 2 ** .5)
        scale = mean.abs() + std * (1 + randn.abs()) + 1e-6
        cont.append(((a[:, :n] - a_ref[:, :n]).abs() / scale).flatten())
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
            f = torch.where(ai > ar, cdf.gather(1, (ai - 1).clamp(min=0)[:, None])[:, 0] - r,
                            r - cdf.gather(1, ai[:, None])[:, 0])
            far.append(f[diff])
    return far, cont


class _Acc:
    def __init__(self):
        self.far, self.cont = [], []

    def add(self, fc):
        self.far += fc[0]
        self.cont += fc[1]

    def summary(self, n_actions):
        out = {'n_actions': n_actions}
        for name, xs in (('disc_far', self.far), ('cont_err', self.cont)):
            x = torch.cat(xs).double() if xs else torch.zeros(0, dtype=torch.float64)
            if name == 'disc_far':
                out['n_diff'] = len(x)
            if len(x):
                out[name] = {'max': float(x.max()), **{f'>{q:g}': int((x > q).sum()) for q in QS}}
                if name == 'cont_err':
                    out[name]['p999'] = float(x.quantile(.999)) if len(x) < 1 << 24 else None
        return out


def diagnose(aud, t, before, act, after):
    env, net, opt, cfg = aud.env, aud.net, aud.opt, aud.cfg
    dev = env.device
    before, after, act = _to(before, dev), _to(after, dev), act.to(dev)
    act_rand, env_rand = M.epoch_rands(aud.act_rand, aud.env_rand, t)
    n_actions = act.numel()
    res = {'t': t}

    # float32 reference, with the recorded actions; keep outputs and samples
    M.set_state(env, net, opt, before)
    outs, samples = [], []
    acc_sub, acc_t9, acc_greedy = _Acc(), _Acc(), _Acc()

    def on32(i, output, sampled, taken):
        outs.append(output.clone())
        samples.append(sampled.clone())
        acc_sub.add(_far(env, output, act_rand[i], sampled, taken))
        o = output.clone()
        nc = env.n_cont_acts
        o[:, 2 * nc:-1] /= .9
        o[:, nc:2 * nc] += torch.log(torch.tensor(.9))
        acc_t9.add(_far(env, output, act_rand[i], sampled, M.sample(env, o, act_rand[i])))
        acc_greedy.add(_far(env, output, act_rand[i], sampled,
                           M.sample(env, output, torch.ones_like(act_rand[i]))))

    batch = M.rollout(env, net, before['env']['rnn'].clone(), act_rand, env_rand, actions=act, on_step=on32)
    res['ram_ok'] = bool(torch.equal(env.ram[:, :env.n_ram_bytes], after['env']['ram']))
    rnn32 = batch['rnn'].clone()
    res['actions'] = {'sub': acc_sub.summary(n_actions), 'temp0.9': acc_t9.summary(n_actions),
                      'greedy': acc_greedy.summary(n_actions)}

    def run_update(batch, **kw):
        M.set_state(env, net, opt, before)
        b = {k: v.clone() for k, v in batch.items()}
        with torch.enable_grad():
            _update(env, net, opt, b, t, cfg, **kw)
        return copy.deepcopy(M.get_state(env, net, opt, b['rnn']))

    variants = {'ref': run_update(batch)}
    # reduced-precision references: their own rollout (recorded actions) and update
    rnn_err = {}
    for name, dtype in (('f16', torch.float16), ('bf16', torch.bfloat16)):
        M.set_state(env, net, opt, before)
        acc = _Acc()

        def onlp(i, output, sampled, taken, acc=acc):
            acc.add(_far(env, outs[i], act_rand[i], samples[i], sampled))

        with lowp(net, dtype):
            b = M.rollout(env, net, before['env']['rnn'].clone(), act_rand, env_rand, actions=act, on_step=onlp)
        res['actions'][name] = acc.summary(n_actions)
        rnn_err[name] = float((b['rnn'] - rnn32).norm() / rnn32.norm().clamp(min=1e-12)) if rnn32.numel() else 0.
        variants[name] = run_update(b, dtype=dtype)
    rnn_err['sub'] = float((after['env']['rnn'] - rnn32).norm() / rnn32.norm().clamp(min=1e-12)) if rnn32.numel() else 0.
    res['rnn_err'] = rnn_err
    for name, kw in (('lr1.1', {'lr_mul': 1.1}), ('lr1.25', {'lr_mul': 1.25}), ('ent2', {'ent_mul': 2.}),
                     ('ent0.5', {'ent_mul': .5}), ('vc2', {'vc_mul': 2.}), ('half', {'half': True})):
        variants[name] = run_update(batch, **kw)
    variants['sub'] = after

    ref = variants['ref']
    names = [n for n in variants if n != 'ref']
    tensors = {}
    for part in ('weights', 'opt'):
        for k, r in ref[part].items():
            if not r.is_floating_point():
                continue
            b0 = before[part][k].double()
            d_ref = r.double() - b0
            row = {'n': r.numel(), 'w': float(b0.norm()), 'dref': float(d_ref.norm())}
            for n in names:
                d = variants[n][part][k].double() - b0
                row[n] = float((d - d_ref).norm())
            tensors[f'{part}.{k}'] = {k2: float(f'{v:.4g}') if isinstance(v, float) else v for k2, v in row.items()}
    res['tensors'] = tensors
    return res
