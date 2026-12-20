SELECT t.id, v.name FROM teams t JOIN venues v ON t.home_id = v.id WHERE v.capacity > 45050
