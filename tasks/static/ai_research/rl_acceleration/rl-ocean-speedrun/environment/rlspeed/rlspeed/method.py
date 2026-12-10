"""The training method, in plain PyTorch: what each epoch of training must compute.

This module is the definition. A trainer may compute the same thing any way it likes, but every
epoch it reports must be the one `Method.epoch` below computes from the same state, up to float32
rounding (rlspeed.audit says how close).

One run, for an environment directory and a seed:

    cfg = config.load(env_dir)                  # env.ini over default.ini; cfg['base']['seed']
    m = Method(env_dir, cfg)                    # weights from the seed, envs seeded and reset
    for k in range(m.spec.n_epochs):
        m.epoch()                               # one rollout, one update

The state between epochs (`Method.state`, all float32):
    weights   the policy's flat weights (rlspeed.nets for the layout)
    momentum  Muon's momentum buffer, same layout
    rnn       the recurrent carry [L, N, H] to start the next epoch with: the carry after the last
              step, zeroed for agents whose last step was terminal
The environments' state is not part of it: it follows from the seed and every action taken so
far (rlspeed.env), which a trainer records.

An epoch k (N agents, T = horizon steps):
 1. rollout. For t = 0 .. T-1, at global step s = k * T + t: zero the carry of agents whose
    previous step was terminal; run the policy one step on the current observations; for each
    action head h of agent a, sample the first choice whose cumulative probability exceeds
    u = philox.uniforms(seed, s, N, heads)[a, h] (masked choices get logit -1e4; if none
    exceeds u, the last unmasked choice); store the observation, the action, the value, the summed
    log-probability, and the reward and terminal of the previous step (zero before the first step
    of the run); step the environments with the actions.
 2. update. n_minibatches = int(replay_ratio * N * T / minibatch_size) minibatches, each of
    rows = minibatch_size // T consecutive agents (all T steps), starting at agent
    (i * rows) mod N for minibatch i. For each, from the current weights: run the policy over the
    rows from the epoch's starting carry (zeroing at stored terminals); advantages from the new
    values (see `advantage`, rewards clamped to [-1, 1]); the clipped PPO loss (see `ppo_loss`);
    its gradient; one Muon step (see `muon_step`) at the epoch's learning rate.
 3. schedules. Learning rate and entropy coefficient follow `schedule`, from epoch k of n_epochs.
"""
import hashlib
import math

import numpy as np
import torch
import torch.nn.functional as F

from . import config as config_mod
from . import nets, philox
from .env import VecEnv

NS_COEFS = ((4.0848, -6.8946, 2.9270), (3.9505, -6.3029, 2.6377), (3.7418, -5.5913, 2.3037),
            (2.8769, -3.1427, 1.2046), (2.8366, -3.0525, 1.2012))
MASKED_LOGIT = -1e4


class Spec:
    """Sizes and hyperparameters of a run, from its configuration and environment."""

    def __init__(self, cfg, obs_size, act_sizes):
        tr, pol = cfg['train'], cfg['policy']
        self.cfg = cfg
        self.seed = int(cfg['base']['seed'])
        self.obs_size, self.act_sizes = int(obs_size), [int(a) for a in act_sizes]
        self.n_agents, self.horizon = int(cfg['vec']['total_agents']), int(tr['horizon'])
        self.hidden, self.layers = int(pol['hidden_size']), int(pol['num_layers'])
        self.shapes = nets.shapes(self.obs_size, self.hidden, self.layers, self.act_sizes)
        batch = self.n_agents * self.horizon
        self.n_epochs = int(tr['total_timesteps']) // batch
        self.minibatch_size = int(tr['minibatch_size'])
        self.n_minibatches = int(float(tr['replay_ratio']) * batch / self.minibatch_size)
        self.rows = self.minibatch_size // self.horizon
        self.hp = {k: float(tr[k]) for k in ('learning_rate', 'min_lr_ratio', 'gamma', 'gae_lambda', 'clip_coef',
                                             'vf_coef', 'vf_clip_coef', 'max_grad_norm', 'ent_coef',
                                             'min_ent_coef_ratio', 'momentum', 'vtrace_rho_clip',
                                             'vtrace_c_clip')}
        self.anneal_lr, self.anneal_ent = bool(tr['anneal_lr']), bool(tr['anneal_ent_coef'])
        self.vtrace = bool(tr['vtrace'])
        if self.minibatch_size % self.horizon or self.rows > self.n_agents or self.n_epochs < 1:
            raise ValueError('minibatch_size must be a multiple of horizon, at most total_agents * horizon, '
                             'and total_timesteps at least one batch')


