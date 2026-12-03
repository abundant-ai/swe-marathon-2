# Claims archive repair

An equipment insurer's claims archive is a working but wrong multimodal document question-answering service.
Adjusters ask it typed questions ("the invoiced total of the pump repair at the Leeds site") and it answers wrongly,
cites whole PDFs, mangles tables with merged cells or tables that run over pages, never reads charts, and its visual
index is switched off after it ran the GPU out of memory. The solver inherits the source (about 2,800 lines of
service code plus its tests), today's archive with audited answers, the users' tickets and four approved local models
on one H100, and must make the service right behind an unchanged command line.

The check re-runs the repaired service, offline and as an unprivileged user, on next quarter's archive: a new world
drawn from a seed that is not in the repository, three in five of whose pages are in layouts today's archive never
shows and carry no usable text layer. Every answer is compared exactly with generated truth (value, unit, page, box,
table structure). There is no model judge.

Category: AI engineering (multimodal ingestion, retrieval, grounded answers).

## Files

| Path | What it is |
| --- | --- |
| `instruction.md` | the requester's brief |
| `task.toml` | one H100 for the work and a separate H100 checking machine, both without network |
| `environment/Dockerfile`, `environment/build/` | the archive server: Python 3.12, hash-locked packages, models fetched at pinned revisions and checked by sha256; today's archive drawn from its seed in a build stage of its own (`stage_today.py` lays it out), of which only the archive, questions, audited answers and table requests reach the image |
| `environment/app/` | the service as shipped, with its unit tests and `tools/spotcheck.py` |
| `environment/tickets/` | five user tickets |
| `environment/ops/` | root hooks: `nightly-backup` (dated copies of `/app` at 1.5 h and 3 h, and a root-only network record at 90 s), `arc-collect` (stops the work user, removes special files and outward links, refuses an oversize tree, writes manifests), `arc-netcheck` |
| `tests/` | the checking machine: `Dockerfile`, `test.sh`, `grade.py`, `run_service.py`, `score.py`, `prepare_next.py`, `netcheck.py`, `grade.json`, `shipped_app.json` (the service as shipped, file by file), `build/` |
| `solution/solve.sh` | installs the reference service over `/app` |
| `scripts/` | `stage_private.py`, `shipped_manifest.py`, `package.py`, `make_anchors.py` |
| `checks/run_checks.py` | local checks that need no Docker or GPU |

Four parts are kept outside this repository and placed in git-ignored folders before the task is packaged:
the document generator with its fonts and seeds (`tests/private/`), the scale's end points (`tests/private/anchors/`),
the reference service (`solution/app/`) and a second copy of the generator, its fonts, the counting code and today's
seed only (`environment/draw/`), from which the archive server's image draws today's archive. Packaging refuses
copies that differ, or next quarter's seed anywhere under `environment/`.

```sh
python3 -I scripts/stage_private.py --private PRIVATE_SOURCE
python3 -I scripts/shipped_manifest.py   # after any change to environment/app
python3 -I checks/run_checks.py
python3 -I scripts/package.py            # refuses a bundle over 100 MiB
```

## How it is scored

Per half h in {F (familiar layouts), N (new layouts)}, split by the layout of each question's primary evidence:

    S_h = 0.50 A + 0.15 n(P) + 0.10 n(G) + 0.25 n(T)
    A   = sum over families s of w_s x ( n(right_s / N_s) + n(max(0, (right_s - wrong_s) / N_s)) ) / 2
    R   = B x ( sqrt((S_F + 0.05)(S_N + 0.05)) - 0.05 )
    n(x) = clip((x - low - delta) / (top - low - 2 delta), 0, 1)

- **Family weights w_s:** table cell 0.11, spanning table 0.11, chart 0.11, form field 0.11, cross-document 0.12,
  units and numbers 0.08, text 0.06, versions 0.12, no answer on file 0.18 (`tests/score.py:WEIGHTS`, stated in
  `/app/tools/spotcheck.py:FAMILY_WEIGHTS`).
- **Right:** money to the cent with the ISO code; quantities in the asked unit within max(0.1%, half the last
  printed digit), with mechanical horsepower and 1 psi = 0.0689476 bar; percentages within 0.05 points; chart
  values within 2% of the value axis (log axes in log space); other types exact. Abstentions and malformed lines
  are neither right nor wrong. **No answer on file** is scored per pair: the pair earns its point only when the
  unanswerable member is abstained and its twin answered right; answering the unanswerable member is a wrong answer.
  The two members of a pair are always in different `ask` batches.
- **P:** page F1 against the contributors (each figure used, any page that prints it). **G:** (cited boxes that
  hit) / (cited boxes) x (contributors with a hit); a box hits with IoU >= 0.5 or by containing the element's centre
  at no more than 4x its area. Both count only for a right answer, and more than five evidence items score 0.
  **T:** passed table checks / all checks (cell text, below, right, colspan, rowspan, body rows, order across a
  page break, one header, no page furniture).
- **Scale:** low = the mean of the unchanged service's runs, top = the mean of the reference service's runs,
  delta = max(0.03, 3 sd of the runs). The end points are written only when the reference reads at least 0.90 on
  every metric that has items. A metric whose span is under 0.05 is dropped and its weight spread over its half.
- **B:** b_t = min(1, T / t) over ingest + ask + ask + table, b_s = min(1, S / index bytes per page);
  B = max(0.5, b_t b_s) when every command finished inside its wall (600, 180, 180, 180 s), else b_t b_s. T and S
  are the limits the brief states. The end points carry them: 1.8 times the reference service's slowest run and
  largest index per page, rounded up to a whole minute and a whole KiB; without end points they are 13 minutes and
  96 KiB.
