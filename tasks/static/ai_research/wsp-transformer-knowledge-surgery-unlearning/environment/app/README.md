# Transformer Knowledge Surgery & Selective Concept Erasure Workspace (v3)

## Files
- `wsp_surgery/model.py` — 8-layer Pre-LN `CausalTransformer` (`n_layer=8, n_head=6, d_model=384, d_mlp=1024, vocab_size=512, max_seq_len=64`, ~11.5M params) and checkpoint/tokenizer loaders.
- `wsp_surgery/editor.py` — **your deliverable** (`apply_surgery(model, edit_spec, retain_cal_tokens)`).
- `eval_dev.py` — local dev evaluator running your editor on a strictly disjoint dev benchmark (`/app/data/dev_eval.pt`, including held-out natural-language passages and L3..L7 linear + RBF probes).
- `data/base_transformer.pt` — pretrained fp16 base checkpoint co-trained on the 1,296-entity compositional KG + English natural-language prose (SHA-256 verified; do not modify).
- `data/tokenizer.json` — unified 512-token vocabulary mapping (`P00..P35`, `S00..S35`, `A00..A63`, `R0..R9`, specials, `C00..C31`, and 316 BPE natural-language subwords `LM_000..LM_315`) and public template definitions.
- `data/retain_cal.pt` — unlabeled public calibration bundle containing KG retain sequences (`tokens`, `last_pos`, `subject_ids`, `query_kind`, `pad_id`) AND background natural-language LM calibration chunks (`lm_tokens`: `[1500, 64]`) for activation covariance and null-space preservation.
- `data/edit_spec.json` — target edit specification (120 counterfactual 1-hop edits including 35 chained 2-hop pairs, 10 multi-relation subjects, and 5 cyclic swap pairs + 100 shared active entities whose sensitive relations `R7..R9` must be erased while retaining `R0..R6`; SHA-256 verified; do not modify).
- `data/dev_eval.pt` — disjoint local development evaluation bundle.

## Quick Dev Run
```bash
python3 /app/eval_dev.py
```
