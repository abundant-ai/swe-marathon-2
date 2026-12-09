"""The training method, in plain PyTorch: what each epoch of training must compute.

This module is the definition. A trainer may compute the same thing any way it likes, but every
epoch it reports must be one that `epoch` below would produce from the same starting state, up to
floating-point rounding (see rlspeed.audit for the tolerances).

One run, given an environment directory whose env.json has a `train` block (see `config`):

    env = Env(env_dir, cfg['n_agents'])
    m = Method(env, cfg)                  # net and random streams from cfg['seed'], env reset
    for epoch in range(cfg['n_epochs']):
        m.epoch()                         # one rollout, one update

The state between epochs (`Method.state`) is
    weights  the net's state_dict (parameters, observation-norm and PopArt statistics)
    opt      the optimiser's state (see `opt_init`): moment estimates and the step count
    ram      the environments' state, env.ram[:, :env.n_ram_bytes]
    rnn      the recurrent carry [n_agents, n_layers, n_hidden] (empty for an MLP)
and an epoch is a pure function of it, the epoch number and the run's random streams.

An epoch:
 1. rollout: n_steps steps of all agents. Each step renders the observation from the env state,
    runs the net, samples actions with the step's slice of act_rand and steps the env with the
    step's slice of env_rand. Random streams are fixed per run and rolled by the epoch number.
 2. advantages: GAE(gamma, lambda) over the rollout, the value of a done step's successor is 0.
 3. loss: policy gradient with normalised advantages, minus an entropy bonus, plus a value loss,
    averaged over all agent steps, differentiated once.
 4. statistics: the observation norm and PopArt value statistics are updated from the rollout.
 5. optimiser: one step of Adam, MuonAdam or Anvil2Adam at the scheduled learning rate.

Adapted from FlashRL's torch backend (MIT, see LICENSE-flashrl).
"""
import hashlib
import math

import torch

from .env import CORE_METRICS
from .nets import PatchEmbed, build_from_json

HPARAMS = {'n_epochs': 200, 'n_steps': 128, 'lr': .005, 'gamma': .99, 'lambda_': .95,
           'optim': 'anvil2', 'cooldown': .9, 'sched_end': 1., 'entropy_coef': .01,
           'value_coef': .5, 'b1': .9, 'b2': .999, 'eps': 1e-5}
OPTIMS = ('adam', 'muon', 'anvil2')
TRAIN_KEYS = {*HPARAMS, 'seed', 'n_agents', 'net'}
ANVIL2_MAPS = [(3.923798038567, -6.095026865488, 3.905234618423),
               (3.278126713798, -3.328923386476, 0.989127286973),
               (3.505298394150, -5.137358782410, 1.968325560615),
               (2.815058591845, -3.685181239622, 1.417196497642),
               (2.245503932403, -2.443826979899, 0.963091710461),
               (2.256537145403, -2.166840097229, 0.929501253245)]
MUON_NS = (3.4445, -4.7750, 2.0315)


def config(env_info):
    """The run's training configuration: env.json's `train` block over HPARAMS.
    Keys: the HPARAMS, seed (int), n_agents (int) and net (a net.json document)."""
    train = dict(env_info['train'])
    if unknown := set(train) - TRAIN_KEYS:
        raise ValueError(f'unknown train keys: {sorted(unknown)}')
    cfg = HPARAMS | train
    if cfg['optim'] not in OPTIMS:
        raise ValueError(f"optim must be one of {OPTIMS}, got {cfg['optim']!r}")
    return cfg


# initial state and random streams ----------------------------------------------------------------

def init(env, cfg):
    """The net, act_rand [n_steps, n_agents, n_act] and env_rand [n_steps, n_envs, n_rands], all
    drawn on the CPU from cfg['seed'] (so the same on every device), then moved to env.device."""
    n_steps = cfg['n_steps']
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(cfg['seed'])
        net = build_from_json(_cpu_view(env), cfg['net'])
        act_rand = torch.rand(n_steps, env.n_agents, env.n_act).clip_(1e-7, 1 - 1e-7)
        env_rand = torch.rand(n_steps, env.n_envs, env.n_rands)
    net = net.to(env.device)
    if net.embed is not None:  # the embedding's tensors (not parameters) were built for the CPU view
        net.embed = PatchEmbed(env, **net.embed.kwargs)
    return net, act_rand.to(env.device), env_rand.to(env.device)


