# Release note: tokenizer v2

Our new model generation uses a new tokenizer, v2. Most customers will see their requests count
differently from before; for the same text, counts can go up or down depending on the language and
the kind of content.

What stays the same:
- v2 is a byte-level BPE tokenizer with the same merge rule as v1, applied to pieces of text cut
  out by a pre-tokeniser.
- Text is put in Unicode NFC, and CR LF line ends become LF, as in v1.
- Capitalised words are still written as a marker token plus the lowercase word.

What is new:
- A larger vocabulary of 65,536 tokens (256 byte tokens, 12 special tokens and the rest learned),
  trained on a much broader mix of languages and source code.
- Better handling of the world's scripts, including scripts with combining marks.
- Capitalisation markers for more scripts and more kinds of capitalised words.
- Numbers, whitespace and indentation, emoji and source-code identifiers are cut into pieces
  differently, so that common patterns cost fewer tokens.
- Conversations are framed differently: the per-request and per-message overheads have changed,
  and so has the way messages are put together.
- Character properties come from the Unicode 16.0.0 character database (the files your team has
  under `/app/ucd`).

The count endpoint in your partner sandbox returns v2 counts.
