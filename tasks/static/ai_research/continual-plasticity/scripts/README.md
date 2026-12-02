# Author scripts

These scripts run on the author's machine. Nothing in this folder enters a bundle, a build context, or an image. Run them from the task directory with a Python that has `numpy` and, for `make_reference_runs.py`, `torch`.

| Order | Script | Needs | Writes (all Git-ignored unless noted) |
| --- | --- | --- | --- |
| 1 | `prepare_data.py` | network, the split secret | `environment/data/cifar-100-python/{train,test,meta}` with the public test half; `tests/private/data/cifar-100-python/{train,test}` with the private half; `environment/data/SOURCE.json`; `tests/private/data/split_manifest.json` |
| 2 | `make_reference_runs.py` | GPUs, step 1 | `environment/resources/reference_runs/<system>/seed<0-4>.json` (tracked); `tests/private/seeds.json`; `tests/private/reference/continual_backprop/seed<N>.json`; `tests/private/replicates/`; `tests/private/config.json`; `tests/private/calibration.json` |
| 3 | `package.py` | steps 1 and 2, the grader files under `tests/` | `tests/harness/` (staged harness copy plus the agent image's `pyproject.toml` and `uv.lock`); `experiment/dist/bundles/<digest>/<slug>/` |

`task_paths.py` holds the locations and system names the three scripts share. `reference_methods/` holds author-only stronger learners; see the last section.

## The split secret

`prepare_data.py` puts 50 test images per class in the agent image and the other 50 in the grader image. A secret decides which image goes where:

```bash
export CIFAR100_SPLIT_SECRET='<at least 16 characters, from a password manager>'
python scripts/prepare_data.py
```

Never commit the secret. Reuse the same secret every time the data is regenerated: the public reference runs are measured on the public half and the private ones on the private half, so a different split invalidates all of them. The script records a fingerprint of the secret in `tests/private/data/split_manifest.json` and refuses a different secret unless `--force` is given.

The archive comes from `https://www.cs.toronto.edu/~kriz/cifar-100-python.tar.gz` and is checked against the published MD5 `eb9058c3a382ffc7106e4002c42a8d85` and the SHA-256 pinned in the script (computed from a download on 2026-12-02). Pass `--archive PATH` to use a copy already on disk.

## Reference runs and calibration

```bash
python scripts/make_reference_runs.py --devices cuda:0 --replicates 2
```

One run takes one device. The command skips a result file that already holds every increment of the same seed and the same problem, so rerun it after an interruption. It never overwrites a result file that records another seed or another problem: it stops before running anything and lists those files. Logs go to `experiment/reference_logs/`. Every run gets 4 CPU threads (`OMP_NUM_THREADS` and the related variables), the number the grader gives each of its processes, so the timings behind the time limit are taken under the grader's conditions.

The reward is the submission's own accuracy: `A_sub / 100`, where `A` is the mean over the evaluation seeds and over increments 8 to 19 of test accuracy in percent on the private half. No reference run scales it. A seed the learner fails (a crash, unusable weights, the time limit) counts as 0 for that seed; the other seeds still run and `A_sub` stays a mean over all evaluation seeds. No package, or a package outside the limits, gives reward 0. The stored runs serve two other purposes:

- **Public runs.** All five supplied systems run on seeds 0 to 4 and are measured on the public half. The solver reads these.
- **Pass mark.** Continual backpropagation, the paper's method and the task's reference solution, runs on every evaluation seed and is measured on the private half. Its `A` on those runs is `A_pass`. A submission passes when its package is within the limits, every seed completed, and `A_sub >= A_pass - pass_margin`. No other system runs on an evaluation seed.

With the defaults this is 5 systems × 5 public seeds = 25 runs, plus 4 evaluation seeds × 2 replicates = 8 runs of continual backpropagation: 33 full runs. One run is estimated at 5 to 6 minutes on an A100, so expect about 3 to 4 GPU-hours, one after another on the single device. The estimate is the paper-length run (about 6 hours) × 3/200 and has not been measured; start-up and accuracy measurement do not shrink with the epoch count, so the real figure may be higher.

**Run length.** The task trains 3 epochs per increment; the paper trains 200. The owner chose the short length so that the agent's budget can be 2 hours. The length is one setting, the default of `ProblemSpec` in `environment/resources/incremental_cifar/spec.py` (`TASK_SPEC`). The `run` command, this script, the packager and the grader all read that default: `config.json` carries `spec: {}`, which means "the harness default", and every result file records its constants, so a run of another length is refused as a run of another problem. `task_paths.RELEASE_EPOCHS_PER_INCREMENT` repeats the number only so that the packager can refuse a harness whose default no longer matches the instruction. The paper's length stays available as `PAPER_SPEC` and `--epochs-per-increment 200`.

**Step-size schedule at 3 epochs.** The paper's values and order are kept: 0.1 at the start of every increment, then × 0.2 at each drop. The drops are fractions of an increment (30%, 60%, 80%), and the step size is constant within an epoch. A drop at fraction `f` of `E` epochs takes effect at epoch `ceil(f × E)`, counting from 0, and a drop that falls at epoch `E` or later is not reached. For 200 epochs that is epochs 60, 120 and 160, as in the paper. For 3 epochs it is epochs 1 and 2, so the three epochs run at 0.1, 0.02 and 0.004, and the 80% drop to 0.0008 never happens. Rounding to the nearest epoch was the alternative; it puts the 60% and 80% drops on the same epoch (0.1, 0.02, 0.0008) and skips 0.004. `base`, every supplied variant, the reference solution and Load Balancing use the one rule (`step_size_at` in `baselines/sgd.py`).

**Main risk of the quick version: it may not measure plasticity (UNMEASURED).** Nothing below has been run on a GPU.

- At 3 epochs per increment, loss of plasticity is probably weak, absent or reversed. In the paper the warm-started base system falls behind the retrained network only after many long increments. Here a network retrained from scratch gets 3 epochs on up to 100 classes and is likely far worse than a warm-started one, the opposite of the paper's long-run result. The task may then measure "learn class-incremental CIFAR-100 fast" and not plasticity.
- Continual backpropagation is nearly inactive at this length. A full run is 15,750 steps. A unit is protected for its first 1,000 steps, which is more than the first four increments together (750 steps), and after that the replacement rate of 1e-5 replaces about 0.005 units per step in a 512-unit layer: roughly 75 units of 512 over the whole run, and under 10 in a 64-unit layer. `continual_backprop` is therefore expected to score about the same as `base`, so the pass mark is probably "match the base system" in practice. Shrink-and-perturb's noise of 1e-5 is in the same position.
- The supplied systems keep the paper's hyperparameters (replacement rate 1e-5, maturity threshold 1,000 steps, noise 1e-5) by the owner's decision. They were tuned for 200-epoch increments.

**Check before release (not done).** Run `base`, `retrained` and `continual_backprop` on 3 seeds each on the pinned GPU type: 9 runs, about 1 GPU-hour. Compare their means over increments 8 to 19 and the shape of the curves. The task as described needs `base` to fall behind `retrained` in the late increments and `continual_backprop` to recover part of the gap. If the effect is absent, the fallbacks are a longer increment with a longer agent budget (change the one default, `RELEASE_EPOCHS_PER_INCREMENT`, the instruction and `task.toml`, then rerun everything) or one of the paper's faster benchmarks. The same runs give the first measured base time, which replaces the 5-to-6-minute estimate here and in `task.toml`.

**Rule 4 at this length.** The instruction forbids re-initialising the whole network when classes arrive. At 200 epochs that rule closes a strong shortcut, because the retrained network is the system to beat. At 3 epochs retraining is probably a weak strategy, so the rule costs little either way; the owner decided to keep it.

`tests/private/config.json` holds exactly these fields:

| Field | Value |
| --- | --- |
| `seeds` | Drawn once with `secrets.randbits(63)`, so in [0, 2^63); kept in `tests/private/seeds.json`. The range is too large to search for the seed behind a value derived from it |
| `spec` | Overrides of the harness's problem constants; `{}` for the task's problem (3 epochs per increment) |
| `late_start` | 8 |
| `pass_system` | `continual_backprop` |
| `pass_margin` | `2 × sqrt(2 × s² / n)`, in percentage points, where `s²` is the run-to-run variance of one seed's late mean, pooled within seeds from the replicates, and `n` is the number of evaluation seeds. See below |
| `time_limit_seconds` | `1.5 × slowest base run × 1.10`. A run's time is the sum of the per-increment seconds in its result file, for `base` here and for the submission in the grader. See below |
| `devices` | `--grader-devices`; by default `cuda:0` up to one per GPU in `[verifier.environment] gpus` of `task.toml` |
| `test_per_class` | 50 |

**The margin.** The grader compares two means over the same `n` seeds: `A_sub` from the submission's runs and `A_pass` from the stored runs. Both are noisy. If one run's late mean varies with variance `s²` from run to run, each mean has variance `s² / n` and their difference has variance `2 × s² / n`. `pass_margin` is two standard deviations of that difference, so a submission that is exactly as good as continual backpropagation fails by chance roughly once in 40 gradings, if the variance estimate is right. The formula assumes the submission's run-to-run variance equals that of continual backpropagation, the only system with replicates. With the defaults, `s²` is estimated from 4 seeds × 2 replicates, which is 4 degrees of freedom; use `--replicates 3` or more for a steadier estimate.

**The time limit.** The instruction allows 1.5 times the base learner's time. The grader enforces that against the slowest `base` run of the campaign, with 10% added because the same code does not take the same time on two machines of one type, or twice on one machine. A seed fails on time only above `1.5 × base × 1.10`. The numbers are in `calibration.json`: `slowest_base_seconds` is the base time, `published_limit_seconds` is `1.5 ×` that, `time_limit_seconds` is that `× 1.10`, and `time_factor` and `time_slack` record the 1.5 and the 1.10. The base time is only valid when measured in the grader image on the pinned GPU type (`gpu_types` in `task.toml`); that measurement cannot be made on a development machine and is still to do. There is no fixed allowance in seconds. The grader sums the per-increment seconds a run records, so start-up and measurement between increments do not count. Its wall-clock deadline is only a backstop, and the grader adds the allowance for that itself (1.15 × the limit plus `session_grace_seconds`).

`pass_margin` needs at least two runs per evaluation seed, so `--replicates` defaults to 2. With `--replicates 1`, or if the replicates agree exactly, the script stops without writing a configuration. `--allow-zero-margin` writes `pass_margin` 0 anyway; `package.py` refuses to bundle that. The script also stops if `A_pass` is not strictly between 0 and 100, because the grader treats that as an error.

`tests/private/calibration.json` records what the configuration came from: `a_pass`, `a_pass_by_seed`, `a_by_replicate`, `pass_margin`, `base_seconds`, `slowest_base_seconds`, `published_limit_seconds`, `time_limit_seconds`, the two time factors, and the late accuracy of each supplied system on the public seeds. It stays local.

Run the calibration on the same GPU type the grader image gets, with as many devices in `--devices` as the grader has GPUs: one, as `task.toml` stands. The grader runs one seed per device at the same time, so with one GPU every run is alone on its card, in the calibration and in the grader. With more devices, concurrent runs share the CPU and a `base` run timed alone would give a limit that is too tight. The script warns when the two counts differ.

`--synthetic` (generated images, a tiny problem, CPU) and `--spec-json` exist for the checks. Both require `--task-root` to name a scratch copy; the script refuses them on this task directory, where they would otherwise mix a toy problem's runs and configuration with the real ones.

## Packaging

```bash
python scripts/package.py                     # full bundle; fails with a list of what is missing
python scripts/package.py --allow-unprepared  # dry run before data and reference runs exist
```

The bundle contains `task.toml`, `instruction.md`, `environment/`, `tests/` and `solution/` only; `solution/` is what the runner needs for a reference-solution trial and is never part of the agent's image. Under `tests/private` it takes the dataset, `config.json` and `reference/`; replicates, calibration numbers and the split manifest stay local.

The packager refuses to build in these cases:

- A solver-readable file uses assessment vocabulary. The word list is `FORBIDDEN` in `checks/test_solver_visible.py`; the packager loads it from that file and keeps no copy.
- An evaluation seed appears in a solver-readable file, or a private file is duplicated under `environment/`.
- The grader would refuse `config.json`. The packager imports `tests/verifier/config.py` and `tests/verifier/scoring.py` from the tree it is packaging and calls the grader's own `parse_config`, `late_accuracy`, `check_pass_mark`, `check_pass_margin` and, last, `load_private_inputs`. It keeps no copy of those rules, so it accepts exactly the fields the grader accepts, including the optional `namespaces`, `backstop_grace_seconds` and `session_grace_seconds`.
- `config.json` is not the released configuration. The grader would run these, but the scores would be for another problem than the one in the instruction:
  - `spec` is not `{}`, or the harness default is not 3 epochs per increment;
  - `late_start` is not 8;
  - `pass_system` is not `continual_backprop`;
  - `test_per_class` is not 50.
- `pass_margin` or `time_limit_seconds` is not a positive finite number. The grader accepts a margin of 0; the packager does not, because a tie would then turn on the last bit of a float.
- `pass_margin` is not below the pass mark, so nothing could fail to reach it.
- `devices` does not list as many devices as `[verifier.environment] gpus` in `task.toml`.
- A run of the pass system is missing, incomplete, for another seed or for another problem under `tests/private/reference/<pass_system>/`, or the pass mark from those runs is not strictly between 0 and 100.

`--allow-unprepared` skips the missing-input and configuration checks. The vocabulary and leak checks always apply.

`task.toml` collects only `/app/learner` from the agent's container. The learner package is the whole deliverable and the only thing the grader reads. Result files, saved weights and everything else under `/app` are not transferred. In the agent image, `/app` and the account's home `/home/agent` are writable; `/opt` is read-only.

`checks/test_packaging.py` covers these scripts.

## Known properties of the data

Checked on the real archive on 2026-12-02 with a throwaway secret: both halves hold 5,000 images at 50 per class, and together they are the original 10,000. The halves are disjoint by position in the original file. The original test set itself contains two pairs of pixel-identical images with different labels (positions 3438/7715 and 4654/6709), so a split can place one copy on each side; 10 test images are also pixel-identical to training images. Both are properties of CIFAR-100 as the paper used it and are left alone.

## Stronger reference: Load Balancing

`reference_methods/load_balancing/` is an author-only learner that is expected to be stronger than the pass system. It has not been measured on a GPU yet. It is not the reference solution, it does not set the pass mark, and nothing in the grader reads it. It is never bundled. Its purpose is to show how much room there is above the pass mark: the reward is the accuracy itself, so a method that is more accurate than continual backpropagation earns a higher reward than the reference solution does.

**It does not conform to the task as written.** The instruction fixes the forward pass: every forward and backward pass goes through the harness network as built. This learner trains through its own forward function, which adds a per-channel shift before every ReLU, so as a submission it breaks that rule. Read its numbers as an estimate of the headroom, not as a result a solver could hand in. A form that only nudges the batch-norm shifts and trains through the unchanged network should give the same weights, but it is not written and not tested; see the folder's README.

Measure it through the same harness as every other learner, on the public seeds and the public half:

```bash
PYTHONPATH=environment/resources python -m incremental_cifar run \
    --learner learner:make_learner --path scripts/reference_methods/load_balancing \
    --data environment/data/cifar-100-python --device cuda:0 \
    --seed 0 --output experiment/load_balancing/seed0.json
```

The package sits in the `learner/` subfolder so that it can be copied to `/app/learner` without the folder's notes and driver. Repeat for seeds 0 to 4. Then compare the mean test accuracy over increments 8 to 19 with the `continual_backprop` entry of `public_late_accuracy_by_system` in `tests/private/calibration.json`, or with the stored runs under `environment/resources/reference_runs/continual_backprop/`. The difference is the headroom above the pass mark, in points of reward × 100.

To see what accuracy it reaches on the evaluation seeds, deliver it as `/app/learner` to a grader run in place of the reference solution. The grader's source review flags its forward function for a human reader; the flag is report-only and does not change the reward, so that number is not a valid score for the task. Keep its result files under `experiment/`, never under `environment/`.
