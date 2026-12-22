# Tokenizer card: v1

v1 is the tokenizer behind the vendor's previous model generation. This card is complete: the
counts in `examples.jsonl` follow from it and `ranks.tsv`.

## 1. Requests and framing

A request is a JSON object:

```
{"system": "optional string", "messages": [{"role": "user" | "assistant", "content": "string"}, ...]}
```

The count of a request is

```
2 + sum over (the system prompt, if present, then every message) of (3 + tokens(content))
```

- 2 tokens per request: `<|bos|>` and `<|eos|>`.
- 3 tokens per message: a role token (`<|system|>`, `<|user|>` or `<|assistant|>`), `<|sep|>`
  and `<|end|>`. The system prompt counts as a message. Consecutive messages with the same role
  are separate messages.
- Each content is tokenised on its own, exactly as given: leading and trailing whitespace counts.

## 2. Tokenising a text

1. **Normalisation.** Unicode NFC, then every CR LF pair becomes LF. Nothing else changes (a lone
   CR stays).
2. **Pre-tokenisation.** The text is cut into pieces by the first alternative that matches at each
   position, scanning left to right, with this pattern (syntax of the Python `regex` module, which
   also supplies the `\p{..}` classes and `\s`):

   ```
   's|'t|'re|'ve|'m|'ll|'d| ?\p{L}+| ?\p{N}+| ?[^\s\p{L}\p{N}]+|\s+(?!\S)|\s+
   ```

   In order: ASCII contractions (lowercase only); a run of letters with at most one leading space;
   a run of numbers with at most one leading space; a run of anything else that is not whitespace,
   with at most one leading space; whitespace not followed by a non-space character; any other
   whitespace. (`regex.findall` with this pattern gives the pieces.)
3. **Case marker.** A piece that is an optional space followed by a Titlecase word, written only in
   Latin script, is replaced by the token `<|shift|>` plus the piece with that word's first letter
   lowercased. Titlecase means: at least two letters, the first `\p{Lu}`, all others `\p{Ll}`
   (pattern ` ?(\p{Lu}\p{Ll}+)`, with the word also matching `\p{Script=Latin}+`). Lowercasing uses
   the simple mapping of `UnicodeData.txt` (field 13) in `/app/ucd`, so `İ` becomes `i`. No other
   piece is changed.
4. **Byte-level BPE.** Each piece (after step 3) is taken as its UTF-8 bytes, each byte a token to
   begin with. Repeatedly, among all adjacent token pairs whose concatenated bytes are an entry of
   `ranks.tsv`, the pair whose entry has the lowest rank is merged into that entry; when the same
   entry occurs at several places, the leftmost merges first. Merging stops when no adjacent pair
   concatenates to an entry. The piece's token count is the number of tokens left.

`tokens(content)` is the sum over the pieces of (the BPE token count, plus 1 for a `<|shift|>`).

## 3. Vocabulary

`ranks.tsv` has 50,000 lines, `rank<TAB>base64 of the entry's bytes`, ranks 0 to 49,999. Ranks 0 to
255 are the 256 single bytes in byte order. Special tokens are outside the BPE vocabulary:

| Token | Id |
|---|---:|
| `<|shift|>` | 50000 |
| `<|bos|>` | 50001 |
| `<|eos|>` | 50002 |
| `<|system|>` | 50003 |
| `<|user|>` | 50004 |
| `<|assistant|>` | 50005 |
| `<|sep|>` | 50006 |
| `<|end|>` | 50007 |

Special tokens never come out of text: `<|user|>` typed inside a message is ordinary text.

## 4. Worked example

The request `{"messages": [{"role": "user", "content": "Hello world"}]}`:

- pieces `Hello`, ` world`;
- `Hello` is Titlecase Latin: `<|shift|>` + `hello`;
- `hello` and ` world` are single entries of `ranks.tsv`;
- tokens = 1 + 1 + 1 = 3; count = 2 + 3 + 3 = 8.

## 5. Files

- `ranks.tsv`: the vocabulary.
- `examples.jsonl`: 300 requests, one per line, `{"request": ..., "input_tokens": n}`.
