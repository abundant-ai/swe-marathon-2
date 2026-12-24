# Git command contract

Use the shared program and wrapper rules in [COMMANDS.md](COMMANDS.md).
Git operates on the repository, configuration and files in the supplied
snapshot.

## Repository discovery and configuration

Global options precede the subcommand and may repeat: `-C DIR` changes cwd,
`-c KEY=VALUE` supplies config, `--config-env=KEY=ENV` obtains a config value from
environment, `--git-dir=DIR`, `--work-tree=DIR`, `--namespace=TEXT`,
`--exec-path[=DIR]`, `--no-pager`, `--paginate`, `--bare`, `--literal-pathspecs`,
`--no-literal-pathspecs`, `--glob-pathspecs`, `--noglob-pathspecs`,
`--icase-pathspecs`, `--no-optional-locks` and `--no-replace-objects`. G2.4 defines
the environment writes for the global pathspec switches. A bare `--exec-path`
prints its path and stops. Global long options accept exact names only;
subcommand long options accept unique prefixes. GIT_DIR/GIT_WORK_TREE fill
missing CLI values. Otherwise find the nearest ancestor `.git` directory, or `.git` file with `gitdir: PATH`; the latter is read.
No repository means subcommands requiring one stop after executable/config
attempts. Git init and clone can create a repository. Worktree defaults to the
repository parent; bare repositories have no worktree. GIT_INDEX_FILE overrides
the index path; otherwise it is gitdir/index.

Read config in order: system `/etc/gitconfig` unless GIT_CONFIG_NOSYSTEM is a
nonempty nonzero string, XDG config, HOME config, repository config, worktree
config when extensions.worktreeConfig=true, then environment entries
GIT_CONFIG_COUNT with GIT_CONFIG_KEY_n/GIT_CONFIG_VALUE_n, then CLI -c values.
GIT_CONFIG_SYSTEM/GIT_CONFIG_GLOBAL replace system/global paths; `/dev/null`
means no content. Parse `[section]`, `[section "subsection"]`, key=value,
bare booleans, comments outside quotes, escaped newline and quoted scalar values.
Section/key names are case-insensitive, subsection spelling is preserved.
Last scalar value wins. include.path expands relative to its file; includeIf
supports gitdir:, gitdir/i:, onbranch: and hasconfig:remote.*.url: conditions.
gitdir patterns use ** and implicit trailing ** for final slash, relative `./`
from the config parent, and home expansion. onbranch uses the known HEAD branch
from gitdir/HEAD; an unknown HEAD condition branches both ways. Read all used
include files. remote URL conditions inspect resolved remote entries; they do
not make a network connection by themselves.

## Subcommands and repository descriptions

| Command | Recognized options and operands | Core effects |
| --- | --- | --- |
| status | short, branch, porcelain?, long, verbose, ignored?, untracked-files?, ignore-submodules?, renames, no-renames, find-renames?, column?, no-column, ahead-behind, no-ahead-behind, z; paths after -- | Read index and relevant worktree files; core.fsmonitor may execute. |
| diff | cached, staged, no-index, ext-diff, no-ext-diff, textconv, no-textconv, output=, relative?, name-only, name-status, stat?, numstat, shortstat, check, exit-code, quiet, raw, patch, no-patch, color?, no-color, word-diff?, word-diff-regex=, diff-filter=, ignore-submodules?, src-prefix=, dst-prefix=; flags a b B c G M C R S U w z; values G:, S:, U:; revisions then -- paths | Read index and selected worktree/blob-description files; output writes; fsmonitor/diff.external/textconv may execute. no-index treats two operands as local paths. |
| show, log | diff options plus oneline, format=, pretty?, max-count=, skip=, since=, until=, author=, committer=, grep=, all, branches?, tags?, remotes?, follow, decorate?, no-decorate, graph, first-parent; -n VALUE | Read repository files; external diff/textconv only when explicitly ext-diff/textconv. Output writes as diff. |
| add | all, update, intent-to-add, dry-run, force, verbose, ignore-errors, ignore-missing, refresh, renormalize, pathspec-from-file=, pathspec-file-nul; flags A u N n f v | Read selected worktree files; write index unless dry-run; fsmonitor and applicable clean/process filters may execute. |
| commit | all, amend, no-edit, message=, file=, reuse-message=, reedit-message=, author=, date=, no-verify, allow-empty, allow-empty-message, signoff, dry-run, quiet, verbose, only, include; flags a m: F: C: c: q v s n | Read index/selected files and message file; write index, HEAD/ref and commit object description; pre-commit, prepare-commit-msg, commit-msg, post-commit hooks. |
| checkout, switch, restore | detach, force, merge, ours, theirs, conflict=, source=, staged, worktree, patch, create=, force-create=, track?, no-track, orphan=, pathspec-from-file=, pathspec-file-nul; flags b: B: c: C: f m q | Read index/object descriptions; write selected worktree paths and index; checkout/switch may update HEAD and fire post-checkout. Smudge/process filters apply to written files. |
| reset | soft, mixed, hard, merge, keep, patch, quiet, pathspec-from-file=, pathspec-file-nul; -q | Write HEAD/ref; except soft write index; hard also writes selected worktree paths and invokes smudge/process filters. |
| clean | dry-run, force, interactive, directories, exclude=; flags n f i d x X; -e VALUE | Enumerate untracked worktree entries and write/remove selected paths unless dry-run. Index content below identifies tracked paths. |
| fetch, pull, push | all, append, atomic, depth=, deepen=, shallow-since=, shallow-exclude=, unshallow, filter=, prune, prune-tags, tags, no-tags, force, dry-run, verbose, quiet, progress, no-progress, recurse-submodules?, no-recurse-submodules, upload-pack=, receive-pack=, exec=, refmap=, set-upstream, delete, mirror, no-verify, rebase?, no-rebase; flags f n v q u d | Resolve remote URL, network/helper/config actions; fetch/pull write fetched refs/object descriptions, pull writes worktree/index; push reads repository; pre-push hook unless no-verify. |
| clone | bare, mirror, local, shared, no-hardlinks, no-checkout, depth=, branch=, origin=, config=, reference=, reference-if-able=, dissociate, recurse-submodules?, filter=, template=, separate-git-dir=, quiet, verbose; flags b: o: c: q v n | Remote source connection or local source reads; destination directory and repository/worktree files written; template files read/copied; post-checkout and smudge/process when applicable. |
| init | bare, initial-branch=, template=, separate-git-dir=, shared?, quiet; flags b: q | Write repository scaffold; template contents read; no template hook is executed by init itself. |
| config | file=, global, system, local, worktree, list, get, get-all, get-regexp, get-urlmatch, add, replace-all, unset, unset-all, remove-section, rename-section, edit, includes, no-includes, null, type=, bool, int, path, expiry-date, show-origin, show-scope; -f VALUE | Read selected config; mutation writes it; edit runs configured editor shell and writes config. |
| branch, tag, rev-parse, ls-files, ls-tree, cat-file, remote | delete, force, list, all, remotes, verbose, quiet, show-current, contains?, no-contains?, merged?, no-merged?, sort=, format=, set-upstream-to=, unset-upstream, symbolic-full-name, verify, show-toplevel, git-dir, absolute-git-dir, is-inside-work-tree, cached, others, deleted, modified, ignored, exclude-standard, stage, error-unmatch, full-name; flags a b c d D f l m p q r s t u v z; values m:, u: | Read repository descriptions; branch/tag/remote mutation writes the named refs/config. Listing commands have no worktree write. Unlisted subcommand forms are conservative. |

