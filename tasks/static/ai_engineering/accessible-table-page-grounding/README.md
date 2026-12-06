# Accessible table page grounding

The reader retrieves a logical table cell by source identifier or by a physical point on a complete technical page. It speaks only the header relationships the source supports. The natural tagged PDF, its canonical source HTML and the corresponding raster pages are lawful document-analysis inputs.

## Current status

Closed as a hard-task candidate on 2026-12-06. The lawful source-reprint route
recovered all 66 eligible cells in the measured 26-page chapter, and public HTML
and catalogues reproduced the color-marked HTML inputs for all 34 documents. This supports
a reusable ownership method without establishing a complete-edition score.
There is no demonstrated recurring residual that justifies further difficulty
development under the current contract. The source and measurements are retained.
No task release, model score or useful-work headroom is claimed.

## Source and release prerequisites

This checkout contains the maintained reader, transfer hooks, separate grader and public-input reference solution. It is not a runnable release bundle. A release still needs a sealed, complete rendered edition; the public documents and byte limits staged for the agent; the protected edition and its hash staged only for the grader; and the shared `navigation_format.py` copied into the grader build context. The agent Dockerfile must use a digest-pinned image with the legitimate publisher, PDF, raster, OCR and font toolchain. No substitute agent Dockerfile or generated publication data is included here. The separate grader Dockerfile describes its required generated inputs.

The configured agent allowance is 43,200 seconds. The explicit environment build allowance is 600 seconds, matching the current client default. Neither value is a measured duration or proof that the deployed attempt deadline leaves enough time for collection, transfer and grading.

## Reward formula

For one completed evaluation, let `N` be the total number of eligible text cells across every held document in the sealed edition. Eligibility is the fixed catalogue population whose `kind` is `text`; the trusted physical ledger must cover exactly that population. Empty and non-text cells do not enter `N`.

`score_raw = reward = joint_correct / N`, using formula identifier `accessible-table-clickable-word-union/v2`. Each eligible cell earns one success only when all three requirements hold:

- Its submitted half-open rectangles cover every target word pixel for that cell across the document, claim no pixel outside that target, and leave every target pixel owned by that cell alone.
- Its text equals the catalogue text after whitespace normalization.
- Its headers equal the source-supported ordered list, or explicit `null` when the catalogue relationship is unknown.

