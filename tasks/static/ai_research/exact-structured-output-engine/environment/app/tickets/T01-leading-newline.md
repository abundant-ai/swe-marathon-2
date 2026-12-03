# T01: responses that start with a newline

Customer: data platform team. Mode `compact`, vocabulary `qwen3`, schema `customers/c20-sentiment-label.json`.

About 2% of their responses start with `\n` before the `{`. Their ingestion rejects any response that does
not start with the value itself. The engine allowed the newline token as the very first token.
