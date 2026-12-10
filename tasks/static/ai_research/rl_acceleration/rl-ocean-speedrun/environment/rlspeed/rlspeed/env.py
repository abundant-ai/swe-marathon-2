"""Environments: one C header each, stepped on CPU threads.

An environment directory holds `<name>.h` (and any headers it includes) and `env.ini`. The header
is written against envs/include/pufferenv.h: it defines `Env` (whose first fields include the
agents and an `unsigned int rng`), `Log`, OBS_SIZE, ACT_SIZES (choices per action head), NUM_ATNS,
the observation type `obs_t`, and puf_init, puf_reset, puf_step and puf_log. Instances draw every
random number from their own `rng` (rand_r), which `VecEnv` seeds from the run's seed, so a run is
reproducible from its seed and its actions.

This module compiles csrc/shim.cpp with the header, as C++17 like PufferLib, into a shared library
(cached by content) and wraps it:

    env = VecEnv(env_dir, cfg, seed)      # cfg from rlspeed.config.load
    env.reset()
    env.obs                               # numpy [n_agents, OBS_SIZE] of obs_t, live view
    env.step(actions)                     # actions [n_agents, NUM_ATNS] (choice indices)
    env.rewards, env.terminals            # numpy [n_agents] float32, of the last step
    env.mask                              # numpy [n_agents, sum(ACT_SIZES)] uint8: legal choices
    env.log()                             # episode statistics since the last call

The compiler flags are part of the definition: environments use float arithmetic, and a build
with other flags (fast-math, FMA contraction, another libm) or compiled as C (where <math.h>
functions on floats round through double) can step differently.
"""
import ctypes as C
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np

PKG = Path(__file__).resolve().parent
INCLUDE = Path(os.environ.get('RLSPEED_ENV_INCLUDE', PKG.parent / 'envs' / 'include'))
RAYLIB = Path(os.environ.get('RLSPEED_RAYLIB', '/opt/raylib'))
CACHE = Path(os.environ.get('RLSPEED_CACHE', Path.home() / '.cache' / 'rlspeed'))
CFLAGS = '-x c++ -std=c++17 -O2 -fPIC -shared -fopenmp -ffp-contract=off -w'


def header(env_dir):
    """The environment's main header: <dir name>.h, or the only .h in the directory."""
    env_dir = Path(env_dir)
    h = env_dir / f'{env_dir.name}.h'
    if h.exists():
        return h
    found = sorted(env_dir.glob('*.h'))
    if len(found) != 1:
        raise FileNotFoundError(f'{env_dir}: expected {env_dir.name}.h or a single header')
    return found[0]


def build(env_dir):
    """Compile the shim with the environment's header; returns the library path (cached)."""
    env_dir = Path(env_dir).resolve()
    h = header(env_dir)
    srcs = sorted(p for p in env_dir.rglob('*') if p.is_file() and p.suffix in ('.h', '.c', '.inc'))
    text = b''.join(p.read_bytes() for p in srcs + sorted(INCLUDE.glob('*.h')) + [PKG / 'csrc' / 'shim.cpp'])
    text += CFLAGS.encode() + h.name.encode()
    key = hashlib.sha256(text).hexdigest()[:32]
    lib = CACHE / f'env-{key}.so'
    if lib.exists():
        return lib
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = CACHE / f'env-{key}.{os.getpid()}.so'
    cc = os.environ.get('CXX', 'c++')
    cmd = [cc, *CFLAGS.split(), f'-I{env_dir}', f'-I{INCLUDE}', f'-I{RAYLIB / "include"}',
           f'-DENV_HEADER="{h.name}"', str(PKG / 'csrc' / 'shim.cpp'), '-o', str(tmp),
           f'-L{RAYLIB / "lib"}', '-l:libraylib.a', '-lm', '-lpthread', '-ldl']
    subprocess.run(cmd, check=True)
    os.replace(tmp, lib)
    return lib


