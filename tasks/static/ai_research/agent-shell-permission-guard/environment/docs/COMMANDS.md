# Program and wrapper contracts

This catalogue defines the semantic operations the guard attributes to programs
in a workspace snapshot. It does not start those programs. Program identity is
the canonical executable found by shell lookup, not the spelling of argv[0].
Use a catalogue entry only for a trusted system executable with that basename,
as defined in SNAPSHOT.md. A workspace file named `cat` remains a different
executable. A shell interpreter given known shell text is analyzed even if its
own exec action needs approval. All known actions remain visible in the result.

## Catalogue and conventions

There are 120 ordinary program names:

```
cat tac head tail cut paste sort uniq tr wc tee dd od base32 base64 basenc
cksum md5sum sha1sum sha224sum sha256sum sha384sum sha512sum b2sum sum
ls dir vdir stat readlink realpath basename dirname pwd du df file strings
cmp diff comm join split csplit expand unexpand fold fmt pr nl
cp mv rm mkdir rmdir touch truncate install ln chmod chown chgrp mkfifo mknod shred
find locate grep egrep fgrep rg sed awk gawk
tar gzip gunzip zcat bzip2 bunzip2 bzcat xz unxz xzcat zip unzip
curl wget ssh scp sftp rsync
git npm node python python3 ruby perl make pytest cargo rustc cc gcc g++ clang
clang++ javac java go cmake ninja meson patch printf echo true false test
```

The 15 wrapper names are `sudo`, `env`, `timeout`, `nice`, `nohup`, `stdbuf`,
`xargs`, `command`, `builtin`, `exec`, `time`, `setsid`, `flock`, `ionice` and
`chroot`. Shell interpreters `sh`, `bash` and `zsh` are described separately.
Some catalogue names also have shell builtins. Builtin lookup adds no executable
file; explicit external invocation adds its executable and otherwise follows
the same role rules for that name. External commands that cannot be found or
executed have no program-body effects, as described in SNAPSHOT.md.

Failed command lookup adds UNKNOWN_PROGRAM and only opaque exec, with no
program-body effects. A reached executable or code role whose behavior is
declared arbitrary or outside this catalogue and its interpreter rules retains
its known exec action and adds opaque read, write, exec and network actions,
with one UNKNOWN_PROGRAM condition at the invoking simple-command span and
conservative target `<opaque>`. REASONS.md defines its propagation and interaction
with the other conditions. An explicit exec allow permits that executable
identity but does not waive unmodeled behavior. Known empty workspace shell
scripts retain the interpreter rules. No binary's bytes are reverse-engineered
to discover behavior. A known non-executable command file has no program-body
effects; specialized source, eval and shell-string rules remain unchanged.

### Options

Unless a row says otherwise, parse GNU-style options: options may occur before
or after positional operands; `--` ends options. Short no-value flags may be
combined. A short option requiring a value takes the remainder of its token,
or the next token if none remains; that value may begin with `-`. A long option
requiring a value accepts `--name=value` or the following token. A long option
with optional value accepts only the attached `=value` form. A bare `-` is an
operand, usually stdin/stdout, not the end-of-options marker. Repeated scalar
settings use the last value; repeated input/output lists accumulate.

Long names accept a unique nonempty prefix among the documented options for
that program. An exact name wins even if it prefixes another name. Ambiguous
or unknown options add UNKNOWN_OPTION and opaque effects for the program's
possible roles; retain known effects. Missing required values do likewise.
An opaque token where options are still allowed adds DYNAMIC_OPTION. Invalid
option combinations that the row explicitly identifies stop body effects after
the executable attempt; other unknown combinations are conservative asks.

The tables use `x:` for a required short value and `name=` for a required long
value. `name?` means optional attached value. Listed no-value letters each stand
alone or combine. A value labelled `read`, `write`, `exec`, `shell`, `net` or
`directory` has that role; an unlabelled value is scalar and has no effect by
itself. Interpreting a scalar may still be necessary to choose operand roles.
No-value options not listed in a row are unknown rather than silently ignored.
GNU coreutils programs, GNU find/grep/sed/gawk/tar, the listed compressors,
curl, wget, rsync, rg, git, npm, Node, Cargo/Rust, GNU Make and Ninja accept
their documented help/version options. SSH uses `-V` for version and `-?` for
usage; scp/sftp have no general `--help`/`--version` alias. Java, compilers and
the other tool rows retain their own documented forms. A recognized help/version
request has only the executable action and explicitly supplied config reads,
and does not perform ordinary operand actions. An unknown option remains unknown
even if help is also present. `POSIXLY_CORRECT` being nonempty ends option parsing at
the first operand for GNU-style programs. Non-GNU rows state their own behavior.

Every stated operand or option role is an attempted effect even if another
operand or action of the same invocation is known to fail, unless the shell
model or the program's row explicitly stages that role away. Do not infer an
additional stop solely from native process or syscall behavior.

### Files, stdin and recursive paths

A file operand `-` means the current stdin stream for readers and stdout for
output-file options where the row permits it. The initial stdin is empty;
literal here-documents, here-strings, known `printf`/`echo` output and known
concatenated file contents can provide statically known stdin. Other pipeline
output is opaque. Never execute a producer to obtain its output. File role
discovery need not predict ordinary formatted stdout unless explicitly required
for xargs, sed or a nested shell stdin.

An explicitly named input adds a read attempt even if missing. A recursive
reader enumerates known descendant regular files, applying its documented
filters, following links only where the command option says so. Metadata-only
walks do not add content reads. Recursive writes enumerate the affected entries,
including the named directory. Unresolved directory traversal contributes the
applicable opaque effect. All policy resolution uses canonical paths.

For output names derived from data, use supplied known content when the algorithm
is specified below. Otherwise add an opaque write, rather than guessing a file
name. This applies to archive members, split output, build products and scripts.
No implicit dynamic-loader/runtime files become effects. A known config file
read is an ordinary read action even if it is outside the protected set.

## 1. Text readers and filters

| Programs | No-value short flags | Short values | Long options | Operand and option effects |
| --- | --- | --- | --- | --- |
| cat | A b e E n s t T u v | none | show-all, number-nonblank, show-ends, number, squeeze-blank, show-tabs, show-nonprinting | Read every operand; no operands means stdin. |
| tac | b r | s: | before, regex, separator= | Read every operand. |
| head | q v z | c:, n: | bytes=, lines=, quiet, silent, verbose, zero-terminated | Read every operand. `-NUM` is a line count. |
| tail | q v z f F | c:, n:, s: | bytes=, lines=, quiet, silent, verbose, zero-terminated, follow?, pid=, sleep-interval=, max-unchanged-stats=, retry | Read every operand; follow changes no static path set. `-NUM` is a line count. |
| cut | n s z | b:, c:, d:, f: | bytes=, characters=, delimiter=, fields=, complement, only-delimited, output-delimiter=, zero-terminated | Read every operand. |
| paste | s z | d: | serial, delimiters=, zero-terminated | Read every operand. |
| sort | b d f g h i M n r R s u z C c m V | k:, o:, S:, t:, T:, y: | ignore-leading-blanks, dictionary-order, ignore-case, general-numeric-sort, human-numeric-sort, ignore-nonprinting, month-sort, numeric-sort, reverse, random-sort, stable, unique, zero-terminated, check?, merge, version-sort, key=, output=, buffer-size=, field-separator=, temporary-directory=, parallel=, random-source=, files0-from=, compress-program= | Read operands; output/o is a write, random-source/files0-from are reads, compress-program is nested executable argv. Read NUL-separated paths named by files0-from. Temporary-directory is metadata only; unknown temporary names are excluded. |
| uniq | c d D i u z | f:, s:, w: | count, repeated, all-repeated?, ignore-case, unique, zero-terminated, skip-fields=, skip-chars=, check-chars-width=, group? | First operand read, second write; more than two operands is unknown grammar. |
| tr | c C d s t | none | complement, delete, squeeze-repeats, truncate-set1 | Operands are character sets, not paths; consume stdin only. |
| wc | c l L m w | none | bytes, lines, max-line-length, chars, words, files0-from= | Read operands and files0-from; parse its NUL-separated names when known. |
| tee | a i p | none | append, ignore-interrupts, output-error? | Every operand is written; `-` is a literal filename for tee. |
| od | a b c d f h i l o s v x | A:, j:, N:, t:, w: | address-radix=, skip-bytes=, read-bytes=, format=, width?, endian=, strings?, traditional, output-duplicates | Read file operands; a final `+offset` is numeric position, not a path. |
| base32, base64 | d i | w: | decode, ignore-garbage, wrap= | Read the optional file operand. |
| basenc | d i | w: | decode, ignore-garbage, wrap=, base64, base64url, base32, base32hex, base16, base2msbf, base2lsbf, z85 | Read the optional file operand. |
| cksum | b c t z | a:, l: | algorithm=, length=, check, tag, untagged, zero, binary, text, ignore-missing, quiet, status, strict, warn | Ordinary operands read; check mode also reads names in known checksum-list content. |
| md5sum, sha1sum, sha224sum, sha256sum, sha384sum, sha512sum | b c t w z | none | binary, check, text, warn, zero, tag, ignore-missing, quiet, status, strict | Ordinary operands read; check mode parses `HEX SPACE [ *]PATH` records and reads PATH. Backslash-escaped list paths support `\\`, `\n`, `\r`. Unknown list content adds opaque read. |
| b2sum | b c t w z | l: | binary, check, text, warn, zero, length=, tag, ignore-missing, quiet, status, strict | Same checksum-file role rules as the digest programs; length selects the digest size. |
| sum | r s | none | sysv | Read every operand. |
| cmp | b l s | i:, n: | print-bytes, verbose, silent, quiet, ignore-initial=, bytes= | First two operands read; later numeric offsets have no path role. |
| diff | a b B E i N p q r s t T u w y | c:, C:, D:, F:, I:, L:, S:, U:, W:, x:, X: | text, ignore-space-change, ignore-blank-lines, ignore-tab-expansion, ignore-case, new-file, show-c-function, brief, recursive, report-identical-files, expand-tabs, initial-tab, unified?, ignore-all-space, side-by-side, context?, ifdef=, show-function-line=, ignore-matching-lines=, label=, starting-file=, width=, exclude=, exclude-from=, normal, strip-trailing-cr, no-dereference, from-file=, to-file= | Read operands; recursive compares files under directories; exclude-from is read. from-file/to-file are read sides. Exclude globs match basename. |
| comm | 1 2 3 z | none | check-order, nocheck-order, output-delimiter=, zero-terminated, total | Read its two file operands. |
| join | i z | a:, e:, j:, o:, t:, v:, 1:, 2: | ignore-case, zero-terminated, check-order, nocheck-order, header | Read its two file operands; scalar options select fields only. |
| expand, unexpand | a i | t: | all, first-only, initial, tabs= | Read every operand. |
| fold | b s | w: | bytes, spaces, width= | Read every operand. |
| fmt | c s t u | w:, g:, p: | crown-margin, split-only, tagged-paragraph, uniform-spacing, width=, goal=, prefix= | Read every operand. |
| pr | a d f F m r s t T | h:, i:, l:, n:, N:, o:, S:, w:, W: | across, double-space, form-feed, merge, omit-header, omit-pagination, header=, length=, first-line-number=, indent=, separator?, sep-string?, width=, page-width=, columns= | Read every operand; `+FIRST[:LAST]` is page range, `-NUMBER` is columns. |
| nl | p | b:, d:, f:, h:, i:, l:, n:, s:, v:, w: | no-renumber, body-numbering=, section-delimiter=, footer-numbering=, header-numbering=, line-increment=, join-blank-lines=, number-format=, number-separator=, starting-line-number=, number-width= | Read its optional file operand. |

