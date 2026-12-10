"""The policy: a linear encoder, MinGRU highway layers and a linear decoder, without biases.

The weights are one flat float32 vector, the tensors below in this order, each row-major:

    enc   [H, OBS_SIZE]     observation -> hidden
    dec   [A + 1, H]        hidden -> the logits of every action head (A = sum of ACT_SIZES),
                            then the value
    gru_i [3H, H]           layer i = 0 .. L-1: hidden, gate and output-mix projections

Observations enter as float32 values of obs_t, unscaled. One layer, for input x [.., H] and
carry h [.., H] of one agent and step:

    c, g, o = x @ gru_i.T split in three          (each [.., H])
    z  = sigmoid(g)
    ht = c + 0.5 where c >= 0, else sigmoid(c)
    h  = h + z * (ht - h)                         (torch.lerp)
    y  = sigmoid(o) * h + (1 - sigmoid(o)) * x    (the layer's output and the next layer's input)

and the carry of an agent is set to zero before the step that follows a terminal step.
"""
import json
import math
from pathlib import Path

import torch


def shapes(obs_size, hidden, layers, act_sizes):
    return [('enc', (hidden, obs_size)), ('dec', (sum(act_sizes) + 1, hidden))] + \
           [(f'gru{i}', (3 * hidden, hidden)) for i in range(layers)]


def numel(shp):
    return sum(math.prod(s) for _, s in shp)


def unflatten(flat, shp):
    """Views of the flat vector by name."""
    out, o = {}, 0
    for name, sh in shp:
        n = math.prod(sh)
        out[name] = flat[o:o + n].view(sh)
        o += n
    if o != flat.numel():
        raise ValueError(f'weights have {flat.numel()} values, the net {o}')
    return out


def init_weights(shp, seed):
    """The method's initial weights: drawn on the CPU from torch.Generator().manual_seed(seed),
    tensor by tensor in order, uniform in [-b, b) with b = gain / sqrt(fan_in); gain sqrt(2) for
    the encoder, 1 elsewhere. Value: (U[0, 1) * 2 - 1) * b in float32."""
    gen = torch.Generator().manual_seed(int(seed))
    parts = []
    for name, (r, c) in shp:
        b = (math.sqrt(2) if name == 'enc' else 1.0) / math.sqrt(c)
        parts.append((torch.rand(r * c, generator=gen) * 2 - 1) * b)
    return torch.cat(parts)


def gru_layer(w, x, h, reset):
    """One MinGRU highway layer over x [B, T, H] from carry h [B, H]; reset [B, T] (nonzero: zero
    the carry before that step). Returns (y [B, T, H], final carry [B, H])."""
    c, g, o = (x @ w.T).chunk(3, dim=-1)
    z = torch.sigmoid(g)
    ht = torch.where(c >= 0, c + 0.5, torch.sigmoid(c))
    s = torch.sigmoid(o)
    ys = []
    for t in range(x.shape[1]):
        h = torch.where(reset[:, t:t + 1] != 0, torch.zeros_like(h), h)
        h = torch.lerp(h, ht[:, t], z[:, t])
        ys.append(s[:, t] * h + (1 - s[:, t]) * x[:, t])
    return torch.stack(ys, 1), h


def forward(w, obs, carry, reset):
    """w: unflatten()'s dict; obs [B, T, OBS_SIZE] float; carry [L, B, H]; reset [B, T].
    Returns (decoder output [B, T, A + 1], carry after the last step [L, B, H])."""
    x = obs @ w['enc'].T
    new = []
    i = 0
    while f'gru{i}' in w:
        x, h = gru_layer(w[f'gru{i}'], x, carry[i], reset)
        new.append(h)
        i += 1
    return x @ w['dec'].T, torch.stack(new)


def describe(obs_size, hidden, layers, act_sizes):
    return {'obs_size': obs_size, 'hidden_size': hidden, 'num_layers': layers, 'act_sizes': list(act_sizes)}


def write_net_json(out_dir, obs_size, hidden, layers, act_sizes):
    p = Path(out_dir) / 'net.json'
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(describe(obs_size, hidden, layers, act_sizes)))
    tmp.replace(p)


def policy_state_dict(flat, shp):
    """A policy file's contents: the named tensors, float32, on the CPU."""
    return {k: v.detach().float().cpu().clone() for k, v in unflatten(flat, shp).items()}


def load_policy(net_json, policy_pt, device='cpu'):
    """(weights dict, net description) of a saved policy; checks every tensor's shape."""
    desc = json.loads(Path(net_json).read_text())
    shp = shapes(desc['obs_size'], desc['hidden_size'], desc['num_layers'], desc['act_sizes'])
    sd = torch.load(policy_pt, map_location=device, weights_only=True)
    if not isinstance(sd, dict) or set(sd) != {n for n, _ in shp}:
        raise ValueError(f'{policy_pt}: want tensors {[n for n, _ in shp]}')
    for n, s in shp:
        if tuple(sd[n].shape) != s or sd[n].dtype != torch.float32:
            raise ValueError(f'{policy_pt}: {n} must be float32 {s}')
    return sd, desc
