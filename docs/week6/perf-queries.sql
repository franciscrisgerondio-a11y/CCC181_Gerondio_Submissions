SELECT c.id AS cid, c.game_id AS gid
FROM courts c JOIN games g ON g.id = c.game_id
WHERE g.code = 'PERFTEST' ORDER BY c.number LIMIT 1 \gset
SELECT visitor_id AS vid FROM tickets WHERE court_id = :cid ORDER BY id DESC LIMIT 1 \gset

\echo '--- Q1 tickets of one visitor (runs on every page)'
EXPLAIN ANALYZE
SELECT tickets.id, tickets.court_id, tickets.status
FROM tickets JOIN courts ON courts.id = tickets.court_id
WHERE tickets.visitor_id = :vid AND courts.game_id = :gid
ORDER BY tickets.created_at, tickets.id;

\echo '--- Q2 daily summary'
EXPLAIN ANALYZE
WITH daily AS (
    SELECT (t.created_at AT TIME ZONE 'Asia/Manila')::date AS day,
           COUNT(*) AS joined,
           COUNT(*) FILTER (WHERE t.status = 'served') AS served
    FROM tickets t JOIN courts c ON c.id = t.court_id
    WHERE c.game_id = :gid
      AND t.created_at >= ((now() AT TIME ZONE 'Asia/Manila')::date - 6)::timestamp
                          AT TIME ZONE 'Asia/Manila'
    GROUP BY 1
)
SELECT day, joined, served FROM daily ORDER BY day DESC LIMIT 7;

\echo '--- Q3 today by court'
EXPLAIN ANALYZE
SELECT c.name, COUNT(t.id) AS tickets, AVG(t.called_at - t.created_at) AS avg_wait
FROM courts c
LEFT JOIN tickets t
       ON t.court_id = c.id
      AND t.created_at >= (now() AT TIME ZONE 'Asia/Manila')::date::timestamp AT TIME ZONE 'Asia/Manila'
      AND t.created_at <  ((now() AT TIME ZONE 'Asia/Manila')::date + 1)::timestamp AT TIME ZONE 'Asia/Manila'
WHERE c.game_id = :gid AND c.deleted_at IS NULL
GROUP BY c.id, c.number, c.name
ORDER BY tickets DESC, c.number;
