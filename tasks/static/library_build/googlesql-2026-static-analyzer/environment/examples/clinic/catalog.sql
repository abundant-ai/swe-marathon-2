CREATE TABLE patients_cq8r2s (
    patient_id STRING,
    born_on DATE,
    sex STRING,
    postcode STRING,
    registered_at TIMESTAMP,
    allergies ARRAY<STRING>,
    contact STRUCT<phone STRING, email STRING, consent BOOL>,
    notes JSON
);

CREATE TABLE clinicians_cq3t9u (
    clinician_id INT64,
    name STRING,
    specialty STRING,
    grade STRING,
    started_on DATE,
    rota ARRAY<STRUCT<weekday STRING, start_time TIME, end_time TIME>>
);

CREATE TABLE visits_cq6v1w (
    visit_id INT64,
    patient_id STRING,
    clinician_id INT64,
    room_code STRING,
    scheduled_at DATETIME,
    duration_min INT64,
    outcome STRING,
    vitals STRUCT<pulse INT64, systolic INT64, diastolic INT64, temp_c FLOAT64>,
    codes ARRAY<STRING>
);

CREATE TABLE invoices_cq4x7y (
    invoice_id INT64,
    visit_id INT64,
    issued_on DATE,
    total NUMERIC,
    insurer STRING,
    lines ARRAY<STRUCT<code STRING, units INT64, price NUMERIC>>,
    paid_at TIMESTAMP
);

CREATE TABLE labs_cq2z5a (
    sample_id STRING,
    visit_id INT64,
    test_code STRING,
    collected_at TIMESTAMP,
    value FLOAT64,
    unit STRING,
    flags ARRAY<STRING>,
    reference_range RANGE<DATE>
);

CREATE FUNCTION age_on_cq9b3c(born DATE, d DATE) RETURNS INT64 AS (
    DATE_DIFF(d, born, YEAR)
);

CREATE FUNCTION bmi_band_cq1d6e(bmi FLOAT64) RETURNS STRING AS (
    CASE WHEN bmi < 18.5 THEN 'low' WHEN bmi < 25 THEN 'normal' ELSE 'high' END
);

CREATE FUNCTION twice_cq7f2g(x ANY TYPE) AS (
    x * 2
);

CREATE TABLE FUNCTION visits_since_cq5h8i(d DATE)
RETURNS TABLE<visit_id INT64, patient_id STRING, outcome STRING> AS (
    SELECT visit_id, patient_id, outcome FROM visits_cq6v1w WHERE DATE(scheduled_at) >= d
);

CREATE CONSTANT clinic_open_cq0j4k = TIME '08:00:00';
