INSERT INTO wards VALUES ('w3', 'Ward 3'), ('w5', 'Ward 5');
INSERT INTO ward_staff VALUES ('ws1', 'w3', 'dr-lee'), ('ws2', 'w5', 'dr-lee'), ('ws3', 'w5', 'nurse-kim');
INSERT INTO patients VALUES ('pt1', 'w3', 'M. Jones', '2026-11-18 22:10:00+00', 4),
  ('pt2', 'w5', 'R. Patel', '2026-11-19 03:45:00+00', 11);
INSERT INTO observations VALUES ('o1', 'pt1', 'w3', 82, 37.1, '2026-11-20 06:00:00+00'),
  ('o2', 'pt2', 'w5', 101, 38.4, '2026-11-20 06:05:00+00');