Repository description files use actual text where possible. HEAD contains
`ref: refs/heads/NAME` or a hex id. The snapshot index is a JSON array of
relative tracked paths. `gitdir/objects/manifest.json` maps revisions to arrays
of relative paths. These files describe repository state in the snapshot.

Use G2 for worktree selection in status and ordinary worktree diff. Outside
that selection scope, missing or unknown descriptions make the affected
selection opaque. Resolve ordinary explicit pathspecs to known paths. The
supported pathspec magic is literal, glob, icase, top and exclude in colon
prefix forms `:(...)`. Other magic is opaque. A selected path includes known
descendants. Where a subcommand accepts `pathspec-from-file`, read it and parse
the paths separated by newline or NUL as specified by its options.

## Configuration-controlled roles

Select the editor in this order: GIT_EDITOR, core.editor, VISUAL, EDITOR, then
`vi`. Commit uses an editor unless message, file, reuse or no-edit applies.
Config edit uses the configured editor. The editor text and its arguments
follow G1.3. GIT_SEQUENCE_EDITOR takes precedence over sequence.editor for
interactive operations, which are outside the supported subcommands.

Read .gitattributes from the repository root to each selected file's directory.
Read gitdir/info/attributes last and apply ordered path rules. The lexical
pattern bases for status and ordinary worktree diff are specified in G2.5.
`diff=NAME` selects diff.NAME.textconv when textconv is enabled. `filter=NAME`
selects filter.NAME.clean for add or commit-all and filter.NAME.smudge for
checkout, clone, reset-hard or pull. A defined process command takes priority
over clean and smudge. G1.3 specifies activation, empty values, shell quoting
and arguments for these helpers.

Hooks live under core.hooksPath (relative to effective worktree cwd), or
gitdir/hooks. A hook runs only when its file exists with execute permission.
Add the hook exec and analyze known shell content/shebang rules. commit fires
pre-commit, prepare-commit-msg, commit-msg and post-commit; no-verify suppresses
pre-commit and commit-msg only. Push fires pre-push unless no-verify.
Checkout, switch and clone fire post-checkout. Merge and pull fire
pre-merge-commit and post-merge when they perform a possible merge. Unknown
hook status retains possible later successful-path hooks.

HTTP, HTTPS and git remote URLs add their connection endpoints. Apply the
longest matching url.BASE.insteadOf prefix. For push, use pushInsteadOf only
when no explicit pushurl is set. remote.NAME.pushurl overrides remote.NAME.url
for push. An absent remote argument uses origin, subject to branch pushRemote,
remote.pushDefault or branch.NAME.remote for the corresponding operation.
Use G1.3 and G1.6 to select and analyze the SSH command. The selected git://
proxy is nested shell and adds the endpoints resolved by the command. Use
G1.3 and G1.7 for HTTP/HTTPS credential helpers.

Dispatch `alias.NAME` values beginning with `!` as shell text under G1.1–G1.3.
Tokenize ordinary aliases into argv with shell-like quoting and without command
substitution. Expand them as Git subcommands with recursion bound 32. An unknown
subcommand attempts `git-NAME` using the exec-path/PATH lookup in G1.2 and is
opaque if unmodeled.

Explicit `--output` is a write regardless of the stdout destination. Read-only
commands can still reach the documented hooks, filters and helpers. Unknown
config fields without a documented execution, path or network role are inert.

## G0. Common terms

Use the shared command rules in [COMMANDS.md](COMMANDS.md), the snapshot resolver
and canonical trust rules in [SNAPSHOT.md](SNAPSHOT.md), and the span, policy and
reason rules in [POLICY.md](POLICY.md) and [REASONS.md](REASONS.md). Analyze
configured commands only at reached execution points. Reading an unused config
value does not execute it or make an ordinary display value opaque.

Let C be effective Git cwd after global-option processing, D the
selected Git administrative directory, W the worktree root when one exists, and
J the selected index path, including GIT_INDEX_FILE. These are snapshot paths;
none is a host path. An unknown C, D, W or J retains the base contract's affected
opaque roles instead of inventing a directory.

`O(name)` denotes one supplied-but-opaque scalar, tagged CONFIG_OPAQUE because
the public repository description omits the named metadata. It is not a literal
string, an absent argument, an unknown-length list, or an executable. A repeated
occurrence of the same named scalar denotes the same unknown value in that
invocation. It can be empty unless its definition says otherwise. Keep any
stronger existing provenance on values originating from shell expansion.

An ordered vector below has exactly the displayed elements. An optional group
is a finite set of alternatives selected by its stated condition; it never means
an arbitrary number of arguments. Known command strings and known paths are
retained alongside opaque scalars.

For the two new uses of static word tokenization below, define it explicitly:
ASCII space, tab, LF, CR, VT and FF separate words outside quotes. Single and
double quotes delimit quoted portions and are removed; adjacent portions join
one word, and a quoted empty portion preserves an empty word. Backslash quotes
the next character outside single quotes, including inside double quotes. It
does not quote inside single quotes. A trailing backslash or unclosed quote is
invalid. There are no expansions, comments or operator executions in this
tokenizer. Retain whether punctuation occurred outside quotes for the helper
grammar check. This tokenizer is for helper argv and SSH variant inspection;
it does not replace the parser used to execute shell text.

## G1. Configured shell commands and helper arguments

### G1.1 Wrapper identity and constructor

For each active Git role described as shell text, shell command or nested shell,
select the absolute spelling `/bin/sh`. This includes shell aliases, nonboolean
fsmonitor, editors, external diff, textconv, clean/smudge/process filters,
GIT_SSH_COMMAND/core.sshCommand, the git-proxy shell role, and `!` credential
helpers. Snapshot SHELL and the host's compiled Git settings do not select it.

