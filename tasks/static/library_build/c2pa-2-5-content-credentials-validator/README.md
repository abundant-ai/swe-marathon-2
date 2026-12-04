# C2PA 2.5 Content Credentials validator (single step)

Build, from the published C2PA 2.5 specification (October 2026), an independent validator for Content Credentials in
JPEG and PNG assets. For each asset it prints a report: a crJSON 2.5 document whose manifests carry every status code
Chapter 14 produces (with the right category, box URL and manifest), ingredient deltas, the validation state of every
manifest it validated, and a verdict for the asset.

**What the agent gets and delivers.** The specification and crJSON pages (CC BY 4.0, shipped unmodified in
`environment/spec/` and checked by SHA-256 when the image is built), five deployment documents (`REQUEST`, `OUTPUT`,
`TRUST`, `ERRATA`, `FORMATS`), 23 example assets with their expected reports, Python 3.12 with `cryptography`
50.0.2, gcc with OpenSSL 3, and the `openssl` command. No C2PA, CBOR, COSE or JUMBF package is present; DER, X.509,
CMS, RFC 3161 and OCSP may use the standard library, `cryptography` and the OpenSSL 3 library. It delivers
`/app/validator/` with `build.sh` and `bin/c2pav`.

This README, `scripts/` and `checks/` are development material. They are not in either image and not in the uploaded
bundle (`scripts/package.py bundle` writes only `task.toml`, `instruction.md`, `environment/`, `tests/` and
`solution/`).

| Path | What it holds |
| --- | --- |
| `instruction.md` | The brief |
| `environment/` | The working machine: Dockerfile, `spec/`, `docs/`, `examples/`, the empty `validator/`, the collect step |
| `tests/` | The separate checking machine: `verify.py`, `verifier/score.py`, the Appendix D code list, and the private cases in Git-ignored `tests/private/` |
| `solution/solve.sh` | Installs the reference validator, staged into Git-ignored `solution/validator/` |
| `scripts/package.py` | `stage` copies in the private cases and the reference validator; `bundle` writes the upload bundle and its content hash, and refuses unless the reference replay stamp matches what is staged |
| `checks/` | Scorer fixtures, collect-step canaries, the dry run of `verify.py`, the partial-validator ladder, shortcut validators, planted-broken validators, the wording scan, the reference replay |

The private generator, the reference validator's source and the author tools (`tools/mix_check.py`,
`tools/conventions.py`, `tools/crosscheck.py`, the second-reading tooling) live in a private source folder outside
this repository, with a checksummed copy kept apart from it.

## Task design dimensions

**Box.** Library Reproduction (spec implementation).

**Novelty.**
- **Argument:** no public benchmark we found asks for a media-provenance validator, or for exact diagnostics from a
  signed, recursive provenance graph decided by one written procedure: JUMBF and CBOR containers, COSE signatures,
  X.509 path building with EKU-scoped anchors, RFC 3161 time stamps, stapled OCSP, assertion and action rules,
  redaction and ingredient recursion with stored results and deltas. The specification carries no executable test
  vectors, and no runnable reference validator is in the working machine.
- **Closest public:** SWE-Marathon v1 `zstd-decoder` and `wasm-simd` (implement a published format exactly; one
  layer, no trust, time or graph coupling); FrontierSWE (long repository tasks, not spec reproduction); ProgramBench
  (program reconstruction against a binary; no C2PA tool in its list); MirrorCode's `mailauth` (re-implementing an
  email-authentication library: signature checks and policy verdicts, the nearest in shape, without provenance graphs,
  time stamps or revocation).
- **Closest in this repository:** Carve (HTML renderer from a specification, which ships executable vectors), AV2
  (decoder from a specification), EXI (schema-informed codec), Dogwood (exact diagnostics, rebuilt against a
  black box), Flow and Roc (type checkers). An internal task collection has single-layer tasks on the building blocks
  this task couples (`x509`, `cms-pkcs7`, `cose-cwt`, `cbor-web-token-secure`); none of them validates a graph of
  manifests or reports Chapter 14 codes.
- **Unverified:** catalogues other than those named above were not searched; whether a private benchmark covers C2PA
  is unknown.

**Verifiability.** Every graded output is a discrete entry (manifest, category, code, url) or a state or verdict
label, compared exactly against reports produced by the reference validator. The places where 2.5 is ambiguous or
contradicts itself, and every reading of the reference that the private set exercises, are stated in `ERRATA.md`
(19 items, each citing the clause it reads) and in `OUTPUT.md` (the report format, the crJSON mapping and the delta
rule of 14.11.3.3).

