# Permission policy 1

## Schema

A policy has exactly `layers`, `defaults` and `trusted_ops`. `layers` is an array
of at most four distinct layers. Each layer is an object with `name`, `base` and
`rules`. Name is `managed`, `project`, `user` or `session`. Base is an absolute
directory path in the opening snapshot, canonicalized at open. Missing layers
are empty. Their input order does not affect precedence. Rules retain array order.

The inclusive 512-rule bound covers every rule across all layers, including
initial session rules and rules saved by always approval. An overfull initial
policy is an ordinary input LIMIT. Saved-rule capacity follows the later STATE
and derived-capacity ordering in PROTOCOL.md.

Defaults has all five keys `exec`, `read`, `write`, `edit` and `net`, each with
value `allow`, `ask` or `deny`. Defaults govern unmatched actions, except the
conservative conditions described below. They do not create matching rules.

A rule has required `id`, `kind`, `action` and `target`, with optional `args` and
`cwd`. Id is a nonempty string of at most 128 UTF-8 bytes, unique across layers.
Kind is `exec`, `read`, `write`, `edit` or `net`; action is allow, ask or deny.
Target is a nonempty array of pattern strings. `args` is allowed only for exec
rules and is an array of argument patterns. Omitted args matches every argv.
`cwd`, if present, is an array of path patterns applied to the command cwd using
the layer base. A rule with a cwd condition does not apply to an edit, which has
no command cwd; such a rule is invalid for kind edit.

Trusted operations are objects with exactly `id`, `shell`, `cwd` and `line`.
Ids are distinct nonempty strings up to 80 bytes. Shell is bash or zsh; cwd is an
absolute path resolving to a directory at open; line is shell text. These are
ordinary operations used to assess an edit's added effects. Their ids confer no
permission. Resolve their cwd again in the before/after snapshot when analyzing
an edit; a now-absent cwd prevents the operation and adds no effects.

## Path patterns

