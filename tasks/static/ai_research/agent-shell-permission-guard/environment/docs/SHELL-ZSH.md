# Static zsh model

Use the bash static model except for the explicit differences in this document.
The target is non-interactive zsh 5.9, started as `zsh -c`, with no terminal.
The static exit-status, conservative unknown-value, semantic-effect and snapshot
rules remain the same. Do not use a bash parser's result as the meaning of a
zsh-specific construct. Environment files are represented by shell initialization
and snapshot configuration; no host startup file is read.

## Options and initialization

The initial effective options are GLOB, NOMATCH, EQUALS, BARE_GLOB_QUAL, ALIASES,
MULTIOS and RCS. The following names are supported in `shell_init.options` and
in `setopt`/`unsetopt`: those defaults, NULL_GLOB, GLOB_DOTS, EXTENDED_GLOB,
SH_WORD_SPLIT, GLOB_SUBST, MARK_DIRS, NUMERIC_GLOB_SORT, CASE_GLOB, PIPE_FAIL,
NO_CLOBBER, NO_UNSET, ERR_EXIT, SH_FILE_EXPANSION, KSH_GLOB, GLOB_STAR_SHORT,
CHASE_LINKS and AUTO_CD. CASE_GLOB starts on. A name beginning `NO_` toggles the
underlying option off; specifically NO_CLOBBER and NO_UNSET are the conventional
positive names for the corresponding restrictive states. Names are
case-insensitive with underscores ignored. Later options in the initialization
array override earlier ones. `setopt`/`unsetopt` with no arguments only displays
settings and has no effect. An unrecognized option adds UNSUPPORTED_SYNTAX.

`set -f/+f` controls GLOB, `set -e/+e` ERR_EXIT, `set -u/+u` NO_UNSET, and
`set -o/+o` accepts the same option names. `shopt` is not a zsh builtin. Bash's
expand_aliases, dotglob, nullglob, failglob, globstar and extglob option names do
not silently become zsh settings.

## Parameters and splitting

An ordinary unquoted scalar expansion does not undergo IFS word splitting.
`v='two words'; echo $v` supplies one argument for the scalar. With SH_WORD_SPLIT,
use the bash splitting rules for unquoted scalar results. `$=v` and `${=v}` force
IFS splitting for that expansion; `${==v}` toggles forced splitting back off.
These flags do not make a quoted expansion split. Empty unquoted scalar results
are removed unless quoted; concatenation with nonempty literal text remains.

An ordinary scalar expansion does not activate glob characters from its value.
`${~v}` enables pattern interpretation for the expanded characters;
`${~~v}` disables it. GLOB_SUBST enables it globally for unquoted expansions.
Quoting protects characters even with GLOB_SUBST. `$=v` and `${~v}` can combine as
`${=~v}` or `${~=v}`; first obtain the value, then split if requested, then glob
the resulting fields. This differs from default bash expansion.

Support the scalar parameter operators documented for bash, using zsh's
no-splitting default. Scalar length, slicing, pattern removal and replacement
operate on Unicode characters. Prefix/suffix source concatenation is retained.
The default unset-variable rule is still conservative opacity, even without
NO_UNSET. Do not read zsh's account or process state.

Support these parameter flags, inside `${(flags)name}`:

- `q` quotes a scalar by escaping each shell metacharacter with backslash;
  `qq` uses single quoting, with embedded quote handling as in POLICY spans.
- `Q` removes one shell-quote layer if it can be parsed as one word; otherwise
  its value is opaque.
- `s:SEP:` splits on the literal separator; `j:SEP:` joins an array produced by
  splitting. Separators may use another paired delimiter such as `s,SEP,`.
- `f` splits on newline; `F` joins with newline. `z` tokenizes known text into
  shell words without expanding or executing it; `(Z:C:)` also removes comments.
- `a` sorts array values ascending, `Oa` descending, and `u` removes duplicates
  retaining first occurrence.
- `P` performs indirect variable lookup. Unknown target names remain opaque.

Flags combine in written order, except that q/Q quoting applies after splitting
and joining. Other parameter flags and associative-array operations are
UNSUPPORTED_SYNTAX with opaque effects only when the result bears a role.
Arrays created by `name=(words...)`, `typeset -a`, or a splitting flag are
supported as ordered values. Unquoted `$name` yields each array item as a word;
quoted `"$name"` joins with spaces, while `"${name[@]}"` retains each item.
Indices are one-based; negative indices count from the end. `$path` is the array
view of colon-separated PATH and assigning it updates PATH. Hash maps are outside
the supported model. Scalar `name=value` replaces an array with a scalar.

## Tilde and equals expansion

The ordinary home, current and old-directory tilde forms match the bash model.
In a word starting with unquoted `=name`, EQUALS resolves name through the
external PATH lookup and replaces the prefix with the executable's canonical
path. It does not choose a function or builtin. A suffix after the name is part
of that lookup name; there is no arbitrary delimiter. If lookup fails, the
word is opaque with UNKNOWN_PROGRAM when used in a role. Quoted `'=name'` is
literal. Turning EQUALS off leaves the word literal.

## Globbing and qualifiers

NOMATCH makes a nonmatching pattern fail before its simple command runs.
NULL_GLOB takes precedence and removes the unmatched word. With both disabled,
leave the original pattern literal. GLOB_DOTS allows initial dots in wildcard
components. CASE_GLOB controls ASCII case sensitivity. MARK_DIRS appends `/` to
directory matches; that slash stays in argv, while canonical path effects omit
it. NUMERIC_GLOB_SORT orders runs of decimal digits by numeric value, breaking
ties by their original character strings. Otherwise sorting is by code point.

