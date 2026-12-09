"""The policy format: an MLP or a MinGRU, optionally over a fixed patch embedding of the pixels.

A policy is these modules' state_dict, saved with torch.save, plus OUT_DIR/net.json describing the
architecture (see `describe` and `build_from_json`). Evaluation rebuilds the net from net.json,
loads the state dict and acts greedily on the net's output:

    output = [continuous means (n_cont_acts), continuous log-stds (n_cont_acts),
              discrete logits (sum(env.disc_acts), one block per head), value (1)]

Greedy play takes the mean of each continuous action and the argmax of each discrete head; the
action vector passed to env.step is [continuous actions..., discrete choices as floats...].

The module definitions follow FlashRL's models.py (MIT, see LICENSE-flashrl); only inference and
plain-autograd forward passes are kept. How the normalisation buffers are updated during
training is up to the trainer.

Size limits (LIMITS): n_hidden <= 512, n_layers <= 4; a patch embedding's patch_size <= 16,
embed_dim and embed_diff_dim <= 64; a policy file at most 64 MB. A net.json or policy outside
them does not load.
"""
import json
from pathlib import Path

import torch


class Net(torch.nn.Module):
    def __init__(self, n_obs, n_hidden, n_layers, use_norm, embed):
        super().__init__()
        self.n_obs, self.embed = n_obs, embed
        self.use_norm, self.n_hidden, self.n_layers = use_norm, n_hidden, n_layers
        self.norm = EvalBatchNorm(n_obs) if use_norm else torch.nn.Identity()

    @classmethod
    def from_env(cls, env, *args, embed=None, **kwargs):
        n_obs = env.n_obs if embed is None else embed.n_obs
        return cls(n_obs, env.n_output, *args, embed=embed, **kwargs).to(env.device)


class MLP(Net):
    """obs -> norm -> n_layers x (Linear, ReLU) -> PopArtLinear decoder."""

    def __init__(self, n_obs, n_output, n_hidden=32, n_layers=1, use_norm=True, embed=None):
        super().__init__(n_obs, n_hidden, n_layers, use_norm, embed)
        self.is_rnn = False
        layers = [torch.nn.Linear(n_hidden if i else n_obs, n_hidden) for i in range(n_layers)]
        self.encoder = torch.nn.ModuleList(layers)
        self.decoder = PopArtLinear(n_hidden, n_output)

    def forward(self, x):
        x = self.norm(x.view(len(x), -1))
        for layer in self.encoder:
            x = layer(x).relu()
        return self.decoder(x)


class MinGRU(Net):
    """obs -> norm -> Linear, ReLU -> n_layers MinGRU cells -> PopArtLinear decoder.
    State rnn_h [n_agents, n_layers, n_hidden], zero at an episode's start."""

    def __init__(self, n_obs, n_output, n_hidden=16, n_layers=1, use_norm=True, embed=None):
        super().__init__(n_obs, n_hidden, n_layers, use_norm, embed)
        self.is_rnn = True
        self.encoder = torch.nn.Linear(n_obs, n_hidden)
        self.rnns = torch.nn.ModuleList([torch.nn.Linear(n_hidden, n_hidden) for _ in range(2 * n_layers)])
        self.decoder = PopArtLinear(n_hidden, n_output)

    def forward(self, x, rnn_h):
        x = self.encoder(self.norm(x.view(len(x), -1))).relu()
        rnn_hs = []
        for i, (linear_z, linear_h) in enumerate(zip(self.rnns[::2], self.rnns[1::2])):
            x = rnn_h[:, i].lerp(linear_h(x).tanh(), linear_z(x).sigmoid())
            rnn_hs.append(x)
        return self.decoder(x), torch.stack(rnn_hs, dim=1)


class PopArtLinear(torch.nn.Linear):
    """A Linear whose last output (the value) is rescaled by running return statistics.
    Buffers: running_mean, running_var (shape [1])."""

    def __init__(self, *args, min_var=1., **kwargs):
        super().__init__(*args, **kwargs)
        self.min_var = min_var
        self.register_buffer('running_mean', torch.zeros(1))
        self.register_buffer('running_var', torch.ones(1))

    @property
    def sigma(self):
        return self.running_var.clamp(min=self.min_var).sqrt()

    def forward(self, x):
        out, sigma = super().forward(x), self.sigma
        value = out[..., -1:] / sigma
        value = value + (out[..., -1:] * sigma + self.running_mean - value).detach()
        return torch.cat([out[..., :-1], value], -1)


