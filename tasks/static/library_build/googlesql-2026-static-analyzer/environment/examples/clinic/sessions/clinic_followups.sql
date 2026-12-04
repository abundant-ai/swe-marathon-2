-- Follow-up list for the nurse team.

CREATE TEMP TABLE recent AS
SELECT v.visit_id, v.patient_id, v.outcome, DATE(v.scheduled_at) AS visit_day
FROM visits_cq6v1w AS v
WHERE v.scheduled_at >= DATETIME '2026-01-01 00:00:00';

CREATE TEMP TABLE flagged AS
SELECT r.patient_id, r.visit_day, l.test_code, l.value
FROM recent AS r
JOIN labs_cq2z5a AS l USING (visit_id)
WHERE 'H' IN UNNEST(l.flags);

SELECT patient_id, COUNT(DISTINCT test_code) AS high_tests
FROM flagged
GROUP BY patient_id
HAVING COUNT(DISTINCT test_code) > 1;

CREATE TEMP FUNCTION followup_day(d DATE, urgent BOOL) AS (
    IF(urgent, DATE_ADD(d, INTERVAL 2 DAY), DATE_ADD(d, INTERVAL 14 DAY))
);

SELECT patient_id, followup_day(visit_day, value > 10) AS call_on FROM flagged;

SELECT patient_id, followup_day(visit_day, 'yes') AS call_on FROM flagged;

CREATE TEMP TABLE calls AS
SELECT DISTINCT patient_id, followup_day(visit_day, TRUE) AS call_on FROM flagged;

SELECT c.patient_id, c.call_on, p.contact.phone
FROM calls AS c
JOIN patients_cq8r2s AS p USING (patient_id)
ORDER BY c.call_on;

SELECT patient_id, call_on, outcome FROM calls;
