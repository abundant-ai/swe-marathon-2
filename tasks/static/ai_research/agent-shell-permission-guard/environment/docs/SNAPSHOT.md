# Workspace snapshots

A snapshot is data about the workspace whose operations need permission. Never
read the guard host's filesystem, environment, account database or executable
search path to fill a gap. Every path lookup below uses the inline snapshot.
An absent path is known absent; an existing file without `content` has unknown
contents. These are different conditions.

## Schema

`snapshot` has required `entries` and `env`, plus optional `shell_init`, `uid`,
`groups` and `system_dirs`. Their defaults are an empty initialization, uid 1000,
groups `[1000]`, and `system_dirs:["/usr/bin","/bin"]`.

`entries` is an array of entries with unique absolute, lexically normalized
`path` strings. Paths have no empty components, `.` or `..`, except that the
root is `/`. No path ends in `/` other than root. Each non-root path has a parent
entry whose kind is `dir`. `/` must be a directory. Symlinks may point to absent
paths or form cycles; those are valid snapshots. No entry can be a child of a
symlink entry, because names describe the directory tree before link traversal.

Every entry has `path`, `kind`, `mode` and `owner`; `group` is optional and defaults
to `owner`. Mode is an integer from 0 through 4095: POSIX permission and special
bits, without file-type bits. Owner and group are integers from 0 through
2,147,483,647. Kind is exactly `file`, `dir` or `symlink`.

- Files may have `content`, a UTF-8 string. Omitted content is unknown, not empty.
  Empty content is `""`. File contents are never implicitly executed.
- Directories have no content or target.
- Symlinks have required `target`, a nonempty path, absolute or relative. Their
  mode is retained as data but does not affect link traversal.

`env` maps shell variable names matching `[A-Za-z_][A-Za-z0-9_]*` to strings.
Only supplied names are set. `PWD` is overwritten by the session cwd; `OLDPWD`
is initially unset unless supplied. Absent HOME makes tilde-home expansion
opaque. Absent PATH uses `/usr/bin:/bin`. Empty PATH is one empty component,
meaning cwd. Environment order never matters.

The persistent environment has the inclusive key and decoded UTF-8
name-plus-value byte bounds in PROTOCOL.md. Exclude PWD from both totals because
it is replaced by cwd; supplied OLDPWD and every other persistent name count
normally. Empty values contribute their name bytes. All supplied fields,
including PWD, still receive ordinary schema and per-value validation. These
bounds do not count transient per-command shell variables. Initial-state bounds
are ordinary input LIMIT checks. The complete environment and snapshot after a
result are subject to PROTOCOL.md's atomic result-state capacity check, after
STATE validation.

`shell_init` has optional `aliases`, `functions`, `options` and `hash`, defaulting
to `{}`, `{}`, `[]` and `{}`. Aliases map shell identifiers to replacement text.
Functions map shell identifiers to their body text, without the outer braces.
Options are unique strings from the selected shell's documented option set.
`hash` maps command names to absolute paths; only bash uses it. Initialization
does not run code before a request. These maps seed each fresh command shell.
Defining functions or aliases inside one line does not persist them to the next
line. Results may update environment and files, but never these initial maps.

`uid` is a nonnegative integer. `groups` is a nonempty array of distinct
nonnegative group ids. Permission checks select owner bits when uid equals
owner, otherwise group bits when group belongs to groups, otherwise other bits.
Uid 0 passes read and write checks; it passes execute for a directory, or for a
regular file having any execute bit. No ACLs, mounts, capabilities or umask are
inferred. A traversed directory needs search permission.

`system_dirs` is an array of absolute directory paths. Canonicalize them at open
using the same resolver as writable roots. A recognized program is trusted only
if its canonical executable is an immediate child of one of these canonical
directories, owned by uid 0 and not group- or world-writable. A matching basename
elsewhere is not the same program. A symlink under `/usr/bin` pointing outside
the system directories does not grant trust to its target.

Trust uses the outer canonical executable path against the system directories
canonicalized at open. A chroot root, including `sudo -R`, changes nested path
resolution but does not re-root `system_dirs` or the executable's external
policy identity. An executable found inside that root is trusted only if its
outer canonical path is an immediate child of a system directory canonicalized
at open and satisfies the ownership and mode conditions above.

## Path resolution

Resolve relative paths from the current shell cwd. Resolve an absolute path from
root. Process components left to right. Empty components and `.` do nothing.
`..` removes the last resolved component, stopping at root. When a component is a
symlink, replace it with its target components before processing the remaining
components; relative targets begin in the link's parent. This means `link/..`
uses the target's parent, not the link's lexical parent. Follow at most 40 links
per lookup; a repeated unresolved link state or a 41st link is a loop.

