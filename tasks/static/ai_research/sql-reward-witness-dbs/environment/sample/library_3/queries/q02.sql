SELECT id, CASE WHEN pages > 806 THEN 'high' WHEN pages IS NULL THEN 'none' ELSE 'low' END, COALESCE(pages, 1204) FROM books
