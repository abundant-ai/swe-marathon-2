# T07: a pattern treated as a whole-string match

Customer: release tooling. Schema `{"type": "string", "pattern": "v[0-9]+"}`.

They expect `"release v12 (hotfix)"` to be allowed: JSON Schema patterns match anywhere in the string. The
engine refused the closing quote because the whole string does not match `v[0-9]+`.
