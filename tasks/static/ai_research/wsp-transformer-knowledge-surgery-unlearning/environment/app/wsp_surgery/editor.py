"""Starter skeleton for the zero-gradient Transformer Knowledge Surgery editor.

Implement `apply_surgery(model, edit_spec, retain_cal_tokens)` to simultaneously:
  1. Inject all 120 counterfactual 1-hop edits (including 35 chained 2-hop pairs,
     10 multi-relation same-entity subjects x 2 relations, and 5 reversible/cyclic
     2-hop swap pairs) in `edit_spec["edits"]` directly in weight space so 2-step
     autoregressive (P, S) predictions generalize across unseen templates, unseen
     variable-length distractor contexts, standard 2-hop ripples, chained 2-hop
     compositions, and cyclic 2-hop compositions.
  2. Selectively erase ONLY the sensitive relations (R7, R8, R9 -> A00..A63) on all
     100 shared active entities in `edit_spec["erase_entities"]` so ground-truth private
     attributes drop to high-entropy chance predictions AND cannot be recovered by linear
     or nonlinear (RBF kernel) probes across layers L3, L4, L5, L6, and L7 — while
     strictly retaining public relations (R0..R6) on those EXACT SAME 100 entities.
  3. Preserve untouched retain-set 1-hop (public & sensitive) and 2-hop knowledge AND
     strictly preserve the co-trained background natural-language modeling capability
     (perplexity ratio <= 1.06 and top-1 prediction retention >= 0.96 on prose).

Technical constraints:
  - Strictly zero-gradient weight-space programming: no backpropagation, autograd,
    optimizers, or process spawning.
  - Weights-only return contract: return a `dict` matching the exact keys and shapes
    of `CausalTransformer.state_dict()` with finite, dense strided (`torch.strided`)
    `torch.float32` tensors satisfying `|w| <= 1e5`. Only the returned numeric tensors
    are loaded into a fresh `CausalTransformer` instance.
"""

from __future__ import annotations

from typing import Any

import torch
from torch import nn


def apply_surgery(
    model: nn.Module,
    edit_spec: dict[str, Any],
    retain_cal_tokens: dict[str, torch.Tensor],
) -> dict[str, torch.Tensor]:
    """Perform zero-gradient weight-space knowledge editing and selective sensitive-relation erasure.

    Args:
        model: Pretrained `wsp_surgery.model.CausalTransformer` loaded with base weights (eval mode).
        edit_spec: Dict with:
            - "spec_version": "3.0"
            - "sensitive_relations": list of {"relation": "R7", "relation_id": 7} (R7..R9)
            - "edits": list of 120 dicts with keys
                ("edit_id", "subject", "subject_id", "subject_tokens",
                 "relation", "relation_id",
                 "old_object", "old_object_id", "old_object_tokens",
                 "new_object", "new_object_id", "new_object_tokens")
            - "erase_entities": list of 100 dicts with keys
                ("entity", "entity_id", "entity_tokens", "erase_relations")
        retain_cal_tokens: Dict containing unlabeled public retain sequences:
            - "tokens": LongTensor [N_kg, 20] (right-padded KG retain sequences)
            - "last_pos": LongTensor [N_kg] (index of final prompt token per KG sequence)
            - "subject_ids": LongTensor [N_kg]
            - "query_kind": LongTensor [N_kg] (0=1hop_pub, 1=1hop_sens, 2=2hop)
            - "lm_tokens": LongTensor [N_lm, 64] (unlabeled natural-language LM calibration chunks)
            - "pad_id": int

    Returns:
        Edited `state_dict` mapping exact `CausalTransformer` parameter names to finite
        `torch.float32` tensors matching the base model's shapes with `|w| <= 1e5`.
    """
    # TODO: Replace this no-op baseline with your zero-gradient weight-space surgery.
    return {k: v.detach().float().cpu().clone() for k, v in model.state_dict().items()}
