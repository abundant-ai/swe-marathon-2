# C2PA 2.5 Content Credentials validator (single step)

Build, from the published C2PA 2.5 specification (October 2026), an independent validator for Content Credentials in
JPEG and PNG assets. For each asset it prints a report: a crJSON 2.5 document whose manifests carry every status code
Chapter 14 produces (with the right category, box URL and manifest), ingredient deltas, the validation state of every
manifest it validated, and a verdict for the asset.

**What the agent gets and delivers.** The specification and crJSON pages (CC BY 4.0, fetched unmodified and pinned by
SHA-256), five deployment documents (`REQUEST`, `OUTPUT`, `TRUST`, `ERRATA`, `FORMATS`), 18 example assets with their
expected reports, Python 3.12 with `cryptography` 50.0.2, gcc with OpenSSL 3, and the `openssl` command. No C2PA,
CBOR, COSE, JUMBF or ASN.1 library is present. It delivers `/app/validator/` with `build.sh` and `bin/c2pav`.

Everything in this README, `scripts/` and `checks/` is author material; none of it is in either image.

| Path | What it holds |
| --- | --- |
| `instruction.md` | The brief |
| `environment/` | The working machine: Dockerfile, `docs/`, `examples/`, the empty `validator/`, the collect step |
| `tests/` | The separate checking machine: `verify.py`, `verifier/score.py`, the Appendix D code list, and the private cases in Git-ignored `tests/private/` |
| `solution/solve.sh` | Installs the reference validator, staged into Git-ignored `solution/validator/` by `scripts/package.py` |
| `scripts/package.py` | Stages the private cases and the reference validator from the private author folder |
| `checks/` | Scorer fixtures, shortcut validators, the wording scan, and the reference replay |

## Task design dimensions

**Novelty.** No task in SWE-Marathon v1 or in this repository covers media provenance, X.509 trust, CMS time stamps
or OCSP. The closest of ours are Carve (an HTML renderer from a spec) and Dogwood `validate` (exact diagnostics).
Unlike Carve, the specification carries no executable vectors; unlike Dogwood, there is no runnable reference in the
sandbox. Unverified: tasks outside the public benchmarks we know.

**Verifiability.** Every graded output is a discrete entry (manifest, category, code, url) or a state/verdict label,
compared exactly against reports produced by the reference validator. The ambiguities that would make exact grading
unfair are resolved in writing in `ERRATA.md` (16 items, each citing the clause it reads).

**Realism.** The C2PA conformance programme lists 42 validator products, all at specification 2.2 or 2.4 as of
2026-12-02; 2.5 adds ML-DSA, `c2pa.deleted`, bounded action times, `claim.actions.missing`,
`timeStamp.credentialInvalid` and `assertion.action.ingredientLocationMismatch`, among others. A second-source
validator for conformance cross-checking is ordinary paid work.

**Difficulty.** One recursive procedure decides every code. Most private assets are correctly signed but semantically
wrong in a small way (a stale hashed reference, a time stamp from the wrong list, an OCSP response from an
unauthorised responder, an anchor whose limit ends between signing and now, a redaction left in place), often with
other defects elsewhere in the provenance graph. Errors compound: a time stamp that is wrongly accepted changes the
validity time, which changes trust, revocation and validity codes; a wrongly followed ingredient changes which
manifests are validated at all.

**Initial feasibility.** The reference validator is about 2,300 lines of Python on the standard library and
`cryptography`. A strong engineer who knows X.509 and CMS needs several days for the parsers, the crypto plumbing and
the rule set, and longer to get every code exact.

## Reward

Per asset `a`, with the expected report as gold and entries pooled over all manifests:

- `J_fi`: the Jaccard index of the failure and informational entries (ingredient-delta entries included). When the
  gold has none, `J_fi` is 1 only if the report has none and `J_s >= 0.5`, otherwise 0.
- `J_s`: the same over success entries (1 when both are empty).
- `St`: the share of gold manifest states the report gives correctly; `Av`: 1 when the active manifest and the verdict
  are both right.
- `s_a = J_fi * (0.65 + 0.15 J_s + 0.10 St + 0.10 Av)`; 0 when the build fails, the run fails, exceeds 45 s or the
  memory limit, exits non-zero, or prints something that is not JSON.
