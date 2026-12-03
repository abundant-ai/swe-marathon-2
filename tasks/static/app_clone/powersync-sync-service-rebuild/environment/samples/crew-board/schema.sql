CREATE TABLE crews (id text PRIMARY KEY, name text, region text);
CREATE TABLE crew_members (crew_id text, technician_id text, joined_on date, PRIMARY KEY (crew_id, technician_id));
CREATE TABLE jobs (
  id text PRIMARY KEY,
  crew_id text,
  title text,
  status text,
  priority smallint,
  updated_at timestamptz
);
CREATE TABLE job_notes (id text PRIMARY KEY, job_id text, author text, body text, written_at timestamptz);
