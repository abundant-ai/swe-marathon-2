INSERT INTO territories VALUES ('t-hunter', 'Hunter'), ('t-central', 'Central West');
INSERT INTO territory_reps VALUES ('tr1', 't-hunter', 'sam');
INSERT INTO accounts VALUES ('a1', 't-hunter', 'Maitland Water', 'gold'), ('a2', 't-central', 'Orange Council', 'silver');
INSERT INTO deals VALUES ('dl1', 'a1', 'sam', 'proposal', 48000.00, '2026-12-15'),
  ('dl2', 'a2', 'sam', 'discovery', 12500.50, '2027-02-01');
