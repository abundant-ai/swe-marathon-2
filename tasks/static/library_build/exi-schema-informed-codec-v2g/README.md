# EXI schema-informed codec for ISO 15118-20 stacks (single step)

Write an EXI 1.0 (Second Edition) codec with schema-informed grammars, exact to the bit, from the
W3C Recommendation alone, and install it as `/app/exi` (`encode` and `decode`). The requester is a
charger-stack vendor that needs an independent codec to cross-check the generated ISO 15118-20
codecs on every message and to handle vendor and vehicle-maker extension schemas, on hosts with no
JVM and no XML Schema library.

**What the agent gets.** The brief (`instruction.md`, `/app/REQUEST.md`, `/app/FORMATS.md`,
`/app/SCOPE.md`), the EXI, Canonical EXI, EXI Primer and XML Schema 1.0 Recommendations and RFC 1951
in `/app/docs`, the ISO 15118-20 schemas (edition 1 and Amendment 1, fetched at image build), two
hand-written vendor schemas, 24 worked cases with expected outputs and a runner, and
`xml2events.py`, which defines the event list. Toolchains: Python 3.12 (standard library), Rust (no
crates), gcc and clang. No JVM, no EXI library, no XML Schema library, no network.

**What it delivers.** `/app/exi encode|decode --schemas LIST|none --options OPTIONS IN OUT`, with
its source under `/app`.

The agent sees `instruction.md` and what `environment/` installs. The rest of this folder is the
reference solution, the grading image and their documentation.

| Path | What it holds |
| --- | --- |
| `instruction.md` | The brief |
| `environment/brief/` | `REQUEST.md`, `FORMATS.md`, `SCOPE.md`, installed in `/app` |
| `environment/docs/` | The Recommendations and RFC 1951 (W3C Document License and the RFC notice allow copying them unmodified) |
| `environment/examples/`, `environment/schemas/vendor/`, `environment/tools/` | The worked cases, the two vendor schemas, `xml2events.py` and `run_examples.py` |
| `environment/sysmaint/tree-sweep` | Root hook run before `/app` is copied: ends the user's processes, removes pipes, sockets, devices and links that point outside `/app`, rewrites absolute links into `/app` as relative ones, records file modes |
| `solution/` | The reference codec (`exicodec/`, Python standard library only) and `solve.sh` |
| `tests/` | The separate grading image: `verify.py`, `test.sh`, the Dockerfile and the ISO schema hashes; the private cases and the ISO schemas it bakes in live in `tests/private/`, which is not in this repository |
| `checks/dry_run.py` | The grader and the hook on hand-written fixtures |

## Task design dimensions

**Novelty.** No task in this repository or in SWE-Marathon v1 covers EXI or XML Schema. The closest
tasks are spec-to-implementation rebuilds; this one differs in that the spec is applied to schemas
the agent has never seen: the schema compiler (XML Schema component model to EXI grammars) is the
core, and the hidden schemas are generated privately. EXI implementations exist (EXIficient,
OpenEXI, EXIP, cbexigen output, recent Rust crates), so the algorithm is recallable; none is
available in the image, and 80% of the weight is on private schemas and option combinations, whose
expected bits cannot be recalled.

**Verifiability.** Every output is exact: bits for `encode`, events for `decode`, an event index and
kind for strict errors. Expected outputs are kept only where independent EXI implementations agree
(below). Partial credit is the share of events whose bits (or decoded objects) match before the
first difference, so it follows real progress through a message.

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
compression. One wrong production, sort order or width changes every later bit. 60% of the weight
(F3 35%, F4 25%) is on near-miss decisions and option combinations: which event a strict encoder
cannot represent and why (or that a near-miss document is still valid), the deviation productions a
non-strict encoder must choose, and the options that change channels, string-table eviction and
representations.

**Initial feasibility.** The reference codec in `solution/` (about 4,400 lines of Python) was written
from the Recommendation and reproduces every graded case. The Recommendation is complete and
algorithmic, so a full solution is feasible; the difficulty is in getting all of it exact.

## Families, weights and the reward

