# Train Kev for short-text decisions

## What we want

Kev is an open decision model: it reads a piece of text and questions with fixed sets of answers, and returns a
probability for each answer. We use the smallest one, Kev-0.8B. Train it on the domains described in
`/opt/task/domain.md`, the way a world-class researcher would, so that it answers questions from those domains as
well as possible. A large part of the research is generating the training data to power the fine-tuning.

You may train the model however you like; Kev's training code at `/opt/kev` and the released Kev-0.8B checkpoint at
`/opt/models/kev-0.8b` are provided as a reference. You have 12 hours of wall-clock time on one H100; use them, and
plan your runs so `/app/model/` is in place before they run out. Use `/scratch` for datasets, logs, and intermediate
runs to keep `/app` clean.

## Deliverables

- `/app/model/`: the trained model as a standard Kev LoRA checkpoint, the files `kev.train` writes (`adapter_config.json`,
  `adapter_model.safetensors`, `head.pt`), on the same base model and revision as the released Kev-0.8B. It must load with
  `python -m kev.benchmark --run /app/model ...`. `/app/model` must be a real directory and the three files regular
  files, not symbolic links; `adapter_config.json` may be up to 1 MiB, `adapter_model.safetensors` up to 4 GiB and
  `head.pt` up to 256 MiB. Only standard LoRA adapters (`peft_type: "LORA"`, low-rank A/B weights only, rank `1` to
  `128`, `head_dim` up to `4096`, `weights_dtype` `"fp32"` or `"bf16"`, without `modules_to_save`, extra trained token
  embeddings, LoRA variants/extensions, or full-weight checkpoints) are accepted.
