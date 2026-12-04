-- Overdue loans per branch, for the Monday report.

SELECT
    b.branch_name,
    COUNT(*) AS overdue_loans,
    SUM(DATE_DIFF(CURRENT_DATE(), l.due_on, DAY)) AS days_overdue
FROM loans_lx9q1d AS l
JOIN branches_lx2h8c AS b ON b.branch_id = l.branch_id
WHERE l.returned_on IS NULL
    AND l.due_on < CURRENT_DATE()
GROUP BY b.branch_name
ORDER BY overdue_loans DESC;

-- members with the longest-running overdue item
SELECT
    m.full_name,
    m.tier,
    MIN(l.due_on) AS oldest_due
FROM members_lx4k2p AS m
JOIN loans_lx9q1d AS l USING (member_id)
WHERE l.returned_on IS NULL
GROUP BY m.full_name, m.tier
HAVING MIN(l.due_on) < DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY);

-- fees owed, using the catalog's fee function
SELECT
    l.loan_id,
    overdue_fee_lx8c4d(due_in_days_lx1a2b(CURRENT_DATE(), l.due_on), NUMERIC '0.25') AS fee
FROM loans_lx9q1d AS l
WHERE l.returned_on IS NULL;

-- same with the grace period applied
SELECT
    l.loan_id,
    overdue_fee_lx8c4d(due_in_days_lx1a2b(CURRENT_DATE(), l.due_on) - grace_days_lx2o8p, 0.25) AS fee
FROM loans_lx9q1d AS l;

SELECT
    l.loan_id,
    l.membr_id
FROM loans_lx9q1d AS l
WHERE l.renewals > 2;

SELECT
    branch_id,
    loan_id,
    COUNT(*) AS n
FROM loans_lx9q1d
GROUP BY branch_id;

SELECT
    channel,
    COUNTIF(returned_on IS NULL) AS still_out,
    ROUND(AVG(renewals), 2) AS avg_renewals
FROM loans_lx9q1d
GROUP BY 1
ORDER BY 2 DESC
LIMIT 5;

SELECT * FROM open_loans_lx3k9l(3) WHERE due_on < DATE '2026-01-01';

SELECT * FROM open_loans_lx3k9l('north');

SELECT f.fine_id, f.amount + 1.5 AS bumped, f.issued_on + 7 AS reminder_day
FROM fines_lx3w9e AS f;