class VecEnv:
    """cfg['vec']['total_agents'] agents of one environment, seeded from `seed`."""

    def __init__(self, env_dir, cfg, seed, threads=None, n_agents=None):
        self.dir = Path(env_dir)
        L = self.lib = C.CDLL(str(build(env_dir)))
        L.shim_create.restype = C.c_void_p
        L.shim_create.argtypes = [C.c_int, C.c_char_p, C.c_uint64, C.c_int]
        for f, t in (('shim_obs', C.c_void_p), ('shim_actions', C.POINTER(C.c_float)),
                     ('shim_rewards', C.POINTER(C.c_float)), ('shim_terminals', C.POINTER(C.c_float)),
                     ('shim_mask', C.POINTER(C.c_ubyte))):
            getattr(L, f).restype = t
            getattr(L, f).argtypes = [C.c_void_p]
        for f in ('shim_total_agents', 'shim_reset', 'shim_step', 'shim_num_envs'):
            getattr(L, f).argtypes = [C.c_void_p]
        L.shim_log.argtypes = [C.c_void_p, C.c_char_p, C.POINTER(C.c_float), C.c_int, C.c_int]
        L.shim_log_first.argtypes = [C.c_void_p, C.c_char_p, C.POINTER(C.c_float), C.c_int]
        L.shim_track_first.argtypes = [C.c_void_p]
        L.shim_mix32.restype = C.c_uint32
        L.shim_mix32.argtypes = [C.c_uint64]
        n = n_agents or int(cfg['vec']['total_agents'])
        threads = threads or int(cfg['vec'].get('num_threads', os.cpu_count() or 1))
        kw = ''.join(f'{k}={v}\n' for k, v in cfg['env'].items()).encode()
        self.h = L.shim_create(n, kw, int(seed) & (2 ** 64 - 1), threads)
        self.n_agents = L.shim_total_agents(self.h)
        self.n_envs = L.shim_num_envs(self.h)
        self.obs_size, self.num_atns = L.shim_obs_size(), L.shim_num_atns()
        self.act_sizes = [L.shim_act_size(i) for i in range(self.num_atns)]
        ob = L.shim_obs_bytes()
        ctype = {4: C.c_float, 1: C.c_ubyte, 2: C.c_uint16}[ob]
        self.obs_dtype = {4: np.float32, 1: np.uint8, 2: np.uint16}[ob]
        self.obs = np.ctypeslib.as_array(C.cast(L.shim_obs(self.h), C.POINTER(ctype)),
                                         (self.n_agents, self.obs_size))
        self.actions = np.ctypeslib.as_array(L.shim_actions(self.h), (self.n_agents, self.num_atns))
        self.rewards = np.ctypeslib.as_array(L.shim_rewards(self.h), (self.n_agents,))
        self.terminals = np.ctypeslib.as_array(L.shim_terminals(self.h), (self.n_agents,))
        self.mask = np.ctypeslib.as_array(L.shim_mask(self.h), (self.n_agents, sum(self.act_sizes)))

    def reset(self):
        self.lib.shim_reset(self.h)

    def step(self, actions):
        self.actions[:] = actions
        self.lib.shim_step(self.h)

    def log(self, clear=True):
        """Mean of each episode statistic over the episodes finished since the last clear
        (`n` is their count); {} when none finished."""
        return self._report(lambda keys, vals: self.lib.shim_log(self.h, keys, vals, 64, int(clear)))

    def track_first(self):
        """After a step: keeps the log of each instance whose first episode (since the logs were
        last cleared) has just finished; returns how many instances have finished one."""
        return self.lib.shim_track_first(self.h)

    def log_first(self):
        """As log(), over the kept first episodes of the instances."""
        return self._report(lambda keys, vals: self.lib.shim_log_first(self.h, keys, vals, 64))

    def _report(self, fill):
        keys = C.create_string_buffer(64 * 64)
        vals = (C.c_float * 64)()
        k = fill(keys, vals)
        out = {keys.raw[64 * i:64 * (i + 1)].split(b'\0')[0].decode(): vals[i] for i in range(k)}
        n = out.pop('n', 0)
        return {kk: v / n for kk, v in out.items()} | {'n': n} if n else {}

    def seed_of(self, seed, i):
        """Instance i's initial rng for a run seed (for checking)."""
        return self.lib.shim_mix32((int(seed) * 0x100000001 + i) & (2 ** 64 - 1))


def clean_cache():
    shutil.rmtree(CACHE, ignore_errors=True)
