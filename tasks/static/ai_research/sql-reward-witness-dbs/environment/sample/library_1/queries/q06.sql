SELECT book_id, COUNT(*), COUNT(placed_at), SUM(queue_no) FROM holds GROUP BY book_id
