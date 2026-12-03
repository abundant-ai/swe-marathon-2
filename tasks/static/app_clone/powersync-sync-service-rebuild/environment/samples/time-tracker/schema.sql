CREATE TABLE projects (id bigint PRIMARY KEY, code text, client text);
CREATE TABLE project_members (id bigint PRIMARY KEY, project_id bigint, person text);
CREATE TABLE time_entries (id bigint PRIMARY KEY, project_id bigint, person text, worked_on date, hours numeric(4,2));
