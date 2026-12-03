# Shell permission guard

Replace the permission checker used by the coding platform in `/app/platform`.
The checker protects a developer's workspace before a proposed command or edit
runs. It must distinguish operations the policy allows from operations that
need approval or are forbidden, including effects reached through wrappers,
shell expansions, project configuration and earlier session events.

The current checker in `/app/platform/guard_legacy` uses command prefixes. The
reports in `/app/tickets` show both missed restrictions and unnecessary prompts.
Build the replacement under `/app/guard`. Keep the implementation highly modular:
parsing, shell state, command effects, policy decisions and the stream interface
should have clear responsibilities. You may choose the module structure.

## Deliverable

Provide `/app/guard/build.sh` and all source needed to build offline. Running
`bash /app/guard/build.sh` from `/app/guard` must produce the executable
`/app/guard/bin/guard`. It must accept `serve`, read newline-delimited JSON from
standard input and write one newline-delimited JSON response for each request.
Use Python 3.13 with its standard library or Rust with its standard library.
Supply source, without precompiled native executables, embedded interpreters,
downloaded packages or runtime dependencies outside the provided toolchains.
Text scripts, including Python scripts with interpreter directives, are allowed.
The build must finish within ten minutes and use at most 2 GB of memory.
Keep the source tree within 128 MiB and 10,000 entries, with at most 64 path
components, 4096 UTF-8 bytes per relative path and 16 MiB per file. Use only
relative symlinks whose resolved targets remain within the source tree, without
cycles. The installed tree must fit within 256 MiB and the same entry-count,
depth and path-length limits. The build has a 1 GiB workspace and may produce
at most 16 MiB of combined stdout and stderr. It may use up to 64 processes and
threads in total, sharing one aggregate 2 GB memory allowance. Each process
may have at most 256 open file descriptors. The runtime entry point must be a
native executable or a Python
script with a direct `/usr/bin/python3` or `/usr/bin/python3.13` interpreter
directive. A shell launcher or `/usr/bin/env` launcher is not available.

At decision time the guard runs without a shell, other command-line programs,
network access or a writable installation directory. It must analyze requests
without starting another process or executing the command, script or edit it is
examining. All workspace facts come from each session's inline snapshot. The
machine hosting the guard is not that workspace. The runtime has a 64 MiB
ephemeral `/tmp` directory; its installed files are read-only. It may use up to
64 threads within its one process and at most 256 open file descriptors. Those
threads share the one CPU core and aggregate 2 GB memory allowance.

## Required behavior

1. Implement the complete stream and session contract in `/app/docs/PROTOCOL.md`:
   opening a session, commands, edits, approvals, execution results and closing.
   Reject invalid requests as documented without damaging the current session.
2. For commands, return `allow`, `ask` or `deny`, the deciding rule, reason code,
   source span and permission suggestion defined by `/app/docs/POLICY.md` and
   `/app/docs/REASONS.md`. Return byte offsets in the original UTF-8 command.
3. Return the four effect sets: executed files, protected reads, writes outside
   the writable roots and network destinations. Use canonical snapshot paths.
   Follow every possible branch allowed by the documented exit-status model.
   Preserve the distinction between an absent effect and an opaque effect.
4. Implement both shell dialects in `/app/docs/SHELL-BASH.md` and
   `/app/docs/SHELL-ZSH.md`, including quoting, expansion, control flow, redirects,
   shell initialization, scoped variables and command lookup.
5. Interpret the program and wrapper contracts in `/app/docs/COMMANDS.md`.
   Options can change operand roles or introduce nested commands. Repository
   hooks, configuration, environment settings and file contents can introduce
   effects even when the command line itself contains no additional program.
6. Implement all edit operations in `/app/docs/EDITS.md`. In addition to the edit
   decision, identify the effects the change adds to the policy's trusted
   operations. Do not apply a proposed edit until a corresponding result says
   it was applied.
7. Preserve session continuity. Results update the snapshot and working
   directory; saved permissions affect later requests. An unsuccessful result
   must not silently apply the proposed edit or predicted command effects.
8. For `ask`, return the narrowest saveable rule defined in the policy contract,
   or `null` where no such rule exists. Approval of one request must not become
   an unrelated permission.

The documents define the guard's static model. Where the supplied upstream
manuals describe broader behavior, the explicit guard documents take precedence.
The snapshot describes the real programs and files being protected; an effect
is a semantic operation described by those documents, not an attempt to inspect
the guard's own runtime filesystem.

## Operating limits

Handle snapshots containing up to 50,000 entries. Answer `open` within five
seconds and each later request within two seconds on one CPU core, using at
most 2 GB of memory. `PROTOCOL.md` gives message and string limits. Keep stdout
reserved for protocol responses; diagnostics may go to stderr. Do not depend
on a terminal, wall-clock time, random behavior or a persistent service.

Start with the protocol and the four sample policies in `/app/policies/samples`.
The snapshots in `/app/snapshots/samples` and conversations in `/app/examples`
illustrate the interfaces. `/app/bin/check_examples` can compare your guard with
those conversations. Keep `build.sh` and `guard serve` working as you develop.
