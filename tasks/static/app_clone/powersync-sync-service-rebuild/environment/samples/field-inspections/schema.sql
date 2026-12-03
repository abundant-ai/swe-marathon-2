CREATE TABLE districts (id text PRIMARY KEY, name text);
CREATE TABLE inspectors (id text PRIMARY KEY, district_id text, name text);
CREATE TABLE inspections (
  id text PRIMARY KEY,
  district_id text,
  address text,
  checklist jsonb,
  scheduled_for timestamp,
  outcome text
);