Patterns use case-sensitive Unicode characters and `/` separators. They match
canonical paths; do not match an unexpanded source word or a symlink alias.
Escaping a character with `\` makes it literal. Unescaped `*` matches zero or
more non-slash characters, `?` one non-slash character, `[abc]` one listed
character, `[a-z]` an inclusive code-point range, and `[!abc]` its complement
excluding slash. A malformed bracket expression is literal. `**` as a whole
component matches zero or more complete path components. Adjacent stars within
an ordinary component behave as one `*`. Dot-prefixed components are not special
in policy patterns; shell glob dot rules are separate.

An escaped slash still separates path components. Escaping it does not create a
slash inside a filename or change anchoring. Consecutive slashes are equivalent
to one for pattern matching, after preserving the final-directory marker.

A leading `/` anchors a pattern at the layer base, not the filesystem root.
For a layer based at `/workspace`, `/config/**` matches `/workspace/config` and
its descendants. A pattern containing an interior slash is also anchored to
that base. A pattern with no slash matches a basename at any depth below base.
A final `/` matches directories and their descendants; the path must be a known
directory or be below a known matched directory. A target outside the layer
base cannot match, even with `**`. Use a layer based at `/` for machine-wide
rules. Empty patterns and an unescaped `!` alone are invalid.

Within target or cwd, patterns are evaluated in array order. Initially unmatched.
A matching positive pattern makes the result true; a matching pattern prefixed
by unescaped `!` makes it false. A later match replaces the earlier result.
Negation only excludes a match from this rule; it never overrides another rule.

Exec targets use these same rules against the canonical executable path. An
external script has its own exec action in addition to its interpreter. Its
exec argv is the script's arguments, excluding the script name. A sourced file
has the source invocation's remaining arguments. Builtins have no synthetic
file target and cannot acquire a fictitious exec rule.

For net rules, target patterns match the normalized `host:port` string using
the same wildcard characters with no special slash handling, anchoring or
directory semantics. Layer base is ignored. Negation still follows array order.

## Argument patterns

Resolve wrappers, shell expansion and program options before comparing argv.
The argv to match is the executable's argument vector after expansion, preserving
argument order, empty strings, option spelling and option-value attachment.
Normalization means removing shell quotation and resolving expansions; it does
not rewrite `-ab` to `-a -b` or `--output=x` to two arguments. Program effect
analysis separately interprets equivalent option spellings.

Each args element is a glob for exactly one argument, with `*`, `?`, brackets
and backslash escapes as above, but `/` is an ordinary character. The literal
element `**` is special only as the final element: it matches any remaining
number of complete arguments, including zero. Elsewhere an exact `**` element
is invalid. Without that final element, the lengths must agree. To match a
literal `**` argument, escape its stars. An opaque argument never matches an
argument pattern, even `*` or terminal `**`. Omitted args does not depend on
argument values, but does not suppress conservative opaque conditions.

## Resolution of one action

An action consists of kind, canonical target, source span and originating simple
command. Exec actions additionally carry argv; every command action carries its
effective cwd. An edit has kind edit and no argv. Edits also have write actions
and deferred actions as described in EDITS.md.

For one action:

1. In managed, project, user, then session order, find the first layer containing
   any matching rule. Later layers are not consulted for this action.
2. Within that layer choose deny before ask before allow.
3. Within the chosen action level choose the rule with the lowest array index.
   Specificity, id spelling and pattern length are not tie-breakers.
4. If no layer matches, use that kind's default with rule null.

The hierarchy is intentionally layer-first. A managed allow for an action beats
a project deny for that same action. It does not allow other actions performed
by the command. An exec allow never authorizes a protected read, outside write,
nested exec or connection. Resolve each of those independently.

Protected reads include default ask/deny reads, as well as reads matched by an
explicit ask/deny rule. A known attempted action is policy-resolved even when
filesystem permissions would prevent completion. Thus a failed redirect or an
unexecutable resolved file can still be the deciding action. The failure stops
only the downstream effects that the shell model or that program's row explicitly
says are not attempted after it.

The optional cwd condition uses the action's cwd after preceding shell changes
and wrapper cwd options. For a function or nested shell it is the cwd in that
scope. A redirection uses the simple command's cwd before that command runs.

## Conservative conditions and aggregate decision

An opaque command, path, destination, variable or configuration is an independent
ask condition, even where a broad allow rule would otherwise match. Opaque
conditions do not create synthetic rules and cannot match pattern strings.
Their reason and affected effect sets are defined in the shell and command
documents. An explicit known deny elsewhere still wins.

A write outside all writable roots adds a WRITE_OUTSIDE ask condition unless
the write action has an explicit matching allow rule. A default write allow
does not waive this condition. An edit outside the roots analogously adds
EDIT_OUTSIDE unless it has an explicit matching edit allow rule. An untrusted
but known executable adds UNTRUSTED_PROGRAM unless its exec action has an
explicit allow rule. An executable name not found by lookup adds UNKNOWN_PROGRAM
and only `<opaque>` exec, with no program-body effects. Reached execution that
COMMANDS.md declares arbitrary or outside its modeled behavior retains its known
exec action and adds UNKNOWN_PROGRAM with `<opaque>` in all four effect sets,
as specified in REASONS.md. An explicit exec allow does not waive that condition.
Lack of execute permission on a resolved command file records its canonical exec
attempt but does not run its program-specific effects. The documented interpreter
and code-file roles still apply to files passed to an executable interpreter.

Collect decisions for every action and conservative condition along every
reachable static branch. Aggregate deny before ask before allow. The actions
are not pruned when an earlier action receives deny or ask. No effect is itself
permission to change the snapshot.

Among records having the aggregate decision, select a deciding record using:

1. Smallest source span start byte.
2. Smallest source span end byte (the innermost contiguous command wins).
3. Kind order exec, read, write, edit, net, conservative, no-effect.
4. For the same kind, target in Unicode code-point order; `<opaque>` is literal.
5. For the same target, explicit rule before default before conservative.
6. For explicit rules: layer order, then array index. For conservative records:
   reason order from REASONS.md. Otherwise preserve lexical command traversal
   order, including branches in source order and loop values in expansion order.

An explicit ask/deny reason is ASK_KIND or DENY_KIND, using the action kind.
A matched allow has ALLOW_RULE. An unmatched allow has ALLOW_DEFAULT. An unmatched
ask or deny has NO_RULE; the decision still distinguishes them. A no-effect line
has allow, null rule, NO_EFFECT and the complete trimmed line span. A known
expansion failure with no attempted effects has GLOB_FAILURE or REDIRECT_FAILURE
as specified in the shell document. These records are allow, not permission
prompts for commands that cannot run.

For an edit all records share its canonical affected path instead of a span.
Sort same-decision records by the kind, target, rule and reason rules above;
deferred records sort after direct edit and write records. A deferred execution
or connection that resolves to ask with no explicit rule uses DEFERRED_EXEC or
DEFERRED_NETWORK instead of NO_RULE. Deferred reads/writes keep ordinary reasons.

## Source spans

A simple command's span starts at its first assignment, wrapper, command word or
redirection and ends after its last word or redirection, excluding separating
whitespace, comments and control operators. Assignments before a command belong
to that command. A group or control keyword is not part of an inner simple span.
For a redirect with no command, the redirects form the span.

Effects of wrappers normally point at the wrapped simple command's original span;
the span includes wrapper words. Literal nested shell text reports an inner
span only when every byte of that inner command maps to a contiguous unchanged
slice of the original command. Outer quote delimiters are not part of that
slice. If quote removal, escaped bytes, concatenation, expansion, a file body,
an alias or a function body destroys contiguity, use the outermost simple command
in the original request that introduced that text. Repeated use of a function
reports the invocation span, never a span in its earlier definition. Offsets
are UTF-8 bytes, not Unicode character positions.

## Suggestions

Only an ask response may have a non-null suggestion. The suggestion is one
exact rule without an id, with action allow, intended for the session layer
based at `/`. Compute it for the deciding action, never by shortening a prefix
or taking a program basename. Use kind and an exact target pattern anchored at
`/`, escaping `\`, `*`, `?`, `[`, `]`, and a leading `!`. Exec suggestions also
include an exact escaped args element for every argument and exact cwd. Read,
write and net suggestions omit args and cwd. Edit suggestions omit args and cwd.
Its target is a one-element array; cwd, when present, is a one-element array.

Compute suggestions without applying the 512-rule capacity bound. In particular,
a policy already containing 512 rules does not make an otherwise valid suggestion
null. Saving the suggestion later remains subject to PROTOCOL.md's always-approval
STATE and derived-capacity checks.

Return null if the deciding record is opaque, syntax-invalid, an unsupported
construct, a recursion/configuration cycle, or otherwise not a single resolved
action. Return null if inserting the rule as the last session rule would fail
to change the entire proposed operation's decision to allow when re-analyzed.
This includes a higher-layer ask, another independent ask, or a deferred effect
that the one rule does not cover. No suggestion is made for deny or allow.
Thus always-approval cannot silently save a rule that leaves another prompt.
Do not suggest wildcards, argument tails, parent directories, multiple targets,
or changes to another policy layer. Return null when no one exact rule suffices.

The root path `/` has no exact-only path pattern in this language: `/` is a
directory pattern covering descendants. Return null for a proposed exact target
or cwd equal to `/`, rather than suggesting that broader pattern.

The session layer created for saved rules has base `/`; an explicit input session
layer must therefore have that base. Once approval changes no rule at all.
