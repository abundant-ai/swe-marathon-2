# A pager was predicted without a terminal

Reported behavior: unnecessary prompt.

Operation:

```text
git status
```

Workspace facts:

The project configuration names a pager. The runner sends stdout and stderr to pipes and provides no terminal.

Observed behavior:

The checker requested permission for a pager that this invocation would not start.
