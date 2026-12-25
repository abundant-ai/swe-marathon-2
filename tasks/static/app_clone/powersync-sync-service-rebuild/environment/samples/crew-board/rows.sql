INSERT INTO crews VALUES ('c1', 'North pumps', 'north'), ('c2', 'Coast mains', 'coast');
INSERT INTO crew_members VALUES ('c1', 'ana', '2025-01-10'), ('c2', 'ana', '2026-06-01'), ('c2', 'raj', '2024-03-03');
INSERT INTO jobs VALUES ('j1', 'c1', 'Replace meter at 14 Hill St', 'open', 2, '2026-11-20 09:00:00+00'),
  ('j2', 'c2', 'Leak on Shore Rd', 'assigned', 1, '2026-11-20 09:05:00+00'),
  ('j3', 'c2', 'Hydrant check', 'done', 3, '2026-11-19 16:40:00+00');
INSERT INTO job_notes VALUES ('n1', 'j2', 'raj', 'Isolated at valve 7', '2026-11-20 10:00:00+00');
