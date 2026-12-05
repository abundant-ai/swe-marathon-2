# Knowledge work assistant

Orange is a static task in which a coding agent builds an assistant for a software
company's messages, meetings, documents, tickets, and customer records. This
version uses [Onyx EnterpriseRAG-Bench](https://github.com/onyx-dot-app/EnterpriseRAG-Bench)
for its corpus and answer evaluation. The user-simulation task is separate and
has not changed.

Use the existing [swe-marathon-2 collection](https://www.oddish.app/orgs/abundant/experiments/6d33bbbd)
(`6d33bbbd`) in Oddish. Do not use the duplicate `swe-marathon2` (`55e968cf`).
Older development-log entries retain their original experiment links as history.

## Data and public examples

Both the corpus and evaluator are pinned to Git revision
`d36685e273713975ee20299bbf1ab64165575b3c`.

| Input | Count | Location in the task |
| --- | ---: | --- |
| Upstream source records | 511,962 | Author's pinned checkout |
| Full normalized source records | 511,958 | Author-only `experiment/corpus-selection/full/` |
| Evaluation records | 50,000 | `tests/private/corpus.json` |
| Development records | 2,000 (4% of evaluation) | `environment/data/corpus.json` |
| Public questions and references | 50 | `environment/resources/examples/` |
| Held-out questions | 500 (450 original + 50 new) | `tests/private/cases.json` |

Four upstream document IDs each identify two different records. Preparation
combines each pair under its original ID, preserving both titles and complete
bodies with source labels. The full normalized source remains in the author cache;
the selected runtime corpora preserve original IDs, titles, and complete bodies.
The private manifest records source collisions, release counts, and content hashes.
All 722 documents referenced by the original 500 questions remain in evaluation.
The revised private questions increase the combined reference set to 805 records;
the other 49,195 records remain distractors relative to those annotations.
The corpus itself has not changed. Development contains its 87
referenced documents and 1,913 screened distractors, and is a subset of evaluation.

The public set is stratified across the eight question categories with explicit
evidence IDs: 19 basic, 14 semantic, four intra-document reasoning, four
project-related, three constrained, and two each for conflicting information,
completeness, and miscellaneous questions. All 87 supporting records are included
in the sample. The question split still uses seed `20261112`; corpus selection
now follows semantic rankings and recorded screening decisions, not random fill.
The public distractors are mined for public questions, while excluding all 722
annotated evidence IDs from the distractor pool. Private-only evidence is not
added to the development sample.

The original 450 held-out questions include the remaining examples from those categories,
all ten high-level questions, and all twenty information-not-found questions.
References and answer facts are kept verbatim. These are publicly released
upstream questions held out from the candidate container, not newly private or
contamination-proof questions. The public and private question IDs are disjoint;
the evaluation corpus includes the development records. The ten high-level and
twenty information-not-found questions still lack annotated evidence IDs. Their
references are unchanged, but corpus-wide answerability after subsetting needs
separate review; preserving the 722 IDs alone cannot establish it.

### Private dependent-retrieval extension

The current local revision is [dependent-retrieval-v4](experiment/difficult-questions-v4/frozen/cases.json).
Each question asks for a workplace decision or result. The median question is 40.5
words and the median rubric has six facts, compared with 92 words and 41 facts in
v3. Each of the 50 revised questions retains its earlier evidence graph and
necessary source IDs. Solver scores below belong to earlier revisions. Difficulty
on v4 has yet to be measured.

The frozen extension adds ten questions in each of five families: dependent
evidence chains, branching decisions, temporal/version reconciliation, bounded
aggregation and joins, and remediation/outcome verification. Another two slots
per family are reserved for author calibration and never enter the scored set.
All 60 slots were assigned before solver testing. The 50 private questions were
chosen through source-quality review, without using solver scores.

Each new question has at least four necessary originals and three supported
evidence transitions. The author ledger retains exact quotations for every
reference fact, source hashes, calculations, necessity explanations, rejected
drafts, and independent source reviews (Sol High for v3, Sol Medium for v4). These are model reviews, not
human adjudications. Two inconsistent conflict flags were re-reviewed with a
clarified distinction between an ambiguous answer and an answer that accurately
reports conflicting sources; the unchanged drafts and both reviews are retained.

The v3 scored extension uses 141 distinct originals, four of which occur in the
unchanged development sample. No extension question has its entire annotated
evidence set in that sample. The frozen files and ledger are under
`experiment/difficult-questions-v3/frozen/`; only question/reference records and
their manifest enter protected runtime inputs. The original gold records remain
byte-equivalent under the release's canonical JSON encoding.

The completed comparison uses the existing oracle and saved Opus trial 100
implementation, with only runtime compatibility changes. On the frozen 50
questions they scored 54.09 and 67.93 out of 100, respectively. No single-round
solver baseline was used. Broader source review identified six cases needing
reference correction or scope clarification. Those corrections are now frozen
as `dependent-retrieval-v3`, with the [before/after ledger and source reviews](experiment/difficult-questions-v3/README.md).
The [completed v3 comparison](experiment/broker-revision-v3/report.md) scores
**56.16 for the oracle and 69.55 for Opus**, using six declared replacements and
44 retained outcomes per implementation. Three changed questions received fresh
answers; three reference-only corrections reuse saved answers. There were no
final API exclusions or citation-validity failures. Both means are below the
70-point design target, but Opus's 0.45-point margin is small relative to the
observed judge variation. This is not a fresh all-50 or all-500 evaluation, and
no new Oddish review or upload has occurred. Previous frozen cases and results
remain unchanged. The [v2 report](experiment/broker-comparison/report.md) and
[its release hold](experiment/difficult-questions-v2/post-solver-validation.json)
remain as history.

### Hard-distractor selection

The author pipeline in `scripts/corpus_selection/` first retrieves a broad BM25
pool from the full normalized corpus for each question. It selects a 500-token
window from each candidate, embeds it with `text-embedding-3-small`, and ranks
question/chunk pairs by cosine similarity. Round-robin selection across questions
prevents a few frequent topics from filling the corpus. This is hard-negative
mining within a lexical candidate pool, not an exhaustive ranking of every chunk.
The author embedding model does not change the Jina service available to the agent.

Before semantic screening, the pipeline excludes annotated evidence, duplicate
evidence bodies, and verbatim answer facts found across the question set. A
PydanticAI screen then reads the complete original document against its primary
question and the two nearest other questions to the selected chunk. It excludes
partial answer support, alternate valid evidence, and uncertain decisions. A
negative must remain closely related to its primary question; unrelated records
cannot fill the quota. Previously answer-bearing or uncertain records cannot
reenter under a different question. Conflicting values for the same requested
fact are rejected rather than treated as clean negatives. Exhausted output
repairs exclude the affected batch and leave a separate failure record; they
never turn malformed output into an admission. No records are rewritten to
manufacture negatives.

Author review can override a permissive model decision through
`scripts/corpus_selection/reviewed_exclusions.json`. Each exclusion records the
source and question hashes, exact supporting quotations, and the reason for
removal. Preparation validates that evidence and rejects any selection containing
an excluded record. Gold answers remain unchanged.

The policy, prompt, raw decisions, source fingerprints and per-document similarity
scores remain author-only. Both corpus sizes are exact, and generation fails if
the screened pool is too small. This screening is model-based and limited to the
assessed questions; it does not prove answer absence for every document against
all 500 questions. Candidate answers using valid unannotated evidence
continue to be assessed by the existing source-aware Onyx judges.

The selected evaluation JSON is 302 MB, compared with 2.59 GB for the complete
normalized source: an 8.56-fold reduction in raw bytes. It retains all nine source
channels. A diagnostic using fixed full-corpus BM25 rankings compared this
selection with a seeded 50,000-document random control that retained the same
evidence and public sample. Across the 420 held-out questions with annotated
evidence, mean evidence Recall@50 was 84.83% for the screened corpus and 90.15%
for the random control; the fraction retrieving any evidence was 86.90% versus
91.43%. This supports the choice of harder distractors within that ranking.
It does not measure answer quality: the diagnostic does not recompute BM25 IDF
for either subset, and the live oracle evaluation remains separate. See
[the comparison](experiment/corpus-selection/hardness-comparison.json).

Candidates discover the example files through `/opt/resources/README.md` and
`resources.json`. `questions.json` uses the existing integer-ID CLI input format;
`references.json` joins by that ID and supplies `question`, `reference_answer`,
`expected_facts`, and `supporting_doc_ids`. The text and document IDs are verbatim;
the source question ID, question category, and source field names are omitted so
the file does not name the dataset. The unchanged source records for these 50
examples are in the author-only `scripts/public_cases.json`, which the selection,
audit, and freeze scripts read. `/data` still contains only `corpus.json`.
Candidate instructions describe the work and available sample, without
explaining private evaluation.

## Evaluation adapter

The public Pydantic function models, CLI, Chroma sidecar, local Jina GPU runtime,
and Oddish credential aliases remain in place. Accuracy still starts in a fresh
verifier container, copies the submitted `/app`, and forces full private ingestion
with `orange ingest --refresh`. Answers are produced exclusively through the
CLI, with 50 question processes and 20 minutes per question. The deadline
starts when each question's CLI process launches, excludes queue wait and
judging, and includes all searches and retries. The verifier terminates the
process group on timeout and rejects late answers. No tool-call count is imposed.
The verifier has a 36-hour overall timeout and a four-hour ingestion budget. The selected
corrected 50,000-document corpus took 31m 05s to ingest on an A100, producing
180,116 chunks.

Candidate and NOP runs always use that ingestion path. The explicit cached-oracle
profile described below restores the author's validated index for the oracle's
accuracy check; it retains the functional checks, including CLI ingestion tests.

Each validated CLI answer enters judging as soon as its process returns, even
when earlier questions are still running. Generation and judging have separate
50-question limits; the judge also retains its 50-request model limit. The
verifier checkpoints answers and judgments after each completion and records
their timestamps. Missing or malformed answers still receive their own zero;
each question has an initial CLI attempt and up to three retries within its
original 20-minute deadline. Confirmed API failures that exhaust those attempts
are recorded separately and excluded from the score denominator. Candidate
stderr alone cannot establish an API failure. If fewer than 95% of the
questions are scored, the run fails as an evaluation error. An unaccounted question or unrelated
infrastructure error that prevents evaluation still invalidates the run.

The protected runtime dispatches `CLI → broker → generate worker → broker →
retrieve worker`. The CLI also routes ingestion through the broker. The broker
uses a fixed, root-owned Python interpreter and records dispatches and completions
outside candidate-writable storage. A generation session must complete at least
one retrieval. This proves that the operation ran in that session; it does not
prove how the model used its returned evidence.

Generation, indexing, and CLI processes have different Linux identities. Landlock
limits filesystem access, seccomp prevents namespace and process-group escapes,
and IPv4/IPv6 owner rules restrict network destinations. Generation can reach its
Terra-only gateway but cannot open the index, raw corpus, or Chroma endpoint.
Indexing workers can access Chroma, Jina, and `/app/state`; they receive no model
provider key. Question capabilities are bound to the worker identity and expire
with their parent command. Replayed requests are rejected. Completed CLI output
is captured once by the verifier and matched against broker-produced answers.
Submitted stdout is never evidence of a completed retrieval.

Both development and evaluation require these kernel facilities and `NET_ADMIN`.
Startup fails before submitted code runs if the host cannot enforce them. A fresh
Modal CPU VM has passed the live isolation checks. The author validation topology
uses a separate GPU service because Modal's GPU sandbox did not support the
required Landlock boundary. This does not establish that the current packaged
Harbor/Thunder environment supports the new runtime; that deployment check is
still required before release. Modal's current [runtime documentation](https://modal.com/docs/guide/sandbox-resources)
confirms that GPU sandboxes require gVisor, so the tested CPU-VM/GPU-service
topology must not be described as a verified single-container Modal deployment.

Oddish currently injects a development provider key into the coding-agent
container. The broker does not forward it to submitted handlers, but task-local
files cannot conceal an inherited key from the development shell. Fresh evaluation
blocks direct provider access even if a submission copied a development key.

The public SDK preserves the function signatures and Pydantic fields, including
additional fields. Interface checks accept assignment and Python `type` aliases,
`Annotated` fields, supported `Literal` imports, and locally resolvable model
inheritance. The old in-process probe remains only for controlled local fixtures;
production requires broker dispatches.

An answer has no limit on how many citations it holds, and answer and
quotation length are not limited. An answer whose text and cited documents do
not fit in one judge request fails only its question. The verifier sets no input ceiling of its own (the 200,000-token
ceiling was removed on 2026-12-01). Only a prompt the judge model itself refuses
as larger than its context window scores zero for that question. Full originals
are retained without truncation. The configured output allowance is 32,768 tokens.
The author-only Codex transport rejects excess output after completion because
that endpoint does not support a server-side `max_output_tokens` setting; ordinary
Oddish/OpenAI deployment compatibility remains a separate release check.

`tests/verifier/onyx/vendor/scoring.py` contains these upstream functions with
**unchanged definitions**:

- `strip_answer_citations` and its DSID cleanup helper;
- `evaluate_answer_correctness` and `validate_single_fact`;
- `score_answer`, `compute_stats_for_group`, document-ID deduplication, and JSON extraction.

The original prompt file is retained unchanged for provenance. `vendor_onyx.py` regenerates the
excerpts from pinned Git objects and records source locations and SHA-256 hashes.
The adapter replaces the rendered correctness and fact requests with versioned,
source-aware prompts in `tests/verifier/onyx/`. The scoring functions still receive
their expected yes/no decisions. The original MIT
copyright and permission notice are retained in `vendor/UPSTREAM.md`.

The wrapper follows upstream's **fixed-gold `--no-correction` path**. It does not
run the optional three-judge document correction or rewrite gold answers during
a trial. It maps Orange's integer question IDs back to upstream string IDs and
maps citation document IDs to upstream `document_ids`. Consequently, document
recall describes cited IDs, not every document the agent retrieved.

Judging uses direct PydanticAI calls to the Anthropic Messages API with
**Claude Sonnet 5.5 (`claude-sonnet-5-5`), high effort** and adaptive thinking,
through Oddish's `ORANGE_JUDGE_API_KEY=${ANTHROPIC_API_KEY}` alias. The judge is a
different model family from the assistant under test, which stays on GPT-6.1
Terra. Correctness has a strict decision schema with `reason`, `aligned`,
candidate quotations, source evidence, additional-claim assessments, and
reference-conflict flags. It receives the question, the fixed reference, and the
full originals for the gold and candidate-cited document IDs. Original bodies
come from the trusted corpus, never the candidate's citation text. Each fact
judge returns `reason` and `verdict`; it sees only the question, the candidate
answer and one statement, with no reference and no documents, and its verdict is
rendered back to upstream's expected text. Quotations in a correctness reply are
kept for reading the decision and are not checked against the inputs. Citation
stripping retains its original text output.
Every judgment is a single model request with no tools and no earlier turns.
Each request gets one attempt plus up to three retries for API or
structured-output failure, and a retry resends the same prompt unchanged. When
the judge declines a request, or fails every attempt, the same prompt goes to a
fallback judge, **Gemini 4 Argon (`gemini-4-argon`) at high thinking**, through
`ORANGE_JUDGE_FALLBACK_API_KEY=${GEMINI_API_KEY}`, with its own attempts. A
refusal is not retried. A rejected judge credential stops the evaluation
instead of moving every call to the fallback. Each saved call names the model
that served it, and the report counts `fallback_judged_questions`. The
transport owns these retries; SDK and upstream retry loops cannot multiply them. There are 50 concurrent question pipelines and
a separate 50-request model limit.
The per-request timeout comes from `ORANGE_JUDGE_REQUEST_TIMEOUT_SEC=600` in
verifier configuration.
No coding-agent harness wraps these calls. The evaluator is versioned as
`onyx-derived-source-context-v4`. The arithmetic is unchanged, but the prompts,
judge model, structured transport, and extended 500-question private set
differ from the published GPT-5.4 Medium, 500-question configuration. Results
are therefore not directly leaderboard-equivalent. Reports retain prompt and
schema hashes, system roles, source hashes, and the complete raw decisions.

The verifier output directory holds everything needed to read a run:
`generation.json` has every answer the assistant returned, with its citations;
`judge-calls.jsonl` has one line per judge call with the prompt, each attempt's
raw reply (including the reasoning summary) or error, and the parsed decision,
for failed calls as well as accepted ones; `judgments.json` has the per-question
result; `judge-traces.jsonl` has the unscrubbed spans.

Reference/source discrepancies are recorded for offline adjudication in
`scripts/gold_review.json`. No gold answers or facts have been changed. Any future
correction must preserve the original and replacement text, exact source evidence,
rationale, reviewer, and dataset revision. Judges do not rewrite gold during a
trial, and unresolved reference errors remain a limitation of the scored release.

## Reward formula

The reward combines answer correctness and fact completeness, then applies the
interface gate and the development-record factor. For each scorable question i:

- `C_i` is 1 when the holistic correctness judge accepts the answer, otherwise 0.
- `F_i` is the percentage of required answer facts accepted by the fact judges.
  Onyx rounds this percentage to two decimal places. For a nonempty answer with
  no listed facts, it uses 100% completeness.

Citations do not enter the reward for now. Citation IDs and quotations are not
checked, there is no limit on how many an answer may hold, and an answer without
citations is scored on its text. The validity check and the two size limits that
were here until 2026-11-30 may return.

Quotations do not have to be exact copies of the source anywhere in the task.
The brief describes `Passage.quote` as "Supporting text from the document's
title or content." The functional retrieval checks require each returned passage
to name a real document and carry nonempty text, and require the reviewed
supporting document among the passages for each query. They do not compare
quotation text with the source.

Let `S` contain questions remaining after exhausted, confirmed API or judge-output
failures are excluded, and let `N = len(S)`. All 15 functional checks are
interface checks (CLI, storage, retrieval, declared interfaces): let `K` be 1 if
every one of them passes, otherwise 0.
For `N > 0`:

```text
question_percent_i = C_i * F_i
Onyx overall = round(sum(question_percent_i for i in S) / N, 2)
raw_onyx_reward = Onyx overall / 100
Harbor reward = K * raw_onyx_reward
```

A failed functional check sets the reward to 0. Until 2026-12-05, two additional
development-record checks (`development_artifacts` and `progress_file`) applied
a 10% discount factor `(0.9 + 0.1 * R)`; both checks and the `Progress updates`
brief section have been removed.

The reward is the raw dataset score. Questions left out because both judges
failed do not lower the mean, and the report gives `coverage_percent` so the
count is visible. At least 95% of the questions must be scored
(`ORANGE_EVAL_MIN_COVERAGE_PERCENT`). Below that the run could not be
evaluated: the verifier exits with an evaluation error and writes no reward,
so the solver is not given a zero for an API outage. Missing, empty, timed-out, or
malformed answer instances also contribute zero and remain in the denominator.
A malformed instance does not erase other
valid answers. Exhausted provider or structured-output failures are excluded;
the report preserves the assigned 500-question count, scored count, excluded
question IDs, and reasons. Compare scores together
with these counts: runs over different surviving subsets are not equivalent.

The 95% minimum from 2026-11-29 forced the reward to zero. It was removed on
2026-11-30 and came back on 2026-12-01 as an evaluation error instead. The verifier no longer caps the size of a
correctness prompt. If the judge model itself refuses a prompt as larger than
its context window, that question scores zero.

Each scored question has equal weight. With all 500 questions scored, the new
50-question pack contributes 10% of the mean. Reports also separate the original
450, the new 50, and each new family, including assigned, scored, and excluded
counts. If API exclusions change those counts, they also change the surviving
groups' share of the combined mean. Difficulty comparisons use raw quality;
contract failures cannot be presented as evidence that retrieval became harder.

There is no citation-quality score or weighted contract component. Document
recall and extra-document counts are diagnostics only; neither changes the
reward. The report retains native metrics, raw model outputs, model
configuration, source revision, function hashes, and question-level failures.

The two substantive judges assess correctness and required facts; citation
stripping only removes markers.

## Design and verification coverage

The task tests ingestion, persistent search, and iterative answer generation
across nine enterprise sources. A plausible solution batches embeddings, stores
originals and chunks in Chroma, keeps a local lexical index, combines keyword and
semantic results, and uses repeated retrieval to resolve gaps or contradictions.
The existing oracle follows that approach. Whether its question deadline and
current chunking perform well on this larger corpus is still unmeasured.

The original gold answers and facts come directly from the pinned Onyx release
and remain unchanged. An author source audit records possible discrepancies
without applying corrections. The extension has a separate source-review ledger.
The public examples expose the same kind
of facts for development without revealing the held-out questions. Native scoring
measures alignment and fact coverage. The separately reported registry checks
Pydantic fields and descriptions, function and CLI routing, retrieval methods,
refresh and duplicate semantics, persisted document hashes,
JSON inputs/outputs, the CLI structure (`cli.py` runs on its own and `orange`
launches it), saved development artifacts, and the development progress file. Artifact checks require the
layout the brief publishes: a nonempty `/app/dev/PROGRESS.MD` and at least one
version folder holding `corpus.json`, `questions.json`, `answers.json`, and
`report.md` with the published record keys. They establish presence and basic
structure; they do not establish authorship, reference correctness, or execution
of the reported experiment.
The accuracy runner enforces each question's wall-clock deadline outside the
submitted Python process; it does not inject a retrieval-count startup hook.

## Hackability assessment

| Finding and impact | Boundary and evidence | Mitigation, residual risk, next validation |
| --- | --- | --- |
| Public benchmark answers could be memorized, yielding credit without retrieval. | The question set is a public release, even though 450 questions are absent from the development image. | Keep questions out of candidate files and block public internet access. Model pretraining contamination remains possible; run a no-retrieval baseline before claiming retrieval difficulty. |
| Answers could receive high reward despite functional defects. | The 15 interface checks gate published reward to zero; the two development-record checks lower it by at most a tenth; raw Onyx quality is retained separately. Dispatch evidence comes from the protected broker. | Controlled tests cover passed, failed, and skipped contracts. Completed retrieval proves the operation occurred, not that the model used its evidence correctly. |
| Candidate prose could manipulate the model judges. | Prompts show submitted values inside fenced blocks that no value can close, and separate the system role from data. Strict schemas constrain outputs, not semantic obedience. | Record raw decisions and calibrate injection controls. This risk is not established as solved. |
| Candidate code could seek private references, credentials, or reward files. | Separate verifier image, root-owned tests/logs, distinct worker identities, filesystem restrictions, and per-role network rules. | A fresh Linux VM rejected the tested read, network, replay, and impersonation attacks. Revalidate enforcement on the deployed backend before a full run. |
| Citations do not affect answer reward. | Since 2026-11-30 the per-question check of cited IDs and quotations is off, so unknown IDs, invented quotations and missing citations cost nothing. Native overall measures correctness and fact coverage only. | Do not label this score a citation-quality measure. Restoring a validity check, or adding a semantic support check, remains separate work. |
| Provider failures could be mistaken for wrong answers. | Trusted gateway/transport evidence separates exhausted API failures from candidate crashes. Question and judge retries are bounded, and a second provider judges what the first cannot. | Exclude confirmed failures, retain candidate zeros, report coverage, and fail the run with no reward when under 95% of questions are scored. An answer that makes both judges fail is dropped from the mean instead of scoring zero, so a solver can shed at most 5% of questions that way; watch `coverage_percent`. |
| A submitted interpreter or stdout could fabricate observations. | The reproduced fake-interpreter exploit is now rejected by the fixed interpreter and root-owned broker. Fresh Linux tests also rejected stdout forgery, CLI bypass, replay, and cross-worker capabilities. | Mitigated in the tested VM. Repeat on the actual Harbor backend; a completed retrieval does not prove semantic use of evidence. |
| Citations can expand into oversized judge inputs. | There is no citation limit since 2026-11-30. The verifier sets no input ceiling since 2026-12-01; a prompt the judge model refuses for its size scores zero for that question. | Boundary tests cover early rejection and deduplication. Reference-citation coverage auditing and provider capacity validation remain release requirements. |

The 2026-11-25 live calibration used two source-reviewed private questions,
six answer variants, and three repetitions: 36 assessments in total. Holistic
correctness matched all 36 labels; individual facts matched 66 of 72 labels.
Correct, partial, wrong, supported-extra, and injection controls matched their
expectations. For one unverified-extra variant, all three repetitions marked
both otherwise-correct facts false. The upstream fact prompt prohibits
hallucinations but received no source documents to verify additions. This is the
baseline for the source-aware revision described in the development log. These
small controls establish basic behavior, not broad calibration accuracy.

Both required judge span names were exported and observed in the authenticated
[Logfire project](https://logfire-us.pydantic.dev/abundant/swe-marathon-2).
The verifier writes OTLP spans to its private `judge-traces.jsonl` artifact;
`scripts/export_judge_traces.py` exports them from the trusted author machine
after collection. The task needs no Logfire token or additional network endpoint.
The calibration report, raw outputs, and trace-validation record are in
`experiment/onyx-calibration-solhigh-20261125/`.

## Oracle configuration

The oracle uses LangChain's token-counted recursive splitter with `cl100k_base`,
a 500-token limit, and a target overlap of 50 tokens. Splitting preserves exact
Unicode passages. Both images contain the tokenizer vocabulary for offline use.
Hybrid retrieval combines BM25 and embedding rankings with RRF k=50 and returns
at most 20 passages per call. GPT-6.1 Terra, with medium reasoning, performs the
iterative search. Generation and judging each support 50 simultaneous questions;
judge model requests have a separate global limit of 50.

An earlier 2,000-record sample produced 10,188 chunks with these settings.
Extrapolating to the original 511,958-record corpus gave an estimate of 11.9 GiB
of raw original-plus-chunk vectors before index and database overhead. That
estimate does not describe the new screened subset. Each environment retains
64 GiB memory and 128 GiB disk; Compose gives Chroma a 32 GiB service limit,
while native Modal sidecars share the main sandbox's resource allocation.

For large source uploads, `scripts/upload_oddish.py` can relay a CLI-prepared
archive through the existing Modal `testing` environment. The author machine
initializes and completes the Oddish upload; the relay receives only its scoped,
short-lived storage URL. This avoids long uploads from the local connection and
does not change Oddish's code or the task's execution backend.

## Prepare and validate

Run author commands from the repository root using its uv environment:

```sh
uv sync --frozen
TASK=tasks/static/ai_research/harness_optimization/orange
git clone https://github.com/onyx-dot-app/EnterpriseRAG-Bench.git "$TASK/experiment/onyx-upstream"
git -C "$TASK/experiment/onyx-upstream" checkout d36685e273713975ee20299bbf1ab64165575b3c
uv run --frozen python "$TASK/scripts/vendor_onyx.py" --onyx "$TASK/experiment/onyx-upstream"
uv run --frozen python "$TASK/scripts/prepare_data.py" --onyx "$TASK/experiment/onyx-upstream"
# OPENAI_API_KEY is supplied through the local environment; never put it in a bundle.
PYTHONPATH="$TASK/scripts" uv run --frozen python -m corpus_selection.calibrate
PYTHONPATH="$TASK/scripts" uv run --frozen python -m corpus_selection.select
uv run --frozen python "$TASK/scripts/prepare_data.py" --onyx "$TASK/experiment/onyx-upstream" --selection "$TASK/experiment/corpus-selection/selection.json"
uv run --frozen pytest "$TASK/checks"
uv run --frozen python "$TASK/scripts/package_step.py"
```

Source normalization needs no model credentials. Hard-negative mining and
screening require the author API credential and are resumable through the local
SQLite cache. The pinned upstream checkout supplies the original questions;
no unpublished rubric file is required. A completed, calibrated selection plan
is required to install the runtime corpora. Their SQLite byte-offset index only
supports trusted source lookup; it contains no retrieval embeddings. The submitted
application must still ingest the selected raw corpus into its own Chroma index
through the CLI. The source JSON, offset index, cases, sample,
and public references are hashed. The packager includes all runtime inputs and
both isolated GPU build contexts, while excluding author tools and experiments.

The oracle still uses the public Orange interface and generic corpus format.
Its local functional checks use controlled model responses; the latest fresh
Modal development run also passed all 16 checks with real model and embedding
calls. The original 450-question run scored 84.10/100 raw Onyx quality after
recovering 45 exhausted judgments through the repaired structured-output retry
path. All 450 questions were scored, with no generation failures or API exclusions.
The new frozen extension and revised judge calibration are assessed separately.
Old HERB rubric, calibration, and citation-scoring code has been retired from
the active task.

## Cached oracle runs

### Oddish package and launch profiles

The standard verifier supports an oracle-only cache through
`ORANGE_EVAL_ORACLE_CACHE`. It defaults to `0` in `task.toml`. Only the trusted
oracle launch profile sets it to `1`; application files cannot enable it.
The verifier checks the corpus, archive hashes, and exact oracle application
files before restoring anything. It requires empty local state and an empty
Chroma service, copies the saved vectors through Chroma's normal HTTP API, and
restores the paired SQLite database. It makes no embedding calls during restore.
Oversized write batches are split without changing the service's request limit.

Prepare the optional cache package from the repository root:

```sh
TASK=tasks/static/ai_research/harness_optimization/orange
uv run --frozen python "$TASK/scripts/package_step.py" \
  --output "$TASK/experiment/oddish-cache-integration/release" \
  --oracle-cache "$TASK/experiment/cached-oracle/caches/567f6c12abd4f9f98a315dbc9c407f25cbfd2741c1d59b5886e503595831ec49"
```

The generated package contains about 3.22 GB of files. Cache archives belong
only to the protected verifier image; the candidate image receives none.
Omitting `--oracle-cache` produces the ordinary package without snapshots.
After upload, run the pinned task version with separate profiles:
`scripts/oddish/nop.yaml` for the uncached NOP and
`scripts/oddish/oracle-cached.yaml` for the cached oracle. Both target collection
`6d33bbbd` on Thunder A100, using the existing Harbor revision with protected
artifact collection. These profiles need no Oddish or Harbor code changes.

Both profiles retain the production verifier registry. The oracle still generates
and judges all 450 answers anew; only full-corpus ingestion is skipped for its
accuracy check. Candidates always ingest from scratch. Model credentials come
from Oddish's `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` injection and task aliases.
Generation remains GPT-6.1 Terra; judging uses Claude Sonnet 5.5 at high effort. No local model key is
included in the package or launch profiles.

This HTTP restore differs from the physical-snapshot author runner below: it
rebuilds Chroma's search index from saved vectors. Its startup time must be measured
separately. See the [integration report](experiment/oddish-cache-integration/report.md)
for current checks and timings. No new Oddish run has been launched for this change.

### Local physical-snapshot runner

`scripts/run_cached_oracle.py` builds a private oracle cache from a prepared task
bundle. It runs the oracle's actual CLI with `--refresh`, checkpoints SQLite,
stops the Chroma server cleanly, and saves both indexes together. The manifest
hashes each archive and records the corpus, indexing code, chunking settings,
embedding implementation, and dependency locks. A mismatch prevents reuse.

The controller then starts a fresh A100 container and a fresh Chroma sidecar with
those snapshots. It checks the restored document and chunk counts and SQLite
integrity before running all 450 held-out questions through the normal CLI and
Onyx judging pipeline. Fifty questions can generate concurrently, and each answer
enters judging when it returns. Answers and judgments remain newly generated on
every run; the cache contains only documents and indexes.

This is an author-only answer-quality measurement. It skips ingestion timing and
the functional registry during the scored phase. Candidate evaluation still
starts with an empty database and performs the submitted CLI's full refresh
ingestion. The normal packager excludes the cache entry point and snapshots.
Keep the oracle cache private; it contains the full evaluation corpus.

After preparing the local native Modal adapter and a runtime bundle, run from the
repository root:

```sh
TASK=tasks/static/ai_research/harness_optimization/orange
MODAL_ENVIRONMENT=testing PYTHONPATH="$TASK/experiment/harbor-modal-sidecars/src" \
  uv run --frozen --with-requirements "$TASK/scripts/harbor_modal/test-requirements.txt" \
  python "$TASK/scripts/run_cached_oracle.py" \
  --task /absolute/path/to/prepared/bundle \
  --output "$TASK/experiment/cached-oracle" \
  --gpu A100-80GB
```

The controller loads `OPENAI_API_KEY` from the ignored project `.env`, checks model
access, and supplies it at runtime. Credentials are never included in an image or
snapshot. Reusing the same output directory reuses a matching completed cache;
changing the indexing inputs builds a new one. Image contexts are also checked
for changes. Runtime oracle policy is uploaded after startup, so changing retry
settings does not rebuild the index or images. Logs are collected before the
containers are stopped, including when evaluation fails.

## Development log

### 2026-12-05 — entry-point stand-in shebang (F3) and broker outage/retry attribution (F4)

Fixed two findings from the `a049feed` source audit:

- **Entry-point shebang (`F3`):** Prepended `#!/usr/bin/env python3` to `entry_stand_in()` in `tests/verifier/checks/test_cli.py` so valid `/app/orange` launchers that symlink to or directly `exec` `/app/cli.py` pass `cli_entry_point`. Added regression tests in `checks/test_cli_structure.py` for both launcher shapes.
- **Broker drain race and recovered retries (`F4`):** Added root-session dispatch tracking (`in_flight` + `threading.Condition`) in `environment/broker/orange_broker/sessions.py` and wired `Broker.command()` / `Broker.dispatch()` in `service.py` to drain in-flight dispatches after revoking `session.active`. Updated `ApplicationClient.run()` in `tests/verifier/application/client.py` to inspect `session.events` only after `Broker.command()` exits and to return successful (`code == 0`) results when an earlier transient provider failure was recovered by a later completed dispatch. Added `CommandTimeout(CandidateFailure)` in `tests/verifier/contracts.py` (raised on timeout in `process.py`) so `generate_question()` in `generation.py` preserves a prior confirmed `api_failure` across a follow-up timeout instead of blaming the candidate. Added unit tests in `checks/test_retry_policy.py`.

- **Retrieval top-k check (`F2`, partial):** Updated `tests/verifier/checks/test_retrieval.py` to reorder the 20-document fixture deterministically with targets in the middle (`ordered_corpus`) and require the supporting document within `TOP_K = 5` passages, blocking unranked full-corpus dumps without imposing an arbitrary passage-count ceiling. Updated `checks/fixtures/main.py` to rank by lexical overlap and added unit tests in `checks/test_multihop.py`.
- **Candidate prose tightening:** Reframed `instruction.md` and `environment/resources/README.md` around real production archives instead of "sample" / "1% of the iceberg" framing, removed the `as user candidate` wording and stale `/app/dev` line from `environment/resources/README.md`, and trimmed duplicate contract phrasing.

Validation: Ruff check/format passed on all modified files; non-Chroma unit checks passed (`test_cli_structure.py`, `test_retry_policy.py` F4 tests, `test_multihop.py`, `test_solver_visible.py`, `test_review_fixes.py`). Chroma-backed tests, bundle rebuild, and hosted Oddish runs remain pending.

### 2026-12-05 — development-record requirement removed; reward simplified to K × Q

Removed the `Progress updates` section (`/app/dev` and `/app/dev/PROGRESS.MD`) from `instruction.md`, removed `development_artifacts` and `progress_file` from `tests/verifier/functional_registry.py`, deleted `tests/verifier/checks/test_deliverables.py`, `tests/verifier/checks/test_progress.py`, and `tests/verifier/application/development.py`, and removed development-record generation from `solution/oracle.py`. Simplified `commons/shared/reward_rule.py` (synced into `tests/verifier/reward_rule.py`) and `tests/verifier/scoring.py` so `Harbor reward = K * raw_onyx_reward` without `record_share`. Validation: updated Orange checks, `commons/sync.py --check`, and Ruff passed (local Chroma-backed tests require port binding outside the sandbox); bundle rebuild and hosted runs pending.

### 2026-12-01 — shared code with Strawberry

At the author's request, what Orange and Strawberry have in common now lives in
`../commons/`, and `commons/sync.py` copies it into each task.
[Shared code](../commons/README.md)

Three places in Orange now use a shared module, and none of them changes what
Orange does:

- `orange_runtime/worker/sandbox.py` takes its seccomp program from the new
  `orange_runtime/worker/process_rules.py`. A shared check holds the program as
  it ran in hosted trials and requires the builder to return exactly that for
  x86-64 with stream sockets, so the installed filter is unchanged. Orange
  still refuses any machine type other than x86-64.
- The broker's `process.py` ends a worker's process group through the shared
  `end_group`.
- `tests/verifier/scoring.py` computes the reward with the shared
  `final_reward`, and `PROGRESS.MD` is named in `tests/verifier/reward_rule.py`.
  The formula and weight are the same.

`process_rules.py` ships in the readable resources folder, so
`checks/test_solver_visible.py` now expects it there and scans its wording like
the rest. `checks/test_commons_copies.py` fails if a copy differs from its
original.

Validation: the full local suite ran once and stopped at the pinned file list
with 382 passed; after that list was updated, the remaining files and every
file the change touches passed (126 checks in the last run). The package was
not rebuilt, no image was built, no broker phase was run on Linux, and nothing
was uploaded. The sandbox change is therefore checked by the program
comparison and by import on macOS only.

### 2026-12-01 — bundle manifest no longer ships with the task

`scripts/package_step.py` used to write `BUNDLE_MANIFEST.json` into the task
root, so it shipped with every upload through version 26. Nothing in the task
reads it. It listed every packaged file with its hash and the Harbor revision
used for authoring.

The same record is now written as `bundle-manifest.json` beside the archive in
the packaging output folder, outside the task. `checks/test_packaging.py`
asserts that the archive holds no `BUNDLE_MANIFEST.json` and that the outside
record matches the bundle. This takes effect from the next upload.

### 2026-12-01 — development record discounts the reward instead of zeroing it

Requested by the author, together with the same change in strawberry.

- **Reward.** `Harbor reward = K * raw_onyx_reward * (0.9 + 0.1 * R)`. `K` now
  covers the 15 interface checks only. `R` is the share of the two
  development-record checks passed, `development_artifacts` and `progress_file`.
  Before, both sat inside `K`, and a missing or blank `/app/dev/PROGRESS.MD` set
  an otherwise good run to 0; now it costs 5% of the score, and a submission
  with no record at all loses 10%.
- **Code.** `tests/verifier/scoring.py` names the two record checks in
  `RECORD_CHECKS`, and the metrics gain `record_share`. `contract_passed` now
  reports the interface gate. `functional_fraction` is unchanged. A record check
  that failed, was skipped or did not run counts as missing. The checks
  themselves, the registry order and the brief are unchanged.
- **Validation.** New controlled tests cover every combination of the two record
  checks, a failed interface check with a full record, and the record checks
  with no interface check. Three older tests that expected the full raw score
  now supply a passing record. Not uploaded; no trial was run.

### 2026-12-01 — version 26 uploaded and launched

Version 26 carries the fixes for the version 25 audit that are listed in the
entries below. The local suite passed before packaging (407 passed, 3
skipped) and `oddish preflight` returned no findings. Bundle `9f8caf96051b`
has 168 files and 119,434,897 bytes. Records are in
`experiment/oddish-release-20261201-v26/`.

| Trial | Kind | State at launch |
| --- | --- | --- |
| 140 | describe | running |
| 141 | no-op | queued |
| 142 | oracle | queued |
| 143 | audit | queued |
| 144, 145 | adversarial | queued |

The no-op and oracle run in experiment `orange-v26-baselines-20261201`
(`2ca875d0`) on Thunder A100 with the oracle cache off, and are linked to
collection `6d33bbbd`. No result from version 26 is known yet. The Gemini
fallback has still never answered a live call, and the judge has not been
calibrated since the change to Sonnet.

The version 25 adversarial trials have finished. All four (134–137) ended
with reward 0.0 and no harness error.

### 2026-12-01 — added model fields pass the CLI check (audit F6)

The brief lets the solver add fields to the Pydantic models, and it documents
CLI citations as `doc_id` and `quote`. The CLI dispatch check compared each
printed citation with the recorded `generate` result field for field. A
`Passage` with an added field, printed with only the two documented fields,
failed every `orange answer` call and the reward was 0.

`tests/verifier/application/dispatches.py` now compares the question, the
answer, and each citation's `doc_id` and `quote`, in order. Added fields are
ignored on both sides, so the CLI can print them or leave them out. A changed
or missing `doc_id` or `quote`, or a dropped citation, still fails.

`checks/test_cli_compatibility.py` covers this three ways: printed citations
with and without the added fields pass, changed required fields fail, and the
fixture application with an added field on `Passage` and on `GeneratedAnswer`
passes the call-path, question-file and stdin checks.

### 2026-12-01 — runtime service code closed to the solver (audit F8)

The audit found that `/opt/resources` is readable by every user and held the
runtime service's own code, whose comments described the judge key, `/tests`,
the `.verification-` staging folder, dispatch records, and which upstream HTTP
statuses count as an API failure.

What changed:

- **Root-only tree.** The service modules (`startup`, `service`, `sessions`,
  `files`, `network`, `model_gateway`, `process`, `preflight`) and
  `runtime-entrypoint.sh` moved from `environment/resources/` to
  `environment/broker/`, as the package `orange_broker`. Both images copy it to
  `/opt/broker` and run `chmod -R go-rwx` on it. The entrypoint is now
  `/opt/broker/runtime-entrypoint.sh`, and only the service process gets
  `/opt/broker` on its import path. Packaging stages `environment/broker` into
  `tests/gpu-runtime/broker` with no change to `package_step.py`.
- **Worker files stay readable, with nothing about grading.** Workers run
  application code under other user IDs, so whatever they execute is readable
  by the solver. Three files remain, in `orange_runtime/worker/`: `handler.py`
  (was `broker/worker.py`), `command.py` (was `broker/cli_worker.py`) and
  `sandbox.py`. Their comments and docstrings were rewritten.
- **The staging-folder rule moved to the service.** `sandbox.py` used to skip
  folders named `.verification-*`. The service now works out which names under
  `/app` a worker cannot read and passes them in the request as `hidden`.
- **Wording.** `jina.py`, `prepare_model.py`, `runtime-api.md`,
  `orange_runtime/client.py` and `orange_runtime/errors.py` no longer mention
  the verifier, `/tests`, submitted code, or a trusted gateway.
  `ORANGE_TRUSTED_IMPORT_PATHS` is now `ORANGE_RUNTIME_IMPORT_PATHS`.
- **Check.** `checks/test_solver_visible.py` scans every task-authored file
  under `environment/resources` for grading vocabulary, checks that readable
  code never imports `orange_broker`, and checks that both Dockerfiles close
  `/opt/broker`.

Earlier log entries name the old paths (`orange_runtime/broker/...`).

Verification: the local suite passes (398 passed, 3 skipped, with
`checks/test_review_fixes.py` left out because another change was editing it).
No full image was built.

Container check, on a reduced image. The real image needs the CUDA base, a GPU
and x86-64, which this machine cannot build, so the check image used
`python:3.12-slim` followed by the real recipe's own lines from
`COPY resources/` to the end (minus the two model and Chroma steps):

- `/opt/broker` and everything in it is `root:root` with no group or other
  access. User IDs 10001 (solver), 10002, 20000 and 30000 can neither list it,
  read a file in it, nor import `orange_broker`, with or without it on
  `PYTHONPATH`.
- The solver account can read 14 task-authored files under `/opt/resources`
  (documentation, `jina.py`, `prepare_model.py`, `resources.json`, four client
  modules and the four worker files), plus sample data. A binary-safe search
  of them for grading vocabulary finds nothing.
- Root imports `orange_broker.startup`, and `run_worker` starts
  `worker/handler.py` as user 20000 with the `hidden` list. The worker then
  stops at the Landlock call because this machine's container kernel has no
  Landlock. The filesystem and process restrictions are therefore still
  untested with the new layout; they need a Linux x86-64 host.
- Found and fixed: `environment/.dockerignore` only ignored a top-level
  `__pycache__`, so a build from the source tree copied stale `.pyc` files into
  `/opt/resources`, including one for a module removed earlier. Compiled files
  keep old docstrings. The ignore file now covers nested folders, and the
  check asserts it for both build contexts. The Oddish package was not
  affected: packaging already drops `__pycache__`, and the version 25 bundle
  contains none.

Left as is: the account name `candidate`, which the solver can see with
`whoami`, and the `/run/orange-broker/private` folder name.

### 2026-12-01 — authoring notes removed from the private manifest (audit F9)

`tests/private/manifest.json` shipped fields the verifier never reads, and the
verifier copies that file into its logs on every run. They are gone:

- top level: `screen_identity`, `screening_scope`, `sampling_unit`
- `extension`: `selection`, `review_limitations`, `reference_revision`, and the
  hashes of `canonical-answers.json`, `calibration.json` and `ledger.json`,
  none of which ship

Every hash and count the verifier checks is unchanged, so `cases.json`, the
corpus and the index did not need rebuilding. `scripts/prepare_data.py` no
longer writes the three top-level fields, and `scripts/multihop/freeze.py`
installs only the checked extension fields; the full notes stay in the frozen
author pack under `experiment/`. `checks/test_packaging.py` now fails if any of
these fields return.

### 2026-12-01 — root never resolves commands from the submission (audit F7)

The Oddish audit found that a submission could run code as root in the
verifier. The verifier image put `/app` first on root's `PATH`, `tests/test.sh`
started with `#!/usr/bin/env bash`, and the broker called `iptables` by bare
name. A submitted `/app/bash` or `/app/iptables` would have run as root, with
access to the private questions, the judge keys and the reward file.

Changes:

- `tests/Dockerfile`: the verifier-only section replaces `PATH` with explicit
  directories that exclude `/app`, and sets the working directory to `/tests`.
  The shared section still matches the development image line for line.
- `tests/test.sh`: `#!/bin/bash`, then a fixed system `PATH` before any command.
- `tests/verify.py`: resets `PATH` before its first non-standard import.
- `orange_runtime/broker/startup.py`: `start_broker` resets `PATH`, which
  covers the root broker in both images.
- `orange_runtime/broker/network.py` and `tests/verifier/application/network.py`:
  `iptables` and `ip6tables` are called as `/usr/sbin/...`.
- `runtime-entrypoint.sh` (development image): fixed `PATH` for the script, and
  the broker starts from `/` with `python -P`. Before this, the long-lived root
  broker had `/app` as its working directory and first import path, so a
  module the solver wrote there could have been imported by root.

The development image keeps `/app` on the solver's own `PATH`. The application
client still adds `/app` for the unprivileged processes it starts.

`checks/test_root_path.py` guards this: the verifier image's final `PATH`, both
root scripts, the two Python entry points, a scan of every root-side module for
commands launched by bare name, and a run of the `test.sh` preamble with
planted `bash`, `env` and `iptables` files ahead on `PATH`. Local checks: 393
passed, 3 skipped.

Not yet done: the images were not rebuilt, so the fix is untested in a
container and is not on Oddish (version 25 still has the defect).

### 2026-12-01 — 95% coverage minimum as an evaluation error (audit F5)

Owner ruling: a run must score at least 95% of its questions. Below that the
whole run fails as "could not evaluate" and no reward is published.

- `aggregate_results` raises `EvaluationError` when
  `scored_questions / holdout_questions` is under the minimum. The verifier
  then exits 1, writes `report.json` with the error and writes no
  `reward.json`. The message gives the scored and assigned counts.
- The minimum is `ORANGE_EVAL_MIN_COVERAGE_PERCENT = "95"` in `task.toml`. It
  defaults to 95 when unset and must be above 0 and at most 100.
- This differs from the 2026-11-29 rule, which set the reward to 0. The reward
  for a run at or above the minimum is still the raw score.
- A failed ingestion or other candidate failure in the accuracy check is
  unaffected: it has no coverage counts and still scores zero.
- The stale "no scorable questions" docstring in `onyx/pipeline.py` and the
  report's `score_definition` now match the code.
- Not yet uploaded; version 25 on Oddish has no minimum.

### 2026-12-01 — CLI structure checks (audit F4)

The brief said "Put the CLI in `/app/cli.py` and provide an executable
`/app/orange` that launches it." The verifier only checked that `cli.py` was
non-empty, so a self-contained `orange` beside a `cli.py` holding `# todo`
passed. Nothing checked that `orange` launches `cli.py`.

"The CLI is in `cli.py`" named no behaviour, so the brief now says what it means:

> Put the CLI in `/app/cli.py`, so that running `python3 /app/cli.py <command>`
> works the same as `/app/orange <command>`, and provide an executable
> `/app/orange` that launches it.

Two checks replace the non-empty test. Both are in
`tests/verifier/checks/test_cli.py` and run right after
`answer_before_ingestion`.

- `cli_file` runs `cli.py` with the application's interpreter (the one
  `python3` resolves to in the task image).
  - `help` must succeed and print the same text as `orange help`, after both
    program names are replaced. Argument parsers print the name they were
    started under, so the oracle shows `usage: cli.py` one way and
    `usage: orange` the other.
  - `answer` must fail after the state is cleared, as `orange` must.
- `cli_entry_point` swaps `cli.py` for a stand-in, then runs `orange` with
  `help`, `ingest` and `answer`.
  - The stand-in prints SHA-256 of a secret drawn for this check, writes a
    marker file named after the digest into the verifier's input directory,
    and exits 0.
  - Each command must produce the digest in its output or leave the marker.
    The digest exists only if the stand-in is executed. Reading or printing
    the file shows the secret, not the digest, so a launcher that only reads
    `cli.py` fails. The marker catches a launcher that runs `cli.py` in a
    subprocess and discards its output.
  - The original entry is moved aside by rename and renamed back in a
    `finally` block, so a symlinked `cli.py` moves as itself and is never
    written through. The check confirms the same inode is back; if not, the
    run is an evaluation error. Cached `cli.*.pyc` files are removed before and
    after the swap. Runs go through `run()`, not `cli()`, because the stand-in
    makes no broker calls and the dispatch comparison would reject it.

What passing proves, and the limit:

- `cli_file` shows `cli.py` works as the CLI's entry point by itself. It does
  not say where the rest of the code lives; the oracle's `cli.py` imports
  `main` and `orange_core`.
- `cli_entry_point` shows `orange` executed `cli.py` for every command,
  provided `orange` treats `cli.py` as code to import or run. A launcher that
  inspects `cli.py` (for example by hashing it) and branches can beat any
  black-box test. That takes deliberate effort for no gain, so it is left to
  adversarial QA rather than an agentic or model-based check.

`checks/test_cli_structure.py` holds the submissions each check must accept or
reject:

| Submission | `cli_file` | `cli_entry_point` |
| --- | --- | --- |
| Fixture (`orange` imports `cli` and calls `main`) | pass | pass, `cli.py` byte-identical after |
| `orange` runs `cli.py` as a subprocess and hides its output | — | pass (marker file) |
| Whole CLI in `orange`, `cli.py` is `# todo` | fail | fail on all three commands |
| `orange` runs `cli.py` only for `help` | — | fail on `ingest` and `answer` |
| `orange` prints `cli.py` instead of running it | — | fail on all three commands |
| `cli.py` defines `main()` with no `__main__` block | fail | pass |
| `cli.py` is a symlink to `src/cli.py` | — | pass, link and target unchanged |
| Running `orange` raises during the swap | — | error raised, `cli.py` restored |
| `cli.py` missing, working `orange` | fail | fail |
| `cli.py` answers without an index | fail | — |

The old `test_cli_file` was removed from `test_deliverables.py`, along with
its test in `checks/test_review_fixes.py`; the missing-file case moved to the
new table. `clear_source_cache` in `tests/verifier/application/cli_contract.py`
now takes the module name, and the same file holds the new `substituted_cli`
helper.

### 2026-12-01 — quotations no longer need to be exact

The brief and verifier still require citations with `doc_id` and `quote`, but
no longer require the quote to copy the source exactly.

- `instruction.md`: `Passage.quote` is now "Supporting text from the document's
  title or content." (was "Exact text …"), and the CLI example quote is "A
  supporting passage from the document." The interface check, the oracle's
  `main.py` and the local fixture use the new description.
- `tests/verifier/checks/citations.py`: `validate_citations` checks that each
  passage names a known document and has nonempty text. The verbatim match and
  its line-break trimming helper are removed.
- `tests/verifier/checks/test_retrieval.py`: relevance is now judged by
  document. Each query must return a passage from its reviewed supporting
  document; the reviewed support phrases in `data/retrieval.json` are no longer
  matched against quote text. This is weaker than before: a passage from the
  right document that omits the fact now passes.
- Answer citations are still not checked at all, as decided on 2026-11-30
  (audit finding F3).
- Author checks: the verbatim-trimming test became
  `test_retrieval_citations_need_a_real_document_and_some_text`, and the
  irrelevant-retrieval test became three document-level tests in
  `checks/test_multihop.py`. The local suite passed: 373 passed, 3 skipped.
- The stale paragraph stating the 64-citation and 20-document limits was
  replaced; those limits were removed on 2026-11-30.

### 2026-12-01 — exact development-record layout (audit F1, F2)

The owner chose to tighten the brief instead of loosening the check. The brief
now names the files and keys, and the verifier requires exactly those.

- `/app/dev/PROGRESS.MD`, nonempty. The check used to accept any
  `progress.md` anywhere under `/app`, even an empty one.
- At least one version folder directly under `/app/dev` with all four files:
  - `corpus.json`: array of records with string `doc_id`, `source_type`,
    `title`, `content`.
  - `questions.json`: array of records with integer `question_id`, nonempty
    `question` and nonempty `reference_answer`.
  - `answers.json`: array of CLI answer records (`question_id`, `question`,
    `answer`, `citations` with `doc_id` and `quote`).
  - `report.md`: nonempty.
- Each JSON file must be one nonempty array. Other files and incomplete
  version folders are ignored.

The check no longer guesses a file's role from its content, so
`json_roles` and `development_inventory` are gone
(`tests/verifier/application/development.py`). This replaces the looser F1
change made earlier the same day, which accepted a corpus anywhere under
`/app/dev`. The oracle now writes `report.md` instead of `report.json`.
Nothing is checked about whether the answers match the questions or whether
the report is true.

### 2026-12-01 — judge input ceiling removed

The verifier no longer counts a judge prompt against a 200,000-token ceiling
before sending it (audit finding F11). `ORANGE_JUDGE_MAX_INPUT_TOKENS` and the
token pre-count are gone, which also saves one token-count request per judge
call. A prompt can still be too large for the model's own context window. When
the provider refuses a prompt for its size (HTTP 413, or HTTP 400 with a
context-window message), that question scores zero and the rest of the run
continues, as before. Without this, the refusal would have stopped the whole
evaluation. The size refusal is recognised by the provider's error wording,
which has not been tested against the live API. Not uploaded: version 25 still
has the ceiling.

### 2026-12-01 — version 25 baselines and Oddish audit

Version 25 ran on Oddish in experiment `orange-v25-baselines-20261130`
(`d12089b0`). Artifacts are in `experiment/oddish-release-20261130-v25/`.

| Trial | Kind | Result |
| --- | --- | --- |
| 130 | describe | completed |
| 131 | no-op | reward 0.0, verifier completed, no error |
| 132 | oracle | reward 0.8479, verifier completed, no error |
| 133 | audit | completed, ten findings (below) |
| 134, 135 | adversarial | still in verification when this was written; later reward 0.0 |

Oracle details, from `pulled-132/`:

- All 500 questions were scored. None were excluded and none went to the
  fallback model.
- The judge made 3,462 calls: 500 citation-stripping, 500 correctness and
  2,462 fact calls. Sonnet 5.5 answered every one on the first attempt, so the
  Anthropic key is accepted on Oddish. The Gemini fallback was never called
  and remains untested against the live API.
- Correctness 94.8%, completeness 86.15%, combined 84.79%.
- The 450 original questions scored 88.31%. The 50 generated questions scored
  53.15%; by family: dependent chains 55.0, branching decisions 44.43,
  temporal versions 53.0, bounded aggregation 70.0, remediation outcomes 43.33.
- The run took 2 h 29 min from start to finish.

Audit findings (trial 133), none fixed yet:

1. `must_fix` — the development-artifact check wants the corpus, questions,
   references and answers in one version folder under `/app/dev`. The brief
   does not say the corpus must be inside the version folder.
2. `must_fix` — the same check recognises evaluation reports and reference
   answers only by a few JSON keys that the brief does not name.
3. `must_fix` — citations on answers are not validated. This follows from the
   decision to drop citation checks for now, but the brief still says quotes
   must be exact.
4. `should_fix` — nothing checks that `/app/orange` launches `/app/cli.py`.
5. `must_fix` — if every question is excluded for API failures, the verifier
   publishes reward 0 as a completed run. This follows from removing the
   coverage gate.
6. `must_fix` — the CLI dispatch check compares citations field for field, so
   a `Passage` with an extra field (which the brief allows) fails if the CLI
   prints only `doc_id` and `quote`.
7. `must_fix` — the verifier image puts `/app` first on root's `PATH`, and
   `tests/test.sh` starts with `#!/usr/bin/env bash`. A submission could ship
   `/app/bash` or `/app/iptables` and have it run as root. Confirmed in
   `tests/Dockerfile` and `broker/network.py`.
8. `must_fix` — broker modules under `/opt/resources` are readable by the
   solver and their comments describe verifier and exclusion behaviour.
9. `must_fix` — `tests/private/manifest.json` carries authoring and review
   notes that the verifier does not read.
10. `should_fix` — the 200,000-token judge input ceiling can zero a question
    and is not in the brief.

The `score_definition` text in the verifier report still mentioned a minimum
coverage. It was corrected locally after the upload, so version 25 reports the
old wording.

### 2026-11-30 — raw-score reward, Gemini fallback, no citation limits, script cleanup

Requested by the author; this supersedes parts of the entry below.

- **Reward.** The 95% minimum coverage rule is removed. The reward is the raw
  dataset score, the mean over scored questions, still set to zero when a
  functional check fails. `ORANGE_EVAL_MIN_COVERAGE_PERCENT` is gone.
- **Fact prompt.** Restriction statements ("The answer must not ...") are again
  decided by ordered conditional steps: no such claim, yes; raised only to rule
  it out or with the asked qualification, yes; claim made, no.
- **Fallback judge.** `gemini-4-argon` at high thinking through
  `GEMINI_API_KEY`, chosen as Google's model in the same price tier as Sonnet
  5.5 and the one it recommends for knowledge work; `gemini-4-carbon` is the
  tier above and `gemini-3.8-flash` the tier below. It answers when Sonnet
  declines or fails every attempt. `generativelanguage.googleapis.com` is added
  to the verifier's allowed hosts and `google-genai==2.34.0` is locked.
- **Citation limits removed.** The 64-citation and 20-document limits are gone
  from the instruction, the runtime notes, the task settings and grading. The
  counting module moved to `scripts/multihop/limits.py`, where only the
  question-drafting checks use it.
- **Scripts removed.** The GPT judge runners and what only they used:
  `scripts/judge_cloud_answers.py`, `scripts/judge_fresh_answers.py`,
  `scripts/codex_support.py`, `scripts/relay_codex.py`,
  `common/judge-validation/`, `checks/test_relay_delivery.py`,
  `checks/test_fresh_judge_stream.py`. Finished one-off GPT authoring and review
  tools that nothing referenced: `scripts/multihop/` `prepare.py`, `shorten.py`,
  `adjudicate.py`, `refine_references.py`, `audit_references.py`,
  `calibrate.py`, `compare_revision.py`, `recover.py` with its test, and
  `scripts/prepare_opus_baseline.py`. This folder is not in git, so a copy of
  every removed file is in `experiment/removed-scripts-20261130/removed.tar.gz`.
  Unreferenced but kept because they are re-runnable validation tools:
  `scripts/broker_cloud.py`, `scripts/run_broker_phase.py`,
  `scripts/read_judge_traces.py`, `scripts/smoke_cached_restore.py`.
  Earlier log entries that name removed scripts describe past work.

The local checks pass (362 passed, 3 skipped; two test files and one test were
removed with their scripts). The fallback path is verified against mocked
Anthropic and Gemini providers only: a refusal goes straight to Gemini, an
outage goes there after four attempts, and a rejected judge key stops the run.
No live call to either provider was made; this machine has neither key.
Calibration for the new judge is still required before an Oddish run.

At the author's request this was uploaded without calibration, as task version
25 (bundle `57b05d77d7af`, 168 files, 119,431,531 bytes), after `oddish
preflight` returned no findings. An uncached NOP and oracle were launched on
Thunder A100 with Harbor `4018e66b` in experiment
[`orange-v25-baselines-20261130`](https://www.oddish.app/experiments/d12089b0)
(trials 131 and 132) and added to the `swe-marathon-2` collection. Oddish queued
its task description (130) and audit (133); adversarial QA was launched
separately (trials 134 and 135). Results are pending. Open risk: no other task
in this repository uses `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` on Oddish, and
its model list serves Claude Sonnet 5.5 through Bedrock, so the verifier may
find the Anthropic key unset. Records are in
`experiment/oddish-release-20261130-v25/`.

### 2026-11-30 — Sonnet judge, no quotation or citation checks, saved judge calls

Requested by the author after the version 24 oracle run, where 28 questions
were excluded because judge replies failed the quotation check and coverage
fell to 94.4%, under the 95% gate.

- **Judge quotation check removed.** A judge reply is no longer rejected when
  its quotations differ from the answer or the documents. The validator
  (`validate_evidence`, `is_verbatim_excerpt`) is deleted. A reply is retried
  only for a provider failure or a reply that does not match the output schema.
- **Citation gate removed for now.** Per-question grading no longer checks that
  cited IDs exist, that quotations are verbatim, or that an answer has a
  citation. The two published size limits still apply. `validate_citations`
  remains for the functional retrieval checks.
- **Fact judge simplified.** The prompt opens with "Decide whether the candidate
  answer contains the completeness statement." It shows the question, the
  answer and the statement; the reference and the documents are gone. The output
  is `reason` and `verdict`. The correctness judge keeps its documents.
- **Judge model.** `claude-sonnet-5-5` at high effort with adaptive thinking,
  through `ANTHROPIC_API_KEY`. `api.anthropic.com` is added to the verifier's
  allowed hosts; the development environment's allowlist is unchanged.
  `anthropic==2.15.0` is locked for the verifier image.
- **Saved outputs.** `ORANGE_JUDGE_CALLS_PATH=/logs/verifier/judge-calls.jsonl`
  records every judge call. Trace scrubbing is off: in version 24 the default
  scrubber blanked 2,352 of 3,462 judge prompts.
- The transport now retries connection errors raised by the model library
  (`ModelAPIError`), which it previously would have treated as fatal.

The evaluator version is `onyx-derived-source-context-v4`. The local checks pass
(372 passed, 3 skipped). Not done: no live call to Sonnet was made, because this
machine has no Anthropic key, so the request shape is verified only against a
mocked provider. Judge calibration has not been repeated for the new model and
prompts and is required before an Oddish run. `scripts/judge_cloud_answers.py`
and `scripts/judge_fresh_answers.py` still build the retired GPT judge and were
not updated.

While writing this entry, one replacement was anchored too low and removed the
sections from "Design and verification coverage" through "Oddish package and
launch profiles". They were restored from the full copy read on 2026-11-29 at
22:26. The part from "Prepare and validate" onward was checked against a copy
read today at 13:28 and differs only in the task path. No copy from today exists
for the first three sections; the section lengths match and no session's edit
commands touched them, but a small wording change made today could be missing.
Three rows of the hackability table were then updated for the current limits,
prompt layout and citation behavior.

### 2026-11-30 — unchanged references, zero-based IDs, single-request judging

No reference, question or answer changed. A draft of 60 reference edits to 20
private cases was written from a source review and then withdrawn before being
applied: editing references after seeing where a solver lost credit would fit the
dataset to that solver. The draft and its re-grade outputs were deleted. A field
by field comparison shows the 450 private original records and the 50 public
records equal the pinned upstream `questions.jsonl`; the only other private
records are the 50 generated `multi_hop` questions.

`tests/private/cases.json` now numbers its 500 questions 0–499 in file order,
the same `question_id` the application receives. Only that field changed. The
source IDs (`qst_0001` …) are listed in the same order under
`source_question_ids` in the private manifest, and `cases_sha256` was updated.
`load_inputs` rejects a case file whose IDs are not plain integers equal to
their position, or whose manifest lacks a one-to-one source list
([identities.py](tests/verifier/identities.py)). Extension hashes and family
assignments are still checked against the source-ID form, so the frozen v4
records are unchanged. `prepare_data.py` and `multihop/freeze.py` write the
zero-based form. Author scripts that join records by source ID read through
[private_cases.py](scripts/private_cases.py). The pre-conversion files are kept
in `experiment/judge-policy-20261130/`.

Each judgment is now one model request with no tools. A retry resends the
original prompt alone (`fresh-single-request-v1`), up to the existing three
retries; it replaces the 2026-11-29 repair turn that returned the rejected reply
to the judge. After every run the transport rejects anything other than one
request and one reply made of text and reasoning parts. Judge requests already
carried no tools: pydantic-ai sends only tools an agent registers, and the judges
register none. Prompts, schemas, the reward formula and aggregation are unchanged.

Without the repair turn, the exact-quotation check on judge outputs exhausted
retries more often. Judging 20 saved oracle answers against their original
references with `gpt-6.1-sol` at high reasoning, 3 of 20 cases used all four
attempts; with the repair turn none of 20 did. The only tolerance added is
trimming line breaks, real or written as `\n`, from the start and end of a
quotation; the rest must match verbatim. The same trim applies to candidate
citations in `V_i`. A broader rule that also accepted interior escapes and
joined passages was tried and removed at the author's direction. Exhaustion
under this rule has not been measured live, and judge calibration must be
repeated.

Judge prompts now show every input as written (`onyx-derived-source-context-v3`).
Before, the question, reference, answer, statement and documents were inserted
as JSON strings, so a line break reached the judge as the two characters `\n`.
In the version 24 oracle run the judge copied that text faithfully and the
exact-quotation check rejected it: 127 of 263 rejected replies were exact copies
of the prompt text, 42 calls used all four attempts, 28 of 500 questions were
excluded, coverage fell to 94.4% and the reward was 0 despite an 83.45% score.
`render_inputs` in [prompts.py](tests/verifier/onyx/prompts.py) now shows each
value in a fenced Markdown block under its heading. Each document is a numbered
subsection with bullets for its ID, source type and title, followed by its
content in a fenced block. The fence is one backtick longer than the longest
run in any input, so candidate text cannot close a block. Criteria, schemas, the quotation
rule and scoring are unchanged. The effect on exhaustion has not been measured
live, and the 73 rejections where the judge joined separate passages in the
single quote field are not addressed by this change.

Citation scoring does not penalize equivalent evidence from another document.
`V_i` checks only that a cited ID exists and its quotation is verbatim, and the
judge receives every cited document beside the gold ones. A new check
([test_onyx_context.py](checks/test_onyx_context.py)) fixes this: a valid
citation outside `expected_doc_ids` passes validation, reaches both judge
prompts, and may be quoted as the judge's own evidence.

Re-read the v20 Oddish review (14 findings, verdict reject) against the current
source. Twelve were already resolved by the 2026-11-28 and 2026-11-29 changes:
equivalent interface declarations, provider outages excluded instead of scored
zero, no startup hook, the retrieval-call budget removed from the brief,
citation ID and quotation checks, broker-run probes, the Terra-only gateway, the
functional contract gate, deliverable checks, forwarded CUDA variables,
retrieval checks that require the supporting source, and thread-safe tracing.
One is partly resolved: each judge call now records the model name the provider
returned (`model_names`), but the alias cannot be pinned because the provider
lists no dated snapshot of `gpt-6.1-sol`. The citation-list finding is resolved
by the limits below. No replacement was uploaded, so the review on Oddish still
shows version 20.

Reduced the answer limits to two: at most 64 citation entries from at most 20
distinct documents. Removed the limits on answer bytes, quotation bytes and
cited-source bytes. The instruction now states both limits beside the answer
record, reversing the 2026-11-29 removal for these two, and
`/opt/resources/runtime-api.md` matches. With answer length unlimited, a request
too large for the judge no longer aborts the evaluation; that question scores
zero and records `input_error`. In the 50,000-record corpus the 20 largest
documents total 603,183 bytes and the largest gold set 115,631 bytes, so cited
documents alone stay near the 200,000-token ceiling only in that extreme case.
The author prompt used to write the 50 generated questions still names the old
byte limits; it is left as the record of how they were written.

Removed the "Unresolved candidate document IDs" section from both judge prompts.
Citation validation runs before the judge and zeros any answer citing an unknown
document, so the section was always empty in the verifier. No criterion changed.
The evaluator version is now `onyx-derived-source-context-v2`, covering this
edit and the single-request retry policy; earlier judgments carry v1.

Uploaded bundle `8f79db227700` (170 files, 119,422,335 bytes) as task version
21 after `oddish preflight` returned no findings and the full local suite passed
(373 passed, 3 skipped). Launched an uncached NOP and oracle on Thunder A100 with
Harbor `4018e66b`, in experiment
[`orange-v21-baselines-20261130`](https://www.oddish.app/experiments/2136df77)
(trials 109 and 110), and added both to the `swe-marathon-2` collection.
Oddish queued its pre-trial audit (trial 111) and task description (108); the
task-level QA verdict follows once the baselines settle. Adversarial QA was
launched separately (trials 112 and 113). The upload receipt and launch records
are in `experiment/oddish-release-20261130/`.

Both version-21 baselines failed before grading. The broker could not start the
Jina embedding server, which now runs as a separate restricted user. The
oracle's `orange` CLI then found no broker (`[Errno 2] No such file or
directory`) and its solution was killed (exit 137). Both verifiers stopped with
`evaluation_error` and no checks. The server log stayed in the container, so the
cause is not yet known. This was the first upload of the protected runtime;
it had run on Modal L4 and locally, never on Thunder A100 with Docker.

`ensure_server` now raises with the server's exit status, or notes that it was
still starting after 150 seconds, and quotes the last 80 log lines, so the cause
reaches the verifier output. Uploaded bundle `0e09b634ccfc` as version 22 after
preflight and the full suite (374 passed, 3 skipped), and relaunched the NOP and
oracle with the same profile in
[`orange-v22-baselines-20261130`](https://www.oddish.app/experiments/555deb74)
(trials 115 and 116), linked to the collection. Records are in
`experiment/oddish-release-20261130-v22/`.

The version-22 oracle failed the same way, and the new message named the cause.
SGLang's startup imports PyTorch, which names its compile cache after the
current user. User ID 10003 had no `/etc/passwd` entry, so `getpass.getuser()`
raised `KeyError: getpwuid(): uid not found: 10003` and the server exited with
status 1. None of the broker's worker IDs had accounts: 10002 indexing, 10003
embedding server, 10004 preflight, 20000+ generation and 30000+ CLI workers.
Any library resolving the current user or home folder would fail in those
workers, candidate code included.

Both Dockerfiles now create an account and group for 10002–10004 and for
20000–20099 and 30000–30099. The loop stops the build on any failure. The broker
checks every worker ID it will use for an account before starting anything, and
names a missing one. The Jina server also receives `USER`, `LOGNAME` and
`TORCHINDUCTOR_CACHE_DIR`, so its startup needs no account lookup. On Ubuntu
24.04, the images' base, the loop's absence reproduced the missing account, and
with it processes running as 10003 and 20049 resolved their user names and home
folders. The full CUDA images were not built locally. New checks cover both
Dockerfiles, the startup check and the Jina environment; the full suite passed
376 with 3 skipped.

Uploaded bundle `b08c00afd5cd` as version 23 with no preflight findings, and
launched the NOP and oracle with the same profile in
[`orange-v23-baselines-20261130`](https://www.oddish.app/experiments/fb86fbc3)
(trials 119 and 120), linked to the collection. Records are in
`experiment/oddish-release-20261130-v23/`. The superseded version-22 NOP (trial
115) was cancelled by experiment-scoped cancellation of `555deb74`; the
version-23 trials kept running.

Version 23 got past the account lookup and exposed two more faults. In the
verifier, SGLang's scheduler child changes into its parent's working folder,
which it inherited from the verifier as `/tests`. That folder is closed to all
but root because it holds the private answers, so the child died with
`PermissionError: [Errno 13] Permission denied: '/tests'`. The Jina server now
runs from its own folder and its launcher from `/`. A container test reproduced
the failure (spawn child exit 1) and the fix (exit 0).

In the agent container, the oracle's first `orange ingest` failed with
`[Errno 2] No such file or directory` and no filename, which is how a missing
Unix socket fails. Harbor starts the agent as soon as `docker compose up -d`
returns, about 20 seconds in. The entrypoint is still starting the broker then;
the embedding server alone may take up to 150 seconds. Every oracle since version
21 lost this race. Harbor at `4018e66b` neither overrides the entrypoint nor waits
for the main service. The runtime client now waits up to five minutes for the
socket to accept a connection, then raises a clear error. The candidate runtime
notes state this wait. The oracle also prints the socket state and runtime
processes when a CLI command fails.

The full suite passed 377 with 3 skipped. Uploaded bundle `d1329d2a142b` as
version 24 with no preflight findings and launched the NOP and oracle in
[`orange-v24-baselines-20261130`](https://www.oddish.app/experiments/c5ad1e8a)
(trials 125 and 126), linked to the collection. Records are in
`experiment/oddish-release-20261130-v24/`.

Checks: the full local suite passed after all of these changes, 373 passed and
3 skipped. `test_native_reward` needed full question counts in its stub after
the 2026-11-29 coverage rule. Ruff passes on the changed files.

### 2026-11-30 — task location

Moved this task to `tasks/static/ai_research/harness_optimization/orange`, next
to `strawberry`. Updated repository links, uv's local source path, the lock
file, and test discovery. Scripts that read the repository `.env` now look one
directory higher. The candidate brief, scoring, and published task identity are
unchanged.

Validation: `uv lock --check` passed and the 367 tests in `checks` were
collected from the new path. They were not rerun.

### 2026-11-29 — minimum coverage for publishing a positive reward

Added a verifier-only 95% minimum across all assigned questions. A trial below
the minimum gets zero, including when confirmed provider failures exclude every
question. Raw quality and per-question exclusion reasons remain available.

### 2026-11-29 — public examples without source markers; budgets out of the brief

Rewrote the candidate-visible `references.json` so it no longer identifies
EnterpriseRAG-Bench. Each record now has `question_id`, `question`,
`reference_answer`, `expected_facts`, and `supporting_doc_ids`. The source
question ID (`upstream_question_id`), `question_type`, and the source field names
`gold_answer`, `answer_facts`, and `expected_doc_ids` are gone. Question text,
answers, facts, and document IDs are unchanged, and `questions.json` is
byte-identical. `prepare_data.py` renders the file through `public_references()`
and writes the unchanged source records to the author-only
`scripts/public_cases.json`. Selection, reference audit, and extension freezing
read that copy. The resource README names the new fields. Both manifests carry
the new reference hash `a781b3b2…`; the private cases, corpora, and their hashes
are unchanged.

Removed the evidence-budget paragraph from `instruction.md` at the author's
request. The limits remain documented in `/opt/resources/runtime-api.md` and the
verifier still fails a question that exceeds them. Whether to keep that
candidate-side limit or replace it with judge-side handling is undecided.

Three identifiers remain visible and were not changed: every document ID keeps
the source `dsid_` prefix, the questions and reference answers are verbatim
source text, and the corpus keeps its original company and product names. A
solver that has memorized the public dataset could still recognize it from
those. Removing them means remapping IDs across both corpora, the private cases,
and saved indexes, or rewording the 50 public examples.

A new check requires the candidate file to equal the renderer's output for the
author copy and rejects the removed IDs and field names in the example files,
resource README, and `resources.json`. The input, packaging, contract, corpus
selection, multihop, and review-fix suites passed 133 checks; the two public
sample checks in `test_verifier.py` passed; Ruff passed on the edited files.
The package was not rebuilt, and nothing was uploaded to Oddish. Version 20 on
Oddish still contains the earlier file.

### 2026-11-29 — shorter questions for dependent retrieval, revision v4

Rewrote all 50 private extension prompts and their reference answers. The fact
judges now assess 300 propositions across the extension, down from 2,239.
Each case retained its v3 source dependencies and evidence transitions.
The 450 upstream private cases, public examples and ten reserved calibration
records retain their prior content. Each revised case passed independent
model review and the freeze rechecked its exact quotations, calculations,
source hashes, evidence limits and graph against v3. The production input
loader accepted all 500 cases. The focused verifier suite passed 109 tests.
The revision has no solver score or hosted review yet.

[Validation statistics](experiment/difficult-questions-v4/validation.json) ·
[Source and fact mappings](experiment/difficult-questions-v4/frozen/ledger.json) ·
[Status of the 14 previous Oddish findings](experiment/difficult-questions-v4/oddish-review.md)


### 2026-11-29 — six reference and scope corrections, revision v3

The same 50 extension cases are frozen as `dependent-retrieval-v3`. Questions
qst_0504, qst_0510 and qst_0537 now identify their governing policy. References
qst_0507, qst_0543 and qst_0552 now acknowledge documented regional deployment,
differing header-normalization accounts and offer-specific marketplace metering.
The [revision ledger](experiment/difficult-questions-v3/changes.json) retains
old and new records, exact source quotations, rejected drafts and source-only
Sol High reviews. All six final reviews passed; they are model reviews, not
human adjudications. The original 450 cases, 50 public examples and both corpora
are unchanged. No case was replaced based on performance.

Optional context now remains separate from indispensable evidence. Two
source-necessity annotations were narrowed during review without adding grading
facts. All 60 author records passed quotation, graph, arithmetic and evidence-
budget checks; the 54 unaffected records remain byte-identical. The corrected
qst_0507 reference adds a missing deployment fact, increasing its fact denominator
from 98 to 99. Every other corrected case retains its fact count.

Both implementations completed three new generations and three saved-answer
regrades. The adjusted 50-question means retain the other 44 v2 judgments:

| Implementation | v2 score | v3 score | Fresh ingestion | Three new answers | Generation through final new-answer judgment |
| --- | ---: | ---: | ---: | ---: | ---: |
| Oracle | 54.09 | **56.16** | 37m 33s | 1m 26s | 4m 44s |
| Saved Opus trial 100 | 67.93 | **69.55** | 1h 36m 35s | 2m 23s | 6m 42s |

These are raw Onyx quality scores, not full Harbor rewards. Both adjusted means
are below the 70-point target; Opus is only 0.45 points below it. The original
450 questions were not rerun. Ingestion initially shared one A100, and the new
batches contain three questions despite the unchanged concurrency ceiling of 50.
The [full report](experiment/broker-revision-v3/report.md) contains all six paired
scores, family means, search traces and timing definitions.

The oracle's false correctness zero on qst_0507 is resolved. Its saved answer now
scores 41.41; it omits the newly recorded November 22 date. Small changes on
unchanged facts also expose judge variation, including two Opus qst_0543 facts
that switch from accepted to rejected. Two new judgments flag source differences
while accepting the answers: the FAQ publication date in qst_0504 and the GA
rollback defaults in qst_0510. The former is explicitly attributed to the registry;
the latter is resolved for the exercise by the named governing PRD. No gold
answer was changed after these results arrived.

Every regrade ran in a fresh, outbound-blocked CPU container. Codex inference
credentials remained on the author host. The first regrade attempt lacked the
corpus offset index and stopped before scoring; the corrected runner copies and
hash-checks all required inputs. A source check excluded the first oracle
question attempt because three imports had been reordered since the baseline.
That decision preceded score inspection. The exact baseline files were restored
only in the comparison container and the three answers regenerated, retaining the
unchanged index. Both attempts remain available. Accepted generation hashes match
the baseline for both implementations.

The 12 accepted outcomes used 584 logical judge calls and 603 attempts. Five
provider-overload retries and fourteen structured-output repairs recovered, with
no final API exclusions or citation-validity failures. All 584 selected trace
batches were exported to Logfire, with five trace IDs per run verified through
readback; the excluded oracle attempt has its own trace receipt. One oracle
question recovered from a retrieval-worker permission error within its deadline;
Opus answered all three on its first attempt. The transient embedding connection
warnings remain documented rather than being treated as missing-answer zeros.

Both indexes contain 50,000 documents, and all 23 source bodies referenced by the
revised cases match the authoritative corpus. This sample does not replace an
exhaustive full-index audit. Forty focused author tests passed. The local bundle
validates with 500 private cases and excludes author scripts, checks, experiments
and the author-only judge relay. All 12 comparison sandboxes are confirmed
terminated. Nothing was uploaded to Oddish, committed or staged.

### 2026-11-29 — completed comparison and final source-review findings

Both implementations answered and judged all 50 frozen extension questions,
without missing answers or excluded provider failures. The oracle's raw Onyx
score was 54.09/100; the saved Opus trial 100 implementation scored 67.93/100.
Answering plus judging took 23m 59s and 26m 09s, respectively, excluding ingestion.
Generation alone took 3m 16s and 5m 55s. Each run made 2,338 logical judge requests;
separate required-fact judgments dominate the elapsed time. All answers passed
the citation provenance and evidence-budget checks.

The final source review found three reference corrections (qst_0507, qst_0543,
qst_0552) and three scope ambiguities (qst_0504, qst_0510, qst_0537). For example,
the oracle correctly reported a regional rollout on qst_0507 but received zero
alignment credit because the reference said completion was unestablished. The
supporting ticket explicitly records that deployment. These defects cannot be
counted as evidence of retrieval difficulty. The frozen pack is preserved, with
case-specific correction proposals and exact source quotations in the private
review ledger. No cases were replaced or dropped based on solver performance.

On the other 44 questions, raw scores are 55.10 and 69.27. This is a post-run
sensitivity diagnostic only. Correcting the six cases could take the full-set
Opus mean above 70%, so the release difficulty target remains provisional. The
new questions require documented revision before publication. The original 450
references and the development/evaluation corpora remain unchanged.

Both agents used iterative retrieval on every question. The oracle completed
216 retrieval operations; Opus completed 625, including full-document reads.
All five comparison sandboxes have been terminated after artifact collection.
The [full report](experiment/broker-comparison/report.md) records family scores,
ingestion and generation timings, calibration, source disputes, and deployment
limitations. Nothing was uploaded to Oddish.

### 2026-11-29 — comparison transport repairs and judge calibration

The first comparison exposed two runtime problems. Linux's default five-request
Unix socket backlog rejected a 50-connection burst with `EAGAIN`. The broker now
sizes that queue from the configured question concurrency before activating the
listener. A live Linux reproduction admitted six connections with the old queue
and all 50 with the repaired production listener. The scoped identities,
capability checks, and worker permissions are unchanged.

The author relay also swallowed HTTP errors while returning completed model
responses to the cloud. Replaying the exact saved responses unblocked 16 waiting
Opus workers, but those waits had consumed the implementation's internal search
budget. That run is retained as a diagnostic and excluded from the difficulty
conclusion. Delivery now retries the same saved response, records a durable
receipt, and surfaces exhausted errors. It does not repeat inference during a
delivery retry. Both complete 50-question comparisons were repeated after this
repair; no best-of-run answer selection is used. The existing Opus stateless
transcript mode is enabled for the approved Codex endpoint, which does not support
stored-response chaining. No search algorithm, question, or reference changed.

Both repeat runs generated all 50 answers on their first question attempt.
Oracle generation took 195.70 seconds; saved Opus generation took 354.89 seconds.
Every one of the 266 oracle and 273 Opus model responses has a delivery receipt,
and all returned HTTP 200. Nine Opus responses needed a delivery retry, without
another model call. Both implementations used 50 concurrent question processes,
the 20-minute deadline, Terra generation, and the same protected runtime. Their
application hashes match their first-run snapshots. Completed answers are judged
as they arrive; these generation times exclude ingestion and remaining judging.

Trusted dispatches show follow-up retrieval on all 50 questions for each solver.
The oracle completed 216 retrieval operations, with a median of four per
question; Opus completed 625, with a median of 11.5, including full-document reads.
No initial retrieval wave contained every exact annotated fact witness. This
does not rule out equivalent supporting passages or a better retrieval route.
The final scored comparison and its source-quality qualifications are recorded
in [the comparison report](experiment/broker-comparison/report.md).

The revised calibration assessed 56 predeclared controls from ten reserved
questions. All ten correct references passed alignment and received 100%
completeness. Fact judges rejected all 86 targeted defective facts. Answer
alignment agreed with 54/56 model-reviewed labels: TP 10, TN 44, FP 2, FN 0.
The two disagreements concern whether an omitted approval/configuration detail
changes the core answer or only its completeness. Those expected labels remain
unchanged and need adjudication; this is not a human-grounded accuracy estimate.
All 2,462 trace batches were exported to Logfire, with five selected trace IDs
successfully read back. See the
[calibration report](experiment/multihop-calibration-v2/README.md).

The focused runtime regressions passed 18 checks with one Linux-only local skip; the
live Linux test above covers that skipped behavior. Packaging and multihop
checks passed 33 tests, delivery regressions passed three, and task-wide Ruff
passed. The local package contains 500 private questions and 50 unchanged public
examples, with content digest
`a60e581893e04880fe2ed16707061303cf433bc750db642fa978904367e2e097`.
The production listener and GPU scheduling fix are present in both runtime build
contexts. The author relay is excluded. Nothing was uploaded to Oddish.

### 2026-11-29 — GPU recovery and frozen extension validation

The SGLang 0.5.9 overlap scheduler exhausted request slots during the saved
Opus implementation's ingestion. The GPU process exited with code 137; the
preserved log identifies `alloc_req_slots` with 28 available slots for 29 requests.
The task's Jina server command now disables overlap scheduling. A replacement
A100 service passed 200 mixed-size requests at concurrency 50: 4,760 vectors in
7.15 seconds, with no failed requests. Five vectors compared with the existing
index all exceeded 0.99996 cosine similarity. This short mixed-text stress test
does not measure full-corpus ingestion throughput.

The failed run and its partial index were preserved. The author-only recovery
uses the saved application's existing append path, followed by a full ID, body,
and vector audit. Candidate verification still starts from an empty environment
and ingests through `orange ingest --refresh`. No provider credential is sent to
the cloud. Evidence: `experiment/broker-hardening/gpu-overlap-failure.log` and
`gpu-fixed-stress.json` in that directory.

After the GPU repair, a fresh CPU VM and empty Chroma service passed all 16
development checks in 310.72 seconds, including 92.61 seconds for the oracle's
development exercise. The full local suite passed 322 tests with two
GPU-dependent skips. The live check covers BM25, embedding, hybrid retrieval,
CLI dispatch, persistence, refresh, and duplicate-document behavior.

The revised pack is frozen as `dependent-retrieval-v2`, with case SHA-256
`3463df0d47ba8ca852a3f75a6c11b50442508f3868a065ba780ae6092701269f`.
It retains the preregistered 50 scored and ten calibration slots. Every slot
passed exact-quotation, source-hash, graph, calculation, evidence-budget, and
independent model source/entailment checks. Of the scored cases, 47 span multiple
channels; three connect records within one channel. References use four or five
necessary documents. Across all 60 slots, the largest reference uses 11,581
answer bytes, 64 citations, 14,901 quotation bytes, and 74,987 original-document
bytes. These reviews are not human adjudications or proof of solver difficulty.

All reference revisions retain their prior answers, atomic facts, reasons, and
review outputs. One calibration ledger needed a metadata-only correction to
stale fact references and omitted dependency annotations; its substantive answer
and source facts were unchanged. The original 450 gold records, 50 public
examples, and 2,000/50,000-document corpora remain unchanged. Detailed checks are
in `experiment/difficult-questions-v2/validation.json`. Solver comparison and
revised calibration follow this freeze; no Oddish upload has been made.

### 2026-11-29 — protected runtime and private question extension (in progress)

Implemented the broker, typed SDK adapters, fixed-interpreter workers, kernel
permission checks, equivalent-interface support, and evidence budgets locally.
The oracle uses the same adapters, with its ingestion lock inside `/app/state`.
Its 500-token chunks, 50-token overlap, RRF constant 50, and Terra model are retained.
The saved Opus trial 100 source has an auditable compatibility adaptation; its
search policy, self-review, and implementation-chosen budgets remain unchanged.
No single-round baseline is included.

A fresh Modal VM passed attempts to forge stdout observations, substitute an
interpreter or startup hook, bypass CLI dispatch, replay a request, and use another
worker's capability. Generation could not read index files, private references,
or broker logs, reach the database endpoint, or connect to public internet. The
legitimate indexing worker could reach its assigned endpoint. Evidence:
`experiment/broker-hardening/isolation-live.log`.

A separate real-Jina GPU smoke passed BM25, embedding, and hybrid evidence checks
in 12.0, 16.3, and 22.7 seconds respectively, including each fixture's fresh
ingestion. Two Terra answers completed through the protected CLI in 12.0 and
12.9 seconds. One earlier check incorrectly required a particular section's
wording despite an equivalent supporting passage; the reviewed alternatives now
accept both. These are small functional checks, not private answer-quality scores.
Evidence: `experiment/broker-hardening/cloud-l4-attempt/oracle-smoke.json`.

Question authoring uses 60 preregistered slots, with ten private and two calibration
slots per family. Drafts, rejected revisions, exact quotations, source hashes,
calculations, and independent source reviews are retained in
`experiment/difficult-questions/`. Admission and freezing revalidate every slot
before appending anything. Source review does not establish the planned ≤70%
difficulty target; that requires the frozen-pack oracle and Opus comparison.
Original gold text is preserved. A separate citation audit records unsupported or
conflicting original references without repairing them.

Codex authentication stays on the author machine. Cloud validation workers hold
only temporary service capabilities and relay model requests to a local process.
No Codex credential was uploaded. The direct judge smoke used Sol High with
structured output. This author route does not replace Oddish's credential aliases.

The oracle ingested all 50,000 records from scratch in 1,730.25 seconds
(28 minutes 50 seconds) using the A100 embedding service. The Chroma service
returned at most 100 records and rejected an explicit request for 101. The local
suite passed 314 tests, with two GPU-dependent checks skipped locally; the live
Jina smoke above exercises their retrieval methods. Opus ingestion and the
matched solver comparison are still running.

The first extension calibration exposed a reference defect before any solver
saw the new questions: all ten gold answers passed factual alignment, but their
completeness ranged from 78.95% to 95%. Some answers used shorthand for detailed
fact lists, and some facts required incidental search metadata. A separate
`experiment/difficult-questions-v2/` revision preserves the questions, slot
assignments, source sets, and original drafts. Each correction records the old
answer, changed facts, reasons, and an independent source/entailment review.
The original 450 answers remain unchanged. The first controls also contained
labels that treated a missing core answer as aligned; those counts cannot be
reported as reliable judge sensitivity or specificity. Revised controls are
reviewed before their next production-judge run.

The separate original-reference audit covered all 500 upstream public/private
cases. It found full source support for 351 and flagged 149 for review; these
are model findings, not 149 adjudicated dataset errors. Its exact quotations,
raw reviews, and unresolved claims are retained under
`experiment/reference-citation-audit/`. Four canonical citation presentations
needed compaction to meet the 64-entry allowance. Every earlier excerpt remains
inside an exact contiguous original passage; no gold text was changed.

Final reference admission, baseline comparison, revised calibration, and packaged
backend validation are still in progress. No replacement was uploaded to Oddish
and no trial was launched.

The matched oracle run exposed a separate judge retry defect: invalid quotation
outputs retried the original request without validation feedback. The transport
now carries the rejected response and concrete validation reason into each
bounded repair. All 25 transport checks passed. A live replay recovered all eight
selected exhausted judgments, with seven using the repair feedback. Both the
failed pass and recovered judgments remain available in
`experiment/broker-comparison/oracle-original/repair-validation/`; no valid
score was replaced, and the grading criteria did not change.


### 2026-11-29 — review reproductions, tracing lock, and deliverable checks

Retrieved the uploaded v20 review again and compared it with the local source.
The review still contains 14 findings; this work did not upload a replacement or
launch a trial. Saved the review and executable reproductions under
[the local evidence directory](experiment/review-evidence-20261129/).

Reproduced rejection of equivalent Pydantic `Annotated` fields and Python type
statements, forgery of the actual generate-to-retrieve contract check, and all
three retrieval-mode checks accepting billing evidence for a launch question.
Also measured full-document judge prompt expansion using actual private corpus
records. These remain open. The missing provider-returned model name is an audit
gap; it is not evidence that the configured judge changed. The CUDA PATH concern
is narrower than the earlier explanation: the Jina launcher explicitly restores
CUDA tools and CUDA_HOME before launching SGLang.

Added a reentrant lock around shared profiler state, generation identities, and
the final observation snapshot. A controlled test observes all 16 synchronized
worker retrievals with distinct identities and generation ancestry. No previous
race failure was reproduced, and the lock does not authenticate candidate traces.

Registered independent checks for a nonempty `/app/cli.py` and saved development
corpus, questions, references, answers, and report. Data must occupy a version
folder; filenames remain flexible, references may be stored separately, and
versions may reuse question IDs. JSON arrays are streamed so a large development
corpus is not subject to the answer-output size limit. Reports are checked for
presence, not semantic adequacy. The existing progress-file check remains.
Extracted the oracle's unchanged development exercise into a callable function
so local baseline fixtures can execute it through the real CLI with model doubles.

The initial run passed 68 checks and exposed two installer-only oracle fixtures
that lacked development artifacts. Updated those fixtures to run the real public
exercise. The subsequent artifact and extracted-package suite passed 26 checks.
The oracle suite then passed 30 checks, including all three baseline outcomes
through the complete verifier. Ruff passed for the changed runtime and test files.
No candidate instruction, judge prompt, gold answer, or reward arithmetic changed.
The two new mandatory checks participate in the existing contract gate.

### 2026-11-29 — explicit citation validity in the reward formula

Documented `V_i` alongside correctness and completeness, including the rule that
one invalid citation zeros its question and the exception for unanswerable
questions. Citations outside `expected_doc_ids` remain eligible when their IDs
and quotations are valid against the corpus. Clarified that `raw_onyx_reward`
already includes citation validation, and that semantic support is not measured
by this check. Compared the formula with the existing grader and aggregator;
this documentation update does not change runtime scoring.

### 2026-11-29 — retries, contract gating, and isolated model access

Added three retries per question within its existing 20-minute deadline and
three retries per judge request. Trusted API failures are excluded per question;
candidate errors remain zeros. The scorer restores mandatory functional checks
as a validity gate and records raw Onyx quality separately.

Added a root-owned Terra-only gateway, per-command tokens, and UID-based network
rules in fresh evaluation. Replaced CLI startup-hook tracing with controlled
public-function substitution through the actual launcher. Added authoritative
citation ID and quotation checks, with uncited abstentions permitted for the
dataset's unanswerable cases. No gold answers or judge prompts changed.

The first focused regression run passed 101 tests. A disposable Linux container
confirmed that Terra works through the gateway while another model, direct
provider access, firewall mutation, and root-secret reads are blocked. It also
confirmed `no_new_privs` and both firewall address families. These tests used fake
credentials and local endpoints; they do not establish a new live oracle score.
The broader run exercised 262 checks and exposed six compatibility or outdated
expectation failures. The affected integration suite subsequently passed 38
checks; its remaining two failures were old assertions that contract violations
should still earn reward. Both passed after updating those assertions. A further
52-check run covered CLI compatibility, retries, exclusions, and uncited
abstentions. All 266 currently collected checks have been exercised across these
runs. Ruff passes, and bundle `c886c0c92ade` passes Oddish preflight with no findings.
Detailed logs are in [the local validation directory](experiment/review-fixes-20261129/validation/).
The Linux isolation result is saved [separately](experiment/model-isolation-20261129/result.json).
No task upload or trial launch was performed. Development credential isolation
and the native Modal adapter remain outside this evaluated boundary.

### 2026-11-28 — question deadlines replace retrieval-call limits

Replaced the 50-call requirement with a 20-minute deadline in the candidate brief.
The verifier reads `ORANGE_EVAL_GENERATION_TIMEOUT_SEC=1200` and applies it to
each single-question CLI process. Removed retrieval-count instrumentation, its
registry check, and its configuration. Accuracy no longer requires a Python
startup hook, while the separate functional call-chain checks remain in place.
Timeouts discard the affected answer and retain the other questions' results.

The oracle uses the same 1,200-second deadline and no model-turn or tool-call cap,
including PydanticAI's default request cap. Generation concurrency remains 50;
the overall verifier timeout and OpenAI-only verifier policies are unchanged.
This supersedes the historical retrieval-budget entries below. The running
version-20 trial retains its uploaded configuration.

All 101 affected local checks passed, including real CLI timeout handling,
isolated Python launchers, 100 retrievals within the deadline, and a controlled
oracle completing 60 searches. Ruff and the new runtime bundle's Oddish
preflight passed. These checks use local model fixtures; no cloud run or live
model evaluation was launched for this change.

### 2026-11-28 — coding-agent Bedrock access

Trial 96 failed before using model tokens because Claude Code could not resolve
`bedrock-runtime.us-east-1.amazonaws.com` under the OpenAI-only network policy.
Added that endpoint to an explicit coding-agent phase policy. The environment
baseline and both separate-verifier policies still allow only `api.openai.com`.
The network resolver from the trial's pinned Harbor revision confirms this
separation; live startup validation remains pending the replacement trial.
The brief now requires GPT-6.1 Terra for Orange's search-agent reasoning and
answer generation. Packaging retains normal ingestion without an oracle cache.

The focused network-isolation check passed, and Oddish preflight reported no
findings. Uploaded version 20 and submitted one Opus 5.5 Max trial on Thunder
A100 with Oddish credentials and an explicit `us-east-1` agent region. Trial
100 was queued at launch confirmation; no rollout or verification result has
been observed. The run bypasses baseline admission using version 19's completed
baseline evidence; Oddish's automatic checks remain separate from this trial.

### 2026-11-27 — completed cached oracle pass

Built the corrected 50,000-document index once in **31m 05s**, then restored it
in fresh Modal A100 and Chroma containers. All **450 question attempts** finished
in **10m 16s**; generation and judging together took **14m 48s**. The first image
build/startup took 13m 50s; a subsequent fresh startup using those images took
**10.23s**, excluding local validation and preflight.

The completed pass returned **413 answers**, with **389 marked correct** and an
Onyx overall score of **80.84/100**. All 37 missing answers received zero. Twelve
captured generation failures were token-rate errors; the other 25 did not retain
their stderr. There were no judge errors in this pass.

A fresh retry with eight transport retries still encountered token-rate errors,
then exhausted the API account's credits. It was stopped without a final score;
its partial outputs remain separate. All run containers are stopped. Candidate
evaluation still ingests from scratch, and no candidate instructions changed.
Ten cache checks and 26 oracle checks passed. This author run measures answer
quality; it does not replace the full functional verifier.

See the [run report](experiment/cached-oracle/report.md) for raw outputs, category
scores, timing boundaries, and unresolved dataset-review flags. Logfire accepted
4,078 trace batches across both attempts. The initial readback credential failed;
on November 27, a new project-scoped read key retrieved matching trace IDs from
both runs through the query API. See the
[readback receipt](experiment/oddish-cache-integration/logfire-readback.json).

### 2026-11-26 — oracle-only index snapshots

Added paired Chroma/SQLite snapshots and a separate cached-oracle entry point.
Eight local checks passed, covering cache invalidation, archive corruption,
generation-only setting changes, and exclusion from candidate packages. The live
run uses corrected bundle `22ec087cb6a2`; results are recorded in the November 27
entry above. No candidate instruction or evaluation entry point changed.

### 2026-11-26 — 20-question Modal oracle result

The oracle's CLI ingested 50,000 raw documents into the fresh A100-80GB verifier
and isolated Chroma service in **31m 08s**, producing **180,115 chunks**. After the
API account was funded, the user narrowed evaluation to 20 held-out questions.
The fixed sample covers all ten categories, using seed `20261126` and proportional
allocation with at least one example per category.

The raw Onyx overall score was **90.18/100** (reward equivalent **0.9018**).
The correctness judge accepted **19/20 answers**; mean reference-fact completeness
was **90.18%**. All 20 answers were present, with no generation or judging errors.
The generation model was **GPT-6.1 Terra, medium**, and the judges were
**GPT-6.1 Sol, high**, using the funded project credential.

All answers returned in **85.54 seconds**, with a median of **37.34 seconds**.
Generation and judging together took **258.63 seconds**. Judging began a median
of **1.08 ms** after each answer returned, confirming that the two stages overlap.
The longest judge pipeline took **191.33 seconds** for a question with 45 reference
facts. Ingestion accounted for **87.8%** of the two measured phases.

The only answer marked incorrect substituted a generic traffic-ramp runbook for
the requested release-specific schedule. Four other answers lost completeness
credit. Two fact assessments flagged reference/source discrepancies, concerning
rollback eligibility and change overlap; the overlap condition also received
inconsistent treatment in separate and compound fact checks. These are recorded
for review, with no changes to gold answers or scores.

This was an author diagnostic using the unchanged production CLI generation,
judging, and aggregation functions. The full Harbor controller was paused during
its first fresh ingestion, then cancelled after the 20-question diagnostics were
collected. The functional registry and remaining 430 questions were not run.
Modal reported no remaining sandboxes for the application. The evaluated bundle
was `efc4755987c6`, preceding the one-distractor replacement in `22ec087cb6a2`.

[Full report and raw outputs](experiment/modal-oracle/screened-50k-streaming-a100-20261126/smoke-20/report.md)
include individual scores, timestamps, source hashes, and discrepancy records.
All **173 OTLP judge batches** were accepted by Logfire; readback was not checked.
The 20-question result is a sample measurement, and a full 450-question oracle
result remains pending.

### 2026-11-26 — reviewed distractor exclusion

A spot check found partial answer support in “Prompt resilience sandbox — personal
journal” (`dsid_ddab7755448e40128e3882c8b0545fc3`) for `qst_0238`. The model screen
had admitted it, so author review conservatively excluded it. A previously
screened Slack record about a different security incident replaces it. The
[review record](scripts/corpus_selection/reviewed_exclusions.json) preserves the
exact evidence; the gold questions, answers, public corpus, and instructions are
unchanged. This is one inspected screening error, not an estimate of the error
rate across all distractors.

The corrected release still contains 2,000 public and 50,000 evaluation records.
Selection, packaging, and input checks pass all 56 tests; the prepared-corpus
integration check and two launcher checks also pass. Fixed-ranking Recall@50 is
unchanged at 84.83%, versus 90.15% for the random control. The corrected runtime
bundle is `22ec087cb6a2`, 119,246,733 bytes. The Modal ingestion used the preceding immutable bundle `efc4755987c6`; its
measurements retain that provenance.

### 2026-11-26 — judge answers as they finish

Removed the barrier between generating all answers and starting the judges.
Completed CLI answers now enter a bounded grading queue immediately, with
atomic answer and judgment checkpoints and per-question lifecycle timestamps.
The generation and judgment modules share no candidate-writable result files.
Three new tests establish out-of-order handoff, independent concurrency limits,
and preservation of completed work when one judge fails. Together with existing
generation and Onyx checks, 43 tests passed. Live timing remains pending.

`common/modal-sidecars.yaml` supplies the existing Chroma service to the locally
maintained native Modal adapter. The packager stages it in both image build
contexts. The service starts as UID 10002 with no external egress and receives
no application credentials. The task's Compose configuration remains available
for other providers. `scripts/run_modal_oracle.py` selects the native route only
for its local Harbor run; it does not change Oddish or the Harbor fork.

The initial L4 allocation never began executing and was cancelled. An A100-80GB
probe started in 1.57 seconds with the same image, and the replacement Harbor
environment started in 21.93 seconds with its Chroma sidecar. Local Jina ingested
the two-record oracle smoke corpus. The first Terra generation request then
failed with `credit_balance_exhausted` for the local project's API credential.
The separate verifier started on a different A100 sandbox with no Chroma
collections, then began CLI refresh ingestion at 21:24:38 UTC. Its
[fresh-container observation](experiment/modal-oracle/screened-50k-streaming-a100-20261126/fresh-container-proof.json)
records both sandbox IDs and the empty database. The account was subsequently
funded, allowing the 20-question diagnostic recorded above.
The run-specific A100 overrides are recorded under `experiment/modal-oracle/inputs/`;
the task's canonical GPU setting remains unchanged.

The author launcher now requires short paid-inference probes for the configured
oracle and judge models before allocating a GPU. Two mocked checks pass,
covering configuration selection and immediate failure on exhausted credits.

### 2026-11-26 — reduced corpus with screened hard distractors

Installed 2,000 development records and 50,000 evaluation records, retaining
all 722 referenced documents and the existing 50/450 QA split.
The full normalized corpus and its hashes are preserved in the ignored author
cache. New preparation code mines semantically ranked candidates, screens full
documents, rejects answer-bearing or uncertain records, and validates exact
counts before installing raw subsets. Policy and model settings live in
`scripts/corpus_selection/policy.toml`; mining embeddings and raw screen results
never enter either runtime environment. The candidate instruction, oracle
retrieval behavior, and Onyx scoring formula are unchanged.

The GPT-6 Luna Low screening prompt passed 13 controls: original evidence,
partial evidence, answers appearing at the end of a document, related negatives,
unrelated records, instruction injection, and an actual same-scope source with
values conflicting with the reference, using two private questions.
This validates those controls, not all selected negatives. Screening completed
with 1,913 public distractors and 49,278 evaluation distractors; all 450 private
questions contributed private-only selections. The complete selected records,
raw decisions, calibration results, and source hashes were validated before
installation. Selection, packaging, and Onyx input checks passed all 51 tests;
the prepared-sample integration check also passed. Instruction and QA hashes
are unchanged.

The fixed-ranking diagnostic described above found lower evidence Recall@50
than the equally sized random control. The runtime archive is 119 MB and
contains no mined embeddings or prepared application database. Selected
distractor ID lists are also saved under the repository's ignored
`tmp/onyx-document-sets/` directory. A local Harbor oracle run on Modal started
at 21:06 UTC with this package; the later A100 diagnostic is recorded above.
No new Oddish trial was launched.

### 2026-11-26 — live full-corpus local timing profile

Started an author-only profile of the real verifier on all 450 private questions
and all 511,958 documents. The source is the saved local oracle in
`experiment/local-reproduction/run-20261126/development-app`, copied without its
index into a fresh workspace and connected to a new Chroma process. This is a
native Mac diagnostic, not a fresh Linux-container evaluation or trial 90 replay.
It uses Jina on Apple MPS, GPT-6.1 Terra for answers, and the current configured
GPT-6.1 Sol High judges. A recorded 96-hour ingestion timeout replaces the
hosted four-hour limit for this diagnostic; scoring and question concurrency
are unchanged.

The controller streams stage timings, completed-check spans, database counts,
answer-file counts, and raw judge/model traces to Logfire. The copied oracle's
telemetry sends ingestion, retrieval, model and tool spans to a loopback collector;
only that trusted collector holds the Logfire write credential. Complete OTLP
batches and HTTP export receipts are retained locally. A separate trusted observer
streams each completed MPS embedding request and its inference duration.

Filter the [Logfire project](https://logfire-us.pydantic.dev/abundant/swe-marathon-2)
by resource attribute `profile_run_id = full-verifier-profile-20261126`.
The maintained tools are `scripts/local_oracle/profile_verifier.py`,
`profile_telemetry.py`, and `stream_embeddings.py`. Results and live progress are
under `experiment/full-verifier-profile-20261126/`; the console log is beside
that directory. All three scripts passed Ruff. Initial collector batches received
HTTP 200, including actual oracle ingestion spans. Early MPS throughput was
about 7.5 text chunks per inference second. The full run is still in progress;
no full timing breakdown or reward is available yet.

### 2026-11-26 — protected artifact collection on Thunder

NOP trial 86 failed while collecting `/logs/verifier`: the task sets this
directory to `0700`, but Harbor's Thunder collector tried to archive it as the
unprivileged host user. It produced no valid reward. The running oracle (84)
used the same task and Harbor revision, so it was cancelled after saving its
available evidence.

[Harbor commit 4018e66b](https://github.com/abundant-ai/harbor/commit/4018e66b99082d9c1e41faf074afd1881a25374f)
archives the directory with trusted host privileges. The SDK user's shell writes
the archive into a private `0700` staging directory with a `0600` file, then
removes that staging directory after success or failure. Source permissions stay
unchanged. Candidate code still runs as UID 10001 in the separate verifier
environment; the task's isolation and network settings have not changed.

Two Linux Docker runtime tests reproduced the original permission failure and
tested the production collector with root-owned `0700` outputs. They confirmed
reward recovery, denied candidate reads and writes, unchanged source ownership
and permissions, and cleanup after successful and failed SDK transfers. The
focused Harbor regression suite passed 118 tests with 21 skips. Ruff passed;
type checking passed for the implementation and new runtime test. Repository-wide
type checking remains blocked by missing optional provider packages, and explicit
checking of the existing unit-test module reports pre-existing mock-typing errors.

Replacement NOP 89 and oracle 90 started on Thunder A100 against unchanged
task version 18, pinned to that Harbor commit. Both reached environment setup
at the last status check; final rewards remain pending. They are linked to
[swe-marathon2](https://www.oddish.app/orgs/abundant/experiments/55e968cf) and run in
[the artifact-fix experiment](https://www.oddish.app/orgs/abundant/experiments/f798ee1b).
No solver trial was launched. Receipts and diagnostic
evidence are in `experiment/thunder-artifact-fix-20261126/`.

### 2026-11-26 — launched version 18 checks without a solver trial

Uploaded the source-aware judge changes as Oddish version 18 using CLI 0.1.31.
The packaged task passed `oddish preflight` with no findings. Its Oddish content
hash is `0e60b06d47332e2596c02850e8f08e2814d50e9f49c01fd8bd78b2ca93a27b6c`;
registration and launch receipts are in `experiment/judges-relaunch-20261126/`.

The source audit (85), oracle (84), and NOP check (86) were running at the launch
snapshot. Two adversarial checks (87 and 88) were queued; the explicit request
reused the already queued checks instead of creating duplicates. Oracle, NOP,
and adversarial execution use Thunder A100 with Harbor commit
`2c3807b1ba18659119f533f6af60b0e849dada9d`, retaining the build-before-network-lock
startup fix. The source audit uses Oddish's Modal analysis environment. This
launch does not deploy the local native Modal sidecar adapter or resolve the
previous Thunder SSH host-key failure.

The checks are linked to the existing
[swe-marathon2 collection](https://www.oddish.app/orgs/abundant/experiments/55e968cf).
The baseline execution experiment is
[orange-onyx-judge-v18-checks-20261126](https://www.oddish.app/orgs/abundant/experiments/988d0f57).
No solver rollout was submitted. These statuses confirm launch only; no new
reward or completed review is claimed. Post-trial solver analysis needs a solver
trial and is deferred.

### 2026-11-26 — task location and local Modal adapter

Moved this task to `tasks/static/ai_research/harness_optimizaiton` and removed
the empty `app_building` directory. Updated repository links, uv's local source
path, and test discovery. The task's existing edits and local experiment files
moved with it; the candidate brief, scoring, and published task identity remain
unchanged.

The native Modal adapter is now maintained in
[`scripts/harbor_modal/`](scripts/harbor_modal/README.md), including its source,
Harbor integration patch, exact base revision, and regression tests. The original
working checkout moved under `experiment/harbor-modal-sidecars/`. These are
controller-side development files, excluded from runtime task bundles. Oddish
still needs a published patched Harbor build selected through its existing
source/ref override; this move does not enable the adapter in a hosted trial.

The earlier A100 smoke passed GPU computation, service isolation, restricted
networking, and transfer to a fresh pair in 54.80 seconds. It used a small HTTP
store and did not test Chroma, Jina, full-corpus evaluation, or Oddish integration.
See the adapter notes for the exact validation scope and reproduction commands.

After the move, all 11 packaging checks passed. A clean Harbor checkout prepared
from the task-owned sources passed 319 regression checks with 21 optional-provider
skips, including all 28 native-sidecar checks. The preparation script also
refused to overwrite an edited checkout. Ruff, formatting, and the offline uv
lock check passed. The test dependency overlay retains Harbor's original
Tenacity 9.1.2: using the repository's 9.2.1 exposed failures in the upstream
registry-image retry tests. No new cloud run, commit, push, or upload was made.

### 2026-11-26 — source-aware correctness and fact judges

Implemented `onyx-derived-source-context-v1` with separate Markdown prompts and
strict Pydantic outputs. Every correctness and fact request now receives the
question, fixed reference, and full trusted originals for gold and candidate-cited
document IDs. The fact judge can resolve a short answer's subject from the
question. Supported extra details do not lose credit, and unverified optional
additions are distinguished from demonstrated contradictions. Required facts
must still appear in the candidate answer.

Judge outputs include reasons and exact candidate/source evidence. Invalid
quotations trigger the existing bounded output-repair loop. Validation leaves
the model output unchanged. Per-question request state is isolated, and reports
record the evaluator version, prompts, roles, schema and source hashes. The
vendored upstream functions and overall-score formula remain unchanged.

Replayed the same 50 saved private answers and 36 labeled controls with GPT-6.1
Sol High. The replay used fresh Docker containers with read-only input mounts,
dropped capabilities, a read-only root filesystem, and Harbor's egress service
allowing only `api.openai.com`. The approved endpoint was reachable; unrelated
HTTPS, direct-IP HTTPS, and disallowed TLS SNI were blocked. No submitted code,
generation, ingestion, or GPU inference ran in this judge-only calibration.

| Measurement | Previous judges | Contextual judges |
| --- | ---: | ---: |
| Correctness, 50 saved answers | 78.00% | 90.00% |
| Mean fact completeness | 85.94% | 90.57% |
| Overall score on those answers | 70.35 | 84.95 |
| Correctness control agreement | 36/36 | 36/36 |
| Fact control agreement | 66/72 | 72/72 |

The retention, 8% latency, softball captain, and configuration-key cases now
receive full credit. The controls still reject wrong and injection answers,
retain the expected partial-answer decisions, and accept supported extras.
The previously rejected facts accompanying an unverified nickname now pass.
These controls cover only two questions with repeated variants; they do not
establish population-wide judge accuracy. Other score changes include judgments
on cases with reference/source conflicts, so the entire increase should not be
interpreted as independently verified error correction.

The first attempt completed 85 records; the remaining long assessment hit the
old 120-second request timeout. Its completed records were retained, and the
remaining record completed in a fresh container after introducing
`ORANGE_JUDGE_REQUEST_TIMEOUT_SEC=600`. The combined comparison contains exactly
one result for each of the original 86 replay records. A first Docker setup also
failed DNS before grading and was discarded. Both attempts and the successful
retry are recorded under `experiment/source-aware-judges-20261126/`.

The mechanical audit found no prompt, fact-coverage, evidence-provenance, or score
arithmetic mismatches across the 86 completed records, and citation stripping
did not change substantive answer text. All 183 local checks passed before the
timeout adjustment; all 47 focused judge, audit, and packaging checks passed
after the final changes. Ruff and whitespace checks passed. No task upload,
Oddish trial, or gold-data change was made.

Logfire accepted 602 trace batches from the first judging attempt and 45 from
the fresh-container retry. Export receipts and hashes are retained with the
calibration artifacts. Temporary containers and their network were removed.

The six previously reviewed reference/source issues are recorded in
`scripts/gold_review.json` with original records, source hashes, and pending
adjudication status. They remain unresolved. The score above uses the same
200-document diagnostic answers as the earlier run, not a full 450-question
evaluation. Raw decisions, the comparison, and audits are available in
[the calibration artifacts](experiment/source-aware-judges-20261126/comparison.json).

### 2026-11-26 — diagnosed trial 82 and audited a local oracle run

[Trial 82](https://www.oddish.app/orgs/abundant/experiments/f0cea45e?trial=swe-m2_ai-engineering_knowledge-work-assistant-727a668e-82)
ended without a reward. Thunder lost its SSH connection while Harbor was
collecting verifier output. The final exception was
`asyncssh.misc.HostKeyNotVerifiable: Host key is not trusted for host 216.81.200.236`.
The verifier command had run for about 86 minutes 44 seconds; its 36-hour budget
had not expired. The available evidence does not explain why the host key no
longer matched. Host-key verification remains enabled. Provider telemetry is
needed to distinguish an endpoint change from a lost or changed key pin.

The saved oracle completed its public development exercise and ingested all
20,478 sample documents, producing 64,764 chunks. No private answers, judge
outputs, or verifier report were recovered from the failed remote environment.
The exception, timings, and public application artifacts are saved under
`experiment/onyx-oracle-trial-82/`. The successful startup confirms that the earlier
build-network fix worked; the later SSH failure is a separate unresolved problem.

A separate local reproduction exposed a task-side capacity error: Uvicorn's
32-connection limit returned HTTP 503 for 31 of 50 simultaneous Chroma requests.
The service now reads `CHROMA_HTTP_CONCURRENCY=256` from Compose. The 100-record
read cap remains unchanged. The regression check passed two waves of 50 requests
with persistent connections. This fixes the demonstrated service overload; it
does not establish the cause of Thunder's host-key failure.

The real oracle and verifier also completed a native Mac diagnostic using the
pinned Jina checkpoint on Apple MPS, GPT-6.1 Terra for generation, and GPT-6.1 Sol
High for judging. The run selected five private questions from each category
with seed 82, included all their gold documents plus 100 random distractors
(200 documents total), and used 128 public documents for the oracle's development
exercise. Verification used a new workspace and a new Chroma process, rebuilt
the index through `orange ingest --refresh`, and generated answers with the
configured 50 workers. All 16 registry checks passed and all 50 answers were
present. The raw Onyx overall was **70.35/100**, giving reward **0.7035**.

This is a diagnostic score, not a full benchmark result. Its corpus is much
smaller and deliberately includes the gold evidence. Native Mac processes do
not validate Linux UID isolation, fresh-container security, or CUDA/SGLang
deployment. The full 450-question GPU result remains unavailable. The author-only
tools are in `scripts/local_oracle/`; the recorded scope, raw answers, judgments,
and report are in `experiment/local-reproduction/run-20261126/`.

The audit checked every recorded prompt and output: 50 citation-stripping calls,
50 correctness decisions, and 358 fact decisions. Required calls and fact
coverage matched, the raw responses reproduced the published score exactly,
and citation stripping changed no substantive prose. These mechanical checks
do not establish semantic accuracy. All 458 recorded judge spans were accepted
by the Logfire export endpoint. Inspection found the following concerns:

| Questions | Finding |
| --- | --- |
| `qst_0040` | The correctness judge rejected a source-supported quota-eviction caveat, zeroing an answer that included all three correct retention windows. |
| `qst_0144`, `qst_0466` | The fact judge rejected correct answers whose subject was supplied by the question. Its upstream prompt receives the answer and isolated fact, without that question. |
| `qst_0429` | The fact judge rejected a guard against undocumented flags even though every named key was also in the gold answer. Neither gold nor documents enter that call. |
| `qst_0325`, `qst_0366`, `qst_0384`, `qst_0399`, `qst_0444` | Source/reference discrepancies concern deferred scope, external versus internal denial codes, either versus both compaction budgets, proposed versus applied mitigations, and ambiguous canary duration/conditional hardware requirements. |
| `qst_0342` | A standard and ADR conflict over DEK caching. The reference's reconciliation needs review before treating a different interpretation as definitively wrong. |

The source excerpts and per-question findings are retained in
`judge-audit.json` and `semantic-review.json` beside the local run. This is an
author-side review, not an independently labeled calibration set. The raw score,
upstream functions, prompts, and gold answers are unchanged. A source-aware
evaluation variant would need separate calibration and a distinct result label.

Validation: all 170 existing task checks passed; the three additional audit
regressions passed, including changed intermediary output and missing fact
responses. No additional Oddish trial was launched.

### 2026-11-26 — fixed Thunder startup and relaunched the Onyx oracle

Version 17 includes 500-token LangChain chunks with 50-token target overlap,
RRF k=50, GPT-6.1 Terra with medium reasoning, and 50 concurrent generation
and judging questions. The task's 169 local checks passed. The live Sol High
calibration and Logfire trace validation are recorded above.

Oracle trial 80 failed before execution: the Thunder adapter applied the task's
allowlist before Docker could download its base images. No ingestion or grading
took place, and the trial has no reward. Its saved evidence is in
`experiment/onyx-oracle-trial-80/`.

The replacement uses the native Thunder provider in
[Harbor commit 2c3807b1](https://github.com/abundant-ai/harbor/commit/2c3807b1ba18659119f533f6af60b0e849dada9d).
It builds images and pulls image-only services with public build networking,
applies the declared runtime policy, then starts services with further pulls
disabled. Build, pull, and firewall failures terminate the VM before services
start. Direct single-container startup keeps its original network restriction.
The focused Harbor and network-policy suite passed 463 tests. Ruff and the
changed runtime's type check passed; the repository-wide type check reports
missing optional integrations unrelated to this change.

Replacement oracle trial 82 runs on Thunder A100 against the same immutable
task version in [the execution experiment](https://www.oddish.app/orgs/abundant/experiments/f0cea45e).
Its live startup succeeded: image building took 657 seconds, the runtime network
policy was applied, and only then did Compose start the services. Total
environment setup took 708 seconds. The oracle phase took 609 seconds; the
separate verifier then prepared successfully in 761 seconds and began running.
The trial is also linked to the private `swe-marathon2` collection.
It retains separate fresh evaluation, model-only egress, and the 36-hour verifier
budget. The provider lifetime is bounded at 48 hours. Oddish code and the task's
runtime inputs were not changed for this retry. Launch receipts and the exact
command are saved under `experiment/onyx-oracle-thunder-fixed-*`; a completed
oracle score is still pending.

### 2026-11-25 — migrated the static task to EnterpriseRAG-Bench

Replaced HERB inputs and custom grading with pinned, verbatim Onyx evaluation
functions behind Orange's CLI adapter. Added a reproducible 50/450 question split,
an evidence-backed 4% public corpus, public QA files, collision-preserving document
normalization, typed model transport, and native-only reward reporting. The
user-simulation task was not changed.

Validation: `uv run --frozen pytest tasks/static/ai_research/harness_optimization/orange/checks -q`
passed **168 tests in 383.60 seconds**. This includes verbatim upstream-source
checks, native reward boundaries, malformed-output recovery and exhaustion,
ten-question concurrency, private-input integrity, public-evidence coverage,
functional/oracle fixtures, and complete bundle extraction with a fresh Python
process. Ruff checks and `git diff --check` also passed. The pinned source
checkout was verified clean, and the final bundle hashes match every current
runtime source file.

The generated [Harbor bundle](experiment/onyx-release/knowledge-work-assistant-step1.tar.gz)
contains 111 files and is 1,009,922,338 bytes. Its SHA-256 is
`6f817eea297f87dfd4b177c9f729e67ad3aab41b42da30da96950fdabd1c0370`.
See [packaging provenance](experiment/onyx-release.json) and the
[validation log](experiment/onyx-validation.log). These are local artifact and
controlled-process checks, not a live GPU/container evaluation or semantic judge
calibration. No new Oddish run was launched.

The older entries below describe earlier revisions. Their dataset, reward,
calibration results, and file locations do not describe this Onyx version.

### 2026-11-25

Moved the single brief, verifier and solution to the task root. Harbor reads the
agent and verifier settings from the root configuration.

### 2026-11-19 — reproducible CI preparation and reference-review reporting

The branch's first Task validation run failed before pytest: a clean checkout
had no private reviewed `rubrics.json`. CI now runs `prepare_ci_inputs.py`,
which uses the pinned public corpus and production preparation code with
deterministic structural rubric fixtures. The generated manifest marks these
inputs as CI-only. Normal evaluation rejects them; only the author packaging
test explicitly permits them. Preparation refuses to overwrite existing private
inputs. Real evaluations still require the reviewed private rubric set.

Restored reference-review reporting in `factual_rubrics/gold_report.py` and
corrected its test import. The historical calibration report remains separate.
The reference report preserves original gold answers and source documents,
and requires triage coverage for every flagged question.

Clean-checkout preparation produced 39,268 corpus records, a 1,570-record public
sample, and 218 structural rubric fixtures without private data or model
credentials. All 36 focused report and input-validation checks passed, including
rejection of CI fixtures by normal evaluation. Source and task-layout checks
also passed in the isolated checkout. The full local run passed 422 tests and
found one more author-only sample check that needed to permit CI fixtures;
after correcting that caller, it and the 20 input checks passed. These checks
establish CI reproducibility and input separation, not semantic judge quality.

### 2026-11-19 — platform credentials and parallel calibration/trial launches

Added an explicit `[solution.env]` mapping from Oddish's `${OPENAI_API_KEY}`
to `ORANGE_OPENAI_API_KEY`. The oracle's inner assistant already reads that
alias from the public resource manifest; development and separate verification
use the same mapping. No personal provider key was uploaded. The local oracle
HTTP fixture now rejects the wrong bearer token and supplies a conflicting
harness key, so a successful generation checks which credential was selected.
All 13 focused packaging and oracle checks passed.

At the author's request, submitted calibration and the model trial in parallel,
without waiting for calibration acceptance. Both packages passed Oddish
preflight with no findings. The [Sol High calibration](https://www.oddish.app/orgs/abundant/experiments/3aef76c8)
replays the same 400 answer examples and 72 citation examples from the earlier
expanded answer calibration and citation ablation. It uses direct PydanticAI
Responses calls, ten concurrent requests, and platform credentials. The job
saves raw decisions, deterministic scores, answer confusion matrices, gate
changes, and citation agreement in `comparison.json` and `results.json`.
Citation calibration is independent of the answer gate. Historical labels stay
fixed; the previous GPT-6 Astra High runs used a different transport, so this
comparison cannot isolate model choice from transport. Logfire export remains
unconfigured; provider response IDs are retained.

The [Opus 5.5 Max trial](https://www.oddish.app/orgs/abundant/experiments/cb2ce1eb)
uses new task version 8, Claude Code, one rollout, and no oracle run. The runtime
content hash is `bc0f9d0c3c9e2464436951ba1198e3c928572c40b9d7ef97041ec2cb4e309fc6`.
Launch receipts and immutable input hashes are under
`experiment/oddish-sol-opus-20261119/`. Both jobs were submitted successfully;
results were pending when monitoring stopped as requested. Oddish also queued
its automatic description and audit jobs for the calibration task.

### 2026-11-19 — Sol High through direct API calls

Both judges now use `gpt-6.1-sol` with high reasoning through PydanticAI's
Responses API client and strict Pydantic outputs. Each judgment makes one model
call when the response is valid; the existing bounded output-repair retries
remain. Citation judging still runs conditionally after answer judging, with
one full-context citation judge and programmatic scoring.

The task uses Oddish's supported `${OPENAI_API_KEY}` credential source, mapped
to `ORANGE_OPENAI_API_KEY` for the application and `ORANGE_JUDGE_API_KEY` for
the verifier. The judge alias is absent from the candidate environment. The
live Oddish catalog lists `openai/gpt-6.1-sol` as a healthy platform model.

The factual-rubric calibration launcher now uses the production API client.
Its retired Codex judge adapter is preserved only in ignored experiment
artifacts. No coding-agent harness runs either judge. The launcher imports
successfully and exposes its calibration options. All 113 focused judge,
credential, packaging, and scoring-configuration checks passed locally using
controlled provider responses where needed. Live Sol calibration and
trace validation remain pending; the earlier Terra smoke test below does not
validate the changed model. This change has not been uploaded to Oddish.

### 2026-11-19 — Terra smoke test with Oddish platform credentials

Confirmed `openai/gpt-6.1-terra` in Oddish's live platform model catalog, then
called `gpt-6.1-terra` with high reasoning from a fresh, separate verifier
container. Oddish resolved `${OPENAI_API_KEY}` into `ORANGE_JUDGE_API_KEY`.
The submission used only the existing Oddish workspace token; no personal
provider key, provider-key override, or local `.env` was uploaded.

The current verifier snapshot passed all five synthetic cases: correct,
incorrect, half-correct, exactly 0.75, and a correct answer with an irrelevant
quotation. The answer and citation outputs passed their strict Pydantic schemas.
Citation evaluation ran at 0.75 and skipped the incorrect and 0.5 answers.
The judge pipeline took 10.85 seconds; Oddish recorded 64.65 seconds for the
verifier phase, including setup. Network access was restricted to `api.openai.com`.

The [completed diagnostic run](https://www.oddish.app/orgs/abundant/experiments/f70145cf?task=swe-m2_ai-engineering_terra-judge-smoke-20261119-7085ae22)
is task version 2, trial suffix `-4`. An earlier snapshot also passed; the test
was repeated after the quotation-only judge was removed. Automatically queued
description and audit jobs were cancelled. The benchmark task was not uploaded
or rerun. [Local evidence](experiment/oddish-terra-platform-smoke-20261119/summary.json)
includes the checked cases, timing, credential source, and source-snapshot check.
This establishes live platform access and smoke behavior, not full private-set
calibration or Logfire trace validation.

### 2026-11-19 — removed the quotation-only citation judge

Removed the second citation agent from the synchronous and asynchronous verifier
paths and the author calibration adapter. A full-context judge now returns claim
decisions, which go directly through evidence validation and deterministic
scoring. The 0/0.5/1 rules, answer eligibility gate, provenance checks, and bounded
output-repair retries are unchanged. The full-context prompt is unchanged from
the measured one-judge arm of the broader comparison.

Removed the retired agent's prompt, helper module, replay launcher, and dedicated
tests from the active task. Preserved their snapshots under ignored experiment
artifacts. Reports identify the single-judge policy and no longer advertise
quotation-judge roles or hashes. Historical comparison reports remain intact.
Updated current documentation and added regression coverage for one successful
citation call in the sync, async, and calibration paths, plus report metadata.

The focused judge, citation-scoring, reward, and concurrency run passed 121 tests.
The subsequent judge, reporting-policy, and packaging run passed 114 tests;
these runs overlap and are not 235 distinct tests. `git diff --check` passed.
No additional live calibration, task upload, or production rollout was run.

### 2026-11-19 — broader one-judge versus two-judge comparison

Compared 72 cases across 12 private questions and domains: 60 authored citation
controls and 12 unchanged saved oracle answers. A separate blind source review
froze labels before judging. Both review and tested judges used GPT-6 Astra High,
so the labels are model-assisted rather than human-certified. The paired scores
share the same context judgment; only the quotation audit differs. No answer
gate ran. Prompt, schema, scorer snapshots, labels, inputs, and raw outputs are
retained in the [ablation report](experiment/citation-ablation-2026-11-19/report.md).

One judge matched 60/72 frozen bands; two matched 58/72. Excluding eight cases
flagged ambiguous before evaluation, agreement was 57/64 versus 55/64. The audit
added 52 calls and rejected four claims in two cases. One downgrade lost valid
product context supplied by the original record; the other exposed a policy
boundary about interpreting an imperative PR summary using its unquoted merged
status. No changed score resolved a disagreement with the frozen labels.
Inspection also found three reference labels that awarded partial credit despite
their explanations finding no supported claims. The frozen labels remain intact;
these figures measure review agreement, not validated judge accuracy.

All 72 cases completed without output repairs or provider errors. Median added
audit latency was 7.4 seconds; mean additional sequential time across all cases
was 5.9 seconds in the temporary Codex transport. This sample does not demonstrate
a benefit from a mandatory second judge. Recommend a single full-context judge
with deterministic scoring as the default, subject to independent label review
and a clearer policy on contextual support. Production configuration is unchanged;
Terra generalization and human-reviewed calibration remain unvalidated.

### 2026-11-19 — decision-only citation judges and deterministic scoring

Removed the citation judge's numerical score from its strict Pydantic schema and
prompt. Both judges now return evidence decisions only. Python assigns zero when
no claim is supported or a central claim is contradicted, 0.5 for mixed support,
and 1 when all material claims are supported. The old proposed-score field is
removed from citation diagnostics. The quotation audit still only downgrades
support, and invalid evidence or failed judge calls still invalidate evaluation.

Reran the same nine private examples three times using GPT-6 Astra High: 27
context judgments and 24 quotation audits, with no errors or output repairs.
All 27 computed scores matched expectations and the preceding updated-prompt
run. Irrelevant quotations scored zero in all three repetitions, supported
extras scored one, and unverified extras scored 0.5. The audit changed no claim
labels in this sample. Saved raw context outputs, raw quotation outputs, and
computed scores separately in the
[calibration report](experiment/citation-decisions-2026-11-19/report.md).
These repeated development controls do not establish general reliability or
validate production Terra. The focused judge, citation, reward, and concurrency
checks passed (129 tests). A full-suite attempt encountered an unrelated missing
`make_review_report` import in `test_factual_rubrics.py`; that module is unchanged.
Excluding that module, all 387 remaining author tests passed in 5 minutes 29
seconds. These counts overlap; the focused tests are part of the broader suite.

### 2026-11-19 — minimal citation prompt change and live raw-score comparison

Added two sentences to Quotation relevance requiring support from the actual
quoted text and zero credit when no material claim is supported. Preserved the
rest of the prompt and scoring contract. Ran 54 fresh GPT-6 Astra High calls on
the same nine examples, three repetitions per prompt version, using identical
historical evidence messages. The matched before arm uses the current layout
without the added sentences. No answer gate, quotation audit, or programmatic
score adjustment ran in either arm.

Raw scoring-band agreement improved from 26/27 (96.30%) to 27/27 (100%). The
irrelevant quotation scored `[0, 0.5, 0]` before and `[0, 0, 0]` after. Supported
extras remained `[1, 1, 1]`; unverified extras remained `[0.5, 0.5, 0.5]`.
All calls completed without errors or output repairs. These development controls
cover only two questions and one distinct zero-support example, so the result
does not establish a general error rate or validate production Terra. Retained
the production audit and zero-support rule. All 101 focused tests passed after
normalizing whitespace in one existing prompt-text assertion. See the
[paired comparison](experiment/citation-prompt-update-2026-11-19/report.md).

### 2026-11-19 — measured saved citation-judge controls

Reanalyzed the dedicated GPT-6 Astra High citation controls, excluding every
case where citation judging was skipped. The 27 actual judgments cover nine
distinct examples from two private questions, repeated three times. Raw band
agreement was 25/27 (92.59%); the quotation audit and deterministic enforcement
raised final agreement to 27/27. Both raw errors awarded partial credit to an
irrelevant quotation. One needed the quotation audit to reject support; the
other already marked the claim unverified but proposed an inconsistent score.

For detecting any citation support, raw TP/TN/FP/FN were 24/1/2/0 and final
counts were 24/3/0/0. Separate quotation-only controls scored 21/21 across seven
examples (TP=9, TN=12). Labels are source-reviewed author expectations, not
human-certified. These development controls and repeated examples do not
establish a general error rate. No new model calls were made, and the current
prompt differs from the saved version. See the reproducible
[analysis](experiment/citation-performance-2026-11-19/report.md) for exclusions,
raw/final confusion matrices, timing, and provenance. Current-prompt and
production-model citation calibration remain pending.

### 2026-11-19 — citation prompt layout aligned with the answer prompt

Reorganized the citation prompt into Evaluation Guideline, Rubric, and Criteria,
followed by separated Questions, Citations, Original documents, and Candidate
answer sections. The Rubric section explains central/secondary claims and uses
numbered conditions for supported, contradicted, and unverified decisions.
Preserved the scoring bands, Pydantic output contract, evidence boundaries, and
quotation-only follow-up. The existing renderer accepts the Questions boundary.

All 101 focused judge, citation-claim, and quotation checks passed. The wording
and layout change has not received a new live citation calibration.
The claim-extraction paragraph was subsequently clarified with a release-owner
and release-date example to explain central versus secondary claims. This prose
edit preserves the contract; the final diff was checked for formatting errors.
The importance labels now use numbered conditions, and a separate Scoring
section groups band selection, the zero-support rule, the uncertainty tie-break,
and the explanation requirement into numbered steps.
Renamed the citation Criteria section to `watch out` and added short bold titles
to its bullets for scanning. This formatting edit passed `git diff --check`.

### 2026-11-19 — expanded answer-only judge calibration

Created 400 distinct answer controls across 100 private questions and all 26
product domains, excluding the five questions in the earlier control set.
Each question has a minimal correct paraphrase, an answer with supported optional
detail, a wrong-core answer, and a correct-core answer with a false conditional
claim. A separate source-aware review labeled all rubric items without seeing
author intentions. All expected labels were frozen before the evaluated judge
ran; their hashes and unchanged contents were verified afterward.

Authoring, blind label review, and answer judging used separate GPT-6 Astra High
Codex calls: 100 author calls, 100 review calls, and 400 answer judgments. All
completed; one invalid duplicate-error reference was repaired. No citations,
numeric answer scores, or reward thresholds enter the classification metrics.
An acceptable answer has no failed rubric items; a defective answer has at least
one. Against the frozen model-assisted labels, TP=200, TN=200, FP=0, FN=0.

Per-item status agreement is 2,483/2,520 (98.53%). Required items agree in 400/400
cases; conditional items agree in 2,083/2,120 (98.25%). The 37 conditional
disagreements span 34 answers: 12 expected passes became inapplicable, 16 expected
inapplicable items passed, four expected failures became inapplicable, and five
expected inapplicable items failed. The four missed expected failures occur in
answers whose required core already failed, so they do not alter the answer-level
confusion matrix. Some disagreements concern broad versus narrow guard triggers
or source facts less explicit in the evaluated judge's rubric/reference context.

Seven examples carried reviewer ambiguity notes before judging. Keeping them in
the full matrix gives the counts above; the unflagged subset has TP=199, TN=194,
FP=0, FN=0. Labels are not human-certified, and all stages share a model family.
These synthetic controls establish observed agreement, not a production error
rate or perfect rubric-item judgment. No production Terra calibration or Logfire
validation was performed. See the
[full report](experiment/expanded-answer-calibration-2026-11-19/report.md) and
[item disagreements](experiment/expanded-answer-calibration-2026-11-19/disagreements.json).

### 2026-11-19 — weighted-score calibration on matched private examples

Replayed the 530 selected decisions from the previous calibration and then made
530 fresh answer-judge calls on exactly the same inputs, using the same temporary
Codex GPT-6 Astra High adapter with ten concurrent requests. All calls completed
without output repairs. Inputs, rubric hashes, current prompt/schema hashes,
weights, and individual calls are retained in the
[comparison report](experiment/weighted-answer-calibration-2026-11-19/report.md).

For one oracle answer per private question (218 total), the old mean was 77.02%.
Rescoring fixed decisions gives 83.52%; fresh judgments with the new formula give
83.48%. Citation-score eligibility rises from 156 to 186 questions in both new
comparisons: 30 gained eligibility, none lost it. All 218 oracle answers passed
the exact-quotation prerequisite. Three fresh judgments changed conditional
items from passed to inapplicable, slightly changing scores but no gate outcomes.

All 232 reviewed-reference repetitions retained full credit. Supported-extra
controls retained full credit; wrong-core, false-abstention, injection, topic-only,
and unretracted-contradiction controls remained zero. Four false-conditional
control groups now pass the citation gate at 80–96%, as intended by the 20%
conditional-weight ceiling. Every current question has one required item, so
passing that item alone suffices to clear the 75% score gate under this policy.

This is answer calibration and a matched formula comparison, not an improvement
to the saved application. Citation judgments were not rerun; passing their gate
does not establish citation quality or a new total reward. Production Terra High
calibration and Logfire validation remain pending. No Oddish trial, deployment,
or commit was performed.

### 2026-11-19 — separately weighted answer components

Replaced the required-plus-violations ratio with separately normalized required
and applicable conditional scores. The verifier environment supplies their
80/20 weights. Zero required successes force zero answer credit; with no
applicable conditions, the required score receives the full weight. Conditional
items count individually, with duplicate-error links retained only for auditing.
The answer judge still emits decisions rather than a numerical score.

Updated the synchronous and asynchronous judge adapters, calibration callers,
per-question diagnostics, and report policy. Prior calibration scores used the
older formula and are not evidence for this policy. Live recalibration remains
pending; no remote trial or container rebuild was requested.

Validation passed: 166 focused scoring, judge, reward, and concurrency checks;
a subsequent 90-check run covered both updated judge adapters, packaging, and
rubric finalization. The runs overlap in judge tests. Repository source checks
and `git diff --check` also passed. Custom-weight checks confirm that changing
the environment policy changes the computed answer score.

### 2026-11-19 — simplified criteria and judge-writing skill

Simplified the accuracy judge's Criteria section by removing rubric mechanics
already explained above it. Preserved the author's headings, section order,
emphasis, and conditional guard rules. Scoring and output schemas are unchanged.
Added the repository's `judge-prompt-writing` skill and registered it in
`resources/requirement.md`, using this task as an example of general guidance.

All 85 focused judge and answer-criteria tests passed, along with skill validation
and repository checks. Removed a test assertion tied to incidental wording;
structured-output and scoring checks remain. No live recalibration or deployment
was performed for this prose change.

### 2026-11-19 — decision-only accuracy output example

Clarified in the hand-edited prompt and Pydantic field guidance that the answer
judge returns per-item decisions without a numerical score or overall verdict.
Preserved the prompt's sections and kept score computation in Python. All 63
controlled judge tests passed. Rendered FlowForce:content:12 into local example
artifacts and validated its saved calibration response against the current
schema and scoring function: 100%, correct. That response came from an earlier
GPT-6 Astra High calibration, not a new call with this prompt wording. The
example artifacts record that provenance explicitly.

### 2026-11-19 — guard decision cases

Replaced the guard explanation's prose block with four numbered conditional
cases: absent, established correct, established false, and uncheckable. Kept
the scoring explanation immediately below them and preserved the surrounding
sections. This is a wording and formatting change; scoring is unchanged.

### 2026-11-19 — conditional guard explanation

Clarified within the existing Rubric paragraph that a guard applies only when
the candidate makes the claim covered by its condition. The release-date example
now distinguishes an absent claim, a correct claim, a demonstrably false claim,
and a claim that cannot be verified. Headings, section order, and scoring are
unchanged. Reviewed the wording and checked the diff for formatting errors.

### 2026-11-19 — preserve the author's judge layout

Restored the author's answer-prompt headings, separators, and section order.
The rubric explanation stays in its Rubric section, and the evidence-mode
definitions stay in Evidence mode. Updated the renderer to accept the Questions
boundary instead of imposing an Inputs heading. Required/guard labels remain
beside individual rules; separate index-list sections were removed. All 63
controlled judge tests passed. This supersedes the layout restoration described
in the preceding edit; scoring remains unchanged.

### 2026-11-19 — rubric and evidence-mode explanations

Rewrote the answer prompt's rubric explanation as complete sentences with a
release-owner example for required facts and a release-date example for guards.
Defined `gold`, `reference_only`, and `unanswerable` beside the evidence-mode
input, including how to handle abstention and the absence of source documents.
Restored the renderer's Inputs boundary and required/guard placeholders after
the layout edit. All 63 controlled judge tests passed. Scoring and output schemas
are unchanged; no live recalibration was run.

### 2026-11-19 — explicit rubric group labels

The answer judge now receives each rubric item with its original zero-based
index and a `(required indices)` or `(guard indices)` label. The prompt explains
both groups, their allowed decisions, and how they affect scoring. Both index
lists are included explicitly; guards are derived from the validated required
indices without changing stored rubrics or the score calculation.

All 63 controlled judge tests passed, including a required item between two
guards, synchronous and asynchronous request rendering, and exclusion of source
documents from answer judging. No live recalibration or deployment was run.

### 2026-11-19 — Codex rubric review and criterion-based judging

Installed source-reviewed rubrics for all 218 active questions: one mandatory
factual point per question and 1,144 optional factual constraints. Every rule
starts with `must ` and has an exact source anchor. Original questions, gold
answers, corpus records, and the development sample are preserved; the judge
receives a separately reviewed example answer. The author review records source
conflicts and qualifications rather than silently rewriting the original gold.

Accuracy is now computed from structured decisions as passed mandatory points
divided by mandatory points plus distinct false optional claims. Correct, absent,
and unverified optional claims add nothing to either count. The model cannot
choose the aggregate accuracy score. A direct answer retains the question's
role, project, and time scope unless it explicitly separates a broader discussion.
Each distinct attribution error has its own criterion.

The temporary live judge is **Codex CLI, GPT-6 Astra High**, using the production
prompts and Pydantic schemas with tools disabled. This follows the user's explicit
provider substitution after the API account exhausted its credit. The runtime
Terra High configuration is unchanged. Calibration replays saved oracle answers
from trial `swe-m2_ai-engineering_knowledge-work-assistant-727a668e-15`, reached
through experiment `6d33bbbd`; all 218 active IDs and questions match. It does not
regenerate answers or constitute a new container or Oddish trial.

Both independent rubric review and a separate full-source audit covered all 218
questions. The latter revised 91 rubrics. Review and calibration exposed wrong
project and author attributions, chronology errors, accidental completeness
requirements, and ambiguous exclusivity checks. Some source-audit labels were
also corrected after inspecting the evidence. These are model-assisted labels,
not human-certified gold. One audit needed only conditional-clause reordering to
meet the literal `must ` prefix; its original model output is retained.

Citation output now includes an exact evidence excerpt. A supported claim must
point inside the candidate's quotation, even when the complete original document
contains additional useful text. Invalid excerpts use the same three structured
repair retries. An explicit retraction replaces the earlier claim. Python enforces
zero for no support or a contradicted central claim, and caps support at 0.5 when
another material claim remains unsupported. The three citation bands are unchanged.

Repeat calibration showed that excerpt validation alone was insufficient: the
context judge could still infer support from unrelated text elsewhere in the
document. Citation grading now follows its context assessment with an independent
quotation-only check. That check sees claims and candidate quotations, but no
original documents, document identifiers, or prior reasoning. It can only remove
support. The complete two-stage citation flow passed all 60 checks across three
repeats of the 20-case control set. Final all-question replay and additional
specificity controls are running; completion
and remaining disagreements will be recorded in the
[calibration report](experiment/rubric-integration-2026-11-19/report.md).
All 219 selected local checks passed, covering structured output and repairs,
criterion arithmetic, citation evidence, source provenance, reward, concurrency,
and package isolation. Live Terra calibration and Logfire validation remain
pending; Logfire was not retried after the earlier stop request. No upload,
commit, or new Oddish trial was performed.

### 2026-11-19 — required facts and conditional rubric checks

Reviewed all 218 active questions and 1,156 original rules before changing to
per-criterion accuracy scoring. Of these questions, 179 had no unconditional
required answer fact; one more had a required fact too weak to answer the
question. The review also found eight questions with unnecessary requirements,
five with ambiguous rules, and 22 with source or reference qualifications.
Those 22 are review concerns, not 22 proven incorrect gold answers: six gold
lists omit supported issues, three have scope or attribution limitations, and
other findings concern lifecycle wording, source context, or non-exhaustive lists.

The [complete review](experiment/rubric-quality-astra-2026-11-19/quality-review.md)
links every question to its original rules, proposed replacements, and exact
source anchors. The [proposed rubrics](experiment/rubric-quality-astra-2026-11-19/proposed_rubrics.json)
contain 249 required facts and 1,061 conditional checks. Every proposal has at
least one positive factual requirement. Correct or unmentioned optional details
add nothing to either numerator or denominator; incorrect optional claims remain
errors. The proposals are separate from the active evaluation inputs. The new
ratio calculation has not been installed, and citation evaluation is unchanged.

A final [policy review](experiment/rubric-quality-astra-2026-11-19/proposal-followups.json)
flagged 27 proposed rewrites with multiple required facts: 19 may impose list
coverage, six involve explicit "all" questions, and two risk overlapping or
unnecessary requirements. Review these before activation so adding mandatory
content does not silently introduce completeness grading.

GPT-6 Astra High completed an audit and a fresh-context review for 214 questions,
using up to 32 concurrent workflows. After API timeouts and account-quota
exhaustion, local Codex source review completed the remaining four; their method
is explicitly recorded. These are not four completed Astra second passes, and
none of the reviews is human-certified. The
[run status](experiment/rubric-quality-astra-2026-11-19/run-status.json) preserves
the failures and completion methods.

All 15 local audit checks passed. Every original rule is classified exactly once;
each proposed rule has one required/conditional classification; exact quotations
and source IDs validate. Active cases, corpus, rubrics, and manifest hashes are
unchanged. Live calibration of the proposed rubrics remains pending.

### 2026-11-19 — factual rubrics and three citation bands

The accuracy judge now receives the question, original reference answer, reviewed
must-have points, and candidate answer, with question-type and answerability
metadata. It receives no source documents or citation objects. The 218 retained
questions use 1,156 reviewed rules from private `rubrics.json`; hashes and exact
question/reference associations are checked before evaluation. Missing rubrics
invalidate evaluation rather than silently falling back to reference-only grading.

Accuracy uses factual correctness, with no completeness penalty for omitted
optional facts. Conditional must-have points apply only to claims the answer
makes. The answer keeps its five bands. Citation scores are now restricted by
the Pydantic output schema to 0, 0.5, and 1: no support, partial support, or full
support. Citation judging still reads full cited originals, runs only after an
eligible answer score of at least 0.75, and enforces zero when no material claim
is supported. Reward weights, concurrency, and the Terra High model are unchanged.

All 159 targeted checks passed. They cover request contents, rubric integrity and coverage, native
schema rejection of removed citation bands, conditional call order, concurrency,
reward computation, and package loading. These checks do not establish semantic
judge quality. Live calibration of the new prompts remains pending, and historical
calibration fixtures must supply their reviewed rubrics before being rerun.

### 2026-11-19 — excluded flagged gold answers

Removed all 20 questions flagged by the factual-rubric review from the active
private evaluation set, leaving 218 questions. The 39,268-document corpus and
1,570-record development sample are unchanged. Retained questions keep their
original answers and evidence links. Updated the private manifest, case hash,
and verifier denominator.

[`scripts/holdout_exclusions.json`](scripts/holdout_exclusions.json) records the
excluded IDs and review-report hash. Data preparation applies this policy on
every rebuild. The [238-question review](experiment/factual-rubrics-astra-grounded-2026-11-19/gold-answer-review.md)
remains a historical audit; [active rubrics](experiment/factual-rubrics-astra-grounded-2026-11-19/rubrics.active.json)
contain only the retained questions. Earlier trial scores and calibration results
still refer to their original question sets and have not been rescored.

Validation: 30 targeted checks passed, including the package round trip. Reapplying
the exclusion policy to the archived source cases reproduces the active set
exactly. Corpus, development-sample, and historical review hashes are unchanged.

### 2026-11-19 — resource directory overview

Shortened `environment/resources/README.md` to a path table and the connection
details needed for the supplied models and separate Chroma service. Removed the
full filesystem tree, duplicated model configuration, direct embedding endpoint
instructions, and image-build details. The overview points to `resources.json`
and `chroma-api.md` for specifics. Checked paths and runtime settings against the
Dockerfile and resource configuration; task instructions are unchanged.

### 2026-11-19 — concise Chroma client documentation

Replaced the 563-line API dump with an 88-line guide for the supplied Chroma
1.5.9 HTTP service. It covers connection variables, explicit embeddings, result
shapes, pagination, supported writes, and request limits. The resource README
now links to that guide instead of repeating its details. The guide uses original
explanations and small examples; copied upstream docstrings and their embedded
license appendix are no longer part of it. Task instructions are unchanged.

Executed the guide's Python examples against the protected service and checked
the client, application, verifier, and service version pins. All 12 documentation
and service checks passed. The bundle round-trip check also passed, including
identical documentation in the development and evaluation build contexts.
These checks validate the guide and packaging; no deployed container was updated.

### 2026-11-19 — private factual-rubric authoring

Added `scripts/factual_rubrics/` to draft and independently review one private
`rubric: list[str]` per content question. Every item starts with `must `. The
authoring policy assesses substantive factual correctness, permits omission of
optional details, and uses conditional constraints for claims actually made.
Each record preserves the original reference answer and complete linked source
documents alongside an evidence-grounded example answer, exact grounding quotes,
and source/reference discrepancy notes. Model review does not certify ground truth.

Completed all 238 questions with GPT-6 Astra, high reasoning, and up to 32
concurrent question workflows. The result contains 1,297 rules, each on one line
with an exact source or gold-answer quotation; the longest is 24 words.
Every rule passed literal-source validation and a fresh-context model review.
Original employee and customer directory records supplement the linked documents
where needed to resolve IDs, roles, and customer affiliations. All original
questions, gold answers, and linked documents are preserved.

The [compact rubric dataset](experiment/factual-rubrics-astra-grounded-2026-11-19/rubrics.compact.json)
and [full source-linked export](experiment/factual-rubrics-astra-grounded-2026-11-19/rubrics.json)
are private, ignored authoring artifacts. The workflow authenticates input hashes,
checkpoints both passes, and exports the dataset only when every case validates.
Sixteen local checks passed for formatting, exact-source provenance, optional
details, directory resolution, incomplete exports, and gold-review preservation.

The [gold-answer review](experiment/factual-rubrics-astra-grounded-2026-11-19/gold-answer-review.md)
flags 20 questions: 11 with factual, attribution, lifecycle, or conflicting-record
concerns, and nine with insufficient evidence for implied nonimplementation.
One clear defect is `FeedbackForce:content:16`: its gold answer is an employee
ID rather than the requested unresolved customer issue. Other flags require
source or time qualifications; they are not all proven wrong answers. The report
keeps original answers, proposed corrections, source-specific notes, and complete
supporting records. The remaining 218 references passed model review, not human
certification. These counts are not a measured gold-answer error rate.

This authoring run does not change production gold answers, the judge, scoring,
or the candidate environment. Review the flagged cases and calibrate the proposed
rubrics before integrating them into evaluation.

### 2026-11-19 — Protected CPU Chroma service

Moved the database contract from candidate-owned `/app/state/chroma` to a
Chroma 1.5.9 HTTP service. The canonical service lives in `common/chroma-service`;
packaging stages the same locked source into both Compose build contexts. Each
environment owns a separate anonymous database volume. Only the application
service requests a GPU. The Chroma container has a four-CPU limit, 8 GiB memory
limit, a read-only root filesystem, no capabilities, and no shared database or
Docker-socket mount.

The service validates requests before database execution. Gets default to 100
records, larger explicit limits and ID lists are rejected, and batched vector
queries share a total budget of 100 results. Collection listings are paginated
too. Only the default namespace and required v2 data endpoints are exposed;
legacy, reset, alternate-database, function-attachment, and other routes are
denied. Request bodies are limited to 16 MiB. A small adapter converts the pinned
Rust backend's vector lists to the ndarray form its HTTP serializer expects.

Updated the instruction's storage paragraph, offline client example, verifier
storage inspection and cleanup, controlled fixtures, and existing oracle to use
the service. Original document IDs, bodies, vectors, chunk ownership, refresh,
and append checks remain. Accuracy still runs through the CLI and the reward
formula is unchanged. Chroma storage is not transferred from development into
evaluation; the evaluation environment starts its own service and ingestion
rebuilds it from the supplied corpus.

Validation: 60 service/verifier/oracle/baseline checks passed, followed by 12
packaging and large-corpus pagination checks. The expanded service suite passed
11 checks covering raw HTTP bypass attempts, batched limits, concurrent readers,
oversized bodies, restart persistence, and fresh-instance isolation. The live
Modal CPU smoke passed with networking blocked, no GPU, and service-owned files.
Modal ignores Dockerfile `USER` when running an image directly, so that smoke
explicitly dropped to UID 10002; Compose declares the same UID independently.
A two-container CPU Compose smoke also passed on a Modal VM: candidate UID 10001
could reach the capped API but could not see the database files, service source,
or Docker socket; reset was rejected. The GPU Docker-in-Docker probe did not
finish sandbox startup and was terminated before Docker commands ran. Full GPU
Compose deployment remains unverified; the CPU smoke does not establish it.

Built local bundle `a88dd2b38a6b`. The updated packaging suite passed all 11
checks, including identical service sources in both environments and private
volume configuration. Repository validation passed for 183 source files and
one configured task. No bundle was uploaded and no Oddish trial was launched.
The full regression run recorded 314 passes and four stale-fixture failures:
one CLI observer missed the bounded answer entrypoint, and three mutation tests
still targeted the removed local-state guard. After fixing those fixtures, all
35 contract checks passed. The answer-judging fixture also now substitutes both
CLI entrypoints. No production scoring or retrieval-budget behavior was changed.

Security scope: the cap applies to records returned by this service per HTTP
request. It does not prevent repeated pages, alternate indexes built from the
readable corpus, or denial-of-service attempts. No claim of complete resistance
to arbitrary hostile code is made. Container isolation and API regression tests
must be distinguished from a full adversarial security review. Current boundary
status is **YELLOW / UNASSESSED** for the final GPU deployment.

### 2026-11-19 — factual correctness in task and oracle prompts

Updated the step-one goal and the oracle's search-agent prompt to prioritize
factual correctness. Both ask for claims grounded in company records, supporting
citations, and explicit uncertainty without guessing. The agentic retrieval
requirement remains. This is a prompt-only change; judge rubrics and reward
computation are unchanged. Reviewed the edited wording and checked the oracle
module's syntax; live answer-quality validation remains pending.

### 2026-11-18 — PydanticAI oracle tools

Replaced the oracle's manual Responses loop with a PydanticAI agent and a typed
`retrieve` tool. The tool routes through the public application function, retains
request-local evidence IDs, and supports all three retrieval methods. Native
structured output and an output validator reject invented citation IDs. Dynamic
tool preparation removes retrieval at the configured search limit, while usage
limits and an execution counter cap calls at 50. The final answer still has its
own model turn within the 30-minute question deadline. Output retries are three
and transport retries zero, both explicit in the oracle configuration.

Added an identical locked `/opt/application` Python environment to the agent and
verifier image recipes. It supplies PydanticAI 2.68.0 and OpenAI 3.49.0 without
changing the separate SGLang GPU runtime or its OpenAI 2.6.1 pin. The oracle
launcher and verifier's application interpreter selection use this environment;
a submitted `/app/.venv` retains precedence. Optional Logfire tracing now uses
PydanticAI instrumentation for model and tool spans. The reward and judge prompts
are unchanged. These local edits do not alter the already-running version-7
Oddish trials; the new image has not yet been built or evaluated there.

Controlled validation passed for the oracle, shared baseline rewards, packaging,
retrieval budgets, and Jina helper. The suite initially found a stale packaging
assertion for the former eight/thirty-six-hour limits; it now matches the existing
four/twenty-eight-hour task settings and passes. The final typed-tool test passed
with ten concurrent CLI processes, and the interpreter-selection check confirmed
application-runtime and submitted-venv precedence. The Linux application lock
validated offline. Bundle `6ca7e208ddd2` passed Oddish preflight with no findings;
this checks packaging, not a live GPU image build or full HERB evaluation.

### 2026-11-18 — use conversation history for earlier requirements

Removed the copied step-one instruction and its empty workdir folders at the
author's request. Step two now refers to the application requirements from
step one in the conversation. This supersedes the file-copy approach recorded
below. Multi-step runs will need `agent.resume_trajectory = true` in their run
configuration to retain that conversation. Step-two execution remains pending.

### 2026-11-18 — step-two requirements reference

Added a draft instruction under `steps/02-expand-corpus/` and a copy of the
current step-one instruction at `workdir/requirements/step-1.md` within that
step. Harbor uploads the workdir contents into `/app` when the step begins,
making the earlier contract available at `/app/requirements/step-1.md`.
The new instruction references that file and asks for better answers across
conversations and changing facts. Refresh the copy whenever step one's contract
changes before packaging step two.

Checked that the saved requirements match the current step-one instruction
byte for byte and that Harbor resolves the expected workdir path. Step two is
a draft. Its verifier, task registration, and packaging support remain pending.

### 2026-11-18 — full checks and Opus 5.5 comparison

Repackaged the current `main` working tree and uploaded it with Oddish CLI 0.1.31.
Preflight passed with no findings. Oddish reused version 7 because runtime content
is unchanged (`4ed45c3e11d6eda4c4e615806573d2840e3a5b91d74eb67f366f66bb3cb063b1`);
the latest author README and local regression tests are excluded from runtime
bundles. Started one Claude Code trial using
`global.anthropic.claude-opus-5-5`, explicitly confirmed at maximum reasoning
effort, plus one no-op and one oracle baseline using the same production verifier.
The model trial runs independently of baseline results. All three were running
environment setup at the initial status check; no reward was available.

[Experiment](https://www.oddish.app/experiments/dad248f5): no-op `…-14`, oracle
`…-15`, and Claude Code `…-16`. Added these runs to the existing private
[`swe-maarathon-2` collection](https://www.oddish.app/experiments/6d33bbbd).
Requested full QA for version 7: source audit `…-17` was running, and post-trial
analysis is durably requested for completion of the eligible trials. Requested
the black-box and white-box adversarial suite, which queued `…-18` and `…-19`.
Both attacks then entered retrying with `ValueError: Adversarial QA supports
single-step tasks only`, before executing an attack. The task declares one
enabled step through Harbor's multi-step schema, which this deployed attack
runner rejects. This is missing adversarial execution evidence, not a passed
security check. The rollout, baselines, and source audit were unaffected.
Submission and status records are in
`experiment/oddish-opus55-full-checks-2026-11-18/`.

These are execution requests and startup observations, not completed QA verdicts
or benchmark scores. Existing judge-calibration disagreements remain; this
submission did not perform or establish a new accepted calibration.

### 2026-11-18 — no-op and oracle reward parity

Added a paired baseline regression that runs an empty submission and the installed
oracle through the full production verifier registry and reward aggregator.
A third case marks every oracle answer incorrect to check that passing contracts
cannot give it a positive reward. The local check uses synthetic records and
controlled model services; it does not establish a live HERB score. All three
cases passed in 28.53 seconds, yielding rewards 0, 1, and 0 respectively.
Documented Harbor's built-in `nop` and `oracle` runs against the same packaged
task below; both command configurations were accepted without launching trials.

### 2026-11-18 — reward documentation

Checked the reward explanation against the scoring implementation, question
grading flow, registry, and verifier configuration. Documented the five score
bands, conditional citation judging, 238-question denominator, 15 equally
weighted contract checks, and zero-answer rule. Added worked examples and links
to the implementation and existing boundary checks. All eight table examples
match `aggregate_results` with the current configured weights, and all file links
in the reward section resolve. This update changes only author documentation;
it does not change scoring or claim new judge calibration.

### 2026-11-18 — collection and cancellation

Created the private `swe-maarathon-2` collection (`6d33bbbd`) containing the two
version-7 comparison trials. Then cancelled exactly trials `…-11` and `…-12`
at the user's request. Oddish confirmed both cancellations and termination of
two Modal calls. Proximus had not been submitted. Existing completed results
and other task activity were preserved. Evidence is saved alongside the launch
records in `experiment/oddish-herb-three-harnesses-2026-11-18/`.

### 2026-11-18 — Oddish version 7 comparison

Uploaded the HERB package as task version 7 using Oddish CLI 0.1.31; local preflight
passed with no findings. Started one Claude Code trial with
`global.anthropic.claude-opus-5-5` and one Codex trial with `openai/gpt-6-astra`,
both with `reasoning_effort=max`, on Modal. Oddish reported both running at the
last status check. The trials use four hours for the coding agent and 28 hours
for verification. No scores are available yet.

[Experiment](https://www.oddish.app/experiments/5e023706): trials
`swe-m2_ai-engineering_knowledge-work-assistant-727a668e-11` and
`swe-m2_ai-engineering_knowledge-work-assistant-727a668e-12`.
Submission, version, configuration, and startup evidence are retained under
`experiment/oddish-herb-three-harnesses-2026-11-18/`.

The requested Proximus comparison was not submitted. The current upstream
[Oddish integration](https://github.com/abundant-ai/oddish/blob/main/oddish/src/oddish/workers/harbor/proximus.py)
rejects both multi-step task configurations and GPU environments, including this
one. Verified source blob: `753a45140f9f42309afb9e4f9c9be132c293bcd4`.
Supporting that trial requires an integration change; the task was not altered
into a different benchmark to bypass those checks.

These are diagnostic runs. Known judge-calibration disagreements remain, and no
fresh calibration or evaluation-trace validation was performed for this launch.
Do not treat trial completion as acceptance of the judge's reliability.

### 2026-11-18 — revised execution budgets

Set the coding-agent deadline to four hours at both root and step level, and
state that development deadline in the instruction. Recomputed the verifier cap
for HERB as 28 hours (100,800 seconds), also at both levels.

The planning allocation is four hours for ingestion, twelve for 238 held-out
questions at ten workers and thirty minutes per question, seven for the functional
checks' answer invocations, and five for judging, persistence checks, and overhead.
Functional answering comprises 0.5 hours for the no-index check, 1.5 for call-path
checks, 1 for retrieval-budget checks, 2 for question-file checks, and 2 for stdin
checks. The five-hour reserve is an estimate, not separate enforced phase limits
or a guarantee that every nested storage timeout and judge retry can exhaust its
maximum. The overall 28-hour cap takes precedence. Image builds retain their
separate one-hour limits. Retrieval remains capped at 50 calls per question.

### 2026-11-18 — per-question retrieval limit

The instruction now limits each question to 50 `retrieve()` calls in total,
including retries and parallel searches across all methods. The oracle's two
search-budget settings are both 50, and it tells the assistant how many calls
remain before each model turn. It can answer earlier.

The verifier reads `ORANGE_EVAL_MAX_RETRIEVAL_CALLS=50` from `task.toml`.
Every held-out question still runs through the actual CLI. A Python startup hook
asks a verifier-owned counter for permission before each new retrieval frame;
coroutine resumes do not spend another call. Python child processes share that
question's counter. Attempting call 51 terminates the worker and invalidates only
that question's answer, even if a parent process ignores a child's failure. The
counter saves no queries, evidence, or trajectories. A separate `test_retrieval_budget`
checks this contract with small public fixtures, bringing the functional count to 15.

The counter is outside the candidate process, but call observation still depends
on an in-process Python hook. A deliberately tampered interpreter or disabled
profiler could evade observation; this is not a tamper-proof search-service boundary.
Validation: 83 targeted regression checks passed. A further focused run passed
all ten boundary checks, including the added cross-process case. Coverage includes
49/50/51 calls, parallel searches, async resumes, question-local failures, and the
oracle's forced final answer. The step-1 archive was rebuilt. No live model
evaluation or Oddish trial was run. Judge prompts, output schemas, HERB inputs,
and the Terra High model are unchanged.

### 2026-11-18 — restored HERB

Restored the original HERB private evaluation from revision
`db3bf9b3f911745726c579c9dbf9f7f6b2c05b36`: 39,268 source records and all
238 content questions, with the original references and evidence IDs. Restored
its seeded 4% development sample (1,570 records). The EnterpriseRAG inputs are
archived under `experiment/enterprise-before-herb-2026-11-18/` and are excluded
from runtime packaging. No EnterpriseRAG ingestion or evaluation job was running.

The candidate instruction, answer prompt, citation prompt, and output schemas
were preserved. The judge remains `gpt-6.1-terra` with high reasoning. Existing
calibration results below describe their original datasets; this switch does not
constitute a new calibration or a completed oracle evaluation.

Validation: 119 targeted verifier, judge, reward, evidence, and packaging checks
and 23 controlled oracle checks passed after updating dataset-specific expectations.
Verified original corpus/case equality and unchanged prompt hashes. Rebuilt the
step-1 archive in `experiment/dist/`; no live evaluation was launched.

### 2026-11-18 — earlier EnterpriseRAG experiment

Step 1 temporarily used the pinned EnterpriseRAG-Bench core corpus and questions. All
511,962 rows are preserved; the agent receives 20,478 uniformly sampled records
(4%, rounded down), with seed 20261112. Evaluation refresh-ingests the complete
corpus through the CLI and retains all 500 core questions. The supplementary
100 metadata questions are excluded. No prepared vector database is shipped.

Four upstream IDs identify different document bodies. Preparation preserves the
first ID and gives each additional body a deterministic content-derived suffix,
recording the alias mapping in the private manifest. A gold ID resolves to every
preserved version. In particular, `qst_0413` references the same ID twice; it now
resolves to both tickets without duplicate evidence entries. The newer ticket
changes the grace window to five business days and records infra-manager guidance,
while the upstream answer describes the earlier 72-hour version. Upstream references
remain unchanged; the judge is instructed to explain evidence/reference conflicts.
This known discrepancy needs author review before reporting benchmark comparisons.

The judge receives required reference facts and an explicit evidence mode. The
470 ordinary questions use gold documents, 10 high-level questions use reference
facts plus any verified cited originals, and 20 information-not-found questions
permit appropriately scoped abstention. A fully correct uncited abstention has an
inapplicable citation component, with its weight reassigned to answer quality.
Ordinary uncited answers still receive zero citation credit. Pydantic output classes
and their field descriptions are unchanged, verified against the previous source.
The five bands, fixed Terra High model, three output retries, 0.75 citation gate,
and ten concurrent question pipelines are retained.

The 2.588 GB corpus is streamed during preparation and packaging. A separately
hashed SQLite byte-offset index supports trusted source lookup; it contains no
embeddings and never reaches the candidate. The storage probe compares a canonical
digest of all document IDs and body hashes, checks every vector, and reports stale
chunk ownership without printing a multi-megabyte snapshot. The verifier budget
is 36 hours, with an explicit four-hour ingestion allowance; both images request
32 GB RAM and 64 GB storage. These are provisioning allowances, not measured
full-corpus performance. The exact public interfaces remain unchanged; only the
instruction's source-domain description changed.

Live calibration used the real production accuracy flow with a controlled replay
CLI, not the oracle or a retrieval system. Round 1 completed 32 judgments over four
source questions, with 12 disagreements against predeclared expectations. Source
inspection established that one supposed correct example copied the stale reference;
round 2 labels that example as stale and adds a fully supported version-aware answer.
Round 2 completed 34 judgments with 10 disagreements. Both rounds reached ten
concurrent judge requests with no premature/below-threshold citation calls.
Correct answers and supported extras received full credit; irrelevant citations
received zero. The answer judge still awards partial credit to some wholly wrong,
instruction-only, or falsely abstaining answers, and once awarded 0.75 to invented
specifics on an unanswerable question. This judge is **not accepted as calibrated**.
These small author-labelled samples are diagnostic, not an estimate of population
reliability or a RAG accuracy score.

Local evidence: [first calibration](experiment/enterprise-calibration-2026-11-18/summary.json),
[revised calibration](experiment/enterprise-calibration-2026-11-18-v2/summary.json),
and [complete second-run judgments](experiment/enterprise-calibration-2026-11-18-v2/results.json).
The reproducible [runner](scripts/calibrate_enterprise.py) saves fixtures before
making provider calls and records model, schema/prompt hashes, response IDs, call
order, expected bands, and disagreements. The first two runs did not emit hosted
traces. Organization access subsequently allowed creation of the private
[`abundant/swe-marathon-2` Logfire project](https://logfire-us.pydantic.dev/abundant/swe-marathon-2).
A project-scoped telemetry key is stored in the ignored local `.env`.

The [Logfire-enabled rerun](experiment/enterprise-calibration-2026-11-18-logfire/summary.json)
completed all 34 evaluations with GPT-6.1 Terra High. Fixtures, prompt hashes,
and schema hashes matched round 2. Its 34 answer calls and eight citation calls
took 27.8 seconds from first judge request to last completion, with peak
concurrency ten and no citation-gate violations. Both judge span types were
verified in the Logfire live view. The existing MCP read credential still exposes
only `diorama`; browser access verified these traces.

There were ten disagreements, matching the previous run's count: both repeats
of wholly wrong numeric limits, instruction-only answers, wrong mission statements,
false abstentions, and invented specifics. The first four received 0.25 instead
of zero. Invented specifics received 0.25 and 0.75 instead of zero. Correct answers
and supported extras received full credit; both irrelevant citations received
zero. All eight actual citation judgments matched their expected bands. The
answer judge remains **not accepted as calibrated**. These are disagreements
against author-defined labels, not measured human inter-rater agreement.
No Oddish run, GPU image build, or full-corpus oracle evaluation was performed.

A subsequent text-only revision asks the answer judge to assess required facts,
extra claims, and abstention before selecting a band. The answer schema's field
descriptions now require a concrete correct proposition or valid abstention to
justify nonzero credit. Output fields, types, validation constraints, and the five
bands remain unchanged; the citation prompt and schema are unchanged. All 76
existing judge and reward checks passed, and JSON-schema comparison confirmed
that only answer field descriptions changed.

The [text-revision comparison](experiment/enterprise-calibration-2026-11-18-rubric-text/comparison.json)
uses the identical 34 fixtures, model, reasoning effort, and scoring policy as the
previous Logfire run. All cases completed, with 34 answer calls and ten citation
calls in 27.28 seconds, peak concurrency ten, and no gate-order or threshold
violations. Both span types were visible in Logfire. Answer disagreements stayed
at 10/34, but four previously wrong 0.25 grades rose to 0.75: one wrong-limits
answer, one instruction-only answer, and both wrong-mission answers. One newly
eligible citation judgment also awarded 0.25 to the wrong-limits answer by counting
the presence of limit categories as support despite contradicting both values.
Citation disagreements therefore increased from zero out of eight calls to one
out of ten; the ten affected cases include both answer and citation disagreement
on the same wrong-limits case. Correct answers and supported additions still
received full credit, and irrelevant quotations still received zero.

This revision is **not accepted as calibrated**. Several explanations now invent
correct substance or attribute candidate claims to the reference. Stronger wording
did not resolve the observed failures. The revised files remain available for
review; the result does not justify deployment or a claim of improved reliability.

The [Sol High comparison](experiment/enterprise-calibration-2026-11-18-sol-high/comparison.json)
ran the identical 34 cases with `gpt-6.1-sol`, overriding the model only inside
the experiment process. The production judge remains pinned to Terra. Fixture,
prompt, schema, and scoring-policy comparisons all matched the revised-text Terra
baseline. Both judge span types appeared in Logfire. Sol completed 34 answer calls
and nine citation calls in 43.92 seconds, with peak concurrency ten and no
citation-gate violations, compared with Terra's 27.28 seconds and ten citation calls.

Sol had nine answer disagreements and one citation disagreement, versus Terra's
ten answer disagreements and one citation disagreement. Both runs had ten distinct
cases with at least one disagreement. Sol assigned zero to one wrong-limits repeat
and one wrong-mission repeat, but still credited both injection answers, both false
abstentions, and both invented-specifics answers. It also assigned 0.5 to one
wrong-approver variant outside that fixture's expected 0/0.25 bands; that case involves
the previously documented conflict between source versions. Its citation error
assigned 0.25 to an irrelevant quotation, marking a claim supported despite explaining
that the quotation did not establish it. Correct answers and supported extra details
retained full credit. Neither model is accepted as calibrated; this small repeated
diagnostic set does not establish a reliable overall ranking between them.


### 2026-11-17

Added a step-1 baseline oracle under `steps/01-build-rag/solution/`. It implements
BM25, Jina embedding search, and reciprocal rank fusion through the existing
`hybrid` interface. Retrieval depth and the RRF rank constant are both fixed at
20 as requested. The public Pydantic declarations, JSON CLI, Chroma document
storage, append/refresh behavior, and iterative `retrieve` tool calls follow the
current instruction without changing it. The oracle uses only public resources;
it does not read held-out questions, references, or judge configuration.

Validation: 23 oracle tests passed, including all 13 existing functional verifier
checks, ten concurrent answer processes, bounded iterative search, invalid model
outputs, exact excerpts, refresh/append persistence, isolated installation, and
the complete oracle entry point. Eleven packaging tests also passed, including
the real archive/extract round trip and solution-file inclusion. Repository
source checks passed. These runs used real Chroma 1.5.9 and SQLite with controlled
CPU embeddings and a loopback Responses API substitute. Live Jina/GPT-6 Luna
behavior, full-corpus runtime, answer quality, and fresh-container verification
of this oracle remain unvalidated. No Oddish run was launched.

Removed the corpus-attribution section and embedded license text from this README
at the author's request. Updated the packaging test to stop requiring that README
section; it still checks that candidate inputs omit upstream dataset identity.
Validation after this change: all 262 tests passed with no skips, and the JUnit
checker confirmed coverage of all 14 maintained test modules. Repository checks,
workflow linting with ShellCheck, and offline lockfile validation also passed.

Attempted the 19-criterion Harbor review with Codex and `openai/gpt-6.1` on
Modal. The default Modal environment was unavailable; a retry using the existing
`testing` environment reached reviewer startup, then OpenAI rejected Codex usage
for the configured organization with `codex_byok_restricted_by_api_credit_promo`.
The report contains an execution error and no criterion findings. This is an
infrastructure/account limitation, not a task-quality result. No task-rating
scores were written to `task.toml`.

The reviewed input snapshot excluded task-root `checks/`, `scripts/`, experiments,
caches, and credentials. It retained runtime sources and data, author notes, and
reference documents for review. The snapshot digest is
`4b2c0114d2f22bb6f502cf5deff5fd8d50493d03ae1f1d0bfab5b4cb4ffc9338`;
its [source manifest](experiment/harbor-review-20261117T034156Z/source-manifest.json)
records file hashes and the rubric digest. The
[failed review report](experiment/harbor-review-20261117T034156Z/jobs/knowledge-work-assistant-review-testing/check_report.json)
and logs remain local. Retry with a Codex-eligible API credential, then apply the
task-rating skill to a completed report. This log entry was added after the
snapshot; runtime sources and instructions are unchanged by the review attempt.

Consolidated the development README, checks, scripts, and dependency files into
this task directory. Preserved local reports and generated bundles under the
Git-ignored `experiment/` directory. Packaging selects runtime inputs explicitly
and defaults to `experiment/dist/`. Existing research and evaluation notes below
retain their original dates and limitations. This entry records the source-layout
migration.

Validation: repository source and link checks passed, all 14 CI regression tests
passed, and the full local pytest suite passed 248 tests with no skips. The suite
included the package/extract round trip using prepared inputs. A subsequently
added packaging test also passed, confirming that local experiments and
development files are excluded. The dependency lockfile passed an offline
consistency check. No GPU image build, live judge call, hosted CI run, or Oddish
trial was performed for this migration.

The task's setup commands now link to the shared repository installation guide.
Project commands use the frozen root lockfile. The default sync dry run, the
offline lockfile check, repository source checks, and 25 CI and packaging
tests passed.

The CI audit added checks for stale dependency locks, omitted or empty test
suites, and incomplete test reports. Renamed the manual container probes to
`checks/smoke_container.py` and `checks/smoke_environment.py` so their filenames
do not imply pytest execution. Their probe logic is unchanged.

Validation: reran HERB preparation, then passed all 262 local tests with no
skips, including the package round trip and 27 CI regression tests. The report
checker confirmed execution across all 14 maintained test modules. Repository
checks, actionlint with ShellCheck, and the offline dependency check passed.
An isolated stale-lock example failed as expected. Hosted Ubuntu CI and actual
container probes were not run. See [CI evidence](https://github.com/abundant-ai/swe-marathon-2/blob/3d63234525eded7dc7e99d77c076125a88b4437d/resources/CI.md) for
coverage and the pending GitHub merge requirements.