def cosine(base, low, k, n):
    """base -> low over n epochs, in float32 as the schedule is defined: low + 0.5 * (base - low)
    * (1 + cos(pi * k / n)) with the cosine in float64."""
    f = np.float32
    c = f(math.cos(math.pi * (k / n)))
    return float(f(low) + f(0.5) * (f(base) - f(low)) * (f(1.0) + c))


def schedule(spec, k):
    """(learning rate, entropy coefficient) of epoch k."""
    hp = spec.hp
    lr = hp['learning_rate']
    if spec.anneal_lr:
        lr = cosine(lr, float(np.float32(hp['min_lr_ratio']) * np.float32(lr)), k, spec.n_epochs)
    ent = hp['ent_coef']
    if spec.anneal_ent:
        ent = cosine(ent, float(np.float32(hp['min_ent_coef_ratio']) * np.float32(ent)), k, spec.n_epochs)
    return float(np.float32(lr)), float(np.float32(ent))


# rollout -----------------------------------------------------------------------------------------

def masked_logits(dec, act_sizes, mask):
    """Logits of every head with masked choices at MASKED_LOGIT; dec [..., A + 1], mask [..., A]."""
    lg = dec[..., :sum(act_sizes)]
    return lg if mask is None else lg.masked_fill(mask == 0, MASKED_LOGIT)


def sample(dec, act_sizes, mask, u):
    """dec [N, A + 1], mask [N, A] or None, u [N, heads] -> actions [N, heads] (int64) and the
    summed log-probability [N]."""
    lg = masked_logits(dec, act_sizes, mask)
    acts, lp, o = [], 0, 0
    for h, n in enumerate(act_sizes):
        lsm = F.log_softmax(lg[:, o:o + n], -1)
        a = (lsm.exp().cumsum(-1) <= u[:, h:h + 1]).sum(-1)
        legal = torch.ones_like(lsm, dtype=torch.bool) if mask is None else mask[:, o:o + n] != 0
        last_legal = n - 1 - legal.flip(-1).int().argmax(-1)
        a = torch.where(a >= n, last_legal, torch.where(a == n - 1, last_legal, a)).clamp(max=n - 1)
        acts.append(a)
        lp = lp + lsm.gather(-1, a[:, None]).squeeze(-1)
        o += n
    return torch.stack(acts, -1), lp


def uniforms(spec, step, device):
    return torch.from_numpy(philox.uniforms(spec.seed, step, spec.n_agents, len(spec.act_sizes))).to(device)


def rollout(spec, env, flat, rnn, k, prev, actions=None, on_step=None):
    """Epoch k's rollout from carry rnn [L, N, H] and prev = (rewards, terminals) of the last step.
    With actions [T, N, heads] given, the env steps with those instead of the sampled ones
    (on_step(t, dec, sampled, taken) sees each step). Returns (batch, carry, prev)."""
    dev = flat.device
    w = nets.unflatten(flat, spec.shapes)
    N, T = spec.n_agents, spec.horizon
    rew, term = prev
    keys = ('obs', 'actions', 'values', 'logprobs', 'rewards', 'terminals', 'mask')
    batch = {key: [] for key in keys}
    carry0 = None
    with torch.no_grad():
        for t in range(T):
            obs = torch.from_numpy(env.obs.astype(np.float32)).to(dev)
            mask = torch.from_numpy(env.mask.copy()).to(dev)
            rnn = torch.where(term.to(dev)[None, :, None] != 0, torch.zeros_like(rnn), rnn)
            if t == 0:
                carry0 = rnn.clone()
            dec, rnn = nets.forward(w, obs[:, None], rnn, torch.zeros(N, 1, device=dev))
            dec = dec[:, 0]
            a, lp = sample(dec, spec.act_sizes, mask, uniforms(spec, k * T + t, dev))
            taken = a if actions is None else actions[t].to(dev).long()
            if on_step is not None:
                on_step(t, dec, a, taken)
            if actions is not None:
                lp = masked_logp(dec, spec.act_sizes, mask, taken)
            for key, v in (('obs', obs), ('actions', taken), ('values', dec[:, sum(spec.act_sizes)]),
                           ('logprobs', lp), ('rewards', rew.to(dev)), ('terminals', term.to(dev)),
                           ('mask', mask)):
                batch[key].append(v)
            env.step(taken.cpu().numpy())
            rew = torch.from_numpy(env.rewards.copy())
            term = torch.from_numpy(env.terminals.copy())
    out = {key: torch.stack(v) for key, v in batch.items()}
    out['carry'] = carry0
    rnn = torch.where(term.to(dev)[None, :, None] != 0, torch.zeros_like(rnn), rnn)
    return out, rnn, (rew, term)


