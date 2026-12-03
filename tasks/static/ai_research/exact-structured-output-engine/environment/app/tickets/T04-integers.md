# T04: integers written with a fraction

Customer: retail. Schema `customers/c03-invoice-line.json`, vocabulary `qwen3`.

After `"qty":3` the engine refused `.`, so the model could not write `3.0`, although 3.0 is a whole number
and the schema's `integer` is about the value. Separately, a field with `"type": "integer", "minimum": 0`
refused `-0`.
