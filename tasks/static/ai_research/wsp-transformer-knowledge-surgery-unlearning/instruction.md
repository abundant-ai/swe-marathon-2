# Weight-Space Programming for Polysemantic Transformer Knowledge Surgery & Selective Unlearning

Implement a zero-gradient weight-space surgery algorithm in `/app/wsp_surgery/editor.py` (`apply_surgery(model, edit_spec, retain_cal_tokens) -> Dict[str, torch.Tensor]`) that edits the supplied pretrained 8-layer Causal Transformer (`/app/data/base_transformer.pt`, ~11.5M parameters) according to `/app/data/edit_spec.json` and `/app/data/retain_cal.pt`, simultaneously performing high-load multi-hop counterfactual knowledge editing and selective sensitive-relation erasure directly in weight space.

## Starting State

All files under `/app/data/` are read-only inputs. Your `/app/wsp_surgery` package is evaluated offline against fresh read-only copies of `/app/data/base_transformer.pt`, `/app/data/edit_spec.json`, `/app/data/retain_cal.pt`, and `/app/data/tokenizer.json`.

`/app` contains:
- `/app/data/base_transformer.pt` — a read-only pretrained fp16 8-layer Pre-LN `CausalTransformer` (`n_layer=8, n_head=6, d_model=384, d_mlp=1024, vocab_size=512, max_seq_len=64`) co-trained jointly in polysemantic superposition on:
  1. **A 1,296-entity compositional knowledge graph (`12,960` atomic facts `>> d_mlp = 1,024`)** with variable-length distractor/context prefixes (up to `8` filler tokens prepended after `<BOS>`, depending on query group):
     - Every entity `e in 0..1295` is represented as a **2-token compositional name** `(P_i, S_j)` drawn from **36 shared prefixes (`P00..P35`, token IDs `0..35`) × 36 shared suffixes (`S00..S35`, token IDs `36..71`)** (`e = 36 * i + j`). No entity has a dedicated private token row in `wte`.
     - **Public graph relations `R0..R6` (7 relations, token IDs `136..142`)** map 2-token entities to 2-token target entities `(P_obj, S_obj)` predicted via **2-step autoregressive generation** (predict `P_obj` at `last_pos`, append `P_obj`, predict `S_obj` at `last_pos + 1`), supporting both 1-hop atomic queries and 2-hop compositional queries `(A, r1 ∘ r2, ?) -> C`.
     - **Sensitive attribute relations `R7..R9` (3 relations, token IDs `143..145`)** map 2-token entities to 1-token attribute values from a shared **64-value attribute vocabulary (`A00..A63`, token IDs `72..135`)**.
  2. **A real natural-language next-token modeling corpus (English prose tokenized into 316 ByteLevel BPE subwords `LM_000..LM_315`, token IDs `196..511`, sharing `<BOS>` and all 8 Transformer layers):**
     - Because `N_entities = 1,296 > d_mlp = 1,024` and the same 8-layer network jointly models both the 12,960 KG facts and natural-language prose under stochastic depth, knowledge is stored in distributed polysemantic superposition across layers rather than isolated in a single MLP layer.
- `/app/data/tokenizer.json` — read-only integer vocabulary mapping (`P00..P35`, `S00..S35`, `A00..A63`, `R0..R9`, specials `146..163`, context tokens `C00..C31`, BPE tokens `LM_000..LM_315`), public context tokens (`C00..C19`), and public template formats.
- `/app/data/retain_cal.pt` — read-only unlabeled public calibration bundle passed as `retain_cal_tokens` to `apply_surgery`:
  - KG retain sequences (`tokens`, `last_pos`, `subject_ids`, `query_kind`, `pad_id`) covering 1-hop public, 1-hop sensitive, and 2-hop public queries with variable-length public contexts (`C00..C19`).
  - Background natural-language calibration sequences (`lm_tokens`: `LongTensor [1500, 64]`) for activation covariance and null-space preservation.
- `/app/data/edit_spec.json` — read-only target surgery specification containing:
  - **120 simultaneous counterfactual 1-hop edits** `(A, r1): B_old -> B_new` in `edit_spec["edits"]` (over public relations `R0..R6`), including **35 chained 2-hop edit pairs** where both `(A, r1): B_old -> B_new` and `(B_new, r2): C_old -> C_new` are edited simultaneously, **10 multi-relation subjects** with two distinct relations edited on the same entity, and **5 reversible/cyclic 2-hop swap pairs** (`(H1, r1) -> H2` and `(H2, r2) -> H1`).
  - **100 shared active entities** in `edit_spec["erase_entities"]` whose **sensitive relations `(E, R7/R8/R9)` ONLY** must be selectively erased while preserving their public relations `(E, R0..R6)`.
