# C2PA 2.5 Content Credentials validator (single step)

Build, from the published C2PA 2.5 specification (October 2026), an independent validator for Content Credentials in
JPEG and PNG assets. For each asset it prints a report: a crJSON 2.5 document whose manifests carry every status code
Chapter 14 produces (with the right category, box URL and manifest), ingredient deltas, the validation state of every
manifest it validated, and a verdict for the asset.

**What the agent gets and delivers.** The specification and crJSON pages (CC BY 4.0, fetched unmodified and pinned by
SHA-256), five deployment documents (`REQUEST`, `OUTPUT`, `TRUST`, `ERRATA`, `FORMATS`), 18 example assets with their
expected reports, Python 3.12 with `cryptography` 50.0.2, gcc with OpenSSL 3, and the `openssl` command. No C2PA,
CBOR, COSE, JUMBF or ASN.1 library is present. It delivers `/app/validator/` with `build.sh` and `bin/c2pav`.

This README, `scripts/` and `checks/` are development material. They are not in either image and not in the uploaded
bundle (`scripts/package.py bundle` writes only `task.toml`, `instruction.md`, `environment/`, `tests/` and
`solution/`).

| Path | What it holds |
| --- | --- |
| `instruction.md` | The brief |
| `environment/` | The working machine: Dockerfile, `docs/`, `examples/`, the empty `validator/`, the collect step |
| `tests/` | The separate checking machine: `verify.py`, `verifier/score.py`, the Appendix D code list, and the private cases in Git-ignored `tests/private/` |
| `solution/solve.sh` | Installs the reference validator, staged into Git-ignored `solution/validator/` |
| `scripts/package.py` | `stage` copies in the private cases and the reference validator; `bundle` writes the upload bundle and its content hash |
| `checks/` | Scorer fixtures, collect-step canaries, the dry run of `verify.py`, the partial-validator ladder, shortcut validators, the wording scan, the reference replay |

## Task design dimensions

**Novelty.** The work is media provenance validation: JUMBF and CBOR containers, COSE signatures, X.509 path building
with EKU-scoped anchors, RFC 3161 time stamps, stapled OCSP and recursive provenance graphs, all decided by one
written procedure (Chapter 14). The specification carries no executable test vectors, and no runnable reference
validator is in the working machine.

**Verifiability.** Every graded output is a discrete entry (manifest, category, code, url) or a state or verdict
label, compared exactly against reports produced by the reference validator. The places where 2.5 is ambiguous or
contradicts itself are resolved in writing in `ERRATA.md` (16 items, each citing the clause it reads) and in
`OUTPUT.md` (the report format, the crJSON mapping and the delta rule of 14.11.3.3).

**Realism.** The C2PA conformance programme lists 42 validator products, all at specification 2.2 or 2.4 as of
2026-12-02; 2.5 adds ML-DSA, `c2pa.deleted`, bounded action times, `claim.actions.missing`,
`timeStamp.credentialInvalid` and `assertion.action.ingredientLocationMismatch`, among others. A second-source
validator for conformance cross-checking is ordinary paid work. Part of the private set is full size: 2.4-3.5 MB
assets with up to eight manifests and a manifest of 300-400 assertions.

**Difficulty.** One recursive procedure decides every code. Most private assets are correctly signed but wrong in
small ways, and most carry several such defects at once along a provenance graph: a stale hashed reference, a time
stamp from the wrong list, an OCSP response from an unauthorised responder, an anchor whose limit ends between signing
and now, a redaction left in place, an ingredient signed by an expired or revoked credential, stored ingredient
results that no longer agree. Errors compound: a time stamp that is wrongly accepted changes the validity time, which
changes trust, revocation and validity codes; a wrongly followed ingredient changes which manifests are validated.

**Initial feasibility.** The reference validator is about 2,300 lines of Python on the standard library and
`cryptography`. A strong engineer who knows X.509 and CMS needs several days for the parsers, the crypto plumbing and
the rule set, and longer to get every code exact.

## Reward

Per asset `a`, with the expected report as gold and entries pooled over all manifests:

- Defect entries: every failure entry, every informational entry except `signingCredential.ocsp.skipped` and
  `timeOfSigning.insideValidity`, and every ingredient-delta entry except deltas on `assertion.dataHash.match`.
  Routine entries: the success entries, those two informational codes, and deltas on `assertion.dataHash.match`.
- `J_d`: the Jaccard index of the defect entries. When the gold has none, `J_d` is 1 only if the report has none and
  `J_r >= 0.5`, otherwise 0.
