SELECT line_role, SUM(shirt) FROM players GROUP BY line_role HAVING SUM(shirt) > 55