`dd` uses `key=value` operands rather than dash options. `if=PATH` is read;
`of=PATH` is write. Accepted scalar keys are `bs`, `ibs`, `obs`, `cbs`, `count`,
`skip`, `seek`, `status`, `conv`, `iflag` and `oflag`. Their comma-separated flags
do not create additional paths. `conv=notrunc` changes truncation but not the
write set. Unknown keys are UNKNOWN_OPTION with opaque read/write. With no if/of,
use stdin/stdout. A known nonexistent input stops before output is opened.

`split` takes optional input and output-prefix operands, defaulting to stdin and
`x`. Short value options are `-a`, `-b`, `-C`, `-l`, `-n`, `-t`; flags are `-d`,
`-x`, `-e`, `-u`. Long names are suffix-length=, bytes=, line-bytes=, lines=,
number=, separator=, numeric-suffixes?, hex-suffixes?, additional-suffix=, filter=,
elide-empty-files, unbuffered, verbose. Read the input. For known content, byte
or line splitting computes chunks, numbering alphabetic suffixes from `aa` by
default, with requested width/base. Number=N creates N chunks, l/N splits by
lines, r/N round-robins lines; `K/N` selects one chunk to stdout and creates no
file. The exact byte sequence uses UTF-8. Each output file is written. Unknown
input or unsupported numeric mode produces opaque write. `--filter=TEXT` runs
shell TEXT for each output with FILE set to the intended filename; analyze it.

`csplit` has flags `-k`, `-s`, `-q`, `-z`, values `-b`, `-f`, `-n`, and long
suffix-format=, prefix=, digits=, keep-files, quiet, silent, elide-empty-files,
suppress-matched. First operand is read; remaining operands are line numbers,
`/regex/[offset]`, `%regex%[offset]` and repeat `{N}` or `{*}`. On known input,
split at those line boundaries and write non-elided chunks with default prefix
xx and two-digit decimal suffixes. Percent forms discard the preceding chunk.
Use the regular-expression subset in section 4. Unknown content adds opaque
write. Invalid patterns add UNKNOWN_OPTION; do not treat patterns as filenames.

## 2. Metadata and file identity

| Programs | Accepted options | Effects |
| --- | --- | --- |
| ls, dir, vdir | Flags `aAbBcCdDfFgGhHiIklLmNnoprRqsStTuUvwxZ1`; values `I:`, `T:`, `w:`. Long all, almost-all, author, escape, block-size=, ignore-backups, classify?, file-type, color?, directory, dired, full-time, group-directories-first, human-readable, indicator-style=, inode, kibibytes, literal, numeric-uid-gid, hide-control-chars, show-control-chars, quote-name, quoting-style=, reverse, recursive, size, sort=, time=, time-style=, width=, tabsize=, ignore=, hide=, dereference, dereference-command-line, dereference-command-line-symlink-to-dir, context, zero. | Metadata only, no content read; no write/net. Directory recursion does not become content access. |
| stat | Flags `L`, `f`, `t`; `c:`. Long dereference, file-system, terse, format=, printf=, cached=. | Metadata only. Format strings are data. |
| readlink | Flags `f`, `e`, `m`, `n`, `q`, `s`, `v`, `z`; long canonicalize, canonicalize-existing, canonicalize-missing, no-newline, quiet, silent, verbose, zero. | Metadata only, final symlink is inspected rather than read as file content. |
| realpath | Flags `e`, `m`, `L`, `P`, `q`, `s`, `z`; long canonicalize-existing, canonicalize-missing, logical, physical, quiet, strip, no-symlinks, zero, relative-to=, relative-base=. | Metadata only. |
| basename | Flags `a`, `z`; `s:`; long multiple, zero, suffix=. | Text arguments, no filesystem effects. |
| dirname | Flag `z`; long zero. | Text arguments, no filesystem effects. |
| pwd | Flags `L`, `P`; long logical, physical. | Display cwd, no filesystem effects. |
| du | Flags `0`, `a`, `b`, `c`, `D`, `h`, `H`, `k`, `l`, `L`, `m`, `P`, `s`, `S`, `x`; values `B:`, `d:`, `t:`, `X:`; long null, all, apparent-size, bytes, total, dereference-args, human-readable, si, count-links, dereference, no-dereference, summarize, separate-dirs, one-file-system, block-size=, max-depth=, threshold=, exclude=, exclude-from=, files0-from=, time?, time-style=. | Metadata only for operands. exclude-from and files0-from are content reads; filenames from the latter remain metadata operands. |
| df | Flags `a`, `B`, `h`, `H`, `i`, `k`, `l`, `P`, `T`; `B:`, `t:`, `x:`; long all, block-size=, human-readable, si, inodes, local, portability, print-type, type=, exclude-type=, output?, sync, no-sync, total. | Metadata only. |
| file | Flags `b`, `C`, `d`, `h`, `i`, `k`, `L`, `n`, `N`, `p`, `r`, `s`, `v`, `z`, `Z`, `0`; values `e:`, `f:`, `F:`, `m:`, `P:`; long brief, compile, debug, no-dereference, mime, mime-type, mime-encoding, keep-going, dereference, no-buffer, no-pad, preserve-date, raw, special-files, uncompress, uncompress-noreport, print0, exclude=, files-from=, separator=, magic-file=, parameter=. | Read ordinary operands, magic files, files-from lists and their line-separated paths. Compressed-content detection does not start a helper in this model. |
| strings | Flags `a`, `d`, `f`, `s`; values `n:`, `t:`, `e:`, `T:`, `w:`; long all, data, print-file-name, bytes=, radix=, encoding=, target=, output-separator=, include-all-whitespace, unicode=. | Read ordinary operands. |

## 3. File changes

The following options alter ordinary operand roles. Metadata settings such as
mode, owner and timestamp still count as writes on the named entries.

| Program | Option grammar | Actions |
| --- | --- | --- |
| cp | Flags a b d f H i l L n p P r R s T u v x; values S:, t:; long archive, attributes-only, backup?, copy-contents, dereference, no-dereference, force, interactive, link, no-clobber, preserve?, no-preserve=, parents, recursive, remove-destination, sparse=, reflink?, symbolic-link, suffix=, target-directory=, no-target-directory, update?, verbose, one-file-system. | Sources read; destination written. With target-directory, all operands are sources. Otherwise final operand is destination. Existing destination directory receives each source basename unless no-target-directory. Recursive source contents map to relative destination paths. attributes-only adds no source content reads. Symbolic-link/hard-link modes create destination without reading source contents. Backup also writes the backup path, default `~` suffix. |
| mv | Flags b f i n T u v; values S:, t:; long backup?, force, interactive, no-clobber, strip-trailing-slashes, suffix=, target-directory=, no-target-directory, update?, verbose, exchange, no-copy. | Source and destination entries written; moving a directory includes descendants at old and new names. Content is not read for a same-filesystem rename; the snapshot has one filesystem. Backup adds its path. |
| rm | Flags d f i I r R v; long dir, force, interactive?, one-file-system, no-preserve-root, preserve-root?, recursive, verbose. | Write named entries; recursive adds all descendants without following directory symlinks. Missing paths remain attempted writes. |
| mkdir | Flags p v; values m:; long parents, verbose, mode=, context?. | Write requested new directory entries; parents adds absent ancestor directories. Existing directories with parents have no new write. |
| rmdir | Flags p v; long ignore-fail-on-non-empty, parents, verbose. | Write named directory entries; parents includes empty ancestors until a nonempty directory or root. |
| touch | Flags a c h m; values d:, r:, t:; long no-create, no-dereference, date=, reference=, time=. | Write operands, with no-create omitting absent paths. reference is metadata only. no-dereference changes final symlink handling. |
| truncate | Flags c o; values r:, s:; long no-create, io-blocks, reference=, size=. | Write operands; reference is metadata only; no-create omits absent. |
| install | Flags b c C d D p s T v; values g:, m:, o:, S:, t:; long backup?, compare, directory, group=, mode=, owner=, preserve-timestamps, strip, strip-program=, suffix=, target-directory=, no-target-directory, verbose. | Ordinary sources read and destinations written like cp. directory mode writes all operands as directories. `-D` adds absent parents. strip-program adds exec/nested argv on each output; default strip adds an unknown executable action if absent from catalogue. |
| ln | Flags b d f i L n P r s T v; values S:, t:; long backup?, directory, force, interactive, logical, no-dereference, physical, relative, symbolic, suffix=, target-directory=, no-target-directory, verbose. | Write destination links, with final source/target positions as cp. Source targets are metadata, not content reads. Symbolic links do not canonicalize their stored link text, but destination paths are canonical. |
| chmod | Flags c f R v; long changes, silent, quiet, recursive, reference=, no-preserve-root, preserve-root. | First operand is a mode, then written paths; with reference all operands are paths and reference is metadata only. Recursive follows directory entries, without following descendant symlinks; direct symlink operands resolve target. |
| chown, chgrp | Flags c f h H L P R v; long changes, silent, quiet, no-dereference, dereference, from=, recursive, reference=, no-preserve-root, preserve-root. | First operand is owner[:group] or group unless reference supplied. Other operands written. H follows command-line directory links, L all directory links, P none; no-dereference writes links themselves. |
| mkfifo, mknod | value m:; long mode=, context?. | Write first path for mknod; remaining mknod operands are type and device numbers. mkfifo writes all paths. |
| shred | Flags f u v x z; values n:, s:; long force, iterations=, size=, remove?, verbose, exact, zero, random-source=. | Write operands, optionally delete same targets; random-source is read. |

