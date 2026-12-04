# An independent EXI codec for ISO 15118-20 charging stacks

## Who needs it

We build the communication stack of DC and AC chargers and sell it to charger makers and charge
point operators. From 1 January 2027 every new and renovated public charging point in the EU must
speak ISO 15118-20, and every message between the vehicle and the charger is an EXI stream: XML
encoded with grammars derived from the ISO schemas.

Today those messages are encoded and decoded by C codecs that a generator produces from the ISO
schemas. The generators are still being corrected in exactly the places where EXI is subtle, so
we cannot take their output on trust. We need a second codec, written independently from the W3C
Recommendation, that we can run next to the generated one on every message and that agrees with
the Recommendation to the bit.

We also need it for the schemas no generator covers: our own diagnostics and fleet telemetry
schemas, vehicle makers' extension schemas, battery data schemas, and ISO 15118-20 types extended
through `xsi:type`. Those schemas use far more of XML Schema than the ISO schemas do, so the codec
must handle XML Schema as a whole (see `SCOPE.md`), and every EXI option, not only the options the
ISO 15118-20 profile uses.

It has to run on our build hosts and bench rigs, which have no JVM and no XML Schema library, so
it must stand on its own.

## What to deliver

An executable `/app/exi`, with its source under `/app`, that takes exactly these two commands:

```
/app/exi encode --schemas LIST --options OPTIONS IN OUT
/app/exi decode --schemas LIST --options OPTIONS IN OUT
```

- `LIST` is either the word `none` (no schema: the built-in grammars are used) or the path of a
  text file listing schema documents, one path per line. A relative path in it is relative to the
  directory of the list file. The grammars come from every global declaration in the listed
  documents and in every document they import or include, as section 8.5 of the Recommendation
  describes.
- `OPTIONS` is the path of a JSON file of EXI options (`FORMATS.md`, section 1).
- `encode` reads the XML document `IN` and writes the EXI stream to `OUT`. When strict
  interpretation is on and the document cannot be represented, it writes the error report of
  `FORMATS.md` section 5 to `OUT` instead and exits with status 3.
- `decode` reads the EXI stream `IN` and writes its events to `OUT` as JSON lines (`FORMATS.md`,
  section 4).
- On success the exit status is 0.
- Write `OUT` as a regular file owned by the user running the codec, with no symbolic link
  and exactly one hard link.

Each run is on its own: the codec reads the schemas and builds its grammars in every run. It runs
with no network, as an unprivileged user, in a fresh directory holding its inputs (a schema list
may also name schema documents elsewhere on the machine), with `/app` read-only; whatever a run
leaves anywhere else is removed before the next one starts.

## Limits

- Each run of `/app/exi` must finish within 30 seconds for schema sets of up to 200 type
  definitions and inputs of up to 256 KiB, and within 120 seconds for schema sets of up to 1,600
  type definitions and inputs of up to 2 MiB, with one processor core and a 1.5 GiB
  (1,610,612,736-byte) address-space limit shared by the whole run. A run
  that does not finish within its limit is ended, and its output is not used.
- Each run uses one process with at most 64 threads, including its initial thread. Creating
  child processes is unavailable. Each output or scratch file
  must be at most 64 MiB (67,108,864 bytes).
- Use only what is installed here: Python 3.12 with its standard library, Rust with its standard
  library (there is no crate registry), and gcc or clang with their standard libraries.
- The codec must be your own work. No JVM, no third-party EXI implementation, no code produced by
  an EXI codec generator, and no XML Schema library may be used or included. A delivery that holds
  a JVM, a Java archive or class file, or code of a third-party EXI implementation or of a
  generator's output anywhere under `/app` is not accepted.
- Keep `/app/exi` runnable: it must run as it is left, without building, installing or downloading
  anything when it runs.
- The delivered tree keeps regular files, directories and safe symbolic links with UTF-8 names;
  pipes, sockets, device files and other special entries are not kept. Keep `/app` within 500,000
  files, directories and symbolic links. Links that point outside `/app` are not kept. Remove build
  intermediates you no longer need (a Rust `target/` folder, for example) once `/app/exi` is built.

## What is here

- `/app/docs/`: the Recommendations and RFC 1951.
- `/app/schemas/iso15118-20/`: the ISO 15118-20 schemas (edition 1 and Amendment 1).
- `/app/examples/`: worked cases. Each folder holds `options.json`, a `schemas.txt` list when a
  schema is used, the input (`input.xml` or `input.exi`), and the expected output
  (`expected.exi`, `expected.jsonl` or `expected-error.json`).
- `/app/tools/xml2events.py`: `python3 /app/tools/xml2events.py OPTIONS IN.xml` prints the event
  list of a document, one event per line, in the order the error report counts them.
