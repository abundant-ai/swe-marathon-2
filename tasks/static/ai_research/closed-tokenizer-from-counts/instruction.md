We run an LLM gateway: we route our customers' requests to a third-party model vendor, enforce
their quotas, pack their context windows, place prompt-cache breakpoints, plan offline batch jobs
over millions of stored documents, and reconcile the vendor's invoices request by request. Some
customers run the gateway in air-gapped sites. All of that needs, for every request, the number of
input tokens the vendor will bill.

The vendor has moved its models to a new tokenizer, v2, and has not published it. What it gives
us is a count endpoint in a partner sandbox: send a request, get back one integer. Calling it per
request is too slow for batch planning, impossible in air-gapped sites, and the sandbox account
has a fixed quota. We need our own exact, offline v2 token counter.

## What you have

- `/app/vendor/COUNT-API.md`: the count endpoint at `http://127.0.0.1:8471` (request shape,
  limits, metering, errors). Its quota (1,500,000 units, where a call costs 24 units plus one unit
  per code point of request text) is all the access the vendor gives this project, and it never
  refills, so plan its use.
- `/app/vendor/V2-NOTES.md`: the vendor's short release note on v2.
- `/app/vendor/samples.jsonl`: 40 requests from the vendor's documentation with their v2 counts.
- `/app/v1/`: the vendor's published card for its previous tokenizer, v1, which is complete:
  `TOKENIZER-CARD.md`, the vocabulary `ranks.tsv` (50,000 entries) and `examples.jsonl` (300
  requests with their v1 counts).
- `/app/corpus/`: a sample of the kinds of text our traffic carries: `web/<language>.jsonl`
  (web pages in English and the twelve languages listed below, one JSON object per line with
  `url` and `text`) and `code/<language>.jsonl` (source files with `path` and `text`). None of
  these texts is itself a request we will check.
- `/app/ucd/`: the Unicode 16.0.0 character database files the vendor says v2 uses.
- `/app/ATTRIBUTION.txt`: sources and licences of the corpus and the Unicode files.
- Tools: Python 3.12 with the `regex` module, Rust 1.96 (standard library only), Go 1.27
  (standard library only), gcc and g++. There is no network and no package index, and no
  tokenizer library is installed.

## What to deliver

An executable `/app/counter/tokcount`, plus any data files it needs under `/app/counter/` (at
most 300 MB in total).

- It reads requests from standard input, one JSON object per line, in the endpoint's request
  shape: `{"system": optional string, "messages": [{"role": "user" | "assistant", "content":
  string}, ...]}`.
- It writes to standard output one non-negative integer per input line, in input order: the
  `input_tokens` value the count endpoint returns for that request.
- It runs offline and never calls the endpoint.
- It runs on a machine like this one (Debian bookworm, x86_64) that has Python 3.12 with `regex`,
  glibc and libstdc++, and nothing else installed. It is started from a copy of `/app/counter` in
  another directory, by another account, so it must find its data relative to its own location; it
  may write temporary files under `$TMPDIR`.
- It is run once for each batch of 250 requests (up to 2 MB of text in all). A run should finish
  within 60 seconds on one CPU core, using at most 2 GB of memory and 1 GB of temporary files. A
  run still going after 240 seconds, or using far more memory or disk than that, is stopped; the
  requests of that batch it has not answered by then count as missing.

Keep `/app/counter/tokcount` runnable at all times; we may pick it up at any point.

## Our traffic, and how the counter is signed off

Production requests are bigger than the endpoint accepts in one call: up to 40,000 code points,
8,000 tokens and 24 messages. v2 frames a request the same way at any size.

Our finance team signs the counter off on a sample of about 2,500 requests drawn from production
traffic. They come from sources kept apart from the files under `/app`, though common lines
such as imports, licence headers and frequent idioms recur. Each request earns:

- 1 if the counter's number equals the endpoint's count exactly;
- 1/4 if it is off by at most 0.5% of the true count, rounded down, but at least 1 token;
- 1/20 if it is off by at most 2% of the true count, rounded down, but at least 2 tokens;
- 1/50 if it is off by at most 5% of the true count, rounded down, but at least 3 tokens;
- 0 otherwise, or if its output line is missing or not a non-negative integer.

An estimate is not a counter: the team signs off nothing unless the counter matches the endpoint
exactly on at least 100 requests of the sample.

Requests fall into six kinds, weighted as follows:

| Kind | Weight | What it holds |
|---|---:|---|
| English prose | 8% | whole web pages and excerpts pasted by users, often after a short instruction, sometimes with a system prompt; paragraphs separated by single or blank lines |
| Twelve languages | 24% | the same for Russian, Arabic, Hindi, Bengali, Tamil, Thai, Georgian, Armenian, Amharic, Korean, Japanese and Vietnamese, in equal shares; long pastes can hold more than one page; Georgian pages sometimes set headings in Mtavruli capital letters |
| Source code | 22% | Python, TypeScript, Go, Rust, Java, C, SQL and Bash in equal shares: whole files (sometimes several), top-level functions and classes, and single lines, with their real indentation, sometimes inside Markdown code fences, often after a short instruction |
| Numbers and tables | 16% | number-heavy web pages and documents such as CSV and TSV tables, JSON records, server logs, invoices and release lists: dates, timestamps, IP addresses, version strings, hex values, codes that join letters and digits, amounts in several local formats (`1,234,567.89`, `1.234.567,89`, `12,34,567`, groups split by no-break spaces), digits of other scripts (Arabic-Indic, Bengali, full-width) and currency signs and words of other scripts written against the digits |
| Chat text | 12% | chat messages in English or one of the twelve languages, some mixing in English: a sentence or two, or pasted chat threads of up to sixty lines, carrying emoji of every kind (skin tones, ZWJ sequences such as families and professions, flags, subdivision flags, keycaps, symbols with variation selectors), CR LF line ends, no-break spaces, doubled spaces, tabs, indented lines, trailing spaces and blank lines, and words in decomposed (NFD) form; up to three messages |
| Sessions | 18% | conversations of 3 to 24 messages that mix all of the above, usually with a system prompt; sometimes one side sends two messages in a row, and some messages begin or end with spaces, tabs or newlines |

Within each kind, requests are grouped by their true count: short (up to 64 tokens), medium (65
to 499) and long (500 to 8,000). A kind's credit is 20% the average over its short requests, 35%
over its medium ones and 45% over its long ones; for sessions, which have no short requests, 40%
medium and 60% long. The overall result is the weighted sum over the six kinds. Long requests
carry the largest share, and one wrong piece anywhere in a long request costs its exact credit.