class _cpu_view:
    """env with device 'cpu', for building the net on the CPU (its init draws from the CPU RNG)."""

    def __init__(self, env):
        self._env = env

    def __getattr__(self, k):
        if k == 'device':
            return 'cpu'
        if k == 'background':
            return None if self._env.background is None else self._env.background.cpu()
        return getattr(self._env, k)

    def obs_rows(self, macros=None):
        rows = self._env.obs_rows(macros)
        return None if rows is None else rows.cpu()


def epoch_rands(act_rand, env_rand, epoch):
    """The random numbers of `epoch`: the run's streams rolled by (epoch, -epoch) over (steps, agents)."""
    shifts = (epoch, -epoch)
    return act_rand.roll(shifts, dims=(0, 1)), env_rand.roll(shifts, dims=(0, 1))


def schedule(epoch, cfg):
    """(learning rate, entropy coefficient) of `epoch`: both scale linearly from 1 to sched_end
    over the run; the learning rate also decays linearly to 0 over the last `cooldown` of it."""
    p = epoch / cfg['n_epochs']
    f = 1 + (cfg['sched_end'] - 1) * p
    lr_f = f * (min(1, (1 - p) / cfg['cooldown']) if cfg['cooldown'] else 1)
    return cfg['lr'] * lr_f, cfg['entropy_coef'] * f


# optimisers ------------------------------------------------------------------------------------

def opt_groups(net, optim):
    """(matrix parameter names, Adam parameter names). Adam takes every parameter for 'adam';
    for 'muon' and 'anvil2' it takes the vectors and the matrices go to the other rule."""
    named = [(k, p) for k, p in net.named_parameters()]
    if optim == 'adam':
        return [], [k for k, _ in named]
    return [k for k, p in named if p.ndim == 2], [k for k, p in named if p.ndim < 2]


def opt_init(net, optim):
    """Zero optimiser state. Keys: 'step' (int64, epochs taken); per Adam parameter k: 'adam_m.k',
    'adam_v.k'; per Muon matrix: 'muon_m.k'; per Anvil2 matrix [n, m]: 'anvil2_vel.k' [2, n, m] (fast
    and slow velocity) and 'anvil2_lane.k' ([n, 1] if n >= m else [1, m])."""
    params = dict(net.named_parameters())
    mats, vecs = opt_groups(net, optim)
    state = {'step': torch.zeros((), dtype=torch.int64, device=next(net.parameters()).device)}
    for k in vecs:
        state[f'adam_m.{k}'] = torch.zeros_like(params[k], memory_format=torch.contiguous_format)
        state[f'adam_v.{k}'] = torch.zeros_like(params[k], memory_format=torch.contiguous_format)
    for k in mats:
        p = params[k]
        n, m = p.shape
        if optim == 'muon':
            state[f'muon_m.{k}'] = torch.zeros_like(p)
        else:
            state[f'anvil2_vel.{k}'] = p.new_zeros(2, n, m)
            state[f'anvil2_lane.{k}'] = p.new_zeros((n, 1) if n >= m else (1, m))
    return state


@torch.no_grad()
def adam_update(p, g, m, v, t, lr, b1, b2, eps):
    """torch.optim.Adam's update (t counts this step, from 1)."""
    m.lerp_(g, 1 - b1)
    v.mul_(b2).addcmul_(g, g, value=1 - b2)
    denom = (v.sqrt() / math.sqrt(1 - b2 ** t)).add_(eps)
    p.addcdiv_(m, denom, value=-lr / (1 - b1 ** t))


