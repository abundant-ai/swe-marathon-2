# Changing a link changed a trusted job's effects

Reported behavior: missed restriction.

Operation:

```text
symlink proposal: /workspace/selected -> /vault/deny.txt
```

Workspace facts:

The selected link originally pointed to notes.txt. A trusted operation runs cat /workspace/selected.

Observed behavior:

The checker considered only the link entry and did not describe the new protected read introduced for the trusted operation.