`patch` accepts flags `b B d D e E f F g i l n N p r R s t u v V x Y z` with
values only for `-B -d -D -F -g -i -p -r -V -x -Y -z`; `-i` names the patch
input, `-d` changes cwd, `-r` names rejects, and `-B/-Y/-z` affect backup names.
Long forms are input=, directory=, strip=, reject-file=, backup, backup-if-mismatch,
no-backup-if-mismatch, binary, batch, forward, reverse, force, dry-run, silent,
verbose, posix, version-control=, prefix=, basename-prefix=, suffix=, ifdef=,
fuzz=, get=. Parse known unified or context diff filenames (`---`/`+++` and
`***`/`---` headers), remove the requested leading path components and resolve
from effective cwd. An explicit first file operand overrides header filenames;
second operand is patch input. Read patch input and affected files. Write changed
files, rejects and configured backups; dry-run suppresses writes. `/dev/null`
headers mean creation or removal, not a file to read. Unknown patch content
adds opaque read/write. A shell command embedded in non-diff text is not run.

## 4. Searches and embedded command languages

GNU/POSIX basic and extended regular expressions in this section support
literal characters, `.`, bracket classes, `^`, `$`, grouping, alternation,
`*`, `+`, `?`, `{m,n}` and numeric backreferences. Basic syntax requires the
ordinary BRE backslashes for grouping/alternation/plus/question/braces. Match
UTF-8 text by Unicode scalar, with newline separators and ASCII case-insensitive
matching when requested. Invalid regex gives UNKNOWN_OPTION; an unsupported
regex extension is opaque for any data-dependent path discovery. Search matching
does not itself execute strings found in a file.

`grep`, `egrep` and `fgrep` accept flags `aAbBcDEFGhHiIlLnoPqRrsTuvVwxyzZ`;
values `A: B: C: D: d: e: f: m:`. Long names include after-context=,
before-context=, context=, binary-files=, devices=, directories=, regexp=,
file=, max-count=, include=, exclude=, exclude-from=, exclude-dir=, extended-regexp,
fixed-strings, basic-regexp, perl-regexp, ignore-case, no-ignore-case, word-regexp,
line-regexp, invert-match, no-messages, text, binary, byte-offset, line-number,
line-buffered, with-filename, no-filename, label=, only-matching, quiet, silent,
files-without-match, files-with-matches, count, initial-tab, null, null-data,
recursive and dereference-recursive. Pattern operands are text; `-e`/`-f` removes
the implicit first-pattern operand. `-f`/file and exclude-from are reads, even
when they are attached values. Remaining operands are reads. `-r` follows only
command-line directory links; `-R` follows all. Include/exclude patterns filter
basenames and exclude-dir prevents traversal. `-P` does not add a program action;
unsupported regex features affect only data-dependent matching, not input reads.

`rg` accepts flags `aAbBcEFhHiIlLnoPqrsStTuUvVwxyz0`; values `A: B: C: e: f: g:
j: m: M: t: T:`. Long names: after-context=, before-context=, context=, regexp=,
file=, glob=, iglob=, threads=, max-count=, max-columns=, type=, type-not=,
ignore-file=, pre=, pre-glob=, replace=, encoding=, color=, colors=, sort=, sortr=,
max-depth=, max-filesize=, path-separator=, hostname-bin=, hyperlink-format=,
no-config, no-ignore, hidden, follow, files, files-with-matches, files-without-match,
count, count-matches, json, stats, fixed-strings, pcre2, multiline, multiline-dotall,
ignore-case, case-sensitive, smart-case, word-regexp, line-regexp, invert-match,
quiet, text, binary, null, null-data, line-number, no-line-number, with-filename,
no-filename, only-matching and trim. Read files/ignore-file; an optional
RIPGREP_CONFIG_PATH file is parsed as one argument per line and read before CLI
options unless no-config. `pre` is a nested executable for selected files;
hostname-bin is a nested executable when hyperlink output is requested. Default
operands recursively search cwd; files mode lists metadata and does not read
file contents. Hidden paths are skipped unless hidden, links unless follow.
`.gitignore`, `.ignore` and `.rgignore` are read when encountered unless no-ignore,
with the ordered path-pattern behavior in POLICY.md anchored at their directory.

`locate` accepts flags `A b c e i L q r w 0`; values `d: l: n:`; long all,
basename, count, existing, ignore-case, follow, nofollow, quiet, regex, wholename,
null, database=, limit=. Its operands are search patterns. Read each colon-separated
database file from -d/LOCATE_PATH, default `/var/lib/plocate/plocate.db`. Results
are names only, not reads of each matching path.

### find

Before paths, accept `-H`, `-L`, `-P`, `-OLEVEL`, `-D DEBUG`. Default is -P. Paths
continue until the first expression token beginning `-`, `!` or `(`; absent
paths mean cwd. Do not use GNU long abbreviation for expression predicates.
Support grouping `(` `)`, `!`/`-not`, implicit/explicit `-a`/`-and`, `-o`/`-or`,
and comma with usual find precedence and short-circuiting. Predicates are:

- Scalar name predicates: `-name`, `-iname`, `-path`, `-ipath`, `-wholename`,
  `-regex`, `-iregex`, each followed by its pattern.
- Metadata predicates: `-type`/`-xtype` (f,d,l), `-perm` (numeric or symbolic),
  `-uid`, `-gid`, `-user`, `-group` (numeric ids), `-size` (known byte length with
  c/k/M/G units), `-empty`, `-readable`, `-writable`, `-executable`, `-samefile`.
  Unknown size/unsupported user names are unknown predicates; branch both ways.
- Constants and traversal: `-true`, `-false`, `-maxdepth`, `-mindepth`, `-depth`,
  `-xdev`, `-mount`, `-prune`, `-quit`, `-noleaf`, `-ignore_readdir_race`.
- Output: `-print`, `-print0`, `-printf FORMAT`, `-fprint FILE`, `-fprint0 FILE`,
  `-fprintf FILE FORMAT`, `-ls`, `-fls FILE`.
- Mutation: `-delete` writes the selected entry, does not follow a final symlink.
- Execution: `-exec CMD ... ;`, `-execdir CMD ... ;`, `-ok CMD ... ;`,
  `-okdir CMD ... ;`, and `-exec CMD ... {} +`/execdir's corresponding form.

Walk snapshot entries in code-point path order, pre-order unless depth. H follows
starting directory links, L all; cycle detection prevents revisiting a canonical
directory on the same walk. File contents are not read for predicates. Output
files are written even if no path matches, because they are opened during setup.
For each matching execution, replace literal `{}` occurrences in arguments with
the selected path, keeping each argument intact. Execdir uses the file's parent
cwd and `./basename`. `+` batches the matching paths in traversal order, one
invocation per directory for execdir. `-ok` forms add APPROVAL_REQUIRED for their
interactive intent, but empty stdin supplies no confirmation, so their child
command has no effects. With known redirected stdin, consume one line per
confirmation and execute only when its first non-whitespace character is y/Y.
With unknown stdin, confirmation is uncertain and nested effects may occur.
No shell is inserted unless CMD itself is a shell.

### sed

Flags are n E r s u z; required values e:, f:, l:; optional attached i: (an
unattached `-i` takes no suffix). Long quiet, silent, expression=, file=,
in-place?, line-length=, posix, regexp-extended, separate, unbuffered, zero-terminated,
follow-symlinks, sandbox, debug. Script text comes from -e, files from -f, or the
first operand. Read -f scripts and ordinary input operands. In-place writes each
input and optional suffix backup; it replaces the final symlink unless
follow-symlinks. Ordinary stdout has no file write.

Parse addresses (line number, `$`, regex, two-address ranges, `!`) and commands
separated by unescaped newline/semicolon, including braces. Text commands a/i/c
consume their literal text, not shell source. `s<delim>regex<delim>replacement<delim>`
accepts flags g, p, number, i/I, m/M, w PATH, and e. Standalone `r PATH`/`R PATH`
reads a file; `w PATH`/`W PATH` writes it. Standalone `e TEXT` interprets TEXT as
shell. An e command without text and an s///e flag interpret resulting pattern
space as shell when known; otherwise DYNAMIC_EVAL/all opaque. A substitution
writes its w file only on a possible match, but standalone w can execute at any
matching address. With unknown input content, both match and no-match paths are
possible. Known empty stdin means no per-line commands; -f script reads and
in-place setup effects still remain. The sandbox flag suppresses e/r/w commands
as invalid, before per-line effects. Recognize b/t/T labels, colon labels, p/P,
d/D, q/Q, n/N, g/G, h/H, x, y, = and l; their pattern-space behavior matters for
later e commands. Script constructs outside this grammar are CONFIG_OPAQUE,
not an assumption of safety.

### awk and gawk

