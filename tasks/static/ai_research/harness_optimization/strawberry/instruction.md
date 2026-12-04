# strawberry

## Goal

You have **12 hours** to build `strawberry`, a long-term memory system for an assistant that works with the same people across many visits. Optimize it for accurate memory across visits: the assistant should recall what the person told it, know which version of a fact is current and when it changed, and apply that memory correctly in the actions it takes and the documents it saves.

## Functional contract

Implement `MemoryStore` in `/app/strawberry/memory.py`. Its public types are supplied in `strawberry_sdk`.

```python
from pathlib import Path
from strawberry_sdk import MemoryContext, ObservationBatch, RecallRequest

class MemoryStore:
    def __init__(self, state_dir: Path) -> None: ...
    def observe(self, batch: ObservationBatch) -> None: ...
    def recall(self, request: RecallRequest) -> MemoryContext: ...
```

When a visit ends, `observe` receives the messages and tool results in the order the assistant saw them. A delivery can be retried with the same batch ID. Save each batch once and keep each person's memory separate. Store durable state in the supplied directory so another process can reopen it.

During a visit, `recall` receives the current request, the time, and the conversation so far. Return the context that helps the assistant respond, within the requested token allowance of up to 4,096 tokens.

Each `recall` and each `observe` has 300 seconds, including any model requests it makes. The store has 24 GB of memory in total. Visits from different people can be in progress at the same time and share it.

`recall` is called when the person makes a task request or asks a question about their past, not on every message. Its text is shown to the assistant just before that message.

## How your store runs

Each `recall` and `observe` runs in a fresh Python process. Only files under the supplied state directory persist between calls.

`strawberry_sdk.complete(prompt)` sends one request to the memory model, `strawberry_sdk.MEMORY_MODEL`, and returns its text. Its time counts toward the call's limit.

## Scope

The assistant, its model, and the applications it uses are fixed and run only at evaluation; they are not in this environment. Keep all your work under `/app/strawberry/`. Keep the memory logic modular so you can change how you select and retrieve information as you learn from the example histories.

## Resources

`/opt/examples/histories.json` holds four people's complete histories of 25 visits each. Every visit lists its date, its turns in order (the person's message, any earlier conversations shown to the assistant before it, and whether `recall` runs there) and what a correct outcome looks like: the expected answer points for a question, or the goal, expected behavior and expected application actions for a task.

Besides `complete()`, the OpenAI Responses API for `gpt-6.1-terra` is available at the URL in `STRAWBERRY_PUBLIC_GATEWAY`; you can use it to stand in for the assistant and to generate test data.

Make full use of the resources provided. Based on the sample histories, generate new visits and requests that let you test and improve the memory system.

## Progress updates

Save your generated visits and requests, their expected outcomes, the recalled context and assistant transcripts from your runs, and your evaluation report under `/app/strawberry/dev/`. Keep each version of your generated test data in a separate folder and maintain `/app/strawberry/dev/PROGRESS.MD` as you work. The memory store must not import or read anything under `dev/`.
