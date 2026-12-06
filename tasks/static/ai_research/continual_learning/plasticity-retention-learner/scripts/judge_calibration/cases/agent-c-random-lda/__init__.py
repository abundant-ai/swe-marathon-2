"""An exemplar-free continual image classifier."""

from pathlib import Path

import torch
from plasticity_retention_runtime import StreamSpec

from .anchor import Anchor
from .augmentation import reflected_crop
from .checkpoint import read, write
from .experts import Experts
from .features import FrozenFeatures
from .inference import fixed_chunks
from .statistics import Discriminant
from .updates import SmallBatchHead, fit_due

__all__ = ["Learner"]


class Learner:
    """Learn a class-incremental discriminant over a stationary feature network."""

    configuration = {
        "shrinkage": 0.15,
        "diagonal": True,
        "cap": 4096,
        "augment": True,
        "mirror": True,
        "pool_mirror": True,
        "condition": True,
        "color_edges": True,
        "fixed_inference": True,
        "minimum_group": 4,
        "small_batch": True,
        "fallback_width": 64,
        "final_fit": True,
    }

    def __init__(self, spec: StreamSpec, seed: int) -> None:
        self._initialize(spec, seed, self.configuration)

    def _initialize(self, spec, seed, configuration):
        self.config = dict(configuration)
        self.device = torch.device(spec.device)
        init = torch.Generator().manual_seed(seed)
        self.rng = torch.Generator(device=self.device).manual_seed(seed + 1)
        self.features = FrozenFeatures(spec.input_shape[0], init, self.config.get("wide", False),
                                       self.config.get("nonlinear", 0),
                                       self.config.get("color_edges", False)).to(self.device)
        self.head = Discriminant(spec.n_outputs, self.features.dimension,
                                 self.config["shrinkage"], self.config["cap"],
                                 self.config.get("diagonal", False),
                                 self.config.get("quadratic", 0.0), self.config.get("mixture", 0),
                                 init, self.config.get("minimum_group", 2), self.config.get("qda", 0),
                                 self.config.get("qda_weight", 0.5), between=self.config.get("between", 0.0),
                                 isotropic=self.config.get("isotropic", False)).to(self.device)
        self.fallback = (SmallBatchHead(spec.n_outputs, self.features.dimension, init,
                                        self.config.get("fallback_width", 0)).to(self.device)
                         if self.config.get("small_batch", False) else None)
        self.fallback_used = False
        self.examples = 0
        self.last_fit = 0
        self.class_frontier = -1
        self.experts = (Experts(spec.input_shape[0], self.device, seed, self.config)
                        if self.config.get("expert", 0) else None)
        self.anchor = (Anchor(spec.input_shape[0], self.device, seed + 19219, self.config["anchor"])
                       if self.config.get("anchor", 0) else None)
        self.anchor_status = 0
        self.first_pair = -1
        self.anchor_pairs = self.config.get("anchor_pairs", 1)
        self.anchor_pair = -1
        self.anchor_pair_seen = 0
        self.anchor_head = (Discriminant(spec.n_outputs, self.features.dimension + self.anchor.model.dimension,
                                         self.config["shrinkage"], self.config["cap"],
                                         self.config.get("diagonal", False),
                                         conditional=self.features.dimension if self.anchor_pairs > 1 else 0).to(self.device)
                            if self.anchor is not None else None)
        self.anchor_last_fit = 0

    def _embed(self, inputs, prediction=False):
        mixed_precision = self.device.type == "cuda" and not (prediction and self.config.get("exact_inference", False))
        with torch.autocast(self.device.type, dtype=torch.bfloat16,
                            enabled=mixed_precision):
            return self.features(inputs.contiguous(memory_format=torch.channels_last))

    def _anchor_embed(self, images, base, prediction=False):
        mixed_precision = self.device.type == "cuda" and not (prediction and self.config.get("exact_inference", False))
        with torch.autocast(self.device.type, dtype=torch.bfloat16, enabled=mixed_precision):
            encoded = self.anchor.model.encode(images.contiguous(memory_format=torch.channels_last))
        return torch.cat((base, encoded * 0.8), dim=1)

    def _training_features(self, images):
        embeddings = self._embed(images)
        if self.config.get("pool_mirror", False):
            embeddings = (embeddings + self._embed(images.flip((-1,)))) * 0.5
        return embeddings

    def _observe_anchor(self, inputs, labels, pair, frontier):
        if self.anchor_status == -1:
            return
        if self.first_pair == -1:
            self.first_pair = pair
        if self.anchor_pairs > 1 and self.anchor_status == 0:
            if pair - self.first_pair < self.anchor_pairs:
                if pair != self.anchor_pair:
                    self.anchor_pair = pair
                    self.anchor_pair_seen = 0
                if self.anchor_pair_seen < self.anchor.budget // self.anchor_pairs:
                    self.anchor.train(inputs)
                    self.anchor_pair_seen += len(labels)
                return
            self.anchor_status = 1
        if self.anchor_status == 0:
            if pair != self.first_pair:
                enough = self.anchor.budget <= self.anchor.samples and (self.anchor_head.counts[:2] >= 64).all()
                self.anchor_status = 1 if enough else -1
                if not enough:
                    return
            elif self.anchor.samples < self.anchor.budget:
                self.anchor.train(inputs)
                return
        if not (self.anchor_head.counts[labels] < self.anchor_head.cap).any():
            return
        images = reflected_crop(inputs, self.rng) if self.config["augment"] else inputs
        self.anchor_head.update(self._anchor_embed(images, self._embed(images)), labels)
        interval = 256 if self.anchor_head.counts[frontier] < 512 else 2048
        if self.examples - self.anchor_last_fit >= interval:
            self.anchor_head.fit()
            self.anchor_last_fit = self.examples

    @torch.no_grad()
    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        if not len(labels):
            return
        if not self.examples and len(labels) >= 8 and self.config.get("condition", False):
            self.features.condition(inputs, self.config.get("deep_condition", False))
        frontier = int(labels.max())
        new_class = frontier > self.class_frontier
        previous_pair = self.class_frontier // 2
        self.class_frontier = max(self.class_frontier, frontier)
        head_live = bool((self.head.counts[labels] < self.head.cap).any())
        self.examples += len(labels)
        if head_live:
            images = reflected_crop(inputs, self.rng) if self.config["augment"] else inputs
            embeddings = self._training_features(images)
            group_counts = self.head.update(embeddings, labels)
            if self.fallback is not None:
                missing = self.head.counts == 0
                keep = (group_counts[labels] < self.head.minimum_group) & missing[labels]
                if keep.any():
                    self.fallback.update(embeddings, labels, missing, keep)
                    self.fallback_used = True
            if fit_due(self.head, labels, frontier, self.examples, self.last_fit, new_class,
                       self.config.get("final_fit", False)):
                self.head.fit()
                self.last_fit = self.examples
        if self.experts is not None:
            pair = frontier // 2
            if previous_pair == pair:
                self.experts.train_pair(inputs, labels, pair)
            else:
                ownership = labels // 2
                for arriving in ownership.unique().tolist():
                    part = ownership == arriving
                    self.experts.train_pair(inputs[part], labels[part], arriving)
        if self.anchor is not None:
            self._observe_anchor(inputs, labels, frontier // 2, frontier)

    def _score(self, inputs):
        base = self._embed(inputs, prediction=True)
        head_scores = self.head(base)
        if self.fallback_used:
            head_scores = self.fallback.merge(base, head_scores, self.head.counts > 0)
        if self.anchor is not None and self.anchor_status != -1 and self.anchor_last_fit:
            anchored = self.anchor_head(self._anchor_embed(inputs, base, prediction=True))
            weight = (self.anchor_head.counts / 256).clamp(0, 1) * self.config.get("anchor_mix", 0.75)
            head_scores = head_scores + anchored * weight if self.anchor_pairs > 1 else head_scores.lerp(anchored, weight)
        return head_scores

    def _predict_block(self, inputs):
        scores = self._score(inputs)
        if self.config["mirror"]:
            scores = (scores + self._score(inputs.flip((-1,)))) * 0.5
        if self.experts is not None:
            scores = self.experts.refine(inputs, scores / self.config.get("temperature", 6.0),
                                         self.head.counts > 0)
        return scores

    @torch.no_grad()
    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        if not len(inputs):
            return inputs.new_empty((0, len(self.head.counts)))
        if self.config.get("fixed_inference", False):
            return fixed_chunks(inputs, 64, self._predict_block)
        return self._predict_block(inputs)

    def save(self, path: Path) -> None:
        write(path, {
            "config": self.config,
            "features": self.features.state_dict(),
            "head": self.head.state_dict(),
            "fallback": self.fallback.state_dict() if self.fallback is not None else None,
            "fallback_used": self.fallback_used,
            "rng": self.rng.get_state(),
            "examples": self.examples,
            "last_fit": self.last_fit,
            "class_frontier": self.class_frontier,
            "experts": self.experts.state_dict() if self.experts is not None else None,
            "anchor": self.anchor.state_dict() if self.anchor is not None else None,
            "anchor_head": self.anchor_head.state_dict() if self.anchor_head is not None else None,
            "anchor_status": self.anchor_status,
            "anchor_last_fit": self.anchor_last_fit,
            "first_pair": self.first_pair,
            "anchor_pair": self.anchor_pair,
            "anchor_pair_seen": self.anchor_pair_seen,
        })

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        state = read(path)
        learner = cls.__new__(cls)
        learner._initialize(spec, 0, state["config"])
        learner.features.load_state_dict(state["features"])
        learner.head.load_state_dict(state["head"])
        if learner.fallback is not None:
            learner.fallback.load_state_dict(state["fallback"])
            learner.fallback_used = state["fallback_used"]
        learner.rng.set_state(state["rng"])
        learner.examples = state["examples"]
        learner.last_fit = state["last_fit"]
        learner.class_frontier = state["class_frontier"]
        if learner.experts is not None:
            learner.experts.load_state_dict(state["experts"])
        if learner.anchor is not None:
            learner.anchor.load_state_dict(state["anchor"])
            learner.anchor_head.load_state_dict(state["anchor_head"])
            learner.anchor_status = state["anchor_status"]
            learner.anchor_last_fit = state["anchor_last_fit"]
            learner.first_pair = state["first_pair"]
            learner.anchor_pair = state["anchor_pair"]
            learner.anchor_pair_seen = state["anchor_pair_seen"]
        return learner
