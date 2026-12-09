SELECT q.c1, q.c2 FROM (SELECT id, pages FROM books WHERE pages <= 1021 OR isbn = 'IS-953' AND genre <> 'novel' AND isbn LIKE 'IS%') AS q(c1, c2) WHERE q.c2 <= 607
