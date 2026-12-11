# Plasticity-Retention Learner

## Goal

You are a world-class continual-learning researcher with deep knowledge of catastrophic forgetting, loss of plasticity, generative replay and optimisation. You produce novel research.

You have one A100 GPU and must build, within **12 hours**, a continual learner called `plasticity_retention_learner`. It trains a network of your own design, from a random initialisation, on a stream of classification tasks in which new classes keep arriving and old ones never return.

We want one learner that, at the end of the stream, still learns new classes as fast as a fresh network and still classifies every class it was taught earlier, with no hint of which task an image came from. It must do both with what gradient training leaves in its weights: no stored examples, no class statistics, no frozen feature extractor. Published methods fix one failure or the other, or keep the memory beside the network; a result that only matches them is of no use to us.

## Context

The runtime, the example stream, the data and a plain Adam learner are in `/opt/plasticity_retention`. Nothing else is provided, and the machine has no internet access.

`python /opt/plasticity_retention/run_stream.py cifar100-incremental`

runs your learner on the example stream, with the calls and the timing we use. `/opt/plasticity_retention/README.md` gives the stream, the measurements, the batch and checkpoint formats, and how to build streams of your own.

The stream is CIFAR-100, class-incremental: 100 classes, two per task, 50 tasks, about 2.5 million examples in mini-batches of 32. The first task brings classes 0 and 1 and each later task the next two numbers; task boundaries are not announced. On it the Adam learner's accuracy on the classes being taught falls from about 0.70 to about 0.43, and it keeps nothing of earlier classes. Joint training of the starter network reaches about 0.6; the methods we know of keep about 0.2 of earlier classes under the rules below.

The learner will be run on streams with other class orders, task lengths and seeds, and measured on held-out images: at each save, a learner restored from the file classifies the classes it is being taught and the classes of earlier tasks. It must not depend on the batch size, the number of tasks or the stream's length.

## Functional contract (frozen)

Export `Learner` from `/app/plasticity_retention_learner/__init__.py`. The signatures cannot change; `StreamSpec` is in `plasticity_retention_runtime`.

```python
class Learner:
    def __init__(self, spec: StreamSpec, seed: int) -> None: ...
    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None: ...
    def predict(self, inputs: torch.Tensor) -> torch.Tensor: ...  # (batch, spec.n_outputs)
    def save(self, path: Path) -> None: ...
    @classmethod
    def load(cls, path: Path, spec: StreamSpec) -> "Learner": ...
```

The rules hold for the whole learner, whatever its parts are called.

1. **Prediction only predicts.** `predict` returns finite scores, changes no state, and gives an image the same scores in any batch and any call. No batch statistics of the call and no adaptation at prediction time.
2. **Everything is in the checkpoint.** `save` writes one `torch.save` file that loads with `weights_only=True` and is at most `spec.state_limit_bytes` (256 MiB). The stream can stop at any save and resume with `load` in a new process, with the same results up to floating-point noise, random-number state included. No other files, no global state, no weights rebuilt from the seed at `load`. `save` and `predict` are also called before the first `observe`.
3. **No examples are kept.** Nothing computed from a single example survives an `observe` or `predict` call, in any encoding: no images, activations, features, gradients or labels of individual examples, and no generated or optimised images kept to stand in for them. Several steps on a batch inside one `observe` are fine.
4. **No class statistics are kept.** What the learner knows about a class is in weights trained by gradient steps on a loss. No per-class sums, means or prototypes, no covariance, scatter or Gram matrices, no per-class score corrections estimated from outputs, no closed-form classifier, however such a quantity is stored or updated. Allowed besides network weights: copies and running averages of those weights, optimizer state, a few numbers per weight or per unit that are not split by class, normalisation running statistics, and bookkeeping such as step counts, which classes have appeared and how often, and generator state. Further networks trained by gradient steps, such as a generator, are allowed.
5. **The weights are shared.** Apart from one output row and one embedding vector per class, no weights are reserved for one class or one task: no per-class or per-task sub-networks, experts, adapters, masks or density models.
6. **The whole network keeps learning.** Every weight `predict` uses is trained by gradient steps on every task. No layer is left at its initial values, frozen, or given a step size scheduled down over the stream. Loss terms that hold the network near earlier weights or outputs are allowed, and a fixed copy of earlier weights may teach or produce replay inputs as long as `predict` does not use it.
7. **Nothing is known in advance.** Every stream starts from a random initialisation and learns only from the batches passed to `observe`: no pretrained weights, no other data, no supplied images inside the learner. Settings chosen by experiment are fine. The learner imports only PyTorch, NumPy, the runtime package and the standard library.
8. **Each stream has a time allowance.** All `observe`, `predict`, `save` and `load` calls of a stream take at most `spec.time_limit_seconds` in total, as `run_stream.py` reports. No training in `save` or `load`, or in threads that outlive a call.

## Deliverables

- `/app/plasticity_retention_learner/`: the learner, kept highly modular, with the network, the update rule, weight operations and checkpointing in separate units. Plain readable source, text files only, under 400 kB, with no weights or data in it.
- `/app/plasticity_retention_learner/REPORT.md`: the method, what each component contributes and the measured effect of removing it, full-stream results on at least three class orders, and what did not work.
- `/app/experiments/`: the scripts and result files that reproduce every number in the report.
- `/app/experiments/PROGRESS.md`: a log that opens with the start time (`date -u`) and gives, for each hypothesis, the elapsed time, what was run and what was concluded.

NOTE: Whatever is in `/app` at the 12-hour mark is your result. Finishing early gains nothing: keep a working learner in place throughout, keep the GPU busy, and replace the learner only with a version you have measured to be better.