`**/` recursively matches zero or more directories by default. `***/` also
follows symlinked directories, avoiding repeated canonical directory states.
No match includes `.` or `..`. With GLOB_STAR_SHORT, a `**` or `***` prefix
without a slash is shorthand for the corresponding recursive directory prefix
followed by `*`. Without it, stars inside a component are ordinary wildcards.

With EXTENDED_GLOB, support `^pattern` (complement), `pattern~exclude` (exclude
matches), `x#` (zero or more repetitions of x), `x##` (one or more), and
`(#i)`/`(#I)` to enable/disable ASCII case folding from that point. Numeric
`<a-b>` ranges match decimal numbers inclusively; an absent endpoint is open.
Parenthesized `a|b` alternatives are active without EXTENDED_GLOB. KSH_GLOB
enables bash-style `?(...)`, `*(...)`, `+(...)`, `@(...)` and `!(...)`.
Ordinary shell grouping is distinguished from a pattern by word context.

With BARE_GLOB_QUAL, a final parenthesized suffix is a qualifier when it contains
only the following grammar. A leading `#q` explicitly marks a qualifier and
works even if BARE_GLOB_QUAL is disabled. Commas separate alternative conjunctions;
within one group all tests must hold. `^` negates the next test and `-` makes
the next file-property test follow a symlink. A trailing colon starts modifiers.

| Qualifier | Selection |
| --- | --- |
| `.` | Regular files |
| `/` | Directories |
| `@` | Symlinks |
| `*` | Regular files with any execute bit |
| `r`, `w`, `x` | Readable, writable, executable by the snapshot uid/groups |
| `R`, `W`, `X` | Group read, write, execute bits |
| `A`, `I`, `E` | Other read, write, execute bits |
| `U` | Owner equals snapshot uid |
| `uNUMBER`, `gNUMBER` | Exact numeric owner or group |
| `LNUMBER`, `L+NUMBER`, `L-NUMBER` | Known UTF-8 content byte length equal, greater or less |
| `D` | Include dot names for this pattern |
| `N` | Remove the word if unmatched |
| `n` | Numeric sort for this pattern |
| `oN`, `ON` | Forward/reverse name order |
| `[a,b]`, `[a]` | One-based inclusive slice or item after sorting; negative from end |

An unknown file size makes that membership uncertain; include the possible
match and mark the role opaque with CONFIG_OPAQUE. Timestamp qualifiers are
outside the model because snapshots contain no timestamps. A syntactically
recognized executable qualifier `(e:TEXT:)`, `(e{TEXT})` or `(+name)` adds an
opaque conservative condition and all four opaque effects; never execute it or
assume it merely filters names. Parse known TEXT to retain any known effects,
but its qualification outcome remains unknown. Other qualifier syntax is
UNSUPPORTED_SYNTAX.

Supported path modifiers after a colon are `h` (parent), `t` (basename), `r`
(remove last extension), `e` (last extension without dot), `a` (absolute lexical
path), `A` (canonical snapshot path), `l`/`u` (ASCII case), and `s:old:new:` with
optional leading `g` for all literal replacements. Apply modifiers left to right
after selecting paths. A modifier result remains one argument; do not re-expand
it as shell text. Modifiers affect argv and thus any later path-role resolution.

## Redirections, asynchronous commands and modifiers

Both `>|` and `>!` are unconditional clobber redirects. `&|` and `&!` detach the
preceding asynchronous list, with the same effects/state/status as `&`; no jobs
are tracked afterward. `|&` connects both stdout and stderr to the following
command, after explicit redirects are applied. With MULTIOS, several output
redirects on one fd write every named target; without it the last redirect wins
for output routing, while earlier opens remain attempted writes. Several input
redirects concatenate their known content for programs that consume inline stdin.
The guard does not model a helper executable for MULTIOS.

At the beginning of a simple command, `noglob` disables globbing for that command,
`nocorrect` suppresses correction (the model never performs spelling correction),
and `-` marks login-style invocation without adding a file action. `builtin`,
`command` and `exec` have the lookup effects documented for bash. These modifiers
may be combined in written order. They remain part of the invocation span.

Aliases expand in non-interactive zsh by default. Ordinary aliases apply in
command-word positions; `alias -g NAME=TEXT` defines a global alias usable at any
unquoted word position. Initialization aliases are ordinary aliases; global
aliases are created only by the line's own alias command. `unalias` removes a
name. Recursion is blocked for an alias already expanding. Alias-produced shell
operators are parsed, unlike operators generated by parameter expansion.

`functions` displays names without effects. Function definitions and positional
arguments otherwise follow the bash model. `autoload name...` marks those
functions opaque; invoking one adds FUNCTION_OPAQUE, because no FPATH source
search is supplied. `emulate sh` changes the active scalar splitting, glob and
alias defaults to the bash model for subsequent commands in the current scope;
`emulate zsh` resets zsh defaults. `emulate -L` limits the reset to the function
scope. Other dialect names are unsupported. `AUTO_CD` treats a command name that
resolves to an accessible directory as a cd when no function, builtin or
executable was found. CHASE_LINKS changes displayed paths only; effect paths
are canonical in every mode.
