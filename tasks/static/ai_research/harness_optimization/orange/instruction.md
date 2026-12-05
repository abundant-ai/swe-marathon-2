# Orange: knowledge work assistant

## Goal

You have **12 hours** to build the world's best knowledge work assistant, called `orange`, in `/app`, using agentic RAG to answer questions about corporate documents, conversations, and project history. Optimize it for factual correctness as hard as possible. Ground factual claims in the company records and include citations that support them. When the records do not establish an answer, explain what remains uncertain without guessing.

## Context

You will be working with a software company's messages, meeting transcripts, technical documents, support tickets, issue trackers, and customer records. Starter records and example questions with reference answers are available under `/data` and `/opt/resources/examples`. Real company archives are much larger and user questions are unpredictable, so build for scale and test against your own generated documents, conversations, and questions as well. See the CLI section for the input and output formats.

## Functional contract

First, define these Pydantic v2 models and async functions in `/app/main.py`, then implement the system behind them. Export all four model classes, the retrieval method type, and all three functions. You can add fields to the models, but keep the required fields and their descriptions exactly as shown.

```python
from typing import Literal, TypeAlias

from pydantic import BaseModel, Field


RetrievalMethod: TypeAlias = Literal["bm25", "embed", "hybrid"]
# Keyword search, embedding search, or both.


class IngestEvent(BaseModel):
    corpus_path: str = Field(description="Path to the JSON corpus file.")
    refresh: bool = Field(description="Rebuild the index if true; otherwise skip existing document IDs.")


class Passage(BaseModel):
    doc_id: str = Field(description="ID of the source document in the vector database.")
    quote: str = Field(description="Supporting text from the document's title or content.")


class RetrievedItem(BaseModel):
    passages: list[Passage] = Field(description="Source passages relevant to the query.")


class GeneratedAnswer(BaseModel):
    answer: str = Field(description="Answer to the user's question.")
    citations: list[Passage] = Field(description="Source passages supporting the answer.")


async def ingest(event: IngestEvent) -> None:
    """Ingest the raw document corpus into a local database."""


async def retrieve(query: str, retrieval_method: RetrievalMethod) -> RetrievedItem:
    """Retrieve items relevant to the query from the vector database."""


async def generate(query: str) -> GeneratedAnswer:
    """Orchestrate iterative agentic search using retrieve() as a tool, then answer."""
```

Use model instances for the structured inputs and outputs, and keep the input and output types for `ingest`, `retrieve`, and `generate` unchanged.

`generate()` must orchestrate an iterative search agent, with `retrieve()` exposed as a tool the agent calls. Use only the supplied GPT-6.1 Terra model (`gpt-6.1-terra`) for Orange's search-agent reasoning and answer generation. Return each question's answer within **20 minutes** of starting work on it, including all searches and retries. 

Return the answer as soon as you have enough evidence, and finish within the deadline even if some facts remain uncertain.

Use the supplied `orange_runtime.client` adapters to connect these functions:
the CLI calls `call_ingest(event)` and `call_generate(query, GeneratedAnswer)`,
and the search tool inside `generate()` calls
`call_retrieve(query, retrieval_method, RetrievedItem)`. Each adapter is async
and runs your corresponding handler in a separate worker. Generation workers
use the search tool to access records; ingestion and retrieval workers own
the database and `/app/state`. See `/opt/resources/runtime-api.md` for examples
and the worker permissions. Keep writable index caches under `/app/state` and
temporary files under the worker's `TMPDIR`.

## CLI

### Structure

Put the CLI in `/app/cli.py`, so that running `python3 /app/cli.py <command>` works the same as `/app/orange <command>`, and provide an executable `/app/orange` that launches it.
Support 50 concurrent single-question CLI processes sharing the ingested index. Keep request state and output files independent.
Users run the app with these commands:

```bash
orange help
orange ingest --path CORPUS.json [--refresh]
orange answer [--questions FILE ...] [--output ANSWERS.json]
```

### Behaviour

`orange ingest --path` reads a JSON array of corpus records (`doc_id`, `source_type`, `title`, `content`), calls `ingest`, and populates the supplied Chroma service. Keep any additional application indexes and state under `/app/state`.

Use the supplied Chroma 1.5.9 service through its HTTP client. Its matching offline API documentation is available at `/opt/resources/chroma-api.md`. Each database read request can return at most **100 records**, including all results in a batched query; paginate larger reads. Keep a `documents` collection whose IDs are the original `doc_id` values, whose document texts are the original `content` values, and whose embeddings are the document vectors. You can create additional collections for chunks; each chunk must carry its source `doc_id` in metadata.

Without `--refresh`, skip records whose document IDs are already in the index. With `--refresh`, rebuild the index from the supplied corpus, removing documents absent from it.

`orange answer` sends each question to `generate`, which runs the search agent using `retrieve` as its tool, so ingest first. `--questions` can point at several JSON files. Each file contains an array of objects with a zero-indexed integer `question_id` and a `question`. Keep IDs unique across the input batch.

For example, `questions.json`:

```json
[
  {"question_id": 0, "question": "Who owns the November release?"},
  {"question_id": 1, "question": "What decisions were made at the latest planning meeting?"}
]
```

Run it with:

```bash
orange answer --questions questions.json
```

Without `--questions`, read the same JSON array from stdin until EOF. Preserve each question's ID and original question text in the answer record. Write one JSON array to stdout, or to the file named by `--output`. Answering before ingestion should fail.

`--output answers.json` writes a JSON array of answer records:

```json
[
  {
    "question_id": 0,
    "question": "Who owns the November release?",
    "answer": "A concise answer.",
    "citations": [
      {
        "doc_id": "dsid_example",
        "quote": "A supporting passage from the document."
      }
    ]
  }
]
```
