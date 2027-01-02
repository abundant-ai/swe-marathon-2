SELECT COUNT(*), MIN(school_year), MAX(school_year), AVG(school_year) FROM students WHERE born_on < DATE '2013-04-07' AND boarder
