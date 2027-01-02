-- Member activity, pipe syntax.

FROM loans_lx9q1d
|> WHERE borrowed_at >= TIMESTAMP '2025-01-01 00:00:00+00'
|> AGGREGATE COUNT(*) AS loans, COUNT(DISTINCT isbn) AS titles GROUP BY member_id
|> WHERE loans > 10
|> ORDER BY loans DESC
|> LIMIT 20;

FROM members_lx4k2p
|> EXTEND DATE_DIFF(CURRENT_DATE(), joined_on, YEAR) AS years_member
|> WHERE years_member >= 5
|> SELECT member_id, full_name, years_member;

FROM members_lx4k2p
|> DROP email
|> SELECT member_id, email;

FROM holds_lx5t6r
|> AGGREGATE MAX(queue_position) AS longest_queue GROUP BY isbn
|> SELECT isbn, status, longest_queue;

FROM members_lx4k2p AS m
|> JOIN loans_lx9q1d AS l ON l.member_id = m.member_id
|> WHERE l.channel = 'app'
|> SELECT m.member_id, l.loan_id, l.due_on;

SELECT m.member_id, rl.title, rl.added_on
FROM members_lx4k2p AS m, UNNEST(m.reading_lists) AS rl
WHERE 'crime' IN UNNEST(rl.tags);

SELECT member_id, JSON_VALUE(preferences, '$.language') AS lang, preferences.newsletter
FROM members_lx4k2p;

SELECT member_id, label_lx6e3f(member_id) AS tag, label_lx6e3f(joined_on) AS joined_tag
FROM members_lx4k2p;

SELECT member_id, label_lx6e3f(reading_lists) AS lists_tag
FROM members_lx4k2p;

SELECT tier, avg_positive_lx4i7j(CAST(home_branch AS FLOAT64)) AS avg_branch
FROM members_lx4k2p
GROUP BY tier;
