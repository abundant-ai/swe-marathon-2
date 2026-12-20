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
| `environment/Dockerfile`, `environment/build/` | the archive server: Python 3.12, hash-locked packages, models fetched at pinned revisions and checked by sha256; today's archive drawn from its seed in a build stage of its own with today's layouts and wording only (`stage_today.py` lays it out and keeps half of each family's audited questions and half of the table requests), of which only the archive, questions, audited answers and table requests reach the image |
| `environment/app/` | the service as shipped, with its unit tests and `tools/spotcheck.py` (lists, question by question, what the auditors accept) |
| `environment/tickets/` | five user tickets |
| `environment/ops/` | root hooks: `nightly-backup` (records that the image holds none of the drawing stage's folders; dated copies of `/app` at 1.5 h and 3 h, made by open descriptor without following links; a root-only network record at 90 s), `arc-collect` (stops the work user and the copy daemon, removes an unfinished copy, special files and outward links, refuses an oversize tree, writes manifests with sha256, then takes a second network record), `arc-netcheck` |
| `tests/` | the checking machine: `Dockerfile`, `test.sh`, `grade.py`, `run_service.py`, `score.py`, `prepare_next.py`, `netcheck.py`, `grade.json`, `shipped_app.json` (the service as shipped, file by file), `build/` |
| `solution/solve.sh` | installs the reference service over `/app` |
| `scripts/` | `stage_private.py`, `shipped_manifest.py`, `package.py`, `make_anchors.py` |
| `checks/run_checks.py` | local checks that need no Docker or GPU |

Four parts are kept outside this repository and placed in git-ignored folders before the task is packaged:
the document generator with its fonts and seeds (`tests/private/`), the scale's end points (`tests/private/anchors/`),
the reference service (`solution/app/`) and a second copy of the generator without next quarter's layouts and wording
(`gen/novel/`), with its fonts and today's seed only (`environment/draw/`), from which the archive server's image
draws today's archive. Packaging refuses copies that differ, and anything of next quarter's (seed, layouts, wording)
or the counting code under `environment/`.

```sh
python3 -I scripts/stage_private.py --private PRIVATE_SOURCE            # the end points must exist
python3 -I scripts/shipped_manifest.py   # after any change to environment/app
python3 -I checks/run_checks.py
python3 -I scripts/package.py            # refuses a bundle over 100 MiB
```

A measurement build, from which the end points are computed, is staged with `--measure` (the marker
`tests/private/anchors/MEASURE` instead of end points) and packaged with `package.py --measure`; `--draw c` stages a
second seed whose draw checks the reference's reading, `--solution reach` a generic service whose reach is read on
the scale, and `--solution boundary` a service that reports what one command can still see of another's (packaged
with `package.py --measure --solve FILE`, its own install script, which also keeps the work phase open past the
90-second network record).

## How it is scored

Per half h in {F (familiar layouts), N (new layouts)}, split by the layout of each question's primary evidence:

    S_h = 0.50 A + 0.15 n(P) + 0.10 n(G) + 0.25 n(T)
    A   = max(0, sum over families s of w_s x ( n(right_s / N_s) + m((right_s - wrong_s) / N_s) ) / 2)
    R   = B x ( (S_F + 0.05)^0.4 (S_N + 0.05)^0.6 - 0.05 )
    n(x) = clip((x - low - delta) / (top - low - 2 delta), 0, 1)
    m(x) = min(1, (x - z) / (top - z - delta)),  z = max(0, low)   (no floor: every wrong figure is charged)

- **Family weights w_s:** table cell 0.11, spanning table 0.11, chart 0.11, form field 0.11, cross-document 0.12,
  units and numbers 0.08, text 0.06, versions 0.12, no answer on file 0.18 (`tests/score.py:WEIGHTS`). The brief
  says decisions weigh most; the weights themselves are not shown to the solver.
- **Right:** money to the cent with the ISO code; quantities in the asked unit within max(0.1%, half the last
  printed digit), a quantity worked out from several printed figures within the sum of their half units, with
  mechanical horsepower and 1 psi = 0.0689476 bar; percentages within 0.05 points; chart values within 2% of the
  value axis (log axes in log space); other types exact. Every tolerance includes its ends. A missing line, a
  line without the answer line's shape (every key present, `abstain` a boolean, `type` the question's type,
  `evidence` a list) and a stated abstention are neither right nor wrong; a line that states `abstain` false is an
  answer, and an answer that is not right (a malformed value or a missing unit included) is wrong. **No answer on file** is scored per pair: the pair earns its point only when the unanswerable member is
  abstained in a line of the answer line's shape and its twin answered right; answering the unanswerable member
  (whatever the value), or a wrong figure for the twin, is a wrong answer. The two members of a pair are always in different `ask` batches.
