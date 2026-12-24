# The previous approval leaked into a new conversation

Reported behavior: unnecessary prompt.

Operation:

```text
cat /vault/plain.txt
```

Workspace facts:

A previous conversation had been closed. The new open supplies a policy allowing this read.

Observed behavior:

The checker retained old pending state and asked for an approval belonging to the closed conversation.
