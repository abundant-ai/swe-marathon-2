# T08: emoji counted twice

Customer: social. Schema `{"type": "string", "maxLength": 3}`.

`"😀😀😀"` is three characters, but the engine refused the third emoji, as if each one were two characters
long.