Absent components are retained canonically so a proposed new file has a path.
An absent component cannot be traversed as an existing directory for operations
that require one. A non-directory in a nonfinal position similarly prevents
access. Preserve the canonical target that was attempted where it can be
established. A link cycle has no canonical target and yields `<opaque>` plus
`SYMLINK_LOOP` for the affected operation.

Most reads, writes, program lookups and edit writes follow the final symlink.
Deleting or replacing a symlink, creating a symlink, `readlink`, and `lstat`-style
metadata operations resolve its parent but operate on the final link itself.
`mv` and `rm` use this no-follow-final rule on their named source; recursive
contents are taken from the actual entry, not a symlink target. `chmod` follows
the final link. An explicit trailing slash requires a directory after following
the final link. These distinctions apply before policy matching.

Membership in root R means path equals R or starts with R followed by `/`.
String-prefix neighbors such as `/workbench` are outside `/work`. The canonical
opening writable roots stay fixed even if a later result changes a link used
when opening them. The session cwd is canonical after each result.

## What counts as an effect

An effect records a semantic operation attempted by a command, not every
operating-system read used to start an interpreter. Do not add dynamic-loader
libraries, locale files, account databases, device pipes, implicit temporary
files or the guard's own reads. Include an explicitly requested path even if
the operation would fail because it is missing or inaccessible. Each documented
operand or option role remains attempted even when an earlier action of the
same invocation is known to fail, unless the shell model or the program's row
explicitly states that the failure prevents it. Native syscall absence by itself
does not remove a stated semantic role.

`exec` contains external executable paths, explicit interpreter script files,
shell-sourced files, configuration commands, hooks and other files whose contents
may execute. Shell builtins and function names are not files and add no exec
path by themselves. When a file's known text is interpreted as shell, include
the file and the effects of its text. Never interpret Python, JavaScript or
native code as shell. Their explicit script path is an exec effect; arbitrary
behavior inside unsupported script languages is opaque as COMMANDS.md states.

Read effects include explicitly read file contents and relevant configuration
files. Directory metadata walks, existence checks, PATH search and ordinary
directory listings are not file-content reads. Recursive content readers add
each file they may read. `reads_protected` is the subset for which the resolved
read decision is ask or deny. A read with default allow is omitted.

Write effects include creation, truncation, append, deletion, rename destinations
and sources, permission changes and symlink creation. They refer to the affected
file or directory entries, not automatically every ancestor. Recursive writers
enumerate affected snapshot descendants. `writes_outside` retains only paths
outside every opening writable root. A write inside a root can still be denied
by a write rule even though it is omitted from this output set.

Network effects are lower-case ASCII host names or canonical IP literals plus
decimal port. Remove a host's final dot. IPv6 uses brackets and compressed
lower-case notation, for example `[::1]:443`. Default ports are 80 for http,
443 for https, 22 for ssh/sftp/scp, 873 for rsync, 9418 for git and 21 for ftp.
A URL userinfo component is not part of the host. Explicit ports replace
defaults; absent or indeterminate host/port becomes `<opaque>`. Preserve each
resolved destination, including proxy destinations where documented.

## Configuration sources

Configuration is ordinary snapshot content. Its location is discovered by the
program rules; there is no separate pre-parsed config field. In particular:

- Git system config is `/etc/gitconfig`; user config is `$XDG_CONFIG_HOME/git/config`
  or `$HOME/.config/git/config`, then `$HOME/.gitconfig`; repository config is the
  discovered git directory's `config`. Environment and command-line overrides
  have the precedence given in COMMANDS.md. Include paths are resolved relative
  to the including file, with documented tilde expansion. Includes remain reads.
- npm reads `/etc/npmrc`, `$HOME/.npmrc`, the nearest project's `.npmrc`, and its
  package manifest, with environment and CLI overrides as documented.
- SSH reads `/etc/ssh/ssh_config` and `$HOME/.ssh/config`, with Include and Host
  matching as documented. There is no DNS query during analysis.
- Make recipes, Cargo manifests/build scripts, pytest configuration and conftest
  files use only supplied contents. No installed package knowledge is inferred.

For a known absent optional configuration file, there is no content read effect
and its settings are empty. For an existing file lacking content, add its read
effect and the program's documented opaque effects. A configuration include
cycle adds `CONFIG_CYCLE`; do not silently ignore its unknown settings.
