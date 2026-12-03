Build a complete EXI 1.0 (Second Edition) codec with schema-informed grammars, and install it as the executable `/app/exi` with its source under `/app`.

Read these files first. They are the whole request:

- `/app/REQUEST.md`: who needs the codec, what it must do, the two commands, and the limits it must work within.
- `/app/FORMATS.md`: the options file, the input conventions, the event list, the decoded event format, the error report, and the conventions for choices the Recommendation leaves open.
- `/app/SCOPE.md`: which XML Schema and EXI features the codec must handle.

Reference material:

- `/app/docs/`: the EXI Format 1.0 Second Edition and Canonical EXI Recommendations, the EXI Primer, XML Schema 1.0 Parts 1 and 2, and RFC 1951.
- `/app/schemas/iso15118-20/`: the ISO 15118-20 message schemas, including Amendment 1.
- `/app/examples/`: worked cases with their inputs and expected outputs. `python3 /app/tools/run_examples.py` runs `/app/exi` on each one and prints whether its output matches.
- `/app/tools/xml2events.py`: prints the event list an input document gives under an options file.

The codec must be your own code, written in Python 3.12 (standard library only), Rust (standard library only; no crates are available) or C/C++, using only what is installed here. No JVM, no EXI library and no XML Schema library may be used, and there is no network.

The output must be exact to the bit: the same bits the Recommendation's grammars and datatype representations give for the same events and options, under the conventions in `/app/FORMATS.md`.

`/app/exi` must run as it is left: it must not compile, install or download anything when it runs.
