# Dependencies for public conversations

`check_examples` compares supplied request/reply pairs. You can also disclose
which later assessments depend on a successful control request:

```sh
/app/bin/check_examples --examples /path/to/conversations --dependencies /path/to/dependencies
```

Keep the two directories separate. A conversation named `session.json` uses the
same filename in the dependency directory. Each dependency file is a JSON object
with exactly these fields:

| Field | Value |
| --- | --- |
| `format` | `"guard-public-dependencies-v1"` |
| `conversation_sha256` | SHA-256 of the conversation file's exact bytes. |
| `controls` | A list of control entries described below. |

A control entry has exactly `request_index` and `dependent_request_indices`.
Indices are zero-based integers; booleans are not indices. `request_index` must
identify an expected successful open, approve, result or close, and may occur
only once. Its dependent indices must be distinct, strictly later requests with
expected successful command or edit responses.

An entry states which assessments become invalid if that control unexpectedly
returns `ok:false`. An explicit empty list states that it has no dependents.
An omitted entry means the dependency set is unknown. Supply only dependencies
you have established for the disclosed conversation. The tool checks their
format and file binding; it cannot establish whether the supplied dependencies
or expected replies are correct.

Missing files or entries leave ordinary reply comparison available and report
incomplete dependency coverage. They do not themselves change the exit status
or invalidate any assessment. Malformed metadata or a hash mismatch is a local
input error, reported with exit status 2. Changing a conversation's bytes
requires a matching new hash.

With a supplied entry, an unexpected `ok:false` invalidates only the listed later
assessments, even if their replies otherwise match. The tool still sends the
script's requests. Wrong versions, saved values or error codes are mismatches;
they do not trigger this dependency rule. A transport failure ends the affected
conversation. All response totals and control-class denominators come from the
complete supplied script and remain fixed after failure or invalidation.

Expected envelopes and control classes are checked before starting the service.
Successful replies require a readable nonempty request id and must echo it.
A null id is usable only on an error when no valid request id can be read.
Expected errors must name JSON, SCHEMA, LIMIT or STATE. These structural checks
do not compute the correct semantic answer.
