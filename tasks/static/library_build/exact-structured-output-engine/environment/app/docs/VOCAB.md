# Vocabulary files

A vocabulary file is ASCII text. It starts with four header lines, then has one line per token id, in order
from 0 to `size - 1`, with no gaps:

    ssm-vocab 1
    name <name>
    size <size>
    eos <id>
    <id>\tt\t<hex>
    <id>\ts\t<hex>

- `t` marks a text token. `<hex>` is the exact bytes the token adds to the response, as lowercase hex, at
  least one byte. Bytes need not form whole UTF-8 characters: a token may end, or start, inside one.
- `s` marks a special token. `<hex>` is only its name, for reading. A special token never adds bytes to the
  response. The eos token, named on the `eos` line, is special.
- Several text tokens may have the same bytes.
- Every byte from `00` to `ff` is the whole of at least one text token, so any byte string can be spelled.
- `size` is at most 262,144.

`/app/vocab/` holds the three vocabularies we serve today, converted from their published tokenizer
files when this machine was set up (`/app/vocab/convert.py` shows how): `qwen3.vocab` (151,669 ids),
`tekken.vocab` (131,072 ids) and `o200k.vocab` (200,019 ids). Text tokens that the tokenizers mark as
added but not special (such as `<think>`) are ordinary text tokens here.

We also serve other tokenizers, including byte-level ones we train in-house on our own JSON traffic, with
up to 262,144 tokens; their tokens often run across JSON punctuation (`":"`, `"},{"`, `\u00`, `.00`) and
across character boundaries. They come in the same format.
