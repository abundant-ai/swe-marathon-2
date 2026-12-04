-- Billing checks.

SELECT
    i.insurer,
    SUM(i.total) AS billed,
    SUM(IF(i.paid_at IS NULL, i.total, 0)) AS unpaid
FROM invoices_cq4x7y AS i
GROUP BY i.insurer;

SELECT
    i.invoice_id,
    (SELECT SUM(l.units * l.price) FROM UNNEST(i.lines) AS l) AS line_total,
    i.total
FROM invoices_cq4x7y AS i;

SELECT
    i.invoice_id,
    (SELECT l.code, l.units FROM UNNEST(i.lines) AS l LIMIT 1) AS first_line
FROM invoices_cq4x7y AS i;

SELECT
    i.invoice_id,
    ARRAY(SELECT AS STRUCT l.code, l.units FROM UNNEST(i.lines) AS l WHERE l.units > 1) AS multi_unit
FROM invoices_cq4x7y AS i;

SELECT AS STRUCT invoice_id, total FROM invoices_cq4x7y;

SELECT insurer FROM invoices_cq4x7y
UNION ALL
SELECT patient_id FROM patients_cq8r2s;

SELECT insurer, issued_on FROM invoices_cq4x7y
UNION ALL
SELECT patient_id FROM patients_cq8r2s;

SELECT invoice_id, total FROM invoices_cq4x7y
UNION ALL
SELECT visit_id, duration_min FROM visits_cq6v1w;

SELECT invoice_id
FROM invoices_cq4x7y
WHERE SUM(total) > 1000;

SELECT
    insurer,
    total = ANY (NUMERIC '0', NUMERIC '100') AS round_amount
FROM invoices_cq4x7y;

SELECT ADD_MONTHS(issued_on, 3) AS review_on, invoice_id FROM invoices_cq4x7y;