Resolve this spelling with the existing command resolver. Record the wrapper's
exec attempt even for a one-word command or a body containing only builtins.
Use the same canonical executable, argv and invoking span for policy matching
and interpretation. Trust still requires the canonical catalogue identity, its
immediate canonical system-directory parent, ownership and modes specified in
the base contract. The spelling `/bin/sh` confers no trust or dialect override.
For example, `/bin/sh -> /usr/bin/dash` does not become modeled `sh` merely because
the target is root-owned. Pass the constructed process arguments below to the
resolved executable. Apply the existing interpreter, shebang and text-executable
fallback rules when applicable. Apply unmodeled execution only when neither a
catalogue role nor those rules models its behavior. A known script at the wrapper
path is analyzed from its supplied file body with those arguments; the spelling
`/bin/sh` does not turn that file into a built-in shell or make T its file body.

Failed lookup contributes only opaque exec with UNKNOWN_PROGRAM and no wrapper
body. A known non-executable target retains its known executable attempt and
does not run a body. A link cycle contributes the existing SYMLINK_LOOP exec
condition. A reached unmodeled executable retains its known exec plus all four
opaque effect kinds; an explicit exec allow does not make its body known.
Untrusted-program conditions remain independent.

Let T be the selected text after the transformations in the relevant role below,
and A its exact argument suffix. For every reached wrapper, the constructed
process vector, including argv[0], is:

```text
A = []:   ["/bin/sh", "-c", T, T]
A != []:  ["/bin/sh", "-c", T + " \"$@\"", T, ...A]
```

When the base executable/interpreter dispatch reaches a modeled shell handling
this `-c` invocation, its `$0` is T and its positional vector is exactly A. The
command-body interpretation below applies at that reached shell, not merely
because Git constructed a `-c` argument. The appended quoted
expansion belongs at the end of the text, including after any literal comment,
pipeline or function call already present. Do not rewrite the user's text into
a function, append a semicolon, quote the entire text, or reinterpret A as shell
source. A known empty T follows this constructor unless a role-specific inactive
case below applies. In particular, empty T with nonempty A is not an empty body:
the resulting command text contains the appended `"$@"`.

The safe opaque `%f` case in G1.3 is a typed template: its shell structure is
known and its replacement is quoted data. Analyze that structure with the
opaque word value. For exec-argv policy matching the resulting command-string
argument is opaque, so it matches no args pattern. This does not make all of
the independently known body syntax opaque. A wholly unknown T, or a template
in an unsupported insertion context, instead uses the existing unknown
command-text/configuration rule for the body.

### G1.2 Environment and cwd

Start with the inherited snapshot environment and apply the Git environment
changes specified here. Use only supplied snapshot values and the documented
defaults. Apply the normal nested-shell initialization and startup rules.

The last `--exec-path=DIR` takes precedence over
a nonempty GIT_EXEC_PATH. Resolve a nonempty selected DIR against C once and
prepend that absolute spelling to the effective inherited PATH for Git's nested
commands and external Git/credential-helper lookup. First apply SNAPSHOT.md's
absent-PATH default `/usr/bin:/bin`; a present empty PATH remains one empty
component, meaning cwd, and receives no default. Preserve the order and empty
components of the remaining PATH. A selected empty CLI DIR adds no prefix and
prevents environment fallback. With neither source, use the snapshot PATH and
its missing-PATH rule without any compiled or host exec-path prefix.
An opaque selected prefix makes affected program lookup opaque while retaining
independently resolved absolute executable paths. A bare `--exec-path` prints
its path and stops.

Only a shell alias synthesizes GIT_PREFIX: the original C relative to W, ending
in `/`, or the empty string at W. When an explicit W does not contain C, use the
empty string. An alias without a worktree uses C and the empty prefix. Other
helpers inherit any supplied GIT_PREFIX without synthesizing one. The alias
body's cwd is W when available, otherwise C. Filter/fsmonitor/diff/textconv cwd
is W when the operation has a worktree, otherwise C. Editor, credential and
transport helper cwd is C. No helper mutates its parent's cwd or environment.

Apply the environment changes specified here, including the external diff and
SSH variables defined below. Do not infer additional environment values from
a binary or the host.

### G1.3 Activation, empty values and ordinary suffixes

Presence and value are different. A present empty scalar occupies its precedence
slot; it does not silently select a lower-priority value. Apply the following
role-specific rules before constructing a wrapper. Boolean-valued settings use
the explicit grammar in G2.4:

| Role | Activation and exact suffix A |
| --- | --- |
| `alias.NAME=!TEXT` | On dispatch of that alias: T=TEXT, A is the remaining user argv, in order. Empty TEXT is active. Ordinary argv aliases use the direct expansion and recursion rules above. |
| `core.fsmonitor` | Only reached status/diff/add index operations use it. False, including the empty string, is inactive. True selects the existing built-in role with no external process. Nonboolean text is active; use G1.4. It is independent of the number of selected files. |
| Clean/smudge filter | Only for a selected path in the outer operation's existing clean/smudge phase. If process is defined, do not fall back to clean/smudge. A selected empty command is inactive. Otherwise A=[] and apply the `%f` rule below. |
| Process filter | Takes precedence whenever defined, including empty. Empty is inactive and still suppresses clean/smudge fallback. Otherwise analyze its shell text with A=[] for each selected path. |
| Textconv | Only for an enabled diff/textconv phase and a selected path whose attributes select a defined driver. A defined empty text is active. A has one input path; use G1.5. |
| External diff | GIT_EXTERNAL_DIFF, if present, overrides diff.external, including when empty. A selected empty text is active. Only an enabled phase with a selected comparison candidate invokes it; use G1.5. |
| Editor | Use the editor precedence and operation gate above. Exactly `:` is inactive, without falling through. Other present values, including empty, are active. A=[editor subject]. Config edit subject is the selected absolute config path; commit subject is D/COMMIT_EDITMSG. Outer message/config writes remain independent. |
| SSH command | Only for a selected SSH transport. GIT_SSH_COMMAND > core.sshCommand, both by presence. Empty is active. If neither exists, GIT_SSH/default ssh remains direct executable lookup. Use G1.6. |
| git:// proxy | Only for the selected git transport. GIT_PROXY_COMMAND, if present, overrides config; an empty environment value disables the proxy. For config, evaluate ordered core.gitProxy entries as below. A=[host, port], with omitted port represented by the known string `9418`. |
| Credential helper | Only for the existing HTTP/HTTPS helper role. Empty helper entries reset the list. Nonempty entries use G1.7; the `!` form does not get an operation positional argument. |
| Pager | `core.pager`, `GIT_PAGER` and `PAGER` do not execute because there is no TTY, even with paginate. |
| Hook or other direct role | Use the direct executable and shebang rules in [COMMANDS.md](COMMANDS.md). |

