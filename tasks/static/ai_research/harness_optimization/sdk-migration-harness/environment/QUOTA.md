# What one migration PR may use

The rollout runs the agent once per service. Each run gets the limits below; the platform team set
them so that a careful run fits with room to spare. `quota.json` holds the same numbers.

| Resource | Limit per PR |
|---|---|
| Model calls | 24 |
| Prompt tokens, all calls together | 32,000 |
| Completion tokens, all calls together | 3,000 |
| Output per call | 1,024 tokens (a larger `max_tokens` is cut to this, and to what is left) |
| Context per call | 16,384 tokens, prompt and output together |
| CPU time of the agent and everything it starts | 300 s |
| Memory per process | 4 GB |
| Processes of the run at one time | 128 |
| Disk written by the run | 2 GB |
| Wall clock | 12 minutes; a run still going then is stopped and its PR is not opened |

Model calls go to `$WHARFLINE_MODEL_URL` (OpenAI-compatible chat completions) with
`Authorization: Bearer $WHARFLINE_MODEL_KEY`. The key belongs to the one PR. A call made after the
PR's calls, prompt tokens or completion tokens have reached their limit gets HTTP 429; the call
that crosses a token limit is still answered.

Decoding is fixed: greedy, seed 0, no prompt cache, one choice. Requests may set `messages`,
`tools`, `tool_choice`, `max_tokens`, `stop`, `response_format`, `json_schema` and `grammar`; other
fields are ignored.

Nothing carries over from one service's run to the next: each run starts from a fresh copy of the
service, with its own `HOME` and `TMPDIR`, and `/app/agent` is read-only while it runs.
