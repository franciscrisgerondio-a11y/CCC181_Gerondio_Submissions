# Week 6 report: PivotPB queries, reports and REST API

The SQL examples, test results, and reflection below describe the Week 6 submission. The current app uses per-court ticket counters, looks up positions in batches, and returns every qualifying court and day in the 14-day departure report. See the [current setup instructions](../../README.md#run-it) for the Flask signing key and migration.

## 1. Title details

| | |
| --- | --- |
| App | PivotPB |
| Setting | Pickleball courts: players join a court's line, organizers call the next group |
| Name | Francis Cris Gerondio |
| Student ID | 2024-0861 |
| Section | CS3B |
| Date | December 2026 |
| Pull request | https://github.com/franciscrisgerondio-a11y/CCC181_Gerondio_Submissions/pull/7 |

## 2. Plan

The plan is in [docs/week6/plan.md](plan.md). It lists the questions the app asks (7 of them, each tied to a requirement) and the API endpoints with their methods, access rules, status codes and requirement IDs. The API is documented endpoint by endpoint in [docs/api.md](../api.md).

## 3. Queries

All queries use `text()` with named parameters, never f strings, and every one is limited to one game.

### Staff dashboard: a join of three tables (FR-04)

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

![Staff dashboard](screenshots/dashboard.png)

### Position in line: a window function (FR-02)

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

![My place](screenshots/my-place.png)

### Daily summary: GROUP BY, FILTER and a CTE (FR-15)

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

### Today by court: LEFT JOIN (FR-15)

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

### Waiting long: a scalar subquery (FR-04)

```sql
t.status = 'waiting'
  AND t.created_at < now() - (
      SELECT AVG(t2.called_at - t2.created_at)
      FROM tickets t2
      JOIN courts c2 ON c2.id = t2.court_id
      WHERE c2.game_id = :game_id AND t2.called_at IS NOT NULL
  ) AS waiting_long
```

### My own report: groups that left before being served (FR-13)

This is the report my organizer persona Lara asked for. It uses `GROUP BY` and `HAVING`.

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

The three reports are on the Reports page:

![Reports page](screenshots/reports.png)

## 4. Correctness

I checked the reports by hand with a new game: 4 groups joined Court 1, 1 group joined Court 2 and none joined Court 3. I called and served two groups on Court 1 and one group on Court 1 left.

| Query | Expected (by hand) | Actual | Match? |
| --- | --- | --- | --- |
| Daily summary, today | joined 5, served 2, no show 0, left 1, 40.0% | joined 5, served 2, no show 0, left 1, 40.0% | Yes |
| Today by court | Court 1: 4, Court 2: 1, Court 3: 0 | Court 1: 4 (average wait 3 min), Court 2: 1, Court 3: 0 | Yes |
| Persona report, today | Court 1: left 1, joined 4, 25.0% | Court 1: left 1, joined 4, 25.0% | Yes |

Court 3 is listed with 0 tickets, so the LEFT JOIN keeps courts with no tickets.

## 5. Concurrency

The two terminal test is in [concurrency.md](concurrency.md). With `FOR UPDATE`, the second terminal waited for the first to commit and then got the same ticket (ticket 10). With `FOR UPDATE SKIP LOCKED`, the second terminal did not wait and got the next ticket (ticket 12). Call next uses `SKIP LOCKED`, so two organizers get two different groups.

The same kind of race in my own setting is two groups joining the same court at the same moment. A row lock cannot help there, because the new row does not exist yet. `UNIQUE (court_id, number)` rejects the second insert, and the join route retries with the next number. A partial unique index also stops one visitor from holding two active tickets on a court.

## 6. Performance

I added 200,000 test tickets in a development database and measured with `EXPLAIN ANALYZE`. The full plans are in [performance.md](performance.md). I added two indexes with a migration: `ix_tickets_visitor_id` and `ix_tickets_court_created`. I also changed the reports to ask for a date range, because an index cannot be used when the query wraps `created_at` in a function.

| Query | Before | After | Plan after |
| --- | --- | --- | --- |
| Tickets of one visitor (runs on every page) | 12.3 ms, Seq Scan | 0.07 ms | Index Scan using `ix_tickets_visitor_id` |
| Daily summary | 62.3 ms, Seq Scan | 18.2 ms | Bitmap Index Scan on `ix_tickets_court_created` |
| Today by court | 51.6 ms, Seq Scan | 2.5 ms | Bitmap Index Scan on `ix_tickets_court_created` |

I did not add a separate index for the waiting line of a court, because the existing partial unique index already holds only waiting and called rows.

## 7. API

All paths start with `/api/v1/games/<code>`. Staff endpoints need the header `X-Staff-Code`. A player who made a ticket gets a `visitor_token` and uses it in `X-Visitor-Token`.

| Method and path | Purpose | Success | Errors |
| --- | --- | --- | --- |
| `GET /courts` | List courts with how many groups wait | 200 | 404 |
| `POST /courts` | Add a court | 201 | 400, 403, 404, 409, 422 |
| `PATCH /courts/{id}` | Rename or switch a court on or off | 200 | 400, 403, 404, 409, 422 |
| `DELETE /courts/{id}` | Delete a court | 204 | 403, 404 |
| `GET /tickets` | List tickets, filtered and paged | 200 | 400, 403, 404 |
| `POST /tickets` | Join a court's line | 201 | 400, 404, 409, 422 |
| `GET /tickets/{id}` | One ticket with its position | 200 | 404 |
| `PATCH /tickets/{id}` | Change status | 200 | 400, 403, 404, 409, 422 |
| `DELETE /tickets/{id}` | Remove a ticket | 204 | 403, 404 |
| `POST /courts/{id}/call-next` | Call the oldest waiting group | 200 | 403, 404, 409 |
| `GET /reports/daily` | Daily summary | 200 | 403 |

A success response and an error response:

![Success response](screenshots/api-success.png)

![Error response](screenshots/api-error.png)

## 8. Tests

The Postman collection is `pivotpb.postman_collection.json`. It has 45 requests with a success and a failure request for every endpoint. I ran it with Newman, Postman's own command line runner, because the Postman Collection Runner window did not open the collection on my computer. All 45 requests and 91 assertions passed. The full output is in [test-output.txt](test-output.txt).

![Newman results](screenshots/newman-results.png)

## 9. Reflection

The hardest part of this week was that several things I expected to work did not, and I only found out because I measured them. Nothing here was a crash, and each one looked fine until I counted queries, read a query plan, or thought about who could actually reach my endpoints. Below are the four lessons, and then the one change I want to make before my Flutter app starts using the API.

### 1. The join did not reduce my queries

I expected the one query join on the staff dashboard to cut the number of SELECT statements a lot. It did not actually reduced it, because my Week 4 code already loaded the courts first, so the dashboard was never doing one extra query per ticket in the first place. The join still gave me a cleaner result, since every row now arrives with the person, the court and the status together. But the lesson is that I should have counted the queries before I wrote the join, and not after.

### 2. My first indexed reports still used Seq Scans

After I added the indexes, I ran EXPLAIN ANALYZE on my reports and the plans still said Seq Scan. The index was there, but the queries gave PostgreSQL no reason to use it. A report that reads every ticket has nothing to skip, so scanning the whole table really is the cheapest plan. The plans only changed once I rewrote the queries to ask for a date range. That taught me that an index does not speed up a table, it speeds up a question that narrows the rows. I now check the plan after adding any index, instead of trusting that it helped.

### 3. Access depends on headers, not real logins

Right now staff and players are told apart by the codes sent in headers, not by accounts and logins. That works for my web app, but it becomes riskier when Flutter stores those codes on a phone. Anyone who copies a staff code gets staff power, and a code in a header can leak through logs or a shared screenshot. I do not think I need a full login system for this course, but the codes need protection before the mobile app depends on them.

### 4. GET /tickets works out each position separately

The list endpoint calls the position query once for every ticket it returns. With a short queue this is invisible, but a long list costs one query per ticket, which is the same N+1 pattern I was trying to remove from the dashboard in Part 2. It is ironic that I fixed it on one page and then created it again in the API.

## The one thing I would change before Flutter

I would protect the access codes first, because that is the problem that gets worse once the mobile app exists. My plan is to keep the codes out of URLs and logs, send everything over HTTPS, and store them in the phone's secure storage instead of plain preferences. The stronger version is to exchange a code for a short lived token when someone joins, so that the real code is only typed once and a stolen token expires.

The position problem is smaller, but I would fix it too. The window function from Part 3 can number every waiting ticket in one query, so the list endpoint could ask for all the positions it needs at once and then match them to the tickets in Python. That would turn one query per ticket into one query per page.

## 10. Declaration

During the development of this project, Claude was utilized to assist with planning, writing, and conducting initial tests on the database queries, API code, collection, and documentation drafts. I personally reviewed, validated, and executed all AI-generated outputs to ensure accuracy, functionality, and alignment with the project requirements.
