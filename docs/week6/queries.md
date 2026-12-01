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