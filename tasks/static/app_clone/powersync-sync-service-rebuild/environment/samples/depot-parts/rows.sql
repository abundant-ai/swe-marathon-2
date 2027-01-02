INSERT INTO parts VALUES ('p1', 'VLV-100', 'Gate valve 100mm', 84.50, false),
  ('p2', 'MTR-7', 'Water meter, class C', 129.00, false), ('p3', 'SEAL-9', 'Flange seal', 3.20, true);
INSERT INTO depots VALUES ('d-north', 'Tamworth', '2019-04-01'), ('d-coast', 'Newcastle', '2021-09-15');
INSERT INTO depot_stock VALUES ('s1', 'd-north', 'p1', 12, '2026-11-02 07:30:00+00'),
  ('s2', 'd-north', 'p2', 3, '2026-11-02 07:31:10+00'), ('s3', 'd-coast', 'p1', 0, '2026-11-03 06:00:00+00');
INSERT INTO reservations (id, part_id, depot_id, reserved_by, qty, created_at)
  VALUES ('r1', 'p1', 'd-north', 'tech-ana', 2, '2026-11-04 08:00:00+00');