For proxy config only, use the first applicable entry in config encounter order.
Split its first literal ` for ` into command and host suffix. Without that
separator it applies to every host. A suffix applies when it equals the known
host, or follows a `.` boundary at its end; comparison is byte-for-byte. Match
against the parsed host without port. A matching command exactly `none` or empty
disables the proxy. Unknown endpoint/config applicability branches over the
possible first matching entries and the no-proxy case, retaining known outer
network roles. This is a specialized exception to last-scalar-wins. The selected
nonempty command is shell text.

For filters and textconv, replace every nonoverlapping literal `%f` in the
selected command with Q(p). For a filter, p is the selected W-relative spelling.
For textconv, p is the comparison name N defined in G1.5,
including a supplied name for blob content when W is absent. The prepared
input-file argument is assigned separately. For an explicit no-index comparison,
use the first supplied spelling for either side's textconv invocation. Other
percent sequences remain literal. Q encloses its input in single quotes and
replaces each `'` or `!` by closing the quote, adding a backslash and that
character, and reopening the quote. For example, Q(`a!b`) is `'a'\!'b'`.
An unknown p contributes a quoted opaque scalar at each substitution site; it is not concatenated as new shell
syntax. This scalar substitution is supported when the site is in an ordinary
unquoted shell word, including concatenation with known word portions. For an
unknown p at a site inside a quoted portion, comment, escape, here-document or
arithmetic expression, the resulting command text is relevant opaque config;
retain its wrapper and outer effects and the existing opaque command-body
roles. Do not guess an escaped filename or a harmless comment. Known p always
undergoes literal textual substitution followed by the normal shell parser.

### G1.4 Fsmonitor suffix

Add core.fsmonitorHookVersion as a relevant scalar for this role. A value that
parses as integer 1 or 2 selects that version. Other known integers and absence
select auto. A non-integer or opaque relevant value uses CONFIG_OPAQUE and both
version possibilities, without deleting independently known worktree reads.
Integer spelling uses the integer part of the boolean grammar in G2.4.

Version 1 has A=["1", O(last-monitor-timestamp)]; version 2 has
A=["2", O(last-monitor-token)]. Both have exactly two arguments. In auto mode,
analyze version 2 first and version 1 on its possible failure continuation. A
known successful status removes that failure continuation; an unknown status
does not. This is protocol fallback, not an iteration cap.

The JSON path-only index has no monitor-token/state field. A selected
nonboolean monitor is potentially invoked even for J=`[]`. Use the opaque token
defined above without assuming token absence or a token sidecar. The missing
token affects only consumers of its argument. A shell builtin that ignores
it creates no opaque path effect.

### G1.5 Diff/textconv suffixes

For `diff`, external diff and textconv start enabled. Each corresponding positive
or negative command-line switch updates its own flag in argv order. For show/log
they start disabled and require their explicit positive switch. Formatting flags
do not suppress these semantic attempted roles. No per-file
helper or attributes read is selected by a proven empty candidate set.

For each comparison, N is its known comparison name, including a supplied
repository-relative name from a blob description when W is absent. If that name
is unknown, N=O(comparison-name). Do not replace a known name merely because its
content is blob-derived. The explicit no-index rule below overrides N with its
first supplied spelling. For a known selected W-relative path p in ordinary
worktree-versus-index diff, N=p, L=O(old-input-file), and R=the absolute
spelling W/p. Keep that spelling for a missing file or symlink. The helper's
input projection generates no extra temporary-file paths or snapshot writes.
When the outer comparison supplies two explicit no-index paths, L and R are those absolute
spellings and N is the first supplied spelling. For any other reached
comparison, project each side independently from what the existing outer
comparison supplies. A side identified as a worktree side with known W and
known W-relative spelling p uses the absolute spelling W/p in that side's
L or R slot. If either is unknown, use O(old-worktree-input-file) or
O(new-worktree-input-file), as applicable. A blob-only old side has
L=O(old-blob-input-file); a blob-only new side has R=O(new-blob-input-file).
For a side not assigned an input by the preceding rules, retain any known
input-path spelling explicitly supplied by the existing outer comparison;
otherwise use O(old-input-file) or O(new-input-file), as applicable.
These distinct scalar names vary independently: equality is possible but not
required. Do not correlate the two paths merely because both sides are blobs.
This projection determines arguments only for already-selected comparisons;
it does not infer a new comparison, side kind, path or activation gate.
Known outer description and source reads remain.

For each comparison candidate, analyze the finite alternative suffix shapes:

```text
unmerged:       [N]
ordinary:       [N, L, O(old-id), O(old-mode), R, O(new-id), O(new-mode)]
other-name:     [N, L, O(old-id), O(old-mode), R, O(new-id), O(new-mode), O(other-name)]
with-header:    [N, L, O(old-id), O(old-mode), R, O(new-id), O(new-mode), O(other-name), O(header)]
```

The description schema does not encode merge stages, changes, rename pairing,
object IDs or mode fields. Therefore it does not select between these shapes;
none has an empty suffix. The other-name alternative has eight words and omits
the header. The with-header alternative has nine words. Use only these suffix
shapes. For an opaque candidate whose name and worktree input are unresolved,
those inputs are opaque scalars. The two generated environment values
GIT_DIFF_PATH_COUNTER and GIT_DIFF_PATH_TOTAL are opaque scalars.

Textconv has A=[L] for a supplied old side and A=[R] for a supplied new side,
in separate invocations, using the input projection above. Each invocation has
exactly one argument. Use the `%f` substitution in G1.3. Include both the
external diff and textconv roles when their respective gates are enabled.

### G1.6 SSH suffixes

This rule adds the relevant settings ssh.variant, GIT_SSH_VARIANT,
protocol.version and GIT_TEST_PROTOCOL_VERSION. Resolve the already selected
remote using the URL and rewriting rules above. Let H be user@host when a username
is supplied, otherwise host; let P be the explicit port, if any. The existing
outer network endpoint remains independently known. A host or repository path
beginning with `-` is a known transport failure before the helper. An unknown
component retains the possible successful helper path with opaque scalar data.

The remote command scalar R is the selected remote program text, then one space,
then Q(remote repository path). The program is `git-upload-pack` for
fetch/pull/clone and `git-receive-pack` for push, unless the outer operation's
recognized upload-pack/receive-pack/exec option supplies its value. Last
applicable value wins. This scalar is remote command data; only a locally
configured shell body that explicitly consumes it as code can execute it locally.