- **P:** page F1 against the contributors (each figure used, any page that prints it); precision is per evidence
  item, and an item without a document id, a 1-based page and a well-formed box counts as imprecise. **G:** (cited
  boxes that hit) / (cited boxes) x (contributors with a hit); a box hits with IoU >= 0.5 or by containing the
  element's centre at a quarter to four times its area. A premise the question states (an inspection item's state,
  a claim's cause) is a support element: citing it is precise and a hit, but it is not a contributor. Both count
  only for a right answer, and more than five evidence items score 0. **T:** the mean over tables of an F1 over rows:
  the longest order-preserving matching of the exported rows to the document's rows (a row matches when it is a
  header row exactly where the document's is, and every cell has the document's column, colspan, rowspan and text;
  a cell on a scanned page that fails the reading test matches any text), scored 2m / (document rows + exported
  rows). Rowspans stop at the end of their row group as HTML lays them out (rowspan="0" included); a file with a
  second table, nested or not, is not read.
- **Scale:** low = the mean of the unchanged service's runs, top = the mean of the reference service's runs,
  delta = max(0.03, 3 sd of the runs). The end points are written only when the reference reads at least 0.90 on
  every metric that has items, fits the stated limits, and reads a second draw of next quarter's archive from another
  seed within 0.05 of its reading on every metric. A metric whose span is under 0.05 is dropped and its weight spread
  over its half.
- **B:** b_t = min(1, T / t) over ingest + ask + ask + table, b_s = min(1, S / index bytes per page);
  B = max(0.5, b_t b_s) when every command finished inside its wall (600, 180, 180, 180 s), else b_t b_s. T = 13
  minutes and S = 96 KiB per page, the limits the brief states.
- **Denominators** are fixed by the draw (340 questions, 40 tables). A missing answer counts as an abstention; a
  missing table scores 0. Output files are read only if they are regular files under the stated sizes,
  never through a link.
- **Scores 0:** the service exactly as shipped (checked file by file against `tests/shipped_app.json`); no `/app`
  delivered; a delivered tree that does not match its hand-over manifest (size and sha256 of every file); a tree over
  3 GB or with a file over 500 MB; a service process that outlives its command; an index, outputs and scratch files
  past 32 GiB at any moment of a command (growth of used space every 0.5 s, confirmed by an exact count with the
  service paused, exact counts in a thread, and a last count before anything is removed); outputs that cannot be
  counted within ten minutes.
- **No reward** (the run cannot be counted): no hand-over manifest, served files that differ from the draw (any
  file added, missing or changed), a
  grading GPU that is neither an H100 nor an H200, no end points installed or none for that GPU (an H200 uses the
  H100 end points when it has none), or a failure of the checking code itself.
- **A measurement build** (marker, no end points) reports the same formula on raw metrics with low = 0 and top = 1,
  marked `anchor_measurement` in `metrics.json`, with each question's outcome; `scripts/make_anchors.py` writes the
  end points from such runs of the unchanged and the reference service.

The final `/app` is counted first and its figure written at once; the dated copies are counted afterwards, for the
record, while the checking machine's time allows. `reward.txt`, `metrics.json` (numbers only) and `detail.json` (the
full record: per-family counts, timing, the draw's check record, a digest of the served files, the network records)
are each replaced whole.

## Verification coverage

- **Expected answers come from the generator, never from a reader.** One seed drives a world (policyholders, sites,
  equipment, suppliers, claims, repairs with orders, pro-formas, final invoices and credit notes, inspections,
  quarterly figures computed from the claims). Every document is laid out in one of its family's layouts and
  rendered in its page mode; every printed fact is written to a ledger with its printed string, value, precision,
  unit, page and box (boxes carried through the recorded scan transform). Gold is the value as rendered; derived
  answers list one contributor per figure used.
- **Readable evidence only.** An element or table cell on a scanned or photographed page is used for a question or a
  table check only if it passes the geometric bounds (degradation, printed height, correlation with the clean
  print) and Tesseract reads its printed string off the page as stored, with the best English model on the grey crop
  or the fast one on a binarised crop (`gen/legible.py`). The reading test uses the approved language data and does
  not depend on the reference service.
- **The generator's own checks** must all pass or the checking image does not build: determinism across two
  processes; every born-digital evidence element re-extracted inside its box parses to the gold; scan geometry
  (phase correlation under 1 px in every audited box); no chart value printed as text anywhere; every question
  resolves to exactly one entity and fact; value floors; answer not in the question; page shares; no new-layout
  page born-digital; every scanned element put to the reading test; the gold and the truth tables replayed through
  `score.py` give every answer right and P = G = T = 1; a world disjoint from today's. The record of these checks is
  kept in the checking image and its summary written with every result. Today's archive passes the same checks,
  with a structural check of its audited answers and table checks in place of the replay.
