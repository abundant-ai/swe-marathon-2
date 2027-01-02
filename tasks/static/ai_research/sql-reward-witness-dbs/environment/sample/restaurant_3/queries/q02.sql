SELECT role, SUM(wage) FROM staff GROUP BY role HAVING SUM(wage) > 27.60
