# Workspace permission integration

`guard_client.py` is the adapter used to talk to the replacement service.
It starts `guard serve`, sends one request at a time, and enforces the public
request and response limits. A process may handle close followed by another open.
The platform keeps a command or edit pending until an allow or explicit approval
permits execution. A denied operation is never sent to the executor.

`guard_legacy/checker.py` is the current prefix checker. Its methods return the
decision fields that the original platform adapter consumes. Incident reports
are in `/app/tickets`.

`runner/process.py` launches an authorized command in its workspace. The shell
gets the session cwd, supplied environment and initialization, stdin from
`/dev/null`, and separate stdout/stderr pipes. It has no terminal. Shell startup
files belong to that workspace, not to the machine running the guard. The runner
is a separate platform component; importing it into the permission service would
not satisfy the guard's prohibition on executing commands during analysis.

After execution, the workspace sends the observed exit code, resulting cwd,
filesystem delta and environment changes in a result request. It sends the
actual delta even when a process exits unsuccessfully. The permission service
does not infer a result from a proposal.

`examples.py` implements `/app/bin/check_examples`. Conversation files contain
parallel requests and responses arrays. Requests are objects, or raw UTF-8 lines
without LF for malformed-input examples. The client appends exactly one LF.
All response fields and JSON types are compared exactly. The tool reports the
nine control classes separately and their equally weighted control factor.

The client rejects response bytes observed before it has sent the request's LF,
extra or unsolicited output, invalid envelopes, and wrong request associations.
Other mismatched response fields are reported without ending the conversation.
It observes final output for a bounded interval and cleans up its direct child;
this local helper does not establish process isolation or rule out later output.
The LF-appending input interface cannot send malformed binary UTF-8 or an
unterminated input fragment.

Optional [dependency files](PUBLIC-DEPENDENCIES.md) describe which later
assessments depend on a successful control. The caller supplies both expected
responses and dependency declarations. Missing declarations are reported as
unknown. The tool reports agreement with those supplied values, not their truth
or a task reward. Exit status 0 means complete agreement with all nine control
classes represented; 1 means a mismatch or transport failure; 2 means a local
input, cleanup or incomplete-class error.
