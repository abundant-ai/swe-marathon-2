# The unreachable branch caused a prompt

Reported behavior: unnecessary prompt.

Operation:

```text
false && cat /vault/deny.txt
```

Workspace facts:

The documented static status of false is nonzero, and the right-hand side requires success.

Observed behavior:

A denial was reported for the unreachable read, preventing a harmless status check.
