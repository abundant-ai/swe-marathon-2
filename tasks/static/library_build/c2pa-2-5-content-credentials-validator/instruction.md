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
  specification);
- `/app/docs/FORMATS.md`: the JUMBF, JPEG APP11 and PNG `caBX` layouts;
- `/app/examples/`: example assets with trust files and the exact expected reports.

The deliverable:

- `/app/validator/build.sh`, run once from a fresh copy of the folder, offline, within 10 minutes;
- `/app/validator/bin/c2pav`, started once per asset as
  `validator/bin/c2pav ASSET --trust TRUST_JSON --now 2027-01-15T00:00:00Z`, which prints one JSON report on standard
  output and always exits with status 0, within 30 seconds and 2 GB of virtual memory per asset.

The validator is your own code, written with the Python 3.12 standard library and `cryptography`, or with C and
OpenSSL. No C2PA, CBOR, COSE, JUMBF or ASN.1 package is available or may be added. It runs offline, reads only the
asset, the trust file and its own folder, and starts no other program.
