# Request: an independent C2PA 2.5 validator

## Background

Our newsroom content system checks Content Credentials (C2PA manifests) on every image it ingests, and we are
preparing our products for C2PA 2.5 conformance. The production stack runs on platforms where the Rust SDK is not an
option, and conformance staff want a second, independent validator alongside our production one: it must share no
code with any existing C2PA implementation, so that the two do not make the same mistakes.

You are building that validator. It reads one JPEG or PNG asset, locates its C2PA Manifest Store, validates it as the
C2PA Content Credentials 2.5 specification requires, and prints one JSON report describing every status code it
produced, the validation state of each manifest it validated, and a verdict for the asset.

Conformance work depends on the exact set of status codes: a missing code and an extra code are both defects, and so
is a code attached to the wrong box or the wrong manifest.

## What you have

- `/app/spec/C2PA_Specification.html`: C2PA Content Credentials 2.5 (October 2026). Chapter 14 (Validation),
  Chapter 13 (Trust Model), Chapter 12 (Cryptography), Chapter 16 (Standard Assertions), Appendix A (embedding) and
  Appendix D (status codes) are the parts this deployment relies on most.
- `/app/spec/crjson-format.html`: the crJSON 2.5 format, used for the report.
- `/app/docs/OUTPUT.md`: the report and what counts as a correct entry, state and verdict.
- `/app/docs/TRUST.md`: the trust configuration file and the validation time.
- `/app/docs/ERRATA.md`: how this deployment reads the places where 2.5 is ambiguous. Where ERRATA and the
  specification differ, ERRATA wins. It is the agreed policy of this deployment, which our production validator
  follows too.
- `/app/docs/FORMATS.md`: the byte layouts the specification takes from standards that are not included here
  (JUMBF boxes, JPEG APP11 packaging, the PNG chunk).
- `/app/examples/`: example assets with their trust files and the exact reports this deployment expects for them, and
  `check_report.py`, which checks that a report has the right shape (it does not judge the content).
- `/app/validator/`: where your validator goes (see below).
- Python 3.12 with `cryptography` 50.0.2 (X.509, OCSP parsing, ECDSA, RSA-PSS, Ed25519 and ML-DSA verification), gcc
  with the OpenSSL 3 headers and libraries, and the `openssl` command for making your own keys, certificates, time
  stamps and OCSP responses while you work. There is no network and no package index.

The validator is your own code, written in Python 3.12 or C. No C2PA, CBOR, COSE or JUMBF package is available. For
DER, X.509, CMS, RFC 3161 and OCSP you may use the standard library, `cryptography` and the OpenSSL 3 library; no
other package may be added (production allows only those for its supply-chain audit).

## What to deliver

Everything lives in `/app/validator/`:

- `build.sh`: run once, with no network, from a fresh copy of the folder at another path, which is its working
  directory. It runs as an unprivileged user whose `HOME` is an empty writable directory. When it begins with `#!` it
  is executed directly, so its interpreter line decides how it runs; otherwise it is run with `/bin/bash`. It may
  compile code, but it has at most 10 minutes and 8 GB of virtual memory. Afterwards the folder belongs to root and is
  read-only.
- `bin/c2pav`: the program. After `build.sh` it is started once per asset, by its absolute path, as

  ```
  <folder>/bin/c2pav ASSET --trust TRUST_JSON --now 2027-01-15T00:00:00Z
  ```

  and prints one JSON report on standard output (format in `OUTPUT.md`). Each run is made by an unprivileged user
  other than the one that ran `build.sh`, from a fresh working directory that holds only the asset and the trust
  file; `HOME` and `TMPDIR` point to that directory, and it is the only place meant for writing (anything a run leaves
  in `/tmp` is removed afterwards). Up to three assets are validated at the same time.

Rules for the program:

- It runs offline and reads only the asset, the trust file and its own folder.
- It must not start other programs. In particular, the machine it runs on has no `openssl` command; the OpenSSL
  library and Python's `cryptography` are available.
- It must always exit with status 0 and print a report (at most 32 MB), including for damaged or malformed assets.
- Assets are JPEG or PNG files up to 40 MB with at most 8 manifests in their store and at most 400 assertions in a
  manifest. Each run must finish within 30 seconds, with its virtual memory (address space) limited to 2 GB and at
  most 100 processes and threads.
- The folder must contain only regular files and directories (no symbolic links, FIFOs or device files): at most
  20,000 entries (files and directories) before and after `build.sh`, 1 GB of files in all (4 GB after `build.sh`),
  directories at most 32 levels deep counting the folder itself, and paths inside it of at most 1,024 bytes. The
  program must work when the folder has been copied to another path.

## Scope

Assets are JPEG (manifest store in APP11 segments) and PNG (manifest store in a `caBX` chunk). Manifests use
`c2pa.claim.v2` claims. Within that, the whole of Chapter 14 applies to the manifests a validator reaches:

- the claim and its signature, with every algorithm on the 2.5 allowed list, including ML-DSA;
- the signer's credential, the trust lists, the private credential store and EKU-based trust anchors;
- RFC 3161 time stamps (`sigTst2`, and `sigTst` where present);
- stapled OCSP responses (`rVals`);
- the claimed time of signing (`iat`);
- assertions, actions (including bounded action times, `c2pa.deleted` and related assertions), metadata on
  assertions, redaction, and ingredients;
- recursive validation of ingredient manifests with stored validation results and ingredient deltas;
- update manifests;
- the hard binding (`c2pa.hash.data`).

Keep it runnable at every point.
