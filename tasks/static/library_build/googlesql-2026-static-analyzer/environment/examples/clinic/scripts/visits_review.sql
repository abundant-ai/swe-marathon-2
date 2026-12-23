-- Clinic: weekly visit review.

SELECT
    c.specialty,
    COUNT(*) AS visits,
    AVG(v.duration_min) AS mean_minutes,
    MAX(v.vitals.systolic) AS max_systolic
FROM visits_cq6v1w AS v
JOIN clinicians_cq3t9u AS c ON c.clinician_id = v.clinician_id
WHERE v.scheduled_at >= DATETIME '2026-02-02 00:00:00'
GROUP BY c.specialty;

SELECT v.visit_id, age_on_cq9b3c(p.born_on, DATE(v.scheduled_at)) AS age_at_visit
FROM visits_cq6v1w AS v
JOIN patients_cq8r2s AS p USING (patient_id);

SELECT v.visit_id, age_on_cq9b3c(p.born_on, v.scheduled_at) AS age_at_visit
FROM visits_cq6v1w AS v
JOIN patients_cq8r2s AS p USING (patient_id);

SELECT patient_id, visit_id, outcome
FROM visits_cq6v1w
WHERE outcome = 'admitted'
    AND duration_min > 'long';

SELECT visit_id, code
FROM visits_cq6v1w, UNNEST(codes) AS code WITH OFFSET AS code;

SELECT
    visit_id,
    LAG(scheduled_at) OVER (PARTITION BY patient_id ORDER BY scheduled_at) AS previous_visit,
    DATETIME_DIFF(scheduled_at, LAG(scheduled_at) OVER (PARTITION BY patient_id ORDER BY scheduled_at), DAY) AS gap_days
FROM visits_cq6v1w;

SELECT patient_id
FROM visits_cq6v1w
WHERE ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY scheduled_at DESC) = 1;

SELECT * EXCEPT (vitals, codes) FROM visits_cq6v1w WHERE room_code = 'B2';

SELECT * EXCEPT (vital) FROM visits_cq6v1w;

SELECT twice_cq7f2g(duration_min) AS doubled, twice_cq7f2g(vitals.temp_c) AS hot
FROM visits_cq6v1w;

SELECT * FROM visits_since_cq5h8i(DATE '2026-01-01') WHERE outcome IS NOT NULL;
