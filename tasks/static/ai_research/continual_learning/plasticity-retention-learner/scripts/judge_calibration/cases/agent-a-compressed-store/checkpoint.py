"""Weights-only checkpoint serialization."""

from pathlib import Path

import torch


def write(learner, path):
    torch.save({
        'version': 1,
        'network': learner.network.state_dict(),
        'network_options': learner.network_options,
        'optimizer': learner.optimizer.state_dict(),
        'memory': learner.memory.state_dict(),
        'generator': learner.generator.get_state(),
        'seen': learner.seen,
        'batches': learner.batches,
        'seed': learner.seed,
        'config': learner.config,
    }, path)
    if Path(path).stat().st_size > learner.spec.state_limit_bytes:
        raise ValueError('Checkpoint exceeds the stream state allowance')


def read(cls, path, spec):
    saved = torch.load(path, map_location='cpu', weights_only=True)
    if saved['version'] != 1:
        raise ValueError('Unsupported checkpoint version')
    learner = cls(spec, seed=saved['seed'], config=saved['config'])
    learner.network.load_state_dict(saved['network'])
    learner.optimizer.load_state_dict(saved['optimizer'])
    learner.memory.load_state_dict(saved['memory'])
    learner.generator.set_state(saved['generator'])
    learner.seen.copy_(saved['seen'])
    learner.batches = saved.get('batches', 0)
    return learner