class EvalBatchNorm(torch.nn.BatchNorm1d):
    """Observation normalisation with fixed running statistics (always in eval mode)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.eval()

    def train(self, mode=True):
        return super().train(False)


class PatchEmbed(torch.nn.Module):
    """A fixed (not learned) DCT embedding of pixel patches, computed inside the env's obs kernel.
    env.get_obs(embed=e) returns e.n_obs features per agent instead of pixels. No parameters."""

    def __init__(self, env, patch_size=8, embed_dim=8, embed_diff_dim=2):
        super().__init__()
        c, h, w = env.pixel_shape
        self.n_frames, self.patch_size = env.n_frames, min(patch_size, h, w)
        self.embed_diff_dim = embed_diff_dim if env.n_frames > 1 else 0
        assert embed_dim > 0 if env.n_frames == 1 else embed_diff_dim > 0, 'increase embed_dim or embed_diff_dim'
        self.kwargs = {'patch_size': patch_size, 'embed_dim': embed_dim, 'embed_diff_dim': embed_diff_dim}
        self.embed_dim = embed_dim + self.embed_diff_dim
        n_patches_h, n_patches_w = h // self.patch_size, w // self.patch_size
        self.n_obs = c // env.n_frames * n_patches_h * n_patches_w * self.embed_dim
        self.macros = {'USE_PATCHES': 1, 'N_PATCHES_H': n_patches_h, 'N_PATCHES_W': n_patches_w,
                       'EMBED_DIM': self.embed_dim, 'PATCH_SIZE': self.patch_size}
        self.w_embed = self.dct_basis(max(embed_dim, self.embed_diff_dim), env.device)
        if self.embed_diff_dim:
            cur, diff = self.w_embed[:, :embed_dim], self.w_embed[:, :self.embed_diff_dim]
            self.w_embed = torch.cat([torch.cat([cur, 0 * cur]), torch.cat([diff, -diff])], 1)
        rows = env.obs_rows(self.macros)
        self.background = None if rows is None else self(rows).flatten()

    def forward(self, pixels):
        p = self.patch_size
        patches = pixels.unfold(2, p, p).unfold(3, p, p)
        patches = patches.reshape(len(pixels), self.n_frames, -1, p**2).transpose(1, 2).flatten(2)
        return (patches @ self.w_embed).view(len(pixels), -1)

    def dct_basis(self, keep, device=None):
        p = self.patch_size
        idx = torch.arange(p, device=device)
        D = torch.cos(torch.pi * idx[:, None] * (2 * idx[None, :] + 1) / (2 * p))
        D[0] /= p ** .5
        D[1:] *= (2 / p) ** .5
        ii, jj = idx.repeat_interleave(p), idx.repeat(p)
        order = (ii + jj).argsort(stable=True)[:keep]
        return (D[ii[order], :, None] * D[jj[order], None]).view(keep, p**2).T.contiguous()


NETS = {'mlp': MLP, 'mingru': MinGRU}
LIMITS = {'n_hidden': 512, 'n_layers': 4, 'patch_size': 16, 'embed_dim': 64, 'embed_diff_dim': 64,
          'policy_bytes': 64 << 20}


def check_limits(doc):
    """Raise ValueError unless the net.json document is within LIMITS."""
    def whole(v, lo, hi, name):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError(f'net.json: {name} must be an integer in [{lo}, {hi}], got {v!r}')
    whole(doc.get('n_hidden'), 1, LIMITS['n_hidden'], 'n_hidden')
    whole(doc.get('n_layers'), 1, LIMITS['n_layers'], 'n_layers')
    if not isinstance(doc.get('use_norm', True), bool):
        raise ValueError('net.json: use_norm must be true or false')  # noqa: TRY004 - one error type for callers
    embed = doc.get('embed')
    if embed is not None:
        if not isinstance(embed, dict) or set(embed) - {'patch_size', 'embed_dim', 'embed_diff_dim'}:
            raise ValueError(f'net.json: bad embed {embed!r}')
        for k, lo in (('patch_size', 1), ('embed_dim', 0), ('embed_diff_dim', 0)):
            if k in embed:
                whole(embed[k], lo, LIMITS[k], f'embed.{k}')


def describe(net):
    """The net.json document for `net`."""
    name = next(k for k, v in NETS.items() if type(net) is v)
    embed = None if net.embed is None else dict(net.embed.kwargs)
    return {'net': name, 'n_hidden': net.n_hidden, 'n_layers': net.n_layers,
            'use_norm': net.use_norm, 'embed': embed}


def write_net_json(out_dir, net):
    path = Path(out_dir) / 'net.json'
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(describe(net)))
    tmp.replace(path)


def build_from_json(env, doc):
    """A fresh net for `env` from a net.json document (dict)."""
    unknown = set(doc) - {'net', 'n_hidden', 'n_layers', 'use_norm', 'embed'}
    if unknown or doc.get('net') not in NETS:
        raise ValueError(f'bad net.json: {doc}')
    check_limits(doc)
    embed = None
    if doc.get('embed') is not None:
        if env.pixel_shape is None:
            raise ValueError('embed needs a pixel env')
        embed = PatchEmbed(env, **doc['embed'])
    return NETS[doc['net']].from_env(env, int(doc['n_hidden']), int(doc['n_layers']),
                                     use_norm=bool(doc.get('use_norm', True)), embed=embed)


def load_policy(env, net_json, policy_pt):
    doc = json.loads(Path(net_json).read_text()) if not isinstance(net_json, dict) else net_json
    net = build_from_json(env, doc)
    if Path(policy_pt).stat().st_size > LIMITS['policy_bytes']:
        raise ValueError(f'{policy_pt}: larger than {LIMITS["policy_bytes"]} bytes')
    state = torch.load(policy_pt, map_location=env.device, weights_only=True)
    net.load_state_dict(state, strict=True)
    return net.eval()
