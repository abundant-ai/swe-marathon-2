"""A shared, continuously trained image classifier with weight-only memory."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec

from . import checkpoint, generation, update
from .network import Network
from .selection import selected_settings
from .weight_ops import (average, consolidate_importance, frozen_copy, importance_loss, initial_anchor_loss,
                         make_optimizer, new_module, projected_backward, proximal_loss, snapshot)

__all__ = ["Learner"]


class Learner:
    def __init__(self, spec: StreamSpec, seed: int, *, settings=None, _initialize=True) -> None:
        self.settings = {
            "width": 32, "feature_rate": 0.001, "head_rate": 0.002,
            "features": 1.0, "scores": 0.15, "probes": 12, "competition": -1.0,
            "inversion": 0, "replay": 0.35,
            "flow_width": 0, "flow_resolution": 8, "flow_steps": 5, "flow_interval": 3,
            "contrastive": 0.0,
            "multiscale": False,
            "proximal": 0.0,
            "latent_flow": False,
            "stable_branch": 0, "stable_rate": 0.0001, "bounded": 0.0,
            "negative_transfer": 0.0,
            "edges": False,
            "residual": False, "strong_augmentation": False,
            "competition_weight": 0.35, "competition_top": 0,
            "flip_prediction": False,
            "texture": False,
            "amp": False,
            "angular_replay": 0.0,
            "recent": 0,
            "average_rate": 0.0,
            "spatial_flow": False,
            "branch_mix": 0.0,
            "init_anchor": 0.0, "init_steady_only": True,
            "flow_evidence": 0.0,
            "structured_probes": False, "background": 0.0,
            "patch_width": 0,
            "retention_focus": 0.0,
            "competition_hinge": 0.0,
            "flow_trajectory": False,
            "importance": 0.0,
            "project_gradient": 0.0,
            "steady_sine": 0.0,
            "variational": False,
            "view_agreement": 0.0,
            "batch_norm": False, "inversion_moments": 0.0,
            "memory_strength": 2.5, "variational_beta": 0.04, "replay_floor": 0.0,
            "evidence_candidates": 8,
            "replay_age": 0.0,
            "skip_noise_probes": False,
            "image_decoder": 0, "image_replay": 0.25,
            "style_replay": 0.0,
            "replay_noise": 0.0,
            **(selected_settings() if settings is None else settings),
        }
        self.spec = spec
        self.rng = torch.Generator(device=spec.device).manual_seed(seed)
        network_args = (spec.input_shape[0], spec.n_outputs, self.settings["width"],
                        self.settings["multiscale"], self.settings["stable_branch"], self.settings["edges"],
                        self.settings["residual"], self.settings["texture"], self.settings["branch_mix"],
                        self.settings["patch_width"], self.settings["steady_sine"], self.settings["batch_norm"])
        self.network = new_module(Network, network_args, spec, seed, _initialize)
        self.network.to(memory_format=torch.channels_last)
        self.teacher = frozen_copy(self.network)
        self.average = frozen_copy(self.network) if self.settings["average_rate"] else None
        self.initial = frozen_copy(self.network) if self.settings["init_anchor"] else None
        self.importance = {
            name: torch.zeros_like(param) for name, param in self.network.named_parameters()
            if self.settings["importance"] and not name.startswith("head.")
        }
        self.optimizer = make_optimizer(self.network, self.settings["head_rate"], self.settings["feature_rate"],
                                        self.settings["stable_rate"])
        self.flow = self.flow_teacher = self.flow_optimizer = None
        if self.settings["flow_width"]:
            flow_type = generation.SpatialFlow if self.settings["spatial_flow"] else generation.Flow
            if self.settings["variational"]:
                flow_type = generation.VariationalMemory
            args = (spec.input_shape[0], spec.n_outputs, self.settings["flow_resolution"], self.settings["flow_width"],
                    self.network.feature_width if self.settings["latent_flow"] else 0)
            self.flow = new_module(flow_type, args, spec, seed + 1, _initialize)
            if self.settings["variational"]:
                self.flow.memory_strength = self.settings["memory_strength"]
                self.flow.beta = self.settings["variational_beta"]
            self.flow_teacher = frozen_copy(self.flow)
            self.flow_optimizer = torch.optim.AdamW(self.flow.parameters(), lr=0.001,
                                                    fused=next(self.flow.parameters()).is_cuda)
        self.decoder = self.decoder_teacher = self.decoder_optimizer = None
        if self.settings["image_decoder"]:
            decoder_args = (self.network.feature_width, spec.input_shape[0], self.settings["image_decoder"])
            self.decoder = new_module(generation.FeatureDecoder, decoder_args, spec, seed + 2, _initialize)
            self.decoder_teacher = frozen_copy(self.decoder)
            self.decoder_optimizer = torch.optim.AdamW(self.decoder.parameters(), lr=0.001,
                                                       fused=next(self.decoder.parameters()).is_cuda)
        self.seen = torch.zeros(spec.n_outputs, dtype=torch.bool, device=spec.device)
        self.old = torch.zeros_like(self.seen)
        self.seen_count = self.old_count = self.steps = 0
        self.last_present = torch.full((spec.n_outputs,), -100, dtype=torch.long, device=spec.device)
        self.boundary = -100

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        if not labels.numel():
            return
        active = torch.zeros_like(self.seen).scatter_(0, labels, True)
        seen = self.seen | active
        count = int(seen.sum())
        if count != self.seen_count:
            if self.steps - self.boundary > self.settings["recent"]:
                snapshot(self.teacher, self.average if self.average is not None else self.network)
                if self.importance:
                    consolidate_importance(self.importance, self.network, self.optimizer)
                if self.flow is not None:
                    snapshot(self.flow_teacher, self.flow)
                if self.decoder is not None:
                    snapshot(self.decoder_teacher, self.decoder)
                self.old.copy_(self.seen)
                self.old_count = self.seen_count
                self.boundary = self.steps
            self.seen.copy_(seen)
            self.seen_count = count
        if self.settings["recent"] or self.settings["replay_age"]:
            self.last_present.masked_fill_(active, self.steps)
        if self.settings["recent"]:
            active = self.last_present >= self.steps - self.settings["recent"]

        images = update.augment(inputs, self.rng, self.settings["strong_augmentation"])
        batch = labels.numel()
        generated = None
        generated_images = generated_labels = None
        trajectory = None
        flow_step = self.flow is not None and self.steps % self.settings["flow_interval"] == 0
        if flow_step and self.old_count:
            count = self.settings["probes"] or batch // 2 or 1
            draw = torch.rand((count, self.old.numel()), device=labels.device, generator=self.rng)
            if self.settings["replay_age"]:
                age = (self.steps - self.last_present).float() / max(1, self.steps)
                weight = 1 + self.settings["replay_age"] * age
                draw = draw.clamp_min(1e-7).log() / weight
            generated_labels = draw.masked_fill(~self.old, -torch.inf).argmax(1)
            sample = self.flow_teacher.sample(generated_labels, inputs.shape[-2:], self.rng,
                                             self.settings["flow_steps"], self.settings["flow_trajectory"])
            if self.settings["flow_trajectory"] or self.settings["variational"]:
                generated_images, trajectory = sample
            else:
                generated_images = sample
            with torch.no_grad():
                score = self.teacher.classify(generated_images) if self.settings["latent_flow"] else self.teacher(generated_images)
                generated = generated_labels, score
            if not self.settings["latent_flow"]:
                images = torch.cat((images, generated_images))
        inverted = None
        background = False
        if (self.flow is None or self.settings["latent_flow"]) and self.old_count and self.settings["probes"] and self.steps % 2 == 0 and not self.settings["skip_noise_probes"]:
            if self.settings["inversion"]:
                probes, targets, target_scores = update.invert(
                    self.teacher, images, self.old, self.settings["probes"], self.settings["inversion"], self.rng,
                    self.settings["inversion_moments"],
                )
                inverted = targets, target_scores
            else:
                probe_type = update.structured_probes if self.settings["structured_probes"] else update.probes_like
                probes = probe_type(images, self.settings["probes"], self.rng)
                background = bool(self.settings["background"])
            images = torch.cat((images, probes))
        amp = self.settings["amp"] and inputs.is_cuda
        with torch.autocast(device_type=inputs.device.type, dtype=torch.bfloat16, enabled=amp):
            if self.settings["contrastive"]:
                other_view = update.augment(inputs, self.rng, self.settings["strong_augmentation"])
                combined = self.network.encode(torch.cat((images, other_view)), live_count=batch).float()
                features, other_features = combined[:-batch], combined[-batch:]
            else:
                features = self.network.encode(images, live_count=batch).float()
        if flow_step:
            flow_inputs = features[:batch].detach() if self.settings["latent_flow"] else images[:batch]
            generative_loss = generation.flow_loss(self.flow, self.flow_teacher, flow_inputs, labels,
                                                    generated_images, generated_labels, self.rng, trajectory)
            self.flow_optimizer.zero_grad(set_to_none=True)
            generative_loss.backward()
            self.flow_optimizer.step()
            self.flow_optimizer.zero_grad(set_to_none=True)
        scores = self.network.classify(features)
        loss = update.classification(scores[:batch], labels, active, self.old, self.settings["competition"],
                                     self.settings["bounded"], self.settings["negative_transfer"],
                                     self.settings["competition_weight"], self.settings["competition_top"],
                                     self.settings["competition_hinge"])
        if self.settings["contrastive"]:
            loss = loss + self.settings["contrastive"] * update.contrastive(features[:batch], other_features)
        preservation = None
        if self.old_count and (self.settings["features"] or self.settings["scores"]):
            preservation = update.retention(
                self.teacher, images, features, scores, self.old,
                self.settings["features"], self.settings["scores"], amp, self.settings["retention_focus"],
            )
        if inverted is not None:
            loss = loss + self.settings["replay"] * update.replay_loss(scores[batch:], *inverted, self.seen, self.old)
        if background:
            loss = loss + self.settings["background"] * update.background_loss(scores[batch:], active)
        if generated is not None:
            replay_inputs = generated_images
            if self.settings["style_replay"]:
                with torch.no_grad():
                    style = self.flow.style(features[:batch].detach(), labels)
                    indices = torch.arange(generated_labels.numel(), device=labels.device) % batch
                    borrowed = self.flow_teacher.decode(style[indices], generated_labels)
                    replay_inputs = torch.lerp(replay_inputs, borrowed, self.settings["style_replay"])
                    generated = generated_labels, self.teacher.classify(replay_inputs)
            if self.settings["replay_noise"]:
                with torch.no_grad():
                    noise = torch.randn(replay_inputs.shape, device=labels.device, generator=self.rng)
                    scale = replay_inputs.square().mean(dim=1, keepdim=True).sqrt()
                    replay_inputs = replay_inputs + self.settings["replay_noise"] * scale * noise
                    generated = generated_labels, self.teacher.classify(replay_inputs)
            replay_scores = self.network.classify(replay_inputs) if self.settings["latent_flow"] else scores[batch:]
            loss = loss + self.settings["replay"] * update.replay_loss(
                replay_scores, *generated, self.seen, self.old, self.settings["replay_floor"],
            )
        if flow_step and self.decoder is not None:
            decoded = self.decoder(features[:batch].detach())
            reconstruction = (decoded - self.decoder.target(images[:batch])).square().mean()
            if generated is not None:
                with torch.no_grad():
                    decoded_old = self.decoder_teacher(generated_images)
                    replay_images = self.decoder.images(decoded_old, inputs.shape[-2:])
                reconstruction = reconstruction + 2 * (self.decoder(generated_images) - decoded_old).square().mean()
                inferred_features = self.network.encode(replay_images)
                inferred_scores = self.network.classify(inferred_features)
                loss = loss + self.settings["image_replay"] * update.replay_loss(
                    inferred_scores, *generated, self.seen, self.old, self.settings["replay_floor"],
                )
            reconstruction.backward()
            self.decoder_optimizer.step()
            self.decoder_optimizer.zero_grad(set_to_none=True)
        if self.old_count and self.settings["angular_replay"]:
            loss = loss + self.settings["angular_replay"] * update.angular_replay(
                self.network, self.teacher, features[:batch], active, self.old, self.rng,
            )
        if self.old_count and self.settings["proximal"]:
            loss = loss + self.settings["proximal"] * proximal_loss(self.network, self.teacher)
        if self.initial is not None:
            loss = loss + self.settings["init_anchor"] * initial_anchor_loss(
                self.network, self.initial, self.settings["init_steady_only"],
            )
        if self.old_count and self.importance:
            loss = loss + self.settings["importance"] * importance_loss(self.network, self.teacher, self.importance)
        self.optimizer.zero_grad(set_to_none=True)
        if preservation is not None and self.settings["project_gradient"]:
            projected_backward(self.network, loss, preservation, self.settings["project_gradient"])
        else:
            (loss if preservation is None else loss + preservation).backward()
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        if self.average is not None:
            average(self.average, self.network, self.settings["average_rate"])
        self.steps += 1

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        if inputs.is_cuda:
            with torch.backends.cudnn.flags(enabled=torch.backends.cudnn.enabled, allow_tf32=False):
                return self._predict(inputs)
        return self._predict(inputs)

    def _predict(self, inputs):
        evidence_scale = self.settings["flow_evidence"]
        if evidence_scale and self.seen_count > 1:
            features = self.network.encode(inputs)
            scores = self.network.classify(features)
            source = features if self.settings["latent_flow"] else inputs
            candidates = min(self.seen_count, self.settings["evidence_candidates"])
            evidence = generation.conditional_evidence(self.flow, source, scores, self.seen, candidates)
            scores = scores + evidence_scale * evidence
        elif self.settings["view_agreement"]:
            views = update.prediction_views(inputs)
            outcomes = torch.stack([self.network(view) for view in views])
            scores = outcomes.mean(dim=0) - self.settings["view_agreement"] * outcomes.std(dim=0, unbiased=False)
        else:
            scores = self.network(inputs)
        if self.settings["flip_prediction"]:
            scores = 0.5 * (scores + self.network(inputs.flip((-1,))))
        if self.seen_count:
            scores = scores.masked_fill(~self.seen, -40.0)
        return scores

    def save(self, path: Path) -> None:
        checkpoint.write(self, path)

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        return checkpoint.read(cls, path, spec)
