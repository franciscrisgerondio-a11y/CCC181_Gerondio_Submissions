# Week 6 queries

## 1. Staff dashboard: one join (FR-04)

```sql
SELECT t.id, t.court_id, t.number,
       'C' || CAST(c.number AS text) || '-' || lpad(CAST(t.number AS text), 3, '0') AS code,
       c.name AS court, t.group_name, t.players, t.status, t.created_at
FROM tickets t
JOIN courts c ON c.id = t.court_id
JOIN games  g ON g.id = c.game_id
WHERE g.id = :game_id
  AND c.deleted_at IS NULL
  AND t.status IN ('waiting', 'called')
  AND (CAST(:court_id AS integer) IS NULL OR t.court_id = :court_id)
ORDER BY t.court_id, t.number
```

Counted from the terminal log of one `GET /g/<code>/staff` request (the 5 second `/staff/live` refreshes are not counted).

| Check | Before (Week 4) | After (Week 6) |
| --- | --- | --- |
| SELECT statements for the ticket queue | 1 | 1 |
| SELECT statements for the whole page | 7 | 7 |

The counts are the same because Week 4 already avoided the N+1 problem. The dashboard loaded every court first, so reading `t.court` for each ticket used the court already in memory and sent no extra query. What the join changes is where the work happens. The database now returns the court name and the ticket code with each row, and the query is limited to one game and to courts that are not deleted, so the template no longer needs a Court object for every ticket.

Row count check:

| Source | Count |
| --- | --- |
| `SELECT count(*) ... status IN ('waiting', 'called')` in psql | 3 |
| Rows shown on the dashboard | 3 |
| Match? | Yes |

## 2. Position in line: window function (FR-02)

```sql
WITH line AS (
    SELECT id,
           ROW_NUMBER() OVER (PARTITION BY court_id ORDER BY number) AS place,
           COUNT(*)     OVER (PARTITION BY court_id)                 AS in_line
    FROM tickets
    WHERE status = 'waiting'
)
SELECT place, in_line FROM line WHERE id = :ticket_id
```

The numbering restarts for each court. `number` is unique inside a court and counts up in join order, so it breaks ties. The CTE numbers every waiting ticket first, so the outer `WHERE id = ...` cannot shrink the line to one row.

## 3. Daily summary: GROUP BY, FILTER and a CTE (FR-15)

```sql
WITH daily AS (
    SELECT (t.created_at AT TIME ZONE 'Asia/Manila')::date AS day,
           COUNT(*)                                        AS joined,
           COUNT(*) FILTER (WHERE t.status = 'served')     AS served,
           COUNT(*) FILTER (WHERE t.status = 'no-show')    AS no_show,
           COUNT(*) FILTER (WHERE t.status = 'left')       AS left_queue
    FROM tickets t
    JOIN courts c ON c.id = t.court_id
    WHERE c.game_id = :game_id
      AND t.created_at >= ((now() AT TIME ZONE 'Asia/Manila')::date - 6)::timestamp
                          AT TIME ZONE 'Asia/Manila'
    GROUP BY 1
)
SELECT day, joined, served, no_show, left_queue,
       ROUND(100.0 * served / joined, 1) AS served_pct
FROM daily
ORDER BY day DESC
LIMIT 7
```

## 4. Today by court: LEFT JOIN (FR-15)

```sql
SELECT c.name,
       COUNT(t.id) AS tickets,
       AVG(t.called_at - t.created_at) AS avg_wait
FROM courts c
LEFT JOIN tickets t
       ON t.court_id = c.id
      AND t.created_at >= (now() AT TIME ZONE 'Asia/Manila')::date::timestamp
                          AT TIME ZONE 'Asia/Manila'
      AND t.created_at <  ((now() AT TIME ZONE 'Asia/Manila')::date + 1)::timestamp
                          AT TIME ZONE 'Asia/Manila'
WHERE c.game_id = :game_id AND c.deleted_at IS NULL
GROUP BY c.id, c.number, c.name
ORDER BY tickets DESC, c.number
```

The date test is in `ON`, so a court with no tickets today still appears with 0. The date is a range, not a function of `created_at`, so the index on `(court_id, created_at)` can be used.

## 5. Waiting long: scalar subquery (FR-04)

Added to the dashboard query as one more column:

```sql
t.status = 'waiting'
  AND t.created_at < now() - (
      SELECT AVG(t2.called_at - t2.created_at)
      FROM tickets t2
      JOIN courts c2 ON c2.id = t2.court_id
      WHERE c2.game_id = :game_id AND t2.called_at IS NOT NULL
  ) AS waiting_long
```

The average is taken over this game only. Until a group has been called, the average is NULL and no row is flagged.

## 6. Persona report: groups that left before being served (FR-13)

```sql
SELECT (t.created_at AT TIME ZONE 'Asia/Manila')::date AS day,
       c.name AS court,
       COUNT(*) FILTER (WHERE t.status = 'left') AS left_queue,
       COUNT(*) AS joined,
       ROUND(100.0 * COUNT(*) FILTER (WHERE t.status = 'left') / COUNT(*), 1) AS left_pct
FROM tickets t
JOIN courts c ON c.id = t.court_id
WHERE c.game_id = :game_id
  AND t.created_at >= ((now() AT TIME ZONE 'Asia/Manila')::date - 13)::timestamp
                      AT TIME ZONE 'Asia/Manila'
GROUP BY 1, c.id, c.number, c.name
HAVING COUNT(*) FILTER (WHERE t.status = 'left') > 0
ORDER BY day DESC, c.number
LIMIT 14
```

`HAVING` hides court days where nobody left.

## 7. Check the numbers by hand

Test data in a brand new game: 4 groups join Court 1, 1 group joins Court 2, none join Court 3. Call and serve the first two groups on Court 1. The third group on Court 1 leaves.

| Query | Expected | Actual | Match? |
| --- | --- | --- | --- |
| Daily summary, today | joined 5, served 2, no show 0, left 1, 40.0% | joined 5, served 2, no show 0, left 1, 40.0% | Yes |
| Today by court | Court 1: 4, Court 2: 1, Court 3: 0 | Court 1: 4 (average wait 3 min), Court 2: 1, Court 3: 0 | Yes |
| Persona report, today | Court 1: left 1, joined 4, 25.0% | Court 1: left 1, joined 4, 25.0% | Yes |
| Waiting long, before anyone is called | No badge on any row | No badge on any row | Yes |