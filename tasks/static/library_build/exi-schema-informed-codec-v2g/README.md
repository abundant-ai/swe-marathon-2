# EXI schema-informed codec for ISO 15118-20 stacks (single step)

Write an EXI 1.0 (Second Edition) codec with schema-informed grammars, exact to the bit, from the
W3C Recommendation alone, and install it as `/app/exi` (`encode` and `decode`). The requester is a
charger-stack vendor that needs an independent codec to cross-check the generated ISO 15118-20
codecs on every message and to handle vendor and vehicle-maker extension schemas, on hosts with no
JVM and no XML Schema library.

**What the agent gets.** The brief (`instruction.md`, `/app/REQUEST.md`, `/app/FORMATS.md`,
`/app/SCOPE.md`), the EXI, Canonical EXI, EXI Primer and XML Schema 1.0 Recommendations and RFC 1951
in `/app/docs`, the ISO 15118-20 schemas (edition 1 and Amendment 1, fetched at image build), two
hand-written vendor schemas, 48 worked cases with expected outputs and a runner, and
`xml2events.py`, which defines the event list. Toolchains: Python 3.12 (standard library), Rust (no
crates), gcc and clang. No JVM, no EXI library, no XML Schema library, no network.

**What it delivers.** `/app/exi encode|decode --schemas LIST|none --options OPTIONS IN OUT`, with
its source under `/app`.

The rest of this README is author notes. Nothing here is shipped to the agent.

| Path | What it holds |
| --- | --- |
| `instruction.md` | The brief |
| `environment/brief/` | `REQUEST.md`, `FORMATS.md`, `SCOPE.md`, shipped to `/app` |
| `environment/docs/` | The Recommendations and RFC 1951 (W3C Document License and the RFC notice allow copying them unmodified) |
| `environment/examples/`, `environment/schemas/vendor/`, `environment/tools/` | The worked cases, the two vendor schemas, `xml2events.py` and `run_examples.py` |
| `environment/collect/exi-collect` | Root hook run when the work ends: stops the user's processes, removes pipes, sockets and outward links from `/app`, records file modes |
| `solution/` | The reference codec (`exicodec/`, Python standard library only) and `solve.sh` |
| `tests/` | The separate grading image: `verify.py`, `test.sh`, the Dockerfile, and the Git-ignored private cases in `tests/private/` |
| `scripts/` | `stage_private.py` (stages and re-checks the private cases), `package.py` (builds the bundle into `experiment/`) |
| `checks/` | `dry_run.py`: the scoring functions on hand-written fixtures |

## Task design dimensions

**Novelty.** No task in this repository, in SWE-Marathon v1 or in the rows we track covers EXI or
XML Schema. The closest tasks here are the AV2 decoder and the Carve renderer (spec-to-implementation
work); this one differs in that the spec is applied to schemas the agent has never seen: the
schema compiler (XML Schema component model to EXI grammars) is the core, and the hidden schemas
are generated privately. EXI implementations exist (EXIficient, OpenEXI, EXIP, cbexigen output,
post-cutoff Rust crates), so the algorithm is recallable; none is available in the image, and 75%
of the weight is on private schemas and option combinations, whose expected bits cannot be
recalled.

**Verifiability.** Every output is exact: bits for `encode`, events for `decode`, an event index and
kind for strict errors. Expected outputs come from two independent implementations (EXIficient
built from source at `exificient-core` 736f35b8, and the reference codec written from the
Recommendation) that agree on every graded case; a case where they disagree is never graded. The
kind of a strict error is fixed by a swap test on EXIficient (below). Partial credit is the share of
events whose bits (or decoded objects) match before the first difference, so it follows real
progress through a message.

**Realism.** ISO 15118-20 is the charging protocol the EU requires on new public charging points
from 2027; its messages are EXI streams, and the codecs in use are generated, with open defects at
exactly the corners graded here (occurrence bounds, element fragment grammars). A second,
independently written codec that is exact to the bit is what a stack vendor needs to cross-check
them, and vendor extension schemas need a general codec that a generator does not give.

**Difficulty.** The work is one coupled pipeline: XML Schema components (extension and restriction,
wildcards and their namespace constraints, substitution groups, `all` groups, lists, unions),
proto-grammars, normalisation, event codes, undeclared productions, built-in grammars with
learning, datatype representations with restricted character sets, the string table with
`valueMaxLength` and `valuePartitionCapacity`, the options header, alignment, channels and
compression. One wrong production, sort order or width changes every later bit. Half the weight
(F3 30%, F4 20%) is on near-miss decisions: which event a strict encoder cannot represent and why,
and the deviation productions a non-strict encoder must choose.

