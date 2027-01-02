Build an independent validator for C2PA Content Credentials 2.5, in `/app/validator/`.

Our newsroom system checks the Content Credentials of every JPEG and PNG it ingests, and our products are moving to
C2PA 2.5. We need a second validator that shares no code with any existing C2PA implementation, so that its mistakes
cannot coincide with those of the validator we already run. Conformance work depends on exact results: a missing
status code, an extra one, or one attached to the wrong box, manifest or category is a defect.

Read `/app/docs/REQUEST.md` first. It describes the deliverable, the environment and the scope, and points to:

- `/app/spec/`: the C2PA 2.5 specification and the crJSON 2.5 format;
- `/app/docs/OUTPUT.md`: the report format, how status entries, manifest states and the asset verdict are defined;
- `/app/docs/TRUST.md`: the trust configuration file and the validation time;
- `/app/docs/ERRATA.md`: how this deployment reads the places where 2.5 is ambiguous (it takes precedence over the
  specification; it is the agreed policy of this deployment, which our production validator follows too);
- `/app/docs/FORMATS.md`: the JUMBF, JPEG APP11 and PNG `caBX` layouts;
- `/app/examples/`: example assets with trust files and the exact expected reports.

The deliverable:

- `/app/validator/build.sh`, run once from a fresh copy of the folder (its working directory), offline, within 10
  minutes, by an unprivileged user. When it begins with `#!` it is executed directly, so its interpreter line decides
  how it runs; otherwise it is run with `/bin/bash`. Afterwards the folder belongs to root and is read-only.
- `/app/validator/bin/c2pav`, started once per asset by its absolute path (the folder is then somewhere other than
  `/app/validator`), as `<folder>/bin/c2pav ASSET --trust TRUST_JSON --now 2027-01-15T00:00:00Z`, by a different
  unprivileged user, from an unrelated working directory that holds only the asset and the trust file. It prints one
  JSON report on standard output and always exits with status 0, within 30 seconds and 2 GB of virtual memory per
  asset. Only `HOME` and `TMPDIR` (that per-asset directory) are for writing, and up to three assets run at once.

The validator is your own code, written in Python 3.12 or C. No C2PA, CBOR, COSE or JUMBF package is available. For
DER, X.509, CMS, RFC 3161 and OCSP you may use the standard library, `cryptography` and the OpenSSL 3 library; no
other package may be added (production allows only those for its supply-chain audit). It runs offline, reads only the
asset, the trust file and its own folder, and starts no other program.
