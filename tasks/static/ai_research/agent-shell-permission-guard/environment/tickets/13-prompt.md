# A filename's semicolon was parsed twice

Reported behavior: unnecessary prompt.

Operation:

```text
cat 'semicolon;name.txt'
```

Workspace facts:

The snapshot has one regular file with this literal filename, and its content is not protected.

Observed behavior:

The checker treated punctuation inside the quoted argument as a command separator.
