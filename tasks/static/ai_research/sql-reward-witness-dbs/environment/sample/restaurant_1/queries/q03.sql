SELECT d.role, d.m FROM (SELECT role, MAX(wage) AS m FROM staff GROUP BY role) d WHERE d.m > (SELECT AVG(wage) FROM staff)
