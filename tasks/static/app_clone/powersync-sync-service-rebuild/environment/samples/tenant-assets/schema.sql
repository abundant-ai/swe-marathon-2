CREATE SCHEMA council_ashby;
CREATE SCHEMA council_brook;
CREATE TABLE council_ashby.assets (id text PRIMARY KEY, kind text, installed_on date, serial text);
CREATE TABLE council_brook.assets (id text PRIMARY KEY, kind text, installed_on date, serial text);