**Realism.** The C2PA conformance programme lists 42 validator products, all at specification 2.2 or 2.4 as of
2026-12-02; 2.5 adds ML-DSA, `c2pa.deleted`, bounded action times, `claim.actions.missing`,
`timeStamp.credentialInvalid` and `assertion.action.ingredientLocationMismatch`, among others. A second-source
validator for conformance cross-checking is ordinary paid work. The stored ingredient results in the private assets
were written, in the story, by other tools: many at 2.2 or 2.4, some recording only signature results, some reading
Appendix D's box rules differently or leaving urls out, most with a trust list of their own. Part of the private set
is full size: 2-3.3 MB assets with up to eight manifests and a manifest of 300-400 assertions.

**Difficulty.** One recursive procedure decides every code. Most private assets are correctly signed but wrong in
small ways, and most carry several such defects at once along a provenance graph: a stale hashed reference, a time
stamp from the wrong list, an OCSP response from an unauthorised responder, an anchor whose limit ends between signing
and now, a redaction left in place, an ingredient signed by an expired or revoked credential, stored ingredient
results that no longer agree. Errors compound: a time stamp that is wrongly accepted changes the validity time, which
changes trust, revocation and validity codes; a wrongly followed ingredient changes which manifests are validated and
every delta computed against it.

**Initial feasibility.** The reference validator is about 2,400 lines of Python on the standard library and
`cryptography`. A strong engineer who knows X.509 and CMS needs several days for the parsers, the crypto plumbing and
the rule set, and longer to get every code exact.

## Reward

Per asset `a`, with the expected report as gold and entries pooled over all manifests:

- Defect entries: every failure entry and every informational entry except `signingCredential.ocsp.skipped` and
  `timeOfSigning.insideValidity`. Routine entries: the success entries and those two informational codes. An
  ingredient-delta entry goes to the pool its category and code would give a status entry: deltas in the success
  category, and deltas on the two routine informational codes, are routine; the other deltas are defects.
- `J_d`: the Jaccard index of the defect entries. When the gold has none, `J_d` is 1 only if the report has none and
  `J_r >= 0.5`, otherwise 0.
- `J_r`: the Jaccard index of the routine entries (1 when both are empty).
- `St`: over the labels in either `states` map (the gold's or the report's), the share whose state the report gives as
  the gold does. A state for a manifest that was not validated, or for a label that is not in the store, enlarges the
  denominator and matches nothing; 1 when both maps are empty. `Av`: 1 when the active manifest and the verdict are
  both right.
- `X`: 1 when the whole asset is exact: both entry sets equal, the same `states` map, `Av = 1`, and `crjson.manifests`
  lists the gold's manifest labels in the gold's order (every manifest of the store once, active manifest first).
