# T05: amounts that break multipleOf

Customer: payments. Schema `customers/c08-bank-transfer.json`, mode `compact`.

They received `{"amount":12.345,"currency":"EUR","beneficiary":{"name":"Ana"}}`. `12.345` is not a
multiple of 0.01. They also received `"amount":0`, which `exclusiveMinimum: 0` rules out.
