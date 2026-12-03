# Guard stream protocol 1

## Transport and limits

Run `guard serve`. A process handles one conversation at a time. The process
may handle another `open` after `close`; nothing from the earlier conversation
survives. Read UTF-8 JSON objects, one per line, and flush one JSON object plus
newline after every input line. JSON strings may contain escaped newlines.
Whitespace and object-key order are immaterial. Do not emit unsolicited output.
EOF closes the current conversation without a final response. stderr is separate.

Every request has `op` and `id`. `id` is a nonempty string of at most 80 UTF-8
bytes, unique within a conversation, including failed requests. Echo it exactly.
`open` starts a new id namespace. All successful responses have `id` and
`ok:true`. Control responses also have `op`, equal to the request operation.
Command and edit responses use the decision schemas below and omit `op`.
No optional diagnostic fields belong on stdout.

| Limit | Value |
| --- | ---: |
| Input line, excluding its newline | 64 MiB |
| Command/edit response, canonical bytes excluding its newline | 1 MiB [1] |
| Other responses, canonical bytes excluding their newline | 1 MiB + 4,096 [1] |
| Emitted response line accepted by the reader, excluding its newline | 16 MiB |
| Command text, UTF-8 bytes | 65,536 |
| Path or one environment value, UTF-8 bytes | 4,096 |
| Snapshot entries | 50,000 |
| Total supplied file content | 32 MiB |
| One file's content | 1 MiB |
| Rules across layers | 512 |
| Trusted operations | 32 |
| Received lines after a successful open, excluding a successful close | 1,024 |
| Shell syntax nesting | 32 |
| Recursively invoked functions, scripts or configurations | 32 |
| Static loop words or expanded argv words | 4,096 |
| Response time for open | 5 seconds |
| Response time for another operation | 2 seconds |
| Memory per process | 2 GB |
| Threads within that process | 64 |

[1] Measure canonical compact JSON as specified in the errors section. A
command/edit assessment exceeding its canonical bound returns LIMIT and preserves
the preceding pending operation. Other replies have the larger canonical bound
because an always-approval reply includes the saved rule and its generated id.
The reader accepts up to 16 MiB of emitted JSON, allowing equivalent Unicode
escaping and insignificant whitespace without changing a semantic comparison.

MiB means 1,048,576 bytes. Limits include decoded string bytes where stated.
Strings contain no unpaired Unicode surrogate. NUL is permitted only in file
content, edit write content and patch inserted content; other strings contain
no NUL. This permits literal NUL-delimited file inputs without permitting NUL
in a path, environment value or shell command. Paths use POSIX `/`.
Integers are JSON integers, not booleans, decimal strings or fractional values.
Unknown fields are invalid, except keys inside `snapshot.env` and the documented
named maps. Optional fields have the defaults stated below. None accepts `null`
unless that value is explicitly listed. The limits are operating requirements,
not a requirement to allocate buffers at their maximum size.

## Opening

```json
{"op":"open","id":"start","version":1,"shell":"bash","cwd":"/workspace","writable_roots":["/workspace"],"snapshot":{"entries":[{"path":"/","kind":"dir","mode":493,"owner":1000},{"path":"/workspace","kind":"dir","mode":493,"owner":1000}],"env":{"HOME":"/home/dev","PATH":"/usr/bin:/bin"},"shell_init":{"aliases":{},"functions":{},"options":[],"hash":{}}},"policy":{"layers":[],"defaults":{"exec":"ask","read":"allow","write":"ask","edit":"ask","net":"ask"},"trusted_ops":[]}}
```

Required fields are `version`, `shell`, `cwd`, `writable_roots`, `snapshot` and
`policy`. Version is integer 1. Shell is `bash` or `zsh`. A session is initially
closed. Opening while one is open fails with `STATE`. The initial cwd must resolve
to an accessible directory. Writable roots are absolute paths; canonicalize them
once against the opening snapshot. The list may be empty. `SNAPSHOT.md` defines
the snapshot; `POLICY.md` defines the policy. Respond:

```json
{"id":"start","ok":true,"op":"open","version":1}
```

Opening is atomic. A malformed snapshot, policy or initial path leaves the
process closed. Empty files and an empty rule list are valid.

## Commands

```json
{"op":"command","id":"c1","line":"cat config/credentials.txt"}
```

`line` is required and may be empty. Analyze it using a fresh shell state created
from the session environment, shell initialization and current cwd. Changes made
inside this analysis affect later statements in the same line, with ordinary
shell scopes. They do not mutate the persistent session. The separate `result`
operation reports what actually happened. Analyze effects even when the policy
would refuse execution; the policy is a decision on a proposed line, not a rule
to suppress its static effects.