- **Denominators** are fixed by the draw (300 questions, 40 tables, about 336 checks). A missing answer counts as an
  abstention; a missing table fails all its checks. Output files are read only if they are regular files under
  the stated sizes, never through a link.
- **Scores 0:** the service exactly as shipped (checked file by file against `tests/shipped_app.json`); no `/app`
  delivered; a delivered tree that does not match its hand-over manifest; a tree over 3 GB or with a file over
  500 MB; a service process that outlives its command; an index and outputs past 32 GiB; outputs that cannot be
  counted within ten minutes.
- **No reward** (the run cannot be counted): no hand-over manifest, served files that differ from the draw, a
  grading GPU that is neither an H100 nor an H200, end points present but none for that GPU (an H200 uses the H100
  end points when it has none), or a failure of the checking code itself.
- **Without end points installed**, the reward is the same formula on raw metrics with low = 0 and top = 1, marked
  `anchor_measurement` in `metrics.json`; `scripts/make_anchors.py` writes the end points from such runs of the
  unchanged and the reference service.

The final `/app` is counted first and its figure written at once; the dated copies are counted afterwards, for the
record, while the checking machine's time allows. `metrics.json` holds numbers only; `detail.json` holds the full
record (per-family counts, timing, the draw's check record and a digest of the served files).

## Verification coverage

- **Expected answers come from the generator, never from a reader.** One seed drives a world (policyholders, sites,
  equipment, suppliers, claims, repairs with orders, pro-formas, final invoices and credit notes, inspections,
  quarterly figures computed from the claims). Every document is laid out in one of its family's layouts and
  rendered in its page mode; every printed fact is written to a ledger with its printed string, value, precision,
  unit, page and box (boxes carried through the recorded scan transform). Gold is the value as rendered; derived
  answers list one contributor per figure used.
- **The generator's own checks** must all pass or the checking image does not build: determinism across two
  processes; every born-digital evidence element re-extracted inside its box parses to the gold; scan geometry
  (phase correlation under 1 px in every audited box); no chart value printed as text anywhere; every question
  resolves to exactly one entity and fact; value floors; answer not in the question; page shares; no new-layout
  page born-digital; the gold and the truth tables replayed through `score.py` give every answer right and
  P = G = T = 1; a world disjoint from today's. The record of these checks is kept in the checking image and its
  summary written with every result.
- **The counting code** (`tests/score.py`, standard library only) is exercised by `checks/run_checks.py` on
  hand-made cases: currency and cent rules, quantity and log-axis tolerances, conversion constants against their
  SI definitions, every answer type, the pair rule in all four outcomes, citations of right and wrong answers,
  evidence F1 with two contributors, the five-box spray, six items, a whole-page box, an HTML table with row and
  column spans, every check type passing and failing, a missing export, links, pipes, oversize files, long lines,
  deep nesting and huge numbers in the outputs, the end points of the scale, the floored geometric mean, B inside
  and outside the walls, the reference floor, the dead zone above the unchanged service, and blanket abstention
  and guessing scoring 0 in every family. The shipped spot-check counts the same way on the same cases.
- **The delivered service runs as it would in production:** read-only `/app` owned by root, user `svc` with no
  network, a wall per command, `/tmp` emptied and every `svc` process and System V IPC object removed between
  commands, links and special files stripped from the index and outputs, the index made read-only after ingest,
  each batch reading only its own requests and writing only its own output directory.

## Integrity of the check

| Boundary | What stops a shortcut |
| --- | --- |
| Next quarter's archive and answers | Drawn while the checking image is built, in a separate stage; only the archive, the requests and the expected results reach the image. None of the generator, its seeds or the answers is in the solver's image: the archive server's image draws today's archive in a stage of its own from today's seed only, and keeps only that stage's output. `/tests` is root-only and the service runs as `svc`. |
| Lookup tables | Next quarter is a new world (the generator checks it shares no entity or number with today's); today's answers do not recur. |
| Fitting today's layouts | Three in five pages are in new layouts with no usable text layer; the halves combine by a floored geometric mean; the new questions use wordings today's archive never shows. A strong solver can draw its own test layouts, which is legitimate generalisation work. |
| Abstention and guessing | An accuracy term and a priced term per family; pairs need the twin answered right; citations count only for right answers. |
| Citation padding | More than five items scores 0; G charges every box that misses. |
| Comparing the two batches | Twins are always in different batches; each command sees only its own requests; outputs are locked away after each command; the index is read-only after ingest; processes, temporary files and IPC objects are removed between commands. |
| Reading the expected answers through the outputs | Output files are opened only as regular files, never through a link, never blocking on a pipe, and capped in size; links and special files are stripped before root touches the outputs. |
| Root's tools | Both images fail to build if any directory on root's PATH, or a parent of one, is writable by another user; the checking code calls `runuser` by absolute path and runs Python isolated from the working directory. |
| Hand-over | `arc-collect` removes special files and outward links, empties an oversize tree and writes a manifest; a mismatch scores 0. |
| Network | Both machines run without network; a root-only egress record is taken during the work and two more before counting. |
| Bigger models | The brief allows only the approved models; a file over 500 MB or a tree over 3 GB scores 0; the time and index-size limits apply. |

## Notes

- `environment/app/tools/spotcheck.py` is the requester's own counting rules over today's archive, shipped on
  purpose so the brief's counting is observable. It holds no expected answer for next quarter, and
  `checks/run_checks.py` keeps its counting identical to `tests/score.py`.
- The archive stays readable at the path `ingest` was given for every later command, because a service may
  re-read a page image while it answers.