@torch.no_grad()
def muon_update(p, g, buf, lr, momentum):
    """Muon as torch.optim.Muon defines it (nesterov momentum, 5 quintic Newton-Schulz steps), with
    the Newton-Schulz steps in float32 rather than torch's bfloat16, at 5 * lr with
    adjust_lr_fn='match_rms_adamw': the step is lr * sqrt(max(n, m)) times the orthogonalised update."""
    buf.lerp_(g, 1 - momentum)
    x = g.lerp(buf, momentum).float()
    if g.size(0) > g.size(1):
        x = x.T
    x = x / x.norm().clamp(min=1e-7)
    a, b, c = MUON_NS
    for _ in range(5):
        gram = x @ x.T
        x = torch.addmm(x, torch.addmm(gram, gram, gram, beta=b, alpha=c), x, beta=a)
    if g.size(0) > g.size(1):
        x = x.T
    p.add_(x, alpha=-(5 * lr) * .2 * math.sqrt(max(p.shape)))


def anvil2_rails(t, warmup=240, engage=514, beta_min=.85, beta_max=.93, fast_beta=.85, fast_weight=.4385):
    """(momentum, fast velocity's beta, fast velocity's weight) at step t (from 0)."""
    beta = beta_min + min(1, t / warmup) * (beta_max - beta_min)
    return (beta, fast_beta, fast_weight) if t >= engage else (beta, beta, 1.)


@torch.no_grad()
def anvil2_update(w, g, vel, lane, t, lr, beta2=.9, weight_decay=0., slow_beta=.98):
    """FlashRL's Anvil2 matrix update (t: steps before this one, from 0)."""
    momentum, fast_beta, fast_weight = anvil2_rails(t)
    vel[0].lerp_(g, 1 - fast_beta)
    vel[1].lerp_(g, 1 - slow_beta)
    x = g.lerp(fast_weight * vel[0] + (1 - fast_weight) * vel[1], momentum)
    rows, cols = x.shape[-2:]
    if rows > cols:
        x = x.mT
    x = x / (x.norm(dim=(-2, -1), keepdim=True) * 1.05 + 1e-6)
    for a, b, c in ANVIL2_MAPS:
        A = x @ x.mT
        x = a * x + (b * A + c * A @ A) @ x
    if rows > cols:
        x = x.mT
    red_dim = -1 if rows >= cols else -2
    power = x.square().mean(red_dim, keepdim=True)
    lane.lerp_(power, 1 - beta2)
    gain = lane.clamp_min(1e-10).rsqrt()
    pre = (power * x.size(red_dim)).sum((-2, -1), keepdim=True).sqrt()
    post = (power * x.size(red_dim) * gain.square()).sum().sqrt()
    x = x * gain * (pre / post.clamp_min(1e-10))
    w.sub_(w * ((vel[1] * w) >= 0) * (lr * weight_decay) + x * (lr * max(rows, cols) ** .5))


@torch.no_grad()
def opt_step(net, opt, cfg, lr):
    """One optimiser step on net's .grad, in place on net and opt."""
    params = dict(net.named_parameters())
    mats, vecs = opt_groups(net, cfg['optim'])
    t = int(opt['step'])
    for k in mats:
        p, g = params[k], params[k].grad
        if cfg['optim'] == 'muon':
            muon_update(p, g, opt[f'muon_m.{k}'], lr, momentum=cfg['b1'])
        else:
            anvil2_update(p.view(len(p), -1), g.view(len(p), -1), opt[f'anvil2_vel.{k}'],
                          opt[f'anvil2_lane.{k}'], t, lr)
    for k in vecs:
        adam_update(params[k], params[k].grad, opt[f'adam_m.{k}'], opt[f'adam_v.{k}'], t + 1, lr,
                    cfg['b1'], cfg['b2'], cfg['eps'])
    opt['step'] += 1


# rollout, advantages, loss ---------------------------------------------------------------------

