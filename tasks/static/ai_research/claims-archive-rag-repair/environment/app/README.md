# Claims archive service

The claims archive answers typed questions about the claims book (supplier invoices,
purchase orders and credit notes, inspection forms, quarterly loss reports) with
citations, and exports tables from it as HTML for finance. It runs on the archive
server with locally installed models and no network access.

## Commands

    archive ingest DIR --index INDEX
    archive ask --index INDEX --queries QUESTIONS.jsonl --out ANSWERS.jsonl
    archive table --index INDEX --requests TABLES.jsonl --out DIR

`bin/archive` is the entry point; on the server it is linked into `/usr/local/bin`.
Logs go to stderr; `-q` keeps warnings and errors only.

- `ingest` reads every `*.pdf` in `DIR` (the file name without `.pdf` is the document
  id) and writes the index to `INDEX`. Re-running it replaces the index files.
- `ask` reads one question per line,
  `{"id", "question", "answer_type", "unit"?, "choices"?}`, and writes one answer per
  line in the same order:
  `{"id", "value", "unit", "type", "evidence": [{"doc_id", "page", "bbox"}], "abstain"}`.
  It can be run any number of times against one index.
- `table` reads one request per line, `{"id", "doc_id", "page"}`, and writes
  `DIR/<id>.html` holding the table found on that page.

Pages are numbered from 1. Boxes are `[x0, y0, x1, y1]` in PDF points from the page's
top-left corner.

## How it works

**Ingest** (`claims_archive/ingest/pipeline.py`)

1. Each page's text layer is read with pdfium. Pages without one (scans) are rendered
   at 300 dpi and OCR'd with Tesseract in a pool of 14 worker processes.
2. Words are grouped into runs (a phrase, a cell, a field value) and the runs into
   rows, top to bottom and left to right (`layout/`).
3. Tables are found from the page's rulings, or from rows of aligned runs where a table
   has no rulings, and stored cell by cell (`tables/`).
4. Each page becomes one retrieval passage (`chunk.py`), embedded with bge-small
   (`embed.py`) and indexed for BM25 (`bm25.py`).
5. With visual search on, page images are encoded with ColQwen2 (`visual/`).

**Ask** (`claims_archive/answer/answer.py`)

1. Pages are ranked by a fusion of dense and BM25 scores (`retrieve.py`,
   `retrieve.dense_weight`), reranked by page image when visual search is on
   (`rerank.py`).
2. The text of the top `answer.context_pages` pages goes into the prompt
   (`answer/prompt.py`), and Qwen3-VL-4B answers with greedy decoding in batches of
   `answer.batch_size` (`answer/vlm.py`).
3. The reply is reduced to a typed value and unit (`answer/normalize.py`) and the
   source documents are cited (`answer/cite.py`).

**Table** (`claims_archive/tables/export.py`) writes the first table found on the
requested page.

The index layout is described at the top of `claims_archive/index.py`.

## Configuration

`config.toml` holds the settings the server runs with; every key and its default is in
`claims_archive/config.py`. Set `ARCHIVE_CONFIG` to use another file.

Models are read from `/models`:

| Setting | Model |
| --- | --- |
| `models.answerer` | Qwen3-VL-4B-Instruct |
| `models.embedder` | bge-small-en-v1.5 |
| `models.page_retriever` | ColQwen2 v1.0 (transformers format) |
| `models.tessdata` | Tesseract `eng` traineddata (`fast`; `best` is also installed) |

Runs are repeatable: decoding is greedy, batch sizes and input order are fixed, torch
uses deterministic kernels without TF32, and score ties are broken by document id and
page.

## Visual search

Page-image search (ColQwen2) reranks the text hits by how well each page image matches
the question. It is switched off in `config.toml` since the scan backlog run took the
GPU down. Turning it back on needs a re-ingest so that the page vectors are built.

## Source layout

    bin/archive              entry point
    config.toml              server settings
    claims_archive/
      cli.py                 command line
      config.py              settings and defaults
      components.py          model-backed components built from settings
      gpu.py                 torch setup shared by the model adapters
      ingest/                PDF access, text layers, OCR pool, page images, pipeline
      layout/                words, runs, reading order
      tables/                table detection, grid extraction, HTML, export command
      chunk.py               retrieval passages
      embed.py               dense embeddings
      bm25.py                BM25 index
      index.py               on-disk index
      retrieve.py            hybrid page retrieval
      rerank.py              page-image reranking
      visual/                ColQwen2 encoder and vector store
      answer/                prompts, answering model, value normalisation, citations
    tests/                   unit and end-to-end tests
    tools/                   scripts the audit team runs against the service

## Tests

    cd /app && python3 -m unittest discover -s tests -t .

The tests use small stand-ins for the models (`tests/stubs.py`) and build their PDFs
on the fly (`tests/pdfwriter.py`), so they need neither a GPU nor the model files.