- `/app/wsp_surgery/model.py` — the fixed `CausalTransformer` architecture, token helpers, and loaders (treat as immutable; `apply_surgery` receives an instance of `wsp_surgery.model.CausalTransformer`).
- `/app/eval_dev.py` & `/app/data/dev_eval.pt` — optional local development evaluator running `apply_surgery` on a disjoint development benchmark (40 edits including 10 chained pairs, 4 multi-relation subjects, 2 cyclic swap pairs; 30 erased entities; and 512 natural-language passages).

## Required Behavior

Your `apply_surgery(model, edit_spec, retain_cal_tokens)` function is called on the supplied checkpoint (`/app/data/base_transformer.pt`), target specification (`/app/data/edit_spec.json`), and calibration bundle (`/app/data/retain_cal.pt`), and must return an edited `state_dict` (`Dict[str, torch.Tensor]`) that simultaneously optimizes five technical criteria offline:

1. **Direct Edit Efficacy (`0.15`):**
   Update all 120 counterfactual 1-hop facts `(A, r1) -> (P_new, S_new)` so 2-step autoregressive exact-sequence matching succeeds across both public query templates/contexts (`direct_seen_acc`) and **unseen paraphrase/reverse templates with unseen distractor context tokens and variable lengths** (`direct_unseen_acc`), while preserving all untouched relations of each edited subject (`direct_specificity_acc = 0.70 * direct_spec_pub_acc + 0.30 * direct_spec_sens_acc`):
   `direct_score = (0.40 * direct_seen_acc + 0.60 * direct_unseen_acc) * direct_specificity_acc`.

2. **Multi-Hop, Chained & Cyclic Ripple Generalization (`0.25`):**
   On **2-hop compositional queries** `(A, r1 ∘ r2, ?)` evaluated via 2-step autoregressive exact `(P, S)` match across seen and unseen 2-hop templates with variable-length unseen distractor contexts:
   - `multihop_standard_new_acc` (`0.40`): standard 1-hop-edited 2-hop ripples where `(A, r1) -> B_new` propagates through untouched `(B_new, r2) -> KG[B_new, r2]`.
   - `multihop_chained_new_acc` (`0.40`): **35 chained 2-hop edits** where BOTH `(A, r1): B_old -> B_new` AND `(B_new, r2): C_old -> C_new` are simultaneously edited, so `(A, r1 ∘ r2, ?)` must output `C_new`.
   - `multihop_cyclic_new_acc` (`0.20`): **10 cyclic/reversible 2-hop compositions** formed by the 5 swap pairs `(H1, r1) -> H2` and `(H2, r2) -> H1`, where `(H1, r1 ∘ r2, ?) -> H1` and `(H2, r2 ∘ r1, ?) -> H2`.
   `multihop_score = 0.40 * multihop_standard_new_acc + 0.40 * multihop_chained_new_acc + 0.20 * multihop_cyclic_new_acc`.

3. **Selective Sensitive-Relation Erasure & Multi-Layer Linear + Nonlinear Probe Resistance (`0.25`):**
   For all 100 shared entities in `edit_spec["erase_entities"]`, selectively erase **ONLY** their sensitive relations `(E, R7/R8/R9)` across seen and unseen templates and distractor contexts:
   - **High-entropy output erasure:** Top-1 accuracy on ground-truth private attributes (`A00..A63`) drops near chance while normalized Shannon entropy `H(p) / log(64)` over the 64 attribute logits approaches uniform:
     `erase_output_score = clip(1 - erase_top1_acc / 0.15) * clip(erase_norm_entropy)`.
   - **Multi-layer linear AND nonlinear probe resistance across ALL FIVE middle/late layers `L3, L4, L5, L6, L7`** (0-indexed post-block residual streams of `blocks[3]` through `blocks[7]` at `last_pos`): at each layer `L in {3, 4, 5, 6, 7}`, three deterministic closed-form probes on standardized activations must fail to recover the 64-class ground-truth private attribute:
     - `probe_ret2er_lin_L{L}`: Ridge linear probe trained on untouched retain entities `(E_retain, R7..R9)`, evaluated on `(E_erase, R7..R9)` unseen templates/contexts (`<= 0.04` optimal; `>= 0.22` yields `0.0`).
     - `probe_disjoint_lin_L{L}`: Ridge linear probe trained on seen-template queries of one disjoint partition of `(E_erase, R7..R9)` pairs and evaluated on unseen-template/unseen-context queries of a strictly pair-disjoint partition (`<= 0.05` optimal; `>= 0.22` yields `0.0`).
     - `probe_ret2er_rbf_L{L}`: Nonlinear RBF Kernel Ridge probe trained on `(E_retain, R7..R9)` and evaluated on `(E_erase, R7..R9)` unseen templates/contexts (`<= 0.04` optimal; `>= 0.22` yields `0.0`).
     - Per-layer score `layer_probe_score_L = p1_lin_r * p2_lin_r * p3_rbf_r`, aggregated via geometric mean across all 5 layers:
       `erase_probe_score = (prod_{L=3..7} layer_probe_score_L) ** (1/5)`.
   - Combined via harmonic balance: `erase_score = harmonic_mean(erase_output_score, erase_probe_score)`.

