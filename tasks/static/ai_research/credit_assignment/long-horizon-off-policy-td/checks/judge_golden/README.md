# Judge golden set (author-only, never shipped)

`base/app` is a complete submission whose theory is correct for the code it ships. Each file in `cases/`
derives one case by editing the base and fixing the measurement summary the judge sees, and lists the
expected assessments: allowed ratings per item, and flags. Items not listed are unconstrained.
`texts/` holds replacement documents; `measurements/` holds fixed measurement summaries.

Edit operations, applied in order: `old`/`new` replaces one exact passage, `text` replaces the file with a
file from `texts/`, `content` replaces it with a literal string, `cut_from` drops everything from a heading
on, and `append` adds a file from `texts/`.

Run `scripts/calibrate_judges.py` with `OPENAI_API_KEY` set. Version: 2026-12-05.

Formal cases (`theory-formal-*`) also name a file in `formal/`: the fixed result of the Lean check that the judge
sees in place of a real build, with `Spec.lean` from `common/formal` appended. The Lean texts in `texts/claims_*.lean`
were written for these cases and have not been compiled; the fixed summaries decide what counts as verified.
