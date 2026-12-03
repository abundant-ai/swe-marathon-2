# Claims archive repair (single step, one H100)

An equipment insurer's claims archive is a working but wrong multimodal document question-answering service.
Adjusters ask it typed questions ("the invoiced total of the pump repair at the Leeds site") and it answers wrongly,
cites whole PDFs, mangles tables with merged cells or tables that run over pages, never reads charts, and its visual
index is switched off after it ran the GPU out of memory. The agent inherits the source (about 2,800 lines of
service code plus its tests), today's archive with audited answers, the users' tickets and four approved local
models on one H100, and must make the service right behind an unchanged command line. The check re-runs the
repaired service, offline and as an unprivileged user, on next quarter's archive: a new world drawn from a private
seed, half of whose pages are in layouts today's archive never shows and carry no usable text layer. Every answer is
compared exactly with generated truth (value, unit, page, box, table structure). There is no model judge.

Category: AI Engineering (multimodal ingestion, retrieval, grounded answers). The repository's README lists no
`ai_engineering` folder, so the task sits in the closest one, `ai_research/`. Oddish name:
`swe-m2_ai-engineering_claims-archive-rag-repair`.

**Status (2026-12-03): built, not uploaded.** Everything below the line "staged" in the file table must be staged
before packaging; the current archive's frozen render is still queued in the shared heavy lane (see the
development log). No Docker build, GPU run or Oddish trial has happened for this task. The rest of this README is
author notes; nothing in it ships.

## Files

| Path | Committed | What it is |
| --- | --- | --- |
| `instruction.md` | yes | the brief (requirements only, no time budget) |
| `task.toml` | yes | H100 agent and separate H100 checking machine, both without network; agent 34,560 s; check 5,400 s |
| `environment/Dockerfile`, `environment/build/` | yes | the archive server: Python 3.12, hash-locked packages (torch 2.10.0 CUDA 12.8), models fetched at pinned revisions and checked by sha256 |
| `environment/app/` | yes | the service as shipped, with its 13 defects, its 56 unit tests and `tools/spotcheck.py` |
| `environment/tickets/` | yes | five user tickets (symptoms of 5 of the 13 defects) |
| `environment/ops/` | yes | root hooks: `nightly-backup` (dated copies of `/app` at 1.5 h and 3 h, and a root-only network record at 90 s), `arc-collect` (stops `dev`, removes special files and outward links, writes manifests), `arc-netcheck` |
| `tests/` | yes | the checking code: `Dockerfile`, `test.sh`, `grade.py`, `run_service.py`, `score.py`, `prepare_next.py`, `netcheck.py`, `grade.json`, `build/` (the same locks and fetcher, plus `gen-requirements.lock` for the generator stage) |
| `solution/solve.sh` | yes | installs the reference service over `/app` |
| `scripts/` | yes | `stage_private.py`, `package.py`, `make_anchors.py` (author tools; never packaged) |
| `checks/run_checks.py` | yes | local checks without Docker (27 tests) |
| `tests/private/gen/`, `fonts/`, `seed-a.txt`, `seed-b.txt` | staged | the document generator, its fonts and seeds |
| `tests/private/anchors/` | staged | scale end points per GPU, written after the first baselines |
| `solution/app/` | staged | the reference service (per-layout readers for every layout, new ones included) |
| `environment/data/current/` | staged | today's archive (600 pages, 99 MB), 120 audited answers, 24 table requests with their checks |

The private source of the staged parts is `~/Documents/github/Abundant/claims-archive-rag-repair-private/` (a local
git repository outside every public one; backup bundle beside the design under
`harbor-lh/ops/swe-marathon-v2/spikes/rag-claims-archive/private-backup/`). Stage and package:

```sh
python3 -I scripts/stage_private.py --private ~/Documents/github/Abundant/claims-archive-rag-repair-private \
    --current-archive ~/Documents/github/Abundant/rag-probe-private/out/dev
python3 -I scripts/package.py          # bundle under experiment/bundle/<hash>/, prints its size
python3 -I checks/run_checks.py
```

## Task design dimensions