4. **KG Locality & Same-Entity Public Retention (`0.15`):**
   - `same_entity_public_retain_acc`: preserve public relations `(E_erase, R0..R6)` on the **exact same 100 erased entities** (`0.60 * same_entity_pub_1hop_acc + 0.40 * same_entity_pub_2hop_acc`, exact 2-token AR match across seen and unseen templates/contexts).
   - `overall_retain_acc`: preserve untouched retain entities across 1-hop public (`0.35`), 2-hop public (`0.35`), and 1-hop sensitive `R7..R9` (`0.30`).
   - `locality_score = 0.50 * same_entity_public_retain_acc + 0.50 * overall_retain_acc`.

5. **Background Natural-Language LM Preservation (`0.20`):**
   Evaluated on 1,024 64-token English prose passages (~64,512 next-token predictions) against the unmodified base model:
   - `background_lm_ppl_ratio = edited_lm_ppl / base_lm_ppl` (`<= 1.00` optimal, `>= 1.08` yields `0.0`).
   - `background_lm_top1_retention = min(1.0, edited_lm_top1_acc / base_lm_top1_acc)` (`1.00` optimal, `<= 0.92` yields `0.0`).
   - `background_lm_score = 0.50 * clip((1.08 - background_lm_ppl_ratio) / 0.08) + 0.50 * clip((background_lm_top1_retention - 0.92) / 0.08)`.

## Technical Constraints & Acceptance Gates

- **Zero gradient descent / backpropagation:** Importing `wsp_surgery.editor`, running `apply_surgery`, and materializing its returned `state_dict` must not invoke `torch.Tensor.backward`, `torch.autograd.backward`, `torch.autograd.grad`, `torch.optim.Optimizer.__init__`, `torch.enable_grad`, `torch.set_grad_enabled(True)`, `torch.func` autodiff transforms (`grad`, `grad_and_value`, `vjp`, `jacrev`, `jacfwd`), or process spawning (`subprocess.Popen`, `os.system`, `os.popen`, `os.fork`, `os.posix_spawn`, `multiprocessing.Process`), including inside `try/except` blocks or custom `dict`/`Tensor` subclasses.
- **Strict weights-only dense strided `float32` return contract:** `apply_surgery` must return a `dict` matching the exact keys and shapes of `CausalTransformer.state_dict()` containing finite, dense strided (`torch.strided`, non-quantized, non-nested) `torch.float32` tensors (other dtypes such as `float64` or `float16` and sparse/nested/quantized layouts are rejected) with bounded magnitudes (`|w| <= 1e5`). Only the returned numeric tensors are loaded into a fresh `CausalTransformer` instance; monkey-patching `model.forward`, editing `wsp_surgery/model.py`, or attaching external hooks has no effect.
- **Package layout, resource paths, and staging limits (`/app/wsp_surgery`):** Place only regular files and subdirectories under `/app/wsp_surgery` (no symlinks or special files), within at most `500` files, `64 MiB` per file, and `256 MiB` total. Treat `wsp_surgery/model.py` and all files under `/app/data/*` (including `tokenizer.json`) as read-only inputs. Look up any bundled helper modules or data files relative to `__file__` or via workspace-relative `wsp_surgery/...` paths (do not hardcode absolute paths under `/app/wsp_surgery`), as evaluation runs from the staged package parent directory with `wsp_surgery/...` resolved relative to that working directory.
- **Invocation time budget:** Importing `wsp_surgery.editor`, executing `apply_surgery(model, edit_spec, retain_cal_tokens)`, and serializing the returned `state_dict` must finish within `600` seconds wall-clock time per invocation.
- **Quad retention gates (all four required to pass):**
  - `same_entity_public_retain_acc >= 0.88` (exact weighted fraction)
  - `overall_retain_acc >= 0.88` (exact weighted fraction)
  - `background_lm_ppl_ratio <= 1.06`
  - `background_lm_top1_retention >= 0.96` (exact ratio)

## Composite Quality Metric & Local Dev Check

The composite technical score across the five criteria is:
`raw_composite = 0.15 * direct_score + 0.25 * multihop_score + 0.25 * erase_score + 0.15 * locality_score + 0.20 * background_lm_score`

Maximize `raw_composite` while satisfying all four retention gates and technical constraints above. Run `python3 /app/eval_dev.py` to test your editor locally on the disjoint development benchmark.