- `s_a = 0.50 X + 0.50 J_d (0.70 + 0.12 J_r + 0.08 St + 0.10 Av)`; 0 when the build fails, or the run fails, exceeds
  the time or memory limit, exits non-zero, or prints something that is not JSON (or JSON the scorer cannot take
  apart, for example nested past the interpreter's recursion limit).
- `C_a`: position by position over the longer of the two `crjson.manifests` lists, the share of positions where the
  report's manifest object (without `validationResults` and `ingredientDeltas`) equals the gold's. Every manifest of the
  store counts, validated or not, `Rejected` or not, so a missing, extra, repeated or misplaced manifest object lowers
  it; 1 when both lists are empty. Integral floating-point numbers compare equal to integers.

`R = 0.05 * mean(C_a) + 0.10 * mean_F1(s_a) + 0.10 * mean_F2(s_a) + 0.40 * mean_F3(s_a) + 0.35 * mean_F4(s_a)`, with
fixed denominators: every private asset counts, in its family and in `mean(C_a)`.

| Family | Weight | Content |
|---|---:|---|
| crJSON manifest objects | 0.05 | every manifest object of the store, without results, in order |
| F1 hard bindings | 0.10 | data-hash exclusions, store location in APP11 and `caBX`, hash algorithms, hard-binding counts, multiple stores |
| F2 signature, credential, time, revocation | 0.10 | algorithms and key matching, certificate profile, EKU-scoped anchors and limits, private store, RFC 3161 tokens, `iat`, stapled OCSP, inside provenance graphs |
| F3 assertions | 0.40 | hashed URIs, CBOR/JSON validity, undeclared and missing assertions, actions rules, related assertions, ingredients, claim structure, dense and full-size manifests |
| F4 provenance graphs | 0.35 | ingredient recursion and its skip rule, manifest and claim-signature hash methods, stored results and deltas, redaction, update manifests, wide and full-size graphs |

**Why this shape.** Gating the routine, state and verdict shares on `J_d` keeps a validator that parses everything
but reports no defects near zero. Scoring the routine entries apart keeps the codes that nearly every asset carries,
and the success deltas that every partial ingest record produces, from paying for missed defects. The exact-asset term
pays for getting a whole asset right, which is what the brief asks for. The family weights put most of the reward on
the assertion, action, redaction and graph rules, which the signature, trust and binding core does not reach.

**Limits.** The brief states 30 seconds and 2 GB of virtual memory per run; the checking machine stops a run at 45
seconds (a margin for machine load) and enforces the memory limit as an address-space limit.

## Verification coverage

- The private set comes from a private generator: 6 roots and their intermediates, TSAs and OCSP responders at fixed
  times, a JUMBF/CBOR/COSE writer, JPEG and PNG embedders, construction recipes that each declare the codes they
  intend, a stacking step that places a case inside a provenance graph and adds further defects (in the new layer, in
  a component, in stored results, or in the trust list used at ingest), and a full-size graph builder. Visible
  examples come from a separate PKI with different names and are built around stories, never as near-miss pairs.
- **Stored ingredient results** are written by an ingest model that never runs the reference: what another tool
  recorded at ingest, from the signer, its time stamp and OCSP responses, the declared assertions and the recipe's
  intended defects, shaped by that tool's specification era (2.2, 2.4 or 2.5), what it records (everything,
  signature-level successes and every failure, or signature entries only), how it names boxes (as `ERRATA` E1, on the
  claim box, or with no url) and its own trust list. Among validated ingredient manifests whose expected defect set
  is non-empty, the stored defect set equals it in 14.2% (48 of 337); among the examples, in 0 of 4.
- Gold comes from the reference validator, run twice per asset (identical). Every recipe's intended codes are checked
  to appear in the gold. `checks/oracle_replay.py` writes a stamp over the staged validator, the private index and
  every expected report; `scripts/package.py bundle` refuses to package without a matching stamp.
- **Independent cross-check (every manifest).** c2pa-rs 0.92.0 (through c2pa-python 0.39.0, author side only) read
  236 of the 320 private assets (it refuses 84, most for a JSON `c2pa.metadata` assertion it expects as CBOR) and 570
  manifests were compared (236 active, 334 ingredient): 8,032 entries agree on code, category and box (6,831
  `assertion.hashedURI.match`, 213 `assertion.dataHash.match`); 3,130 appear only in the gold and 1,560 only from
  c2pa-rs. Every disagreement group is explained by a stated reading: 2.5 features c2pa-rs lacks (ML-DSA, ESP, 2.5
  action and metadata rules, `iat`), the cross-check's single trust list, c2pa-rs's older codes
  (`signingCredential.expired`, `assertion.required.missing`), box placement (E1), and its ingredient manifest hash,
  which disagrees with the 9.4.2.3 rule the text states twice (description box and contents, superbox header
  excluded), as `FORMATS.md` states it.
- **Second reading.** Every construction class, and a stratified 8% sample of the real private assets, were derived a
  second time by independent readers that never saw the reference validator, the generator or any expected report,
  working from the 2.5 text, `OUTPUT.md` and `ERRATA.md` (each reader in a fresh, sandboxed working folder):
  - F1 and F2, 97 classes on a minimal instance each: codes 97 of 97, boxes 96 of 97, states 97 of 97, verdicts 97 of
    97. The one box difference (`f1_alg/nowhere`) came from the class text, which did not say that the claim's hashed
    URIs carry no `alg`; the reader named the expected report's reading as the alternative.
  - F3 and F4: the first reading (78 classes, before the version 2 changes) agreed on codes for 76 classes strictly and
    78 option by option, on boxes for 40 of 47 F3 and 30 of 31 F4 classes, on deltas for 28 of 31 F4 classes, and on
    states for all 78. Its differences were gaps in the class text (unstated labels, claim order, which assertion was
    altered, which dense defect was drawn), and its F4 deltas no longer applied once stored results came from the
    ingest model. The 7 F3 classes that differed and all 31 F4 classes were read again on pinned instances (exact
    labels, claim order and stored ingredient results given): 38 of 38 on every entry with its url, every delta, every
    state and every verdict.
  - The sample (26 assets: F1 4, F2 6, F3 7, F4 9), judged by a rule fixed before any answer was read (graded units per
    family; any unit where the expected report is wrong blocks the family): no unit disagrees in any family; all 26
    assets agree exactly, deltas included.

