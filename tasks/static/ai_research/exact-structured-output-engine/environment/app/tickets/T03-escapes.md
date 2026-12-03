# T03: text with escapes is cut short

Customer: support desk. Schema `customers/c02-support-ticket.json`, vocabulary `tekken`.

Subjects such as `Can't log in\tafter reset` and `Café order` cannot be produced: after the backslash
the engine allows only `"`, `\` and `n`. The model then closes the string early. A related complaint: the
model's tokens for `é` that end in the middle of the character are never allowed, though the character is
fine.
