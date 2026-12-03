# validator

Put the validator here. `build.sh` is run once, as an unprivileged user, from a fresh copy of this folder at another
path (the copy is its working directory). When it begins with `#!` it is executed directly; otherwise it is run with
`/bin/bash`. The folder then belongs to root and is read-only, and `bin/c2pav` is started once per asset by its
absolute path, by another unprivileged user, from a per-asset working directory (also its `HOME` and `TMPDIR`):

    <folder>/bin/c2pav ASSET --trust TRUST_JSON --now 2027-01-15T00:00:00Z

See `/app/docs/REQUEST.md` for the full requirements.