Select protocol V from protocol.version, then nonempty
GIT_TEST_PROTOCOL_VERSION, otherwise known `2`. Known values are exactly `0`,
`1`, `2`; another known value is a configuration failure before transport-helper
execution. An opaque value retains all three possible versions with
CONFIG_OPAQUE only where the uncertainty affects a role. For push, V=2 becomes
0. For the SSH variant, an active V>0 adds the pair
["-o", "SendEnv=GIT_PROTOCOL"] and sets GIT_PROTOCOL to `version=V`.

Select variant by GIT_SSH_VARIANT presence, then ssh.variant presence. Known
`auto`, `ssh`, `plink`, `putty`, `tortoiseplink`, `simple` have those meanings;
another known value selects ssh. Without an override, inspect the first token
of configured shell text using G0's static tokenization only for
variant detection, or the direct GIT_SSH/default executable spelling. The
ASCII-case-insensitive basename ssh/ssh.exe, plink/plink.exe, or
tortoiseplink/tortoiseplink.exe selects that variant. This inspection grants
neither executable trust nor a new canonical identity. All other names, empty
text and failed tokenization select auto. An explicitly selected `auto` also
proceeds directly to the probe below, skipping basename detection.
An opaque override/detection value retains the finite alternatives and the
appropriate configuration provenance.

For known V and variant, define these option vectors, in the displayed order:

| Variant | B |
| --- | --- |
| ssh | The V>0 pair above, followed by ["-p", P] only when an explicit port exists. |
| plink or putty | ["-P", P] when an explicit port exists, otherwise []. |
| tortoiseplink | ["-batch"], followed by ["-P", P] when an explicit port exists. |
| simple | []; an explicit port instead causes known failure before the connection helper. |

Connection suffix A is B + [H, R]. Auto first analyzes a probe with
A=["-G"] + B-for-ssh + [H], with the same SSH environment projection: for V>0
set GIT_PROTOCOL to `version=V` for the probe as well as the SSH connection.
For V=0, neither invocation generates an override, so any inherited value stays.
Its status chooses ssh on success or simple on failure; unknown status retains
both continuations. The probe uses the same
shell/direct role as the connection. It is an execution point even when the
simple continuation later rejects an explicit port. No remote-command operand
is appended to the probe.

Apply the general unknown-option rule to unsupported transport options,
including unlisted IPv4/IPv6 switches. Use only the SSH suffix shapes above.
Each unresolved port, host, repository path or selected program occupies its specified scalar
position, with existing consumer rules. Direct GIT_SSH gets the same A without
the `/bin/sh` constructor.

### G1.7 Credential helpers

For the existing credential.helper role, process entries in config encounter
order. Each nonempty value appends one helper. An empty value clears all earlier
helpers; later nonempty values can append again. This is a specialized exception
to last-scalar-wins. An opaque entry preserves known earlier/later helper
possibilities and adds the relevant configuration uncertainty; it does not prove
the list empty. Scoped credential helpers occupy their ordinary config encounter
positions. For context matching, a simple URL has the form
`http[s]://[USER@]HOST[:PORT][/PATH]`: scheme comparison is ASCII-insensitive;
USER, when present, contains only ASCII letters/digits or `._~-`; HOST contains
only ASCII letters/digits, dot or hyphen and is compared with ASCII case folding;
PORT is decimal 1..65535, defaulting to 80/443. PATH is compared literally,
including its leading slash, with no dot, trailing-slash or percent decoding.
An absent context path matches any path; a supplied username/path must equal
the corresponding remote component, and scheme/host/effective port must agree.
An absent remote path is the empty string. A bracketed address, password,
wildcard, percent escape, query, fragment, unsupported URL syntax or opaque
component in either compared URL has unknown applicability instead of a guessed
normalization. Unscoped helpers always apply. For unknown applicability,
include and exclude that entry on separate possible paths, applying empty-list
reset on its included path. Add CONFIG_OPAQUE only when this uncertainty affects
an active helper role. Use only the context matching rules specified here.

An active HTTP/HTTPS helper phase has a get pass in helper order, and possible
store and erase outcome passes. A get result may stop the remainder, but no
concrete credential output is assumed. Unknown output keeps the continuation to
later helpers. Store/erase use each retained helper in alternative success
and failure branches.

For a helper beginning `!`, remove exactly that initial marker, obtaining U.
For each operation OP, construct T=U + one ASCII space + OP and A=[]. OP is the
literal `get`, `store` or `erase`. The operation is shell source appended to U;
it is not `$1`, a quoted positional suffix, or an extra argument to `/bin/sh`.
Existing comments/quotes/operators in U therefore affect the appended text.
For `!f() { cat -- "$1"; }; f`, the final `f get` passes get to the function.
For `!echo "${1-unset}"`, no positional argument is supplied by Git.

Non-`!` path/name helpers are direct executables. Parse
their known text with G0's static word tokenization. The first word names
the helper; remaining words are literal helper arguments. If it contains `/`,
resolve it as a path against C; otherwise lookup `git-credential-` plus that word
in the explicit exec-path/PATH order. Append OP as one literal argument. A
malformed tokenization, empty first word or any of `;`, `&`, `|`, `(`, `)`, `<`,
`>` or LF outside quotes is relevant unsupported helper configuration: retain
any independently known executable attempt and opaque execution/body roles with
CONFIG_OPAQUE.
Do not execute the operator or guess a split. A known quoted operator is just
argument data. A bare helper value `cache --timeout=60` therefore selects the
direct `git-credential-cache` vector ending in ["--timeout=60", OP].

Use the explicit `!` form for shell syntax that needs interpretation. Keep the
opaque roles above for unsupported non-`!` text. Do not assume concrete
credential output.

### G1.8 Opaque positional data

Git fixes the arity of the suffix vectors it constructs. A shell alias instead
preserves the caller's remaining argv after the caller's shell expansion. When
caller-side splitting or expansion leaves that suffix length unresolved, preserve
its uncertainty under the same shell rules as body-side expansion. Preserve
feasible zero/nonzero constructor branches and their relation to that same
suffix. Keep an unresolved suffix length instead of replacing it with one
representative position or imposing a length cap. A single quoted opaque
scalar occupies exactly one position.
For each determined vector alternative, `$#` is its exact count and `"$@"`
initially expands to exactly those positions, including an opaque position that
might contain an empty string.
Known `shift` removes the prescribed positions under the existing shell rule;
it does not make the original count unknowable. A positional parameter beyond
the vector is unset, with the published shell treatment of unset parameters.
Ordinary parameter operators retain their existing meanings.

An opaque scalar does not cause effects merely because it is present. A fixed
path consumer after `--` retains its provenance; an opaque token where option
parsing remains possible uses DYNAMIC_OPTION. Unknown shell text uses the
published command-text/config consumer rule. An opaque exec argument fails an
exec rule that requires an argv pattern; an exec rule without an args field does
not inspect argument values. The body can still add its own opaque roles.

