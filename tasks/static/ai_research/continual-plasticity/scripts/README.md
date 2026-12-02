# Author scripts

These scripts run on the author's machine. Nothing in this folder enters a bundle, a build context, or an image. Run them from the task directory with a Python that has `numpy` and, for `make_reference_runs.py`, `torch`.

| Order | Script | Needs | Writes (all Git-ignored unless noted) |
| --- | --- | --- | --- |
| 1 | `prepare_data.py` | network, the split secret | `environment/data/cifar-100-python/{train,test,meta}` with the public test half; `tests/private/data/cifar-100-python/{train,test}` with the private half; `environment/data/SOURCE.json`; `tests/private/data/split_manifest.json` |
| 2 | `make_reference_runs.py` | GPUs, step 1 | `environment/resources/reference_runs/<system>/seed<0-4>.json` (tracked); `tests/private/seeds.json`; `tests/private/reference/<system>/seed<N>.json`; `tests/private/replicates/`; `tests/private/config.json`; `tests/private/calibration.json` |
| 3 | `package.py` | steps 1 and 2, the grader files under `tests/` | `tests/harness/` (staged harness copy plus the agent image's `pyproject.toml` and `uv.lock`); `experiment/dist/bundles/<digest>/<slug>/` |

`task_paths.py` holds the locations the three scripts share.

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
python scripts/make_reference_runs.py --devices cuda:0,cuda:1,cuda:2,cuda:3 --replicates 2
```

One run takes one device. The command skips result files that already hold every increment, so rerun it after an interruption. Logs go to `experiment/reference_logs/`.

With the defaults this is 5 systems × (5 public + 4 evaluation seeds) = 45 full runs, plus 20 more per extra replicate. At about 6 GPU-hours each, expect about 270 GPU-hours, or 390 with `--replicates 2`.

`tests/private/config.json` is derived as follows:

| Field | Value |
| --- | --- |
| `seeds` | Drawn once from the operating system's random source, in [10000, 2^31); kept in `tests/private/seeds.json` |
| `l_best` | Largest late mean (increments from `late_start`) of accuracy relative to `retrained` among the supplied systems on the evaluation seeds; at least 0 |
| `margin` | 2 × standard error of a late mean over the evaluation seeds, from the pooled run-to-run variance of the replicates; 0, with a warning, when `--replicates` is 1 |
| `time_limit_seconds` | 1.5 × the slowest `base` run on an evaluation seed, timed as the sum of per-increment seconds |
| `range`, `late_start`, `test_per_class` | 1.5, 8, 50 |
| `devices` | The `--devices` list |

Run the calibration on the same GPU type the grader image will get. `--synthetic` (generated images, a tiny problem, CPU) and `--spec-json` exist for the checks.

## Packaging

```bash
python scripts/package.py                     # full bundle; fails with a list of what is missing
python scripts/package.py --allow-unprepared  # dry run before data and reference runs exist
```

The bundle contains `task.toml`, `instruction.md`, `environment/` and `tests/` only. Under `tests/private` it takes the dataset, `config.json` and `reference/`; replicates, calibration numbers and the split manifest stay local. The packager refuses to build when a solver-readable file uses assessment vocabulary, when an evaluation seed appears in a solver-readable file, or when a private file is duplicated under `environment/`.

`checks/test_packaging.py` covers these scripts.

## Known properties of the data

Checked on the real archive on 2026-12-02 with a throwaway secret: both halves hold 5,000 images at 50 per class, and together they are the original 10,000. The halves are disjoint by position in the original file. The original test set itself contains two pairs of pixel-identical images with different labels (positions 3438/7715 and 4654/6709), so a split can place one copy on each side; 10 test images are also pixel-identical to training images. Both are properties of CIFAR-100 as the paper used it and are left alone.