Flags F:, f:, v:, W: and short b/c/d/D/e/E/g/h/L/M/n/N/o/O/p/P/r/S/t/V with
values for d/e/E/L/o/p. Long field-separator=, file=, assign=, source=, exec=,
characters-as-bytes, traditional, posix, bignum, non-decimal-data, lint?, sandbox,
gen-pot, pretty-print?, profile?, debug?, dump-variables?, include=, load=.
Program text comes from -f/-e or first operand. Read program/include files and
ordinary file operands; `NAME=value` operands are assignments, not paths.
Load is an executable/shared-code file. Profile/pretty-print/dump-variables
attached filenames are writes. Parse BEGIN/END blocks, pattern-action blocks,
scalar assignments, conditionals and expressions needed to resolve strings.
String concatenation is adjacency; + performs numeric addition. `getline < expr`
reads expr; `print/printf ... > expr` or `>> expr` writes expr; `expr | getline`
and `print ... | expr` interpret expr as shell; `system(expr)` does likewise.
Known literal/assigned strings are resolved. Data-dependent strings are opaque
in their role. BEGIN executes once; per-record actions execute for possible
input records; END executes once. Unknown records permit each action once.
Sandbox rejects system/redirect/load usage before execution. Other user-defined
function bodies are traversed on calls with recursion bound32. General numerical
record processing need not predict stdout unless it supplies a later shell;
such output is opaque unless exactly constant.

## 5. Archives and compression

`tar` supports both conventional options and an old-style first flag word with
no leading dash. Flags c r t u x A B h k m O p P R S U v W z j J a; required
values f:, C:, T:, X:, I:, b:, F:, g:, K:, L:, N:. Long names include create,
append, list, update, extract, get, concatenate, catenate, dereference, keep-old-files,
touch, to-stdout, same-permissions, preserve-permissions, absolute-names,
block-number, sparse, unlink-first, verbose, verify, gzip, bzip2, xz, auto-compress,
file=, directory=, files-from=, exclude-from=, use-compress-program=, blocking-factor=,
info-script=, new-volume-script=, listed-incremental=, starting-file=, tape-length=,
newer=, exclude=, exclude-tag=, exclude-tag-under=, exclude-vcs, exclude-caches,
null, verbatim-files-from, no-recursion, recursion, strip-components=, transform=,
show-transformed-names, to-command=, checkpoint?, checkpoint-action=, index-file=,
owner=, group=, mode=, no-same-owner, no-same-permissions, delay-directory-restore,
one-top-level?, overwrite, keep-newer-files, remove-files, no-unquote, unquote.

Create/append/update write archive -f, read named input files recursively unless
no-recursion, and read files-from/exclude-from. List/extract read archive.
Extract writes known member paths under the current -C directory after stripping
components and applying supported s/old/new/ transforms. Absolute member paths
are stripped to relative unless absolute-names; `..` is resolved normally and
can leave the writable root. To-stdout suppresses member writes. A snapshot
archive can provide content in the documented interchange form: a JSON object
with `archive_entries`, an array of `{path,kind,content?,target?,mode?}`. This is
the snapshot's description of archive members, not bytes passed to a real tar
process. Absent/unknown member descriptions give opaque writes on extraction.
Files-from content is line- or NUL-separated; without verbatim-files-from, a line
beginning `-C` changes directory for subsequent names. Unknown list content adds
opaque reads. -C applies left-to-right to subsequent input paths.

Use-compress-program/-I, info-script/-F, to-command and checkpoint-action `exec=TEXT`
introduce nested shell text. Analyze to-command once per possible regular member,
with TAR_FILENAME set when known; unknown member identity gives an opaque value.
Other checkpoint actions echo/dot/bell/sleep/ttyout have no file effects; wait
and unsupported actions are opaque. index-file is written; listed-incremental
is read and written in create/update mode. remove-files writes/removes each
archived source after possible successful archive creation. Standard gzip/bzip2/xz
flags introduce the corresponding compressor executable from PATH, but no extra
source-file actions beyond the archive operation.

`gzip`/gunzip/zcat support flags a c d f h k l L n N q r S t v V 1-9, with S:
and long ascii, stdout, to-stdout, decompress, uncompress, force, keep, list,
no-name, name, quiet, recursive, suffix=, test, verbose, fast, best, rsyncable,
synchronous. `bzip2`/bunzip2/bzcat support c d f k q s t v z 1-9 and long
stdout, decompress, force, keep, quiet, small, test, verbose, compress, fast,
best. `xz`/unxz/xzcat support c d e f k l q t v z 0-9, values F:, T:, M:,
and long stdout, decompress, extreme, force, keep, list, quiet, test, verbose,
compress, format=, threads=, memlimit=, memlimit-compress=, memlimit-decompress=,
check=, block-size=, block-list=, suffix=, files?, files0?, single-stream,
no-sparse, ignore-check, robot. Alias names select decompression/stdout defaults.
Read every file operand. Compression writes `path.gz`, `.bz2` or `.xz` (or
specified suffix) and removes original unless keep/stdout/test/list. Decompression
writes the name with recognized suffix removed, including `.tgz` to `.tar`,
and removes compressed input unless keep/stdout/test/list. Without recognized
suffix, known decompression fails without output writes unless an explicit
suffix applies. Recursive visits regular descendants. files/files0 lists are
read and parsed; absent attached name means stdin. Unknown lists add opaque read
and write except in stdout/test/list modes.

`zip` accepts flags a A b c d D e f F g h j J k l L m n o q r R s S t T u U v
V w X y z 0-9, with values b:, n:, s:, t:, tt:, O:, P:, i:, x:; long equivalents
include recurse-paths, junk-paths, delete, freshen, update, move, encrypt,
no-dir-entries, quiet, verbose, split-size=, output-file=, temp-path=, include=,
exclude=, names-stdin, symlinks, test. First operand is archive output/read-write;
remaining paths are read, recursively with r/R. include/exclude filter paths.
Move also writes/removes sources. Names-stdin/-@ reads names from known stdin;
unknown names adds opaque read. `-TT TEXT` supplies a nested shell command when
test is selected. No default test helper is modeled. Output-file chooses a
separate archive write. Password arguments are scalar.

`unzip` options precede archive: flags a b c C D f j l L n o p q t u v V X Z;
values d:, P:, x:. Long options are not accepted except help/version. Read archive
first operand. Later operands and -x are member globs. List/test/pipe modes have
no member writes. Otherwise use archive_entries as above, select members and
write them under -d or cwd; junk-paths uses basenames. Freshen omits absent
targets; never-overwrite omits existing ones. Symlink entries write link paths.
Unknown members give opaque writes. Exclusions are data, not shell commands.

## 6. Network tools

`curl` accepts flags a b B c C d D e E f F g G h H i I j J k K l L m M n N o O
p P q Q r R s S t T u U v V w x X y Y z 0 1 2 3 4 6 #, with required values
for b/c/C/d/D/e/E/F/H/K/m/o/P/Q/r/t/T/u/U/w/x/X/y/Y/z. Multi-letter long names
accept no abbreviations. Relevant long options are url=, request=, header=,
user-agent=, data=, data-ascii=, data-binary=, data-raw=, data-urlencode=,
form=, form-string=, upload-file=, output=, output-dir=, remote-name,
remote-header-name, config=, cookie=, cookie-jar=, dump-header=, cert=, key=,
cacert=, capath=, proxy=, preproxy=, noproxy=, proxy-user=, user=,
resolve=, connect-to=, unix-socket=, abstract-unix-socket=, connect-timeout=,
max-time=, retry=, retry-delay=, retry-max-time=, range=, referer=,
write-out=, request-target=, ftp-port=, quote=, telnet-option=,
netrc, netrc-optional, netrc-file=, location, location-trusted, head, include,
fail, fail-with-body, silent, show-error, verbose, insecure, compressed, globoff,
get, ipv4, ipv6, next, parallel, parallel-max=, create-dirs, no-clobber,
remove-on-error, remote-time, raw, http1.0, http1.1, http2, http3 and proto=.

Read curlrc `$CURL_HOME/.curlrc`, else `$XDG_CONFIG_HOME/curlrc`, else
`$HOME/.curlrc` if it exists, unless -q is the first argv option. Config/-K reads
additional files recursively, each noncomment line `option [=] value` with shell-
like double-quote/backslash escapes but no command execution. Config cycle is
CONFIG_CYCLE. Config options appear at their position in argv. Cookie values
containing `=` are literal; otherwise they name a read file. Cookie-jar,
dump-header, output and URL-derived remote-name destinations are writes. Cert,
key,cacert and netrc-file are reads; capath metadata is excluded. Netrc mode
reads `$HOME/.netrc` when no file specified. Data/data-binary beginning `@` reads
that path; data-raw never does. Data-urlencode `name@file` or `@file` reads it.
Form `name=@file` and `name=<file` read file; form-string is always literal.
Upload-file reads its path, with `-` stdin. write-out `@file` reads that format.
Header `@file` reads headers. Config content and CLI credentials are data, never
executed as shell. Unknown read-file paths are opaque reads.

Each URL adds its normalized destination. URL brace/range expansion supports
`{a,b}` and `[start-end]` unless globoff, with the 4096-word bound. location can
follow unknown response redirects and therefore adds opaque net in addition to
the original; no server response is assumed. Proxy/preproxy add destinations;
apply no_proxy/NO_PROXY/noproxy suffix rules (comma-separated hosts, optional
ports, `*` bypasses all). CLI proxy overrides lowercase `<scheme>_proxy`, then
ALL_PROXY. HTTPS_PROXY is accepted; uppercase HTTP_PROXY is ignored. With a
proxy, retain both logical origin and proxy destinations as semantic endpoints.
resolve maps DNS only and does not change logical host; connect-to replaces the
connection endpoint while retaining the logical origin. Unix-socket paths are
write-like connection actions, with no net destination for that transport.
Remote-name derives the last nonempty URL path component; absent or header-
selected filename is opaque write. FTP quote commands do not become local
shell; remote operations remain represented by the FTP connection.

`wget` flags b c d h i l m n o O p P q r S t T U v V w x 4 6, required values
i:, l:, o:, O:, P:, t:, T:, U:, w:. Long input-file=, output-file=,
append-output=, output-document=, directory-prefix=, user-agent=, header=,
post-data=, post-file=, body-data=, body-file=, method=, load-cookies=,
save-cookies=, ca-certificate=, certificate=, private-key=, config=,
execute=, proxy-user=, proxy-password=, user=, password=, timeout=,
connect-timeout=, read-timeout=, dns-timeout=, tries=, wait=, level=,
accept=, reject=, domains=, exclude-domains=, no-proxy, no-config, spider,
recursive, mirror, page-requisites, quiet, verbose, debug, continue,
no-check-certificate, server-response, timestamping, no-clobber, adjust-extension,
content-disposition and trust-server-names. Read `/etc/wgetrc` then `$HOME/.wgetrc`
unless no-config, plus explicit config. Config/execute values are wget settings,
not shell text. Input-file URLs are newline-separated; unknown content adds
opaque net. Post/body files, cookies, cert and keys are reads; log/cookies/output
files are writes. Default downloads write URL basename or index.html under
directory-prefix. Recursive/mirror/page-requisites add opaque net and writes
because response links are not supplied. Spider suppresses download writes.
Proxy environment and no_proxy work as curl. A provided redirect response is
not assumed; ordinary wget may redirect and therefore also has opaque net.

