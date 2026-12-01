-- Development database only. One extra game with 3 courts, 200,000 visitors and 200,000 tickets
-- spread over 90 days. Only tickets from the last hour are waiting, like a real queue.
INSERT INTO games (code, staff_code) VALUES ('PERFTEST', 'PERFSTAF');

INSERT INTO courts (game_id, number, name, active)
SELECT g.id, n, 'Court ' || n, true
FROM games g, generate_series(1, 3) AS n
WHERE g.code = 'PERFTEST';

INSERT INTO visitors (token) SELECT gen_random_uuid() FROM generate_series(1, 200000);

WITH vs AS (
    SELECT id, row_number() OVER (ORDER BY id DESC) AS rn FROM visitors LIMIT 200000
), cs AS (
    SELECT array_agg(c.id ORDER BY c.number) AS ids
    FROM courts c JOIN games g ON g.id = c.game_id WHERE g.code = 'PERFTEST'
), base AS (
    SELECT n,
           cs.ids[1 + floor(random() * 3)::int] AS court_id,
           now() - random() * INTERVAL '90 days' AS created_at
    FROM generate_series(1, 200000) AS n, cs
), numbered AS (
    SELECT b.*, row_number() OVER (PARTITION BY court_id ORDER BY created_at) AS number
    FROM base b
)
INSERT INTO tickets (court_id, visitor_id, number, group_name, players, status, created_at, called_at)
SELECT nb.court_id, vs.id, nb.number, 'Group ' || nb.n, 2 + 2 * (random() < 0.5)::int,
       CASE WHEN nb.created_at > now() - INTERVAL '1 hour' THEN 'waiting'
            ELSE (ARRAY['served','served','served','served','served','served','served',
                        'no-show','left','left'])[1 + floor(random() * 10)::int] END,
       nb.created_at,
       CASE WHEN nb.created_at <= now() - INTERVAL '1 hour'
            THEN nb.created_at + random() * INTERVAL '20 minutes' END
FROM numbered nb JOIN vs ON vs.rn = nb.n;

UPDATE courts c
SET last_ticket_number = issued.last_number
FROM (
    SELECT t.court_id, MAX(t.number) AS last_number
    FROM tickets t
    JOIN courts c ON c.id = t.court_id
    JOIN games g ON g.id = c.game_id
    WHERE g.code = 'PERFTEST'
    GROUP BY t.court_id
) AS issued
WHERE c.id = issued.court_id;

ANALYZE tickets;
ANALYZE courts;
ANALYZE visitors;

SELECT status, count(*) FROM tickets GROUP BY 1 ORDER BY 1;