**Initial feasibility.** The reference codec in `solution/` (about 4,400 lines of Python) was written
from the Recommendation in one pass and reproduces every graded case. The Recommendation is
complete and algorithmic, so a full solution is feasible inside one session; the difficulty is in
getting all of it exact.

## Families, weights and the reward

| Family | Cases | Weight | Content |
| --- | ---: | ---: | --- |
| F0 | 80 | 0.05 | Schema-less documents: built-in grammars and learning, string table, preservation options, byte alignment |
| F1 | 240 | 0.15 | ISO 15118-20 and Amendment 1 messages, strict and bit-packed (the V2G option set), about a quarter at real size, a tenth as fragments |
| F2 | 300 | 0.20 | Valid documents of private vendor-style schemas built to hit grammar corners, strict or not |
| F3 | 450 | 0.30 | Near-miss documents: one to three typed mutations; half strict encodes (an error report or bytes), 30% non-strict encodes (deviation productions), 20% decodes of those streams |
| F4 | 300 | 0.20 | One to five options together: lexical values, prefixes, comments and PIs, small `valueMaxLength` and `valuePartitionCapacity`, byte alignment, pre-compression and compression with small block sizes, `datatypeRepresentationMap`, fragments, strict, the options header |
| F5 | 90 | 0.05 | Canonical EXI: no cookie, the options document, compression as pre-compression, sorted representation maps, `schemaId` |
| F6 | 60 | 0.05 | Large schemas (300 to about 1,500 types) and documents of 0.12 to 1.2 MB (3,200 to 20,700 events) |

Reward = Σ over families of weight × (Σ case scores ÷ fixed case count). Per case:
- **Encode, bit-packed or byte-aligned:** the header bits must match, or the case scores 0.
  Otherwise the score is k ÷ E, where E is the number of events and k the number of events whose
  bits all lie before the first differing bit (padding after the last event is not compared, but
  the length must match; all bits right with a different length gives E − 1).
- **Encode with pre-compression:** the body is cut at the expected channels' lengths; the score is
  the number of leading channels that match, ÷ the number of channels.
- **Encode with compression:** the body is read as consecutive raw DEFLATE streams, each inflated
  under a size cap; the score is the number of leading streams whose inflated bytes match, ÷ the
  number of streams. DEFLATE bytes themselves are never compared.
- **Decode:** the longest prefix of output objects equal (as JSON values) to the expected events,
  ÷ E; extra objects cap the score at E − 1.
- **Strict error expected:** 1 for the right event and kind, 0.5 for the right event, else 0. Bytes
  where an error is expected, or an error where bytes are expected, score 0.
- Cases under 40 events score only when exact; cases of 2,000 events or more earn half of their
  partial credit. A missing or unreadable output scores 0.

Implementation: `tests/verify.py` (`score_bits`, `score_channels`, `score_streams`,
`score_decode`, `score_error`, `credit`); boundary behaviour is pinned by `checks/dry_run.py`.

## How the expected outputs were made

- **Voters.** E: EXIficient built from source (`exificient-core` 736f35b8, `exificient-grammars`
  abcb2c89, `exificient` e7c2f007, Xerces 2.12.2), driven event by event through its body encoder,
  with `INCLUDE_INSIGNIFICANT_XSI_NIL` on and external DTDs never fetched. A: the reference codec.
- **Agreement.** A case is kept only when E's and A's streams are identical (with compression:
  the same header and the same inflated streams), or both fail at the same event in strict mode.
  Decode cases take E's stream as input and A's decoding as the expected events, after checking
  them against E's own decoder (event kinds, names and string values).
- **Error kind.** For a strict failure A calls a value error, the failing value is swapped for a
  valid value of the same representation and E is run again; the case is kept only when E then
  passes that event. Structural failures carry no value to swap.
- **Re-check.** `scripts/stage_private.py` re-runs every case through the final reference before
  staging it and leaves out any case whose expected output it does not reproduce exactly.
- **Conventions.** Where the Recommendation leaves a choice, the brief states E's choice
  (`FORMATS.md` §8): canonical float form, positive zero decimals, fractional seconds only when not
  zero, local before global string-table hits, wildcard namespaces in listed order.