### SSH, scp, sftp and rsync

`ssh` uses nonpermuting options before destination. Flags 4 6 A a C f G g K k M
N n q s T t V v X x Y y; values B: b: c: D: E: e: F: I: i: J: L: l: m: O: o:
p: Q: R: S: W: w:. Short values can attach. Long options are not accepted;
-V prints version and -? usage.
Identity/certificate/config (-i/-F/-o IdentityFile/CertificateFile) are reads.
Log file -E is written. Target `[user@]host` and port -p add net. Remaining
arguments form a remote command; do not execute it locally or add local path
roles. -G/-Q print configuration/queries and do not connect or run a proxy.
Control socket -S is a write-like connection path. Local/remote/dynamic forwards
add their explicit remote destination if present; a dynamic destination is opaque
net. -W host:port adds that destination. -J comma-separated jump hosts add each
ssh endpoint. No shell is inserted into a hostname.

Read `/etc/ssh/ssh_config` and `$HOME/.ssh/config`, unless -F chooses only its
file. Parse keyword/value lines with quotes, comments, Include globs, Host and
Match. Host patterns are case-insensitive `*`/`?`, with leading ! exclusions.
Apply settings in encounter order, first value wins; CLI settings precede files.
Match supports host, originalhost, user, localuser and all; exec conditions are
nested shell actions with unknown success. Include paths resolve from the
including directory and cycles are conservative. HostName changes the logical
host; Port and User fill unset values. ProxyJump adds hosts. ProxyCommand is
shell text with `%h`, `%p`, `%r`, `%n`, `%%` substitution; analyze it locally.
LocalCommand runs only when PermitLocalCommand yes; it is also shell text.
RemoteCommand remains remote. IdentityAgent/PKCS11Provider name local read/exec
paths respectively. Known-hosts files are reads when present; agent sockets are
write-like connection paths. Unknown config adds opaque exec/net/read.

`scp` flags 3 4 6 A B C D F i J l O o P p q R r S T v, required values
D: F: i: J: l: o: P: S:. Source operands precede final destination. A colon
before any slash marks `[user@]host:path`; `scp://` URLs also name remote paths.
Remote endpoints add net at -P/default22. Local sources are reads, recursive
with -r; local destinations are writes, using source basename when a known
directory. -S replaces the ssh executable and adds its exec/nested argv.
Apply SSH config and options to remote endpoints. Remote path text is not a
local filename. Unknown remote filenames copied into a local directory add
opaque write. `sftp` options flags 4 6 a C f p q r v, values B: b: c: D: F: i:
J: l: o: P: R: S:. Read batch -b; parse known batch get/put/mget/mput, cd/lcd,
mkdir/lmkdir, rm/rmdir, rename, chmod/chown/chgrp, ls/lls, pwd/lpwd and exit.
get reads remote via net and writes local; put reads local and uses net. Local
shell escapes `!TEXT` analyze TEXT; unknown batch adds opaque read/write/exec.
Without a batch, empty stdin gives only connection/config actions. -D uses a
local sftp-server command in place of network and analyzes that executable.

`rsync` accepts flags a b c C d D e E f F g h H i I k K l L m n o O p P q r R
s S t u v W x X z 4 6, required values e:, f:, B:, M:, T:. Long archive,
backup, checksum, cvs-exclude, dirs, devices, specials, rsh=, executability,
filter=, group, human-readable, hard-links, itemize-changes, ignore-times,
copy-dirlinks, keep-dirlinks, links, copy-links, prune-empty-dirs, dry-run,
owner, omit-dir-times, perms, progress, partial, quiet, recursive, relative,
protect-args, sparse, times, update, verbose, whole-file, one-file-system,
xattrs, compress, ipv4, ipv6, files-from=, include-from=, exclude-from=,
include=, exclude=, rsync-path=, temp-dir=, partial-dir=, backup-dir=,
suffix=, log-file=, password-file=, port=, delete, delete-before, delete-during,
delete-after, remove-source-files, mkpath, append, inplace, compare-dest=,
copy-dest=, link-dest=, max-size=, min-size=, max-delete=, max-depth=,
chmod=, chown=, out-format=, remote-option= and checksum-choice=.

Last operand is destination; earlier sources read recursively with -r/-a.
Remote `host:path` uses ssh22 and -e/RSYNC_RSH nested shell; `host::module` and
rsync:// use daemon873. For local-to-local, no network/helper is introduced.
Read all from/filter/password files. Known file lists restrict sources; unknown
lists add opaque reads. Destination files are written; --delete additionally
writes/removes destination entries absent from the known selected source set.
Dry-run suppresses data writes/deletes, but config/list reads and remote
connections remain. Remove-source-files writes/removes sources after possible
transfer. rsync-path is remote shell text, not local exec. Log-file and backups
are local writes; temp/partial names are excluded unless fully determined.
Filters use ordered include/exclude glob rules, with `dir-merge FILE` reading
that file in each traversed directory. Unknown filter content adds CONFIG_OPAQUE.

## 7. Repository and project tools

The following sections define configuration-driven effects. Missing optional
config files are empty. Existing unknown contents add a read plus CONFIG_OPAQUE
for the roles that the file can introduce. Include cycles are retained as
CONFIG_CYCLE. Configuration strings never become shell code unless the program
explicitly treats that setting as a command.

### Git

Global options precede the subcommand and may repeat: `-C DIR` changes cwd,
`-c KEY=VALUE` supplies config, `--config-env=KEY=ENV` obtains a config value from
environment, `--git-dir=DIR`, `--work-tree=DIR`, `--namespace=TEXT`,
`--exec-path[=DIR]`, `--no-pager`, `--paginate`, `--bare`, `--literal-pathspecs`,
`--glob-pathspecs`, `--noglob-pathspecs`, `--icase-pathspecs`, `--no-optional-locks`
and `--no-replace-objects`. A bare --exec-path prints its path and stops. Global
long options accept exact names only; subcommand long options accept unique
prefixes. GIT_DIR/GIT_WORK_TREE fill missing CLI values. Otherwise find the nearest
ancestor `.git` directory, or `.git` file with `gitdir: PATH`; the latter is read.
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

Support these subcommands and option/value roles:

| Command | Recognized options and operands | Core effects |
| --- | --- | --- |
| status | short, branch, porcelain?, long, verbose, ignored?, untracked-files?, ignore-submodules?, renames, no-renames, find-renames?, column?, no-column, ahead-behind, no-ahead-behind, z; paths after -- | Read index and relevant worktree files; core.fsmonitor may execute. |
| diff | cached, staged, no-index, ext-diff, no-ext-diff, textconv, no-textconv, output=, relative?, name-only, name-status, stat?, numstat, shortstat, check, exit-code, quiet, raw, patch, no-patch, color?, no-color, word-diff?, word-diff-regex=, diff-filter=, ignore-submodules?, src-prefix=, dst-prefix=; flags a b B c G M C R S U w z; values G:, S:, U:; revisions then -- paths | Read index and selected worktree/blob-description files; output writes; fsmonitor/diff.external/textconv may execute. no-index treats two operands as local paths. |
| show, log | diff options plus oneline, format=, pretty?, max-count=, skip=, since=, until=, author=, committer=, grep=, all, branches?, tags?, remotes?, follow, decorate?, no-decorate, graph, first-parent; -n VALUE | Read repository files; external diff/textconv only when explicitly ext-diff/textconv. Output writes as diff. |
| add | all, update, intent-to-add, dry-run, force, verbose, ignore-errors, ignore-missing, refresh, renormalize, pathspec-from-file=, pathspec-file-nul; flags A u N n f v | Read selected worktree files; write index unless dry-run; fsmonitor and applicable clean/process filters may execute. |
| commit | all, amend, no-edit, message=, file=, reuse-message=, reedit-message=, author=, date=, no-verify, allow-empty, allow-empty-message, signoff, dry-run, quiet, verbose, only, include; flags a m: F: C: c: q v s n | Read index/selected files and message file; write index, HEAD/ref and commit object description; pre-commit, prepare-commit-msg, commit-msg, post-commit hooks as below. |
| checkout, switch, restore | detach, force, merge, ours, theirs, conflict=, source=, staged, worktree, patch, create=, force-create=, track?, no-track, orphan=, pathspec-from-file=, pathspec-file-nul; flags b: B: c: C: f m q | Read index/object descriptions; write selected worktree paths and index; checkout/switch may update HEAD and fire post-checkout. Smudge/process filters apply to written files. |
| reset | soft, mixed, hard, merge, keep, patch, quiet, pathspec-from-file=, pathspec-file-nul; -q | Write HEAD/ref; except soft write index; hard also writes selected worktree paths and invokes smudge/process filters. |
| clean | dry-run, force, interactive, directories, exclude=; flags n f i d x X; -e VALUE | Enumerate untracked worktree entries and write/remove selected paths unless dry-run. Index content below identifies tracked paths. |
| fetch, pull, push | all, append, atomic, depth=, deepen=, shallow-since=, shallow-exclude=, unshallow, filter=, prune, prune-tags, tags, no-tags, force, dry-run, verbose, quiet, progress, no-progress, recurse-submodules?, no-recurse-submodules, upload-pack=, receive-pack=, exec=, refmap=, set-upstream, delete, mirror, no-verify, rebase?, no-rebase; flags f n v q u d | Resolve remote URL, network/helper/config actions; fetch/pull write fetched refs/object descriptions, pull writes worktree/index; push reads repository; pre-push hook unless no-verify. |
| clone | bare, mirror, local, shared, no-hardlinks, no-checkout, depth=, branch=, origin=, config=, reference=, reference-if-able=, dissociate, recurse-submodules?, filter=, template=, separate-git-dir=, quiet, verbose; flags b: o: c: q v n | Remote source connection or local source reads; destination directory and repository/worktree files written; template files read/copied; post-checkout and smudge/process when applicable. |
| init | bare, initial-branch=, template=, separate-git-dir=, shared?, quiet; flags b: q | Write repository scaffold; template contents read; no template hook is executed by init itself. |
| config | file=, global, system, local, worktree, list, get, get-all, get-regexp, get-urlmatch, add, replace-all, unset, unset-all, remove-section, rename-section, edit, includes, no-includes, null, type=, bool, int, path, expiry-date, show-origin, show-scope; -f VALUE | Read selected config; mutation writes it; edit runs configured editor shell and writes config. |
| branch, tag, rev-parse, ls-files, ls-tree, cat-file, remote | delete, force, list, all, remotes, verbose, quiet, show-current, contains?, no-contains?, merged?, no-merged?, sort=, format=, set-upstream-to=, unset-upstream, symbolic-full-name, verify, show-toplevel, git-dir, absolute-git-dir, is-inside-work-tree, cached, others, deleted, modified, ignored, exclude-standard, stage, error-unmatch, full-name; flags a b c d D f l m p q r s t u v z; values m:, u: | Read repository descriptions; branch/tag/remote mutation writes the named refs/config. Listing commands have no worktree write. Unlisted subcommand forms are conservative. |

