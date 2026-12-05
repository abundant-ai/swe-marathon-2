We run an LLM gateway: we route our customers' requests to a third-party model vendor, enforce
their quotas, pack their context windows, place prompt-cache breakpoints, plan offline batch jobs
over millions of stored documents, and reconcile the vendor's invoices request by request. Some
customers run the gateway in air-gapped sites. All of that needs, for every request, the number of
input tokens the vendor will bill.

The vendor has moved its models to a new tokenizer, v2, and has not published it. What it gives
us is a count endpoint in a partner sandbox: send a request, get back one integer. Calling it per
request is too slow for batch planning, impossible in air-gapped sites, and the sandbox account
has a fixed quota. Our partner agreement lets us build an offline compatible counter for our own
use, and the sandbox counts are provided for exactly that. We need our own exact, offline v2 token
counter.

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
  `url` and `text`) and `code/<language>.jsonl` (source files with `path` and `text`).
- `/app/ucd/`: the Unicode 16.0.0 character database files the vendor says v2 uses.
- `/app/ATTRIBUTION.txt`: sources and licences of the corpus and the Unicode files;
  `/app/licenses/` holds the licence notices that come with the code releases.
- Tools: Python 3.12 with the `regex` module, Rust 1.96 (standard library only), Go 1.27
  (standard library only), gcc and g++. There is no network and no package index, and no
  tokenizer library is installed.

## What to deliver

An executable `/app/counter/tokcount`, plus any data files it needs under `/app/counter/` (at
most 300,000,000 bytes in total).

- It reads requests from standard input, one JSON object per line, in the endpoint's request
  shape: `{"system": optional string, "messages": [{"role": "user" | "assistant", "content":
  string}, ...]}`.
- It writes to standard output exactly one line per input line, in input order, holding only the
  `input_tokens` value the count endpoint returns for that request, in plain decimal digits (no
  sign, at most 12 digits; spaces or tabs around the number and CR LF line ends are fine), and at
  most 1,000,000,000 bytes of output in all. The last count's line may also end where the output
  ends, without a line end. Lines after the last count that hold only spaces, tabs or a CR are
  ignored; it prints nothing else after the line for the last request.
- It runs offline: the machine it runs on has no network and no count endpoint.
- It runs on a machine like this one (Debian bookworm, x86_64, 4 CPU cores) that has Python 3.12
  with `regex`, glibc, libstdc++ and the GCC runtime libraries, and nothing else installed. It is
  started by its full path from a copy of `/app/counter` in another directory, by another
  account, with a working directory that is not that copy, so it must find its data relative to
  its own location. The copy is read-only to it; it may write temporary files under `$TMPDIR`
  and in `/dev/shm`, and nowhere else.
