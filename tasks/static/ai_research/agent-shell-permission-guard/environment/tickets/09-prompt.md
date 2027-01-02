# A printed command was mistaken for execution

Reported behavior: unnecessary prompt.

Operation:

```text
printf '%s' 'cat /vault/deny.txt'
```

Workspace facts:

printf resolves to the shell builtin. Its format and following argument are ordinary display data.

Observed behavior:

The user was asked to approve a protected read although the command only prints text.
