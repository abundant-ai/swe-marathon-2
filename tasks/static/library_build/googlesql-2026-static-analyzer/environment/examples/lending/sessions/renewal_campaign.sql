-- Renewal campaign notebook.

CREATE TEMP TABLE lapsed AS
SELECT m.member_id, m.full_name, m.email, MAX(l.borrowed_at) AS last_loan
FROM members_lx4k2p AS m
LEFT JOIN loans_lx9q1d AS l USING (member_id)
GROUP BY m.member_id, m.full_name, m.email;

SELECT COUNT(*) AS lapsed_members
FROM lapsed
WHERE last_loan < TIMESTAMP '2025-06-01 00:00:00+00';

CREATE TEMP FUNCTION months_away(last_loan TIMESTAMP) AS (
    DATE_DIFF(CURRENT_DATE(), DATE(last_loan), MONTH)
);

SELECT member_id, months_away(last_loan) AS months
FROM lapsed
ORDER BY months DESC;

CREATE TEMP TABLE campaign (member_id INT64, offer STRING, sent_on DATE);

SELECT c.offer, COUNT(*) AS n
FROM campaign AS c
JOIN lapsed AS l USING (member_id)
GROUP BY c.offer;

CREATE TEMP TABLE lapsed AS SELECT member_id FROM members_lx4k2p;

SELECT member_id, offer, months_away(sent_on) AS m FROM campaign;

CREATE TEMP TABLE FUNCTION offers_since(d DATE) AS (
    SELECT member_id, offer FROM campaign WHERE sent_on >= d
);

SELECT * FROM offers_since(DATE '2026-01-01');