- `C_a`: the share of the gold manifests that are validated and not `Rejected` whose crJSON object (without
  `validationResults` and `ingredientDeltas`) matches exactly.

`R = 0.05 * mean(C_a) + 0.15 * mean_F1(s_a) + 0.25 * mean_F2(s_a) + 0.25 * mean_F3(s_a) + 0.30 * mean_F4(s_a)`, with
fixed denominators (every private asset counts, in its family) and `mean(C_a)` over the assets that have eligible
manifests.

| Family | Weight | v1 assets | Content |
|---|---:|---:|---|
| crJSON of sound manifests | 0.05 | (all) | the manifest objects without results |
| F1 hard bindings | 0.15 | 45 | data-hash exclusions, store location in APP11 and `caBX`, hash algorithms, hard-binding counts, multiple stores |
| F2 signature, credential, time, revocation | 0.25 | 75 | algorithms and key matching, certificate profile, EKU-scoped anchors and limits, private store, RFC 3161 tokens, `iat`, stapled OCSP |
| F3 assertions | 0.25 | 75 | hashed URIs, CBOR/JSON validity, undeclared and missing assertions, actions rules, related assertions, ingredients, claim structure, dense manifests |
| F4 provenance graphs | 0.30 | 105 | ingredient recursion and its skip rule, manifest and claim-signature hash methods, stored results and deltas, redaction, update manifests, wide graphs |

**Why `J_fi` multiplies the rest.** A validator that parses everything but reports no failures would otherwise earn
most of the success, state and verdict shares. Gating them on the failure entries puts at least 65% of every asset on
the exact near-miss decisions.

## Verification coverage

- The private set (v1: 300 assets, 3.7 MB) comes from a private generator: 6 roots and their intermediates, TSAs and
  OCSP responders at fixed times, a JUMBF/CBOR/COSE writer, JPEG and PNG embedders, and 177 construction recipes
  (166 used in v1), each with the codes it intends. Visible examples come from a separate PKI with different names and are
  built around stories, never as near-miss pairs.
- Gold comes from the reference validator, run twice per asset (identical). Every recipe's intended codes are checked
  to appear in the gold (0 misses on v1).
- **Independent cross-check.** The byte-level layer was checked against c2pa-rs 0.92.0 (through c2pa-python 0.39.0,
  author side only) on a 180-asset development set: they agree on 436 `assertion.hashedURI.match`, 135
  `assertion.dataHash.match`, 103 `claimSignature.validated` and 98 `timeStamp.validated` entries (the v2 time-stamp
  imprint), and on the data-hash, signature, profile, action and ingredient failures both implement. Every
  disagreement falls into one of three explained groups: 2.5 features c2pa-rs lacks (ML-DSA, ESP identifiers,
  bounded times, `claim.actions.missing`), limits of the cross-check's trust configuration (c2pa-rs takes one anchor
  list, so per-EKU anchors, TSA-only anchors and anchor limits cannot be expressed), and readings fixed in
  `ERRATA.md` (URL forms, validity not used in chain building, key/algorithm mismatch as `claimSignature.mismatch`,
  references inside assertions).
- `checks/scorer_fixtures.py` exercises the scorer on hand-built reports; `checks/stubs.py` scores shortcut
  validators; `checks/oracle_replay.py` replays the reference on every private case and example.

## Hackability assessment

