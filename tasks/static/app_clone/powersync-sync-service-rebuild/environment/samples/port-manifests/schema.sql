CREATE TABLE vessels (id text PRIMARY KEY, name text, flag char(2));
CREATE TABLE manifests (id text PRIMARY KEY, vessel_id text, voyage text, closed boolean, cargo jsonb);
CREATE TABLE containers (id text PRIMARY KEY, manifest_id text, vessel_id text, iso_code text, gross_kg integer);
