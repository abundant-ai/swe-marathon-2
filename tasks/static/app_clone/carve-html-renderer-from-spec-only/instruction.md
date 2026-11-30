# Implement the `carve` HTML renderer from its specification

## Goal

Our pages are written in Carve, a markup language that started from Djot, and were rendered by the
`carve` command of carve-rs 0.1.14, the Rust implementation of the Carve 0.1.14 specification. Our
build now runs offline, so we need a renderer of our own, written from the specification and
documentation, that turns every page, slips and odd nesting included, into exactly the HTML
carve-rs produced: byte for byte, since our cache and archive key each page by its HTML's checksum. You have up to
12 hours to build and test the renderer.

## Context

- `/app/spec` holds the specification and `/app/docs` the documentation's pages, our only admitted
  references. Where they disagree, the specification is right; where carve-rs's output and the
  specification's would differ, the specification governs.
- carve-rs (builds and source), the other Carve engines (with the JavaScript, PHP, Ruby and
  WebAssembly runtimes they run on) and the rest of upstream's repositories may not be brought in.
- Python 3.12, Go, Rust (`rustc` and `cargo`) and gcc are installed here, each with its standard
  library and nothing more; where your renderer will run there is Python 3.12 and the same C library,
  but no compiler. There is no network.
- `/app/handover.md` says how our build installs `/app/rebuild` and runs `carve`, with every limit.

## What to deliver

An executable `/app/rebuild/carve`, with all it needs at run time inside `/app/rebuild` apart from
Python 3.12.

- `carve [--safe] [--html] [FILE]` renders FILE, or standard input when FILE is missing or `-`, and
  exits 0; options may come before or after FILE. It writes the HTML exactly as the specification
  serializes it, then one newline (an empty document gives just the newline): what carve-rs
  0.1.14's `carve` writes, wherever the two agree. Input is read as UTF-8 and normalized as PART 0
  says.
- As carve-rs with no options: HTML (not static), heading sections and smart typography on, raw
  `=html` passed through, core language only (no extension, symbol map, mention or tag links).
  `--safe` escapes raw `=html` and keeps include directives as text; `--html` is the default.
- carve-rs exits 2 with nothing on standard output when FILE cannot be read (missing or a
  directory), when there is more than one FILE, and for an argument starting with `-` that it does
  not know, `--` included; yours may answer every such argument but `--safe`, `--html` and `-` so.
  Standard error is yours.
- Out of scope: include directives (`{{ path }}`; our pages have none), the other commands (`fmt`,
  `lint`, `flatten`, `region`, `merge`, `trace`, `migrate`), outputs but HTML (Markdown, plain text,
  ANSI, canonical Carve, the AST as JSON), the importers, other options (static mode, extensions,
  profiles, symbols, typography modes, sections off), `--help` and `--version`.

## Completion

Done when, for every page we render and each command line above, your `carve` writes exactly what
carve-rs 0.1.14's `carve` wrote (the specification's HTML where the two would differ) and exits
with the same status. We move nothing over until it renders 60 pages exactly, each to HTML of its
own (empty pages aside); after that, each page rendered exactly is one we can move over, so keep
`/app/rebuild/carve` runnable at all times.