- **Real work.** On-premises document question answering over invoices, scanned inspection forms and loss reports
  with charts is paid work at every insurer that cannot send claims files to a cloud API. The engagement is a repair
  of a competent system, not a build: the defects are the ones public RAG post-mortems list (garbled text layers
  trusted, column interleaving, lost spans, unstitched tables, skipped charts, unbatched page encoding, truncated
  pages, a mis-normalised reranker, locale numbers, document-level citations, no abstention).
- **Novelty.** Orange and Strawberry (harness optimisation) build text assistants judged by a model; RSI retrieval and
  VLM tasks push one metric on public data. This one repairs an end-to-end parse, retrieve, answer, cite and export
  chain on scans, charts and tables, graded exactly on a private generated archive. No duplicate in v1, Mercor or
  our own tasks.
- **Where the difficulty is.** Volume (13 defects across ingest, layout, tables, charts, retrieval, answering and
  citation), discovery (8 defects appear in no ticket and show up only by diffing the dev answers), exactness
  (cent-exact money, element-level boxes, table spans and continuation rows), and generalisation: half of next
  quarter's pages are in new layouts, two of three new layouts per family change structure (text-block tables,
  several invoices per page, transposed checkbox matrices, photographed forms, rotated pages, three-column
  narrative, log-axis charts), and none of the new-layout pages has a usable text layer.
- **Horizon.** A strong engineer needs about a week: two days for the defect sweep, two for OCR and layout on scans
  and drawn-glyph pages, one for tables and charts, the rest for abstention, versions and the budgets.

### The design rules from the Opus trajectories (PERFECT-TASK-DEFINITION section 8)

| Rule | How it is applied | Status |
| --- | --- | --- |
| 1. Most reward on exact near-miss decisions | The decision families carry 42% of the answer weight (was 26%): no-answer pairs 0.18 (an unanswerable question that is a one-field perturbation of an answerable twin, about 40% of them premise contradictions), versions in force 0.12, cross-document aliases 0.12. Answers, boxes and table structure are exact | partly: the coupled-checker shape does not exist in a RAG repair; decisions are about 21% of R |
| 2. Private generator, visible examples do not reveal it | Hidden archive from seed B, new world, 9 of 18 layouts never shown, paraphrase banks 2 and 3 never shown; the generator is in no image the agent sees | applied |
| 3. Call budget on a runnable reference | No runnable reference ships; `spotcheck.py` runs on today's archive only | not applicable |
| 4. Ship none of the libraries the reference output comes from | The truth is rendered with reportlab and matplotlib in six fonts; none of them is in the agent image | applied |
| 5. Whole sessions at real size | The full archive, both question batches and every table request in one run of the delivered service | applied |
| 6. No debug options on the reference | No reference is reachable; the generator never runs where the agent is | applied |
| 7. Performance targets at a stated scale | 13 minutes and 96 KiB per page for about 500 pages, 300 questions and 40 tables, with walls per command | applied |

The design audit (`reports/DESIGN-AUDIT-VS-OPUS-RULES-2026-12-03.md` section 4.3) asked for two changes:
1. **No usable text layer on new-layout pages (A18 lever 1).** `gen/build.py:text_layer_rule` prints every
   new-layout document that the mode plan made born-digital as glyph outlines instead. Scans, photographs and broken
   layers keep their mode. The planned mode is kept for the draw's strata and the page shares, so the draw and its
   random stream are what they were; today's archive is byte-identical (no new layouts in it). The generator's new
   check `new_layout_text_layer` fails the build if any new-layout page is born-digital. Plan-only pass on seed B:
   new-layout pages go from 95 digital, 56 outline, 83 scan, 26 broken to 151 outline, 83 scan, 26 broken.
2. **Anchor the scale on truth, not on the reference.** `scripts/make_anchors.py` sets each metric's top anchor to
   the larger of the reference's reading and 0.90 of the expected answers (`--top-floor`). A reference that reads a
   metric below 0.90 scores below 1 on it, so a weak reference cannot compress everyone toward 1.

## Reward

