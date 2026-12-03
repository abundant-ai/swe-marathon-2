# Continual learning by weight programming: survey and candidate tasks

This is a proposal document for review. Nothing here is implemented, no oracle
has been run, and no task directory exists yet. Pick one or two candidates and
the chosen one gets its own directory, `instruction.md`, and author README.

Selection criteria from the author:

1. The task has a golden oracle solution.
2. The work is weight programming: the deliverable writes or rewrites model
   weights. Training and training-free routes are both acceptable.
3. Most coding agents, and most human experts, should fail to finish it.

Evidence limits: the survey below comes from web search summaries and abstracts
read on 2026-12-03. I did not open the full papers or run any code. Every number
is a lead to verify against the paper before it enters a task README or sets a
threshold.

## Literature survey

### 1. Lifelong knowledge editing

Editing methods write facts into MLP weights with a closed-form or hypernetwork
update. The research question since 2024 is what happens after thousands of
sequential edits.

| Work | What it shows | Use for a task |
| --- | --- | --- |
| ROME, MEMIT (2022–23) | Locate-then-edit with a least-squares update; collapses under long sequential editing. | Naive baseline. |
| [AlphaEdit](https://arxiv.org/html/2410.02355v3) (ICLR 2025) | Projects the update onto the null space of preserved keys; stable to about 3,000 edits. | Mid baseline. |
| [AlphaEdit reproducibility study](https://arxiv.org/pdf/2606.26783) (2026) | No collapse at 10,000 edits, but a decline near 5,000 that the authors link to null-space saturation; varies by architecture. | Evidence that capacity runs out. |
| [Lifelong editing requires better regularization](https://arxiv.org/pdf/2502.01636), [The Labyrinth and the Thread](https://arxiv.org/pdf/2605.26670) | Disputes that null-space projection is the cause of stability; norm growth and regularization matter more. | The mechanism is unsettled, so an agent cannot copy one recipe. |
| [RLEdit](https://arxiv.org/abs/2502.05759v4) (ICML 2025) | Treats the hypernetwork editor as an RL agent over the edit sequence; 20,000+ edits. | Training-route oracle candidate. |
| [UltraEdit](https://arxiv.org/abs/2505.14679) (TMLR 2026) | Training-free, memory-free editing with lifelong normalization; claims 1M to 2M edits on 7B–27B models. Ships UltraEditBench (2M pairs). | Strongest oracle candidate. |
| [Understanding lifelong normalization](https://arxiv.org/pdf/2605.11836) (2026) | Methods without lifelong normalization (FT, MEMIT, AlphaEdit) fall to near zero on long streams; RLEdit, UltraEdit, StableEdit hold. | Separates baseline from oracle. |
| [WikiBigEdit](https://arxiv.org/abs/2503.05683) (ICML 2025) | 500K real Wikidata QA edits over eight timesteps with locality, paraphrase, and multi-hop probes. Editing loses to retrieval and to continual finetuning with merging. | Stream source; shows the problem is open. |
| [The Mirage of Model Editing](https://arxiv.org/abs/2502.11177) (ACL 2025) | Teacher-forced scoring leaks the answer. Under free generation, single-edit success is 38.5% instead of about 96%, and about 10% after 1,000 sequential edits. | The verifier must score free generation. |
| [PropMEND](https://arxiv.org/pdf/2506.08920) (2025) | Meta-trains the editor so injected facts support multi-hop answers; about 2x on RippleEdits, smaller gain on unseen relations. | Propagation is the weakest axis. |
| [Beyond Endpoint Scores](https://arxiv.org/pdf/2609.03900) (2026) | Final-checkpoint scores can overstate a method by 3x against the time-averaged score, and can flip the ranking at some adapter ranks. | Score along the stream, not at the end. |

Takeaway: there are published methods that survive very long streams on the
standard metrics, and public evidence that the same family does poorly when
scored the way a deployed model is used. That gap is where a task can sit.

### 2. Hypernetworks that emit weight updates from text

| Work | What it shows |
| --- | --- |
| [Text-to-LoRA and Doc-to-LoRA](https://pub.sakana.ai/doc-to-lora/) ([paper](https://arxiv.org/abs/2602.15902)) | A hypernetwork meta-trained on context distillation emits a LoRA after one read of a document. Chunking raises rank for long documents. |
| [SHINE](https://arxiv.org/abs/2602.06358) (ICML 2026) | Reuses the frozen LLM as the hypernetwork body; context to LoRA in one pass. [Code](https://github.com/yewei-liu/shine). |
| [The Override Gap](https://arxiv.org/html/2604.23750) (2026) | Generated adapters fail when the document contradicts pretraining knowledge; the paper gives a magnitude account. |
| [Latent Merger](https://arxiv.org/abs/2611.33048) (Nov 2026) | Generated LoRAs have different geometry from trained LoRAs; composing several needs merging in the hypernetwork's latent space. |
| [LatentSkill](https://arxiv.org/pdf/2606.06087) (2026) | Moves agent skills from prompt text into generated adapters; composition depends on alignment. |

Takeaway: one document to one adapter works. Many documents into one
fixed-size adapter, in sequence, with conflicts, is recent and unsettled.

### 3. Continual learning by merging and constrained adapters

| Work | What it shows |
| --- | --- |
| O-LoRA, InfLoRA, [GainLoRA](https://arxiv.org/pdf/2505.15424) | Orthogonal or gated LoRA subspaces per task. On TRACE with Llama-2-7B the reported average performance is 41 to 49, so the benchmark is far from solved. |
| [OPCM](https://arxiv.org/pdf/2501.09522) (2025) | Data-free continual merging: each arriving task vector is projected off the current merged update. |
| [Null-space filtering / NUFILT](https://arxiv.org/html/2509.21413) (ICLR 2026) | Beats OPCM by 4.6 points on 8 tasks and 8.7 on 20 (ViT-L/14). |
| [SAFE-Merge](https://arxiv.org/html/2608.01184), [ODE view](https://arxiv.org/html/2605.19409v1), [benchmark of six methods](https://arxiv.org/pdf/2610.32207) | Active 2026 follow-ups; mostly vision encoders. |
| [Perturb-and-Merge](https://arxiv.org/pdf/2505.22389), [AIMMerging](https://arxiv.org/pdf/2509.17348), [Merge before Forget](https://arxiv.org/pdf/2512.23017) | Merging used inside the training loop for LLM continual learning. |

Takeaway: closed-form, data-free methods exist and are easy to implement. Most
evidence is on CLIP ViTs. LLM-scale, generative evaluation is thin.

### 4. Continual learning by restricted or sparse training

| Work | What it shows |
| --- | --- |
| [Sparse memory finetuning](https://arxiv.org/abs/2510.15103) (Meta, 2025) | Update only the memory-layer slots that a TF-IDF score marks as specific to the new data. On a fact stream, held-out QA drops 89% with full finetuning, 71% with LoRA, 11% with this method. |
| [Improving SMF](https://arxiv.org/pdf/2604.05248), [SMF vs LoRA](https://arxiv.org/html/2605.03229) (2026) | Retrofit memory layers into small pretrained models; KL-based slot selection. |
| [SEAL](https://arxiv.org/abs/2506.10943) (NeurIPS 2025) | The model writes its own finetuning data. The authors state that sequential self-edits still forget. |
| [Nested Learning / HOPE](https://arxiv.org/pdf/2512.24695) (2025) | Multi-timescale self-modifying memory; the authors say forgetting is reduced, not solved. |
| [TiC-LM](https://arxiv.org/abs/2504.02107) (ACL 2025) | 114 months of Common Crawl revealed month by month; 150+ runs on replay and regularization. |

### 5. Weights written by construction

| Work | What it shows |
| --- | --- |
| [Akyürek et al.](https://arxiv.org/pdf/2211.15661) (ICLR 2023) | Explicit transformer weights that run gradient descent and a Sherman–Morrison ridge update on in-context examples. |
| [von Oswald et al.](https://proceedings.mlr.press/v202/von-oswald23a/von-oswald23a.pdf) (ICML 2023) | Explicit linear self-attention weights equal to one gradient step. |
| [Tracr](https://arxiv.org/pdf/2301.05062) | Compiles RASP programs into decoder weights (no layer norm). |

Takeaway: this is the only line with a provable oracle. An online learning
algorithm run inside a forward pass over a stream is a continual learner whose
exact output is known in closed form. I found no public work that compiles a
continual learning algorithm this way; that absence is from one search and is
unverified.

### 6. Agent benchmarks: task lists inspected

Inspected on 2026-12-03 from repositories and paper tables. No benchmark below
has a task that writes a stream of knowledge into model weights and measures
retention along the stream.

| Benchmark | Source read | Tasks | Closest task | Difference from this proposal |
| --- | --- | --- | --- | --- |
| [FrontierSWE](https://github.com/Proximal-Labs/frontier-swe-v2) v1 and v2 | Repo clones; all `task.toml` and instructions | 17, then 34 | `multi-gpu-efficient-finetuning`, `frogsgame-post-training`; a removed `model-merger` task | Single-task LoRA training with one metric. `model-merger` (five experts, no gradients) was deleted before release: "too easy (0.97 reward on first try)". |
| [DeepSWE](https://github.com/datacurve-ai/deep-swe) v1.1 | Repo clone; all 113 `task.toml` | 113 | None | All are feature or bug patches to open-source repositories. No ML research. |
| [Multi-step SWE](https://arxiv.org/abs/2611.07166) (Klavis AI) | Paper, Table 8, all rows | 69 | None | Migration, optimization, feature, and version-upgrade chains. No ML. |
| [SWE-Marathon v1](https://arxiv.org/pdf/2606.07682) | Paper, Table 2 | 20 | `post-train-ifeval`, `parameter-golf` | One fine-tune to a score target; one small-model training run under a size cap. No sequence, no retention. |
| [MLE-bench](https://github.com/openai/mle-bench) | Repo split files | 75 + 7 dev | None | Static supervised Kaggle prediction. Judged from competition IDs. |
| [PaperBench](https://arxiv.org/abs/2504.01848) | Repo and paper | 20 + 3 dev | "What Will My Model Forget?"; dev: "Self-Expansion ... Mixture of Adapters for Continual Learning" | Paper replications graded by rubric; small class-incremental or RL settings; gradient training. |
| [RE-Bench](https://github.com/METR/RE-Bench) and HCAST | Repo README (archived, deprecated); HCAST paper appendix | 7; 189 mostly private | "Fix Embedding"; HCAST `gpt2_algo_circuits` | One-shot weight repair; a hand-designed or trained tiny transformer for a static algorithm. |
| [WeightBench](https://arxiv.org/abs/2611.18553) | Full paper and repo task registry | 42 | LOOP and SYC patching; PAIR-002/003 traps; GAME and GO weight writing | See below. |
| [MLRC-Bench](https://arxiv.org/abs/2504.09702), [ML Research Benchmark](https://arxiv.org/abs/2410.22553) | Paper tables | 7 each | "LLM Merging", "Machine Unlearning" | One-shot merge of a fixed expert set; unlearning one forget set on an image classifier. |
| [PostTrainBench](https://arxiv.org/abs/2603.08640) | Repo and paper | 28 configurations | None | Post-train a base model for one evaluation. |
| MLGym-Bench, InnovatorBench, ResearchCodeBench, LLM speedrunning | Paper task tables | 13, 20, 20, 19 | ResearchCodeBench "Data Unlearning in Diffusion Models" | Fill in method code for one paper. |
| Terminal-Bench 2.0 | Repo task names | 89 | `pytorch-model-recovery` | Rebuild an architecture from a state dict. |

Partial views: MLAgentBench, Terminal-Bench 1.0, MLR-Bench (101 of 201 prompts),
LMR-Bench, RExBench (names only), EXP-Bench and CORE-Bench (paper level only).
Nothing relevant was seen in the parts read. Blocked from this session:
metr.org, swe-marathon.org, multistepswe.com, frontierswe.com,
deepswe.datacurve.ai, tbench.ai. Tasks added after the papers and repository
snapshots were not seen.

**WeightBench is the closest public work.** It is a preprint (13 Nov 2026) with
42 one-shot tasks in five tracks: read, fix, write, recognise impossible edits,
and hardware-aware optimisation. Agents work in a CPU sandbox with no gradient
descent, 1 to 3 hours per task, mostly on models of 0.8B parameters or fewer.
Three facts matter here:

- It has no sequential, lifelong, merging, adapter, or unlearning task.
- It treats writing new knowledge into a language model as an *infeasible* trap
  under its edit budgets (PAIR-002, PAIR-003).
- On language-model fixes the authors report that "no agent came close to a
  gradient-fitted fix"; the best macro score is 0.57.

A cluster of November 2026 preprints studies "weight-space programming", where
an LLM agent writes weights directly:
[2611.26841](https://arxiv.org/abs/2611.26841) (writes in-context task vectors
into weights), [2611.09382](https://arxiv.org/abs/2611.09382) (16 editing
trajectories; uneven transfer), [2611.22055](https://arxiv.org/abs/2611.22055)
(agents prefer a sparse associative table for facts),
[2611.21449](https://arxiv.org/abs/2611.21449) and
[2611.08070](https://arxiv.org/abs/2611.08070) (replication and a sceptical
study). I read only their abstracts. None covers continual learning. Whether
weight programming can accumulate knowledge over a long stream is an open
question that this literature has not asked.

Inside this repository, the closest task is
[strawberry](../harness_optimization/strawberry/README.md), which builds an
external memory store behind a fixed assistant. No current task changes model
weights. A Titans training task existed and was removed in commit `c3e0f3d1`;
I do not know the reason.

## Candidates

Scores are my proposal-stage judgment on a 1–5 scale, not a `harbor check`
result.

| # | Candidate | Route | Oracle strength | Hard for agents | Realism | 5-day workload |
| --- | --- | --- | --- | --- | --- | --- |
| A | Weight-only lifelong editor scored by free generation | training-free or meta-trained | 3: published method, adaptation unproven | 5 | 5 | 5 |
| B | Compiled in-context continual learner | training-free | 5: exact closed form | 4–5 | 3 | 3 |
| C | Document stream into one fixed-rank adapter | training | 3 | 4 | 4 | 5 |
| D | Data-free continual merging of LLM checkpoints | training-free | 4 | 3 | 4 | 3 |
| E | Fact lifecycle in weights: insert, revise, delete | either | 2 | 5 | 5 | 5 |
| F | Sparse memory retrofit for a fact stream | training | 3 | 3–4 | 4 | 4 |

### A. Weight-only lifelong editor

**Request.** Build `Editor.apply(model, batch) -> model` for a frozen 7–8B
instruct model. A stream of 100K+ dated fact changes arrives in batches,
including later revisions of the same fact. The edited model keeps its
architecture and parameter count. Side state is capped at a few megabytes, so a
retrieval store cannot stand in for the weights.

**Evidence of success.** Replay a private stream in a fresh container and query
the edited model by free generation at several points along the stream: the
edited fact, paraphrases, multi-hop questions that depend on it, unrelated
facts, and a general-capability probe. Report the time-averaged result per axis.

**Oracle.** UltraEdit, or RLEdit, adapted to the interface. Public claims cover
1M+ edits on the standard metrics. Whether it holds under free generation and
multi-hop probes is unknown; "The Mirage of Model Editing" suggests a large
drop. Run the oracle first and set the passing bar from its measured result.

**Why it is hard.** The literature disagrees on why sequential editing is
stable. Answer-leaking evaluation hides failures that this task exposes.
Revisions of one key, propagation, and capability retention pull against each
other, and each full-stream run costs GPU hours, so the agent must plan
experiments.

**Risks.** If UltraEdit passes with little adaptation, an agent can clone the
repository and the task is easy. If it fails badly, the oracle is not golden.
Both are resolved by one measurement before design continues.

### B. Compiled in-context continual learner

**Request.** Given a fixed transformer specification (standard softmax
attention, MLP, layer norm, fixed depth and width), deliver a weight file such
that the network, reading a stream of labelled examples from tasks that arrive
in sequence, predicts each next label as a named online algorithm would.
A graded ladder: running class means, streaming LDA with a shared covariance
updated by Sherman–Morrison, recursive least squares with a forgetting factor,
then a task-switch detector that resets or reweights statistics.

**Evidence of success.** Agreement with the closed-form algorithm within a
stated tolerance on private streams, including streams ten times longer than
the public ones and with unseen dimensions inside the stated range.

**Oracle.** The algorithm itself gives exact expected outputs. The weight
construction follows Akyürek et al. and von Oswald et al. for the regression
steps; the layer-norm and softmax handling, and the task-switch rung, need
original construction work. That part of the oracle is pending.

**Why it is hard.** Gradient training gives a learner that fits the training
lengths and drifts beyond them. Passing the long-stream tolerance needs an
actual construction: precise attention patterns, numerically stable matrix
updates through layer norm, and position handling that extrapolates.
Few people have done this by hand, and compilers such as Tracr do not support
the required components.

**Risks.** Workload may fall short of five days unless the ladder is long.
Realism is narrower: the audience is theory and interpretability researchers.
The specification must be wide enough for the construction to exist, which
has to be shown by building it.

### C. Document stream into one fixed-rank adapter

**Request.** Build a system that reads documents one at a time and maintains a
single LoRA of fixed rank for a frozen base model. After document *k* arrives,
the adapted model answers questions about documents 1..*k* without seeing them.
Some documents contradict the base model or earlier documents.

**Evidence of success.** Closed-book QA on private document streams at
*k* = 1, 8, 64, 512, with base-capability retention.

**Oracle.** Doc-to-LoRA or SHINE for the single-document step, plus Latent
Merger for composition. Upper reference: the base model with all documents in
context.

**Why it is hard.** Meta-training a hypernetwork takes days of GPU time. The
override gap and the geometry problem are both recent findings, and the
fixed-rank budget forces a decision about what to keep.

**Risks.** Highest compute cost. Latent Merger is a month old and unreplicated.
This overlaps the "text-to-LoRA systems" seed in the requirements, so check
whether another author already has it.

### D. Data-free continual merging of LLM checkpoints

**Request.** Twenty to thirty fine-tuned checkpoints of one base LLM arrive in
sequence with no training data. Keep one merged model in constant storage; each
checkpoint is seen once.

**Evidence of success.** Generative task accuracy on every task seen so far,
measured after each arrival, plus base capability. References: the individual
experts and a jointly trained model.

**Oracle.** OPCM or NUFILT ported to LLM weights.

**Why it is weaker.** The methods are a few hundred lines of linear algebra.
An agent can reach the oracle in a day unless the bar is near the joint model,
where no published oracle exists.

### E. Fact lifecycle in weights

**Request.** As A, with deletions: facts are inserted, revised several times,
and later removed. After each batch the model must give the current value and
must not produce removed values.

**Oracle.** None that I found. KnowledgeSmith and
[LOKA](https://arxiv.org/abs/2502.00158) study editing and unlearning together;
LOKA uses a codebook outside the weights. This is the most novel candidate and
the furthest from a golden oracle. Consider it as a second step after A.

### F. Sparse memory retrofit

**Request.** Add memory layers to a small pretrained model and train it on a
stream of facts while keeping held-out QA within a stated loss.

**Oracle.** Sparse memory finetuning; the paper reports an 11% drop against
71% for LoRA. I did not find confirmation that code is public.

**Why it is weaker.** It is close to reproducing one paper, and the retrofit
quality on a small model sets the ceiling.

## Revised ranking (after benchmark inspection and the open-problem requirement)

The author added a fourth criterion on 2026-12-03: the task should be an
important or open AI research problem. An open problem has no solved oracle, so
"golden oracle" below means the strongest published method, run and measured by
us on the task's own evaluation, with reward available above it. Two reference
ceilings bound the scale: the base model with the facts in context, and a
retrieval system. Oracle validation is pending for every candidate.

| Rank | Candidate | Open problem it tests | Decision |
| --- | --- | --- | --- |
| 1 | **A + E as one multi-step task** | Can a model's weights serve as a long-lived, revisable store of knowledge that the model can reason over? | Recommended. |
| 2 | **C** | Can context be consolidated into weights continually within a fixed budget? | Alternative; highest compute. |
| 3 | **B** | Narrow: can a continual learner be written by hand? | Keep only if an exact oracle outweighs importance. |
| – | D | – | Dropped. FrontierSWE removed a one-shot version as too easy, and the continual version uses the same closed-form tools. |
| – | F | – | Dropped. Close to reproducing one paper. |

### Recommended task: a lifelong knowledge writer for LLM weights

Three steps, each carrying the earlier requirements forward:

1. **Insert.** Write a stream of 100K+ dated facts into a frozen 7–8B model.
   Weights only; fixed architecture; side state capped at a few megabytes.
2. **Revise.** The stream now changes facts already written, some several
   times. The model must give the current value.
3. **Delete.** Some facts are withdrawn. The model must stop producing them
   while keeping the rest.

Any route is allowed: closed-form editing, a meta-trained editor, constrained
finetuning, or direct weight programming.

Why this is an open problem and not a reproduction:

- WikiBigEdit reports that editing loses to retrieval and to finetuning with
  merging at this scale.
- "The Mirage of Model Editing" reports about 10% success after 1,000
  sequential edits under free generation.
- The cause of sequential stability is disputed in 2026 papers.
- I found no method or benchmark for the insert, revise, delete sequence in
  weights. LOKA keeps its codebook outside the weights.
- WeightBench classes knowledge injection by weight programming as infeasible.

Why agents and experts should struggle: the standard metrics hide the failure,
so an agent that clones UltraEdit and checks teacher-forced accuracy will think
it is done. Multi-hop use of written facts, repeated revision of one key, and
capability retention pull against each other. Each full-stream run costs GPU
hours, which forces experiment planning over days.

First measurement, before any scaffolding: UltraEdit and RLEdit on a 10K slice
of WikiBigEdit, scored by free generation with paraphrase, multi-hop, locality,
and capability probes at several points along the stream, next to the
in-context and retrieval ceilings. This sets the oracle's level and tells us
whether step 1 alone already has enough headroom.

Decisions needed from the author:

1. Confirm A + E as the task, or choose C or B.
2. Base model and GPU budget per trial.
3. Whether candidates may use any route, or whether the task should require
   gradient-free weight programming in the WeightBench sense.
4. Why the Titans task was removed, in case the reason applies here.

## Author decisions and lightweight scope (2026-12-03)

Decisions from the author:

- Lightweight version: a small base model, one A100 per run.
- Time limit of 6 to 12 hours on that GPU.
- Candidates may use any valid route.
- The task is in development; budget is not a constraint at this stage.

I read "the lightweight one" as the recommended knowledge writer at small
scale, not a switch to another candidate. Correct this if wrong.

Proposed scope under those decisions. Every number is a starting point to be
replaced by measurement.

| Item | Proposal | Reason |
| --- | --- | --- |
| Base model | A 1–3B instruct model, for example Qwen2.5-1.5B-Instruct or Llama-3.2-3B-Instruct | Fits an A100 with room for gradient-based routes. Published editing results are mostly on 7B+ models and GPT-J, so behaviour at this size is unverified. |
| Stream | 10K to 20K dated facts in batches, drawn from WikiBigEdit | One full replay should take well under an hour, so a 12-hour run allows ten or more full experiments. |
| Steps | Insert, revise, delete, as above | Unchanged. |
| Limits | Fixed architecture and parameter count; side state capped at a few megabytes; a wall-clock cap on applying the full stream | Keeps the knowledge in the weights and keeps evaluation inside one GPU. |
| Probes | Free generation on a sample of facts at several stream checkpoints: direct, paraphrase, multi-hop, unrelated facts, general capability | Unchanged; sampling keeps verifier time small. |

Open conflict with the repository requirements: `resources/requirement.md`
asks for at least five days of agent execution per task. A 6 to 12 hour limit
is far below that, even at 12 hours for each of three steps. The author owns
this call; record it in the task README as a deliberate exception or raise the
limit later.

Smaller scale changes two risks. A 10K stream is inside the range where
AlphaEdit-class methods are reported stable on the standard metrics, so the
difficulty has to come from free-generation scoring, multi-hop use, revision,
and deletion, not from stream length. And an agent may find that plain
constrained finetuning with replay is competitive at this size, which the
first measurement must check.

First measurement, now sized for one A100: MEMIT, AlphaEdit, UltraEdit, and a
LoRA-with-replay baseline on a 10K slice with the chosen model, scored by the
probes above, next to in-context and retrieval ceilings.

## Traditional candidates without language models (2026-12-03)

The author asked for a lighter or more traditional research problem that does
not use an LLM, on one A100 with a 6 to 12 hour limit. The language-model
candidates above stay on record but are no longer the proposal. The author
will choose among the four below.

Literature read for this round, from search summaries only:

| Area | Sources | State |
| --- | --- | --- |
| Loss of plasticity | [Dohare et al., Nature 2024](https://www.nature.com/articles/s41586-024-07711-7); [spectral collapse](https://arxiv.org/pdf/2509.22335); [attribution-based utility](https://arxiv.org/pdf/2605.06834); [barriers for learning](https://arxiv.org/pdf/2510.00304) (ICLR 2026); [replay with Transformers](https://www.researchgate.net/publication/390213378_Experience_Replay_Addresses_Loss_of_Plasticity_in_Continual_Learning); [theory](https://arxiv.org/pdf/2605.09044) | Networks trained continually stop being able to learn. Continual backpropagation, L2, and shrink-and-perturb each help on some benchmarks and fail on others: L2 is reported to fail on Continual ImageNet and continual backpropagation on Incremental CIFAR. No standard cross-method comparison was found. |
| Analytic continual learning | [ACIL](https://arxiv.org/pdf/2205.14922v2.pdf); [AOCIL](https://arxiv.org/html/2403.15751v1); [REAL](https://arxiv.org/html/2403.13522v1); [AnaCP](https://arxiv.org/html/2511.13880v1) (NeurIPS 2025); RanPAC | A recursive least-squares classifier on frozen features gives the same result as training on all data at once. The backbone must stay frozen, and almost all results use a pretrained one. |
| Exemplar-free class-incremental learning from scratch | [GATF](https://arxiv.org/html/2606.25347); [discrimination and consistency](https://www.ijcai.org/proceedings/2025/0715.pdf) (IJCAI 2025); [CVPR 2026](https://openaccess.thecvf.com/content/CVPR2026/papers/Zhang_Exemplar-Free_Class_Incremental_Learning_via_Preserving_Class-Discriminative_Structure_CVPR_2026_paper.pdf); [AMGC](https://arxiv.org/pdf/2409.13275) | Still active in 2026 on CIFAR-100, TinyImageNet, and ImageNet-100. I did not retrieve current accuracy tables. |
| Budgeted online continual learning | [Real-time evaluation](https://arxiv.org/abs/2302.01047v3) (CVPR 2023); [computationally budgeted CL](https://arxiv.org/pdf/2303.11165.pdf) | Under a fixed compute budget, plain replay beats most published methods. |
| Hypernetworks for continual learning | [von Oswald et al.](https://arxiv.org/pdf/1906.00695); [partial hypernetworks](https://arxiv.org/html/2306.10724v1); [HINT](https://arxiv.org/pdf/2405.15444) | Generate task weights from an embedding; mostly needs the task identity at test time. |

| # | Candidate | Weight programming | Golden oracle | Open problem | Compute |
| --- | --- | --- | --- | --- | --- |
| T1 | One learner that neither forgets nor loses plasticity | Update rule plus direct weight operations (resets, shrinking, reinitialisation) | Ceiling known by construction: a fresh network per task for plasticity, joint training for retention. Reference: strongest published rule. | Yes; no published rule holds on all standard benchmarks | Small networks, minutes per run |
| T2 | Single-pass, order-invariant learner from scratch | Weights written in closed form, no gradient descent required | Exact: recursive least squares on fixed features equals the all-data solution. Ceiling: joint backprop training. | Yes beyond a frozen linear head | Minutes per run |
| T3 | Exemplar-free class-incremental learning from scratch | Training | Ceiling: joint training. Reference: strongest published method. | Yes, but crowded | About an hour per run |
| T4 | Hand-built in-context continual learner (candidate B above) | Weights written by hand | Exact closed form | Narrow | Seconds per run |

### T1. A learner that keeps learning and keeps what it learned

**Request.** Deliver a learner (`init`, `update(batch)`, `predict`) for a fixed
small architecture. It is run on long task sequences of several kinds, such as
permuted inputs, changing label sets, and class-incremental image streams,
with one configuration for all of them and no stored samples beyond a small
cap.

**Evidence.** On private sequences: accuracy on each new task compared with a
freshly initialised network trained on that task alone, and accuracy on earlier
tasks compared with joint training. Both references are computed by the author
in advance and are independent of any submitted method.

**Why it is hard.** Published fixes are benchmark-specific. Methods that keep
plasticity (resets, perturbation) tend to erase old knowledge, and methods that
protect old knowledge tend to freeze the network. A single setting must hold
across sequence types the agent has not seen. Experiments are cheap, so the
work is hypothesis, test, and revision, which is the research skill in
question.

**Nearest existing task.** FrontierSWE `optimizer-design` asks for an optimizer
that converges faster on ten stationary workloads. It has no task sequence and
measures neither forgetting nor plasticity.

**Risks.** Replay within the sample cap may do well, so the cap needs
calibration. "Any valid route" must exclude growing the network.

### T2. Single-pass, order-invariant learner

**Request.** Deliver a learner that sees each example once, in bounded memory,
with no pretrained weights. Its final weights must not depend on the order in
which classes or tasks arrive.

**Evidence.** Feed the same data in several private orders, including
class-by-class. Check that predictions agree across orders within a stated
tolerance, then measure test accuracy.

**Oracle.** Recursive least squares on fixed random features passes the
invariance check exactly and gives a known accuracy. Joint backprop training
gives the ceiling. The research question is how much of the gap can be closed
while keeping exact invariance: layer-wise closed-form features, kernel
approximations, and similar.

**Why it is hard.** The invariance check rules out gradient training in the
usual form, so repositories cannot be reused. Bounded memory rules out storing
the data. Learning good features without backpropagation is an old, unsolved
problem.

**Risks.** A strong fixed feature map, such as large random convolutional
features, may reach high accuracy on small images with little research. The
memory and parameter caps set the difficulty and need measurement.

### T3. Exemplar-free class-incremental learning from scratch

**Request.** Train a fixed-size network on CIFAR-100 or TinyImageNet in 10 or
20 class groups, storing no images, and classify among all classes seen.

**Why it is weaker.** Public code libraries implement most methods, so reaching
the published level is mostly engineering. Beating it is real research, but the
margin over a cloned method would be a few points and noisy.

### T4. Hand-built in-context continual learner

As candidate B above: weights for a small transformer that runs a named online
algorithm over a task stream, checked against the closed form on long streams.
It has the cleanest oracle and the lowest importance.

### Recommendation for this round

**T1** if importance comes first: loss of plasticity together with forgetting
is a recognised open problem, the ceilings are known without any oracle
implementation, and every experiment fits in minutes on one GPU.

**T2** if a provable oracle and literal weight writing come first.

The 6 to 12 hour limit still conflicts with the five-day workload target in
`resources/requirement.md`; that decision stays with the author.

## Development log

### 2026-12-03

Executed: read `resources/requirement.md` and the task-design skill; inspected
the task tree and the strawberry and orange READMEs; ran 19 web searches on
lifelong editing, hypernetwork adapters, continual merging, sparse memory
finetuning, constructed weights, and agent benchmarks; wrote this document.

Not done: no paper was read in full, no code or model was run, no oracle was
tested, no `instruction.md` was drafted, no `harbor check` was run. External
benchmark comparisons marked unverified above remain open.

Next: author picks a candidate. For A, the first action is the UltraEdit
free-generation measurement described under Recommendation.

### 2026-12-03 (second entry)

Executed: five subagents inspected benchmark task lists from repositories and
paper tables (FrontierSWE v1 and v2, DeepSWE, Multi-step SWE, SWE-Marathon v1,
MLE-bench, PaperBench, RE-Bench and HCAST, WeightBench, and twelve other
ML-research agent benchmarks). Section 6 now records what was read and what
was only partly visible. Added the author's open-problem criterion, dropped
candidates D and F, and merged A and E into one three-step recommendation.

Not done: the first measurement is not run; several benchmark sites were
blocked from this session; the weight-space-programming follow-up papers were
read at abstract level only.

### 2026-12-03 (third entry)

Recorded the author's decisions: lightweight model, one A100, 6 to 12 hour
limit, any route. Added the lightweight scope and the conflict with the
five-day workload requirement. Nothing was run.

### 2026-12-03 (fourth entry)

The author asked for a traditional problem without an LLM and will choose the
task. Ran five searches on plasticity loss, analytic continual learning,
exemplar-free class-incremental learning, budgeted online learning, and
hypernetworks; added candidates T1 to T4. Nothing was run, and accuracy figures
for current methods were not retrieved.

### 2026-12-03 (fifth entry)

The author chose T1. Its brief and design are in [plasticity-retention-learner](plasticity-retention-learner/README.md).
