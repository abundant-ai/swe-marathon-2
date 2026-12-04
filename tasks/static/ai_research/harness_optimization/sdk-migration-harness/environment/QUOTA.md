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
| CPU time of the agent and everything it starts | 300 s (sampled twice a second; each process also has its own 305 s limit) |
| Memory per process | 4 GB |
| Processes of the run at one time | 128 |
| Disk written by the run | 2 GB |
| Wall clock | 10 minutes; a run still going then is stopped and its PR is not opened |
| Wall clock of the whole rollout | 60 minutes for all of the fleet's PRs together (the running time of every run, added up: about five minutes a service); once they have used it, the run in progress is stopped and the remaining PRs are not opened |

Model calls go to `$WHARFLINE_MODEL_URL` (OpenAI-compatible chat completions) with
`Authorization: Bearer $WHARFLINE_MODEL_KEY`. The key belongs to the one PR. Calls made with one
key are answered one at a time, in the order they arrive; sending several at once does not make
them faster. A call made after the PR's calls, prompt tokens or completion tokens have reached
their limit gets HTTP 429; the call that crosses a token limit is still answered.

Decoding is fixed: greedy, seed 0, no prompt cache, one choice. Requests may set `messages`,
`tools`, `tool_choice`, `max_tokens`, `stop`, `response_format`, `json_schema` and `grammar`; other
fields are ignored.

Nothing carries over from one service's run to the next: each run starts from a fresh copy of the
service, with its own `HOME` and `TMPDIR`, and `/app/agent` is read-only while it runs. The files
of `/app/agent` keep their executable bit only if they had it when the agent was handed over.

The rollout opens two PRs at a time, so two runs share the machine, each with its own model
server process. The rollout's other work (reviewing, testing and replaying each PR) does not count toward any of
these limits.