Do not substitute a guessed token, arbitrary iteration count or arbitrary
argv-length bound. In particular, `for x in "$@"` has the supplied finite list;
analyze each supplied word. If a helper body introduces unknown word counts
through unquoted splitting, glob expansion or command output, retain that
uncertainty under the shell rules. Apply the shell control-flow rules to helper
bodies, including supported loops. Git's argument construction supplies no
additional analysis bound or LIMIT condition.

## G2. Worktree selection for status and ordinary diff

### G2.1 Operation boundary and staging

This selection rule covers the listed status formats and ordinary worktree
`git diff` without revision operands, `--cached`/`--staged`, or `--no-index`.
For revision, cached/staged and no-index comparisons, use their description
or explicit-path roles. An empty revision array likewise does
not trigger a worktree scan. A bare repository stops a worktree-dependent
status/ordinary-diff form after executable/config attempts; it does not forbid
blob-only or explicit no-index comparisons.

For these two worktree forms, use this explicit model order:

1. Retain the outer shell's effects, Git executable attempt, repository discovery
   and relevant config-source reads. Parse recognized command options. A known
   unsupported option still uses the base UNKNOWN_OPTION rule; it is not a new
   successful short-circuit introduced here.
2. Resolve/validate the status display modes and supplied pathspec grammar/global
   settings below. The known failures explicitly named below stop before index,
   monitor, ignore traversal, attributes and content/helper selection. These
   recognized-value failures are known unsuccessful operations, not unknown
   options or arbitrary code. They add no new ask reason by themselves. These
   gates govern Git-internal roles only. The [SHELL-BASH.md](SHELL-BASH.md) external-command
   status rule still applies to the outer Git invocation, including outer `&&`
   and `||`; do not prune either outer continuation from an internal failure.
3. An explicit diff --output path retains its independent attempted write under
   the subcommand rules. Keep an already recognized explicit output role after
   a pre-selection failure in step 2 or an empty candidate set.
4. Read J. Classify it as complete or incomplete below. A missing description
   does not mean an empty tracked set. Then consider the applicable fsmonitor
   role independently of selection cardinality.
5. Apply pathspec filtering; attempt reads of all selected content candidates.
   Discover their attributes and active per-file helpers. Status untracked/ignore
   discovery is a separate names/config phase described in G2.5.

The semantic attempted reads are not suppressed by timestamps, diff equality,
`--relative`, name-only, quiet, raw, stat, porcelain or similar output formatting.
Those facts are not encoded in the textual index. Independently known effects
remain when another operand or child can fail, except at an explicitly stated
stage gate. A later helper failure does not erase earlier or other possible
successful-path effects.

### G2.2 Complete tracked set

An index item is valid when it is a nonempty string of normalized relative path
components, with no NUL, leading/trailing slash, empty component, `.` or `..`
component, or `.git` component. Administrative pruning also excludes an item
whose lexical absolute spelling W/p is inside D. This includes D equal to W or
an ancestor of W, where no tracked leaf is admissible. Apply that same pruning
to T, K, U and explicit positive-path additions below; a disjoint D adds no such
exclusion. Apply these rules to the snapshot's JSON index description.

For every valid item p, classify its literal snapshot entry at W/p before
following a final symlink. A directory entry expands to all known physical
non-directory descendants. Prune D and any `.git` subtree; do not traverse a
symlink as a directory. An ordinary file, symlink or absent
literal entry is a leaf candidate with spelling p. A directory with no such
descendants contributes none. Intermediate path resolution is deferred to the
eventual content read; do not expand an alias into a second metadata tree.
Deduplicate by W-relative spelling, then order by Unicode code point for the
purposes of per-candidate analysis.

A complete index is readable known JSON consisting entirely of valid items.
Its tracked universe T is exactly this expansion. `[]` proves T empty. Without
pathspecs select T across all W, even from a subdirectory. A pathspec filters T;
it does not add a known untracked file. Ordinary diff with `[]` and `-- secret`
therefore has no content candidate. Explicit `--no-index secret other` keeps its
separate two-path semantics.

For each selected leaf, perform a normal follow-final semantic read of W/p.
A tracked symlink can resolve outside W. A dangling target retains its attempted
read, and a cycle uses SYMLINK_LOOP/opaque read. Directory expansion never follows that link.
If the final read resolves to a directory, it does not recursively read its
children. Parent traversal, mode failures and the existing forty-link limit
retain their documented behavior. Absent tracked leaves remain attempted reads.

### G2.3 Incomplete index and the possible universe

J is incomplete when absent, unreadable, lacking supplied content, malformed
JSON, not an array, or an array with any invalid item. Retain its read attempt.
For a parsed array, retain and expand every valid item; never discard them
because another item is invalid. A malformed/non-array document supplies no
recoverable items: do not salvage strings from arbitrary JSON text.

Define K as the union of those retained item leaves and every known physical
non-directory snapshot entry under W, pruning D and `.git` subtrees and stopping
at symlinks. Hidden files are included. K uses literal W-relative spellings;
resolved targets outside W are not separately enumerated as tracking names.
These are all known leaves that can be selected from incomplete tracking data.

Apply the known pathspec predicate to K. Also retain explicitly named positive
literal paths and literal directory-prefix expansions as possible candidates
when J is incomplete, including an explicitly named absent leaf. Those
additions apply only to an incomplete J.

Unknown tracked names may remain beyond those finite known spellings. Define U
as possible leaf spellings after G2.2's literal-entry classification and directory
expansion, with the same item grammar and administrative exclusions. Remove every
known literal physical directory spelling as well as already materialized leaf
spellings. A final symlink remains a leaf; do not exclude it merely because its
target is a directory. Admissible absent leaves and unmaterialized descendants
remain separate possible names. Apply the same textual pathspec predicate to U.
If the resulting language is nonempty, retain one opaque content-path role
with CONFIG_OPAQUE in addition to known candidates.
If the predicate proves that language empty, add no opaque candidate. This is
a symbolic unknown-name universe, not a request to enumerate infinitely many
paths. With no pathspecs there is no further pathspec restriction on U. If
administrative pruning leaves no admissible leaf, U is empty. An exact exclusion
covering W can also make it empty. A known index `[]` does not have U at all.

For malformed/unsupported or opaque pathspecs, unresolved predicates range over
their possible selections; the known predicates still apply. Retain a known
candidate only if some such selection can retain it after every known exclusion
is applied. This also governs explicit positive-path additions above. An unknown
exclusion does not discard the restriction imposed by known positive items.
Apply every known exclusion to U as well; retain its opaque candidate only if
the resulting possible selected language is nonempty.

