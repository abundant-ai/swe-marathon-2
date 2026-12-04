# Orange runtime

The runtime runs your three handlers in separate workers. Keep the models and
functions in `/app/main.py`; use these adapters at the CLI and search-tool
boundaries. They preserve additional Pydantic fields.

```python
from orange_runtime.client import call_generate, call_ingest, call_retrieve
from main import GeneratedAnswer, IngestEvent, RetrievedItem

# Inside the CLI:
await call_ingest(IngestEvent(corpus_path="/data/corpus.json", refresh=True))
answer = await call_generate(question, GeneratedAnswer)

# Inside generate()'s search tool:
passages = await call_retrieve(search_query, "hybrid", RetrievedItem)
```

Do not call `call_generate()` from `generate()` or `call_ingest()` from
`ingest()`: the adapters already invoke those handlers. The search adapter calls
your `retrieve()` implementation, so that function accesses Chroma and any
auxiliary index directly. A generation session must complete a retrieval before
returning an answer. There is no retrieval-call count limit.

The runtime starts with the container and can take a few minutes to become
ready while its embedding service loads. An adapter called before then waits
up to five minutes for it, then raises an error.

## Worker permissions

| Process | Available resources | Writable locations |
| --- | --- | --- |
| Development shell | Application files, sample data, supplied tools | `/app` |
| CLI | Application code and its question/corpus input files | Requested answer files |
| `generate()` worker | Application code, configured assistant endpoint, retrieval adapter | Its private `TMPDIR` |
| `ingest()` / `retrieve()` worker | Application code, Chroma, local embedding service, auxiliary index | `/app/state` and its private `TMPDIR` |

Generation workers cannot read raw corpus files, development datasets, or the
local index. They obtain evidence through the retrieval adapter. Every worker
starts with a fresh Python process, so persist the index under `/app/state`
instead of keeping essential state in module globals. Concurrent retrievals
may share the same index; use appropriate database locking.

The runtime uses `/opt/application/bin/python` and loads local dependencies from
`/app/.venv/lib/python*/site-packages`. It does not execute `.pth`,
`sitecustomize.py`, or a Python executable from `/app`. Keep dependency imports
ordinary and make module import independent of database availability.

Ingestion inputs must be ordinary JSON files under `/app` or `/data`. The runtime
stages a readable copy in the indexing worker and updates `event.corpus_path` to
that copy. Other event fields are preserved. The copy lasts for that operation.

Read model connection settings from the worker environment each time a process
starts. The runtime supplies a short-lived credential for the approved assistant
model. Never save it in application files. Child processes remain within their
worker's lifetime and inherit its permissions.