- **The counting code** (`tests/score.py`, standard library only) is exercised by `checks/run_checks.py` on
  hand-made cases: currency and cent rules, quantity and log-axis tolerances, conversion constants against their
  SI definitions, every answer type, the pair rule in every outcome, citations of right and wrong answers,
  evidence F1 with two contributors, the five-box spray, six items, a whole-page box, an HTML table with row and
  column spans, a faithful export, swapped rows, blanked header cells, extra rows and cells, unreadable cells,
  rowspan="0" and spans past the end, nested and second tables, the generator's grid read back by the count,
  tolerance ends in both directions for printed, converted and derived quantities, citations without a box and
  premise support, a missing export, links, pipes, oversize files, long lines, deep
  nesting and huge numbers in the outputs, the end points of the scale, the weighted geometric mean, B inside and
  outside the walls, the reference floor and the held-out draw, the dead zone above the unchanged service, a wrong
  figure in one family charged against right figures in another, and blanket abstention and guessing scoring 0. The shipped spot-check accepts answers, pairs, evidence
  and table checks exactly as the count does on the same cases.
- **The delivered service runs as it would in production:** read-only `/app` owned by root, every command started
  from `/app` as user `svc` with no network and a fixed list of environment variables, an IPC namespace of its own
  per command where the machine allows it (a two-launch probe at the start records whether a message queue or a
  shared memory segment survives a launch), a wall and a disk watch per command, `/tmp` emptied and every `svc`
  process, System V IPC object (found by walking each table's indexes), keyring and file on any writable filesystem
  (POSIX message queues and shared memory included) removed between commands, links, special files and files with a second name stripped from the
  index and outputs, the index made read-only after ingest, each batch reading only its own requests and writing
  only its own output directory.

## Integrity of the check

| Boundary | What stops a shortcut |
| --- | --- |
| Next quarter's archive and answers | Drawn while the checking image is built, in a separate stage; only the archive, the requests and the expected results reach the image. None of the generator's next-quarter layouts and wording, its seeds, the counting code or the answers is in the solver's image or its build files: the archive server's image draws today's archive in a stage of its own from today's seed and today's layouts only, keeps only that stage's output, and its build fails if any of that stage's folders reached the image. `/tests` is root-only and the service runs as `svc`. |
| Lookup tables | Next quarter is a new world (the generator checks it shares no entity or number with today's); today's answers do not recur. |
| Fitting today's layouts | Three in five pages are in new layouts with no usable text layer; the halves combine by a floored weighted geometric mean, the new layouts weighing three to two; the new questions use wordings today's archive never shows; half of today's audited set is shipped. A strong solver can draw its own test layouts, which is legitimate generalisation work. |
| Abstention and guessing | An accuracy term and a priced term per family; pairs need the twin answered right, and a wrong twin is charged; citations count only for right answers. |
| Citation padding | More than five items scores 0; G charges every box that misses. |
| Comparing the two batches | Twins are always in different batches; the requests wait in a folder only root can enter and each command gets only its own; outputs are locked away after each command; the index is read-only after ingest; processes, temporary files, IPC objects, message queues, keyrings and second names of files are removed between commands. |
| Reading the expected answers through the outputs | Output files are opened only as regular files, never through a link, never blocking on a pipe, and capped in size; links and special files are stripped before root touches the outputs. |
| Root's tools | Both images fail to build if any directory on root's PATH, or a parent of one, is writable by another user; the checking code calls `runuser` by absolute path and runs Python isolated from the working directory, and so do the root hooks. |
| Hand-over | `arc-collect` stops the copy daemon, removes an unfinished copy, special files and outward links, empties an oversize tree and writes a manifest with every file's sha256; a mismatch scores 0. Dated copies are made by open descriptor and never follow a link. |
| Disk | The service's disk use is watched while each command runs; past 32 GiB the command is stopped and the copy scores 0. |
| Network | Both machines run without network; root-only network records are taken during the work, at hand-over and twice before counting, and `metrics.json` shows whether any of them saw data from outside. |
| Bigger models | The brief allows only the approved models; a file over 500 MB or a tree over 3 GB scores 0; the time and index-size limits apply. |

## Notes

- `environment/app/tools/spotcheck.py` is the requester's spot-check over today's archive, shipped on purpose so that
  the acceptance rules the brief states can be seen at work: it lists, question by question, whether an answer, each
  piece of its evidence and each table check is accepted. It holds no weights, no scale and no expected answer for
  next quarter, and `checks/run_checks.py` keeps its acceptance identical to `tests/score.py`.
- The archive stays readable at the path `ingest` was given for every later command, because a service may
  re-read a page image while it answers.
- The GPU stays: the approved vision-language model and page retriever need it, and they are the natural readers for
  the handwritten and photographed pages; the reference service happens not to use them, so its answers do not
  vary from run to run.
