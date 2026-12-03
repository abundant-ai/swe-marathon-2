# T10: a claim that matches no branch of oneOf

Customer: insurance. Schema `customers/c15-insurance-claim.json`.

They received `{"policy":"P-123456","kind":"auto"}`. An auto claim needs `plate` (the first branch), and
the second branch is only for home and travel claims, so no branch holds and their validator rejects it.
The engine let the response end there.
