"""Continual image classifier with transient conditional flow replay."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec

from . import checkpoint
from .denoiser import Denoiser
from .network import Classifier
from .update import observe_batch
from .weights import make_teacher

__all__ = ["Learner"]


class Learner:
    def __init__(self, spec: StreamSpec, seed: int, *, settings=None) -> None:
        defaults = dict(width=32, lr=0.0007, distillation=6., feature_weight=1.,
                        positive=0.75, negative=0.05, augment=True,
                        gen_width=24, gen_lr=0.001, gen_distill=9., sample_steps=3,
                        sample_period=2, replay_ratio=1., size=16, background=0.2,
                        replay_weight=1.5, calibrate=0.42, leak=0.35,
                        margin=0.07, sharpness=14., replay_growth=0.33, heun=True,
                        generator_ema=0.99, generator_embedding_lr=2.,
                        real_bridge=0.34, bridge_noise=0.72, bridge_strength=0.85,
                        bridge_aux=0., bridge_aux_consistency=0.5, prediction_blur=0.)
        self.settings = {**defaults, **(settings or {})}
        self.device = torch.device(spec.device)
        self.cuda = self.device.type == "cuda"
        with torch.random.fork_rng(devices=[]):
            torch.default_generator.manual_seed(seed)
            self.network = Classifier(spec.input_shape[0], spec.n_outputs, self.settings["width"])
        self.network.to(device=self.device, memory_format=torch.channels_last)
        self.teacher = make_teacher(self.network)
        self.optimizer = torch.optim.AdamW(self.network.parameters(), lr=self.settings["lr"],
                                           betas=(0.9, 0.99), weight_decay=0.02, fused=self.cuda)
        with torch.random.fork_rng(devices=[]):
            torch.default_generator.manual_seed(seed + 579)
            self.denoiser = Denoiser(spec.input_shape[0], spec.n_outputs, self.settings["gen_width"])
        self.denoiser.to(device=self.device, memory_format=torch.channels_last)
        self.old_denoiser = make_teacher(self.denoiser)
        if self.settings["generator_ema"]:
            self.ema_denoiser = make_teacher(self.denoiser)
        factor = self.settings["generator_embedding_lr"]
        if factor == 1:
            group = self.denoiser.parameters()
        else:
            trunk = [parameter for name, parameter in self.denoiser.named_parameters() if name != "label.weight"]
            group = [dict(params=trunk), dict(params=[self.denoiser.label.weight],
                                              lr=factor * self.settings["gen_lr"])]
        self.gen_optimizer = torch.optim.AdamW(group, lr=self.settings["gen_lr"],
                                               betas=(0.9, 0.99), fused=self.cuda)
        self.generator = torch.Generator(device=self.device).manual_seed(seed + 37)
        self.task = -1
        self.step = 0
        self.ids = torch.arange(spec.n_outputs, device=self.device)
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool, device=self.device)

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        if labels.numel():
            observe_batch(self, inputs, labels)

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        inputs = torch.nn.functional.interpolate(inputs, (self.settings["size"],) * 2, mode="area")
        if self.settings["prediction_blur"]:
            smooth = torch.nn.functional.avg_pool2d(inputs, 3, 1, 1, count_include_pad=False)
            inputs = torch.lerp(inputs, smooth, self.settings["prediction_blur"])
        scores, _ = self.network(inputs.contiguous(memory_format=torch.channels_last))
        return scores.masked_fill((~self.seen) & self.seen.any(), -2.)

    def save(self, path: Path) -> None:
        checkpoint.save(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        return checkpoint.load(cls, path, spec)