There are no additional component weights or threshold. The result is a cell-weighted fraction over the full held population, not a mean of document scores or turns. Geometry, text and header diagnostics do not earn separate partial credit. This measures whether the reader can locate the complete cell and speak the correct content and supported relationships together. [Geometry and joint success](tests/readout.py), [public format and header semantics](environment/navigation_format.py), and [held-population aggregation](tests/grade_artifacts.py) implement these terms; the [development log](#development-log) records their boundary checks.

Missing or refused documents in a valid completed handoff still contribute all their eligible cells to `N`, with zero successes. Missing cell records and malformed candidate maps likewise earn no success for the affected cells; a malformed document map is rejected as a whole. Invalid candidate JSON is treated as an empty answer. A missing or invalid trusted completion record, inconsistent transfer inventory, changed delivered bytes, invalid trusted edition or failed score publication instead invalidates the evaluation: the grader removes its score, reward and metrics files. An empty trusted denominator is also an error, not a zero reward. These cases follow [the completed-handoff checks and failure cleanup](tests/grade_artifacts.py).

## Hackability assessment

Highest unresolved status: **YELLOW / UNASSESSED**. The available evidence covers source inspection and isolated synthetic checks. It does not establish the native operating-system, image or transfer boundaries.

| Route or attack and impact | Boundary and inspected evidence | Mitigation, residual risk and next validation |
| --- | --- | --- |
| Public tagged-PDF extraction or HTML reprinting may recover the requested geometry cheaply. **YELLOW / UNASSESSED** for difficulty. | These are lawful inputs and methods. The public reference has synthetic token/glyph checks; no complete native edition result exists. | Preserve both routes and measure them on the complete frozen edition. Glyph matching alone does not prove every repeated physical occurrence or distinguish identical strings at different positions. No hard-task or headroom claim follows from these checks. |
| Missing documents, selective refusal, overly broad regions or shared pixels could inflate credit. **YELLOW / UNASSESSED** beyond the checked fixtures. | `readout.py` uses a fixed text-cell denominator and exact, uniquely owned word-pixel unions. `grade_artifacts.py` retains missing/refused documents. Isolated checks cover these cases and interrupted or inconsistent handoffs. | Keep the fixed population and fail-closed trusted-input checks. Validate the physical ledger and reader behavior on the actual complete edition, including repeated and cross-page content. |
| Reading private truth or altering protected grader results would defeat assessment. **YELLOW / UNASSESSED**. | The grader consumes transferred data in a separate container; no candidate executable is loaded by it. This source tree contains no private truth or credentials. The final images and runtime mounts have not been validated. | Stage private geometry only in the grader context and use fresh protected output directories. Inspect the assembled contexts and exercise actual account, filesystem and container isolation before treating this boundary as established. |
| Submission links, oversized files, surviving writers or forged completion data could corrupt transfer. **YELLOW / UNASSESSED**. | The root collector uses fixed names, regular-file and size checks, no-follow opens, inode checks, hashes and a completed-transfer receipt after account cleanup. Source and synthetic handoff checks exist; native cleanup and transfer remain untested. | Keep the root-owned handoff and separate collection path. Validate the real Linux process cleanup, collector and artifact transfer with the exact images. The grader requires the caller to provide a protected, quiescent handoff. |
| Prompt or text instructions embedded in submitted data could influence a judge. | There is no LLM judge in this scorer. It parses JSON data and compares it programmatically. | Do not execute candidate output in the grader. Parser and resource bounds still need the real packaged baseline checks; this source fact does not establish the wider runtime boundary. |

## Development log

On 2026-12-04 the revised source added half-open full-word geometry, explicit null and ordered header semantics, a fixed text-cell population, checked output transfer and separate-grader source. Source work covers complete table-bearing PostgreSQL 18.7 publication units. The original document split is preserved. Native rendering, image isolation, visual inspection, control measurements and platform baselines remain pending.

### 2026-12-05

The collector records a completed transfer with a separate list of refused documents. The grader now requires that completed-transfer status before scoring any document. The focused handoff checks reproduced two false zeros on build 5, one with intact answer bytes and one with changed bytes. On build 6 both cases left the score files absent. A correct document paired with a refused document retained one of two eligible cells in both builds. Native transfer and separate-image baseline checks are still pending.

The reference entry reconstructs its own page maps by annotating the public edition HTML and matching its reprint to the delivered frames, pixels and visible words. It copies text and source-supported headers from the public catalogue and writes the same submission format as the reader expects. The source is available and unvalidated. Native whole-edition agreement and separate-container reference scoring remain pending.

Seven isolated checks passed on Python 3.12, covering inline token ownership, distinct page occurrences, equivalent nonoverlapping regions, rejected mismatches and placement of the reference beside the separate agent and grader contexts. The renderer and rasterizer were replaced with fixtures for these checks.

### 2026-12-05 — visible-token coverage

The reference now checks that each visible token marked in the public HTML is matched somewhere in the reprinted document. A missing whole-word link can leave the cell with some valid boxes, so cell coverage alone was insufficient. The synthetic case reproduced that failure and the correction refused the incomplete map. The checks also preserved a cell continued across pages and an independently repeated header. Eight isolated checks passed. Native reference validation is still pending.

### 2026-12-05 — matching visible glyphs

The page reference now compares the glyph text behind each marker with that token’s visible public HTML text. Seeing a marker identifier alone could admit a link over the wrong word. The isolated checks reject that case, keep the same clickable pixels for overlapping records of one link, and preserve wrapped tokens and repeated printed headings. Eleven synthetic checks passed. Native edition agreement is still pending.

### 2026-12-05 — maintained source integration

Integrated the 15 maintained customer files from build 9 and the two public-input reference files, with the reference entry under `solution/`. The candidate brief, score formula, fixed population and failure handling are unchanged. The source now explicitly sets `[environment].build_timeout_sec = 600` and documents reward aggregation, release prerequisites and unassessed boundaries. This is a source update, not a runnable release or a difficulty result.

Publication-only lint edits sort imports, replace five unshadowed keyword-only `dict()` constructions with literals, give rectangle coordinates descriptive names, and replace the lazy limits lambda with a typed, documented function in the same entry block. The grader keeps its existing `ValueError` for invalid trusted protocol data, with a targeted lint annotation explaining that choice. Comparison against build 9 after these explicit syntax normalizations found no other AST change in the nine Python files.

Checks performed: exact membership of the 17 maintained files; Python 3.12 syntax compilation in memory without importing the task; a parsed TOML comparison showing only the added environment build allowance; `sh -n` on both shell entries; and Ruff 0.17.6 `check --no-cache` plus `format --check --no-cache` on all nine Python files. These checks passed. The earlier cached Ruff 0.15.13 check and the first pinned-version check exposed the inherited style issues recorded above. No renderer, OCR engine, candidate, grader, container, model or hosted trial ran for this integration.

The independent source review `accessible-table-build9-reference-glyphs-independent-astra-20261205.md` (SHA-256 `e75b838efeb493a44a10dfad91bd1b519482e91ffb579ae67e5cb62955a4038b`) accepted the glyph correction within its synthetic scope. The separate handoff review `accessible-table-build6-handoff-status-independent-sol-20261205.md` covers the completed-transfer distinction described above. Those reviews do not establish native reference coverage or container isolation.

A release assembly must bind this maintained checkout, including its current metadata and source changes. Reusing the earlier sealed assembly script unchanged would read its older customer snapshot. Complete edition rendering and visual inspection, exact-source agent and separate-grader image builds, native account cleanup and transfer, lawful full-edition controls, and two oracle plus two nop hosted trials remain pending. No model score, useful engineering headroom or task admission is claimed.

### 2026-12-06 — current scope closed

A permitted color-only reprint associated all 152 cell words with the 66 eligible
cells in a cached 26-page chapter. Independent review checked the emitted word
rectangles and public text/header matches. The natural and colored prints aligned
on all 55,844 visible glyphs. Public HTML and catalogues also reproduced the
color-marked input for every document in the 34-document edition.

The chapter contains only two tables and covers about 0.53% of the held cell
population. Four page canvas dimensions were directly observed and 22 were
inferred. The diagnostic reused a cached print and did not run the complete
private grader. A separate full-render attempt stopped on an annotation-induced
pixel mismatch in the truth-building path. These limits preclude a whole-edition
score or measured model-difficulty claim.

Three independent model reviews recommended closing further hard-task
development under the current contract. No fair difficulty increase with
substantial independent useful work was supported. The earlier complete-held
shortcut condition remains unmeasured; this is an allocation decision. Runtime,
source history and all previous evidence are preserved. Only this README changes
for closure; none of the release obligations above is represented as completed.
