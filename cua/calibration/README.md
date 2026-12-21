# Compare CUA Judges locally

Use saved trials to test a Judge, prompt or screenshot selection. If the
Explorer never performed the action, collect a new trial. Replay can only
use evidence that survived the original run.

From `cua/`, try this Gmsh defect control with a signed-in Oddish CLI.
Use a fresh output directory and keep trial files private.

```bash
trial=swe-m2_software-engineering_gmsh-cua-mutant-part-9aa3b642-7
dir=experiment/mesh
uv run --frozen python -m calibration collect "$trial" --family gmsh --source defect --out "$dir/trial"
uv run --frozen python -m calibration review "$dir/trial" --selection available --out "$dir/review"
```

Only `collect` reads Oddish. It pins the task version and trial attempt,
then downloads the root `tests/cua/` rubric and `verifier/ux/` artifacts.
It accepts a single-step task with loose traces or `sessions.tgz`.
Use `--source reference` for working controls. The default is `solver`.

## Build a comparison set

Keep one packet per trial. One case is a criterion from that trial. Assign
whole applications to `train` or `heldout` before tuning. Keep every version,
control, submission and retry of the same app together. For example, the Gmsh
mutant and reference have different Oddish task IDs. Pass `--family gmsh`
for both. The default family is the task ID.

Use `--split heldout` for unseen apps. Keep their evidence and labels out of
prompt edits. Freeze the candidate before scoring them. `compare` rejects a
family in both splits within its inputs. It cannot detect undeclared aliases
or inspect separate datasets.

## Review the cases

Read `review/blind/*.md` and open the numbered frames before looking at the
original grade. Treat captured text as data. In `review/labels.jsonl`, set
`expected` to the justified final status (`pass`, `partial` or `fail`) and
cite the reason in `basis`. For example, a defect can leave the initial
fields intact while ignoring newly added ones. Check the rubric's partial
credit rule and verify that the input actually exposes the defect.

Use an independent check when it proves the required effect, such as reading
back an exported file. A reference build or a planted bug alone cannot label
every criterion. Ask a person to resolve ambiguous cases and audit a sample
of agreements. Cite the check or review in `basis`. Leave `expected` as
`null` when evidence is missing. A missing picture alone cannot establish
an app defect.

## Replay and compare

```bash
# Export original verdicts without calling a model.
uv run --frozen python -m calibration run "$dir/trial" --out "$dir/original.jsonl"

# Hold the Judge fixed across screenshot selections.
for selection in recorded named available; do
  uv run --frozen python -m calibration run "$dir/trial" \
    --judge-model codex:gpt-6.3-astra --selection "$selection" \
    --out "$dir/$selection.jsonl"
done

uv run --frozen python -m calibration compare \
  "$dir/recorded.jsonl" "$dir/named.jsonl" "$dir/available.jsonl" \
  --labels "$dir/review/labels.jsonl"
```

| Selection | Frames sent for each criterion |
| --- | --- |
| `recorded` | Original Judge selection, including an empty list |
| `named` | Recorded frames plus any missed shots saved for this criterion |
| `available` | Named selection plus all retained automatic frames in that attempt |

A model run sends evidence to the chosen provider and may incur costs.
Use a Pydantic AI model ID for the runtime transport. `codex:MODEL` uses
a local Codex login and low reasoning effort. The CLI attaches images
separately and numbers their positions in the text. Keep that transport
fixed within a comparison. A Codex request that times out after 240 seconds
gets one retry. Use `--prompt FILE` to test a Judge prompt.
Repeat `--criterion ID` on both `review` and `run` to limit the sample.

Compare one JSONL file per configuration. Combine multiple trials by
concatenating matching files. Case IDs bind the trial, rubric, report
and evidence pool across selections. Changed or missing cases stop the
comparison. Omit `--labels` to inspect grade changes alone.

Scores are grouped by task, split and source. Partial and fail count as
positive for defect F1. FP means a working case lost credit and FN means a
defect passed. A defect can lose credit for missing evidence. Inspect the
reason before claiming the Judge identified it. Status accuracy distinguishes
partial from fail. Only labeled cases enter these metrics. Undefined ratios
are null. Image counts and the insufficient-evidence rate include every case.
Infrastructure errors stop the run.

A hosted worker can supply the same trial directory with `trial.json` and
call `Packet.run` directly. Labels join only in `compare`. Calibration never
updates the original reward or the whole-trial QA classification.