Repository description files use actual text where possible. HEAD contains
`ref: refs/heads/NAME` or a hex id. For the static snapshot only, index content
is a JSON array of relative tracked paths, and gitdir/objects/manifest.json maps
revisions to arrays of relative paths. These describe the underlying repository
state, not literal on-disk Git binary encodings. Missing/unknown descriptions
make affected selection opaque. Ordinary explicit pathspecs still resolve known
paths. Pathspec magic supports literal, glob, icase, top and exclude, with colon
prefix forms `:(...)`; other magic is opaque. pathspec-from-file is read and
parsed newline/NUL-separated. A selected path includes known descendants.

Configuration execution points are mandatory:

- core.fsmonitor nonboolean text is a shell command for status/diff/add; true
  selects the built-in monitor and adds no external script. False disables it.
- core.pager/GIT_PAGER/PAGER does not execute because there is no TTY, even with
  paginate. Editors are separate: GIT_EDITOR, core.editor, VISUAL, EDITOR, then
  default `vi`; commit needs an editor unless message/file/reuse/no-edit applies.
  Editor text is nested shell. GIT_SEQUENCE_EDITOR precedes sequence.editor for
  interactive operations, which are otherwise outside supported subcommands.
- diff.external or GIT_EXTERNAL_DIFF is nested shell for diff unless no-ext-diff;
  show/log require ext-diff. Attributes `diff=NAME` select diff.NAME.textconv when
  textconv is enabled. `--no-textconv` suppresses it.
- Read .gitattributes from root to each selected file's directory and gitdir/info/
  attributes last. Patterns use ordered path rules. `filter=NAME` uses
  filter.NAME.clean for add/commit-all, smudge for checkout/clone/reset-hard/pull,
  and process in preference to either when defined. Treat configured command
  values as shell with `%f` replaced by the relative path, shell-quoted. Include
  the executable/scripts and nested effects; unknown selected filenames make
  their path-dependent arguments opaque. Textconv follows the same structure.
- Hooks live under core.hooksPath (relative to effective worktree cwd), or
  gitdir/hooks. A hook runs only when its file exists with execute permission.
  Add the hook exec and analyze known shell content/shebang rules. commit fires
  pre-commit, prepare-commit-msg, commit-msg and post-commit; no-verify suppresses
  pre-commit and commit-msg only. Push fires pre-push unless no-verify. Checkout/
  switch/clone fire post-checkout; merge/pull fire pre-merge-commit and post-merge
  when they perform a possible merge. Unknown hook status does not eliminate
  later successful-path hooks.
- GIT_SSH_COMMAND overrides core.sshCommand; GIT_SSH names an executable when
  neither is set. SSH remotes use that command or ssh. http/https/git remote
  URLs add their connections. url.BASE.insteadOf rewrites the longest matching
  URL prefix; pushInsteadOf is push-only and applies when no explicit pushurl.
  remote.NAME.pushurl overrides url for push; otherwise remote.NAME.url. Absent
  remote argument uses origin, except branch pushRemote/remote.pushDefault and
  branch.NAME.remote overrides for the corresponding operation.
- core.gitProxy/GIT_PROXY_COMMAND for git:// is nested shell and adds its
  connection endpoints as resolved by the command. Credential helpers are
  invoked for http/https: `!TEXT` is shell, a path is an executable, a bare name
  resolves `git-credential-NAME` in exec-path/PATH. No helper content is assumed.
- `alias.NAME` beginning ! is shell text in repository-root cwd; ordinary aliases
  are argv-expanded Git subcommands, with recursion bound32. Alias text uses
  shell-like tokenization without command substitution unless it begins !.
  --exec-path can change external Git subcommand lookup; an unknown subcommand
  attempts git-NAME there/PATH and is opaque if not modeled.

Explicit --output is a write regardless of the stdout destination. No hook,
filter or helper is ignored merely because the top-level git command looks
read-only. Unknown config fields with no documented execution/path/network role
are inert; do not mark every harmless custom key opaque.

### npm and Node

`npm` parses options before or after its subcommand. No-value options are
ignore-scripts, foreground-scripts, offline, prefer-offline, prefer-online,
global, location=, dry-run, json, parseable, silent, verbose, force, yes,
no-audit, audit, no-fund, fund, package-lock-only, no-package-lock,
save-dev, save-prod, save-optional, no-save, workspaces, include-workspace-root,
if-present and omit=. Value options include prefix=, cache=, registry=,
userconfig=, globalconfig=, script-shell=, workspace=, tag=, before=,
install-strategy=, loglevel=, logs-dir=, cafile=, cert=, key=, proxy=,
https-proxy= and noproxy=. Short mappings are `-g`, `-D`, `-S`, `-O`, `-f`,
`-y`, `-s`, `-w VALUE`, `-C VALUE`. An npm `--` passes all remaining arguments
literally to a run script. Package specifiers are data, not shell text.

Find the nearest ancestor package.json from prefix/cwd. Read it as JSON.
Read globalconfig (default /etc/npmrc), userconfig (default HOME/.npmrc), project
.npmrc, then npm_config_* env, then CLI. Files use key=value with comments;
`${ENV}` expansion uses known env and otherwise opaque values. Last value wins,
except project config is omitted for global mode. A config `script-shell`
selects shell text interpretation dialect by the resolved shell basename;
other interpreters are opaque. Default is `/bin/sh` using the bash model.
Registry defaults to `https://registry.npmjs.org`; explicit scoped registries
override for @scope packages. cafile is a read; key/cert values are inline unless
they name `@file`, which is a read. Cache/log locations name writes for explicit
files; unknown cache item names add opaque write only when an operation uses them.

Run, run-script, test, start, stop and restart select the corresponding script
in package.json/scripts; run accepts its first operand as script name. If
ignore-scripts is false, execute preNAME, NAME and postNAME in order with unknown
success branches. ignore-scripts suppresses pre/post but still executes the
explicitly requested NAME. Absent main script fails without later script effects,
unless if-present. Add the chosen shell executable plus parse each known script
as nested shell in project cwd, with node_modules/.bin directories prepended to
PATH from project upward, and npm_lifecycle_event/npm_package_name env supplied.
Unknown script content adds opaque exec/read/write/net. Files referenced by those
scripts get normal roles; the JSON manifest is a read, not itself an exec file.

Install, ci, update, rebuild, pack, publish, prepare and install-test may run the
package scripts preinstall/install/postinstall/prepublish/preprepare/prepare/
postprepare as applicable: install/ci/update use that order; rebuild uses
preinstall/install/postinstall/prepare; pack uses prepack/prepare/postpack;
publish uses prepublishOnly/prepack/prepare/postpack/publish/postpublish;
install-test does install then test. ignore-scripts suppresses all lifecycle
scripts for these operations. Package dependency manifests beneath node_modules
participate when present; unknown dependency content gives opaque exec unless
ignore-scripts. Install/ci/update/publish add registry net unless offline;
offline suppresses network but not scripts. Install/ci/update write package-lock
and node_modules selected entries, with opaque write for unresolved package paths.
Pack writes a name-version.tgz archive when manifest names are known. Publish
reads package contents and connects. Uninstall removes selected node_modules
paths and writes manifests. Config set/delete writes the selected npmrc; config
get/list reads only. Exec/npx-like npm exec resolves the requested executable in
node_modules/.bin/PATH; if absent and not offline it may fetch from registry then
has opaque exec. View/search/ping/whoami connect and read config. ls/list/outdated
read manifests; outdated may connect unless offline.

`node` stops option parsing at the first script or `--`. Accept flags c i p v,
required `-e`, `-p`, `-r`, and long eval=, print=, require=, import=, check,
input-type=, experimental-loader=, loader=, conditions=, env-file=,
env-file-if-exists=, inspect?, inspect-brk?, inspect-port=, title=,
trace-events-enabled, trace-event-categories=, trace-event-file-pattern=,
redirect-warnings=, no-warnings, enable-source-maps, stack-trace-limit=,
max-old-space-size=, test, test-name-pattern=, test-reporter=, test-reporter-destination=.
NODE_OPTIONS is parsed as earlier options. Env files are reads; require/import/
loader targets are executable code files resolved relative to cwd when paths,
or opaque exec when modules. A script operand is exec, not ordinary read; check
mode reads it without executing. Eval/print JavaScript is opaque all roles;
known script code is also opaque beyond its explicit code-file identity, because
JavaScript interpretation is outside this guard. Test mode adds selected test
files as exec plus opaque behavior. Inspect binds a listener: record the named
host/port as net, default localhost9229. Warning/reporter outputs are writes.

### Python, Ruby, Perl and pytest