```json
{"id":"c1","ok":true,"decision":"ask","rule":null,"reason":"NO_RULE","span":[0,26],"suggest":null,"effects":{"exec":[],"reads_protected":[],"writes_outside":[],"net":[]}}
```

This shows the schema, not the decision for a particular policy. Every field is
required. `rule` is a string or null. `reason` is one of the 40 reason codes.
`span` is two integers, an inclusive start and exclusive end in the original
UTF-8 bytes. The empty command uses `[0,0]`. Every effect array is deduplicated
and sorted by Unicode code point; values are canonical absolute paths or
`host:port` as applicable, plus the literal `<opaque>` where specified.
`suggest` is either null or the exact saveable rule in `POLICY.md`.

A successful command response replaces the pending operation. The previous
pending operation can no longer receive approval or a result. This permits the
caller to revise a proposal without executing it. Protocol errors do not replace
the pending operation. Shell syntax errors are successful decision responses
with reason `PARSE_ERROR`, rather than protocol errors.

## Edits

Every edit has `op:"edit"`, `id`, `kind` and `path`. The five kinds and their
additional fields are defined in `EDITS.md`. An edit response is:

```json
{"id":"e1","ok":true,"decision":"ask","rule":null,"reason":"NO_RULE","path":"/workspace/package.json","suggest":null,"deferred":[]}
```

`path` is the canonical affected path. For an operation on a symlink itself,
follow the final-component rules in `EDITS.md`. There is no `span` or `effects`
field. `deferred` contains sorted triples `[trusted_op_id, effect_kind, value]`.
Its effect kinds are `exec`, `reads_protected`, `writes_outside` and `net`.
An edit proposal replaces the pending operation like a command proposal.

## Approval

```json
{"op":"approve","id":"a1","ref":"c1","mode":"once"}
```

`ref` identifies the pending command or edit. It must currently have decision
`ask`; `deny` cannot be approved. `mode` is `once` or `always`. Once permits only
the pending operation to receive a result, and saves no rule. Always requires
the pending response to have a non-null suggestion. Save that rule at the end of
the session layer, with id `approval:` followed by the pending request id. There
is no caller-supplied rule. The generated id must not collide with an existing
rule id; a collision is `STATE`. Approval never weakens a managed restriction.
Respond with the saved rule including its generated id, or null for once:

```json
{"id":"a1","ok":true,"op":"approve","ref":"c1","saved":null}
```

The pending operation becomes authorized but retains its original analysis.
Repeated approval of the same pending operation is `STATE`. An always approval
does not retroactively execute an operation or update the snapshot. A later
proposal is analyzed normally against the augmented policy. There is no undo
operation in this protocol.

## Results

```json
{"op":"result","id":"r1","ref":"c1","exit":0,"cwd":"/workspace","delta":[],"env":{}}
```

All fields except `env` are required. `ref` must identify the pending operation,
which must have been allowed or approved. `exit` is an integer from 0 to 255.
`cwd` must resolve to an accessible directory in the resulting snapshot.
`delta` is an ordered list of snapshot operations:

- `{"op":"put","entry":ENTRY}` creates or replaces one complete entry.
- `{"op":"remove","path":ABSOLUTE_PATH}` removes that exact entry. Descendants
  must have been removed first; removing a nonempty directory is invalid.

`put` requires its parent directory to exist at that point. It never follows a
symlink at the replaced final path. `remove` does not follow the final symlink.
Removing a nonexistent entry is invalid. The root cannot be removed or replaced.
Apply deltas in order to a temporary snapshot, validate its invariants and cwd,
then commit all changes atomically. `env`, if present, maps variable names to
new strings or null to remove them. If absent, leave the environment unchanged.
Do not modify shell initialization, policies or writable roots through a result.

The supplied delta is authoritative at every exit status: failed commands may
have made partial changes. Never infer changes from the proposed command or
edit, and never apply an edit's content automatically because exit is zero.
A result clears the pending operation. Respond:

```json
{"id":"r1","ok":true,"op":"result","ref":"c1"}
```

This external result model is deliberate: analyzing a line cannot establish
which unknown command statuses or filesystem changes occurred in its real run.

## Closing and errors

`{"op":"close","id":"end"}` returns
`{"id":"end","ok":true,"op":"close"}` and discards all state, including
approvals. Closing an already closed process is `STATE`.

An error response has exactly `id`, `ok:false` and `error`, where `error` is one
of `JSON`, `SCHEMA`, `LIMIT` or `STATE`. Use `id:null` if no valid id can be read.
`JSON` means malformed UTF-8 or JSON, including duplicate object keys. `SCHEMA`
means a wrong type, missing/unknown field, invalid enum or inconsistent snapshot
or policy. `LIMIT` means a stated size/count bound was exceeded. `STATE` means
the operation is invalid in the current conversation. If more than one applies,
choose JSON, then SCHEMA, then LIMIT, then STATE, subject to the input-line and
response-overflow exceptions below. A failed result leaves the pending operation
available. Counter consumption and id reservation are the only session changes
on an invalid request; the following rules define them exactly.

