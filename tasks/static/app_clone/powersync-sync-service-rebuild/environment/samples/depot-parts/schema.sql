CREATE TABLE parts (
  id text PRIMARY KEY,
  sku text NOT NULL,
  description text,
  unit_price numeric(10,2),
  discontinued boolean DEFAULT false
);
CREATE TABLE depots (id text PRIMARY KEY, city text, opened_on date);
CREATE TABLE depot_stock (
  id text PRIMARY KEY,
  depot_id text REFERENCES depots(id),
  part_id text REFERENCES parts(id),
  on_hand integer,
  counted_at timestamptz
);
CREATE TABLE reservations (
  id text PRIMARY KEY,
  part_id text,
  depot_id text,
  reserved_by text,
  qty integer,
  created_at timestamptz DEFAULT now()
);