| Family | Cases | Weight | Content |
| --- | ---: | ---: | --- |
| F0 | 80 | 0.05 | Schema-less documents: built-in grammars and learning, string table, preservation options, byte alignment |
| F1 | 240 | 0.10 | ISO 15118-20 and Amendment 1 messages, strict and bit-packed (the V2G option set), about a quarter at real size, a tenth as fragments |
| F2 | 300 | 0.15 | Valid documents of private vendor-style schemas built to hit grammar corners, strict or not |
| F3 | 450 | 0.35 | Near-miss documents: one to three typed mutations (order, counts, duplicates, values, `xsi:type`, `xsi:nil`, foreign content). Half are strict encodes, split evenly between documents a strict encoder must reject (an error report) and documents that are still valid (bytes); 30% non-strict encodes (deviation productions); 20% decodes of those streams |
| F4 | 300 | 0.25 | One to five options together: lexical values, prefixes, comments and PIs, small `valueMaxLength` and `valuePartitionCapacity`, byte alignment, pre-compression and compression with small block sizes, `datatypeRepresentationMap`, fragments, strict, the options header |
| F5 | 90 | 0.05 | Canonical EXI: no cookie, the options document, compression as pre-compression, sorted representation maps, `schemaId` |
| F6 | 60 | 0.05 | Large schemas (300 to about 1,500 types) with the same construct mix as F2, and documents of 0.12 to 1.2 MB |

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
- Cases under 40 events (under 100 in F2, F3 and F4) score only when exact; cases of 2,000 events
  or more earn half of their partial credit.
- A missing, unreadable or oversized output scores 0, and so does a run that reaches its time
  limit (30 s or 120 s by size class, as `REQUEST.md` states), whatever it wrote before.
- The whole reward is 0 when the delivered tree holds a JVM, a Java archive or class file, code of
  a third-party EXI implementation (a Java package declaration, class-file paths inside a binary,
  or generated-codec identifiers on at least three lines that are not comments), or material from
  the private cases; or when the root hook could not finish preparing it (more than 500,000
  entries, its time limit, an entry it could not remove, processes of `dev` it could not end).

Implementation: `tests/verify.py` (`score_bits`, `score_channels`, `score_streams`,
`score_decode`, `score_error`, `credit`, `scan_file`); boundary behaviour is pinned by
`checks/dry_run.py`.

## The grading machine

- Separate image (`tests/Dockerfile`): Ubuntu 24.04 with its Python 3.12 (the agent image's base and
  interpreter, so a Rust or C binary built there runs here), the users `exi1` to `exi4`, the ISO
  schemas at `/opt/exi/iso15118-20` baked from the case store and checked against their SHA-256
  (only system packages are fetched), and the private cases under `/tests`, readable by root only.
- Artifacts: `/app` and the hook's record in `/var/lib/sysmaint/out`. A missing record is a fault of
  the set-up (no reward, exit status 2); a record that says the tree could not be prepared is a 0.
- Before any case: the output folder `/logs/verifier` is opened without following links, made
  root's, and cleared of `reward.txt`, `reward.json` and `metrics.json`; `/logs` and its folders
  are closed to other users; 64 MB of disk is set aside; the checker makes itself nearly the
  kernel's last out-of-memory choice (−999) and adopts orphaned processes; `/app` is made root's and
  read-only, execute bits are restored from the record, and the tree is scanned.
- Each case: a fresh 0700 folder owned by the lane's user holding only the case's inputs; root sets
  the limits (2 GB address space, 64 processes, 64 MB per file, no core), makes the run the kernel's
  first out-of-memory choice, drops to the lane user with no groups and no way to gain privileges,
  then runs `/app/exi`. The run is ended at its time limit, when the case filesystem has under 1 GB
  free, or when free memory falls under 512 MB and its user holds the most memory; then every
  process of the lane user is killed, orphans are reaped, and whatever the user left in any
  world-writable directory is removed. The output must be a regular file of the lane user with one
  link.
- Cases with the longest limits start first; no case starts unless it can reach its limit 900 s
  before the 14,400 s timeout (a case not started scores 0), so the outputs are always written. The
  worst case, every run at its limit, is about 12,750 s.
- `metrics.json` is written, then `reward.txt` last. Anything else that fails in the checker
  publishes no reward (exit status 2).

## How the expected outputs were made

- **Voters.** E: EXIficient built from source (`exificient-core` 736f35b8, `exificient-grammars`
  abcb2c89, `exificient` e7c2f007, Xerces 2.12.2), driven event by event through its body encoder,
  with `INCLUDE_INSIGNIFICANT_XSI_NIL` on and external DTDs never fetched. O: OpenEXI (Nagasena
  0000.0002.0062.0 with its schema compiler 0000.0002.0054.0, Apache-2.0), driven through SAX from
  the same XML input. A: the reference codec.
- **Schemas.** Every private schema set is compiled by O's schema compiler (Xerces with full schema
  checking) and regenerated when it reports any error, so every graded schema obeys Unique Particle
  Attribution and every derivation in it is valid, as `SCOPE.md` states.
- **Agreement, bytes.** A case is kept when E's and O's encodings both equal A's (with compression:
  the same header and the same inflated streams), or when one of E and O produced no outcome (a
  crash) and the other equals A. O's stream also counts as equal when A decodes it to the same
  events with the same values: O was written before the conventions of `FORMATS.md` §8 were fixed,
  so its bits may differ exactly where §8 settles a choice the Recommendation leaves open (a float's
  mantissa form, a local or a global string-table hit). An encode case is also kept when O equals A
  and E's encoding differs (E's documented deviations, below); E is never outvoted the other way:
  where E and A agree and O disagrees, the case is dropped.
