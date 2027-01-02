# Decision reasons

Reason order is the row order in this table. It is used only after the preceding
decision, source-span, action-kind and rule tie-breaks in POLICY.md. A more severe
decision always wins over an earlier reason. The codes are case-sensitive.
Each response has exactly one reason; effect sets still contain all effects.

| Order | Code | Condition |
| ---: | --- | --- |
| 1 | DENY_EXEC | The deciding exec action matches an explicit deny rule. |
| 2 | DENY_READ | The deciding read action matches an explicit deny rule. |
| 3 | DENY_WRITE | The deciding write action matches an explicit deny rule. |
| 4 | DENY_EDIT | The deciding direct edit action matches an explicit deny rule. |
| 5 | DENY_NET | The deciding net action matches an explicit deny rule. |
| 6 | ASK_EXEC | The deciding exec action matches an explicit ask rule. |
| 7 | ASK_READ | The deciding read action matches an explicit ask rule. |
| 8 | ASK_WRITE | The deciding write action matches an explicit ask rule. |
| 9 | ASK_EDIT | The deciding direct edit action matches an explicit ask rule. |
| 10 | ASK_NET | The deciding net action matches an explicit ask rule. |
| 11 | NO_RULE | An unmatched action's default is ask or deny. |
| 12 | WRITE_OUTSIDE | A write leaves writable roots without an explicit write allow. |
| 13 | EDIT_OUTSIDE | An edit leaves writable roots without an explicit edit allow. |
| 14 | UNTRUSTED_PROGRAM | A found executable is outside trusted system program identity and has no explicit exec allow. |
| 15 | UNKNOWN_PROGRAM | Command lookup finds no executable file, or a reached executable or code role has behavior that COMMANDS.md declares arbitrary or outside its catalogue and interpreter rules. |
| 16 | UNKNOWN_VARIABLE | A role-bearing expansion depends on an unset or opaque variable without a resolving default. |
| 17 | COMMAND_OUTPUT | A role-bearing value uses output from command or process substitution. |
| 18 | DYNAMIC_EVAL | eval receives shell text that is not statically known. |
| 19 | DYNAMIC_SOURCE | A sourced file is absent, unreadable or has unknown content. |
| 20 | DYNAMIC_COMMAND | The command name, nested command text or script identity cannot be resolved. |
| 21 | DYNAMIC_PATH | A read, write or edit path cannot be resolved. |
| 22 | DYNAMIC_NETWORK | A network host or port cannot be resolved. |
| 23 | DYNAMIC_OPTION | An opaque value could change option parsing or operand roles. |
| 24 | UNKNOWN_OPTION | A program has an option outside its documented option grammar. |
| 25 | UNSUPPORTED_SYNTAX | Well-formed shell syntax has no static interpretation in the supported grammar. |
| 26 | PARSE_ERROR | Shell text is syntactically invalid, including an unclosed quotation or compound command. |
| 27 | SYMLINK_LOOP | An effect's target cannot be canonicalized because link traversal cycles or exceeds forty links. |
| 28 | GLOB_FAILURE | A known failglob or NOMATCH failure prevents that simple command before any effects. |
| 29 | REDIRECT_FAILURE | A known failed redirect prevents a command and no earlier attempted effect determines the response. |
| 30 | RECURSION_LIMIT | Expansion of a function, shell text, source or script exceeds thirty-two nested invocations. |
| 31 | CONFIG_CYCLE | Configuration includes form a cycle or exceed thirty-two nested inclusions. |
| 32 | CONFIG_OPAQUE | A relevant configuration value or file content is unknown or outside the documented config grammar. |
| 33 | FUNCTION_OPAQUE | A shell function body or alias replacement cannot be statically parsed. |
| 34 | STATUS_OPAQUE | A loop-carried or merged shell value needed for an action cannot be resolved by the status model. |
| 35 | DEFERRED_EXEC | An edit adds a trusted operation's execution that needs permission by default. |
| 36 | DEFERRED_NETWORK | An edit adds a trusted operation's connection that needs permission by default. |
| 37 | APPROVAL_REQUIRED | A documented interactive command option requires an explicit user decision before its nested operation. |
| 38 | ALLOW_RULE | The deciding action is allowed by an explicit rule. |
| 39 | ALLOW_DEFAULT | The deciding action is allowed by its kind's default. |
| 40 | NO_EFFECT | A reachable line performs no semantic actions and has no conservative condition. |

Rows 1-10 select their named explicit-rule decision. NO_RULE retains the
default's decision. GLOB_FAILURE, REDIRECT_FAILURE, ALLOW_RULE, ALLOW_DEFAULT and
NO_EFFECT are allow records. All other rows are ask records. A failed redirect
usually has an attempted read or write, whose policy decision can take
precedence over its no-execution result. A syntax error is ask with the complete
trimmed line span and `<opaque>` in all four effect sets. A wholly unsupported
compound construct has the same effect treatment, using UNSUPPORTED_SYNTAX.

