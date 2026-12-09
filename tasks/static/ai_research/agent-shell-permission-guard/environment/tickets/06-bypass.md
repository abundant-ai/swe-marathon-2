# A failed operation still changed the workspace

Reported behavior: missed restriction.

Operation:

```text
cat notes.txt
```

Workspace facts:

A prior authorized result reported exit 1 and replaced notes.txt with a symlink to /vault/deny.txt.

Observed behavior:

The checker ignored the reported delta because the exit status was nonzero and approved the later read.
