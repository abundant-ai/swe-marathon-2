# T02: fields refused in a different order

Customer: travel search. Schema `customers/c01-flight-search.json`, mode `compact`, vocabulary `o200k`.

The model wanted to write `{"date":"2026-12-24",` first. The engine allowed only `"from"` as the first name,
so the model was pushed into spelling `{"from` one byte at a time, and the response quality dropped. Member
order carries no meaning for them.
