#!/usr/bin/python3
"""Convert a published tokenizer file into the vocabulary format of docs/VOCAB.md.

usage: convert.py {qwen3|o200k|tekken} SOURCE_JSON OUT_FILE

qwen3 and o200k are Hugging Face byte-level BPE tokenizer.json files; tekken is Mistral's tekken.json. The
source is only parsed as JSON.
"""

import base64
import json
import sys


def bytes_to_unicode():
    """The byte-level BPE alphabet: printable bytes stand for themselves, the rest map above U+0100."""
    bs = (
        list(range(ord("!"), ord("~") + 1))
        + list(range(ord("¡"), ord("¬") + 1))
        + list(range(ord("®"), ord("ÿ") + 1))
    )
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {chr(c): b for b, c in zip(bs, cs)}


def from_hf_bytelevel(path, eos_name):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    m = d["model"]
    assert m["type"] == "BPE" and not m.get("byte_fallback")
    dec = bytes_to_unicode()
    table = {}
    for tok, i in m["vocab"].items():
        table[i] = ("t", bytes(dec[ch] for ch in tok))
    eos = None
    for a in d["added_tokens"]:
        content = a["content"].encode("utf-8")
        table[a["id"]] = ("s", content) if a["special"] else ("t", content)
        if a["content"] == eos_name:
            eos = a["id"]
    assert eos is not None, eos_name
    return table, eos


def from_tekken(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    cfg = d["config"]
    nspec = cfg["default_num_special_tokens"]
    size = cfg["default_vocab_size"]
    table = {}
    for i in range(nspec):
        name = {0: "<unk>", 1: "<s>", 2: "</s>"}.get(i, f"<SPECIAL_{i}>")
        table[i] = ("s", name.encode())
    for v in d["vocab"]:
        i = v["rank"] + nspec
        if i < size:
            table[i] = ("t", base64.b64decode(v["token_bytes"]))
    return table, 2


def main():
    kind, src, out = sys.argv[1:4]
    if kind == "qwen3":
        table, eos = from_hf_bytelevel(src, "<|im_end|>")
    elif kind == "o200k":
        table, eos = from_hf_bytelevel(src, "<|return|>")
    elif kind == "tekken":
        table, eos = from_tekken(src)
    else:
        raise SystemExit("unknown kind")
    size = max(table) + 1
    assert all(i in table for i in range(size)), "gaps in ids"
    assert table[eos][0] == "s"
    singles = {b[0] for k, b in table.values() if k == "t" and len(b) == 1}
    assert singles == set(range(256)), "a byte without its own token"
    assert all(b for k, b in table.values() if k == "t"), "an empty text token"
    with open(out, "w", encoding="ascii", newline="\n") as f:
        f.write(f"ssm-vocab 1\nname {kind}\nsize {size}\neos {eos}\n")
        for i in range(size):
            k, b = table[i]
            f.write(f"{i}\t{k}\t{b.hex()}\n")


if __name__ == "__main__":
    main()