def masked_logp(dec, act_sizes, mask, actions):
    lg = masked_logits(dec, act_sizes, mask)
    lp, o = 0, 0
    for h, n in enumerate(act_sizes):
        lp = lp + F.log_softmax(lg[..., o:o + n], -1).gather(-1, actions[..., h:h + 1]).squeeze(-1)
        o += n
    return lp


# update ------------------------------------------------------------------------------------------

def logp_entropy(dec, actions, mask, act_sizes):
    """Summed log-probability of the actions and summed entropy over heads, per [B, T]."""
    lg = masked_logits(dec, act_sizes, mask)
    lp, ent, o = 0, 0, 0
    for h, n in enumerate(act_sizes):
        lsm = F.log_softmax(lg[..., o:o + n], -1)
        lp = lp + lsm.gather(-1, actions[..., h:h + 1].long()).squeeze(-1)
        ent = ent - (lsm.exp() * lsm).sum(-1)
        o += n
    return lp, ent


def advantage(values, rewards, terminals, gamma, lam, ratio=None, rho_clip=1.0, c_clip=1.0):
    """Advantages over rows [B, T] (GAE; with ratio, V-trace's clipped importance weights). The
    reward and terminal stored at t + 1 are those of step t; the last step's advantage is 0."""
    B, T = values.shape
    adv = torch.zeros_like(values)
    last = torch.zeros(B, dtype=values.dtype, device=values.device)
    for t in range(T - 2, -1, -1):
        nonterm = 1 - terminals[:, t + 1]
        r = torch.ones_like(last) if ratio is None else ratio[:, t].clamp(max=rho_clip)
        c = torch.ones_like(last) if ratio is None else ratio[:, t].clamp(max=c_clip)
        delta = r * (rewards[:, t + 1] + gamma * values[:, t + 1] * nonterm - values[:, t])
        last = delta + gamma * lam * c * last * nonterm
        adv[:, t] = last
    return adv, values + adv


def ppo_loss(spec, dec, mb, ent_coef):
    """The clipped PPO loss of one minibatch (rows [B, T]), averaged over its B * T steps:
    policy loss max(-adv * ratio, -adv * clip(ratio, 1 - c, 1 + c)); value loss
    0.5 * max((v - ret)^2, (v_clipped - ret)^2) with v_clipped = v_old + clip(v - v_old, +-vf_clip),
    whose gradient flows through the clipped branch's value only where |v - v_old| > vf_clip;
    minus ent_coef times the entropy. Advantages and returns come from the new values, without
    gradient."""
    hp, A = spec.hp, sum(spec.act_sizes)
    v = dec[..., A]
    lp, ent = logp_entropy(dec, mb['actions'], mb.get('mask'), spec.act_sizes)
    ratio = (lp - mb['logprobs']).exp()
    with torch.no_grad():
        adv, ret = advantage(v, mb['rewards'], mb['terminals'], hp['gamma'], hp['gae_lambda'],
                             ratio if spec.vtrace else None, hp['vtrace_rho_clip'], hp['vtrace_c_clip'])
    old = mb['values']
    delta = v - old
    v_clip = old + delta.clamp(-hp['vf_clip_coef'], hp['vf_clip_coef'])
    u, c = (v - ret) ** 2, (v_clip - ret) ** 2
    v_loss = 0.5 * torch.where(delta.abs() > hp['vf_clip_coef'], torch.maximum(u, c), u)
    pg = torch.maximum(-adv * ratio, -adv * ratio.clamp(1 - hp['clip_coef'], 1 + hp['clip_coef']))
    return (pg + hp['vf_coef'] * v_loss - ent_coef * ent).mean()


def newton_schulz(x):
    """Five Newton-Schulz iterations toward the nearest semi-orthogonal matrix, scaled by
    sqrt(max(1, rows / cols))."""
    R, C = x.shape
    tall = R > C
    x = x / x.norm().clamp(min=1e-7)
    for a, b, c in NS_COEFS:
        g = x.T @ x if tall else x @ x.T
        g2 = c * (g @ g) + b * g
        x = a * x + (x @ g2 if tall else g2 @ x)
    return x * math.sqrt(max(1.0, R / C))


def muon_step(spec, flat, mom, grad, lr):
    """In place: clip the gradient's global norm to max_grad_norm (scale min(max / (norm + 1e-6),
    1)), momentum = momentum * mu + g, update = g + mu * momentum (Nesterov), orthogonalise each
    tensor's update (all are matrices), weights -= lr * update."""
    hp = spec.hp
    scale = min(hp['max_grad_norm'] / (grad.norm().item() + 1e-6), 1.0)
    g = grad * scale
    mom.mul_(hp['momentum']).add_(g)
    upd = g + hp['momentum'] * mom
    o = 0
    for _, sh in spec.shapes:
        n = math.prod(sh)
        upd[o:o + n] = newton_schulz(upd[o:o + n].view(sh)).reshape(-1)
        o += n
    flat.sub_(lr * upd)


