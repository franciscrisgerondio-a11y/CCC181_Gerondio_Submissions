# Demo plan: initial presentation (7 minutes)

This is the plan for the web app and API. For the final demonstration on December 16 I add 2 to 3 minutes for the Flutter app and fix what the December 2 feedback asks for.

| Time | Part | What I will show |
| --- | --- | --- |
| 1 min | **Problem** | PivotPB is a queue for pickleball courts. Players waiting for a court have no fair order, and organizers lose track of who is next. Personas: Jerich (player) and Lara (organizer). MVP: join a court's line, see my place, call and serve groups |
| 2 min | **User flow** | On a phone width screen, join Court 1 and see "You are number 2 of 3 in line". As staff, press Call next and Serve, and watch the player's place update within 5 seconds |
| 1 min | **Data** | The ERD, one query in psql (`SELECT * FROM tickets ...`), and the Reports page with the daily summary, today by court and groups that left |
| 2 min | **API** | Run the Newman or Postman collection (45 requests, every test passing), then send one request that must fail, for example `POST /tickets` with `players: 3` returning 422 |
| 1 min | **Code** | `call_next` in `queries.py`, explained in my own words: it selects the oldest waiting ticket with `FOR UPDATE SKIP LOCKED` |

## Failure plan

- Start Docker and seed my data before my turn: `docker compose up -d`, `flask --app app db upgrade`, then create a game with 3 courts and two or three tickets.
- Have the player code and staff code written down, and the Postman variables already set.
- Keep screenshots ready of the dashboard, My place, the Reports page, the collection results and the `EXPLAIN ANALYZE` plans, in case the network or Docker fails.
- Keep `docs/week6/test-output.txt` open as a backup for the test run.

## Questions I expect and my answers

**Data: Why these tables and keys? What happens on delete?**
Games own courts, courts own tickets, and visitors (a browser or app identity) own tickets. Foreign keys use `ON DELETE RESTRICT`, so a court or visitor with tickets cannot disappear and leave orphan tickets. A court is deleted softly with `deleted_at`, so its tickets stay for reports. `UNIQUE (court_id, number)` makes ticket numbers unique inside a court, and a partial unique index allows only one waiting or called ticket per visitor per court.

**Queries: Walk me through this join. Where is your index used?**
The staff dashboard joins `tickets`, `courts` and `games`. It keeps only waiting and called tickets of one game and of courts that are not deleted, ordered by court and ticket number. `ix_tickets_visitor_id` is used when I load a visitor's own tickets on every page, and `ix_tickets_court_created` is used by the reports, because they ask for a court and a date range. `EXPLAIN ANALYZE` showed the change from a Seq Scan to an index scan.

**Concurrency: What if two users do this at the same moment?**
Two organizers pressing Call next at once get different groups, because `call_next` uses `FOR UPDATE SKIP LOCKED`. Two groups joining at once cannot get the same number, because `UNIQUE (court_id, number)` rejects the second insert and the route retries. A double tap on Join is stopped by the partial unique index.

**API design: Why this status code? Why PATCH and not PUT?**
`PATCH` changes one field of a ticket, its status, while `PUT` would replace the whole ticket. 201 with a `Location` header is for a created ticket, 204 for a delete with no body. 422 means the JSON is readable but a value is wrong. 409 means the request is valid but conflicts with the ticket's current state, such as serving a ticket that already left. 403 means a required staff code or visitor token is missing or wrong.

**Validation: What stops bad data if someone skips your form?**
The server validates every field again in `api.py` and returns field level 422 errors. The database is the last guard, with `CHECK`, `UNIQUE` and foreign key constraints, so bad data cannot be saved even if the app has a bug.

**Process: Show the issue, branch and pull request for this feature.**
Issue `Week 6: queries, reports and REST API`, branch `feature/week6-api`, regular commits for each part, and a pull request merged into `main` and tagged `week6`.
