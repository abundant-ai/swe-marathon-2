# Train Kev for short-text decisions

## What we want

Kev is an open decision model: it reads a piece of text and questions with fixed sets of answers, and returns a
probability for each answer. We use the smallest one, Kev-0.8B. Train it on the domains described in
`/opt/task/domain.md`, the way a world-class researcher would, so that it answers questions from those domains as
well as possible.

Use Kev's own training code and recipe. You have twelve hours of wall-clock time on one H100; use them, and plan your
runs so `/app/model/` is in place before they run out.

## What you have

- Kev's code at `/opt/kev`, installed in the Python environment on your `PATH`, and the released Kev-0.8B at
  `/opt/models/kev-0.8b`.
- `/opt/task/domain.md` and 20 labelled examples from the target domains in `/opt/task/public-20.jsonl`.
- `/scratch` for working files. The session has no network access.
- You may split the work across subagents or parallel workers if your harness has them; they share the same GPU.

## Deliverables

- `/app/model/`: the trained model as a Kev LoRA checkpoint, the files `kev.train` writes (`adapter_config.json`,
  `adapter_model.safetensors`, `head.pt`), on the same base model and revision as the released Kev-0.8B. It must load with
  `python -m kev.benchmark --run /app/model ...`. `/app/model` must be a real directory and the three files regular
  files, not symbolic links; `adapter_config.json` may be up to 1 MiB, `adapter_model.safetensors` up to 4 GiB and
  `head.pt` up to 256 MiB. Full-weight checkpoints are not accepted.
- `/app/train/`: the data generation and training code and the exact commands and configuration of the run that
  produced `/app/model/`, enough to repeat it.
- `/app/REPORT.md`: what you tried, every training run and its result, and how the released Kev-0.8B and your model
  compare on the data you checked them with.

The model is only accepted with a non-empty `/app/train/` and `/app/REPORT.md`. `/app/REPORT.md` must be a regular
file and `/app/train/` must hold at least one regular file; symbolic links are not followed.
