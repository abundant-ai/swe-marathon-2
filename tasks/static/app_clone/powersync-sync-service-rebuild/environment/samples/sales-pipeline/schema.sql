CREATE TABLE territories (id text PRIMARY KEY, label text);
CREATE TABLE territory_reps (id text PRIMARY KEY, territory_id text, rep text);
CREATE TABLE accounts (id text PRIMARY KEY, territory_id text, company text, tier text);
CREATE TABLE deals (id text PRIMARY KEY, account_id text, owner text, stage text, amount numeric(12,2), closes_on date);