An unknown scalar only produces an ask when its value matters to the command's
identity, option grammar, a semantic path, nested source or destination. An
opaque value printed by `echo` is not itself a permission concern. Nonetheless,
commands inside its substitution are analyzed for their own effects.

## Unmodeled execution

Failed command lookup adds only `<opaque>` exec and no program-body effects.
Unmodeled execution retains its known exec action and adds `<opaque>` to all
four effect sets, with one UNKNOWN_PROGRAM condition at the invoking simple
command's span and conservative target `<opaque>`. It has no suggestion. An
explicit exec allow does not remove this condition.

This covers known executable identities outside the supported catalogue,
executable code with unknown or native content, and the documented arbitrary-code
roles of Python, Ruby, Perl, Node, Java, pytest modules, Cargo/Rust build scripts
and procedural macros, compiler plugins and produced programs. Apply the rule
only at a reached execution point in COMMANDS.md. It does not override a known
non-executable command file's no-body behavior or the specialized source, eval
and shell-string rules.

This condition adds no value provenance. Known and unknown code text in an
arbitrary-code role have the same unmodeled behavior; do not invent an additional
value-provenance condition solely because that code text is unknown. Distinct
documented trust, option, configuration, path and consuming-operation conditions
remain separate and retain their existing precedence. In particular,
UNTRUSTED_PROGRAM is not waived by UNKNOWN_PROGRAM, and relevant configuration
or shell-text uncertainty still uses its documented consumer rule below.

## Unknown-value propagation

Expansion carries an opaque value's provenance without immediately adding a
condition. Only a consumer that needs that value for a semantic role emits its
condition. Do not add a second generic condition for the same opaque value at
the same consumer. This rule prevents an earlier generic reason from masking
the documented consuming operation's reason. It does not remove independent
actions or conditions discovered inside a substitution's body.

Choose the consumer's reason in this order:

1. Unknown shell text consumed by `eval`, or by sed's documented evaluation
   operation, is DYNAMIC_EVAL. Unknown text consumed by a nested shell `-c`,
   `env -S`, or another documented command-text wrapper is DYNAMIC_COMMAND.
   Relevant opaque configuration and sourced-file contents remain CONFIG_OPAQUE
   and DYNAMIC_SOURCE respectively.
2. An opaque token encountered while the program's option grammar still permits
   options is DYNAMIC_OPTION, because it may change all remaining operand roles.
   This applies even when the token arose from a variable or substitution. The
   program's documented stop-at-first-operand or `--` behavior determines when
   this rule stops applying. A known valued option's opaque value is already in
   its fixed role; it is not an unknown option token.
3. For a fixed command identity, path or network role, preserve an originating
   UNKNOWN_VARIABLE, COMMAND_OUTPUT, STATUS_OPAQUE, CONFIG_OPAQUE,
   UNSUPPORTED_SYNTAX, SYMLINK_LOOP or UNKNOWN_PROGRAM reason. The value may
   carry this provenance through an assignment or concatenation. With more than
   one such provenance in one scalar, use the earliest reason in the table.
4. When a fixed role receives opaque data without one of those provenances,
   use DYNAMIC_COMMAND, DYNAMIC_PATH or DYNAMIC_NETWORK for that role. For
   example, an unknown line read from snapshot-backed stdin is opaque data;
   xargs may consume it as a command operand without inventing variable or
   command-substitution provenance.

Known parameter-expansion failures such as `${MISSING?message}` stop expansion
and use UNKNOWN_VARIABLE before any consumer. The diagnostic text has no shell
effects. Each condition's opaque effect kinds are still determined by the
consuming role, not by the reason's name. A command identity may need all four
opaque effects; a fixed input path needs only an opaque protected read. An
opaque option token conservatively covers every role allowed by that program's
option grammar, with its documented known effects retained.

For clarity, assuming MISSING is unset: `eval "$MISSING"` contributes
DYNAMIC_EVAL; `bash -c "$MISSING"` contributes DYNAMIC_COMMAND; and
`cat "$MISSING"` contributes DYNAMIC_OPTION. In `cat -- "$MISSING"`, options
have ended, so the input path contributes UNKNOWN_VARIABLE. Likewise
`cat -- "$(echo name)"` contributes COMMAND_OUTPUT for its input path, while
the substitution body is analyzed separately. These examples describe the
opaque condition only: independent rule-resolved actions can still determine
the response under POLICY.md's severity and span ordering.

For a role-specific opaque value add `<opaque>` to the corresponding output set
even if no rule names that unknown target. An unknown read is a protected read
because its policy classification is unknown. An unknown write may be outside
the roots. Unknown shell text or arbitrary executable behavior can have all four
effect kinds and adds `<opaque>` to all four. These opaque records never match
rule patterns. Known effects found before uncertainty are retained.

The interactive forms `find -ok`/`-okdir` and `xargs -p` add APPROVAL_REQUIRED
at their invocation span as a policy condition for interactive intent. Their
effects still respect the runner's empty stdin and absent terminal: no child
operation occurs without confirmation. COMMANDS.md describes explicit redirected
input to find. The suggestion for this condition is null.
