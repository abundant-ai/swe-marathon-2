SELECT id, wage FROM staff WHERE (wage > 30.00 OR role IN ('host')) AND wage IS NOT NULL