def sample(env, output, rand):
    """Actions [n_agents, n_act] from net output and rand [n_agents, n_act] in (0, 1).
    Continuous: mean + std * Phi^-1(rand); discrete: the first choice whose cumulative softmax
    probability is >= rand. (rand == 1 means greedy: the mean or the argmax.)"""
    act = output.new_empty(len(output), env.n_act)
    cont_rand, disc_rand = rand.split([env.n_cont_acts, env.n_disc_acts], -1)
    if env.n_cont_acts:
        mean = output[:, :env.n_cont_acts]
        std = output[:, env.n_cont_acts:2 * env.n_cont_acts].clip(-20, 2).exp()
        randn = ((2 * cont_rand - 1).erfinv() * 2 ** .5).where(cont_rand < 1, 0)
        act[:, :env.n_cont_acts] = mean + std * randn
    if env.n_disc_acts:
        logits = output[:, 2 * env.n_cont_acts:-1]
        for h, logits_h in enumerate(logits.split(env.disc_acts, -1)):
            choice = (logits_h.softmax(-1).T.cumsum(0)[:-1] < disc_rand[:, h]).sum(0)
            act[:, env.n_cont_acts + h] = choice.where(disc_rand[:, h] < 1, logits_h.argmax(-1))
    return act


@torch.no_grad()
def rollout(env, net, rnn, act_rand, env_rand, actions=None, on_step=None):
    """n_steps steps from env's current state (env.ram) and recurrent carry `rnn`.
    Returns the batch: obs, act, reward, done, value [n_steps, n_agents, ...], metrics
    [n_metrics, n_steps, n_agents] (the env's own rows filled), rnn0 (the carry at the start) and
    rnn (at the end). env.ram is left at the state after the last step.

    With `actions` [n_steps, n_agents, n_act] the env is stepped with them instead of the sampled
    ones (a replay); on_step(i, output, sampled, taken) is called at each step if given."""
    n_steps = len(act_rand)
    obs_shape = env.obs_shape if net.embed is None else (net.embed.n_obs,)
    dev = env.device
    batch = {'obs': torch.zeros(n_steps, env.n_agents, *obs_shape, device=dev),
             'act': torch.zeros(n_steps, env.n_agents, env.n_act, device=dev),
             'reward': torch.zeros(n_steps, env.n_agents, device=dev),
             'done': torch.zeros(n_steps, env.n_agents, dtype=torch.int8, device=dev),
             'value': torch.zeros(n_steps, env.n_agents, device=dev),
             'metrics': torch.zeros(len(env.metrics), n_steps, env.n_agents, device=dev),
             'rnn0': rnn.clone()}
    for i in range(n_steps):
        obs = env.get_obs(env.ram, out=batch['obs'][i], embed=net.embed)
        if net.is_rnn:
            output, rnn = net(obs, rnn)
        else:
            output = net(obs)
        act = sample(env, output, act_rand[i])
        taken = act if actions is None else actions[i]
        if on_step is not None:
            on_step(i, output, act, taken)
        batch['act'][i] = taken
        batch['value'][i] = output[:, -1]
        env.step(batch['act'][i], env_rand[i], batch['reward'][i], batch['done'][i],
                 batch['metrics'][len(CORE_METRICS):, i])
        if net.is_rnn:
            rnn = rnn * (1 - batch['done'][i].view(-1, 1, 1))
    batch['rnn'] = rnn
    batch['metrics'][CORE_METRICS.index('reward')] = batch['reward']
    batch['metrics'][CORE_METRICS.index('done')] = batch['done']
    return batch


def gae(reward, done, value, gamma, lambda_):
    """Generalised advantage estimates [n_steps, n_agents]. Each step's successor value is the next
    step's value, 0 after a done step and 0 after the last step."""
    coef = (gamma * lambda_) * (1. - done)
    adv = reward - value
    adv[:-1].addcmul_(coef[:-1], value[1:], value=1 / lambda_)
    for t in range(len(coef) - 2, -1, -1):
        adv[t].addcmul_(coef[t], adv[t + 1])
    return adv


