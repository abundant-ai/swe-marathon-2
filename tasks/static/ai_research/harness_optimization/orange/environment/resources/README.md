# Available resources

Work in `/app` as user `candidate`. Keep application code, local dependencies,
and generated files there. Supplied files under `/data` and `/opt` are read-only
for this user.

| Path | Contents |
| --- | --- |
| `/data/corpus.json` | Sample company records as a JSON array. Each record has `doc_id`, `source_type`, `title`, and `content`. |
| `/opt/resources/resources.json` | Corpus paths, model IDs, endpoints, and credential variable names. |
| `/opt/resources/corpus/manifest.json` | Sample counts and content hashes. |
| `/opt/resources/examples/questions.json` | 50 example questions in the Orange CLI input format. |
| `/opt/resources/examples/references.json` | Matching reference answers, expected facts, and supporting document IDs. |
| `/opt/resources/chroma-api.md` | Chroma connection examples, supported operations, and limits. |
| `/opt/resources/jina.py` | GPU embedding helper for indexing workers. |
| `/opt/resources/runtime-api.md` | Typed dispatch adapters and worker permissions. |
| `/opt/application/bin/python` | Application Python with PydanticAI, OpenAI, and Chroma installed. |
| `/opt/runtime/bin/python` | Separate SGLang runtime used by the embedding helper. |

`PATH` includes `/app`, `/opt/application/bin`, and `/opt/runtime/bin`, in that
order. `PYTHONPATH` includes `/opt/resources`. `uv` is installed. Dependency
manifests and locks are in `/opt/application-project` and `/opt/runtime-project`.

## Models

Use the OpenAI Responses API for the assistant model configured in
[resources.json](resources.json). Initialize the client with
`OpenAI(api_key=os.environ["ORANGE_OPENAI_API_KEY"],
base_url=os.environ["ORANGE_OPENAI_BASE_URL"])`.
The runtime supplies the connection settings. Do not save credentials or
hard-code the endpoint; read them again when each process starts.

Within `ingest()` or `retrieve()`, use `from jina import embed`, then await
`embed(texts, "document")` for indexing or `embed(texts, "query")` for searching.
The helper adds the prefixes and batches inputs. It returns normalized
1,024-dimensional vectors. Send multiple texts per call when indexing.

The runtime starts SGLang on the GPU using weights already in `/opt/models/jina`.
Indexing workers share that service; generation uses the retrieval adapter.

## Database

Chroma 1.5.9 runs in a separate CPU container. Connect through its HTTP client
from the indexing handlers using `ORANGE_CHROMA_HOST` and `ORANGE_CHROMA_PORT`. Database files stay in that
container. Reads are capped at 100 records per request; see
[chroma-api.md](chroma-api.md) for examples and pagination.

## Network access

Generation workers can reach the supplied assistant-model connection. Indexing
workers can reach Chroma and the embedding service. Use the runtime adapters to
call between those roles; see [runtime-api.md](runtime-api.md) for their
permissions. Package registries and external documentation sites are unavailable;
use installed packages, bundled documentation, and Python's `help()`.

## Try the sample questions

Ingest `/data/corpus.json`, then pass `/opt/resources/examples/questions.json`
to `orange answer --questions`. Compare your saved answers with
`/opt/resources/examples/references.json`. Join the two files by `question_id`;
`reference_answer` is the reference prose and `expected_facts` lists the facts
it states. All listed `supporting_doc_ids` are present in the sample corpus. The records span
multiple sources, so a question may need evidence from more than one document.

Keep your generated answers and additional test cases under `/app/dev`.