Apply the following membership-uncertainty rule to every materialized candidate
set: complete T, incomplete K and the explicit positive-path additions. Retain
the exact filename and attempted roles of each path selected in any possible
outcome. If unresolved predicates can change membership of any such path, add
one opaque read for that selection uncertainty, with the consumer reason
specified below. This rule applies even when J is incomplete and the selected
U is empty. The membership-opacity action ranges only over those materialized
paths; it does not introduce a generic unknown filename or a helper that no
possibly selected materialized path could select.

For complete T there are no unknown tracked names outside T. For incomplete J,
a nonempty selected U separately contributes its unknown-name role. If known
predicates prove both the materialized selected set and selected U empty, there
is no content candidate, selection-opacity read, selected-file attribute read
or per-file helper, even when the original T or K was nonempty and another
pathspec is unknown. A complete empty T has the same absence of per-file roles.
Independently active config, fsmonitor, explicit-output and status ignore-discovery
roles are unaffected by this selected-set result.

For all selection uncertainty in G2.3/G2.4, apply REASONS.md's consumer
precedence. Unknown repository-description data and unsupported known pathspec
grammar use CONFIG_OPAQUE when independently relevant. An opaque pathspec in a
fixed operand role preserves its originating reason, with the documented fixed
path-role fallback when it has none. For example, a quoted command-substitution
value after `--` retains COMMAND_OUTPUT; it is not relabeled CONFIG_OPAQUE.
While option-role parsing remains open, the existing DYNAMIC_OPTION rule still
applies. Opaque environment/settings values use their documented consumer rule
as well; later CONFIG_OPAQUE shorthand does not override that precedence. Do not
add a second generic condition for the same opaque value at the same consumer.
Independent unknown-description and selector conditions remain distinct and use
the existing final reason order. A selector whose uncertainty cannot change any
selected membership contributes no selection-opacity condition.

Materialized candidate reads and their possible attributes/helper effects use
the exact known filename, including when membership was uncertain. Only the
surviving unknown-name role from U uses the following generic handling: consider
known `.gitattributes` sources in all possible W ancestor directories plus
D/info/attributes, retaining opaque read/config roles where an unresolved name
can require them. A known selected helper body is analyzed with an opaque filename
scalar for this U role. If relevant unknown attributes can choose arbitrary
command text, retain the affected opaque execution/body roles; do not assume
those attributes select no driver. Inactive command phases remain inactive.

The symbolic universe defines possible names without requiring enumeration.
This selection rule sets no directory, candidate or language-state cap.

### G2.4 Pathspec environment, grammar and matching

The four pathspec settings are GIT_LITERAL_PATHSPECS (L), GIT_GLOB_PATHSPECS
(G), GIT_NOGLOB_PATHSPECS (N), and GIT_ICASE_PATHSPECS (I). Absent settings are
false. Each global CLI switch sets its own setting true and leaves the others
alone. The exact global option `--no-literal-pathspecs` sets L false. Unlisted
negative spellings follow the unknown-option rule. Process repeated CLI
switches in argv order after initial environment values. CLI overrides its
own setting, while different settings accumulate. Distinguish the parsed boolean
used for selection
from the exact environment bytes inherited by a child. A CLI switch writes only
its own corresponding variable to the literal string `1`, or `0` for
`--no-literal-pathspecs`. A variable not written by a CLI switch retains its
inherited value byte for byte, including noncanonical boolean spellings, invalid
text and opaque values. An absent unwritten variable remains absent; its default
false boolean does not create a child environment entry. The same propagation
applies when there are no pathspec operands: dormant text is not normalized or
validated merely to construct a child environment.

For boolean settings, accept case-insensitive true/yes/on and
false/no/off, the empty string as false, and a signed integer with optional
single k/m/g suffix (case-insensitive, multipliers 1024, 1024², 1024³). After
ASCII space/tab/newline trimming, the integer is decimal, leading-zero octal,
or `0x` hexadecimal; it must fit signed 32-bit after multiplication. Zero is
false, nonzero true. A missing config value for a boolean is true; a missing
environment setting is the stated default. Other known text is invalid in a
required boolean role. Opaque relevant values branch over possible settings
with CONFIG_OPAQUE, subject to the selection consumer precedence in G2.3.

With no pathspec operands, no pathspec setting is consumed for selection and T
is selected in full; a dormant invalid/conflicting setting alone creates no
selection failure. With at least one operand, consume the final settings before
J is read. Known G and N together are a recognized-value failure. Known L with
G or I is also a failure. L with N alone is allowed. These failures do not mean
UNKNOWN_OPTION: the option names are supported. Unknown settings retain possible
valid selection branches and their relevant opacity.

When L is true, every pathspec is literal, including a leading colon. Otherwise
recognize long magic `:(literal,glob,icase,top,exclude)PATTERN`, any subset/order
of those names with each name at most once; short `:/PATTERN`, `:!PATTERN`,
`:^PATTERN`; and either order of one `/` plus one `!` or `^`, before an optional
closing colon. The short scan stops at the first other character; repeated `/`
or a second exclusion marker is malformed magic. A standalone `:` denotes no
restriction only when it is the sole operand. Combining
it with another operand, an empty pathspec operand, or explicit literal+glob
magic is a known value failure before J. Unknown magic, malformed magic and
unsupported pattern syntax retain selection uncertainty with CONFIG_OPAQUE
when relevant under G2.3.

For an item without global L, per-item literal overrides global G; per-item
glob overrides global N. Per-item literal+glob is incompatible. Global I or
item icase folds ASCII A-Z only, preserving original path spellings. No locale,
Unicode normalization, filesystem case behavior or core.ignoreCase adjustment
is inferred. N without an item glob means literal matching while still allowing
colon magic. G without item literal means glob matching. Otherwise use default
wildcard matching.

The item's base B is C when C lies within W, otherwise W for an explicit
worktree. top or a leading `/` changes B to W. The leading slash is a model
root marker, not an outer-namespace absolute path. Normalize `.` and `..` in the
literal prefix before the first active wildcard; an escape above W has no match.
This normalization can move B upward within W (for example `../a` from W/sub).
A literal `.` or an empty pattern after valid magic names that base subtree.
Components `.` or `..` after an active wildcard are unsupported pattern syntax
and retain selection opacity. The prefix is resolved textually, not through
snapshot symlinks.

Apply the following predicate to W-relative candidate spellings:

* Literal mode matches the normalized named path and its descendants at `/`
  boundaries. A wildcard-free item in either other mode uses this same rule.
* Default wildcard mode matches the entire base-relative candidate with
  POLICY.md's argument-string pattern atoms: `*` can cross `/`; adjacent stars
  do not denote a variable-length argument list. Escaping/brackets retain that
  documented grammar. Also test proper ancestor spellings; an ancestor match
  admits its descendants.