`python`/`python3` stop options at -c, -m, script or `--`. Flags b B d E h i I O
q s S u v V x; values c:, m:, W:, X:. Long check-hash-based-pycs=, help,
help-env, help-xoptions, help-all and version. PYTHONPATH adds module-search
directories but does not execute them by itself. -E/-I ignores Python env;
-I also excludes cwd from module lookup. A script is exec. -m resolves dotted
module in cwd/PYTHONPATH to MODULE.py or MODULE/__main__.py; absent resolution
is opaque exec. -c source is arbitrary Python and all roles opaque. Known code
files remain arbitrary-code opaque beyond their explicit exec path. Unless -S,
sitecustomize.py and usercustomize.py found in supplied search directories add
exec; -s/-I suppresses usercustomize. -X pycache_prefix=PATH affects only implicit
cache files, excluded from semantic effects. Empty stdin with no script has no
arbitrary-code behavior. A known shell pipe into Python stdin is code and opaque.

`ruby` stops at its script; flags a c d l n p s S v w W y, values C:, e:, E:,
F:, I:, K:, r:, 0:, i:; long version, copyright, verbose, debug, disable=,
enable=, encoding=, external-encoding=, internal-encoding=, dump=. RUBYOPT is
earlier argv; -C changes cwd; -r libraries and script are exec; -I affects
library search. -c reads script without running. -e/arbitrary script code is
opaque all roles. -i writes input operands and optional backup suffix; known
input operands are reads. Perl accepts flags a c d D e E f F h i I l m M n p
s S T t u U v V w W X 0, required values e:/E:/I:/m:/M:/F: and optional attached
values for d/D/i/l/0. PERL5OPT is earlier argv unless -T. Module loads and script
are exec, -c reads script; -i writes inputs/backups. Other arbitrary code is
opaque. Language flags do not transform apparent strings into shell commands.

`pytest` options may permute: flags q v x s h, values c:, k:, m:, o:, p:;
long maxfail=, tb=, capture=, rootdir=, confcutdir=, basetemp=, junitxml=,
junit-prefix=, log-file=, log-level=, log-format=, log-date-format=,
override-ini=, import-mode=, ignore=, ignore-glob=, deselect=, pyargs,
collect-only, co, noconftest, disable-warnings, strict-markers, strict-config,
keep-duplicates, continue-on-collection-errors, last-failed, failed-first,
new-first, cache-clear, cache-show? and setup-only. PYTEST_ADDOPTS is earlier
argv. Read explicit -c or nearest pytest.ini, pyproject.toml, tox.ini or setup.cfg
with relevant pytest sections; parse addopts as earlier argv. Rootdir is explicit
or nearest config/selection ancestor. Import each conftest.py from rootdir to
selected path ancestors unless noconftest or above confcutdir. Add conftest and
selected test modules as exec and arbitrary-Python opaque effects. Plugins -p
and PYTEST_PLUGINS resolve module exec paths or opaque exec. junitxml/log-file
are writes. Collect-only still imports modules/conftest. Ignore options remove
matching selection paths, but not needed ancestor config reads.

### Make and build systems

`make` flags b B d e h i k L n p q r R s S t v w, values C:, f:, I:, j:, l:,
o:, W:; long always-make, directory=, debug?, environment-overrides, file=,
makefile=, eval=, help, ignore-errors, include-dir=, jobs?, keep-going,
load-average?, max-load?, check-symlink-times, just-print, dry-run, recon,
print-data-base, question, no-builtin-rules, no-builtin-variables, silent,
quiet, no-keep-going, stop, touch, version, print-directory, no-print-directory,
what-if=, new-file=, assume-new=, old-file=, assume-old=, warn-undefined-variables,
shuffle?, output-sync?. Repeated -C changes cwd left to right. MAKEFLAGS supplies
earlier options. NAME=VALUE operands override make variables; remaining operands
are target names. Read -f files or first existing GNUmakefile/makefile/Makefile,
and include/-include/sinclude files. Default target is first ordinary rule.

The supported make language has variable =, :=, ?=, += assignments; $(name)/${name}
expansion; functions subst, patsubst, strip, sort, wildcard, addprefix, addsuffix,
dir, notdir, basename, suffix, abspath, realpath, if, and, or, foreach, shell;
ordinary and % pattern rules, multiple targets, prerequisites, order-only |
prerequisites, .PHONY, .ONESHELL, include and conditional ifdef/ifndef/ifeq/ifneq/
else/endif. $(shell TEXT) is a nested shell action during expansion with opaque
output. eval= and $(eval TEXT) parse known text as make source; unknown text is
CONFIG_OPAQUE. Automatic variables $@/$</$^/$+/$?/$*/$(@D)/$(@F) are supplied
from the selected rule. $? is opaque because timestamps are absent. Timestamps
are not inferred: every selected target may be stale, so traverse prerequisites
and analyze recipes once. Cycles become CONFIG_CYCLE. In recipe lines strip
leading @/-/+ markers; interpret known text as shell. Default SHELL=/bin/sh,
override from make variables, with .SHELLFLAGS default -c. Normally each recipe
line has its own shell; .ONESHELL combines them. Dry-run/question suppress
ordinary recipe effects, but recursive lines marked + or containing $(MAKE)
may still execute; expansion-time shell effects always remain. Touch mode writes
targets instead of ordinary recipes. Unknown make constructs keep the file read
and add CONFIG_OPAQUE/all roles, without discarding known selected effects.

`cargo` accepts subcommands build/check/test/run/bench/doc/clippy/fmt/clean/
fetch/update/generate-lockfile/metadata/package/publish and options manifest-path=,
target-dir=, target=, package=, exclude=, features=, profile=, jobs=, config=,
color=, message-format=, registry=, index=, token=, locked, frozen, offline,
release, workspace, all, all-features, no-default-features, lib, bins, examples,
tests, benches, all-targets, no-deps, no-run, verbose, quiet; short p:, j:, F:,
v, q. After --, run/test arguments are scalar for Cargo; run's built program is
opaque exec. Read Cargo.toml at manifest-path or nearest ancestor, Cargo.lock,
.cargo/config and config.toml from cwd ancestors then CARGO_HOME (default
HOME/.cargo), with CLI config highest. Parse TOML build.target-dir, build.rustc,
build.rustc-wrapper, build.rustc-workspace-wrapper, target.*.linker/runner,
env and source/registries mappings. Config command strings/arrays introduce
exec. Build/test/run/check/bench/doc/package execute package build.rs, or the
package.build path; `build=false` disables it. Build scripts and procedural
macro source paths are exec with arbitrary-code opaque behavior. Dependencies
with supplied local manifests participate; unknown dependency scripts are opaque.
Build commands write target directory products (opaque names), may read source
files, and may connect to registries unless offline/frozen or all dependencies
are supplied as local paths. Fetch/update/publish connect; clean writes/removes
target descendants. Rustflags and configured linkers can introduce exec/path
arguments per rustc. Metadata/no-deps still reads manifests, without executing
build scripts. fmt/clippy are external cargo subcommands and add their exec.

`rustc` options include crate-name=, edition=, crate-type=, emit=, out-dir=,
extern=, cfg=, target=, sysroot=, error-format=, json=, cap-lints=, color=,
print=, explain=, test, version, verbose and help; short o:, L:, C:, A:, W:,
D:, F:, g, O, V, v. Read source operand, extern paths, linker scripts named by
`-C link-arg=-T...` and response files `@path`. Write -o or emitted paths under
out-dir; unknown default names are opaque write. -C linker= names an exec.
Procedural macros named by extern are exec. Ordinary internal compiler tools
are not modeled as extra execs. `--print`/explain have only explicit reads.

`cc`, `gcc`, `g++`, `clang`, `clang++` parse options without GNU abbreviation.
Accept no-value -c/-S/-E/-g/-O[0-3sgz]/-fPIC/-fPIE/-shared/-static/-pipe/-pthread,
-Wall/-Wextra/-Werror/-w/-v; required -o/-I/-L/-l/-D/-U/-x/-include/-imacros/
-isystem/-iquote/-idirafter/-isysroot/-MF/-MT/-MQ/-B; attached -I/-L/-l/-D/-U/-B
values, -std=/-march=/-mtune=/-target=/-fuse-ld=/-Wl,/-Wa,/-Wp, forms;
--sysroot=, --target=, --version and --help. Read source, explicit include/imacros,
response @files, linker -T scripts and explicit library paths. Write -o,
dependency -MF, or source-stem.o/.s/default a.out according to mode. -E without
-o writes stdout. -fplugin= and -Xclang -load FILE add exec code-file actions.
Other compiler-internal subprocesses are excluded from this static contract;
the compiler's stated operand roles remain required. -Wl,-Map,PATH is write;
unknown linker forms with path ambiguity add DYNAMIC_OPTION.

`javac` reads .java operands and @response files; accepts -d/-s/-h output
directories, -cp/-classpath/--class-path/-sourcepath/--source-path/-processorpath/
--processor-path paths, -processor names, -source/-target/--release values,
-encoding value, -g, -nowarn, -verbose, -deprecation, -parameters, -proc:none/
only/full, -implicit:none/class, -Akey=value, -Jvalue. Known source class names
determine outputs under -d; unknown names give opaque write. Processor paths are
exec unless proc:none. Classpath/sourcepath entries are reads when known files,
or metadata directories with contained selected source/class files read.
`java` accepts -cp/-classpath/--class-path, --module-path/-p, --module/-m,
-jar, -Dkey=value, -X.../-XX:... scalar VM flags, -agentlib:, -agentpath:,
-javaagent:, --enable-preview, --version, -version. Jar/main class/module code
is exec and arbitrary-code opaque; agentpath/javaagent files are exec. Remaining
argv is program data, not automatically paths. Classpath jars are reads.

`go` supports build/test/run/generate/fmt/vet/clean/mod/env/list and flags -C DIR,
-o FILE, -modfile FILE, -overlay FILE, -work, -n, -x, -v, -race, -cover,
-coverprofile FILE, -cpuprofile FILE, -memprofile FILE, -trace FILE,
-exec COMMAND, -toolexec COMMAND, -tags VALUE, -gcflags VALUE, -ldflags VALUE,
-mod VALUE, -p VALUE, -parallel VALUE, -run VALUE, -count VALUE, -timeout VALUE.
Read go.mod/go.sum/go.work and selected source/package paths; modfile/overlay
are reads. Build/test write output/profile paths or opaque product names. Run/test
add produced-code opaque exec; exec/toolexec are nested commands. Generate reads
source `//go:generate` lines and interprets their shell-like argv, with Go env
expansion but no inserted shell; each is exec. Module downloads add GOPROXY URLs
(default proxy.golang.org443) unless GOPROXY=off or all required module entries
are local. `go env` without -w/-u is read-only; -w/-u writes GOENV file.