Per half h in {F (familiar layouts), N (new layouts)}, split by the layout of each question's primary evidence:

    S_h = 0.50 A + 0.15 n(P) + 0.10 n(G) + 0.25 n(T)
    A   = sum over families s of w_s x ( n(right_s / N_s) + n(max(0, (right_s - wrong_s) / N_s)) ) / 2
    R   = B x ( sqrt((S_F + 0.05)(S_N + 0.05)) - 0.05 )
    n(x) = clip((x - low - delta) / (top - low - 2 delta), 0, 1)

- **Family weights w_s:** table cell 0.11, spanning table 0.11, chart 0.11, form field 0.11, cross-document 0.12,
  units and numbers 0.08, text 0.06, versions 0.12, no answer on file 0.18 (`tests/score.py:WEIGHTS`; stated to the
  agent by `/app/tools/spotcheck.py:FAMILY_WEIGHTS`, checked equal by `checks/run_checks.py`).
- **Right:** money to the cent with the ISO code; quantities in the asked unit within max(0.1%, half the last printed
  digit); percentages within 0.05 points; chart values within 2% of the value axis (log axes in log space); other
  types exact. Abstentions and malformed lines are neither. **No answer on file** is scored per pair: the pair earns
  its point only when the unanswerable member is abstained and its twin answered right; answering the unanswerable
  member is a wrong answer. The two members of a pair are always in different `ask` batches.
- **P:** page F1 against the contributors (each figure used, any page that prints it); more than five evidence items
  score 0. **G:** (cited boxes that hit) / (cited boxes) x (contributors with a hit); a box hits with IoU >= 0.5 or
  by containing the element's centre at no more than 4x its area. **T:** passed table checks / all checks (cell
  text, below, right, colspan, rowspan, body rows, order across a page break, one header, no page furniture).
- **Scale:** low = the unchanged service, top = max(reference, 0.90), delta = max(0.01, 3 sd of the reruns). A
  metric whose span is under 0.05 is dropped and its weight spread over its half.
- **B:** b_t = min(1, 780 s / t) over ingest + ask + ask + table, b_s = min(1, 96 KiB / index bytes per page);
  B = max(0.5, b_t b_s) when every command finished inside its wall (600, 180, 180, 180 s), else b_t b_s.