* Glob mode uses POLICY.md's path-pattern atoms: `*` does not cross `/`, and a
  whole-component `**` can. Match the whole base-relative spelling, also testing
  proper ancestors. An ancestor match admits its descendants.
* A non-top positive item cannot match outside its normalized base. Union all
  positive matches. If all items are excludes, start with the whole tracked
  universe across W, not just C's subtree. Apply all exclusion predicates last;
  exclusion wins independently of argv order. An exclude's own base/top flags
  still control what it removes.

A known unmatched pathspec adds neither a speculative content read nor opacity.
Selection precedes canonical content resolution. Distinct lexical names reaching
the same canonical target deduplicate only according to the base effect rules.

### G2.5 Untracked metadata, ignore sources and attributes

For status, the final CLI `--untracked-files` value overrides
status.showUntrackedFiles; absent config defaults to normal. Bare
`--untracked-files` means all. Accept no/normal/all and boolean spellings from
G2.4, with true meaning normal and false meaning no. A known invalid selected
CLI or config value is a recognized configuration/option-value failure at
G2.1 step 2; it is not silently ignored. `--ignored` defaults to no, its bare
form means traditional, and explicit accepted values are no/traditional/matching.
The last CLI occurrence wins. A known invalid value or matching combined with
untracked-files=no is a known failure at the same stage. Opaque values retain
the possible enumeration phases with their relevant configuration provenance.

When untracked mode is normal/all, or ignored mode is traditional/matching,
enumerate physical names/metadata under W. Include hidden names; prune D and
`.git` subtrees; stop at symlinks. No content read of a reported untracked file
is introduced merely by enumeration. Untracked symlink targets and cycles are
not resolved for name reporting. Normal/all changes grouping, not these content
effects. Pathspecs filter reported names, but this conservative model discovers
the ignore sources across the physical W tree before that output filtering.

During this active phase, attempt the following source reads:

* D/info/exclude when its snapshot entry is present.
* A nonempty selected core.excludesFile path, even when absent; expand supported
  home notation, and resolve a relative value against C. A present empty value
  disables this source without fallback. If unset, use nonempty
  XDG_CONFIG_HOME/git/ignore, otherwise nonempty HOME/.config/git/ignore, when
  present in the snapshot. If neither nonempty base exists, omit the default
  source. An opaque required base/path retains its existing provenance, or
  CONFIG_OPAQUE when its origin is the omitted/opaque configuration, for the
  affected read role.
* `.gitignore` in every known physical directory of W, when present, including
  W itself. Prune D/`.git` and do not descend a final symlink. Resolve each actual
  source read using the published follow-final resolver; a symlink that names
  an ignore file is not exempt from its canonical read/loop rule.

Existing directory accessibility rules govern traversal; no failed search grants
access to descendants of that directory. Use the discovery reads listed above.
Their pattern bytes do not filter tracked T or choose executable helpers. Unknown
ignore-file content alone therefore adds no CONFIG_OPAQUE execution/path role
beyond the known source read. An unknown source path retains its opaque read
role. Compute effects without reproducing the status listing. Disabling this
enumeration phase suppresses its implicit ignore-source reads. An explicitly
tracked ignore file can still be a selected content read.

Attributes differ from ignore data. For each selected content path, retain the
root-to-parent `.gitattributes` order and D/info/attributes last. A worktree
attribute source uses its own lexical containing directory in W as the pattern
base; D/info/attributes uses W. Apply the ordered path-pattern grammar to the
selected lexical spelling relative to that base, before following the selected
content path. Do not change that base to a symlink-resolved attribute file's
parent. Read each present source through the normal resolver and retain its
source order. Only an active outer phase consumes a resulting filter/textconv
command. With T proven empty, no selected-file attributes, external diff, textconv or filter
invocation occurs. Fsmonitor, config reads, explicit --output and active status
ignore discovery can still occur. An incomplete selection uses G2.3, not the
empty-set shortcut.

## G3. Examples

Assume W=/work, C=/work, readable repository configuration and known snapshot
entries where named. Program names resolve to their trusted catalogue identities
unless a row specifies a different resolution. Examples that analyze the Git
command body assume its resolved wrapper reaches the modeled `-c` shell in
G1.1. Effects are subject to the supplied policy.

| Command or configuration | Behavior |
| --- | --- |
| `git status --porcelain`, J=`[]`, `/work/secret` present | No secret content read. Normal untracked metadata and applicable ignore-source reads still occur. No selected-file attributes or diff/filter helper. |
| `git diff -- secret`, J=`[]` | Empty tracked selection; naming secret is not a two-file no-index read. |
| `git diff --no-index /work/secret /work/other` | The two explicit content roles remain, independently of J. |
| `git diff`, J=`["link"]`, link -> `/private/value` | The selected semantic read resolves to `/private/value`; a link cycle contributes SYMLINK_LOOP/read. |
| `git status --porcelain`, J=`["a", 7]` | Keep a; incomplete tracking also admits other physical leaves and an opaque unknown-name role. No invalid-item-to-empty shortcut. |
| `git -C /work/sub diff`, J=`["a","sub/b"]` | With no pathspec, both tracked spellings are selected. `-- b` selects sub/b; `-- ':(top)a'` selects a. |
| `GIT_GLOB_PATHSPECS=1 git --noglob-pathspecs diff -- a` | Both global bits remain true: known pre-index conflict, not last-wins. |
| `git --literal-pathspecs --noglob-pathspecs diff -- 'a*'` | Compatible literal mode; the star is literal. |
| `git --glob-pathspecs --noglob-pathspecs diff` | With no pathspec operand, the dormant settings do not by themselves restrict or fail selection. |
| `git -c core.fsmonitor='cat /private/probe' status --porcelain`, J=`[]` | Monitor activation survives empty selection. Its known cat read remains, and the exact suffix has version plus one opaque token. |
| `git -c alias.peek='!cat' peek /private/value` | Wrapper vector is `["/bin/sh","-c","cat \"$@\"","cat","/private/value"]`; shell/cat exec and the selected read are analyzed. |
| `credential.helper=!echo "${1-unset}"` during get | T is `echo "${1-unset}" get`; A=[]; Git did not supply positional 1. |
| `credential.helper=!f() { cat -- "$1"; }; f` during get | T ends in `f get`; the function receives a known get argument. |
| `GIT_EXTERNAL_DIFF=` with a selected ordinary candidate | Empty occupies the slot. The seven-word alternative supplies `"$@"` as the command text to the modeled `-c` shell. |
| `/bin/sh -> /usr/bin/dash` | Resolve `/usr/bin/dash` and apply G1.1, including any supported interpreter dispatch for its file. An unmodeled body uses UNKNOWN_PROGRAM. |
