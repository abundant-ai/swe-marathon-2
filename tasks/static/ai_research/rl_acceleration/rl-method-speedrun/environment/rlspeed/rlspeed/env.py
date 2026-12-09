"""Load an environment directory (a C header plus env.json) and step it on the CPU or the GPU.

The C side is FlashRL's environment layer (envs/core.h, envs/common.h; MIT, see LICENSE-flashrl):
common.h turns the header's env_reset/env_step/observation functions into the entry points
run_reset, run_step, run_get_obs, run_update_returns and run_get_obs_rows, as host code (OpenMP)
or, under nvcc, as CUDA kernels. This module compiles that pair for one environment and device and
wraps it. Everything here works on batched torch tensors that live on the env's device.

    env = Env('/opt/rlspeed/envs/atari_pong-pixels', n_agents=4096, device='cuda')
    env.reset(rand)                              # rand [n_envs, n_rands] uniform floats
    obs = env.get_obs()                          # [n_agents, *obs_shape]
    env.step(act, rand, reward, done, metrics)   # metrics [n_metrics, n_agents] (NaN when unset)
"""
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from ctypes import CDLL, Structure, c_int32, c_int64, c_void_p
from functools import cache
from pathlib import Path

import torch

PKG = Path(__file__).resolve().parent
ENV_LAYER = Path(os.environ.get('RLSPEED_ENV_LAYER', PKG.parent / 'envs'))  # core.h, common.h
CACHE = Path(os.environ.get('RLSPEED_CACHE', Path.home() / '.cache' / 'rlspeed'))
MAX_DISC_ACTS = 2
CORE_METRICS = ['reward', 'done', 'return', 'policy_loss', 'entropy', 'value_loss']  # common.h's columns


class C_Envs(Structure):  # common.h's Envs
    _fields_ = [('n_agents', c_int32), ('ram_stride', c_int64)] + \
               [(k, c_void_p) for k in ['config', 'ram', 'w_embed', 'background']]


def _ptr(t):
    return t.data_ptr() if t is not None and t.numel() else None


@cache
def nvcc():
    """nvcc on PATH, else the one pip's cuda-toolkit put next to torch (with its lib dir for cudart)."""
    if path := shutil.which('nvcc'):
        return path
    found = sorted((Path(torch.__file__).parent.parent / 'nvidia').glob('cu*/bin/nvcc'))
    if not found:
        raise RuntimeError('nvcc not found: install the CUDA toolkit matching torch')
    return f'{found[-1]} -L{found[-1].resolve().parent.parent / "lib"}'


def build(env_h, macros, device):
    """Compile common.h with the env header into a shared library; cached by content."""
    target = f'sm_{"".join(map(str, torch.cuda.get_device_capability()))}' if device == 'cuda' else 'cpu'
    core, common = ENV_LAYER / 'core.h', ENV_LAYER / 'common.h'
    defs = ' '.join(f'-D{k}={v}' for k, v in sorted(macros.items()))
    text = core.read_text() + common.read_text() + env_h.read_text() + defs + target + Path(__file__).read_text()
    key = hashlib.sha256(text.encode()).hexdigest()[:32]
    lib = CACHE / f'{key}.so'
    if lib.exists():
        return lib
    work = CACHE / f'build-{key}-{os.getpid()}'
    (work / 'env').mkdir(parents=True, exist_ok=True)
    shutil.copy(core, work / 'core.h')  # env headers include "../core.h"
    shutil.copy(common, work / 'common.h')
    shutil.copy(env_h, work / 'env' / env_h.name)
    src = work / ('lib.cu' if device == 'cuda' else 'lib.c')
    src.write_text('#include "common.h"\n')
    out = work / 'lib.so'
    defs += f' -DENV_H_FILE=\\"env/{env_h.name}\\"'
    if device == 'cuda':
        cmd = (f'{nvcc()} -shared -Xcompiler -fPIC -O3 -arch={target} -use_fast_math -w '
               f'{defs} -o {out} {src}')
    else:
        cc = os.environ.get('CC', 'cc')
        cmd = (f'{cc} -shared -O3 -fPIC -march=native -ffast-math -fno-finite-math-only -fopenmp -w '
               f'{defs} -o {out} {src} -lm')
    subprocess.run(cmd, shell=True, check=True, cwd=work)
    os.replace(out, lib)
    shutil.rmtree(work, ignore_errors=True)
    return lib


