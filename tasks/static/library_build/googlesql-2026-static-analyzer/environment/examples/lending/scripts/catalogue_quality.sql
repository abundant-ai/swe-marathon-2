-- Catalogue checks before the stock import.

SELECT isbn, title, ARRAY_LENGTH(subjects) AS n_subjects
FROM books_lx7m3a
WHERE ARRAY_LENGTH(subjects) = 0 OR subjects IS NULL;

SELECT
    genre,
    APPROX_COUNT_DISTINCT(author) AS authors,
    MAX(list_price) AS dearest,
    ARRAY_AGG(title ORDER BY published_year DESC LIMIT 3) AS newest_titles
FROM books_lx7m3a
GROUP BY genre;

SELECT b.isbn, s AS subject
FROM books_lx7m3a AS b, UNNEST(b.subjects) AS s
WHERE s LIKE '%history%';

SELECT b.title, b.shelf.aisle, b.shelf.slot
FROM books_lx7m3a AS b
WHERE b.shelf.branch = 2
ORDER BY b.shelf.aisle, b.shelf.slot;

SELECT b.title, b.shelf.row
FROM books_lx7m3a AS b;

SELECT title FROM books_lx7m3a ORDER BY shelf;

SELECT
    author,
    title,
    RANK() OVER (PARTITION BY author ORDER BY published_year) AS nth_book
FROM books_lx7m3a
QUALIFY nth_book = 1;

SELECT
    author,
    title,
    RANK() OVER (PARTITION BY author ORDER BY published_year) AS nth_book
FROM books_lx7m3a
QUALIFY RANK() OVER (PARTITION BY author ORDER BY published_year) = 1;

SELECT genre, published_year::STRING AS year_text, list_price::FLOAT64 AS price
FROM books_lx7m3a;

SELECT CASE WHEN page_count > 500 THEN 'long' WHEN page_count > 200 THEN 'medium' ELSE 0 END AS size_band
FROM books_lx7m3a;

SELECT DISTINCT genre
FROM books_lx7m3a
ORDER BY list_price;

SELECT [published_year, page_count, list_price] AS numbers FROM books_lx7m3a;
