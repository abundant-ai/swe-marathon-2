# T06: the response ended too early

Customer: labelling. Schema `{"type": "number", "minimum": 10}`, mode `compact`.

The response `7` ended there: the engine allowed the end-of-sequence token after `7`, though 7 is below
the minimum. Writing `70` was possible, so the engine should have kept the response open.