def load_env_json(env_dir):
    return json.loads((Path(env_dir) / 'env.json').read_text())


class Env:
    """One batched environment: n_agents agents in n_agents // n_agents_per_env env instances."""

    def __init__(self, env_dir, n_agents=4096, device=None):
        self.dir = Path(env_dir).resolve()
        self.info = load_env_json(self.dir)
        spec = self.info['spec']
        self.name = self.info['name']
        self.env_h = self.dir / self.info['header']
        self.device = device or ('cuda' if torch.cuda.is_available() else 'cpu')
        self.metrics = CORE_METRICS + list(self.info['metrics'])  # rows of a rollout's metrics buffer
        self.env_metrics = list(self.info['metrics'])
        self.target = self.info['target']
        self.n_agents = n_agents
        self.n_rows = spec.get('n_rows')
        use_pixels = spec.get('use_pixels', False)
        pixel_shape = spec.get('pixel_shape')
        prev_frame = spec.get('prev_frame', False)
        self.config = torch.tensor(bytearray(bytes.fromhex(spec.get('config_bytes', ''))),
                                   dtype=torch.uint8, device=self.device)
        self.n_frames = 2 if prev_frame else 1
        self.pixel_shape = None
        if use_pixels:
            self.pixel_shape = (self.n_frames * pixel_shape[0], *pixel_shape[1:])
        macros = {'N_METRICS': len(self.env_metrics), 'USE_PIXELS': int(use_pixels),
                  'N_RAW_OBS': math.prod(pixel_shape) if use_pixels else spec.get('n_raw_obs'),
                  'N_AGENTS_PER_ENV': spec.get('n_agents_per_env'), 'N_CONT_ACTS': spec.get('n_cont_acts')}
        if use_pixels:
            macros |= dict(zip(['IMG_C', 'IMG_H', 'IMG_W'], pixel_shape))
        disc_acts = spec.get('disc_acts')
        if disc_acts is not None:
            if isinstance(disc_acts, int):
                disc_acts = [disc_acts]
            disc_acts = [d for d in disc_acts if d]
            disc_acts += [0] * (MAX_DISC_ACTS - len(disc_acts))
            macros |= {f'N_DISC_CHOICES_{i}': d for i, d in enumerate(disc_acts)}
        macros = {k: v for k, v in macros.items() if v is not None}
        macros |= spec.get('macros') or {}
        if prev_frame:
            frame_obs = macros.get('N_RAW_OBS') or self._int('n_raw_obs', CDLL(str(build(self.env_h, macros, 'cpu'))))
            macros |= {'N_FRAMES': self.n_frames, 'FRAME_RAW_OBS': frame_obs}
            if use_pixels:
                macros['FRAME_C'] = pixel_shape[0]
        self.macros = macros
        self.cpu_lib = self._load(macros, 'cpu')
        self.n_agents_per_env = self._int('n_agents_per_env')
        assert n_agents % self.n_agents_per_env == 0, f'n_agents must be a multiple of {self.n_agents_per_env}'
        self.n_envs = n_agents // self.n_agents_per_env
        self.n_rands = self._int('n_rands')
        self.n_cont_acts = self._int('n_cont_acts')
        disc = (c_int32 * MAX_DISC_ACTS).in_dll(self.cpu_lib, 'env_disc_choices')
        self.disc_acts = tuple(d for d in disc if d)
        self.n_disc_acts = len(self.disc_acts)
        self.n_act = self.n_cont_acts + self.n_disc_acts
        self.n_output = sum(self.disc_acts) + 2 * self.n_cont_acts + 1  # + value
        self.n_raw_obs = self._int('n_raw_obs')
        self.n_obs = self._int('n_obs')
        self.obs_shape = self.pixel_shape if use_pixels else (self.n_obs,)
        self.n_ram_obs_bytes = self._int('n_ram_obs_bytes')
        self.n_ram_bytes = self._int('n_ram_bytes')
        self.ram_stride = -(-self.n_ram_bytes // 128) * 128
        rows = self.obs_rows()
        self.background = None if rows is None else rows.flatten()
        self.ram = torch.zeros(self.n_envs, self.ram_stride, dtype=torch.uint8, device=self.device)
        self.running_return = torch.zeros(n_agents, device=self.device)
        self._libs = {}

    # build and load ---------------------------------------------------------------------------

    def _load(self, macros, device):
        lib = CDLL(str(build(self.env_h, macros, device)))
        i, p = c_int32, c_void_p
        lib.run_reset.argtypes = [C_Envs, p]
        lib.run_step.argtypes = [C_Envs, p, p, p, p, p, i]
        lib.run_update_returns.argtypes = [i, p, p, p, p, i]
        lib.run_render.argtypes = [p, p]
        lib.run_get_obs.argtypes = [C_Envs, p]
        return lib

    def _int(self, name, lib=None):
        return c_int32.in_dll(lib or self.cpu_lib, f'env_{name}').value

    def lib(self, embed=None):
        """The library for this device (and patch embedding, whose sizes are compile-time)."""
        key = () if embed is None else tuple(sorted(embed.macros.items()))
        if key not in self._libs:
            self._libs[key] = self._load(self.macros | dict(key), self.device)
        return self._libs[key]

    def obs_rows(self, macros=None):
        """Sparse-pixel envs: the static background then each overlay row's change; else None."""
        lib = self._load(self.macros | (macros or {}), 'cpu') if macros else self.cpu_lib
        if not hasattr(lib, 'run_get_obs_rows'):
            return None
        lib.run_get_obs_rows.argtypes = [c_void_p, c_void_p]
        config = self.config.cpu()
        rows = torch.empty(self._int('n_obs_rows', lib), *self.pixel_shape)
        lib.run_get_obs_rows(config.data_ptr(), rows.data_ptr())
        return rows.to(self.device)

    def _envs(self, embed=None, ram=None):
        ram = self.ram if ram is None else ram
        w_embed, background = (None, self.background) if embed is None else (embed.w_embed, embed.background)
        return C_Envs(ram.shape[0] * self.n_agents_per_env, ram.stride(0),
                      _ptr(self.config), _ptr(ram), _ptr(w_embed), _ptr(background))

    # the env API ------------------------------------------------------------------------------

    def reset(self, rand):
        """rand: [n_envs, n_rands] floats in [0, 1)."""
        self.lib().run_reset(self._envs(), rand.data_ptr())
        self.running_return.zero_()
        return self

    def step(self, act, rand, reward, done, metrics):
        """act [n_agents, n_act] f32 (discrete choices as floats); rand [n_envs, n_rands];
        writes reward [n_agents] f32, done [n_agents] int8 and metrics [n_env_metrics, n_agents]
        f32 (a strided view is fine: rows may be any stride). Done envs reset themselves."""
        self.lib().run_step(self._envs(), act.data_ptr(), rand.data_ptr(), reward.data_ptr(),
                            done.data_ptr(), metrics.data_ptr(), metrics.stride(0))

    def get_obs(self, ram=None, out=None, embed=None):
        """Observations of the current state (or of a saved `ram` [n_envs, >= n_ram_obs_bytes]).
        With a nets.PatchEmbed, returns its fixed patch embedding instead of pixels."""
        ram = self.ram if ram is None else ram
        n = ram.shape[0] * self.n_agents_per_env
        n_obs = self.n_obs if embed is None else embed.n_obs
        obs = torch.empty(n, n_obs, device=self.device) if out is None else out.view(n, n_obs)
        self.lib(embed).run_get_obs(self._envs(embed, ram), obs.data_ptr())
        return obs.view(-1, *self.obs_shape) if embed is None else obs

    def update_returns(self, reward, done, returns):
        """reward, done [n_steps, n_agents]: writes each episode's return at its done step into
        returns [n_steps, n_agents] (NaN elsewhere), carrying partial returns across calls."""
        self.lib().run_update_returns(self.n_agents, reward.data_ptr(), done.data_ptr(),
                                      self.running_return.data_ptr(), returns.data_ptr(), reward.shape[0])

    def render(self, env_idx=0):
        config, ram = self.config.cpu(), self.ram[env_idx].cpu()
        self.cpu_lib.run_render(config.data_ptr(), ram.data_ptr())
        sys.stdout.flush()