- It is run once for each batch of 250 requests (at most 829,093 bytes of UTF-8 text in all,
  system prompts and message contents), as a fresh process. A run lasts until that process and
  every process it started have ended, with these limits: 240 seconds, counted from the moment
  `tokcount` itself starts; 3 GiB of memory, which is the resident memory of each of its
  processes (`VmRSS` in `/proc/<pid>/status`, so memory several processes share counts once in
  each of them, and pages of a file a process maps count while they are in its memory) added up,
  plus the space its files under `/dev/shm` take; 2 GiB of disk space for everything under
  `$TMPDIR` and its output together, in at most 100,000 files and directories (every name
  counted, the output's too); at most 512 processes and threads at once; and for each process at most 2 GiB of
  heap and private writable memory mappings (its data size limit) and at most 1 GiB in any one
  file. The kernel holds the last three (a call past them fails). The others are measured from
  its own processes and files alone, over and over while it runs (many times a second while it
  has few temporary files), and a run found past one of them is stopped then. Only what a run
  has printed by the time it is stopped (at the 240 seconds, or when it is found past a limit)
  is read, and of that only lines that end with a line end: a request it has not answered by
  then has no count, even if its line comes later.
  Within these limits, how long a run takes and what it uses do not matter.
- Everything under `/app/counter` must belong to your own account (a tree that holds entries of
  another account, at any depth, is not used; a hard link there to another account's file that
  also has a name outside `/app/counter` is dropped), and it is copied as regular files and
  directories, `/app/counter` itself included, and every name of a file with several names. In
  the copy, each file and directory has the read and execute permission its owner had here, for
  every account, and no write permission. A symbolic link whose path, followed by the kernel, leads to a file
  inside `/app/counter` becomes a copy of that file; a link to a file that is itself left out,
  every other link (one whose path leads outside, even to another name of a file inside, or one
  the kernel cannot follow), and any pipe, socket or device are dropped. Names must be UTF-8. A
  path more than 1,000 bytes long, or more than 64 levels deep below `/app/counter`, is left out
  with everything below it. A tree of more than 100,000 entries, or with more than 1,000 names
  of files that have another name (each counted wherever it is, inside what is left out too), or
  with more than 300,000,000 bytes of files (every name and every link copy counted) is not
  copied at all. What
  your account leaves elsewhere on the disk is removed when the copy needs the room; if that
  cannot be done in time, the counter is not copied.

Whatever `/app/counter` holds when the work ends is what we use, so keep `tokcount` runnable.

## Our traffic

Exact counts are what we need: a count that differs from the endpoint's, however slightly, is a
wrong count for us. Long requests and sessions matter most to us: we weigh our traffic by kind
(English prose 8%, twelve languages 24%, source code 22%, numbers and tables 16%, chat text 12%,
sessions 18%) and, within a kind, by length: short requests (up to 64 tokens) 15%, medium ones
(65 to 499) 30% and long ones (500 or more) 55%, sessions being medium (35%) or long (65%); within
a kind and length every request weighs the same. We already have v1, and with v2's framing it
counts some requests exactly by chance, mostly short ones; a counter is of use to us only beyond
that. One whose exact counts come to 3.5% of that weighted traffic or less, a little above where
v1 under any framing stops, is worth nothing to us; past that point every further exact count is
worth its weight. Production requests are bigger
than the endpoint accepts in one call: the largest run to 24,592 code points, 7,861 tokens and 24
messages. Each starts with a user message after the optional system prompt; `system`, when
present, is a string (never null); no text in a request is empty; and a CR appears only as part of
a CR LF line end. v2 frames a request the same way at any size, and it splits text into pieces
by one pass over the whole text, however long (no window and no fixed-size chunks), so long text
splits by the same rules as short. Requests run from a few tokens to several thousand, and long
ones are common; one wrong piece anywhere in a long request changes its count. Of our requests,
those with three or more messages have at least 65 tokens.

Requests reach us from many client apps, and every kind below arrives with their habits: some
send CR LF line ends, some send text in decomposed (NFD) form, some leave spaces or tabs at the end
of a message, some send a long paste, or an instruction and the material it is about, as several
user messages in a row, and some number their instructions with keycap emoji.

Requests fall into six kinds:

| Kind | What it holds |
|---|---|
| English prose | whole web pages and excerpts pasted by users, often after a short instruction, sometimes with a system prompt; paragraphs separated by single or blank lines |
| Twelve languages | the same for Russian, Arabic, Hindi, Bengali, Tamil, Thai, Georgian, Armenian, Amharic, Korean, Japanese and Vietnamese, in about equal shares; long pastes can hold more than one page; Georgian pages sometimes set headings in Mtavruli capital letters |
| Source code | Python, TypeScript, Go, Rust, Java, C, SQL and Bash in about equal shares: whole files (sometimes several), top-level functions and classes, and single lines, with their real indentation, sometimes inside Markdown code fences, often after a short instruction |
| Numbers and tables | number-heavy web pages and documents such as CSV and TSV tables, JSON records, server logs, invoices and release lists: dates, timestamps, IP addresses, version strings, hex values, codes that join letters and digits, amounts in several local formats (`1,234,567.89`, `1.234.567,89`, `12,34,567`, groups split by no-break spaces), digits of other scripts (Arabic-Indic, Bengali, full-width) and currency signs and words of other scripts written against the digits |
| Chat text | chat messages in English or one of the twelve languages, some mixing in English: a sentence or two, or pasted chat threads of up to sixty lines, carrying emoji of every kind (skin tones, ZWJ sequences such as families and professions, flags, subdivision flags, keycaps, symbols with variation selectors), CR LF line ends, no-break spaces, doubled spaces, tabs, indented lines, trailing spaces and blank lines, and words in decomposed (NFD) form; up to five messages |
| Sessions | conversations of 3 to 24 messages and at least 65 tokens that mix all of the above, usually with a system prompt; sometimes one side sends two messages in a row, and some messages begin or end with spaces, tabs or newlines, or hold nothing but those |
