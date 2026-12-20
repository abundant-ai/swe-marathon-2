SELECT d.room_id, d.m FROM (SELECT room_id, MAX(credits) AS m FROM courses GROUP BY room_id) d WHERE d.m > (SELECT AVG(credits) FROM courses)
