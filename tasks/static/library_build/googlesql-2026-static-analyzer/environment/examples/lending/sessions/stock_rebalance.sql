-- Stock rebalancing between branches.

CREATE TEMP TABLE demand AS
SELECT branch_id, isbn, COUNT(*) AS loans_90d
FROM loans_lx9q1d
WHERE borrowed_at >= TIMESTAMP_SUB(TIMESTAMP '2026-03-01 00:00:00+00', INTERVAL 90 DAY)
GROUP BY branch_id, isbn;

CREATE TEMP TABLE copies AS
SELECT b.shelf.branch AS branch_id, b.isbn, COUNT(*) AS copies
FROM books_lx7m3a AS b
GROUP BY 1, 2;

CREATE TEMP FUNCTION ratio(loans INT64, copies INT64) RETURNS FLOAT64 AS (
    SAFE_DIVIDE(loans, copies)
);

SELECT d.branch_id, d.isbn, ratio(d.loans_90d, c.copies) AS pressure
FROM demand AS d
JOIN copies AS c USING (branch_id, isbn)
ORDER BY pressure DESC
LIMIT 50;

CREATE TEMP TABLE moves AS
SELECT d.isbn, d.branch_id AS to_branch, c.branch_id AS from_branch
FROM demand AS d
JOIN copies AS c ON c.isbn = d.isbn AND c.branch_id <> d.branch_id
WHERE ratio(d.loans_90d, c.copies) > 3;

SELECT to_branch, COUNT(*) AS incoming FROM moves GROUP BY to_branch;

SELECT from_branch, isbn, ratio(to_branch, 'x') AS r FROM moves;

CREATE TEMP AGGREGATE FUNCTION spread(x INT64) AS (
    MAX(x) - MIN(x)
);

SELECT isbn, spread(loans_90d) AS spread_loans FROM demand GROUP BY isbn;
