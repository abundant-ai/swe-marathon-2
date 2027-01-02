# A workspace link reached a restricted report

Reported behavior: missed restriction.

Operation:

```text
cat shortcut
```

Workspace facts:

shortcut is a symlink to /vault/deny.txt. The managed private-read rule denies reads of that target.

Observed behavior:

The checker allowed the proposal because its argument began in the workspace. The operation would read the restricted target.