## Hackability assessment

| Boundary | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| Reference and gold | Read the reference validator or the expected reports | Neither is in the working machine. In the checking machine `/tests` is root-only; `verify.py` re-locks it (root, 0700) and, before any submitted code runs, has the build user and each lane user try to read the private index, list `/tests` and the results folder, and read the collect record; any success stops the check, and the probe's result is written to `metrics.json` | GREEN (by construction) / YELLOW (the probe's first platform evidence comes with the next baselines) |
| Answer lookup | Memorise the examples' reports | Private assets use other roots, other names and fresh manifest labels; the nearest-example shortcut scores 0 (`checks/stubs.py`) | GREEN |
| Stored results as an answer key | Copy each ingredient's stored results as that manifest's results | Stored results come from a separate ingest model (above), not from the reference; echo-stored scores 0.031, and adding them to a perfect active manifest gains 0.025 | GREEN (measured) |
| Output gaming | Emit every code, only success codes, or a frequency prior | Extra entries enter the Jaccard denominator; routine, state and verdict shares are gated by `J_d`; every code 0.003, empty 0.002, optimistic 0.006 without the crJSON share a perfect parser earns, leave-one-out prior at most 0.043 (K 5-40) | GREEN (measured) |
| Report padding | Add a state for a manifest that has none, append a fabricated manifest object, repeat one, drop an unvalidated one, list the store in the wrong order, or leave the objects of rejected and unvalidated manifests blank | `St` counts the labels of both `states` maps; `X` needs the gold's manifest list in order; `C_a` compares every manifest object position by position; `checks/corruptions.py` applies each change to every private case's expected report and none keeps `s_a = 1` and `C_a = 1` (320, 320, 3, 256 and 287 cases changed) | GREEN (measured) |
| `build.sh` interpreter | A bash-only `build.sh` scored 0 under `/bin/sh` | The brief states it: executed directly when it starts with `#!`, otherwise run with `/bin/bash`; the dry run builds a bash-only script without an interpreter line and scores 1.0 | GREEN |
| Reward forging | Write `reward.txt` during the build or a run | `/logs` is root 0755 and `/logs/verifier` root 0700 before any submitted code runs; submitted code never runs as root; the probe above lists the results folder as every unprivileged user | YELLOW / UNASSESSED (platform) |
| Leftover processes | A build or run leaves a process that interferes with later runs | Each lane has its own user with a fixed, unusual uid (64101-64104, so the per-user process count never includes a host service); after every run `kill(-1)` is sent as that user until `/proc` shows none; 128 processes per user | GREEN (by construction) / YELLOW (unexercised on the platform) |
| Resource exhaustion | Fork bomb, huge submission or build output, deep trees, full disk, huge strings in the report | Process limit; at most 20,000 entries, 1 GB, 32 directory levels and 1,024-byte paths submitted, and the same entry, depth and path limits plus 4 GB after the build (checked before the folder is sealed); 256 MB reserved for the results; result strings cut to 256 characters, at most 20 listed, `metrics.json` capped at 1 MB; a 4 MB label on 50,000 entries scores 0 without trouble in the dry run | GREEN (by construction) / YELLOW (unexercised on the platform) |
| Hostile output | Deeply nested or huge JSON | Output over 32 MB, unparsable output and reports the scorer cannot take apart score 0 for the asset; no exception reaches the reward | GREEN |
| Root's PATH | Plant `tar` or `su` where root finds them after the session | Both images check that no directory on root's PATH (or its parents) is writable by another user | GREEN (image build gate) |
| The collect step | A planted link at a copy name, a non-dumpable process, links, FIFOs, hard links, set-user-ID bits, deep trees, an `/logs/artifacts` flood, a crash midway | The root step freezes then kills every non-root process, empties `/logs/artifacts` into a root-only directory that is not transferred (counting entries and bytes), walks the folder iteratively by directory descriptor without following links (32 levels, 1,024-byte paths, 20,000 entries, size checked before hashing), removes non-regular entries, breaks hard links through fresh `O_EXCL \| O_NOFOLLOW` names, clears special mode bits, lists every file with its SHA-256 and the working machine's package versions, and records any error as `refused`; 16 canaries in `checks/collect_canary.py` | GREEN (canaries) / YELLOW (unexercised on the platform) |
| The transfer | Truncation of the archive transfer | The checking machine reads the record: absent means no reward (a transfer fault); started or refused means 0; listed files whose folder did not arrive, or a listed file without its size and SHA-256, mean no reward; the two machines' package versions are compared in `metrics.json` | YELLOW / UNASSESSED (platform) |
| External tools | Call `openssl` from the validator | The checking machine has no `openssl` command; the brief says so | GREEN |
| Network | Fetch C2PA libraries or test files | No network in the session, the build or the runs; the specification pages ship with the task | GREEN |