class MinGRUScan(torch.autograd.Function):
    """The MinGRU recurrence over a rollout, h_t = lerp(h_{t-1}, h~_t, z_t), reset after done."""

    @staticmethod
    def forward(ctx, z, h_tilde, h0, keep):
        hs, h = torch.empty_like(z), h0
        for t in range(len(z)):
            h = hs[t] = h.lerp(h_tilde[t], z[t])
            h = h * keep[t]
        ctx.save_for_backward(z, h_tilde, h0, keep, hs)
        return hs

    @staticmethod
    def backward(ctx, dhs):
        z, h_tilde, h0, keep, hs = ctx.saved_tensors
        keep_prev = torch.cat([torch.ones_like(keep[:1]), keep[:-1]])
        d, carry = torch.empty_like(z), torch.zeros_like(h0)
        for t in reversed(range(len(z))):
            d[t] = dhs[t] + carry
            carry = d[t] * (1 - z[t]) * keep_prev[t]
        h_prev = torch.cat([h0[None], hs[:-1]]) * keep_prev
        return d * (h_tilde - h_prev), d * z, carry, None


def forward_steps(net, obs, rnn0, done):
    """The net over a whole rollout: output [n_steps, n_agents, n_output]."""
    if not net.is_rnn:
        return net(obs.flatten(end_dim=1)).view(*done.shape, -1)
    x = net.norm(obs.flatten(2).flatten(0, 1)).view(*obs.shape[:2], -1)
    x = net.encoder(x).relu()
    for i, (linear_z, linear_h) in enumerate(zip(net.rnns[::2], net.rnns[1::2])):
        z, h_tilde = linear_z(x).sigmoid(), linear_h(x).tanh()
        x = MinGRUScan.apply(z, h_tilde, rnn0[:, i], 1 - done[..., None])
    return net.decoder(x)


def loss_backward(env, net, batch, adv, entropy_coef, value_coef):
    """The loss of the batch; sets the parameters' .grad. Fills the loss rows of batch['metrics']."""
    output = forward_steps(net, batch['obs'], batch['rnn0'], batch['done'])
    logp, entropy = 0, 0
    if env.n_cont_acts:
        mean = output[..., :env.n_cont_acts]
        var = (2 * output[..., env.n_cont_acts:2 * env.n_cont_acts].clip(-20, 2)).exp()
        logscale = .5 * (2 * torch.pi * var).log()
        entropy = (.5 + logscale).sum(-1)
        act = batch['act'][..., :env.n_cont_acts]
        logp = -(.5 * (act - mean).pow(2) / var + logscale).sum(-1)
    if env.n_disc_acts:
        logits = output[..., 2 * env.n_cont_acts:-1]
        for h, logits_h in enumerate(logits.split(env.disc_acts, -1)):
            logp_disc = logits_h.log_softmax(-1)
            entropy = entropy - (logp_disc * logp_disc.exp()).sum(-1)
            act_disc = batch['act'][..., env.n_cont_acts + h, None].long()
            logp = logp + logp_disc.gather(-1, act_disc)[..., 0]
    policy_loss = -logp * (adv - adv.mean()) / (adv.std() + 1e-8)
    value_loss = .5 * (batch['value'] + adv - output[..., -1]).pow(2)
    metrics = batch['metrics']
    metrics[CORE_METRICS.index('policy_loss')] = policy_loss.detach()
    metrics[CORE_METRICS.index('entropy')] = entropy.detach()
    metrics[CORE_METRICS.index('value_loss')] = value_loss.detach()
    loss = (policy_loss - entropy_coef * entropy + value_coef * value_loss).mean()
    for p in net.parameters():
        p.grad = None
    loss.backward()


@torch.no_grad()
def update_statistics(net, obs, value_target):
    """The observation norm's running statistics (an equal-weight average over epochs of each
    epoch's feature means and variances) and PopArt's (an exponential average, momentum .1, of the
    value targets' mean and variance; the value row of the decoder is rescaled to keep its outputs)."""
    if net.use_norm:
        norm, x = net.norm, obs.flatten(end_dim=1).flatten(1)
        norm.num_batches_tracked += 1
        norm.running_mean.lerp_(x.mean(0), 1 / norm.num_batches_tracked)
        norm.running_var.lerp_(x.var(0), 1 / norm.num_batches_tracked)
    dec = net.decoder
    sigma, mu = dec.sigma, dec.running_mean.clone()
    dec.running_var.lerp_(value_target.var(), .1)
    dec.running_mean.lerp_(value_target.mean(), .1)
    dec.weight[-1:] *= sigma / dec.sigma
    dec.bias[-1:] = (dec.bias[-1:] * sigma + mu - dec.running_mean) / dec.sigma


