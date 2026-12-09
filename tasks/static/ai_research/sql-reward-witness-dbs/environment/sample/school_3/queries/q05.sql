SELECT c.id, r.code FROM courses c JOIN rooms r ON c.room_id = r.id WHERE (r.code LIKE 'RM%' OR r.code = 'RM-069') AND r.capacity <> 94
