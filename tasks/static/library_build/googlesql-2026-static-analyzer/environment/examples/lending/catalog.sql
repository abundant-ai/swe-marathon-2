CREATE TABLE members_lx4k2p (
    member_id INT64,
    full_name STRING,
    joined_on DATE,
    home_branch INT64,
    tier STRING,
    email STRING,
    preferences JSON,
    address STRUCT<street STRING, town STRING, postcode STRING>,
    reading_lists ARRAY<STRUCT<title STRING, added_on DATE, tags ARRAY<STRING>>>
);

CREATE TABLE books_lx7m3a (
    isbn STRING,
    title STRING,
    author STRING,
    published_year INT64,
    genre STRING,
    list_price NUMERIC,
    page_count INT64,
    subjects ARRAY<STRING>,
    shelf STRUCT<branch INT64, aisle STRING, slot INT64>
);

CREATE TABLE loans_lx9q1d (
    loan_id INT64,
    member_id INT64,
    isbn STRING,
    branch_id INT64,
    borrowed_at TIMESTAMP,
    due_on DATE,
    returned_on DATE,
    renewals INT64,
    channel STRING
);

CREATE TABLE branches_lx2h8c (
    branch_id INT64,
    branch_name STRING,
    town STRING,
    opened_on DATE,
    seats INT64,
    location GEOGRAPHY,
    hours MAP<STRING, STRING>
);

CREATE TABLE holds_lx5t6r (
    hold_id INT64,
    member_id INT64,
    isbn STRING,
    placed_at TIMESTAMP,
    status STRING,
    queue_position INT64
);

CREATE TABLE fines_lx3w9e (
    fine_id INT64,
    loan_id INT64,
    amount NUMERIC,
    issued_on DATE,
    paid BOOL,
    reason STRING
);

CREATE FUNCTION due_in_days_lx1a2b(due DATE, today DATE) RETURNS INT64 AS (
    DATE_DIFF(due, today, DAY)
);

CREATE FUNCTION overdue_fee_lx8c4d(days INT64, rate NUMERIC) RETURNS NUMERIC AS (
    IF(days > 0, days * rate, NUMERIC '0')
);

CREATE FUNCTION label_lx6e3f(x ANY TYPE) AS (
    CONCAT('#', CAST(x AS STRING))
);

CREATE FUNCTION popularity_lx0g5h(isbn STRING) RETURNS FLOAT64 LANGUAGE js AS r"""return 0.5;""";

CREATE AGGREGATE FUNCTION avg_positive_lx4i7j(x FLOAT64) RETURNS FLOAT64 AS (
    AVG(IF(x > 0, x, NULL))
);

CREATE TABLE FUNCTION open_loans_lx3k9l(branch INT64)
RETURNS TABLE<loan_id INT64, member_id INT64, due_on DATE> AS (
    SELECT loan_id, member_id, due_on FROM loans_lx9q1d WHERE branch_id = branch AND returned_on IS NULL
);

CREATE TABLE FUNCTION first_rows_lx5m1n(src ANY TABLE, n INT64) AS (
    SELECT * FROM src LIMIT n
);

CREATE CONSTANT grace_days_lx2o8p = 14;