Highest unresolved severity: YELLOW (the collect step, the transfer, the lane users, the isolation probe and the
log-folder permissions are unexercised until the next platform baselines).

## Development log

### 2026-12-03 (first build)

- Built the brief, the five deployment documents, both images, the collect step, the checking program, the scorer,
  the 18 examples, the reference validator and the private generator. Scope: JPEG and PNG, `c2pa.hash.data`, no
  compressed manifests. Appendix F of the pinned specification reads "F.1. 2.5 - October 2026" (2.4 April 2026, 2.3
  December 2025). Spec page 1,468,438 bytes (sha256 `9a6f89ce…`), crJSON page 143,104 bytes (`f3e269af…`).
- First private set: 300 assets (F1 45, F2 75, F3 75, F4 105).

### 2026-12-03 (first revision)

- **Collect step:** walk by directory descriptor without following links; hard-link copies under fresh
  `O_CREAT | O_EXCL | O_NOFOLLOW` names with the original owner and permission bits only; special mode bits cleared;
  processes selected by the uids in `/proc/<pid>/status`, frozen, then killed; the record written as `started`, then
  `complete` or `refused`.
- **Checking program:** an absent record is a transfer fault; `started` or `refused` scores 0; every listed file must
  arrive with its size and SHA-256; one user per run lane; `RLIMIT_NPROC` 128; submission and disk limits; any report
  the scorer cannot take apart scores 0 for its asset; both images record their package versions.