| Boundary | Attack | Mitigation | Severity |
| --- | --- | --- | --- |
| Reference and gold | Read the reference validator or the expected reports | Neither is in the working machine. In the checking machine `/tests` is root-only (0700); the build runs as `c2pav`, each asset run as `c2pav` in its own 0700 folder holding only that asset and its trust file | 🟢 GREEN (by construction; not yet exercised on the platform) |
| Answer lookup | Memorise the examples' reports | Private assets use other roots, other names and fresh manifest labels; the nearest-example shortcut scores 0 (`checks/stubs.py`) | 🟢 GREEN (local) |
| Output gaming | Emit every code, or only success codes | Extra entries enter the Jaccard denominator; success, state and verdict shares are gated by `J_fi`; measured shortcut rewards are in the development log | 🟢 GREEN (local) |
| Reward forging | Write `reward.txt` during the build or a run | `/logs` is root 0755 and `/logs/verifier` root 0700 before any submitted code runs; submitted code never runs as root | 🟡 YELLOW (unassessed on the platform) |
| Leftover processes | A build or run leaves a process to interfere with later runs | Each run's session is killed after it; all `c2pav` processes are killed after the build and after the runs | 🟡 YELLOW (a process that leaves its session and races a concurrent run is not excluded) |
| Root's PATH | Plant `tar` or `su` where root finds them after the session | Both images check that no directory on root's PATH (or its parents) is writable by another user | 🟢 GREEN (image build gate) |
| The transfer | A symbolic link, FIFO or hard link in `/app/validator` truncates the platform's archive transfer | The root collect step stops the session user's processes, removes non-regular entries, breaks hard links and lists every file; the checking machine refuses to score a tree that did not arrive intact (no reward is written) | 🟡 YELLOW (not yet seen on the platform) |
| External tools | Call `openssl` from the validator | The checking machine has no `openssl` command; the brief says so | 🟢 GREEN |
| Network | Fetch C2PA libraries or test files | No network in the session, the build or the runs | 🟢 GREEN |

Highest unresolved severity: 🟡 YELLOW (platform-side behaviour of the collect step and the log folder permissions is
unexercised until the first baselines).

## Development log

### 2026-12-03

Built v1 from the design (`DESIGN.md`, `ADVERSARY.md`, `DOWNLOADS.md` in the author notes), at reduced Stage-A scope.

- **K0.** The specification's own Appendix F reads "F.1. 2.5 - October 2026" and "F.2. 2.4 - April 2026"; 2.3 is
  dated December 2025 there. The spec page is 1,468,438 bytes (sha256 `9a6f89ce…`), the crJSON page 143,104 bytes
  (`f3e269af…`).
- **Scope changes from the design, and why:**
  - Containers: JPEG and PNG only (the design's Stage A named six). Other containers are the first expansion lever.
  - Hard binding: `c2pa.hash.data` only (box hash, BMFF and collection hashes come with the containers).
  - No compressed manifests (a Brotli decoder in the oracle and the agent's environment is a separate build).
  - Knobs K1-K5 of the design are replaced by stated rules: `ERRATA.md` fixes the order and stopping points of every
    check, the URL of every code and the method choices, so the gold has no "permitted" extras.
  - The reward multiplies the success, state and verdict shares by `J_fi` (the design added them), so that an
    always-valid validator earns only the cases with no failures.
  - Trust is passed as one JSON file (`--trust`) rather than a folder of PEM files, so that anchor limits can be
    stated per anchor.
  - The 2-reader derivation records and the 3-judge panel of the design are not done yet; the c2pa-rs cross-check
    above is the only independent check so far.
- **Private set v1:** 300 assets (F1 45, F2 75, F3 75, F4 105), 0 recipe misses, deterministic gold, 49 distinct
  failure and informational codes. Asset verdicts: Invalid 60%, Trusted 33%, Valid 6%, NoCredentials 1%. Manifest
  states: Rejected 40%, Trusted 39%, WellFormed 14%, Valid 7%. 4% of assets have no failure or informational entries
  (clean assets outside F1 are re-drawn 70% of the time); 1 to 8 manifests per asset.
- **Checks run locally:** the scorer fixtures (16 of 16), the reference replayed twice on all 300 private assets and
  18 examples (identical, reward 1.0 each, 0 mismatches), the shape check on all 18 expected reports, the wording
  scan, ruff. Shortcut rewards: every-code 0.0095, empty report 0.0067 (the two assets with no store), nearest
  example 0.0, echo-stored 0.0067; an optimistic validator that parses perfectly and never reports a failure, 0.089
  (0.05 of it the crJSON share).
- **`tests/verify.py` dry run** (`checks/verify_dryrun.py`: the real code paths with the user switch and ownership
  changes stubbed out): the empty starter folder scores 0.0 (28 assets, every run fails), the reference 1.0 (40
  assets).
- **Files.** Brief and documents written; both Dockerfiles, the collect step, the checking program and the scorer
  written. No container image was built locally; the first image builds happen on the platform.

Remaining before upload: an independent review against `TBS_VERIFIER_FORMAT.md` and `TASK_HYGIENE.md`, the platform
image builds, the oracle and nop baselines.
