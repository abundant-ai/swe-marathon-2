INSERT INTO vessels VALUES ('v-orca', 'Orca Spirit', 'NO'), ('v-kite', 'Kite Bay', 'AU');
INSERT INTO manifests VALUES ('m1', 'v-orca', '2611N', true, '{"hazmat": false, "classes": [3, 8]}'),
  ('m2', 'v-kite', '2612S', false, '{"hazmat": true}');
INSERT INTO containers VALUES ('MSCU1234565', 'm1', 'v-orca', '22G1', 18200),
  ('TGHU7654321', 'm2', 'v-kite', '45R1', 29870);
