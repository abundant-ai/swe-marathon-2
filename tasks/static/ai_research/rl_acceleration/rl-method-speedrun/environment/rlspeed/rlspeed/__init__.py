"""rlspeed: the environments and the policy format for this task.

- rlspeed.env.Env: load an environment directory and step it in batches on the CPU or GPU.
- rlspeed.nets: the policy networks (MLP, MinGRU, PatchEmbed) and net.json.
- rlspeed.method: the training method, epoch by epoch, in plain PyTorch (the definition).
- rlspeed.train: the reference trainer, rlspeed.method in a loop (correct and slow).
- rlspeed.record: how a trainer commits its epochs and delivers the records asked for.
- rlspeed.audit: replays records against rlspeed.method.
- rlspeed.run: run a trainer on an environment with the grader's clock.
- rlspeed.evaluate: greedy evaluation of saved policies against the target.
"""
from .env import Env, load_env_json
from .nets import (
           MLP,
           MinGRU,
           PatchEmbed,
           build_from_json,
           describe,
           load_policy,
           write_net_json,
)

__all__ = ['MLP', 'Env', 'MinGRU', 'PatchEmbed', 'build_from_json', 'describe', 'load_env_json', 'load_policy',
           'write_net_json']
