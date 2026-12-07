"""Versioned one-file checkpoints; stationary filters are recreated from seed."""

from dataclasses import asdict

import torch


def save(learner, path):
    torch.save({
        'version': 2,
        'seed': learner.seed,
        'compact': learner.compact,
        'center': learner.center,
        'wavelet_weight': learner.wavelet_weight,
        'offset_limit': learner.offset_limit,
        'kernel_weight': learner.kernel_weight,
        'learning_rate': learner.learning_rate,
        'augmentation': learner.use_augmentation,
        'rule': asdict(learner.rule),
        'readout': learner.network.readout.detach(),
        'anchor': learner.anchor,
        'seen': learner.seen,
        'visits': learner.visits,
        'generator': learner.generator.get_state(),
    }, path)


def load(learner_class, path, spec):
    saved = torch.load(path, map_location='cpu', weights_only=True)
    if saved['version'] != 2:
        raise ValueError('Unsupported learner checkpoint')
    learner = learner_class(spec, saved['seed'], compact=saved['compact'], center=saved['center'],
                            learning_rate=saved['learning_rate'], rule=saved['rule'],
                            wavelet_weight=saved.get('wavelet_weight', 0.0),
                            offset_limit=saved.get('offset_limit', 0.0),
                            kernel_weight=saved.get('kernel_weight', 0.0))
    with torch.no_grad():
        learner.network.readout.copy_(saved['readout'])
        learner.anchor.copy_(saved['anchor'])
        learner.seen.copy_(saved['seen'])
        if learner.visits is not None:
            learner.visits.copy_(saved['visits'])
    learner.generator.set_state(saved['generator'])
    learner.use_augmentation = saved['augmentation']
    return learner
