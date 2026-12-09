INSERT INTO stations VALUES ('st1', 'Hill Rd pumps', true, '{"auto": true, "limits": [1.5, 9.25]}');
INSERT INTO station_techs VALUES ('x1', 'st1', 'ana');
INSERT INTO readings VALUES ('rd1', 'st1', 12.5, 3.250, ARRAY[false, true], '2026-11-20 05:00:00.000123+00'),
  ('rd2', 'st1', 'NaN', 0.000, ARRAY[]::boolean[], '2026-11-20 05:05:00+00');