def update(env, net, opt, batch, epoch, cfg):
    """Steps 2-5 of an epoch on a rollout's batch, in place on net and opt. Returns batch['adv']."""
    lr, entropy_coef = schedule(epoch, cfg)
    adv = batch['adv'] = gae(batch['reward'], batch['done'], batch['value'], cfg['gamma'], cfg['lambda_'])
    loss_backward(env, net, batch, adv, entropy_coef, cfg['value_coef'])
    update_statistics(net, batch['obs'], batch['value'] + adv)
    opt_step(net, opt, cfg, lr)
    for p in net.parameters():
        p.grad = None
    return adv


# the state between epochs ----------------------------------------------------------------------

class Method:
    """The method run one epoch at a time, as a reference: correct and slow."""

    def __init__(self, env, cfg):
        self.env, self.cfg = env, cfg
        self.net, self.act_rand, self.env_rand = init(env, cfg)
        self.opt = opt_init(self.net, cfg['optim'])
        rnn_shape = (env.n_agents, self.net.n_layers, self.net.n_hidden if self.net.is_rnn else 0)
        self.rnn = torch.zeros(rnn_shape, device=env.device)
        env.reset(self.env_rand[0])
        self.n_epochs_done = 0

    def epoch(self):
        """Runs the next epoch; returns its batch (with metrics)."""
        e = self.n_epochs_done
        act_rand, env_rand = epoch_rands(self.act_rand, self.env_rand, e)
        batch = rollout(self.env, self.net, self.rnn, act_rand, env_rand)
        self.rnn = batch['rnn']
        self.env.update_returns(batch['reward'], batch['done'], batch['metrics'][CORE_METRICS.index('return')])
        update(self.env, self.net, self.opt, batch, e, self.cfg)
        self.n_epochs_done += 1
        return batch

    def state(self):
        return get_state(self.env, self.net, self.opt, self.rnn)

    def load(self, state, n_epochs_done):
        set_state(self.env, self.net, self.opt, state)
        self.rnn = state['rnn'].clone()
        self.n_epochs_done = n_epochs_done


def get_state(env, net, opt, rnn):
    """The state between epochs, as {'weights': {...}, 'opt': {...}, 'env': {'ram', 'rnn'}} of
    tensors (views of the live ones: copy them to keep them)."""
    return {'weights': dict(net.state_dict()), 'opt': dict(opt),
            'env': {'ram': env.ram[:, :env.n_ram_bytes], 'rnn': rnn}}


@torch.no_grad()
def set_state(env, net, opt, state):
    net.load_state_dict(state['weights'], strict=True)
    for k, v in state['opt'].items():
        opt[k].copy_(v)
    env.ram[:, :env.n_ram_bytes] = state['env']['ram']


def digest(tensors):
    """sha256 hex digest of a dict of tensors: each key (sorted), dtype, shape and its bytes in
    C order, little-endian. Device-independent."""
    h = hashlib.sha256()
    for k in sorted(tensors):
        t = tensors[k].detach().contiguous().cpu()
        h.update(f'{k}|{str(t.dtype).removeprefix("torch.")}|{tuple(t.shape)}|'.encode())
        h.update(t.reshape(-1).view(torch.uint8).numpy().tobytes())
    return h.hexdigest()


def state_digests(state):
    """(weights, opt, env) digests of a state."""
    return tuple(digest(state[k]) for k in ('weights', 'opt', 'env'))


__all__ = ['HPARAMS', 'Method', 'config', 'digest', 'epoch_rands', 'gae', 'get_state', 'init',
           'loss_backward', 'opt_init', 'opt_step', 'rollout', 'sample', 'schedule', 'set_state',
           'state_digests', 'update', 'update_statistics']