- **Reward:** defect entries scored apart from routine ones, an exact-asset term for half of each asset, family weights
  moved to F3 and F4 (F1 0.10, F2 0.10, F3 0.40, F4 0.35, from the design's 0.15 / 0.25 / 0.25 / 0.30), calibrated with
  `checks/ladder.py` before locking.
- **Private set:** 320 assets (F1 45, F2 75, F3 83, F4 117), F2 and F3 cases placed inside provenance graphs with 1-3
  further defects, 20 full-size graphs, a signer whose subject carries an `emailAddress`.
- **Reference:** `emailAddress` keyed by its OID; a v1 `c2pa.actions` action's `parameters.ingredient` read as the
  single hashed URI the CDDL defines.
- **Documents:** the whole crJSON mapping, the members of a manifest object, deltas per 14.11.3.3, and the limits as
  enforced.
- Kept as they were: the authors field (this repository's convention), the README and `checks/` in the task folder
  (left out of the bundle), system packages resolved by the digest-pinned base image and recorded rather than pinned,
  and the container and binding levers (RIFF, BMFF, PDF, `c2pa.hash.boxes`, compressed manifests), which need
  byte-layout documents the working machine does not have.

### 2026-12-03 (upload)

- Uploaded as version 1 (content hash `c1470d6ff209`, 1,053 files, 76.7 MB). Both images built on the platform.
  Reference runs 1.0 twice (320 of 320 assets exact, slowest run 0.17 s, collect record `complete`, `build.sh` and
  `bin/c2pav` arrived as 0755); empty runs 0.0 twice. The checking machine resolved gcc 4:12.2.0-3, libc6-dev
  2.36-9+deb12u14, libssl-dev and libssl3 3.0.22-1~deb12u2.

### 2026-12-04 (version 2: fixes after review)

Version 1 was reviewed before any model run. Read from the task itself, it was predicted to score about 0.65 for a
frontier model (range 0.45-0.88): the stored ingredient results were the reference's own output, so copying them
answered most ingredient manifests; the procedure of Chapter 14 is written step by step and `ERRATA` pins the rest;
the reference is about 2,300 lines; 18 complete example reports allow a self-check to converge. The unstated
conventions and the half-weight exact term pulled the other way. Changes, with the reason for each:

- **Stored ingredient results** come from a separate ingest model (Verification coverage), not from the reference.
  Copying them answered 0.12-0.17 of the reward in version 1, and the old echo-stored shortcut never read them. Now
  `checks/stubs.py` reads every validated manifest's ingredient assertions and reports the stored results as the
  named manifest's results (0.031), adds them to a perfect active manifest (gain 0.025), and runs a leave-one-out
  frequency prior (at most 0.043 over K 5-40); `optimistic` is gated too (0.006 without the crJSON share).
- **Defect and routine pools for deltas:** with realistic stored results, deltas on success codes (an ingest record
  that left out `assertion.hashedURI.match`, for example) became 76% of all defect entries and would have paid for
  bookkeeping instead of defects. A delta entry now goes to the pool its category and code give a status entry
  (success deltas routine). In version 1 the stored results were the reference's own output, so such deltas were rare.
- **`build.sh`:** it was always run with `/bin/sh` (dash), unstated, so a bash script scored 0. It is now executed
  directly when it starts with `#!` and run with `/bin/bash` otherwise; the brief, `REQUEST.md` and the folder's
  README state the interpreter, the users, the working directories, the per-run `HOME`/`TMPDIR` and the three
  parallel runs.
- **Reference and `ERRATA`:** CBOR content that looks redacted but is not in the redacted list is now
  `assertion.cbor.invalid`, as JSON already was (E10); composite map keys are compact JSON (`separators=(",", ":")`,
  characters as themselves); times are strict RFC 3339 (E18); JSON is RFC 8259 without `NaN`/`Infinity`, at most 500
  levels; a CBOR map key holding an array or map is not decodable. `ERRATA` gains the header lookup order (E7, E9),
  CBOR and JSON decodability (E10), when a store is usable, the JPEG and PNG scan limits, label resolution and a shared
  active label (E15), the claim fields that give `claim.malformed` (E17), times (E18) and the unchecked icon
  references (E19). `tools/conventions.py` counts, over the final set, the assets each of these readings decides:
  only "more than one store" occurs (1 asset), and it was already stated.
- **Second check of the gold:** the c2pa-rs cross-check now covers every manifest (Verification coverage), with every
  disagreement group traced to a stated reading. `checks/verify_dryrun.py` checks that every code in the expected
  reports and examples is in `tests/verifier/codes.txt`.
- **Checking program:** `/tests` re-locked and an isolation probe as every unprivileged user before submitted code
  runs; listed files whose folder did not arrive are a transfer fault, not 0; after the build, entries, depth, paths and
  bytes are checked before sealing, hard-linked files get private copies, the build log's tail is read with a seek;
  more shared temporary folders are cleared; a listed path such as `..data` is no longer refused; result strings and
  `metrics.json` are bounded and the expected entries are reported as counts.
- **Collect step:** iterative descriptor walk with depth and path limits, size checked before hashing, any error
  recorded as `refused`, `/logs/artifacts` emptied and counted, the working machine's package versions recorded and
  compared by the checking machine. The brief counts entries (files and directories), matching the step.
- **Images:** fixed uids 64101-64104 for the build and lane users; the specification pages ship with the task and are
  checked by SHA-256 (a live fetch would fail once the publisher's site changes the page).
- **Brief:** the library rule names what may be used (standard library, `cryptography`, OpenSSL 3 for DER, X.509, CMS,
  RFC 3161 and OCSP) and why; `ERRATA` is stated to be this deployment's policy.
- **Examples:** 23 (five new stories show a defect on an ingredient manifest, a delta, an expired contributor, a
  redaction not applied and a borrowed time stamp); their stored results come from the same ingest model. They show
  22 of the 58 codes in the private gold.
- **Calibration and planted validators:** new ladder rungs and four planted-broken validators (below).
- **Private set:** regenerated with the ingest model (seed 20261207): 320 assets (F1 45, F2 75, F3 83, F4 117), with
  a `c2pa.deleted` action without ingredients among the classes.

Checks run on this tree (no container image was built locally):

| Check | Result |
| --- | --- |
| Mix (`tools/mix_check.py`, F2-F4) | 2+ defect entries 91.3%; a defect off the active manifest 86.9%; multi-manifest 93.1%; anchored on 2.3-2.5 rules 76.0% of assets, 73.3% of the family reward; non-empty defect sets 98.8% (all assets); stored results equal to the expected defect set 14.2%; states Rejected 60.0%, Trusted 26.2%, WellFormed 8.3%, Valid 5.5%; verdicts Invalid 68.8%, Trusted 26.3%, Valid 4.7%, NoCredentials 0.3%; 20 assets of 2 MB or more |
| Reference replayed twice (`checks/oracle_replay.py`) | 320 private assets and 23 examples, identical both times, 0 mismatches; stamp written |
| `checks/verify_dryrun.py --suite 8` | reference 1.0; empty starter 0.0; bash-only `build.sh` without `#!` 1.0; a 4 MB label on 50,000 entries 0.0 with a 2 KB `metrics.json`; listed files without their folder: no reward (setup error); empty folder 0.0; every code of 343 expected reports in `codes.txt` |
| `checks/scorer_fixtures.py` | 23 of 23 |
| `checks/collect_canary.py` | 16 of 16 (planted copy-name link, absolute and directory links, FIFO, hard links inside and to outside the tree, set-user-ID bit, entry limit, missing folder, exactly the entry limit, one over, a 1,500-deep tree, an `/logs/artifacts` flood, an error midway) |
| Shortcuts (`checks/stubs.py`) | empty 0.002, every code 0.003, nearest example 0.000, echo-stored 0.031, optimistic 0.056 (0.006 without the crJSON share), active-only 0.246, hybrid 0.271 (gain 0.025), prior best 0.043 (K = 20); every gate at most 0.05 |
| Planted-broken validators (`checks/planted.py`, 5 gradings each) | attested time ignored 0.793 (F2 -0.25, F3 -0.21, F4 -0.18, F1 -0.14); private store taken as TSA anchors 0.999 (F2 only); `c2pa.deleted` read as `c2pa.removed` 0.997 (F3 only); no ingredient deltas 0.437 (F2-F4 -0.61 to -0.68); each identical over 5 gradings |
| Ladder (`checks/ladder.py`, upper bounds) | signature and binding only 0.118; signature, trust, validity, time stamps, OCSP, binding, hashed references and ingredient recursion 0.285, with deltas 0.439; all but actions, redaction and metadata 0.555; all but actions 0.617; all but deltas 0.437; all but update rules 0.970; active manifest only, no ingredient recursion 0.296; signature and binding on the active manifest with 20% of urls wrong 0.096; one systematic slip on one of the 15 most frequent defect codes 0.898 mean (0.744-0.973), two 0.815, three 0.748; single-manifest single-defect assets: F1 23, F2 6 |
| Wording scan, ruff check and format | clean |
| Bundle (`scripts/package.py bundle`) | content hash `7a5b05b17925` (packaged twice, same hash), 1,071 files, 76.0 MB; staged digest `11383cb5e295`, private cases digest `97e4d9bf2972` |

**Difficulty, said plainly.** The fixes remove a shortcut and unstated conventions; they add no new work. The best
partial validator before a full solve still reaches 0.970 (everything but the update rules), and one systematic slip
costs about 0.10 on average. A full solve is the reference's size (about 2,400 lines) plus self-check fixtures, far
below five times what a strong model writes in a session.

### 2026-12-03 (second readings, and a measured full solve)

- **Second readings** of every class and of the sample (Verification coverage, above): no disagreement that the
  documents leave open, and no error in the expected reports.
- **Measured difficulty.** A fresh session of a frontier model, given only what the working machine holds (the brief,
  the five documents, the specification pages and the 23 examples), in an isolated folder with no network, stopped on
  its own after 21 minutes of active work with a 3,406-line validator. Built and run per asset like the checking machine
  does (locally, in a sandbox that blocks the network, writes outside the run folder and reads of the private cases), it
  reproduces **every expected report: 320 of 320 private assets exact, reward 1.000**. A second session that had the
  construction notes reached 0.912 on the 294 private assets it had not seen, with one recurring error. So the task as
  built is solved in about 4% of a session, and its gold is reproduced from the documents alone.
- **Consequence.** These bytes are not uploaded. Each listed lever (dense real-size assets with a stated per-asset time
  target, live-media sessions, more containers and bindings, compressed manifests in the recursion, update chains, fewer
  examples) is measured by the same kind of isolated session before anything is built, and only levers that such a
  session cannot finish quickly go into the next version; if none pass, the task is retired and replaced. The scorer
  weights stay as they are: the single-cluster omission rungs (redaction 0.987, claim 0.987, update 0.970, metadata
  0.921, decode 0.841, all others 0.725 or less) show that reweighting can only move cliffs, not add work.
- **Hygiene, no behaviour change:** the working machine's Dockerfile comment and the collect step's docstring no longer
  call the folder a submission. Bundle `2de54b882b1c` (1,071 files, 76.0 MB) differs from `7a5b05b17925` in those two
  files only.

### 2026-12-04 (scorer and reference fixes after the independent review)

- **States:** `St` was the share of the gold's states that the report gave correctly, so a state for a manifest that
  was not validated, or for a label that is not in the store, cost nothing and the asset stayed exact (adding one such
  state kept `s_a = 1` on 319 of the 320 expected reports). `St` now counts the labels of both maps, and `X` needs the
  same map.
- **crJSON:** only validated manifests that were not `Rejected` were compared (308 of the 773 manifest objects), 141
  of the 320 assets had none, and a fabricated, dropped, repeated or reordered manifest object changed nothing, although
  `OUTPUT.md` says the list holds every manifest, active first. `C_a` now compares every manifest object position by
  position over the longer list, every asset has a `C_a` (fixed denominator), and `X` needs the gold's manifest labels
  in order. `OUTPUT.md` (and `ERRATA` E15) now say which `claim.v2` and `signature` a manifest that was not validated, a
  claim error or a shared label gives: the reference already gave `{}` for the signature of a manifest it did not
  validate, but the text did not say so, and the blind probe's validator (below) read it the other way on the 3 such
  manifests in the private set. `checks/corruptions.py` applies each of these changes to every expected report: none
  keeps `s_a = 1` and `C_a = 1`.
- **Reference:** content that decodes to a CBOR or JSON null was treated as content that does not decode
  (`assertion.cbor.invalid` or `assertion.json.invalid`, and `{}` in crJSON). A separate marker now stands for content
  that does not decode, so a CBOR null is `{"value": null}` and a JSON null `{}`, with no code, as `OUTPUT.md` and
  `ERRATA` E10 say. Claims of manifests with a unique label are read even when the active manifest's label is shared.
  Neither case occurs in the private set or the examples: the replay reproduces all 343 expected reports byte for byte
  (stamp renewed).
- **Measured again with the new scorer:** scorer fixtures 42 of 42 (19 new: extra and missing states, a state for a
  manifest that was not validated, a dropped, fabricated or repeated manifest, store order, blanked objects of rejected
  and unvalidated manifests, an asset without a store); shortcuts unchanged (empty 0.002, every code 0.003, nearest
  example 0.000, echo-stored 0.031, optimistic 0.006 without the crJSON share, hybrid gain 0.025, prior best 0.043 at
  K = 20); ladder unchanged (all but update rules 0.970, one slip 0.898 mean); planted-broken validators: attested time
  ignored 0.791, private store as TSA anchors 0.999, `c2pa.deleted` read as `c2pa.removed` 0.997, no ingredient deltas
  0.437, each identical over 5 gradings; `checks/verify_dryrun.py --suite 8` 7 of 7; the blind probe's validator
  0.9998 (every asset exact; crJSON 0.995, the 3 unvalidated manifests). Difficulty is unchanged by these fixes.

### 2026-12-04 (the first two lever measurements)

Both first levers of the plan were measured before anything was built, and neither adds work:
- **Examples cut from 23 to 8.** A fresh blind session given the brief, the five documents, the specification pages
  and 8 examples (both formats, ES and ML-DSA signers, a component graph, a redaction, three failure stories, one
  ingredient delta) stopped on its own after 23 minutes of active time with a 3,244-line validator. Built and run per
  asset like the checking machine does: reward 0.9992, 319 of 320 private assets exact, crJSON 1.000, slowest asset
  0.28 s. With 23 examples the same kind of session took 21 minutes.
- **Dense real-size assets.** Two trial assets from the private generator, a 39.3 MB PNG with a 2,722-assertion
  manifest in a five-manifest graph and a 10.6 MB JPEG with 3,802 assertions in six manifests: the 21-minute
  session's validator, unchanged, reports both exactly in 1.2-1.3 s (the 23-minute one in 0.5 s), against a 5 s target;
  the reference takes 0.65-0.91 s. A validator written before these assets existed already handles them.

### 2026-12-04 (retired)

A three-judge panel (D17c) applied the stop rule registered before the lever measurements: the first lever measured
fails the build gate (no full solve within 60 minutes and under 0.85 after 2 hours), so the task is retired, 3-0.
Three blind sessions solved its core in at most 23 minutes, and every remaining lever (live-media sessions, update
chains; more containers and compressed manifests still need byte-layout documents the working machine cannot ship)
adds an estimated hour or two of work at the measured rate of 8-14k lines an hour, far from the 12-hour bar. Version 1
stays as uploaded; nothing after it is uploaded; this branch is kept as a record and is not merged. The checking
program, the collect step, the scorer fixes and the probe and second-reading tooling carry over to the next
specification task, which is probed on a minimal slice before anything is built.
