# T11: a keyword silently ignored

Customer: analytics. Schema `customers/c29-legacy-filter.json`.

The schema uses `unevaluatedProperties`, which our dialect does not cover. The engine compiled it anyway
and let the model add members the customer's validator then rejected. A schema we cannot serve exactly must
be reported as `unsupported` when it is compiled, so the customer hears it before any traffic.