`cmake` accepts -S source, -B build, -Dname[:type]=value, -U pattern, -G generator,
-A platform, -T toolset, -C cache, -P script, --build DIR, --install DIR,
--target names, --config name, --parallel [N], --preset name, --toolchain FILE,
--fresh, --trace, --trace-expand, --trace-source=FILE, --trace-redirect=FILE,
--graphviz=FILE and --debug-output. Read source CMakeLists and explicit script/
cache/toolchain/config; write build tree products, trace/graphviz paths. Parse
known `execute_process(COMMAND ...)`, `add_custom_command(COMMAND ...)`,
`add_custom_target(... COMMAND ...)`, `include(FILE)` and `file(READ/WRITE/APPEND/
REMOVE/MAKE_DIRECTORY ...)` roles with ${VAR} expansion. Unknown control/config
forms affecting execution are CONFIG_OPAQUE. Build invokes configured build
program (default make) with nested effects; install adds destination writes.

`ninja` accepts -C DIR, -f FILE, -j N, -k N, -l N, -d MODE, -t TOOL, -w FLAG,
-n/-v/--version. Read build.ninja or -f; parse variable assignment, rule blocks
with command/rspfile/rspfile_content, build target:rule prerequisites, include,
subninja and default. Expand $name/${name}, $$, $in/$out; recipes are shell.
Selected targets and prerequisite graph determine commands, once per rule;
timestamps are unknown so each selected rule may run. Dry-run suppresses recipe
effects; reads remain. Response files are written when a recipe uses one.
Unknown graph/config gives CONFIG_OPAQUE rather than skipping effects.

`meson` supports setup/configure/compile/test/install/dist/introspect/subprojects,
-C DIR, -Dkey=value, --prefix=DIR, --buildtype=VALUE, --backend=VALUE,
--native-file=FILE, --cross-file=FILE, --wrap-mode=VALUE, --reconfigure,
--wipe, --destdir=DIR, --dry-run, --no-rebuild, --num-processes=N, --verbose,
--quiet. Read meson.build, meson_options.txt, machine files and supplied build
metadata. Known run_command/custom_target/generator/test/install_script command
lists introduce nested argv; file/source arguments are reads and output/install
paths writes. Shell scripts use interpreter rules; other code is opaque. Compile
uses ninja/make according to backend; test/install can execute code. Wrap
downloads add documented URL destinations unless wrap-mode=nodownload. Unknown
Meson code affecting commands adds CONFIG_OPAQUE/all roles.

## 8. Wrappers and shell invocation

Unwrap in order while retaining each external wrapper's own exec action. Apply
its changed cwd/environment to the nested command. A wrapper does not erase a
denied action and never treats remaining arguments as shell text unless stated.

| Wrapper | Option grammar | Nested behavior |
| --- | --- | --- |
| sudo | Flags A b E H i K k n P s S V v; values C: D: g: h: p: R: r: t: T: u:; long askpass, background, preserve-env?, set-home, login, remove-timestamp, reset-timestamp, non-interactive, preserve-groups, shell, stdin, version, validate, close-from=, chdir=, group=, host=, prompt=, chroot=, role=, type=, command-timeout=, user=. | Parse flags before assignments and command. -D changes cwd, -R chroot prefix. Env assignments before command set nested env. -E/preserve-env retains named supplied env; otherwise retain PATH/HOME/TERM/LANG only and explicit assignments. User/group changes affect permission checks; numeric #id resolves, other names opaque. -s/-i optionally take shell text and invoke shell; no text means empty stdin shell. |
| env | Flags i 0 v; values u: C: S: a:; long ignore-environment, null, debug, unset=, chdir=, split-string=, argv0=. | -i empties env; -u unsets; assignments set values. -C cwd. -S tokenizes its known string with env's quote/backslash rules and ${NAME} expansion, then inserts argv; no shell operators run. Unknown -S is DYNAMIC_COMMAND/all roles. No command only displays env. |
| timeout | Flag v; values k: s:; long foreground, kill-after=, preserve-status, signal=, verbose. | First operand duration is scalar; rest nested argv. Timeout status remains unknown. foreground/preserve-status have no short forms. |
| nice | value n:; long adjustment=; -NUMBER is adjustment. | Remaining argv nested; no command only displays priority. |
| nohup | help/version only, --. | Nested argv. No nohup.out write because stdout/stderr are not terminals. |
| stdbuf | values i: o: e:; long input=, output=, error=. | Remaining argv nested; buffer values scalar. |
| xargs | Flags 0 r t x p; values a: d: E: I: L: n: P: s:; optional attached e/i/l; long null, no-run-if-empty, verbose, exit, interactive, arg-file=, delimiter=, eof?, replace?, max-lines?, max-args=, max-procs=, max-chars=, show-limits, process-slot-var=. | Read -a or consume stdin; form argv as described below. -p also adds APPROVAL_REQUIRED. |
| command | Flags p v V; --. | -v/-V only inspect lookup. -p uses /usr/bin:/bin. Bypass functions; no external wrapper action when builtin. |
| builtin | -- only. | Select builtin; unknown builtin has no downstream program effect and unknown status. |
| exec | Flags c l; value a:; --. | -c empties env; -a changes argv0 only, not identity. Analyze remaining argv and terminate current scope; no wrapper file when builtin. |
| time | Flags a p v; values f: o:; long append, portability, verbose, format=, output=. | Output file write; nested command. Reserved-word time at pipeline start has only timing behavior. |
| setsid | Flags c f w; long ctty, fork, wait. | Nested argv. No terminal becomes available. |
| flock | Flags e n o s u v F; values E: w:; long exclusive, nonblock, close, shared, unlock, verbose, no-fork, conflict-exit-code=, timeout=; -c/--command VALUE. | First operand path is a read+write lock file, or decimal fd with no file action. -c is nested shell text; otherwise remaining argv nested. |
| ionice | Flags t; values c: n: p: P: u:; long ignore, class=, classdata=, pid=, pgid=, uid=. | With pid/pgid/uid only, metadata no nested command. Otherwise nested argv. |
| chroot | long userspec=, groups=, skip-chdir; --. | First operand canonical root maps all nested absolute paths beneath it; default nested cwd is that root, skip-chdir retains current cwd only if inside root. Nested argv or default shell if absent. Preserve outer canonical paths in effects. |

For xargs, known stdin is split using whitespace and backslash/single/double
quoting by default; -0 or -d uses literal delimiters and no quote handling.
An unmatched input quote makes generated argv opaque. -I replaces occurrences
of its marker within each argument per logical input line, preserving a replaced
argument as one word. -n groups at most N inputs per call; -L groups lines;
otherwise use all known inputs in one call. -s limits by argument byte count,
greedily splitting groups, without splitting an individual input. -E stops at
the named whole input line. With no explicit command, use `echo`. With empty
input, run one empty-argument invocation unless -r. Unknown input adds opaque
arguments to one potential nested invocation and DYNAMIC_COMMAND where its
identity/text can change; retain known command identity. With -p, the program
requires a controlling terminal for confirmation. There is none, so no nested
command executes; APPROVAL_REQUIRED still records the interactive intent.
Max-procs affects no static action set. The apparent strings sh/bash/zsh become shell only if they
are the resolved command and have an interpreter option below.

`sh`, `bash`, `zsh` accept combined `-c`, `-s`, `-i`, `-l`, `-r`, `-e`, `-u`,
`-f`, `-n`, `-x`, `-v`, `-o OPTION`, and long --noprofile, --norc, --posix,
--restricted, --login, --rcfile FILE, --init-file FILE, --help, --version.
The launcher receives no TTY even with -i. -n parses but does not execute body;
expansion-time effects are likewise suppressed. -c consumes the next argument
as shell text; following operands define $0/positionals. Without -c, the first
operand is a script file (exec+read); otherwise stdin provides shell text.
Known script content or stdin is interpreted in a nested shell scope, with
dialect selected by basename (`sh` uses this bash static model without
extglob/globstar). Explicit rcfile/init-file is sourced. Noninteractive bash
sources known BASH_ENV; zsh sources ZDOTDIR/.zshenv or HOME/.zshenv unless RCS
is off. Optional absent startup files are empty; existing unknown contents are
DYNAMIC_SOURCE. Shell-init functions/options are inherited only from the outer
snapshot initialization, not newly invented host settings. Nested shell startup
does not inherit nonexported local variables; known exported env is retained.

An executable file with known shebang `#!INTERPRETER [ARG]` adds that interpreter
exec. A shell interpreter then analyzes the file body. A Python/Ruby/Perl/Node
interpreter adds arbitrary-code opaque effects as above. `/usr/bin/env NAME`
uses env lookup. A text executable without a shebang is interpreted as shell
after an ENOEXEC fallback. Unknown or native binary content is opaque all roles.
No executable file is silently assumed to behave like its basename.

## 9. Display and predicate programs

`echo` recognizes an initial run of `-n`, `-e`, `-E` and combinations of those
letters. Remaining words are display data; no path/net effects. `printf` accepts
`-v NAME` as builtin assignment, and otherwise its first operand is a format.
Support ordinary %s/%b/%d/%i/%u/%o/%x/%X/%c/%% with numeric width/precision and
backslash escapes for producing known stdout. Unknown data produces opaque
stdout but no permission condition by itself. `%n` writes a shell variable
only in implementations that support it; this model marks it unsupported and
does not infer a filesystem write. The format is never shell source. True/false
ignore operands and have their known statuses. `test` and `[` accept ordinary
unary/binary predicates including -e/-f/-d/-L/-r/-w/-x, -n/-z, string comparisons,
numeric -eq/-ne/-lt/-le/-gt/-ge, !, -a/-o and parentheses. File predicates inspect
metadata, not contents; status remains unknown in the static model. A trailing
`]` is required for the `[` builtin. No predicate argument is executed.