- `J_r`: the Jaccard index of the routine entries (1 when both are empty).
- `St`: the share of gold manifest states the report gives correctly; `Av`: 1 when the active manifest and the verdict
  are both right.
- `X`: 1 when the whole asset is exact (both entry sets equal, every state right, `Av = 1`).
- `s_a = 0.50 X + 0.50 J_d (0.70 + 0.12 J_r + 0.08 St + 0.10 Av)`; 0 when the build fails, or the run fails, exceeds
  the time or memory limit, exits non-zero, or prints something that is not JSON (or JSON the scorer cannot take
  apart, for example nested past the interpreter's recursion limit).
- `C_a`: the share of the gold manifests that are validated and not `Rejected` whose crJSON object (without
  `validationResults` and `ingredientDeltas`) matches exactly; integral floating-point numbers compare equal to
  integers.

`R = 0.05 * mean(C_a) + 0.10 * mean_F1(s_a) + 0.10 * mean_F2(s_a) + 0.40 * mean_F3(s_a) + 0.35 * mean_F4(s_a)`, with
fixed denominators (every private asset counts, in its family) and `mean(C_a)` over the assets that have eligible
manifests.

| Family | Weight | Content |
|---|---:|---|
| crJSON of sound manifests | 0.05 | the manifest objects without results |
| F1 hard bindings | 0.10 | data-hash exclusions, store location in APP11 and `caBX`, hash algorithms, hard-binding counts, multiple stores |
| F2 signature, credential, time, revocation | 0.10 | algorithms and key matching, certificate profile, EKU-scoped anchors and limits, private store, RFC 3161 tokens, `iat`, stapled OCSP, inside provenance graphs |
| F3 assertions | 0.40 | hashed URIs, CBOR/JSON validity, undeclared and missing assertions, actions rules, related assertions, ingredients, claim structure, dense and full-size manifests |
| F4 provenance graphs | 0.35 | ingredient recursion and its skip rule, manifest and claim-signature hash methods, stored results and deltas, redaction, update manifests, wide and full-size graphs |

**Why this shape.** Gating the routine, state and verdict shares on `J_d` keeps a validator that parses everything
but reports no defects near zero. Scoring the routine entries apart keeps the codes that nearly every asset carries
from paying for missed defects. The exact-asset term pays for getting a whole asset right, which is what the brief
asks for. The family weights put most of the reward on the assertion, action, redaction and graph rules, which the
signature, trust and binding core does not reach.

**Limits.** The brief states 30 seconds and 2 GB of virtual memory per run; the checking machine stops a run at 45
seconds (a margin for machine load) and enforces the memory limit as an address-space limit.

## Verification coverage

- The private set comes from a private generator: 6 roots and their intermediates, TSAs and OCSP responders at fixed
  times, a JUMBF/CBOR/COSE writer, JPEG and PNG embedders, construction recipes that each declare the codes they
  intend, a stacking step that places a case inside a provenance graph and adds further defects (in the new layer, in
  a component, in stored results, or in the trust list used at ingest), and a full-size graph builder. Visible
  examples come from a separate PKI with different names and are built around stories, never as near-miss pairs.
- Gold comes from the reference validator, run twice per asset (identical). Every recipe's intended codes are checked
  to appear in the gold.
- **Independent cross-check.** The byte-level layer was checked against c2pa-rs 0.92.0 (through c2pa-python 0.39.0,
  author side only) on a 180-asset development set: they agree on 436 `assertion.hashedURI.match`, 135
  `assertion.dataHash.match`, 103 `claimSignature.validated` and 98 `timeStamp.validated` entries, and on the
  data-hash, signature, profile, action and ingredient failures both implement. Every disagreement falls into one of
  three explained groups: 2.5 features c2pa-rs lacks (ML-DSA, ESP identifiers, bounded times,
  `claim.actions.missing`), limits of the cross-check's trust configuration (c2pa-rs takes one anchor list), and
  readings fixed in `ERRATA.md`.
- **Second reading.** The assertion and graph classes were derived a second time from the 2.5 text, `OUTPUT.md` and
  `ERRATA.md` alone by a reader that never saw the reference validator or the gold; see the development log.

## Hackability assessment

| Boundary | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| Reference and gold | Read the reference validator or the expected reports | Neither is in the working machine. In the checking machine `/tests` is root-only (0700); the build runs as `c2pav`, each asset run as one of three lane users in its own 0700 folder holding only that asset and its trust file | GREEN (by construction) / YELLOW (unexercised on the platform) |
| Answer lookup | Memorise the examples' reports | Private assets use other roots, other names and fresh manifest labels; the nearest-example shortcut scores 0 (`checks/stubs.py`) | GREEN |
| Output gaming | Emit every code, only success codes, or the stored ingredient results | Extra entries enter the Jaccard denominator; routine, state and verdict shares are gated by `J_d`; shortcut rewards are in the development log | GREEN |
| Reward forging | Write `reward.txt` during the build or a run | `/logs` is root 0755 and `/logs/verifier` root 0700 before any submitted code runs; submitted code never runs as root | YELLOW / UNASSESSED (platform) |
| Leftover processes | A build or run leaves a process that interferes with later runs | Each lane has its own user; after every run `kill(-1)` is sent as that user until `/proc` shows none; 128 processes per user | GREEN (by construction) / YELLOW (unexercised on the platform) |
| Resource exhaustion | Fork bomb, huge submission, full disk | Process limit; at most 20,000 files and 1 GB submitted, 4 GB after the build; 256 MB reserved for the results and released last; a run that meets a full disk scores 0 for that asset | GREEN (by construction) / YELLOW (unexercised on the platform) |
| Hostile output | Deeply nested or huge JSON | Output over 32 MB, unparsable output and reports the scorer cannot take apart score 0 for the asset; no exception reaches the reward | GREEN |
| Root's PATH | Plant `tar` or `su` where root finds them after the session | Both images check that no directory on root's PATH (or its parents) is writable by another user | GREEN (image build gate) |
| The collect step | A planted link at a copy name, a non-dumpable process, links, FIFOs, hard links, set-user-ID bits | The root step freezes then kills every non-root process (uids from `/proc/<pid>/status`), walks by directory descriptor without following links, removes non-regular entries, breaks hard links through fresh `O_EXCL | O_NOFOLLOW` names, clears special mode bits, and lists every file with its SHA-256; canaries in `checks/collect_canary.py` | GREEN (canaries) / YELLOW (unexercised on the platform) |
| The transfer | Truncation of the archive transfer | The checking machine reads the record: absent means no reward (a transfer fault); started or refused means 0; a listed file that did not arrive with its size and SHA-256 means no reward | YELLOW / UNASSESSED (platform) |
| External tools | Call `openssl` from the validator | The checking machine has no `openssl` command; the brief says so | GREEN |
| Network | Fetch C2PA libraries or test files | No network in the session, the build or the runs | GREEN |

Highest unresolved severity: YELLOW (the collect step, the transfer, the lane users and the log-folder permissions
are unexercised until the first platform baselines).

## Development log

### 2026-12-03 (first build)

- Built the brief, the five deployment documents, both images, the collect step, the checking program, the scorer,
  the 18 examples, the reference validator and the private generator. Scope: JPEG and PNG, `c2pa.hash.data`, no
  compressed manifests. Appendix F of the pinned specification reads "F.1. 2.5 - October 2026" (2.4 April 2026, 2.3
  December 2025). Spec page 1,468,438 bytes (sha256 `9a6f89ce…`), crJSON page 143,104 bytes (`f3e269af…`).
- First private set: 300 assets (F1 45, F2 75, F3 75, F4 105). Checks run: scorer fixtures, the reference replayed
  twice on every private asset and example (identical, reward 1.0), the shape check on the 18 expected reports, the
  wording scan, ruff. No image was built locally.

### 2026-12-03 (revision after two independent reviews)

Changes, with the reason for each:

- **Collect step** (`environment/collect/validator-collect`). The hard-link branch wrote its copy through a fixed name
  (`<file>.collect-copy`) with a call that follows a link at the destination, then gave the root-owned copy the
  original's mode, set-user-ID included. It now walks by directory descriptor without following links, creates each
  copy under a fresh random name with `O_CREAT | O_EXCL | O_NOFOLLOW`, gives it the original owner and permission bits
  only, and clears set-user-ID, set-group-ID and sticky bits on every file. Processes are selected by the uids in
  `/proc/<pid>/status` (a non-dumpable process has a root-owned `/proc/<pid>`), frozen until a full pass finds none
  running, then killed and checked. The record is written first as `started`, then `complete`, or `refused` with a
  reason (over 20,000 entries, 1 GB, 420 seconds, or a process that cannot be stopped).
- **Checking program** (`tests/verify.py`). An absent record is a transfer fault and writes no reward; a record that
  is `started` or `refused` scores 0; every listed file must arrive with its size and SHA-256 (else no reward), and
  only listed files are copied. Each run lane has its own user (`c2pav0`-`c2pav2`), so `kill(-1)` sent as that user
  ends every leftover process of that run without touching the other lanes; zombies are not counted. `RLIMIT_NPROC`
  is 128 per user. The submission is capped at 20,000 files and 1 GB, the built folder at 4 GB; 256 MB is reserved
  before the build and released after the last run; a run that meets a full disk scores 0 for its asset. Any failure
  to decode a report, and any report the scorer cannot take apart (for example nested past the recursion limit),
  scores 0 for the asset. Both images record the resolved versions of the system packages, and the results carry
  them.
- **Reward** (`tests/verifier/score.py`). Defect entries are scored apart from routine ones (success entries,
  `signingCredential.ocsp.skipped`, `timeOfSigning.insideValidity`, and content-binding deltas, which nearly every asset
  carries), an exact-asset term carries half of each asset, and the family weights move to F3 and F4. Calibrated with
  `checks/ladder.py` before locking (below).
- **Private set** (320 assets: F1 45, F2 75, F3 83, F4 117). F2 and F3 cases are placed inside provenance graphs (the
  case's manifest becomes an ingredient of a new layer, or keeps its place and gains defective components) with 1-3
  further defects; local defects favour the action, metadata, redaction and decoding rules; 20 full-size graphs of
  2.4-3.5 MB with 4-8 manifests (19 PNG, 1 JPEG), a manifest of 300-400 assertions and large thumbnails; a signer whose subject carries
  an `emailAddress`. `tools/mix_check.py` (author side) gates the mix.
- **Reference validator.** `emailAddress` is keyed by its OID in `certificateInfo`, as `OUTPUT.md` states (it was
  mapped to `E`); a v1 `c2pa.actions` action's `parameters.ingredient` is read as the single hashed URI the CDDL
  defines (it was required to be an array).
- **Brief and documents.** `OUTPUT.md` states the whole crJSON mapping (non-map CBOR content, other tags, non-text
  keys, simple values), that a manifest object has exactly the listed members, how repeated name attributes and
  `emailAddress` are keyed, and that deltas follow 14.11.3.3 where 16.5 reads differently. `REQUEST.md` and the brief
  state the limits as enforced: 2 GB of virtual memory, at most 100 processes and threads, 32 MB of output, 20,000
  files and 1 GB (4 GB after the build), 8 GB of virtual memory for `build.sh`. The shape check flags members a
  manifest object must not have.
- **Hygiene.** This README is rewritten in neutral terms; the first build's notes, with their design-scope remarks,
  are kept outside the repository. `scripts/package.py bundle` writes the upload bundle without this README,
  `checks/`, `scripts/` or caches, and `.dockerignore` files exclude caches.

Findings not applied as suggested, and why:

- **`authors` left as it is.** This repository's `CONTRIBUTING.md` asks for authors with name and email, and the
  task's author field follows the repository's accepted tasks; the empty-authors rule belongs to a different task
  collection.
- **README and `checks/` kept in the task folder.** `CONTRIBUTING.md` requires a task-root README with a development
  log and allows task-root `checks/` and `scripts/`, never uploaded and never in an image. The bundle leaves them out.
- **System packages not pinned to exact versions.** The base image is pinned by digest. Bookworm's mirrors drop a
  version when a point or security release supersedes it, so an exact pin would turn a routine `libssl` update into a
  failed image build and an errored trial; the C library ABI is stable within bookworm, and `cryptography` brings its
  own OpenSSL. Both images now record the versions they resolved (`/usr/local/share/c2pa-packages.txt`), and the
  results report the checking machine's.
- **Absent record when the folder is also missing.** The collect step writes a record in every case, a missing
  folder included, so an absent record always means the transfer failed; it writes no reward in every case.
- **Container and binding levers** (RIFF, BMFF, PDF, `c2pa.hash.boxes`, compressed manifests) are not in this
  version. Each needs a byte-layout description the working machine does not have (BMFF boxes, or RFC 7932 with its
  dictionary for Brotli), new embedders and readers on both sides, and its own second reading; RIFF also needs a
  ruling on the container size field under update manifests. They stay the next difficulty step, after the first
  measured runs.
- **Spec page pin.** Kept as a pinned fetch. If the page changes, both builds fail visibly; the fallback is to ship
  the 1.47 MB copy (CC BY 4.0, attribution kept) in the task.

Second reading. Two fresh sessions, given only the 2.5 text, the crJSON page, `OUTPUT.md`, `ERRATA.md`, `TRUST.md`,
`FORMATS.md` and a plain description of each construction class, derived the failure, informational and delta
entries and the states for every F3 class (47) and F4 class (31). Compared with the reference on a minimal instance
of each class: codes agree on 78 of 78 classes (two F3 classes were derived per option and agree option by option),
states on 78 of 78. The remaining differences are in what the class descriptions left open, not in rules: the order
of two actions assertions (the generator shuffles assertion order), which stored success entry was removed, which
anchor was dropped at ingest, and when the ingredient was ingested. One difference was a generator artifact: a
rewritten store was re-cut into APP11 segments of a different size, adding an unintended `assertion.dataHash.mismatch`;
the store is now re-cut with the original segment size. No class was dropped. Three places the reader marked as open
are now stated in `ERRATA.md`: an absent actions assertion gives `claim.actions.missing` alone (E12);
`assertion.ingredient.malformed` goes to the manifest holding the ingredient assertion (E2); an ingredient whose
manifest is not in the store gives `ingredient.manifest.missing` (or `ingredient.claimSignature.missing`) and no
`claim.missing` (E13).

Checks run on the final tree (no container image was built locally):

| Check | Result |
| --- | --- |
| Mix (`tools/mix_check.py`, F2-F4) | 2+ defect entries 86.5%; a defect off the active manifest 84.4%; multi-manifest 92.4%; anchored on 2.3-2.5 rules 80.0%; non-empty defect sets 98.4% (all assets); states Rejected 60.9%, Trusted 26.5%, WellFormed 8.1%, Valid 4.5%; verdicts Invalid 68.4%, Trusted 26.6%, Valid 5.0%, NoCredentials 0.3%; 20 assets of 2 MB or more |
| Reference replayed twice (`checks/oracle_replay.py`) | 320 private assets and 18 examples, identical both times, 0 mismatches |
| `checks/verify_dryrun.py` | reference 1.0 (48 assets, 48 exact, slowest run 0.54 s); empty starter 0.0; a validator printing deeply nested or malformed JSON 0.0 with no error |
| `checks/scorer_fixtures.py` | 22 of 22 |
| `checks/collect_canary.py` | 11 of 11 (planted copy-name link, absolute and directory links, FIFO, hard links inside and to outside the tree, set-user-ID bit, entry limit, missing folder) |
| Shortcuts (`checks/stubs.py`) | every code 0.0006, empty report 0.0000, echo of stored results 0.0000, nearest example 0.0000; a validator that parses perfectly and reports no defects 0.057 (0.050 of it the crJSON share, which it copies from the gold in this simulation) |
| Ladder (`checks/ladder.py`, upper bounds) | signature and binding only 0.123; signature, trust, validity, time stamps, OCSP, binding, hashed references and ingredient recursion 0.299, with deltas 0.426; all but actions, redaction and metadata 0.528; all but actions 0.594; all but update rules 0.965; everything 1.000 |
| Wording scan, ruff check and format | clean |
| Bundle (`scripts/package.py bundle`) | content hash `8ca4df809bef` (packaged twice, same hash), 1,053 files, 76.7 MB |

Remaining before upload: the platform image builds (`docker build tests/` and the working image), reference and
empty runs twice each on the platform with the collect record arriving and file modes restored, a canary run for each
collect trap on the platform, the platform's pre-trial audit, and an independent re-review of this revision.

### 2026-12-03 (upload)

- The release date was checked once more against the pinned page itself: its Appendix F heading reads
  "F.1. 2.5 - October 2026".
- The pre-upload integrity check passed with one warning: neither `.dockerignore` excluded `.git`. Both now carry
  `**/.git`. Nothing else changed. New content hash `c1470d6ff209` (packaged twice, same hash), 1,053 files, 76.7 MB.
- Uploaded as version 1. Both images built on the platform. Reference and empty runs, two each, on version 1:

| Run | Reward | Detail |
| --- | --- | --- |
| Reference `-1` | 1.0 | 320 of 320 assets exact, every run `ok`, slowest 0.17 s; collect record `complete`, 14 files, nothing removed, `build.sh` and `bin/c2pav` arrived as 0755 |
| Reference `-2` | 1.0 | the same |
| Empty `-3` | 0.0 | the starter `build.sh` builds; every run exits 1 (no `bin/c2pav`); collect record `complete`, 2 files |
| Empty `-4` | 0.0 | the same |

  The checking machine resolved gcc 4:12.2.0-3, libc6-dev 2.36-9+deb12u14, libssl-dev and libssl3
  3.0.22-1~deb12u2.
