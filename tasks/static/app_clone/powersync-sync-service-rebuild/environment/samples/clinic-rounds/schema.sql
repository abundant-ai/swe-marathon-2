CREATE TABLE wards (id text PRIMARY KEY, name text);
CREATE TABLE ward_staff (id text PRIMARY KEY, ward_id text, clinician_id text);
CREATE TABLE patients (id text PRIMARY KEY, ward_id text, display_name text, admitted_at timestamptz, bed integer);
CREATE TABLE observations (
  id text PRIMARY KEY,
  patient_id text,
  ward_id text,
  pulse integer,
  temperature numeric(4,1),
  taken_at timestamptz
);