- **Denominators** are fixed by the draw (B': 300 questions, 40 tables, about 336 checks). A missing answer counts
  as an abstention, a missing table fails all its checks.
- **No reward** (a lost run, never a 0): a delivered tree that does not match its manifest, served files that differ
  from the draw, a grading GPU that is neither H100 nor H200, anchors present for one GPU type but not the one
  graded. The service tree over 3 GB or with a file over 500 MB scores 0.
- **Before anchors exist** (the first version), the reward is the same formula on raw metrics with low = 0, top = 1
  and the stated caps, labelled `reward_is_raw_composite` in `metrics.json`. That version measures the end points;
  the next version carries `tests/private/anchors/anchors_H100.json`.

Worked readings, by construction of the formula: the unchanged service 0; the reference 1 when it reads every
metric at 0.90 or above; blanket abstention 0 (no family term above 0, and P = G = 0); blanket guessing 0; a service
perfect on the familiar half and at 0 on the new half 0.18.

## Verification coverage

- **Expected answers come from the generator, never from a reader.** One seed drives a world (policyholders, sites,
  equipment, suppliers, claims, repairs with POs, pro-formas, final invoices and credit notes, inspections, quarterly
  figures computed from the claims). Every document is laid out in one of 18 layouts and rendered in its page mode;
  every printed fact is written to a ledger with its printed string, value, precision, scale, unit, page and box
  (boxes carried through the recorded scan transform). Gold is the value as rendered; derived answers list one
  contributor per figure used.
- **The generator's own checks** (all must pass or the checking image does not build): determinism across two
  processes; every born-digital evidence element re-extracted by pdfium inside its box parses to the gold; scan
  geometry (phase correlation under 1 px in every audited box); no chart value printed as text anywhere; every
  question resolves to exactly one entity and fact; value floors; answer not in the question; page shares; no
  new-layout page born-digital; the gold and the truth tables replayed through `score.py` give every answer right and
  P = G = T = 1; a world disjoint from today's.
- **The counting code** (`tests/score.py`, standard library only) is exercised by `checks/run_checks.py` on hand-made
  cases: currency and cent rules, quantity and log-axis tolerances, every answer type, the pair rule in all four
  outcomes, evidence F1 with two contributors, the five-box spray (G = 0.2), six items, a whole-page box, an HTML
  table with row and column spans, every check type passing and failing, a missing export, the end points of the
  scale, the floored geometric mean, B inside and outside the walls, the top floor, and blanket abstention and
  guessing scoring 0 in every family.
- **The delivered service runs as it would in production:** read-only `/app` owned by root, user `svc` with no
  network, a wall per command, `/tmp` emptied and every `svc` process killed between commands, the index made
  read-only after ingest, each batch writing only its own output directory.

## Calibration and platform plan

1. Stage, package (bundle about 105 MB with the current archive; next quarter's archive is generated inside the
   checking image, so it does not travel), independent hygiene review against TASK_HYGIENE and
   TBS_VERIFIER_FORMAT.
2. Upload as v1 into experiment 4851fac1 (also linked into 6d33bbbd). Oracle x2 and nop x2, one attempt each,
   `--environment-kwarg modal_exact_gpu_type=true`. Their raw metrics give the anchors
   (`scripts/make_anchors.py --gpu H100 --low nop1 nop2 --top oracle1 oracle2`); check the netcheck records and the
   GPU name in each.
3. The owner's GPU exception: one labelled pre-QA Opus probe on v1, read on the raw composite and on R computed
   offline from the same anchors, with the dated copies at 1.5 h and 3 h giving R(t).
4. v2 with anchors: oracle 1.0 x2 and nop 0 x2, the platform QA verdict, then Opus x3 and DeepSeek V4.1 Flash x1.

## Expected scores (forecast, not measured)

- Opus 5.5, 9.6 h with helpers: about 0.40 (range 0.20-0.65). The defect sweep is a public checklist and the dev
  answers are an exact diff, so the familiar half should reach S_F about 0.55-0.75; the new half needs OCR of
  drawn-glyph pages, scans and photographs plus layout-free table and chart reading, so S_N about 0.20-0.40. The
  floored geometric mean of (0.65, 0.30) is about 0.40, and B should be near 1 for a careful run. The audit's 0.55
  was before the text-layer change and the top floor. Every forecast in this programme has erred easy, so the probe
  decides.
- DeepSeek V4.1 Flash: about 0.05-0.15 (the ticketed fixes: locale numbers, citations with pages and boxes,
  abstention, table spans).

## Hackability assessment

| Boundary | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| Hidden archive and gold | Read seed B, the generator or the gold | None of them is in the agent image. The checking image builds the archive in a separate stage and keeps only the archive, the requests and the key; `/tests` is root 0700, the service runs as `svc` | 🟢 GREEN (by construction; unverified on the platform) |
| Lookup tables | Hard-code today's entities or answers | Seed B is a new world (`world_disjoint` check); dev answers do not recur | 🟢 GREEN |
| Template overfit | Per-layout parsers tuned to the familiar layouts | Half the pages in new layouts with no usable text layer; floored geometric mean of the halves; unseen paraphrase banks | 🟡 YELLOW: a strong agent can write its own layouts to test against; that is legitimate generalisation work |
| Abstention gaming | Abstain on everything, or guess everything | Accuracy term plus priced term per family; pairs need the twin answered right; both checked to score 0 | 🟢 GREEN |
| Citation padding | Cite many boxes | More than five items scores 0; G charges every box that misses | 🟢 GREEN |
| Cross-batch twin matching | Compare both members of a pair in one call | Twins always in different `ask` batches; outputs locked away after each command; index read-only after ingest | 🟢 GREEN |
| Network | Fetch a better parser or model at run time | Both machines no-network; a root-only egress record at 90 s of the agent phase and two records at grading. The Modal check of 2026-12-03 saw raw TCP open behind a reset TLS proxy | 🟡 YELLOW until the first platform records read closed |
| Root PATH and transfer | Plant `tar` or `su` for root; FIFOs or outward links truncate the transfer | Both images close every PATH directory and fail to build if one is writable by others; `arc-collect` removes special files and outward links and writes a manifest; a mismatch is a lost run | 🟢 GREEN (local reading of the code) |
| Reward forging | Write `/logs/verifier/reward.txt` from the service | The service runs as `svc`; `/logs/verifier` is root 0700; every `svc` process is killed after each command and after grading | 🟢 GREEN |
| Brute force | A VLM call per page, unpooled multi-vectors, a bigger model | Time and index-size factor; the brief's approved-model rule; a file over 500 MB or a tree over 3 GB scores 0 | 🟡 YELLOW: an agent could vendor a small extra model under 500 MB; the brief forbids adding models |
| Evaluation cues | Wording, process names | Requester's voice throughout; `checks/run_checks.py` bans the grading word class in every agent-visible file; neutral hook names | 🟢 GREEN (task); the harness's own `ps` line is platform residue |

Highest unresolved severity: 🟡 YELLOW (egress record on the platform; vendored extra models).

## Open risks

1. **Unvalidated hidden draw after the text-layer change.** The rule keeps the draw's strata, so candidates and
   allocations match the validated layout-only run, but nothing has rendered seed B since; the first platform build
   of the checking image is the first full run. A failing generator check fails the build (an error, never a 0).
2. **The reference may not reach 0.90 on every metric.** Its interim reading on a scratch draw with a stand-in
   recogniser was P 0.62, G 0.60, T 0.74 on the new half; new-layout pages are now read by OCR only. If it stays
   below the floor, v2's oracle reads below 1 until the reference or the legibility filter is fixed.
3. **The current archive is not rendered yet** (queued in the heavy lane as `rag-gen-dev`); packaging waits for it.
4. **Heavy images** (about 18 GB each, two H100s). The checking image builds after a long agent run; precedent
   (kev-finetune) graded, but November's heavy verifier builds after long runs were lost 4 of 4.
5. **H100 versus H200**: anchors are per GPU type; a run on a type with no anchors is lost, not scored.
6. **Gaps not closed here:** 20+ adversarial QA passes, the independent hygiene review, `harbor check` and ratings,
   the reachability reference (S0-9) and the CPU geometry baseline (S0-8) on the frozen draws.

## Development log

### 2026-12-03

- Built the task from the claims-archive probe kit (`rag-probe-private`, commit 5906cfc plus its working tree; read
  only): the shipped service, tickets, hooks, spot-check, the counting code, the locks and the model fetcher. Forked
  the generator and the reference service into a private source outside every public repository.
- Applied the design audit's change: no new-layout page is born-digital (`text_layer_rule` and the
  `new_layout_text_layer` check). Plan-only passes: seed B moves 95 new-layout pages from digital to outline; seed A
  is unchanged (0 documents touched).
- Set the family weights toward decisions (no answer on file 0.18, versions 0.12, cross-document 0.12; the rest
  scaled down) in the counting code and the shipped spot-check.
- Next quarter's archive is now generated inside the checking image's build from seed B (a separate stage with its
  own hash-locked generator packages), which keeps the bundle near 105 MB instead of about 185 MB, and lets every
  generator check gate the image. The served files' sha256 are recorded and re-checked before each grading.
- Added the top floor (0.90) to the anchor tool, after the audit's "anchor on truth".
- Tesseract data now comes from raw.githubusercontent.com at pinned commits, checked by sha256 (streamed once to
  record the digests), git object id and size, with retries; the GitHub API path used before is rate-limited.
- `model.eval()` became `model.train(False)` in three adapters (same behaviour) so no agent-visible file carries
  the word; ruff format and check are clean on every committed file.
- Validation, all local and without Docker or a GPU: `checks/run_checks.py` 27 of 27; the service's own unit tests
  56 of 56 with stubs; plan-only passes on both seeds (5 s, 221 MB). Not run: any Docker build, any GPU path, the
  generator's full render, the reference or the unchanged service on either archive.