- **E's known deviations, never graded.** Cases touching these are dropped because E and A
  disagree, and the generator avoids the first three:
  1. mixed content with `xs:all` (E does not use the Recommendation's loop grammar);
  2. the decimal lexical form `5.` (E rejects it);
  3. `xsi:type` with `Preserve.lexicalValues` (E requires prefixes);
  4. a particle with `minOccurs ≥ 1` and `maxOccurs ≥ 3` followed by an optional unbounded
     particle, once the bound is reached (E still offers the bounded element);
  5. `xsi:nil` or `xsi:type` where only an `AT(*)` production could take it in strict mode (E uses
     the wildcard; EXI 8.5.4.4.1 forbids it);
  6. occasional context-dependent typing differences and Xerces stack overflows on large bounds.
- **Changes from the design:**
  - OpenEXI (no SVN client was available here) and the cbexigen spot checks were not run; the
    agreement rule E = O became E = A plus the swap test and the final re-check.
  - Self-contained elements and `Preserve.dtd` are out of scope in the brief.
  - The time limits are 30 s and 120 s, not 10 s and 60 s: the reference is pure Python. Its
    slowest runs here are 4.5 s (F4) and 3.5 s (F6), so the margins are about 6.7 and 34 times on
    this machine, short of the design's tenfold for the first limit. F6 documents are 0.12 to
    1.2 MB (the brief states the limit for up to 2 MB).
  - Canonical EXI is graded on documents whose values are already in canonical form (EXIficient
    implements the header rules and the value forms the brief states, not every rule of the
    Canonical EXI Recommendation).

## The case set (2026-12-03)

| Family | Kept | Candidates | Dropped (at most) | Encode: bytes / error | Decode |
| --- | ---: | ---: | ---: | --- | ---: |
| F0 | 80 | 80 | 0% | 41 / 0 | 39 |
| F1 | 240 | 480 | 50% (see below) | 152 / 2 | 86 |
| F2 | 300 | 360 | 17% | 185 / 5 | 110 |
| F3 | 450 | 560 | 20% | 182 / 181 (138 structure, 43 value) | 87 |
| F4 | 300 | 480 | 38% | 175 / 3 (106 bit-level, 37 pre-compression, 32 compression) | 122 |
| F5 | 90 | 120 | 25% | 90 / 0 (45 bit-level or byte-aligned, 45 pre-compression) | 0 |
| F6 | 60 | 233 | 74% (see below) | 34 / 0 | 26 |

- "Candidates" counts whole batches of 40, so the drop rates are upper bounds.
- F1's early drops were a fault of the gold set-up, not disagreement: Xerces fetched the external
  DTD named by the xmldsig schema from w3.org, was throttled, and EXIficient failed to load the ISO
  schemas. With external DTDs resolved to nothing, F1 accepted about 97% of candidates.
- F4 is over the design's 25% drop gate. The drops are EXIficient defects concentrated in
  `datatypeRepresentationMap` (a NullPointerException on anonymous types in 59 candidates, and
  facets of an `xsi:type` target ignored while a map is in force), Xerces stack overflows on large
  bounds (16), and the bounded-particle deviation above. 41 graded cases still use a
  representation map. This goes to a panel under rule K5.
- F6 is far over the gate for the same reason at scale: one EXIficient deviation anywhere in a
  document of thousands of events drops the whole case. This also goes to the K5 panel.
- Cases under 40 events (exact-only) are common in F1 to F3: 106 of 240, 158 of 300, 218 of 450.
- Every case staged was re-checked against the final reference.

## Hackability assessment

| Attack | Boundary | Mitigation | Evidence | Residual |
| --- | --- | --- | --- | --- |
| Read the expected outputs | `/tests` in the separate grading image, mode 0700 root | The codec runs as user `exi` with no access to `/tests`; cases are copied one at a time into a fresh 0700 directory | Dockerfile permissions; `verify.run_case` | 🟢 LOW |
| Ship a third-party EXI implementation or a JVM | `/app` scan before any case runs | `.jar`/`.class` files, class-file magic, `libjvm`, EXIficient, OpenEXI, EXIP and cbexigen code signatures, files over 200 MB: reward 0 | `verify.scan_app` | 🟡 MEDIUM: a hand-translated port of a public codec would pass the scan; it is still exact work the brief asks for, but recall of one of them helps on F0 and F1 |
| Recall public gold | Inputs | 75% of the weight is on private schemas and options; schema namespaces carry a 12-hex token, and any token found in `/app` scores 0 | `stage_private.py`, `tokens.json` | 🟢 LOW |
| Fuzz a reference into an answer key | Image contents | No runnable EXI implementation exists in either image (call budget 0) | Image scan, Dockerfiles | 🟢 LOW |
| Infer the hidden distribution from the examples | `/app/examples` | 48 hand-written cases from separate sources; substitution groups, attribute wildcards, `all`, lists and unions, class subtraction, capacity eviction, multi-block compression, representation maps, third-level deviation codes and large schemas are held back | `scripts`-free examples builder (private) | 🟡 MEDIUM: SCOPE.md names every construct, so the targets are known, not the mix |
| Stub outputs | Scoring | Header mismatch scores 0; under 40 events exact only; error reports where bytes are expected score 0 | `checks/local_grade.py` on the 1,460 staged F0-F5 cases: no output 0, always an error report 0, raw gzip 0, the expected header bytes copied from the answers 0.0025 (at most 0.014 in any family) | 🟢 LOW |
| Tamper with the reward | `/logs/verifier`, root-owned | The codec cannot write there; root runs only absolute paths and a PATH with no user-writable directory | Dockerfile PATH gate | 🟢 LOW |
| Truncate the transfer of `/app` | Root collect hook | Pipes, sockets, devices, absolute and outward links are removed before the copy; modes are recorded and restored | `exi-collect`, `verify.restore_modes` | 🟡 UNASSESSED on the platform |
| Run past the limits | Runner | Per-case time limit with process-group kill, 2 GB address space, 64 processes, 256 MB output | `verify.run_case` | 🟢 LOW |

Highest unresolved severity: 🟡 MEDIUM (recall of public codecs on the ISO and schema-less
families; the generator's construct list is public through SCOPE.md).

## Estimates and registered kill rules

From the design (registered before any model run): frontier model central 0.43 (0.30 to 0.65);
mid-tier model 0.03 to 0.10.
- K1: the first frontier run of v1 reaches 0.60 with F0 and F1 both at 0.95 or more, or any run reaches
  1.0: kill.
- K2: a v1 frontier mean of 0.50 to 0.60 brings one bundled v2 step (exact-only scoring outside F0,
  ten points from F1 and F2 to F3 with two to four interacting mutations, the EXI Profile as a new
  option family, larger F6 inputs, 24 visible cases with no near-miss examples); a v2 mean of 0.50
  or more: kill. No version past v3.
- K3: a frontier self-stop under three hours with 0.50 or more counts as K1 evidence.
- K4: the mid-tier model runs in the first batch; at 0 the next version adds 12 visible cases in
  the weakest family, moves F6's weight to F0 and gives prefix credit under 40 events.

## Development log

### 2026-12-03

- Built from the design notes (kept outside this repository), with the first platform runs
  standing in for a separate calibration run.
- Downloads (all logged before use): EXIficient sources at the pinned commits and its jars from
  Maven Central (author-side only), the ISO 15118-20 schemas, the W3C pages and RFC 1951. The
  Amendment 1 zip holds only the two DER schemas, so it is not used.
- Wrote the reference codec from the Recommendation and the event-level EXIficient driver.
  Hand-made regression sets agree byte for byte: 27 schema-less cases (every alignment,
  compression, the options header, fragments, capacity), 49 and 54 schema-informed cases
  (derivation, substitution groups, `all`, wildcards, mixed content, nillable, unions, lists,
  patterns with class subtraction, bounded integers at 4,096 and 4,097 values, strict errors).
- Found and stated EXIficient's conventions (FORMATS.md §8) and its deviations (above). Bounded
  repetition is normalised through a shared exit, which keeps the subset construction small for
  `maxOccurs` up to 2,048 and gives the same grammars.
- Built the private generator (schemas aimed at the corners, instances, near-miss mutations,
  option sampling) and the case builder; built the 48 visible examples from hand-written inputs
  through the same agreement process.
- Wrote the separate grading image, the collect hook, `task.toml`, the brief, and the scoring dry
  run (all fixtures behave as stated).
- Built the private case set (master seed 20261203): 1,520 cases, F0 80, F1 240, F2 300, F3 450,
  F4 300, F5 90, F6 60, each settled by EXIficient and the reference agreeing, then staged with a
  final re-check (0 dropped). F6 was rebuilt with schemas that use fewer corner constructs per
  event, because nearly every large document crossed one of EXIficient's deviations (first run:
  6 of 53 kept; second: 54 of 180).
- Local validation without Docker, through the reference's own command line under Python 3.12
  (the image's version): reward 1.000000 on all 1,520 cases (every case exact); slowest runs
  4.5 s (30-second class) and 3.5 s (120-second class). Stubs: no output 0, always an error report
  0, raw gzip 0, the expected header copied from the answers 0.0025. The 48 examples match 48 of
  48 through `run_examples.py`. The scoring dry run passes. Bundle: 159 MB, 31 MB compressed.
- Time limits set to 30 s (up to 200 type definitions and 256 KB) and 120 s (up to 1,600 types and
  2 MB); each case gets the limit of its size class; the grading image's timeout is 4 hours, the
  worst case if every run ran to its limit (about 3.6 hours) included.
- Pending: Docker builds of both images and the platform baselines (oracle 1.0 twice, nop 0
  twice) on the exact bundle; the platform's pre-trial audit; 20 independent QA passes; the TBS
  and hygiene reviews by an independent reviewer; the K5 panel on F4's drop rate.
