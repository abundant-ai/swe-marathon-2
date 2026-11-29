# Feature-group brief (shared by all test-set subagents)

We are building the test set for a clean-room rebuild task of CalculiX 2.24: `ccx` (the
finite-element solver) and `cgx` (its OpenGL pre/post-processor). An agent will later rebuild
both programs, and the test cases you write are how its rebuild gets graded: every case is run
on the real ("gold") program, recorded, and the rebuild must reproduce the observable result
(`.dat`/`.frd` numbers within 0.1 % of the block's largest value, exit code, warning/error
message lines, cgx's terminal output and written files, `hcpy` images by similarity).

Your job: for ONE feature group (given in your prompt), write test cases that exercise that
group's documented behaviour, as completely as the manuals describe it, and show by coverage
that they reach the group's code. Quality over quantity: each case should test something real
an engineer would do, and its result must be deterministic.

## Where things are

- Task folder: `tasks/static/app_clone/calculix-rebuild/`
  (git worktree; README.md there has the background). Write ONLY inside your own folder
  `scripts/harvest/features/<group>/`. Do not edit shared scripts; if you need a helper, put it
  in your folder.
- Docker images (local, arm64): `calculix-gold:2.24` (gold `ccx` and `cgx` on PATH, sources and
  upstream tests under `/src/CalculiX/`), `calculix-gold:2.24-cov` (same, built with gcov).
  Upstream ccx test decks: `/src/CalculiX/ccx_2.24/test/*.inp` (with `.dat.ref`/`.frd.ref`);
  cgx examples: `/src/CalculiX/cgx_2.24/examples/`; ccx sources `/src/CalculiX/ccx_2.24/src`,
  cgx sources `/src/CalculiX/cgx_2.24/src`.
- Manuals (mount read-only): `$SHARED` (a local folder with `docs/` and `shared/`)
  - `$SHARED/docs/ccx_htm/` — ccx manual, HTML (one page per keyword; start from the index page)
  - `$SHARED/docs/cgx_htm/` — cgx manual, HTML; also `/src/CalculiX/cgx_2.24/doc/cgx.tex` in the image
  - `$SHARED/docs/fluidtest/` — upstream CFD test decks with reference results
  - `$SHARED/shared/base_ccx_trace.json`, `base_cgx_trace.json` — gcovr tracefiles of what the
    existing test set already covers; `base_*_summary.json` — per-file summaries.
- Harness: `scripts/harvest/record.py` runs cases twice each and reports stability;
  `scripts/harvest/gui_sessions.py` (scripted cgx GUI sessions; read it, do not edit it unless
  you are the GUI group); `scripts/harvest/normalize.py` (volatile-line masking).

## Case format

Put deck/command files in your folder and list cases in `<group>/cases.jsonl`, one JSON per line:

    {"id": "<prefix>_<name>", "family": "<group>", "inputs": ["<file>", ...], "steps": [...]}

- `inputs`: files copied (flat) into an empty work directory; paths relative to your folder.
- `steps` (optional; default is one ccx job named after `id`): `{"job": "<name>"}` runs
  `ccx -i <name>`; `{"cgx": "<file>.fbl"}` runs `cgx -bg <file>.fbl`; `{"copy": [src, dst]}`
  copies a file an earlier step wrote. The last step's exit code and output are the case's.
- Use your group's id prefix (given in your prompt) so ids are unique across groups.
- Decks must be self-contained (no absolute paths). Keep each case under ~60 s single-threaded
  and its outputs under ~20 MB.

## Running (resource limits matter: ten groups run at once on a 12-core machine)

Always `docker run --rm --cpus 1 --memory 1g ...`, `record.py ... --jobs 1`, and `--discard`
when you only need records and coverage. Example (from the task folder):

    H=$PWD/scripts/harvest; G=$H/features/<group>
    docker run --rm --cpus 1 --memory 1g -v $H:/h:ro -v $G:/g -v $SHARED/shared:/shared:ro \
      calculix-gold:2.24-cov bash -c '
        SRC=/src/CalculiX/ccx_2.24/src
        python3 /h/record.py /g/cases.jsonl /g /tmp/rec --jobs 1 --timeout 120 --discard
        cp /tmp/rec/records.jsonl /g/records.jsonl
        gcovr -r $SRC $SRC --json /tmp/mine.json 2>/dev/null
        gcovr --add-tracefile /shared/base_ccx_trace.json --add-tracefile /tmp/mine.json \
              --json-summary /g/cov_merged_summary.json --print-summary 2>/dev/null | grep lines'

(For cgx use `SRC=/src/CalculiX/cgx_2.24/src` and `base_cgx_trace.json`. GUI sessions need
`Xvfb`, available in the image.) Compare per-file coverage of your target files in
`cov_merged_summary.json` against `$SHARED/shared/base_*_summary.json`.

## Acceptance for each case

1. Runs twice on the gold with identical results (`records.jsonl`: every `stable` value true).
   Drop or fix unstable cases.
2. Does something: exit 0 with non-trivial results, OR a deliberate error case whose error
   message is the point (keep error cases to roughly a fifth of your set).
3. Is meaningful for the feature (not a trivial copy of an upstream test deck with a changed
   number; copying an upstream deck as a starting point and then exercising other options is fine).
4. Gold crashes (segfault, abort) are NOT valid cases — note them in NOTES.md and drop them.

## Deliverables in your folder

- the case files and `cases.jsonl`, `records.jsonl`, `cov_merged_summary.json`;
- `NOTES.md` (short): which manual sections/keywords/options you covered, cases count, how many
  exit 0 / error / dropped, coverage of your target files before -> after (and the merged total),
  what you could not cover and why (gold crash, needs inputs we do not have, nondeterministic).

Finish with a short summary in your final message (counts, coverage before -> after, problems).
Do not commit, push, or use Oddish. Do not delete anything outside your folder.
