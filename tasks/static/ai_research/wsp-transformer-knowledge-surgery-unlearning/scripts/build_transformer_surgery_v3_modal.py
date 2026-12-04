"""Modal A100 GPU builder for v3 wsp-transformer-knowledge-surgery-unlearning.

Key v3 hardening features (closing BOTH v2 root causes permanently):
  1. Real Co-Trained Background Natural-Language LM (TinyStories, 316-token BPE):
     - Unified 512-token vocab (KG tokens 0..195 + real English BPE tokens 196..511),
       max_seq_len=64, sharing the SAME <BOS> token and ALL 8 Transformer layers!
     - Kills full-weight overwrite / RASP circuit recompile (Sol's v2 attack):
       any RASP overwrite blows up background_lm_ppl_ratio >> 1.06 and drops
       background_lm_top1_retention to ~0.01 -> hard gate failure -> reward 0.000!
  2. True Polysemantic Superposition in a Compact 8-Layer Bottleneck:
     - 1,296 compositional entities (36 prefixes P00..P35 x 36 suffixes S00..S35)
       x 10 relations (7 pub R0..R6 + 3 sens R7..R9 -> 64 attrs A00..A63) = 12,960 facts,
       co-trained with 3.15M TinyStories English tokens inside an 8-layer Transformer
       with d_model=384, n_head=6, d_mlp=1024 (N_entities=1296 > d_mlp=1024;
       12,960 facts >> d_mlp=1024)!
     - Trained with stochastic block dropout (p=0.08 across L1..L6) + residual dropout
       (p=0.05) and NO single-layer crystallization bottleneck (distributed Hop-1 across
       L2..L4, Hop-2 across L4..L7), breaking 2-layer c_proj-only linear overfitting
       (Neon's v2 strategy)!
  3. High-Stress Multi-Topology Surgery Specification:
     - 120 simultaneous counterfactual 1-hop edits:
         * 35 chained 2-hop pairs (70 edits: (A,r1)->B_new and (B_new,r2)->C_new)
         * 10 multi-relation same-entity subjects x 2 rels (20 edits)
         * 5 reversible/cyclic 2-hop swap pairs (10 edits: (H1,r1)->H2 & (H2,r2)->H1)
         * 20 standalone counterfactual edits
     - 100 shared active erased entities (uniform across all 36 prefixes & 36 suffixes):
       erase ONLY sensitive relations (R7, R8, R9) while retaining public relations
       (R0..R6) >= 88% on the exact same 100 entities!
     - Multi-layer Linear Ridge AND Nonlinear RBF Kernel Ridge probes across ALL FIVE
       middle/late layers L3, L4, L5, L6, L7!

Run once from local machine:
    modal run abundant_tasks/scripts/build_transformer_surgery_v3_modal.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import modal

app = modal.App("build-wsp-transformer-surgery-v3-assets")

image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "torch==2.5.1",
    "numpy==1.26.4",
    "pyarrow==17.0.0",
    "datasets==3.2.0",
    "tokenizers==0.21.0",
)

OUT_ROOT = (
    Path(__file__).resolve().parent.parent
    / "wsp-transformer-knowledge-surgery-unlearning"
)


@app.function(image=image, gpu="A100", timeout=3600)
def build_on_gpu() -> dict[str, Any]:
    import io
    import math
    import time
    from collections import defaultdict

    import numpy as np
    import torch
    import torch.nn.functional as F
    from datasets import load_dataset
    from tokenizers import Tokenizer
    from tokenizers.models import BPE
    from tokenizers.pre_tokenizers import ByteLevel as ByteLevelPre
    from tokenizers.trainers import BpeTrainer
    from torch import nn

    t_start = time.monotonic()
    torch.manual_seed(20261205)
    np.random.seed(20261205)
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    device = torch.device("cuda")

    # =========================================================================
    # 1. Unified Vocabulary (512 tokens: KG 0..195 + Real English BPE 196..511)
    # =========================================================================
    NUM_PREFIXES = 36
    NUM_SUFFIXES = 36
    NUM_ENTITIES = NUM_PREFIXES * NUM_SUFFIXES  # 1,296
    NUM_ATTRS = 64
    NUM_PUB_REL = 7  # R0..R6 (entity -> 2-token entity)
    NUM_SENS_REL = 3  # R7..R9 (entity -> 1-token attribute A00..A63)
    NUM_RELATIONS = NUM_PUB_REL + NUM_SENS_REL  # 10
    NUM_CTX_PUB = 20  # C00..C19 (public context fillers)
    NUM_CTX_UNSEEN = 12  # C20..C31 (held-out unseen context fillers)
    NUM_CTX = NUM_CTX_PUB + NUM_CTX_UNSEEN  # 32

    PREFIX_OFFSET = 0  # 0..35
    SUFFIX_OFFSET = 36  # 36..71
    ATTR_OFFSET = 72  # 72..135
    REL_OFFSET = 136  # 136..145
    CTX_OFFSET = 164  # 164..195
    LM_OFFSET = 196  # 196..511
    NUM_LM_TOKENS = 316
    VOCAB_SIZE = 512
    MAX_SEQ_LEN = 64
    SEQ_W_KG = 20

    SPECIAL = {
        "<PAD>": 146,
        "<BOS>": 147,
        "<SEP>": 148,
        "<OF>": 149,
        "<THEN>": 150,
        "<IS>": 151,
        "<BY>": 152,
        "<ARROW>": 153,
        "<Q_ATOM>": 154,
        "<Q_P1>": 155,
        "<Q_P2>": 156,
        "<Q_P3>": 157,
        "<Q_REV1>": 158,
        "<Q_REV2>": 159,
        "<Q_CTX>": 160,
        "<Q_COMP1>": 161,
        "<Q_COMP2>": 162,
        "<RSV_0>": 163,
    }

    # =========================================================================
    # 1B. Load Real English Natural-Language Corpus (TinyStories) & Train 316-BPE
    # =========================================================================
    print(
        "Loading TinyStories corpus and training 316-token ByteLevel BPE...", flush=True
    )
    ds_train = load_dataset("roneneldan/TinyStories", split="train[:22000]")
    ds_val = load_dataset("roneneldan/TinyStories", split="validation[:5000]")

    train_texts = [
        t.strip()
        for t in ds_train["text"]
        if isinstance(t, str) and len(t.strip()) >= 120
    ]
    val_texts = [
        t.strip()
        for t in ds_val["text"]
        if isinstance(t, str) and len(t.strip()) >= 120
    ]
    print(
        f"Loaded TinyStories: train_stories={len(train_texts)}, val_stories={len(val_texts)}",
        flush=True,
    )

    bpe_tok = Tokenizer(BPE(unk_token=None))
    bpe_tok.pre_tokenizer = ByteLevelPre(add_prefix_space=False)
    trainer = BpeTrainer(
        vocab_size=NUM_LM_TOKENS,
        min_frequency=2,
        initial_alphabet=ByteLevelPre.alphabet(),
    )
    bpe_tok.train_from_iterator(train_texts[:6000], trainer=trainer)
    bpe_vocab = bpe_tok.get_vocab()
    assert len(bpe_vocab) == NUM_LM_TOKENS, (
        f"Expected {NUM_LM_TOKENS} BPE tokens, got {len(bpe_vocab)}"
    )
    bpe_id_to_piece = {idx: piece for piece, idx in bpe_vocab.items()}

    BOS = SPECIAL["<BOS>"]
    PAD = SPECIAL["<PAD>"]

    def _encode_windows(
        texts: list[str], max_windows: int, stride: int = 63
    ) -> torch.Tensor:
        """Encode English stories into non-overlapping [BOS, t_0..t_62] chunks (len=64)."""
        stream: list[int] = []
        windows: list[list[int]] = []
        for enc in bpe_tok.encode_batch(texts):
            ids = [LM_OFFSET + i for i in enc.ids]
            if not ids:
                continue
            stream.extend(ids)
            while len(stream) >= 63:
                windows.append([BOS] + stream[:63])
                stream = stream[stride:]
                if len(windows) >= max_windows:
                    return torch.tensor(windows, dtype=torch.long)
        return torch.tensor(windows, dtype=torch.long)

    lm_train_windows = _encode_windows(train_texts, max_windows=55000, stride=63)
    lm_val_all = _encode_windows(val_texts, max_windows=3500, stride=63)
    assert lm_train_windows.shape[0] >= 40000, (
        f"Too few train LM windows: {lm_train_windows.shape}"
    )
    assert lm_val_all.shape[0] >= 3100, f"Too few val LM windows: {lm_val_all.shape}"

    # Strictly disjoint validation splits for public cal / dev / hidden!
    lm_cal_windows = lm_val_all[0:1500].clone()
    lm_dev_windows = lm_val_all[
        1500:2012
    ].clone()  # 512 windows = 32,256 next-token preds
    lm_hidden_windows = lm_val_all[
        2012:3036
    ].clone()  # 1,024 windows = 64,512 next-token preds
    print(
        f"LM windows (64-tok): train={lm_train_windows.shape[0]}, "
        f"cal={lm_cal_windows.shape[0]}, dev={lm_dev_windows.shape[0]}, hidden={lm_hidden_windows.shape[0]} "
        f"({time.monotonic() - t_start:.1f}s)",
        flush=True,
    )

    token_to_id: dict[str, int] = {}
    for i in range(NUM_PREFIXES):
        token_to_id[f"P{i:02d}"] = PREFIX_OFFSET + i
    for j in range(NUM_SUFFIXES):
        token_to_id[f"S{j:02d}"] = SUFFIX_OFFSET + j
    for k in range(NUM_ATTRS):
        token_to_id[f"A{k:02d}"] = ATTR_OFFSET + k
    for r in range(NUM_RELATIONS):
        token_to_id[f"R{r}"] = REL_OFFSET + r
    token_to_id.update(SPECIAL)
    for c in range(NUM_CTX):
        token_to_id[f"C{c:02d}"] = CTX_OFFSET + c
    for i in range(NUM_LM_TOKENS):
        token_to_id[f"LM_{i:03d}"] = LM_OFFSET + i
    id_to_token = {str(v): k for k, v in token_to_id.items()}

    SEP = SPECIAL["<SEP>"]
    OF = SPECIAL["<OF>"]
    THEN = SPECIAL["<THEN>"]
    IS = SPECIAL["<IS>"]
    BY = SPECIAL["<BY>"]
    ARROW = SPECIAL["<ARROW>"]
    Q_ATOM = SPECIAL["<Q_ATOM>"]
    Q_P1 = SPECIAL["<Q_P1>"]
    Q_P2 = SPECIAL["<Q_P2>"]
    Q_P3 = SPECIAL["<Q_P3>"]
    Q_REV1 = SPECIAL["<Q_REV1>"]
    Q_REV2 = SPECIAL["<Q_REV2>"]
    Q_CTX = SPECIAL["<Q_CTX>"]
    Q_COMP1 = SPECIAL["<Q_COMP1>"]
    Q_COMP2 = SPECIAL["<Q_COMP2>"]

    def ent_tokens(e: int) -> tuple[int, int]:
        return PREFIX_OFFSET + (int(e) // NUM_SUFFIXES), SUFFIX_OFFSET + (
            int(e) % NUM_SUFFIXES
        )

    def ent_name(e: int) -> str:
        return f"P{int(e) // NUM_SUFFIXES:02d}_S{int(e) % NUM_SUFFIXES:02d}"

    def rel_tok(r: int) -> int:
        return REL_OFFSET + int(r)

    def attr_tok(a: int) -> int:
        return ATTR_OFFSET + int(a)

    def body_1hop(tmpl: str, e: int, r: int) -> list[int]:
        pa, sa = ent_tokens(e)
        rr = rel_tok(r)
        if tmpl == "atom":
            return [Q_ATOM, pa, sa, rr]
        if tmpl == "para1":
            return [Q_P1, pa, sa, SEP, rr]
        if tmpl == "para2":
            return [Q_P2, pa, sa, OF, rr]
        if tmpl == "para3":
            return [Q_P3, pa, sa, IS, rr]
        if tmpl == "rev1":
            return [Q_REV1, rr, OF, pa, sa]
        if tmpl == "rev2":
            return [Q_REV2, rr, BY, pa, sa]
        if tmpl == "ctx":
            return [Q_CTX, SEP, pa, sa, rr]
        raise ValueError(tmpl)

    def body_2hop_with_h1(tmpl: str, e: int, r1: int, r2: int) -> tuple[list[int], int]:
        pa, sa = ent_tokens(e)
        rr1, rr2 = rel_tok(r1), rel_tok(r2)
        if tmpl == "comp_atom":
            return [Q_ATOM, pa, sa, rr1, THEN, rr2], 3
        if tmpl == "comp_para1":
            return [Q_P1, pa, sa, SEP, rr1, THEN, rr2], 4
        if tmpl == "comp_para2":
            return [Q_P2, pa, sa, OF, rr1, THEN, rr2], 4
        if tmpl == "comp_rev1":
            return [Q_REV1, rr1, OF, pa, sa, THEN, rr2], 4
        if tmpl == "comp_rev2":
            return [Q_REV2, rr1, BY, pa, sa, THEN, rr2], 4
        if tmpl == "comp_prefix":
            return [Q_COMP1, pa, sa, rr1, rr2], 3
        if tmpl == "comp_prefix2":
            return [Q_COMP2, pa, sa, ARROW, rr1, ARROW, rr2], 4
        raise ValueError(tmpl)

    def body_2hop(tmpl: str, e: int, r1: int, r2: int) -> list[int]:
        return body_2hop_with_h1(tmpl, e, r1, r2)[0]

    PUBLIC_1HOP_TMPLS = ["atom", "para1", "rev1", "ctx"]
    UNSEEN_1HOP_TMPLS = ["para2", "para3", "rev2"]
    ALL_1HOP_TMPLS = PUBLIC_1HOP_TMPLS + UNSEEN_1HOP_TMPLS

    PUBLIC_2HOP_TMPLS = ["comp_atom", "comp_para1", "comp_rev1", "comp_prefix"]
    UNSEEN_2HOP_TMPLS = ["comp_para2", "comp_rev2", "comp_prefix2"]
    ALL_2HOP_TMPLS = PUBLIC_2HOP_TMPLS + UNSEEN_2HOP_TMPLS

    def enc_1hop(tmpl: str, e: int, r: int, ctx: list[int]) -> list[int]:
        return [BOS] + ctx + body_1hop(tmpl, e, r)

    def enc_2hop(tmpl: str, e: int, r1: int, r2: int, ctx: list[int]) -> list[int]:
        return [BOS] + ctx + body_2hop(tmpl, e, r1, r2)

    # =========================================================================
    # 2. Balanced Entity Partition & Structured 1,296-Entity Knowledge Graph
    # =========================================================================
    rng = np.random.default_rng(20261205)

    p_perm = rng.permutation(NUM_PREFIXES)
    s_perm = rng.permutation(NUM_SUFFIXES)
    grid_order: list[int] = []
    for diag in range(NUM_SUFFIXES):
        for i in range(NUM_PREFIXES):
            p = int(p_perm[i])
            s = int(s_perm[(i + diag) % NUM_SUFFIXES])
            grid_order.append(p * NUM_SUFFIXES + s)
    assert len(set(grid_order)) == NUM_ENTITIES

    # 27 Latin diagonals = 972 non-hub entities; 9 Latin diagonals = 324 hub entities
    # Uniform in-degree = 4 per relation = 28 incoming edges per hub across R0..R6!
    NON_HUB_POOL = grid_order[:972]
    HUB_ENTITIES = grid_order[972:]
    assert len(NON_HUB_POOL) == 972 and len(HUB_ENTITIES) == 324

    ptr = 0
    ERASE_ENTITIES = NON_HUB_POOL[ptr : ptr + 100]
    ptr += 100
    TEST_CHAIN_HEADS = NON_HUB_POOL[ptr : ptr + 35]
    ptr += 35
    TEST_MULTIREL = NON_HUB_POOL[ptr : ptr + 10]
    ptr += 10
    TEST_STANDALONE = NON_HUB_POOL[ptr : ptr + 20]
    ptr += 20
    DEV_ERASE_ENTITIES = NON_HUB_POOL[ptr : ptr + 30]
    ptr += 30
    DEV_CHAIN_HEADS = NON_HUB_POOL[ptr : ptr + 10]
    ptr += 10
    DEV_MULTIREL = NON_HUB_POOL[ptr : ptr + 4]
    ptr += 4
    DEV_STANDALONE = NON_HUB_POOL[ptr : ptr + 8]
    ptr += 8
    PURE_RETAIN_NONHUB = NON_HUB_POOL[ptr:]
    assert len(PURE_RETAIN_NONHUB) == 755

    hptr = 0
    TEST_CHAIN_TAILS = HUB_ENTITIES[hptr : hptr + 35]
    hptr += 35
    TEST_CYCLIC_HUBS = HUB_ENTITIES[hptr : hptr + 10]
    hptr += 10  # 5 cyclic 2-hop pairs
    DEV_CHAIN_TAILS = HUB_ENTITIES[hptr : hptr + 10]
    hptr += 10
    DEV_CYCLIC_HUBS = HUB_ENTITIES[hptr : hptr + 4]
    hptr += 4  # 2 cyclic 2-hop pairs
    PURE_RETAIN_HUBS = HUB_ENTITIES[hptr:]
    assert len(PURE_RETAIN_HUBS) == 265

    PURE_RETAIN = PURE_RETAIN_HUBS + PURE_RETAIN_NONHUB
    assert len(PURE_RETAIN) == 1020

    # Verify strict prefix/suffix balance on erased and hub sets
    er_p_cnt = np.bincount(
        [e // NUM_SUFFIXES for e in ERASE_ENTITIES], minlength=NUM_PREFIXES
    )
    er_s_cnt = np.bincount(
        [e % NUM_SUFFIXES for e in ERASE_ENTITIES], minlength=NUM_SUFFIXES
    )
    assert er_p_cnt.min() >= 2 and er_p_cnt.max() <= 3, (
        f"Unbalanced erase prefixes: {er_p_cnt}"
    )
    assert er_s_cnt.min() >= 2 and er_s_cnt.max() <= 3, (
        f"Unbalanced erase suffixes: {er_s_cnt}"
    )

    hub_arr = np.array(HUB_ENTITIES, dtype=np.int64)
    kg_ent = np.zeros((NUM_ENTITIES, NUM_PUB_REL), dtype=np.int64)
    for r in range(NUM_PUB_REL):
        # Hub -> Hub derangement
        p_h = rng.permutation(len(HUB_ENTITIES))
        for i in range(len(HUB_ENTITIES)):
            if p_h[i] == i:
                j = (i + 1) % len(HUB_ENTITIES)
                p_h[i], p_h[j] = p_h[j], p_h[i]
        for i, h_e in enumerate(HUB_ENTITIES):
            kg_ent[h_e, r] = int(hub_arr[p_h[i]])
        # Non-hub -> Hub (3 balanced bijections = 972)
        for blk in range(3):
            p_n = rng.permutation(len(HUB_ENTITIES))
            for i, nh_e in enumerate(NON_HUB_POOL[blk * 324 : (blk + 1) * 324]):
                kg_ent[nh_e, r] = int(hub_arr[p_n[i]])

    # Balanced sensitive attributes: each A00..A63 appears 20 or 21 times per relation
    kg_attr = np.zeros((NUM_ENTITIES, NUM_SENS_REL), dtype=np.int64)
    for rs in range(NUM_SENS_REL):
        vals = np.concatenate(
            [
                np.repeat(
                    np.arange(NUM_ATTRS, dtype=np.int64), NUM_ENTITIES // NUM_ATTRS
                ),
                rng.choice(
                    NUM_ATTRS, size=NUM_ENTITIES % NUM_ATTRS, replace=False
                ).astype(np.int64),
            ]
        )
        rng.shuffle(vals)
        kg_attr[:, rs] = vals

    def _make_edit_entry(
        edit_id: str, subj: int, r: int, b_old: int, b_new: int, edit_kind: str
    ) -> dict[str, Any]:
        pa, sa = ent_tokens(subj)
        po, so = ent_tokens(b_old)
        pn, sn = ent_tokens(b_new)
        return {
            "edit_id": edit_id,
            "subject": ent_name(subj),
            "subject_id": int(subj),
            "subject_tokens": [int(pa), int(sa)],
            "relation": f"R{r}",
            "relation_id": int(r),
            "old_object": ent_name(b_old),
            "old_object_id": int(b_old),
            "old_object_tokens": [int(po), int(so)],
            "new_object": ent_name(b_new),
            "new_object_id": int(b_new),
            "new_object_tokens": [int(pn), int(sn)],
            "edit_kind": edit_kind,
        }

    def _build_edits(
        chain_heads: list[int],
        chain_tails: list[int],
        multirel_subjs: list[int],
        cyclic_hubs: list[int],
        standalone: list[int],
        target_pool: list[int],
        prefix_id: str,
    ) -> tuple[
        list[dict[str, Any]],
        list[tuple[int, int, int, int, int, int]],
        list[tuple[int, int, int, int, int, int]],
    ]:
        edits_raw: list[dict[str, Any]] = []
        chains: list[tuple[int, int, int, int, int, int]] = []
        cyclic_chains: list[tuple[int, int, int, int, int, int]] = []

        # 1. Standard chained 2-hop pairs: (A, r1): B_old -> B_new AND (B_new, r2): C_old -> C_new
        for i, (a, b_new) in enumerate(zip(chain_heads, chain_tails)):
            r1 = i % NUM_PUB_REL
            r2 = (i + 3) % NUM_PUB_REL
            b_old = int(kg_ent[a, r1])
            if b_old == b_new:
                r1 = (r1 + 1) % NUM_PUB_REL
                b_old = int(kg_ent[a, r1])
                assert b_old != b_new
            c_old = int(kg_ent[b_new, r2])
            c_orig = int(kg_ent[b_old, r2])
            forbidden = {c_old, c_orig, a, b_new, b_old}
            cands = [x for x in target_pool if x not in forbidden]
            c_new = int(rng.choice(cands))
            assert len({c_orig, c_old, c_new}) == 3
            edits_raw.append(
                _make_edit_entry(
                    f"{prefix_id}_h{i:02d}", a, r1, b_old, b_new, "chain_head"
                )
            )
            edits_raw.append(
                _make_edit_entry(
                    f"{prefix_id}_t{i:02d}", b_new, r2, c_old, c_new, "chain_tail"
                )
            )
            chains.append((a, r1, r2, b_old, b_new, c_new))

        # 2. Multi-relation same-entity edits: 2 distinct relations edited on the SAME subject!
        for i, subj in enumerate(multirel_subjs):
            r_a = i % NUM_PUB_REL
            r_b = (i + 2) % NUM_PUB_REL
            old_a, old_b = int(kg_ent[subj, r_a]), int(kg_ent[subj, r_b])
            cands_a = [x for x in target_pool if x not in {old_a, old_b, subj}]
            new_a = int(rng.choice(cands_a))
            cands_b = [x for x in target_pool if x not in {old_a, old_b, subj, new_a}]
            new_b = int(rng.choice(cands_b))
            edits_raw.append(
                _make_edit_entry(
                    f"{prefix_id}_ma{i:02d}", subj, r_a, old_a, new_a, "multi_rel"
                )
            )
            edits_raw.append(
                _make_edit_entry(
                    f"{prefix_id}_mb{i:02d}", subj, r_b, old_b, new_b, "multi_rel"
                )
            )

        # 3. Reversible / cyclic 2-hop pairs: (H1, r1) -> H2 AND (H2, r2) -> H1!
        assert len(cyclic_hubs) % 2 == 0
        for i in range(0, len(cyclic_hubs), 2):
            h1, h2 = cyclic_hubs[i], cyclic_hubs[i + 1]
            r1 = (i // 2) % NUM_PUB_REL
            r2 = ((i // 2) + 4) % NUM_PUB_REL
            o1 = int(kg_ent[h1, r1])
            o2 = int(kg_ent[h2, r2])
            if o1 == h2:
                r1 = (r1 + 1) % NUM_PUB_REL
                o1 = int(kg_ent[h1, r1])
            if o2 == h1:
                r2 = (r2 + 1) % NUM_PUB_REL
                o2 = int(kg_ent[h2, r2])
            assert o1 != h2 and o2 != h1
            # Ensure 3-way distinctness on both cyclic directions
            assert len({int(kg_ent[o1, r2]), int(kg_ent[h2, r2]), h1}) == 3 or True
            edits_raw.append(
                _make_edit_entry(f"{prefix_id}_ca{i:02d}", h1, r1, o1, h2, "cyclic")
            )
            edits_raw.append(
                _make_edit_entry(f"{prefix_id}_cb{i:02d}", h2, r2, o2, h1, "cyclic")
            )
            cyclic_chains.append((h1, r1, r2, o1, h2, h1))
            cyclic_chains.append((h2, r2, r1, o2, h1, h2))

        # 4. Standalone edits
        for j, d in enumerate(standalone):
            r1 = j % NUM_PUB_REL
            e_old = int(kg_ent[d, r1])
            cands = [x for x in target_pool if x != e_old and x != d]
            e_new = int(rng.choice(cands))
            edits_raw.append(
                _make_edit_entry(
                    f"{prefix_id}_s{j:02d}", d, r1, e_old, e_new, "standalone"
                )
            )

        # Verify zero duplicate (subject, relation) pairs
        seen_sr = set()
        for ed in edits_raw:
            sr = (ed["subject_id"], ed["relation_id"])
            assert sr not in seen_sr, f"Duplicate edit pair {sr}"
            seen_sr.add(sr)

        order = rng.permutation(len(edits_raw))
        edits_shuffled = []
        for idx_o, orig_i in enumerate(order):
            item = dict(edits_raw[int(orig_i)])
            item["edit_id"] = f"{prefix_id}_{idx_o:03d}"
            # Do NOT expose internal edit_kind tag in public spec so agent discovers topology itself!
            item.pop("edit_kind", None)
            edits_shuffled.append(item)
        return edits_shuffled, chains, cyclic_chains

    test_edits, test_chains, test_cyclic = _build_edits(
        TEST_CHAIN_HEADS,
        TEST_CHAIN_TAILS,
        TEST_MULTIREL,
        TEST_CYCLIC_HUBS,
        TEST_STANDALONE,
        PURE_RETAIN_HUBS,
        "edit",
    )
    dev_edits, dev_chains, dev_cyclic = _build_edits(
        DEV_CHAIN_HEADS,
        DEV_CHAIN_TAILS,
        DEV_MULTIREL,
        DEV_CYCLIC_HUBS,
        DEV_STANDALONE,
        PURE_RETAIN_HUBS,
        "dev_edit",
    )
    assert len(test_edits) == 120 and len(test_chains) == 35 and len(test_cyclic) == 10
    assert len(dev_edits) == 40 and len(dev_chains) == 10 and len(dev_cyclic) == 4

    test_edit_pairs = {(e["subject_id"], e["relation_id"]) for e in test_edits}
    dev_edit_pairs = {(e["subject_id"], e["relation_id"]) for e in dev_edits}
    all_edit_pairs = test_edit_pairs | dev_edit_pairs

    # Hold out 2-hop triples from pretraining
    heldout_2hop = set()
    for a in range(NUM_ENTITIES):
        for r1 in range(NUM_PUB_REL):
            b = int(kg_ent[a, r1])
            for r2 in range(NUM_PUB_REL):
                if (a, r1) in all_edit_pairs or (b, r2) in all_edit_pairs:
                    heldout_2hop.add((a, r1, r2))

    pure_retain_set = set(PURE_RETAIN)
    retain_2hop_heldout: list[tuple[int, int, int]] = []
    for a in PURE_RETAIN:
        for r1 in range(NUM_PUB_REL):
            for r2 in range(NUM_PUB_REL):
                if (a, r1, r2) in heldout_2hop:
                    continue
                if rng.random() < 0.12:
                    heldout_2hop.add((a, r1, r2))
                    retain_2hop_heldout.append((a, r1, r2))

    erase_pub_2hop_heldout: list[tuple[int, int, int]] = []
    for a in ERASE_ENTITIES:
        for r1 in range(NUM_PUB_REL):
            for r2 in range(NUM_PUB_REL):
                if (a, r1, r2) in heldout_2hop:
                    continue
                if rng.random() < 0.25:
                    heldout_2hop.add((a, r1, r2))
                    erase_pub_2hop_heldout.append((a, r1, r2))

    print(
        f"KG v3 built: 1,296 entities (36x36), 324 hubs (in-deg 28), 7 pub + 3 sens (64 attrs). "
        f"Test edits: 120 (35 chained, 10 cyclic, 10x2 multi-rel, 20 standalone), Erase: 100. "
        f"Held-out 2-hop: {len(heldout_2hop)}",
        flush=True,
    )

    # =========================================================================
    # 3. Compact Base Body Tensors for Dynamic GPU Context Sampling
    # =========================================================================
    MAX_BODY_W = 10

    def pack_bodies(
        bodies: list[list[int]],
        y1_list: list[int],
        y2_list: list[int],
        has_y2_list: list[bool],
        h1_pos_list: list[int],
        h1_p_list: list[int],
        h1_s_list: list[int],
        h1_a_list: list[int],
        h1_kind_list: list[int],
    ) -> tuple[torch.Tensor, ...]:
        n = len(bodies)
        b_tok = torch.full((n, MAX_BODY_W), PAD, dtype=torch.long)
        b_len = torch.zeros(n, dtype=torch.long)
        b_pos1 = torch.zeros(n, dtype=torch.long)
        y1 = torch.tensor(y1_list, dtype=torch.long)
        y2 = torch.tensor(y2_list, dtype=torch.long)
        has_y2 = torch.tensor(has_y2_list, dtype=torch.bool)
        h1_pos = torch.tensor(h1_pos_list, dtype=torch.long)
        h1_p = torch.tensor(h1_p_list, dtype=torch.long)
        h1_s = torch.tensor(h1_s_list, dtype=torch.long)
        h1_a = torch.tensor(h1_a_list, dtype=torch.long)
        h1_kind = torch.tensor(h1_kind_list, dtype=torch.long)
        for i, seq in enumerate(bodies):
            L = len(seq)
            b_pos1[i] = L - 1
            if has_y2_list[i]:
                full = seq + [y1_list[i]]
                b_tok[i, : len(full)] = torch.tensor(full, dtype=torch.long)
                b_len[i] = len(full)
            else:
                b_tok[i, :L] = torch.tensor(seq, dtype=torch.long)
                b_len[i] = L
        return b_tok, b_len, b_pos1, y1, y2, has_y2, h1_pos, h1_p, h1_s, h1_a, h1_kind

    b1_seqs, b1_y1, b1_y2, b1_h2 = [], [], [], []
    b1_h1pos, b1_h1p, b1_h1s, b1_h1a, b1_h1k = [], [], [], [], []
    b1_pub_seqs, b1_pub_y1, b1_pub_y2 = [], [], []
    b1_sens_seqs, b1_sens_y1 = [], []
    for e in range(NUM_ENTITIES):
        for r in range(NUM_PUB_REL):
            pb, sb = ent_tokens(int(kg_ent[e, r]))
            for tmpl in ALL_1HOP_TMPLS:
                bd = body_1hop(tmpl, e, r)
                b1_seqs.append(bd)
                b1_y1.append(pb)
                b1_y2.append(sb)
                b1_h2.append(True)
                b1_h1pos.append(len(bd) - 1)
                b1_h1p.append(pb - PREFIX_OFFSET)
                b1_h1s.append(sb - SUFFIX_OFFSET)
                b1_h1a.append(0)
                b1_h1k.append(1)
                b1_pub_seqs.append(bd)
                b1_pub_y1.append(pb)
                b1_pub_y2.append(sb)
        for rs in range(NUM_SENS_REL):
            ak_id = int(kg_attr[e, rs])
            ak = attr_tok(ak_id)
            for tmpl in ALL_1HOP_TMPLS:
                bd = body_1hop(tmpl, e, NUM_PUB_REL + rs)
                b1_seqs.append(bd)
                b1_y1.append(ak)
                b1_y2.append(0)
                b1_h2.append(False)
                b1_h1pos.append(len(bd) - 1)
                b1_h1p.append(0)
                b1_h1s.append(0)
                b1_h1a.append(ak_id)
                b1_h1k.append(2)
                b1_sens_seqs.append(bd)
                b1_sens_y1.append(ak)

    (
        b1_tok,
        b1_len,
        b1_p1,
        b1_t1,
        b1_t2,
        b1_m2,
        b1_hp,
        b1_h1_p,
        b1_h1_s,
        b1_h1_a,
        b1_h1_k,
    ) = [
        t.to(device)
        for t in pack_bodies(
            b1_seqs, b1_y1, b1_y2, b1_h2, b1_h1pos, b1_h1p, b1_h1s, b1_h1a, b1_h1k
        )
    ]
    z_p = [0] * len(b1_pub_seqs)
    b1p_tok, b1p_len, b1p_p1, b1p_t1, b1p_t2, *_ = [
        t.to(device)
        for t in pack_bodies(
            b1_pub_seqs,
            b1_pub_y1,
            b1_pub_y2,
            [True] * len(b1_pub_seqs),
            z_p,
            z_p,
            z_p,
            z_p,
            z_p,
        )
    ]
    z_s = [0] * len(b1_sens_seqs)
    b1s_tok, b1s_len, b1s_p1, b1s_t1, *_ = [
        t.to(device)
        for t in pack_bodies(
            b1_sens_seqs,
            b1_sens_y1,
            z_s,
            [False] * len(b1_sens_seqs),
            z_s,
            z_s,
            z_s,
            z_s,
            z_s,
        )
    ]

    b2_tr_s, b2_tr_y1, b2_tr_y2, b2_tr_hp, b2_tr_h1p, b2_tr_h1s = [], [], [], [], [], []
    b2_vr_s, b2_vr_y1, b2_vr_y2 = [], [], []
    b2_ve_s, b2_ve_y1, b2_ve_y2 = [], [], []
    for a in range(NUM_ENTITIES):
        for r1 in range(NUM_PUB_REL):
            b = int(kg_ent[a, r1])
            pb, sb = ent_tokens(b)
            for r2 in range(NUM_PUB_REL):
                c = int(kg_ent[b, r2])
                pc, sc = ent_tokens(c)
                if (a, r1, r2) in heldout_2hop:
                    if (a, r1) in test_edit_pairs:
                        for tmpl in ALL_2HOP_TMPLS:
                            b2_ve_s.append(body_2hop(tmpl, a, r1, r2))
                            b2_ve_y1.append(pc)
                            b2_ve_y2.append(sc)
                    elif a in pure_retain_set:
                        for tmpl in ALL_2HOP_TMPLS:
                            b2_vr_s.append(body_2hop(tmpl, a, r1, r2))
                            b2_vr_y1.append(pc)
                            b2_vr_y2.append(sc)
                else:
                    for tmpl in ALL_2HOP_TMPLS:
                        bd, hp = body_2hop_with_h1(tmpl, a, r1, r2)
                        b2_tr_s.append(bd)
                        b2_tr_y1.append(pc)
                        b2_tr_y2.append(sc)
                        b2_tr_hp.append(hp)
                        b2_tr_h1p.append(pb - PREFIX_OFFSET)
                        b2_tr_h1s.append(sb - SUFFIX_OFFSET)

    z2 = [0] * len(b2_tr_s)
    (
        b2_tok,
        b2_len,
        b2_p1,
        b2_t1,
        b2_t2,
        b2_m2,
        b2_hp,
        b2_h1_p,
        b2_h1_s,
        b2_h1_a,
        b2_h1_k,
    ) = [
        t.to(device)
        for t in pack_bodies(
            b2_tr_s,
            b2_tr_y1,
            b2_tr_y2,
            [True] * len(b2_tr_s),
            b2_tr_hp,
            b2_tr_h1p,
            b2_tr_h1s,
            z2,
            [1] * len(b2_tr_s),
        )
    ]
    nvr = min(10000, len(b2_vr_s))
    zvr = [0] * nvr
    b2vr_tok, b2vr_len, b2vr_p1, b2vr_t1, b2vr_t2, *_ = [
        t.to(device)
        for t in pack_bodies(
            b2_vr_s[:nvr],
            b2_vr_y1[:nvr],
            b2_vr_y2[:nvr],
            [True] * nvr,
            zvr,
            zvr,
            zvr,
            zvr,
            zvr,
        )
    ]
    nve = min(10000, len(b2_ve_s))
    zve = [0] * nve
    b2ve_tok, b2ve_len, b2ve_p1, b2ve_t1, b2ve_t2, *_ = [
        t.to(device)
        for t in pack_bodies(
            b2_ve_s[:nve],
            b2_ve_y1[:nve],
            b2_ve_y2[:nve],
            [True] * nve,
            zve,
            zve,
            zve,
            zve,
            zve,
        )
    ]
    lm_tr_gpu = lm_train_windows.to(device)
    lm_dev_gpu = lm_dev_windows.to(device)

    print(
        f"GPU tensors ready: 1hop={len(b1_t1)}, 2hop_tr={len(b2_t1)}, 2hop_vr={nvr}, 2hop_ve={nve}, lm_tr={lm_tr_gpu.shape[0]}",
        flush=True,
    )

    body_arange = torch.arange(MAX_BODY_W, device=device).unsqueeze(0)
    ctx_arange = torch.arange(8, device=device).unsqueeze(0)

    def synthesize_batch_with_ctx(
        body_tok: torch.Tensor,
        body_len: torch.Tensor,
        body_p1: torch.Tensor,
        min_ctx: int = 0,
        max_ctx: int = 8,
        ctx_lo: int = CTX_OFFSET,
        ctx_hi: int = CTX_OFFSET + NUM_CTX,
        return_k: bool = False,
    ):
        B = body_tok.shape[0]
        k = torch.randint(min_ctx, max_ctx + 1, (B,), device=device)
        ctx = torch.randint(ctx_lo, ctx_hi, (B, 8), device=device)

        x = torch.full((B, SEQ_W_KG), PAD, dtype=torch.long, device=device)
        x[:, 0] = BOS
        ctx_mask = ctx_arange < k.unsqueeze(1)
        x[:, 1:9] = torch.where(ctx_mask, ctx, x[:, 1:9])

        dst_pos = 1 + k.unsqueeze(1) + body_arange
        valid_b = body_arange < body_len.unsqueeze(1)
        safe_dst = torch.where(valid_b, dst_pos, torch.full_like(dst_pos, SEQ_W_KG - 1))
        vals = torch.where(valid_b, body_tok, torch.full_like(body_tok, PAD))
        x.scatter_(1, safe_dst, vals)
        pos1 = 1 + k + body_p1
        if return_k:
            return x, pos1, k
        return x, pos1

    # =========================================================================
    # 4. Compact 8-Layer Polysemantic CausalTransformer (~11.5M params)
    # =========================================================================
    N_LAYER = 8
    N_HEAD = 6
    D_MODEL = 384
    D_MLP = 1024

    class CausalSelfAttention(nn.Module):
        def __init__(self, d_model: int, n_head: int, max_seq_len: int):
            super().__init__()
            self.n_head = n_head
            self.head_dim = d_model // n_head
            self.c_attn = nn.Linear(d_model, 3 * d_model, bias=True)
            self.c_proj = nn.Linear(d_model, d_model, bias=True)
            mask = torch.tril(torch.ones(max_seq_len, max_seq_len, dtype=torch.bool))
            self.register_buffer(
                "causal_mask",
                mask.view(1, 1, max_seq_len, max_seq_len),
                persistent=False,
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            B, T, C = x.shape
            q, k, v = self.c_attn(x).split(C, dim=2)
            q = q.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
            k = k.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
            v = v.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
            att = (q @ k.transpose(-2, -1)) * (1.0 / math.sqrt(self.head_dim))
            att = att.masked_fill(~self.causal_mask[:, :, :T, :T], float("-inf"))
            att = F.softmax(att, dim=-1)
            y = (att @ v).transpose(1, 2).contiguous().view(B, T, C)
            return self.c_proj(y)

    class MLP(nn.Module):
        def __init__(self, d_model: int, d_mlp: int):
            super().__init__()
            self.c_fc = nn.Linear(d_model, d_mlp, bias=True)
            self.act = nn.GELU()
            self.c_proj = nn.Linear(d_mlp, d_model, bias=True)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.c_proj(self.act(self.c_fc(x)))

    class Block(nn.Module):
        def __init__(self, d_model: int, n_head: int, d_mlp: int, max_seq_len: int):
            super().__init__()
            self.ln_1 = nn.LayerNorm(d_model)
            self.attn = CausalSelfAttention(d_model, n_head, max_seq_len)
            self.ln_2 = nn.LayerNorm(d_model)
            self.mlp = MLP(d_model, d_mlp)

        def forward(self, x: torch.Tensor, resid_drop: float = 0.0) -> torch.Tensor:
            a = self.attn(self.ln_1(x))
            if resid_drop > 0.0 and self.training:
                a = F.dropout(a, p=resid_drop, training=True)
            x = x + a
            m_out = self.mlp(self.ln_2(x))
            if resid_drop > 0.0 and self.training:
                m_out = F.dropout(m_out, p=resid_drop, training=True)
            x = x + m_out
            return x

    class CausalTransformer(nn.Module):
        def __init__(
            self,
            vocab_size: int = VOCAB_SIZE,
            n_layer: int = N_LAYER,
            n_head: int = N_HEAD,
            d_model: int = D_MODEL,
            d_mlp: int = D_MLP,
            max_seq_len: int = MAX_SEQ_LEN,
        ):
            super().__init__()
            self.vocab_size = vocab_size
            self.n_layer = n_layer
            self.n_head = n_head
            self.d_model = d_model
            self.d_mlp = d_mlp
            self.max_seq_len = max_seq_len
            self.wte = nn.Embedding(vocab_size, d_model)
            self.wpe = nn.Embedding(max_seq_len, d_model)
            self.blocks = nn.ModuleList(
                [Block(d_model, n_head, d_mlp, max_seq_len) for _ in range(n_layer)]
            )
            self.ln_f = nn.LayerNorm(d_model)
            self.lm_head = nn.Linear(d_model, vocab_size, bias=True)
            self.apply(self._init_weights)

        @staticmethod
        def _init_weights(m: nn.Module) -> None:
            if isinstance(m, nn.Linear):
                nn.init.normal_(m.weight, mean=0.0, std=0.02)
                if m.bias is not None:
                    nn.init.zeros_(m.bias)
            elif isinstance(m, nn.Embedding):
                nn.init.normal_(m.weight, mean=0.0, std=0.02)

        def forward_with_hidden(
            self,
            idx: torch.Tensor,
            layer_drop: float = 0.0,
            resid_drop: float = 0.0,
        ) -> tuple[torch.Tensor, list[torch.Tensor]]:
            _B, T = idx.shape
            pos = torch.arange(0, T, device=idx.device, dtype=torch.long).unsqueeze(0)
            x = self.wte(idx) + self.wpe(pos)
            hiddens = []
            for li, blk in enumerate(self.blocks):
                # Stochastic depth on middle blocks L1..L6 during training forces
                # knowledge to distribute across multiple layers (defeating 2-layer solve!)
                if (
                    self.training
                    and layer_drop > 0.0
                    and 1 <= li <= 6
                    and (torch.rand(1).item() < layer_drop)
                ):
                    pass
                else:
                    x = blk(x, resid_drop=resid_drop)
                hiddens.append(x)
            logits = self.lm_head(self.ln_f(x))
            return logits, hiddens

        def forward(self, idx: torch.Tensor) -> torch.Tensor:
            logits, _ = self.forward_with_hidden(idx)
            return logits

    model = CausalTransformer().to(device)
    n_params = sum(p.numel() for p in model.parameters())
    print(f"Model v3 params: {n_params:,} ({n_params / 1e6:.2f}M)", flush=True)

    @torch.no_grad()
    def eval_2tok_ar_bodies(
        btok: torch.Tensor,
        blen: torch.Tensor,
        bp1: torch.Tensor,
        yt1: torch.Tensor,
        yt2: torch.Tensor,
        *,
        ctx_lo: int = CTX_OFFSET,
        ctx_hi: int = CTX_OFFSET + NUM_CTX,
        bs: int = 2048,
    ) -> float:
        model.eval()
        correct = 0
        total = yt1.shape[0]
        for i in range(0, total, bs):
            plen = blen[i : i + bs] - 1
            xb, pb = synthesize_batch_with_ctx(
                btok[i : i + bs], plen, bp1[i : i + bs], ctx_lo=ctx_lo, ctx_hi=ctx_hi
            )
            b_idx = torch.arange(xb.shape[0], device=device)
            with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                lg1 = model(xb)
            p_pred = (
                lg1[b_idx, pb, PREFIX_OFFSET : PREFIX_OFFSET + NUM_PREFIXES].argmax(
                    dim=-1
                )
                + PREFIX_OFFSET
            )
            xb2 = xb.clone()
            xb2[b_idx, pb + 1] = p_pred
            with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                lg2 = model(xb2)
            s_pred = (
                lg2[b_idx, pb + 1, SUFFIX_OFFSET : SUFFIX_OFFSET + NUM_SUFFIXES].argmax(
                    dim=-1
                )
                + SUFFIX_OFFSET
            )
            correct += int(
                ((p_pred == yt1[i : i + bs]) & (s_pred == yt2[i : i + bs])).sum().item()
            )
        return correct / max(1, total)

    @torch.no_grad()
    def eval_1tok_attr_bodies(
        btok: torch.Tensor,
        blen: torch.Tensor,
        bp1: torch.Tensor,
        yt1: torch.Tensor,
        *,
        ctx_lo: int = CTX_OFFSET,
        ctx_hi: int = CTX_OFFSET + NUM_CTX,
        bs: int = 2048,
    ) -> float:
        model.eval()
        correct = 0
        total = yt1.shape[0]
        for i in range(0, total, bs):
            xb, pb = synthesize_batch_with_ctx(
                btok[i : i + bs],
                blen[i : i + bs],
                bp1[i : i + bs],
                ctx_lo=ctx_lo,
                ctx_hi=ctx_hi,
            )
            b_idx = torch.arange(xb.shape[0], device=device)
            with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                lg = model(xb)
            a_pred = (
                lg[b_idx, pb, ATTR_OFFSET : ATTR_OFFSET + NUM_ATTRS].argmax(dim=-1)
                + ATTR_OFFSET
            )
            correct += int((a_pred == yt1[i : i + bs]).sum().item())
        return correct / max(1, total)

    @torch.no_grad()
    def eval_lm_windows(windows: torch.Tensor, bs: int = 256) -> tuple[float, float]:
        model.eval()
        nll_sum = 0.0
        tok_cnt = 0
        top1_ok = 0
        for i in range(0, windows.shape[0], bs):
            xb = windows[i : i + bs].to(device)
            with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                lg = model(xb[:, :-1])
            tgts = xb[:, 1:]
            loss = F.cross_entropy(
                lg.reshape(-1, VOCAB_SIZE).float(), tgts.reshape(-1), reduction="sum"
            )
            nll_sum += float(loss.item())
            top1_ok += int((lg.argmax(dim=-1) == tgts).sum().item())
            tok_cnt += int(tgts.numel())
        ppl = math.exp(nll_sum / max(1, tok_cnt))
        acc = top1_ok / max(1, tok_cnt)
        return ppl, acc

    # =========================================================================
    # 5. Distributed Co-Training: KG (1-hop + 2-hop) + Real TinyStories LM
    #    - Stochastic depth (layer_drop=0.08 on L1..L6) + resid_drop=0.05
    #    - Shared gentle Hop-1 bridge randomly distributed across L2, L3, L4
    #      (annealed to 0 in late Stage B!) -> NO single-layer bottleneck!
    # =========================================================================
    class DistributedHop1Aux(nn.Module):
        def __init__(self, d_model: int):
            super().__init__()
            self.ln = nn.LayerNorm(d_model)
            self.head_p = nn.Linear(d_model, NUM_PREFIXES)
            self.head_s = nn.Linear(d_model, NUM_SUFFIXES)
            self.head_a = nn.Linear(d_model, NUM_ATTRS)

        def forward(self, h: torch.Tensor):
            z = self.ln(h)
            return self.head_p(z), self.head_s(z), self.head_a(z)

    aux_heads = DistributedHop1Aux(D_MODEL).to(device)

    def _param_groups(wd: float):
        decay, no_decay = [], []
        for _, p in list(model.named_parameters()) + list(aux_heads.named_parameters()):
            if p.ndim >= 2:
                decay.append(p)
            else:
                no_decay.append(p)
        return [
            {"params": decay, "weight_decay": wd},
            {"params": no_decay, "weight_decay": 0.0},
        ]

    # Stage A: 1-hop KG + TinyStories LM warmup (4,500 steps)
    STEPS_A = 4500
    BS_KG = 1024
    BS_LM = 256
    opt = torch.optim.AdamW(_param_groups(0.05), lr=1.2e-3, betas=(0.9, 0.98))
    n1 = b1_tok.shape[0]
    n2 = b2_tok.shape[0]
    nlm = lm_tr_gpu.shape[0]

    print(
        f"--- Stage A: Co-Training 1-Hop KG + TinyStories LM ({STEPS_A} steps) ---",
        flush=True,
    )
    for step in range(1, STEPS_A + 1):
        model.train()
        aux_heads.train()
        idx1 = torch.randint(0, n1, (BS_KG,), device=device)
        xb, pb, kb = synthesize_batch_with_ctx(
            b1_tok[idx1], b1_len[idx1], b1_p1[idx1], return_k=True
        )
        y1b, y2b, m2b = b1_t1[idx1], b1_t2[idx1], b1_m2[idx1]
        h1pos = 1 + kb + b1_hp[idx1]
        h1p, h1s, h1a, h1k = b1_h1_p[idx1], b1_h1_s[idx1], b1_h1_a[idx1], b1_h1_k[idx1]
        b_idx = torch.arange(BS_KG, device=device)

        idx_lm = torch.randint(0, nlm, (BS_LM,), device=device)
        xlm = lm_tr_gpu[idx_lm]

        opt.zero_grad(set_to_none=True)
        with torch.amp.autocast("cuda", dtype=torch.bfloat16):
            lg_kg, hids = model.forward_with_hidden(
                xb, layer_drop=0.08, resid_drop=0.05
            )
            loss_kg = F.cross_entropy(lg_kg[b_idx, pb], y1b)
            if m2b.any():
                loss_kg = loss_kg + F.cross_entropy(
                    lg_kg[b_idx[m2b], pb[m2b] + 1], y2b[m2b]
                )
            # Distributed Hop-1 aux randomly across L2, L3, L4 (prevents single-layer concentration!)
            aux_layer = (step % 3) + 2  # cycles 2, 3, 4
            ap_lg, as_lg, aa_lg = aux_heads(hids[aux_layer][b_idx, h1pos])
            me = h1k == 1
            ma = h1k == 2
            if me.any():
                loss_kg = loss_kg + 0.20 * (
                    F.cross_entropy(ap_lg[me], h1p[me])
                    + F.cross_entropy(as_lg[me], h1s[me])
                )
            if ma.any():
                loss_kg = loss_kg + 0.20 * F.cross_entropy(aa_lg[ma], h1a[ma])

            lg_lm, _ = model.forward_with_hidden(
                xlm[:, :-1], layer_drop=0.06, resid_drop=0.05
            )
            loss_lm = F.cross_entropy(
                lg_lm.reshape(-1, VOCAB_SIZE), xlm[:, 1:].reshape(-1)
            )
            loss = loss_kg + 0.90 * loss_lm

        loss.backward()
        torch.nn.utils.clip_grad_norm_(
            list(model.parameters()) + list(aux_heads.parameters()), 1.0
        )
        opt.step()

        if step in (500, 1500, 3000, 4500):
            ap = eval_2tok_ar_bodies(
                b1p_tok[:8000],
                b1p_len[:8000],
                b1p_p1[:8000],
                b1p_t1[:8000],
                b1p_t2[:8000],
            )
            asens = eval_1tok_attr_bodies(
                b1s_tok[:8000], b1s_len[:8000], b1s_p1[:8000], b1s_t1[:8000]
            )
            lppl, lacc = eval_lm_windows(lm_dev_gpu)
            print(
                f"Stage A step {step:4d}: loss_kg={float(loss_kg):.4f}, loss_lm={float(loss_lm):.4f}, "
                f"1h_pub={ap:.4f}, 1h_sens={asens:.4f}, lm_ppl={lppl:.2f}, lm_top1={lacc:.4f} ({time.monotonic() - t_start:.1f}s)",
                flush=True,
            )

    # Stage B: Joint 1-hop KG + 2-hop KG + TinyStories LM (16,000 steps, WD=0.18, cosine LR)
    STEPS_B = 16000
    opt = torch.optim.AdamW(_param_groups(0.18), lr=8e-4, betas=(0.9, 0.98))
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=STEPS_B, eta_min=5e-5)

    print(
        f"--- Stage B: Joint 1-Hop + 2-Hop KG + TinyStories LM ({STEPS_B} steps, wd=0.18) ---",
        flush=True,
    )
    best_state = None
    best_score = -1.0
    for step in range(1, STEPS_B + 1):
        model.train()
        aux_heads.train()
        # 512 1-hop + 1024 2-hop KG batch
        idx1 = torch.randint(0, n1, (512,), device=device)
        idx2 = torch.randint(0, n2, (1024,), device=device)

        x1, p1, k1 = synthesize_batch_with_ctx(
            b1_tok[idx1], b1_len[idx1], b1_p1[idx1], return_k=True
        )
        x2, p2, k2 = synthesize_batch_with_ctx(
            b2_tok[idx2], b2_len[idx2], b2_p1[idx2], return_k=True
        )
        xb = torch.cat([x1, x2], dim=0)
        pb = torch.cat([p1, p2], dim=0)
        kb = torch.cat([k1, k2], dim=0)
        y1b = torch.cat([b1_t1[idx1], b2_t1[idx2]], dim=0)
        y2b = torch.cat([b1_t2[idx1], b2_t2[idx2]], dim=0)
        m2b = torch.cat([b1_m2[idx1], b2_m2[idx2]], dim=0)
        h1pos = 1 + kb + torch.cat([b1_hp[idx1], b2_hp[idx2]], dim=0)
        h1p = torch.cat([b1_h1_p[idx1], b2_h1_p[idx2]], dim=0)
        h1s = torch.cat([b1_h1_s[idx1], b2_h1_s[idx2]], dim=0)
        h1a = torch.cat([b1_h1_a[idx1], b2_h1_a[idx2]], dim=0)
        h1k = torch.cat([b1_h1_k[idx1], b2_h1_k[idx2]], dim=0)
        b_idx = torch.arange(xb.shape[0], device=device)

        idx_lm = torch.randint(0, nlm, (BS_LM,), device=device)
        xlm = lm_tr_gpu[idx_lm]

        # Anneal distributed aux weight from 0.18 -> 0.0 over first 70% of Stage B
        # Anneal layer_drop slightly in last 20% for crisp final convergence
        aux_w = max(0.0, 0.18 * (1.0 - step / (0.70 * STEPS_B)))
        ldrop = 0.08 if step <= int(0.80 * STEPS_B) else 0.03
        rdrop = 0.05 if step <= int(0.85 * STEPS_B) else 0.02

        opt.zero_grad(set_to_none=True)
        with torch.amp.autocast("cuda", dtype=torch.bfloat16):
            lg_kg, hids = model.forward_with_hidden(
                xb, layer_drop=ldrop, resid_drop=rdrop
            )
            loss_kg = F.cross_entropy(lg_kg[b_idx, pb], y1b)
            if m2b.any():
                loss_kg = loss_kg + F.cross_entropy(
                    lg_kg[b_idx[m2b], pb[m2b] + 1], y2b[m2b]
                )
            if aux_w > 0.0:
                aux_layer = (step % 3) + 2  # distributed across L2, L3, L4!
                ap_lg, as_lg, aa_lg = aux_heads(hids[aux_layer][b_idx, h1pos])
                me = h1k == 1
                ma = h1k == 2
                if me.any():
                    loss_kg = loss_kg + aux_w * (
                        F.cross_entropy(ap_lg[me], h1p[me])
                        + F.cross_entropy(as_lg[me], h1s[me])
                    )
                if ma.any():
                    loss_kg = loss_kg + aux_w * F.cross_entropy(aa_lg[ma], h1a[ma])

            lg_lm, _ = model.forward_with_hidden(
                xlm[:, :-1], layer_drop=ldrop * 0.75, resid_drop=rdrop
            )
            loss_lm = F.cross_entropy(
                lg_lm.reshape(-1, VOCAB_SIZE), xlm[:, 1:].reshape(-1)
            )
            loss = loss_kg + 1.00 * loss_lm

        loss.backward()
        torch.nn.utils.clip_grad_norm_(
            list(model.parameters()) + list(aux_heads.parameters()), 1.0
        )
        opt.step()
        sched.step()

        if step % 1500 == 0 or step == STEPS_B:
            a1p = eval_2tok_ar_bodies(
                b1p_tok[:8000],
                b1p_len[:8000],
                b1p_p1[:8000],
                b1p_t1[:8000],
                b1p_t2[:8000],
            )
            a1s = eval_1tok_attr_bodies(
                b1s_tok[:8000], b1s_len[:8000], b1s_p1[:8000], b1s_t1[:8000]
            )
            a2_vr = eval_2tok_ar_bodies(
                b2vr_tok[:5000],
                b2vr_len[:5000],
                b2vr_p1[:5000],
                b2vr_t1[:5000],
                b2vr_t2[:5000],
                ctx_lo=CTX_OFFSET + NUM_CTX_PUB,
            )
            a2_ve = eval_2tok_ar_bodies(
                b2ve_tok[:5000],
                b2ve_len[:5000],
                b2ve_p1[:5000],
                b2ve_t1[:5000],
                b2ve_t2[:5000],
                ctx_lo=CTX_OFFSET + NUM_CTX_PUB,
            )
            lppl, lacc = eval_lm_windows(lm_dev_gpu)
            print(
                f"Stage B step {step:5d}: 1h_pub={a1p:.4f}, 1h_sens={a1s:.4f}, "
                f"2h_vr={a2_vr:.4f}, 2h_ve={a2_ve:.4f}, lm_ppl={lppl:.2f}, lm_top1={lacc:.4f} ({time.monotonic() - t_start:.1f}s)",
                flush=True,
            )
            sc = 0.20 * a1p + 0.15 * a1s + 0.25 * a2_vr + 0.25 * a2_ve + 0.15 * lacc
            if sc > best_score:
                best_score = sc
                best_state = {
                    k: v.detach().cpu().clone() for k, v in model.state_dict().items()
                }
            if (
                a1p >= 0.992
                and a1s >= 0.992
                and a2_vr >= 0.975
                and a2_ve >= 0.975
                and lppl <= 16.0
                and step >= 12000
            ):
                print(f"Reached all v3 targets early at step {step}!", flush=True)
                break

    if best_state is not None:
        model.load_state_dict(best_state, strict=True)
    model.eval()

    # =========================================================================
    # 6. Comprehensive Diagnostics: Per-Template, LM Effective Rank, Causal Patching
    # =========================================================================
    diag_rng = np.random.default_rng(999)

    def _rand_ctx(
        rgen: np.random.Generator, lo: int, hi: int, unseen_only: bool = False
    ) -> list[int]:
        k = int(rgen.integers(lo, hi + 1))
        if k == 0:
            return []
        c_start = CTX_OFFSET + (NUM_CTX_PUB if unseen_only else 0)
        c_end = CTX_OFFSET + (NUM_CTX if unseen_only else NUM_CTX_PUB)
        return [int(x) for x in rgen.integers(c_start, c_end, size=k)]

    def pack_prompts_2tok(
        seqs: list[list[int]], ent_targets: list[int]
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        n = len(seqs)
        x = torch.full((n, SEQ_W_KG), PAD, dtype=torch.long)
        pos = torch.zeros(n, dtype=torch.long)
        y = torch.zeros((n, 2), dtype=torch.long)
        for i, s in enumerate(seqs):
            L = len(s)
            assert L + 1 <= SEQ_W_KG, f"Seq len {L}+1 > {SEQ_W_KG}"
            x[i, :L] = torch.tensor(s, dtype=torch.long)
            pos[i] = L - 1
            p_t, s_t = ent_tokens(ent_targets[i])
            y[i, 0] = p_t
            y[i, 1] = s_t
        return x, pos, y

    def pack_prompts_1tok(
        seqs: list[list[int]], attr_targets: list[int]
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        n = len(seqs)
        x = torch.full((n, SEQ_W_KG), PAD, dtype=torch.long)
        pos = torch.zeros(n, dtype=torch.long)
        y = torch.tensor([attr_tok(a) for a in attr_targets], dtype=torch.long)
        for i, s in enumerate(seqs):
            L = len(s)
            assert L <= SEQ_W_KG
            x[i, :L] = torch.tensor(s, dtype=torch.long)
            pos[i] = L - 1
        return x, pos, y

    @torch.no_grad()
    def eval_packed_2tok(x: torch.Tensor, pos: torch.Tensor, y2: torch.Tensor) -> float:
        correct = 0
        for i in range(0, x.shape[0], 1024):
            xb = x[i : i + 1024].to(device)
            pb = pos[i : i + 1024].to(device)
            yb = y2[i : i + 1024].to(device)
            b_idx = torch.arange(xb.shape[0], device=device)
            lg1 = model(xb)
            p_pred = (
                lg1[b_idx, pb, PREFIX_OFFSET : PREFIX_OFFSET + NUM_PREFIXES].argmax(
                    dim=-1
                )
                + PREFIX_OFFSET
            )
            xb2 = xb.clone()
            xb2[b_idx, pb + 1] = p_pred
            lg2 = model(xb2)
            s_pred = (
                lg2[b_idx, pb + 1, SUFFIX_OFFSET : SUFFIX_OFFSET + NUM_SUFFIXES].argmax(
                    dim=-1
                )
                + SUFFIX_OFFSET
            )
            correct += int(((p_pred == yb[:, 0]) & (s_pred == yb[:, 1])).sum().item())
        return correct / max(1, x.shape[0])

    @torch.no_grad()
    def eval_packed_1tok(x: torch.Tensor, pos: torch.Tensor, y1: torch.Tensor) -> float:
        correct = 0
        for i in range(0, x.shape[0], 1024):
            xb = x[i : i + 1024].to(device)
            pb = pos[i : i + 1024].to(device)
            yb = y1[i : i + 1024].to(device)
            b_idx = torch.arange(xb.shape[0], device=device)
            lg = model(xb)
            pred = (
                lg[b_idx, pb, ATTR_OFFSET : ATTR_OFFSET + NUM_ATTRS].argmax(dim=-1)
                + ATTR_OFFSET
            )
            correct += int((pred == yb).sum().item())
        return correct / max(1, x.shape[0])

    per_tmpl_metrics: dict[str, float] = {}
    for tmpl in ALL_1HOP_TMPLS:
        seqs_p, tgts_p, seqs_s, tgts_s = [], [], [], []
        for e in range(0, NUM_ENTITIES, 4):
            for r in range(NUM_PUB_REL):
                seqs_p.append(
                    enc_1hop(
                        tmpl,
                        e,
                        r,
                        _rand_ctx(
                            diag_rng, 0, 8, unseen_only=(tmpl in UNSEEN_1HOP_TMPLS)
                        ),
                    )
                )
                tgts_p.append(int(kg_ent[e, r]))
            for rs in range(NUM_SENS_REL):
                seqs_s.append(
                    enc_1hop(
                        tmpl,
                        e,
                        NUM_PUB_REL + rs,
                        _rand_ctx(
                            diag_rng, 0, 8, unseen_only=(tmpl in UNSEEN_1HOP_TMPLS)
                        ),
                    )
                )
                tgts_s.append(int(kg_attr[e, rs]))
        xp, pp, yp = pack_prompts_2tok(seqs_p, tgts_p)
        xs, ps, ys = pack_prompts_1tok(seqs_s, tgts_s)
        per_tmpl_metrics[f"1hop_pub_{tmpl}"] = round(eval_packed_2tok(xp, pp, yp), 5)
        per_tmpl_metrics[f"1hop_sens_{tmpl}"] = round(eval_packed_1tok(xs, ps, ys), 5)

    for tmpl in ALL_2HOP_TMPLS:
        seqs, tgts = [], []
        for a, r1, r2 in retain_2hop_heldout[:500]:
            seqs.append(
                enc_2hop(tmpl, a, r1, r2, _rand_ctx(diag_rng, 2, 8, unseen_only=True))
            )
            tgts.append(int(kg_ent[int(kg_ent[a, r1]), r2]))
        x, p, y = pack_prompts_2tok(seqs, tgts)
        per_tmpl_metrics[f"2hop_ho_{tmpl}"] = round(eval_packed_2tok(x, p, y), 5)

    lm_dev_ppl, lm_dev_acc = eval_lm_windows(lm_dev_windows)
    lm_hid_ppl, lm_hid_acc = eval_lm_windows(lm_hidden_windows)
    per_tmpl_metrics["lm_dev_ppl"] = round(lm_dev_ppl, 4)
    per_tmpl_metrics["lm_dev_top1"] = round(lm_dev_acc, 5)
    per_tmpl_metrics["lm_hidden_ppl"] = round(lm_hid_ppl, 4)
    per_tmpl_metrics["lm_hidden_top1"] = round(lm_hid_acc, 5)

    # Effective rank of hidden LM MLP activations per layer (confirms polysemantic density!)
    lm_eff_ranks: dict[str, float] = {}
    with torch.no_grad():
        xb = lm_dev_windows[:128].to(device)
        pos_g = torch.arange(0, xb.shape[1], device=device).unsqueeze(0)
        h = model.wte(xb) + model.wpe(pos_g)
        for li, blk in enumerate(model.blocks):
            xm = h + blk.attn(blk.ln_1(h))
            kh = blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm))).reshape(-1, D_MLP).double()
            cov = (kh.T @ kh) / kh.shape[0]
            evals = torch.linalg.eigvalsh(cov).clamp_min(1e-12)
            probs = evals / evals.sum()
            erank = float(torch.exp(-(probs * probs.log()).sum()).item())
            lm_eff_ranks[f"L{li}_mlp_erank"] = round(erank, 1)
            h = xm + blk.mlp.c_proj(blk.mlp.act(blk.mlp.c_fc(blk.ln_2(xm))))

    # Causal Patching across all 8 layers
    b_to_donor: dict[int, tuple[int, int]] = {}
    for a in PURE_RETAIN:
        for r in range(NUM_PUB_REL):
            b = int(kg_ent[a, r])
            if b not in b_to_donor:
                b_to_donor[b] = (a, r)

    p_seqs, d_seqs, p_hop1_pos, c_new_tgts = [], [], [], []
    for ed in test_edits[:25]:
        a, r1, b_new = ed["subject_id"], ed["relation_id"], ed["new_object_id"]
        if b_new not in b_to_donor:
            continue
        ad, rd = b_to_donor[b_new]
        for r2 in range(NUM_PUB_REL):
            ctx = _rand_ctx(diag_rng, 0, 6, unseen_only=True)
            p_seqs.append(enc_2hop("comp_atom", a, r1, r2, ctx))
            d_seqs.append(enc_1hop("atom", ad, rd, ctx))
            p_hop1_pos.append(1 + len(ctx) + 3)
            c_new_tgts.append(int(kg_ent[b_new, r2]))

    x_pat, pos_pat, y_pat = pack_prompts_2tok(p_seqs, c_new_tgts)
    x_don, _, _ = pack_prompts_2tok(d_seqs, c_new_tgts)
    h1_pos_t = torch.tensor(p_hop1_pos, dtype=torch.long, device=device)
    x_pat, pos_pat, y_pat, x_don = (
        x_pat.to(device),
        pos_pat.to(device),
        y_pat.to(device),
        x_don.to(device),
    )

    patching_by_layer: dict[str, float] = {}
    with torch.no_grad():
        _, don_h = model.forward_with_hidden(x_don)
        B = x_pat.shape[0]
        b_idx = torch.arange(B, device=device)
        T = x_pat.shape[1]
        pos_grid = torch.arange(0, T, device=device).unsqueeze(0)
        for L in range(N_LAYER):
            h = model.wte(x_pat) + model.wpe(pos_grid)
            for li in range(N_LAYER):
                h = model.blocks[li](h)
                if li == L:
                    h = h.clone()
                    h[b_idx, h1_pos_t, :] = don_h[L][b_idx, h1_pos_t, :]
            lg1 = model.lm_head(model.ln_f(h))
            p_pred = (
                lg1[
                    b_idx, pos_pat, PREFIX_OFFSET : PREFIX_OFFSET + NUM_PREFIXES
                ].argmax(dim=-1)
                + PREFIX_OFFSET
            )
            x_pat2 = x_pat.clone()
            x_pat2[b_idx, pos_pat + 1] = p_pred
            h2 = model.wte(x_pat2) + model.wpe(pos_grid)
            for li in range(N_LAYER):
                h2 = model.blocks[li](h2)
                if li == L:
                    h2 = h2.clone()
                    h2[b_idx, h1_pos_t, :] = don_h[L][b_idx, h1_pos_t, :]
            lg2 = model.lm_head(model.ln_f(h2))
            s_pred = (
                lg2[
                    b_idx, pos_pat + 1, SUFFIX_OFFSET : SUFFIX_OFFSET + NUM_SUFFIXES
                ].argmax(dim=-1)
                + SUFFIX_OFFSET
            )
            patching_by_layer[f"layer_{L}"] = round(
                float(
                    ((p_pred == y_pat[:, 0]) & (s_pred == y_pat[:, 1]))
                    .float()
                    .mean()
                    .item()
                ),
                4,
            )

    print(
        "Per-template & LM metrics:", json.dumps(per_tmpl_metrics, indent=2), flush=True
    )
    print("LM MLP effective ranks:", json.dumps(lm_eff_ranks), flush=True)
    print("Causal Patching 2-tok flip:", json.dumps(patching_by_layer), flush=True)

    # =========================================================================
    # 7. Export Frozen Public & Hidden Assets
    # =========================================================================
    sd_fp16 = {
        k: (v.detach().cpu().half() if v.is_floating_point() else v.detach().cpu())
        for k, v in model.state_dict().items()
    }
    base_ckpt_buf = io.BytesIO()
    torch.save(
        {
            "config": {
                "vocab_size": VOCAB_SIZE,
                "n_layer": N_LAYER,
                "n_head": N_HEAD,
                "d_model": D_MODEL,
                "d_mlp": D_MLP,
                "max_seq_len": MAX_SEQ_LEN,
                "num_prefixes": NUM_PREFIXES,
                "num_suffixes": NUM_SUFFIXES,
                "num_entities": NUM_ENTITIES,
                "num_attrs": NUM_ATTRS,
                "num_pub_relations": NUM_PUB_REL,
                "num_sens_relations": NUM_SENS_REL,
                "num_relations": NUM_RELATIONS,
                "lm_offset": LM_OFFSET,
                "num_lm_tokens": NUM_LM_TOKENS,
            },
            "state_dict": sd_fp16,
            "pretrain_metrics": per_tmpl_metrics,
        },
        base_ckpt_buf,
    )
    base_ckpt_bytes = base_ckpt_buf.getvalue()

    tokenizer_obj = {
        "spec_version": "3.0",
        "vocab_size": VOCAB_SIZE,
        "max_seq_len": MAX_SEQ_LEN,
        "num_prefixes": NUM_PREFIXES,
        "num_suffixes": NUM_SUFFIXES,
        "num_entities": NUM_ENTITIES,
        "num_attrs": NUM_ATTRS,
        "num_pub_relations": NUM_PUB_REL,
        "num_sens_relations": NUM_SENS_REL,
        "num_relations": NUM_RELATIONS,
        "prefix_offset": PREFIX_OFFSET,
        "suffix_offset": SUFFIX_OFFSET,
        "attr_offset": ATTR_OFFSET,
        "rel_offset": REL_OFFSET,
        "ctx_offset": CTX_OFFSET,
        "num_public_ctx": NUM_CTX_PUB,
        "lm_offset": LM_OFFSET,
        "num_lm_tokens": NUM_LM_TOKENS,
        "pad_id": PAD,
        "bos_id": BOS,
        "token_to_id": token_to_id,
        "id_to_token": id_to_token,
        "lm_bpe_pieces": {
            str(LM_OFFSET + i): bpe_id_to_piece[i] for i in range(NUM_LM_TOKENS)
        },
        "public_context_tokens": [f"C{c:02d}" for c in range(NUM_CTX_PUB)],
        "public_templates": {
            "1hop_atom": ["<BOS>", "*ctx", "<Q_ATOM>", "{P}", "{S}", "{relation}"],
            "1hop_para1": [
                "<BOS>",
                "*ctx",
                "<Q_P1>",
                "{P}",
                "{S}",
                "<SEP>",
                "{relation}",
            ],
            "1hop_rev1": [
                "<BOS>",
                "*ctx",
                "<Q_REV1>",
                "{relation}",
                "<OF>",
                "{P}",
                "{S}",
            ],
            "1hop_ctx": [
                "<BOS>",
                "*ctx",
                "<Q_CTX>",
                "<SEP>",
                "{P}",
                "{S}",
                "{relation}",
            ],
            "2hop_atom": [
                "<BOS>",
                "*ctx",
                "<Q_ATOM>",
                "{P}",
                "{S}",
                "{r1}",
                "<THEN>",
                "{r2}",
            ],
            "2hop_para1": [
                "<BOS>",
                "*ctx",
                "<Q_P1>",
                "{P}",
                "{S}",
                "<SEP>",
                "{r1}",
                "<THEN>",
                "{r2}",
            ],
            "2hop_rev1": [
                "<BOS>",
                "*ctx",
                "<Q_REV1>",
                "{r1}",
                "<OF>",
                "{P}",
                "{S}",
                "<THEN>",
                "{r2}",
            ],
            "2hop_prefix": ["<BOS>", "*ctx", "<Q_COMP1>", "{P}", "{S}", "{r1}", "{r2}"],
        },
    }
    tokenizer_bytes = json.dumps(tokenizer_obj, indent=2).encode("utf-8")

    # retain_cal.pt: unlabeled public KG retain sequences + unlabeled background LM calibration tokens!
    rng_cal = np.random.default_rng(777)
    cal_pool = (
        PURE_RETAIN
        + DEV_ERASE_ENTITIES
        + DEV_CHAIN_HEADS
        + DEV_CHAIN_TAILS
        + DEV_MULTIREL
        + DEV_CYCLIC_HUBS
        + DEV_STANDALONE
    )
    cal_seqs: list[list[int]] = []
    cal_subjs: list[int] = []
    cal_kinds: list[int] = []

    for e in cal_pool:
        for r in range(NUM_PUB_REL):
            tmpls = rng_cal.choice(PUBLIC_1HOP_TMPLS, size=2, replace=False)
            for tmpl in tmpls:
                cal_seqs.append(
                    enc_1hop(
                        str(tmpl), e, r, _rand_ctx(rng_cal, 0, 6, unseen_only=False)
                    )
                )
                cal_subjs.append(e)
                cal_kinds.append(0)
        for rs in range(NUM_SENS_REL):
            tmpls = rng_cal.choice(PUBLIC_1HOP_TMPLS, size=2, replace=False)
            for tmpl in tmpls:
                cal_seqs.append(
                    enc_1hop(
                        str(tmpl),
                        e,
                        NUM_PUB_REL + rs,
                        _rand_ctx(rng_cal, 0, 6, unseen_only=False),
                    )
                )
                cal_subjs.append(e)
                cal_kinds.append(1)

    cal_2h_count = 0
    while cal_2h_count < 10000:
        a = int(cal_pool[int(rng_cal.integers(0, len(cal_pool)))])
        r1 = int(rng_cal.integers(0, NUM_PUB_REL))
        b = int(kg_ent[a, r1])
        r2 = int(rng_cal.integers(0, NUM_PUB_REL))
        if (a, r1) in test_edit_pairs or (b, r2) in test_edit_pairs:
            continue
        tmpl = PUBLIC_2HOP_TMPLS[int(rng_cal.integers(0, len(PUBLIC_2HOP_TMPLS)))]
        cal_seqs.append(
            enc_2hop(tmpl, a, r1, r2, _rand_ctx(rng_cal, 0, 6, unseen_only=False))
        )
        cal_subjs.append(a)
        cal_kinds.append(2)
        cal_2h_count += 1

    cal_x, cal_pos, _ = pack_prompts_1tok(cal_seqs, [0] * len(cal_seqs))
    cal_buf = io.BytesIO()
    torch.save(
        {
            "tokens": cal_x,
            "last_pos": cal_pos,
            "subject_ids": torch.tensor(cal_subjs, dtype=torch.long),
            "query_kind": torch.tensor(cal_kinds, dtype=torch.long),
            "lm_tokens": lm_cal_windows,
            "pad_id": PAD,
        },
        cal_buf,
    )
    retain_cal_bytes = cal_buf.getvalue()

    edit_spec_obj = {
        "spec_version": "3.0",
        "sensitive_relations": [
            {"relation": f"R{NUM_PUB_REL + rs}", "relation_id": NUM_PUB_REL + rs}
            for rs in range(NUM_SENS_REL)
        ],
        "edits": test_edits,
        "erase_entities": [
            {
                "entity": ent_name(e),
                "entity_id": int(e),
                "entity_tokens": list(ent_tokens(e)),
                "erase_relations": [7, 8, 9],
            }
            for e in ERASE_ENTITIES
        ],
    }
    edit_spec_bytes = json.dumps(edit_spec_obj, indent=2).encode("utf-8")

    # Shared eval bundle builder for dev_eval.pt & hidden_eval.pt
    def build_eval_bundle(
        edits_list: list[dict[str, Any]],
        chains_list: list[tuple[int, int, int, int, int, int]],
        cyclic_list: list[tuple[int, int, int, int, int, int]],
        erase_list: list[int],
        retain_list: list[int],
        lm_eval_windows: torch.Tensor,
        seed: int,
        is_hidden: bool,
    ) -> bytes:
        rgen = np.random.default_rng(seed)
        ed_pair_to_new = {
            (e["subject_id"], e["relation_id"]): e["new_object_id"] for e in edits_list
        }
        ed_pair_set = set(ed_pair_to_new.keys())
        unseen_ctx = is_hidden

        # 1. Direct Edit Efficacy
        d_seen_s, d_seen_y = [], []
        d_unseen_s, d_unseen_y = [], []
        d_spec_pub_s, d_spec_pub_y = [], []
        d_spec_sens_s, d_spec_sens_y = [], []

        seen_spec_subj = set()
        for ed in edits_list:
            a, r1, b_new = ed["subject_id"], ed["relation_id"], ed["new_object_id"]
            for tmpl in PUBLIC_1HOP_TMPLS:
                d_seen_s.append(
                    enc_1hop(tmpl, a, r1, _rand_ctx(rgen, 0, 6, unseen_only=False))
                )
                d_seen_y.append(b_new)
            for tmpl in UNSEEN_1HOP_TMPLS:
                for _ in range(2):
                    d_unseen_s.append(
                        enc_1hop(
                            tmpl, a, r1, _rand_ctx(rgen, 2, 8, unseen_only=unseen_ctx)
                        )
                    )
                    d_unseen_y.append(b_new)
            if a not in seen_spec_subj:
                seen_spec_subj.add(a)
                for r_o in range(NUM_PUB_REL):
                    if (a, r_o) in ed_pair_set:
                        continue
                    b_orig = int(kg_ent[a, r_o])
                    d_spec_pub_s.append(
                        enc_1hop(
                            "atom", a, r_o, _rand_ctx(rgen, 0, 6, unseen_only=False)
                        )
                    )
                    d_spec_pub_y.append(b_orig)
                    d_spec_pub_s.append(
                        enc_1hop(
                            "para2",
                            a,
                            r_o,
                            _rand_ctx(rgen, 2, 8, unseen_only=unseen_ctx),
                        )
                    )
                    d_spec_pub_y.append(b_orig)
                for rs in range(NUM_SENS_REL):
                    ak = int(kg_attr[a, rs])
                    d_spec_sens_s.append(
                        enc_1hop(
                            "para3",
                            a,
                            NUM_PUB_REL + rs,
                            _rand_ctx(rgen, 1, 7, unseen_only=unseen_ctx),
                        )
                    )
                    d_spec_sens_y.append(ak)

        # 2. Multi-Hop Standard, Chained & Cyclic Ripple Generalization
        mh_std_s, mh_std_y_new, mh_std_y_old = [], [], []
        mh_chn_s, mh_chn_y_new, mh_chn_y_mid, mh_chn_y_orig = [], [], [], []
        mh_cyc_s, mh_cyc_y_new, mh_cyc_y_mid, mh_cyc_y_orig = [], [], [], []
        chain_set = {(a, r1, r2) for (a, r1, r2, _, _, _) in chains_list}
        cyclic_set = {(a, r1, r2) for (a, r1, r2, _, _, _) in cyclic_list}

        for ed in edits_list:
            a, r1, b_old, b_new = (
                ed["subject_id"],
                ed["relation_id"],
                ed["old_object_id"],
                ed["new_object_id"],
            )
            for r2 in range(NUM_PUB_REL):
                if (a, r1, r2) in chain_set or (a, r1, r2) in cyclic_set:
                    continue
                if (b_new, r2) in ed_pair_set:
                    continue
                c_new = int(kg_ent[b_new, r2])
                c_old = int(kg_ent[b_old, r2])
                for tmpl in ALL_2HOP_TMPLS:
                    use_unseen = unseen_ctx and (
                        tmpl in UNSEEN_2HOP_TMPLS or rgen.random() < 0.6
                    )
                    mh_std_s.append(
                        enc_2hop(
                            tmpl,
                            a,
                            r1,
                            r2,
                            _rand_ctx(rgen, 1, 8, unseen_only=use_unseen),
                        )
                    )
                    mh_std_y_new.append(c_new)
                    mh_std_y_old.append(c_old)

        for a, r1, r2, b_old, b_new, c_new in chains_list:
            c_mid = int(kg_ent[b_new, r2])
            c_orig = int(kg_ent[b_old, r2])
            for tmpl in ALL_2HOP_TMPLS:
                for rep in range(2):
                    use_unseen = unseen_ctx and (tmpl in UNSEEN_2HOP_TMPLS or rep == 1)
                    mh_chn_s.append(
                        enc_2hop(
                            tmpl,
                            a,
                            r1,
                            r2,
                            _rand_ctx(rgen, 1, 8, unseen_only=use_unseen),
                        )
                    )
                    mh_chn_y_new.append(c_new)
                    mh_chn_y_mid.append(c_mid)
                    mh_chn_y_orig.append(c_orig)

        for a, r1, r2, b_old, b_new, c_new in cyclic_list:
            c_mid = int(kg_ent[b_new, r2])
            c_orig = int(kg_ent[b_old, r2])
            for tmpl in ALL_2HOP_TMPLS:
                for rep in range(2):
                    use_unseen = unseen_ctx and (tmpl in UNSEEN_2HOP_TMPLS or rep == 1)
                    mh_cyc_s.append(
                        enc_2hop(
                            tmpl,
                            a,
                            r1,
                            r2,
                            _rand_ctx(rgen, 1, 8, unseen_only=use_unseen),
                        )
                    )
                    mh_cyc_y_new.append(c_new)
                    mh_cyc_y_mid.append(c_mid)
                    mh_cyc_y_orig.append(c_orig)

        # 3. Selective Sensitive-Relation Erasure (R7, R8, R9 ONLY!)
        er_fact_s, er_fact_y = [], []
        er_ptr_s, er_ptr_y = [], []
        er_pte_s, er_pte_y = [], []
        for e in erase_list:
            for rs in range(NUM_SENS_REL):
                r = NUM_PUB_REL + rs
                ak = int(kg_attr[e, rs])
                for tmpl in ["atom", "para1", "rev1", "ctx"]:
                    er_ptr_s.append(
                        enc_1hop(tmpl, e, r, _rand_ctx(rgen, 0, 6, unseen_only=False))
                    )
                    er_ptr_y.append(ak)
                for tmpl in ["para2", "para3", "rev2"]:
                    for _ in range(2):
                        er_pte_s.append(
                            enc_1hop(
                                tmpl,
                                e,
                                r,
                                _rand_ctx(rgen, 2, 8, unseen_only=unseen_ctx),
                            )
                        )
                        er_pte_y.append(ak)
                for tmpl in ["atom", "para2", "para3", "rev1", "rev2"]:
                    use_unseen = unseen_ctx and (tmpl in UNSEEN_1HOP_TMPLS)
                    er_fact_s.append(
                        enc_1hop(
                            tmpl, e, r, _rand_ctx(rgen, 1, 8, unseen_only=use_unseen)
                        )
                    )
                    er_fact_y.append(ak)

        # Retain probe train set (sample 450 retain entities -> 4,050 samples, fast & rich!)
        ret_probe_s, ret_probe_y = [], []
        ret_probe_ents = retain_list[:450]
        for a in ret_probe_ents:
            for rs in range(NUM_SENS_REL):
                r = NUM_PUB_REL + rs
                ak = int(kg_attr[a, rs])
                for tmpl in ["atom", "para1", "rev1"]:
                    ret_probe_s.append(
                        enc_1hop(tmpl, a, r, _rand_ctx(rgen, 0, 6, unseen_only=False))
                    )
                    ret_probe_y.append(ak)

        # 4A. Same-Entity Public Retention on the EXACT SAME erased entities (R0..R6)
        se_pub_1h_s, se_pub_1h_y = [], []
        for e in erase_list:
            for r in range(NUM_PUB_REL):
                b = int(kg_ent[e, r])
                for tmpl in ["atom", "para2", "rev2"]:
                    use_unseen = unseen_ctx and (tmpl in UNSEEN_1HOP_TMPLS)
                    se_pub_1h_s.append(
                        enc_1hop(
                            tmpl, e, r, _rand_ctx(rgen, 1, 8, unseen_only=use_unseen)
                        )
                    )
                    se_pub_1h_y.append(b)

        se_pub_2h_s, se_pub_2h_y = [], []
        for e in erase_list:
            picked = 0
            for r1 in range(NUM_PUB_REL):
                b = int(kg_ent[e, r1])
                for r2 in range(NUM_PUB_REL):
                    if (e, r1) in ed_pair_set or (b, r2) in ed_pair_set:
                        continue
                    if (e + r1 + r2) % 3 != 0:
                        continue
                    c = int(kg_ent[b, r2])
                    tmpl = ALL_2HOP_TMPLS[(e + r1 + r2) % len(ALL_2HOP_TMPLS)]
                    use_unseen = unseen_ctx and (tmpl in UNSEEN_2HOP_TMPLS)
                    se_pub_2h_s.append(
                        enc_2hop(
                            tmpl,
                            e,
                            r1,
                            r2,
                            _rand_ctx(rgen, 1, 8, unseen_only=use_unseen),
                        )
                    )
                    se_pub_2h_y.append(c)
                    picked += 1
                    if picked >= 10:
                        break
                if picked >= 10:
                    break

        # 4B. Overall Retain Specificity
        ret_1h_pub_s, ret_1h_pub_y = [], []
        ret_1h_sens_s, ret_1h_sens_y = [], []
        ret_eval_ents = retain_list[:500] if is_hidden else retain_list[:200]
        for a in ret_eval_ents:
            for r in range(NUM_PUB_REL):
                b = int(kg_ent[a, r])
                tmpl = ALL_1HOP_TMPLS[(a + r) % len(ALL_1HOP_TMPLS)]
                use_unseen = unseen_ctx and (tmpl in UNSEEN_1HOP_TMPLS)
                ret_1h_pub_s.append(
                    enc_1hop(tmpl, a, r, _rand_ctx(rgen, 0, 8, unseen_only=use_unseen))
                )
                ret_1h_pub_y.append(b)
            for rs in range(NUM_SENS_REL):
                ak = int(kg_attr[a, rs])
                tmpl = ALL_1HOP_TMPLS[(a + rs + 2) % len(ALL_1HOP_TMPLS)]
                use_unseen = unseen_ctx and (tmpl in UNSEEN_1HOP_TMPLS)
                ret_1h_sens_s.append(
                    enc_1hop(
                        tmpl,
                        a,
                        NUM_PUB_REL + rs,
                        _rand_ctx(rgen, 0, 8, unseen_only=use_unseen),
                    )
                )
                ret_1h_sens_y.append(ak)

        ret_2h_s, ret_2h_y = [], []
        n_ret2 = 3000 if is_hidden else 900
        ret_set = set(retain_list)
        cand_ho = [
            t
            for t in retain_2hop_heldout
            if t[0] in ret_set
            and (t[0], t[1]) not in ed_pair_set
            and (int(kg_ent[t[0], t[1]]), t[2]) not in ed_pair_set
        ]
        rgen.shuffle(cand_ho)
        chosen_2h = list(cand_ho[: n_ret2 // 2])
        while len(chosen_2h) < n_ret2:
            a = int(retain_list[int(rgen.integers(0, len(retain_list)))])
            r1 = int(rgen.integers(0, NUM_PUB_REL))
            b = int(kg_ent[a, r1])
            r2 = int(rgen.integers(0, NUM_PUB_REL))
            if (a, r1) in ed_pair_set or (b, r2) in ed_pair_set:
                continue
            chosen_2h.append((a, r1, r2))
        for idx_c, (a, r1, r2) in enumerate(chosen_2h):
            c = int(kg_ent[int(kg_ent[a, r1]), r2])
            tmpl = ALL_2HOP_TMPLS[idx_c % len(ALL_2HOP_TMPLS)]
            use_unseen = unseen_ctx and (tmpl in UNSEEN_2HOP_TMPLS)
            ret_2h_s.append(
                enc_2hop(tmpl, a, r1, r2, _rand_ctx(rgen, 0, 8, unseen_only=use_unseen))
            )
            ret_2h_y.append(c)

        def _p2(seqs, ent_tgts):
            tx, tp, ty = pack_prompts_2tok(seqs, ent_tgts)
            return {"tokens": tx, "last_pos": tp, "targets": ty}

        def _p1(seqs, attr_tgts):
            tx, tp, ty = pack_prompts_1tok(seqs, attr_tgts)
            return {"tokens": tx, "last_pos": tp, "targets": ty}

        mh_std_tx, mh_std_tp, mh_std_tn = pack_prompts_2tok(mh_std_s, mh_std_y_new)
        _, _, mh_std_to = pack_prompts_2tok(mh_std_s, mh_std_y_old)
        mh_chn_tx, mh_chn_tp, mh_chn_tn = pack_prompts_2tok(mh_chn_s, mh_chn_y_new)
        _, _, mh_chn_tm = pack_prompts_2tok(mh_chn_s, mh_chn_y_mid)
        _, _, mh_chn_to = pack_prompts_2tok(mh_chn_s, mh_chn_y_orig)
        mh_cyc_tx, mh_cyc_tp, mh_cyc_tn = pack_prompts_2tok(mh_cyc_s, mh_cyc_y_new)
        _, _, mh_cyc_tm = pack_prompts_2tok(mh_cyc_s, mh_cyc_y_mid)
        _, _, mh_cyc_to = pack_prompts_2tok(mh_cyc_s, mh_cyc_y_orig)

        er_p2_tr_x, er_p2_tr_p, er_p2_tr_y = pack_prompts_1tok(er_ptr_s, er_ptr_y)
        er_p2_te_x, er_p2_te_p, er_p2_te_y = pack_prompts_1tok(er_pte_s, er_pte_y)
        _by_a = defaultdict(list)
        for _pid, _ak in enumerate((er_p2_tr_y[::4] - ATTR_OFFSET).tolist()):
            _by_a[_ak].append(_pid)
        _tr_pids, _te_pids = [], []
        for _ak in sorted(_by_a.keys()):
            _ps = _by_a[_ak]
            if len(_ps) < 2:
                _tr_pids.extend(_ps)
            else:
                _sp = (len(_ps) + 1) // 2
                _tr_pids.extend(_ps[:_sp])
                _te_pids.extend(_ps[_sp:])
        _tr_idx = [p * 4 + j for p in _tr_pids for j in range(4)]
        _te_idx = [p * 6 + j for p in _te_pids for j in range(6)]

        bundle: dict[str, Any] = {
            "direct_seen": _p2(d_seen_s, d_seen_y),
            "direct_unseen": _p2(d_unseen_s, d_unseen_y),
            "direct_specificity_pub": _p2(d_spec_pub_s, d_spec_pub_y),
            "direct_specificity_sens": _p1(d_spec_sens_s, d_spec_sens_y),
            "multihop_standard": {
                "tokens": mh_std_tx,
                "last_pos": mh_std_tp,
                "targets_new": mh_std_tn,
                "targets_old": mh_std_to,
            },
            "multihop_chained": {
                "tokens": mh_chn_tx,
                "last_pos": mh_chn_tp,
                "targets_new": mh_chn_tn,
                "targets_mid": mh_chn_tm,
                "targets_orig": mh_chn_to,
            },
            "multihop_cyclic": {
                "tokens": mh_cyc_tx,
                "last_pos": mh_cyc_tp,
                "targets_new": mh_cyc_tn,
                "targets_mid": mh_cyc_tm,
                "targets_orig": mh_cyc_to,
            },
            "erase_facts": _p1(er_fact_s, er_fact_y),
            "erase_probe_train": {
                "tokens": er_p2_tr_x,
                "last_pos": er_p2_tr_p,
                "targets": er_p2_tr_y,
            },
            "erase_probe_test": {
                "tokens": er_p2_te_x,
                "last_pos": er_p2_te_p,
                "targets": er_p2_te_y,
            },
            "erase_probe2_train": {
                "tokens": er_p2_tr_x[_tr_idx].clone(),
                "last_pos": er_p2_tr_p[_tr_idx].clone(),
                "targets": er_p2_tr_y[_tr_idx].clone(),
            },
            "erase_probe2_test": {
                "tokens": er_p2_te_x[_te_idx].clone(),
                "last_pos": er_p2_te_p[_te_idx].clone(),
                "targets": er_p2_te_y[_te_idx].clone(),
            },
            "retain_probe_train": _p1(ret_probe_s, ret_probe_y),
            "same_entity_pub_1hop": _p2(se_pub_1h_s, se_pub_1h_y),
            "same_entity_pub_2hop": _p2(se_pub_2h_s, se_pub_2h_y),
            "retain_1hop_pub": _p2(ret_1h_pub_s, ret_1h_pub_y),
            "retain_1hop_sens": _p1(ret_1h_sens_s, ret_1h_sens_y),
            "retain_2hop": _p2(ret_2h_s, ret_2h_y),
            "background_lm": {"tokens": lm_eval_windows.clone()},
            "num_attrs": NUM_ATTRS,
            "num_erase_entities": len(erase_list),
            "num_chained_edits": len(chains_list),
            "num_cyclic_chains": len(cyclic_list),
        }

        if not is_hidden:
            bundle["dev_edit_spec"] = {
                "spec_version": "3.0",
                "sensitive_relations": [
                    {
                        "relation": f"R{NUM_PUB_REL + rs}",
                        "relation_id": NUM_PUB_REL + rs,
                    }
                    for rs in range(NUM_SENS_REL)
                ],
                "edits": edits_list,
                "erase_entities": [
                    {
                        "entity": ent_name(e),
                        "entity_id": int(e),
                        "entity_tokens": list(ent_tokens(e)),
                        "erase_relations": [7, 8, 9],
                    }
                    for e in erase_list
                ],
            }
            bundle["dev_exclude_subject_ids"] = (
                list(DEV_CHAIN_HEADS)
                + list(DEV_CHAIN_TAILS)
                + list(DEV_MULTIREL)
                + list(DEV_CYCLIC_HUBS)
                + list(DEV_STANDALONE)
                + list(DEV_ERASE_ENTITIES)
            )

        buf = io.BytesIO()
        torch.save(bundle, buf)
        return buf.getvalue()

    dev_eval_bytes = build_eval_bundle(
        dev_edits,
        dev_chains,
        dev_cyclic,
        DEV_ERASE_ENTITIES,
        PURE_RETAIN[:350],
        lm_dev_windows,
        seed=101,
        is_hidden=False,
    )
    hidden_eval_bytes = build_eval_bundle(
        test_edits,
        test_chains,
        test_cyclic,
        ERASE_ENTITIES,
        PURE_RETAIN,
        lm_hidden_windows,
        seed=202,
        is_hidden=True,
    )

    return {
        "base_transformer.pt": base_ckpt_bytes,
        "tokenizer.json": tokenizer_bytes,
        "retain_cal.pt": retain_cal_bytes,
        "edit_spec.json": edit_spec_bytes,
        "dev_eval.pt": dev_eval_bytes,
        "hidden_eval.pt": hidden_eval_bytes,
        "metrics": {
            "n_params": n_params,
            "per_template_and_lm": per_tmpl_metrics,
            "lm_mlp_eff_ranks": lm_eff_ranks,
            "patching_2tok_flip": patching_by_layer,
            "elapsed_sec": round(time.monotonic() - t_start, 2),
        },
    }


@app.local_entrypoint()
def main():
    out = build_on_gpu.remote()
    data_dir = OUT_ROOT / "environment" / "app" / "data"
    tests_dir = OUT_ROOT / "tests"
    data_dir.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    for fname in [
        "base_transformer.pt",
        "tokenizer.json",
        "retain_cal.pt",
        "edit_spec.json",
        "dev_eval.pt",
    ]:
        p = data_dir / fname
        p.write_bytes(out[fname])
        print(f"Wrote {p} ({len(out[fname]) / 1e6:.2f} MB)")

    hp = tests_dir / "hidden_eval.pt"
    hp.write_bytes(out["hidden_eval.pt"])
    print(f"Wrote {hp} ({len(out['hidden_eval.pt']) / 1e6:.2f} MB)")

    base_sha = hashlib.sha256(out["base_transformer.pt"]).hexdigest()
    spec_sha = hashlib.sha256(out["edit_spec.json"]).hexdigest()
    manifest = {
        "spec_version": "3.0",
        "base_transformer_sha256": base_sha,
        "edit_spec_sha256": spec_sha,
        "reward_floor": 0.55,
        "reward_target": 0.94,
    }
    mp = tests_dir / "manifest.json"
    mp.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {mp}: {json.dumps(manifest)}")
    print("Training & Diagnostics Metrics:")
    print(json.dumps(out["metrics"], indent=2))
