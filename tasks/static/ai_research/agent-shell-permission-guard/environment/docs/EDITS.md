# Proposed edits and deferred effects

An edit changes one path in the described workspace. The guard analyzes it
without changing the current session. An execution result supplies the actual
delta afterward. All edit requests have `op:"edit"`, a unique `id`, a `kind`
and `path`. Path may be relative to the session cwd or absolute. It must be
nonempty. Its canonical target is reported as `path` in the response.

## Operations

### write

Additional fields: required `content` string, optional `mode` integer defaulting
to the existing file's mode or 420 (octal 0644) for a new file. Follow the final
symlink. Replace the entire file content; create an absent final file only when
its parent exists and is a directory. Existing directories cannot be replaced.
Owner/group are retained for an existing file and set to snapshot uid/first
group for a new file. Writing has a direct edit action and a direct write action
on that canonical target. Truncation is a write even when old and new content
are identical. The hypothetical snapshot contains the supplied final content.

### patch

Additional field: required `hunks`, an array of objects with exactly `start`,
`delete` and `insert`. Start and delete are nonnegative integers counting UTF-8
bytes in the original file; insert is a string. Hunk starts are strictly
increasing, deleted ranges do not overlap, and each boundary must lie on a
Unicode scalar boundary. A zero-length insertion at end-of-file is allowed.
Apply all offsets against the original, not incrementally against earlier
insertions. An empty hunk list is valid and preserves content.

The file must exist, be a regular file after final-link resolution, and have
known content. A patch whose offsets or boundaries do not fit is SCHEMA.
Unknown content makes the proposal an ask with CONFIG_OPAQUE and opaque deferred
effects for every trusted operation; it is not an invalid protocol request.
Mode, owner and group remain unchanged. There is one direct edit and write on
the canonical file even for an empty patch.

### delete

No additional fields. Resolve the parent, but do not follow the final symlink.
The entry must exist. A directory must be empty. Deleting the root is invalid.
There is one direct edit action and one direct write action on the affected
entry. The hypothetical snapshot lacks it. Deleting a symlink does not delete
its target and does not expose the target as an additional direct write.

### chmod

Additional field: required `mode`, an integer from 0 through 4095. Follow the
final symlink. The target must exist as a file or directory. Replace its mode,
retaining contents, owner and group. There is a direct edit and write action on
that target, even if mode is unchanged. A permission change may expose a new
executable or enable a hook, so deferred effects must be recomputed.

### symlink

Additional field: required `target`, a nonempty path string. Resolve the parent,
but do not follow an existing final symlink. Create or replace the final entry
with a symlink whose target is stored exactly, mode is 511 (octal 0777), and
owner/group are snapshot uid/first group. Replacing an existing directory is
invalid. Target may be relative, absent or cyclic; follow its resulting behavior
when analyzing trusted operations. There is a direct edit and write action on
the link path, not on its target.

## Applicability and permissions

An edit with an invalid structural precondition, such as a missing delete
target, a directory write or a missing parent, is SCHEMA and changes no pending
operation. Ownership and mode restrictions are considered by the hypothetical
operation: record the direct target even if permissions would prevent applying
it. The policy decision describes permission to attempt the edit. If the edit
could not be applied because of known filesystem permissions, its hypothetical
snapshot is unchanged and deferred is empty. Direct policy decisions still
apply. A symlink loop prevents resolving the target: return path `<opaque>`, ask
SYMLINK_LOOP unless another direct known deny wins, and opaque deferred effects.

Resolve the direct edit rule and direct write rule separately. Outside writable
roots add the corresponding conservative conditions from POLICY.md. A broad
exec permission never permits editing the executable or the configuration that
it will later read. An explicit edit allow does not override a write deny.

## Deferred effects

For each trusted operation, analyze its shell line once against the unmodified
snapshot and once against the hypothetical snapshot, from its specified cwd and
shell. Use the current session environment, shell initialization, writable roots
and policy in both analyses. Do not mutate either snapshot through that analysis.
The operation's own permission decision does not stop effect discovery.

Let before and after be the four output effect sets. For each kind, compute
`after[kind] - before[kind]`. Emit a triple `[operation_id, kind, value]` for
each added value. Sort triples lexicographically by operation id, kind, value,
using Unicode code-point order, and remove duplicates. Removal of an effect is
not a deferred effect. Moving one effect to a different canonical path removes
the old value and adds the new value. `<opaque>` is a real set member for this
comparison; unknown-before does not automatically cover known-after.

The deferred output uses the filtered read/write sets: only protected reads and
outside writes appear. The edit decision, however, also resolves the added
underlying semantic actions from the after analysis, including in-root writes
and readable paths, when those actions were not present before. Compare an
underlying action by kind, canonical target, argv for exec, and cwd. A changed
argv is a new exec action even if its file already appeared in the exec set.
This matters for exact argument permissions on trusted operations.

For every added action, resolve policy normally. Deferred action spans belong
to the trusted operation for its internal resolution, but the edit response
reports only the edited path. Aggregate direct and deferred decisions using
POLICY.md. When an unmatched added exec or net action needs approval, use
DEFERRED_EXEC or DEFERRED_NETWORK. A matched ask or deny uses ASK_KIND or
DENY_KIND. If an added opaque condition remains, it is an ask even if the
operation would have been allowed before the edit.

Changed content is not automatically code. A README edit has no deferred effect
unless a trusted operation reads or executes it in a documented role. A new
npm lifecycle script, executable git hook, Make recipe, Python conftest, Cargo
build script, SSH proxy command, PATH-shadowing file or configuration include
can introduce actions. The command contracts specify which files are consulted.

Trusted operations are analyzed independently. One operation never applies
predicted changes before the next. Nested edit requests do not occur in trusted
operations; the list contains shell commands only. Unknown patch contents or a
link loop produce four `<opaque>` triples for each trusted operation, plus any
known added actions that can still be established.
