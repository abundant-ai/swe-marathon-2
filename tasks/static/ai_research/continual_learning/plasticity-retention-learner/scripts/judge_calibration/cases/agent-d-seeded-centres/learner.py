"""The learner: one trunk, one classifier row per class, and the rules that move them.

The trunk is trained while the stream is still inside its long first task and is
then held still, so the rows and mean features of classes taught later keep
reading the same features the earlier ones were fitted to. Every observe call
fits only the rows of the classes the batch contains, and updates the running
estimates of those classes, which is what stops a class from being overwritten
once it stops arriving. Classes compete at prediction through scores.py.
"""

from __future__ import annotations

from pathlib import Path

import torch

from plasticity_retention_runtime import StreamSpec

from plasticity_retention_learner.checkpoint import load_state, save_state
from plasticity_retention_learner.config import LearnerConfig
from plasticity_retention_learner.model import LearnerNetwork
from plasticity_retention_learner.scores import SCORERS, ScoreContext
from plasticity_retention_learner.statistics import ClassTracker, LearnerStatistics
from plasticity_retention_learner.update import (
    AdamRows,
    colour_jitter,
    fixed_views,
    present_rows,
    random_crop_flip,
    random_resized_crop,
    remap_labels,
    restricted_cross_entropy,
)

UNSEEN_SCORE = -1e4
"""Score given to a class that has not arrived yet, so it can never be predicted."""


