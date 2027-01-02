-- Lab results.

SELECT test_code, unit, AVG(value) AS mean_value, STDDEV(value) AS sd
FROM labs_cq2z5a
GROUP BY test_code, unit;

SELECT sample_id, value
FROM labs_cq2z5a
WHERE 'H' IN UNNEST(flags) AND RANGE_CONTAINS(reference_range, DATE(collected_at));

SELECT sample_id, RANGE_START(reference_range) AS from_day, RANGE_END(reference_range) AS to_day
FROM labs_cq2z5a;

SELECT l.sample_id, v.outcome
FROM labs_cq2z5a AS l
LEFT JOIN visits_cq6v1w AS v ON v.visit_id = l.visit_id
WHERE v.outcome IS NULL;

SELECT test_code, COUNT(*) AS n
FROM labs_cq2z5a
GROUP BY test_code
HAVING n > 'ten';

SELECT JSON_VALUE(p.notes, '$.gp') AS gp_name, COUNT(*) AS patients
FROM patients_cq8r2s AS p
GROUP BY gp_name;

SELECT p.patient_id, a
FROM patients_cq8r2s AS p
CROSS JOIN UNNEST(p.allergies) AS a
WHERE p.contact.consent;

SELECT patient_id, contact.mobile FROM patients_cq8r2s;

SELECT EXTRACT(HOUR FROM collected_at) AS hour_of_day, COUNT(*) AS samples
FROM labs_cq2z5a
GROUP BY hour_of_day
ORDER BY hour_of_day;

SELECT EXTRACT(HOUR FROM DATE(collected_at)) AS h FROM labs_cq2z5a;