def update(spec, flat, mom, batch, k, shuffle=None):
    """Epoch k's update, in place on flat and mom, from the rollout's batch ([T, N, ...] tensors
    and 'carry' [L, N, H]). With shuffle (a torch.Generator), each minibatch's rows are taken in
    a random order: the same update, rounded differently."""
    lr, ent_coef = schedule(spec, k)
    rows = {key: v.transpose(0, 1) for key, v in batch.items() if key != 'carry'}
    rows['rewards'] = rows['rewards'].clamp(-1, 1)
    N = spec.n_agents
    for i in range(spec.n_minibatches):
        off = (i * spec.rows) % N
        sl = slice(off, off + spec.rows)
        w_flat = flat.detach().clone().requires_grad_(True)
        w = nets.unflatten(w_flat, spec.shapes)
        mb = {key: v[sl] for key, v in rows.items()}
        carry = batch['carry'][:, sl]
        if shuffle is not None:
            p = torch.randperm(carry.shape[1], generator=shuffle).to(carry.device)
            mb, carry = {key: v[p] for key, v in mb.items()}, carry[:, p]
        dec, _ = nets.forward(w, mb['obs'], carry, mb['terminals'])
        loss = ppo_loss(spec, dec, mb, ent_coef)
        (grad,) = torch.autograd.grad(loss, w_flat)
        muon_step(spec, flat, mom, grad.detach(), lr)


# a run -------------------------------------------------------------------------------------------

class Method:
    """A run of the method on one environment: state, envs and the epoch counter."""

    def __init__(self, env_dir, cfg=None, device=None, threads=None):
        self.cfg = cfg or config_mod.load(env_dir)
        self.device = device or ('cuda' if torch.cuda.is_available() else 'cpu')
        seed = int(self.cfg['base']['seed'])
        self.env = VecEnv(env_dir, self.cfg, seed, threads=threads)
        self.spec = Spec(self.cfg, self.env.obs_size, self.env.act_sizes)
        if self.env.n_agents != self.spec.n_agents:
            raise ValueError(f'total_agents {self.spec.n_agents} is not a whole number of env instances')
        self.weights = nets.init_weights(self.spec.shapes, seed).to(self.device)
        self.momentum = torch.zeros_like(self.weights)
        self.rnn = torch.zeros(self.spec.layers, self.spec.n_agents, self.spec.hidden, device=self.device)
        self.prev = (torch.zeros(self.spec.n_agents), torch.zeros(self.spec.n_agents))
        self.k = 0
        self.env.reset()

    @property
    def state(self):
        return {'weights': self.weights, 'momentum': self.momentum, 'rnn': self.rnn}

    def epoch(self):
        """One epoch; returns the actions taken [T, N, heads] (int64, CPU)."""
        batch, self.rnn, self.prev = rollout(self.spec, self.env, self.weights, self.rnn, self.k, self.prev)
        update(self.spec, self.weights, self.momentum, batch, self.k)
        self.k += 1
        return batch['actions'].cpu()


# digests -----------------------------------------------------------------------------------------

CHUNK = 4096


def digest_bytes(b):
    """The state digest of a byte string: SHA-256 of the concatenated SHA-256 digests of its
    4096-byte chunks (the last may be shorter; one empty chunk for no bytes), followed by the
    length as 8 little-endian bytes. csrc/digest.cu computes the same on the GPU."""
    b = memoryview(b).cast('B')
    n = len(b)
    hs = b''.join(hashlib.sha256(b[i:i + CHUNK]).digest() for i in range(0, max(n, 1), CHUNK))
    return hashlib.sha256(hs + n.to_bytes(8, 'little')).hexdigest()


def tensor_bytes(t):
    """A tensor's bytes as digested: float32, contiguous, native (little-endian) order."""
    return t.detach().to('cpu', torch.float32).contiguous().numpy().tobytes()


def state_digests(state):
    """(weights, momentum, rnn) digests of a state."""
    return tuple(digest_bytes(tensor_bytes(state[k])) for k in ('weights', 'momentum', 'rnn'))


def actions_bytes(actions, act_sizes):
    """One epoch's actions [T, N, heads] as logged: uint8 per head (uint16 little-endian if a head
    has more than 256 choices), in [T, N, heads] order."""
    dt = np.uint8 if max(act_sizes) <= 256 else np.dtype('<u2')
    return np.ascontiguousarray(actions.cpu().numpy().astype(dt)).tobytes()
