SELECT COUNT(*), MIN(hours), MAX(hours), AVG(hours) FROM shifts WHERE hours > 8 AND work_on <> DATE '2025-07-01'
