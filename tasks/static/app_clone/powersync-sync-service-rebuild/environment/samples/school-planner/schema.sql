CREATE TABLE classes (id integer PRIMARY KEY, title text, room text);
CREATE TABLE class_teachers (id integer PRIMARY KEY, class_id integer, teacher text);
CREATE TABLE assignments (id integer PRIMARY KEY, class_id integer, title text, due date, weight real);
CREATE TABLE submissions (id integer PRIMARY KEY, assignment_id integer, student text, mark numeric, late boolean);