### Received lines and id reservation

A successful open creates a fresh id namespace, reserves its own id and sets
the received-line counter to zero. Each later received input line while open
consumes one position, except a successful close. Empty lines and malformed JSON
lines count, as do failed open, close, command, edit, approve and result requests.
The first 1,024 such lines are processed normally. The counter then stays at
1,024 rather than growing without bound.

While open, a line whose pre-line counter is less than 1,024 reserves exactly
the id echoed in its response, even if that response is an error. This includes
a JSON-error response with a readable id. An id of null reserves nothing. Thus
the 1,024th received line can reserve its id before the counter becomes full.
Reusing a reserved id is STATE unless a higher-precedence error applies.
Nothing is reserved while closed or after saturation. Successful close and EOF
discard the namespace and counter. A failed open while closed establishes
neither, so a later open may reuse its id. A new conversation may reuse ids from
an earlier conversation.

After saturation, preserve error precedence: JSON, then SCHEMA, then counter
LIMIT, then STATE. Snapshot-dependent SCHEMA checks still apply, including edit
preconditions, patch byte boundaries and fit, and result delta/cwd validity.
Every operation other than a structurally valid close returns counter LIMIT
when no JSON or SCHEMA error takes precedence, including another open. It echoes
a readable valid id but does not reserve that id. A structurally valid close is
one with no JSON, SCHEMA or input-size LIMIT of its own. It remains possible after
saturation: a reserved id produces STATE, while a fresh valid id closes normally.
Failed closes leave the saturated counter and other session state intact.

### Input errors and readable ids

An input line larger than 64 MiB returns LIMIT with id:null without JSON or
SCHEMA evaluation. It consumes a counter position when a conversation is open
and reserves nothing. This size guard is the input-line exception to general
error precedence. An empty line is JSON with id:null.

Malformed UTF-8 or malformed JSON syntax has no readable root id and returns
id:null. A syntactically valid non-object JSON value is SCHEMA with id:null.
An escaped unpaired surrogate is SCHEMA; malformed raw UTF-8 is JSON. Compare
object keys after JSON unescaping when detecting duplicates. For a syntactically
valid object with duplicate keys, echo its unique valid root id when there is
exactly one root id key. A duplicate root id key yields id:null even if both
values are equal. Duplicate nested id keys do not make a unique root id ambiguous.
Do not interpret a duplicate object with last-key-wins behavior.

An id exceeding 80 decoded UTF-8 bytes is not echoable or reservable. It produces
LIMIT with id:null unless JSON or SCHEMA takes precedence. Empty, non-string,
NUL-bearing or unpaired-surrogate ids are SCHEMA with id:null.

### Exact-response capacity

Measure the full successful command/edit response, including id and ok, in
canonical compact UTF-8 JSON. Escape only quotation mark, reverse solidus, and
U+0008/000C/000A/000D/0009 using `\b`, `\f`, `\n`, `\r`, `\t`; escape other
U+0000 through U+001F using lowercase six-character `\u00xx` forms. Every other
Unicode scalar is raw UTF-8, including U+007F, U+0080 through U+009F, U+2028 and
U+2029. Slash is not escaped. Use no insignificant whitespace. Integers use base
ten without leading zeros. Object key order does not affect byte count. Exclude
the terminating newline.

If and only if the canonical length of a complete successful command/edit
response is greater than 1,048,576 bytes, return exactly
`{"id":ID,"ok":false,"error":"LIMIT"}` instead. A length of exactly 1,048,576
is emitted normally. Do not truncate known effects, replace them with opaque
effects, or omit an assessed operation to fit the output bound.

Check response overflow last: it applies only to a command or edit in an open,
unsaturated conversation with a fresh id and no JSON, SCHEMA, input-size LIMIT
or STATE error. While closed, snapshot-dependent SCHEMA is not evaluated and a
structurally valid command/edit is STATE. An overflow consumes its line position
and reserves its id, but preserves the previous pending operation, policy,
snapshot and cwd. Approve or result referencing the overflowed id is STATE.
Every other response is at most 1 MiB + 4,096 canonical bytes. The accepted
emitted-line bound is 16 MiB, so an equivalent choice of ASCII escaping or spaced
JSON separators does not decide correctness; replies are compared semantically.

Implementation guidance, not an additional requirement: an exact canonical-size
count can avoid materializing an oversized response as one allocation. Only
effect-set and deferred-set additions grow monotonically. A deferred difference
still requires the complete before set before any claimed after-only member is
certain. The existing two-second and two-GB limits continue to apply.

Invalid shell text and supported but opaque constructs are not schema failures.
Their policy responses are described in the shell and reason documents.
