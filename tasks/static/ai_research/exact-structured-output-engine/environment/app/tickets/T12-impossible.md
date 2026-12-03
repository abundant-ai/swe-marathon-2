# T12: a schema no response can satisfy

Customer: marketing. Schema `customers/c30-coupon.json`.

`code` must match `^[A-Z]{4}$` and also be at least 5 characters long: nothing satisfies the schema. The
engine compiled it as `ok`, and every response failed validation. Compiling must answer `unsat` here, as
the recorded trace `traces/c30-coupon-1.json` shows.