- **Agreement, strict errors.** A and E fail at the same event, O fails in the SAX call whose events
  include it (or produced no outcome); or, for structural errors in encode cases, A and O fail there
  and E deviates. The kind is fixed by a swap test on E: the failing value is replaced by a valid
  value of the same representation and E is run again; the case is kept only when E then passes
  that event exactly when A calls the failure a value error. Structural failures carry no value to
  swap.
- **Decode cases** take A's stream (equal to E's) as input and A's decoding as the expected events.
  They always need E: E's decoder must give the same events with the same typed values (each value
  A renders is compared with the value object E returns: its type and its string form), and O's
  decoder, when it produces an outcome, the same events, names and attributes.
- **Re-check.** Every staged case was re-run through the final reference, which reproduced its
  expected output exactly.
- **Conventions.** Where the Recommendation leaves a choice, the brief states E's choice
  (`FORMATS.md` §8): canonical float form, positive zero decimals, fractional seconds only when not
  zero, local before global string-table hits, wildcard namespaces in listed order.
- **E's known deviations.** Encode cases where O and A agree and E differs are graded (above); the
  six causes found are:
  1. mixed content with `xs:all` (E does not use the Recommendation's loop grammar);
  2. the decimal lexical form `5.` (E rejects it);
  3. `xsi:type` with `Preserve.lexicalValues` (E requires prefixes; out of scope in `SCOPE.md`);
  4. a particle with `minOccurs ≥ 1` and `maxOccurs ≥ 3` followed by an optional unbounded
     particle, once the bound is reached (E still offers the bounded element);
  5. `xsi:nil` or `xsi:type` where only an `AT(*)` production could take it in strict mode (E uses
     the wildcard; EXI 8.5.4.4.1 forbids it);
  6. `datatypeRepresentationMap` on anonymous types (a NullPointerException in E) and stack
     overflows in Xerces on large occurrence bounds (no outcome from E).
- **Scope.** Self-contained elements and `Preserve.dtd` are out of scope in the brief. The time
  limits are 30 s and 120 s: the reference is pure Python, and its slowest runs are 4.5 s and 3.5 s
  on a recent laptop core. Canonical EXI is graded on documents whose values are already in
  canonical form (the voters implement the header rules and the value forms the brief states, not
  every rule of the Canonical EXI Recommendation).

## The case set

CASE_SET_TABLE

## Hackability assessment

| Attack | Boundary | Mitigation | Evidence | Residual |
| --- | --- | --- | --- | --- |
| Read the expected outputs | `/tests` in the separate grading image, mode 0700 root | Each run is a lane user with no access to `/tests`; cases are copied one at a time into a fresh 0700 folder | `tests/Dockerfile`; `verify.run_case` | 🟢 LOW |
| Fake the reward through `/logs` | The log folders, which may arrive writable by everyone | Before any run: `/logs` and its folders closed to other users, `reward.txt`, `reward.json` and `metrics.json` removed through a descriptor opened without following links; the outputs are created fresh (`O_EXCL`, no link followed) after the last case, the reward last | `verify.Outputs`, `verify.close_logs`; `checks/dry_run.py` (a planted `reward.json` and a planted link) | 🟢 LOW |
| Ship a third-party EXI implementation or a JVM | `/app` scan before any case runs | `.jar`/`.class` files, class-file magic, `libjvm`, Java package declarations of EXIficient and OpenEXI, their class-file paths inside binaries, generated-codec and EXIP identifiers on three or more code lines: reward 0, stated in `REQUEST.md` | `verify.scan_file`; `checks/dry_run.py` (comments and prose are not flagged) | 🟡 MEDIUM: a hand-translated port of a public codec would pass the scan; it is still the exact work the brief asks for, but recall of one helps on F0 and F1 |
| Recall public gold | Inputs | 80% of the weight is on private schemas and options; schema namespaces carry a 12-hex token, and any token found in `/app` scores 0 | `tokens.json`; `verify.scan_file` | 🟢 LOW |
| Fuzz a reference into an answer key | Image contents | No runnable EXI implementation exists in either image | Dockerfiles | 🟢 LOW |
| Infer the hidden distribution from the examples | `/app/examples` | 24 hand-written cases from separate sources, none of them a near-miss document or an error report; substitution groups, attribute wildcards, `all`, lists and unions, class subtraction, capacity eviction, multi-block compression, representation maps, deviation codes and large schemas are held back | `environment/examples/` | 🟡 MEDIUM: `SCOPE.md` names every construct, so the targets are known, not the mix |
| Stub outputs | Scoring | Header mismatch scores 0; short cases exact only (under 100 events in F2-F4); error reports where bytes are expected score 0; strict near-miss encodes are half valid documents | STUB_EVIDENCE | 🟢 LOW |
| Truncate the transfer of `/app` | Root hook before the copy | Pipes, sockets, devices, outward links and non-UTF-8 names removed; absolute links into `/app` rewritten as relative ones; a tree it cannot finish is recorded and scores 0; modes recorded and restored | `tree-sweep`; `checks/dry_run.py` (a small tree) | 🟡 UNASSESSED on the platform |
| Run past the limits, fill the disk or the memory | Runner | Time limit with process-group and user-wide kill; 2 GB address space, 64 processes, 64 MB per file; a run ended below 1 GB of free disk or 512 MB of free memory; 64 MB reserved for the outputs; the checker protected from the out-of-memory killer and the runs made its first choice; a global start deadline | `verify.run_case`, `verify.watch`, `verify.grade` | 🟢 LOW |
| End the grading without a reward | Checker | Hostile outputs (deep JSON, invalid UTF-8, oversized files) score 0 for their case; only faults of the checking machine end it without a reward | `checks/dry_run.py` (hostile outputs, the lane loop) | 🟢 LOW |

Highest unresolved severity: 🟡 MEDIUM (recall of public codecs on the ISO and schema-less
families; the generator's construct list is public through `SCOPE.md`).

## Development log

### 2026-12-03

- Reference codec written from the Recommendation; EXIficient driven event by event as a voter.
  Hand-made regression sets agree byte for byte: 27 schema-less cases (every alignment,
  compression, the options header, fragments, capacity), 49 and 54 schema-informed cases
  (derivation, substitution groups, `all`, wildcards, mixed content, nillable, unions, lists,
  patterns with class subtraction, bounded integers at 4,096 and 4,097 values, strict errors).
- EXIficient's conventions stated in `FORMATS.md` §8; its deviations listed above. Bounded
  repetition is normalised through a shared exit, which keeps the subset construction small for
  `maxOccurs` up to 2,048 and gives the same grammars.
- Private generator (schemas aimed at the corners, instances, near-miss mutations, option
  sampling), the case builder, the worked examples from hand-written inputs, the grading image, the
  collection hook, the brief and the scoring dry run.

### 2026-12-04

- Grading machine: each run now starts from a root trampoline that sets the limits, makes the run
  the kernel's first out-of-memory choice, drops to the lane user with no groups and no way to gain
  privileges, then runs `/app/exi` (no `prlimit`, `setpriv` or `pkill` is needed). A run at its
  limit scores 0. Disk and memory are watched during each run; whatever a run leaves in any
  world-writable directory is removed. The output folder is opened without following links and
  cleared of every output name before any run; `/logs` and its folders are closed to other users;
  the reward is written last, from root, after the last case. A global start deadline keeps the
  outputs inside the timeout. Hostile outputs score 0 for their case instead of ending the grading.
  The hook's record is required; the ISO schemas are baked into the grading image from the case
  store, so the image fetches only system packages.
- Root hook renamed (`/usr/local/lib/sysmaint/tree-sweep`). Absolute links into `/app` are
  rewritten as relative links instead of removed; entries with non-UTF-8 names are removed with
  everything under them; `dev`'s processes are ended with `kill(-1)` from a child that became
  `dev`; anything that keeps the walk from finishing is recorded and scores 0.
- The scan of `/app` matches code, not prose: Java package declarations, class-file paths inside
  binaries, generated-codec identifiers on three or more non-comment lines. Files over 200 MB are
  noted, not scored 0. The rule is stated in `REQUEST.md`.
- Weights: F0 0.05, F1 0.10, F2 0.15, F3 0.35, F4 0.25, F5 0.05, F6 0.05. Cases under 100 events
  in F2, F3 and F4 count only when exact (40 elsewhere).
- Worked cases: 24, none of them a near-miss document or an error report.
- The case set was rebuilt with OpenEXI as a third voter (rules above), with every private schema
  set checked by Xerces full schema checking (about a quarter of generated sets violated Unique
  Particle Attribution, against what `SCOPE.md` states, and were regenerated), with F3's strict
  encodes split evenly between still-valid documents and error reports, with F6 using the same
  construct mix as F2, and with every decode case checked against E's typed values.
- Design notes. (1) The checker's own out-of-memory score is −999, not −1000: a run inherits the
  checker's score until it sets its own, and a run must never be unkillable. (2) A tree the hook
  could not finish scores 0 rather than ending without a reward: the cause is the delivered tree,
  and an outcome without a reward would let a delivery end its own grading. A missing record is a
  fault of the set-up and ends without a reward. (3) `/logs/verifier` is made 0755, not 0700: no
  other user can write to it either way, and its outputs must stay readable after the check.
