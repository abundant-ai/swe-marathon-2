SELECT COUNT(*), MIN(queue_no), MAX(queue_no), AVG(queue_no) FROM holds WHERE queue_no < 6 AND queue_no <= 5