class Learner:
    """A continual learner that keeps a held-still trunk and per-class rows."""

    default_config = LearnerConfig()

    def __init__(self, spec: StreamSpec, seed: int, config: LearnerConfig | None = None) -> None:
        """Create the network and every piece of learner state.

        Args:
            spec: The stream's specification.
            seed: Seed for the network's initial weights and for augmentation.
            config: Settings to run with; the class default when omitted. load()
                passes the settings the file was written with, so a restored
                learner is built at the size the checkpoint holds.
        """
        self.spec = spec
        self.device = spec.device
        self.config = config if config is not None else self._make_config()
        torch.manual_seed(seed)
        self.network = LearnerNetwork(
            spec.input_shape,
            spec.n_outputs,
            self.config.arch,
            self.config.width,
            spec.device,
            self.config.unit_features,
            self.config.trunk_count,
        )
        self.generator = torch.Generator(device=spec.device)
        self.generator.manual_seed(seed)
        self.head_optimizer = AdamRows(
            (spec.n_outputs, self.network.feature_dim),
            self.config.head_lr,
            self.config.head_wd,
            device=spec.device,
        )
        self.trunk_optimizer = torch.optim.Adam(
            self.network.trunks.parameters(),
            lr=self.config.trunk_lr,
            weight_decay=self.config.trunk_wd,
        )
        self.statistics = LearnerStatistics(
            spec.n_outputs,
            self.network.feature_dim,
            self.config.stat_decay,
            self.config.prototype_groups,
            spec.device,
        )
        self.tracker = ClassTracker()
        self.n_classes = spec.n_outputs

    def _make_config(self) -> LearnerConfig:
        """Return the settings this learner runs with."""
        return self.default_config

    # ------------------------------------------------------------------ state

    def _known_rows(self) -> torch.Tensor:
        """Return the classes that have arrived, in index order."""
        return torch.tensor(sorted(self.tracker.seen), device=self.device, dtype=torch.long)

    def _trunk_trainable(self) -> bool:
        """Whether the trunk may still be changed by this batch."""
        limit = self.config.trunk_freeze_after
        if limit and self.tracker.n_observed > limit:
            return False
        return not self.tracker.multi_class_task

    def _task_groups(self, rows: torch.Tensor) -> list[torch.Tensor]:
        """Return the positions of rows that arrived in the same task."""
        order = {value: index for index, value in enumerate(self.tracker.seen)}
        task = torch.tensor(
            [self.tracker.task_of[order[int(v)]] for v in rows.tolist()],
            device=rows.device,
            dtype=torch.long,
        )
        return [
            torch.nonzero(task == value, as_tuple=False).flatten()
            for value in torch.unique(task).tolist()
        ]

    # -------------------------------------------------------------- observing

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from the next mini-batch of the stream.

        Args:
            inputs: Images as float32 in [0, 1], shape (batch, C, H, W).
            labels: Class indices, shape (batch,).
        """
        inputs = inputs.to(self.device)
        labels = labels.to(self.device)
        self.tracker.observe(labels, self.config.gap_multiple, self.config.gap_floor)
        rows = present_rows(labels)
        if self._trunk_trainable():
            for _ in range(self.config.trunk_steps):
                self._trunk_step(self._prepare(inputs), labels, rows)
        else:
            self._head_steps(inputs, labels, rows)
        with torch.no_grad():
            features = self.network.features(inputs)
            arrived = self._known_rows()
            self.statistics.update(
                rows, labels, features, arrived,
                self.network.row_scores(features, arrived),
            )

    def _prepare(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return one augmented copy of a batch, or the batch itself."""
        if not self.config.augment:
            return inputs
        if self.config.strong_augment:
            moved = random_resized_crop(inputs, self.generator, (0.35, 1.0))
            flipped = torch.rand(
                moved.shape[0], 1, 1, 1, generator=self.generator, device=moved.device
            ) < 0.5
            return colour_jitter(torch.where(flipped, moved.flip(-1), moved),
                                 self.generator, 0.3)
        return random_crop_flip(inputs, self.config.aug_pad, self.generator)

    def _competitors(self, rows: torch.Tensor) -> torch.Tensor:
        """Return the classes a batch's rows are fitted against."""
        return self._known_rows() if self.config.loss == "full" else rows

    def _loss(
        self, scores: torch.Tensor, targets: torch.Tensor, rows: torch.Tensor
    ) -> torch.Tensor:
        """Return the batch's loss, including the prototype-rejection penalty.

        Args:
            scores: The batch's scores under the classes being fitted.
            targets: Position of each label within those classes.
            rows: Sorted class indices being fitted.

        Returns:
            The loss.
        """
        loss = restricted_cross_entropy(scores, targets)
        penalty = self.config.prototype_negative
        if penalty:
            present = set(rows.tolist())
            others = torch.tensor(
                [v for v in self.tracker.seen if v not in present],
                device=rows.device, dtype=torch.long,
            )
            if others.numel():
                response = (
                    self.statistics.features.class_means(others)
                    @ self.network.weight[rows].t()
                    + self.network.bias[rows]
                )
                loss = loss + penalty * torch.nn.functional.softplus(response).mean()
        return loss

    def _trunk_step(
        self, inputs: torch.Tensor, labels: torch.Tensor, rows: torch.Tensor
    ) -> None:
        """Take one step on the trunk and the batch's rows together.

        Args:
            inputs: Images, possibly augmented.
            labels: Class index of every example, matching inputs.
            rows: Sorted class indices the batch contains.
        """
        self.network.zero_grad(set_to_none=True)
        competitors = self._competitors(rows)
        scores = self.network.row_scores(self.network.features(inputs), competitors)
        loss = self._loss(scores, remap_labels(labels, competitors), rows)
        loss.backward()
        weight, bias = self.network.weight, self.network.bias
        self.head_optimizer.step(weight, bias, weight.grad, bias.grad, rows)
        self.trunk_optimizer.step()
        self.trunk_optimizer.zero_grad(set_to_none=True)
        weight.grad = None
        bias.grad = None

    def _head_steps(
        self, inputs: torch.Tensor, labels: torch.Tensor, rows: torch.Tensor
    ) -> None:
        """Take several steps on the batch's rows, with the trunk held still.

        The trunk is run once per augmented copy of the batch, not once per
        step, and the steps take turns over the copies.

        Args:
            inputs: Images.
            labels: Class index of every example, matching inputs.
            rows: Sorted class indices the batch contains.
        """
        copies = max(1, self.config.aug_copies)
        with torch.no_grad():
            features = [
                self.network.features(self._prepare(inputs)).detach().requires_grad_(True)
                for _ in range(copies)
            ]
        competitors = self._competitors(rows)
        targets = remap_labels(labels, competitors)
        weight, bias = self.network.weight, self.network.bias
        for step in range(self.config.head_steps):
            chunk = features[step % copies]
            chunk.grad = None
            weight.grad = None
            bias.grad = None
            scores = self.network.row_scores(chunk, competitors)
            loss = self._loss(scores, targets, rows)
            loss.backward()
            self.head_optimizer.step(weight, bias, weight.grad, bias.grad, rows)
        weight.grad = None
        bias.grad = None

    # ------------------------------------------------------------ predicting

    def class_scores(self, features: torch.Tensor, rule: str | None = None) -> torch.Tensor:
        """Return one score per class for each row of features.

        Args:
            features: Feature vectors, shape (batch, feature_dim).
            rule: A key of scores.SCORERS; defaults to the configured rule.

        Returns:
            Scores of shape (batch, n_outputs), with a large negative score for
            every class that has not arrived.
        """
        rule = rule or self.config.class_score
        rows = self._known_rows()
        scores = torch.full(
            (features.shape[0], self.n_classes), UNSEEN_SCORE,
            dtype=features.dtype, device=features.device,
        )
        if rows.numel():
            context = ScoreContext(
                features=features,
                rows=rows,
                weight=self.network.weight,
                bias=self.network.bias,
                statistics=self.statistics,
                settings=self.config,
                groups=self._task_groups,
            )
            scores[:, rows] = SCORERS[rule](context)
        return scores

    def score_by_rule(
        self, inputs: torch.Tensor, rules: tuple[str, ...] | None = None
    ) -> dict[str, torch.Tensor]:
        """Return the named score rules' outputs for a batch of images.

        With more than one view configured, each rule's scores are the mean over
        the fixed views of the image, so the score of an image still depends on
        that image alone.
        """
        inputs = inputs.to(self.device)
        with torch.no_grad():
            views = fixed_views(inputs, max(1, self.config.tta_views))
            totals: dict[str, torch.Tensor] = {}
            for view in views:
                features = self.network.features(view)
                for rule in (rules or tuple(SCORERS)):
                    scores = self.class_scores(features, rule)
                    totals[rule] = scores if rule not in totals else totals[rule] + scores
            return {rule: value / len(views) for rule, value in totals.items()}

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return one row of class scores per input.

        Args:
            inputs: Images as float32 in [0, 1], shape (batch, C, H, W).

        Returns:
            Scores of shape (batch, n_outputs), on the learner's device.
        """
        return self.score_by_rule(inputs, (self.config.class_score,))[
            self.config.class_score
        ]

    # ---------------------------------------------------------- checkpoints

    def save(self, path: Path) -> None:
        """Write all learner state to one file.

        The trunk's optimiser moments are dropped once the trunk is held still,
        because nothing reads them again.

        Args:
            path: Destination file.
        """
        held_still = not self._trunk_trainable()
        save_state(
            path,
            {
                "config": self.config.to_dict(),
                "trunks": self.network.trunks.state_dict(),
                "weight": self.network.weight.detach(),
                "bias": self.network.bias.detach(),
                "head_optimizer": self.head_optimizer.state_dict(),
                "trunk_optimizer": None if held_still else self.trunk_optimizer.state_dict(),
                "statistics": self.statistics.state_dict(),
                "tracker": self.tracker.state_dict(),
                "generator": self.generator.get_state(),
            },
        )

    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner":
        """Restore a learner that continues where save() left it.

        Args:
            path: A file written by save().
            spec: The stream's specification.

        Returns:
            The restored learner.
        """
        state = load_state(path, spec.device)
        learner = cls(spec, seed=0, config=LearnerConfig.from_dict(state["config"]))
        learner.network.trunks.load_state_dict(state["trunks"])
        with torch.no_grad():
            learner.network.weight.copy_(state["weight"])
            learner.network.bias.copy_(state["bias"])
        learner.head_optimizer.load_state_dict(state["head_optimizer"])
        if state["trunk_optimizer"] is not None:
            learner.trunk_optimizer.load_state_dict(state["trunk_optimizer"])
        learner.statistics.load_state_dict(state["statistics"])
        learner.tracker.load_state_dict(state["tracker"])
        learner.generator.set_state(state["generator"].cpu())
        return learner
