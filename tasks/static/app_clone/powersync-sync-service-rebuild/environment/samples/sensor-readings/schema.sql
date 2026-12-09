CREATE TABLE stations (id text PRIMARY KEY, name text, online boolean, settings jsonb);
CREATE TABLE station_techs (id text PRIMARY KEY, station_id text, tech text);
CREATE TABLE readings (
  id text PRIMARY KEY,
  station_id text,
  flow double precision,
  pressure numeric(8,3),
  alarms boolean[],
  taken_at timestamptz
);
