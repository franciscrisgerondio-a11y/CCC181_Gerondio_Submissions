# Week 6 plan: queries and API

PivotPB keeps many games in one database, and every court belongs to one game. So every query below filters by game, and every API path starts with `/api/v1/games/{code}`, where `{code}` is the 8 character player code.

## 1a. The questions my app asks

| Question | Who asks | Requirement | Kind of query |
| --- | --- | --- | --- |
| Which groups are waiting or called, with their court name and ticket code? | Organizer (Lara) | FR-04 | JOIN of three tables (tickets, courts, games) |
| What is my place, such as "number 2 of 3" on my court? | Player (Jerich) | FR-02 | Window function (ROW_NUMBER and COUNT OVER) |
| How many groups joined, were served, were no shows or left each day? | Organizer | FR-15 | Aggregate with FILTER, in a CTE |
| Which courts had tickets today, including courts with none, and what was the average wait? | Organizer | FR-15 | LEFT JOIN with GROUP BY |
| Which groups have waited longer than average? | Organizer | FR-04 | Scalar subquery |
| **Persona report:** how many groups left before being served, per court, per day? | Organizer (Lara) | FR-13 | GROUP BY with HAVING |
| Who is next on this court, even when two organizers press Call next together? | Organizer | FR-05, NFR-07 | Transaction with FOR UPDATE SKIP LOCKED |

## 1b. API endpoints

Rules shared by every endpoint: JSON in and out, one error shape `{"title", "status", "errors"}`, lists are limited and in a stable order.

Access: **Public** needs only the game code. **Staff** needs the header `X-Staff-Code` with the game's current staff code. **Owner of ticket** needs the header `X-Visitor-Token` of the visitor who made the ticket. Anything else gets 403.

| Method and path | Purpose | Access | Success | Errors | Requirement |
| --- | --- | --- | --- | --- | --- |
| `GET /api/v1/games/{code}/courts` | List active courts with how many groups wait on each | Public | 200 | 404 | FR-01, FR-06 |
| `POST /api/v1/games/{code}/courts` | Add a court | Staff | 201 | 403, 404, 422 | FR-11 |
| `PATCH /api/v1/games/{code}/courts/{id}` | Rename a court or switch it on or off | Staff | 200 | 403, 404, 409, 422 | FR-11 |
| `DELETE /api/v1/games/{code}/courts/{id}` | Delete a court (soft delete, tickets stay for reports) | Staff | 204 | 403, 404 | FR-11 |
| `GET /api/v1/games/{code}/tickets?status=waiting&court_id=1&limit=20&offset=0` | List tickets, filtered and paged | Staff | 200 | 400, 403, 404 | FR-04 |
| `POST /api/v1/games/{code}/tickets` | Join a court's line (name, court, 2 or 4 players) | Public | 201 | 400, 404, 409, 422 | FR-01, FR-07, FR-09 |
| `GET /api/v1/games/{code}/tickets/{id}` | One ticket with its position in line | Public | 200 | 404 | FR-02, FR-10 |
| `PATCH /api/v1/games/{code}/tickets/{id}` | Change status (call, serve, no show, leave) | Staff, or owner of ticket for leave | 200 | 403, 404, 409, 422 | FR-03, FR-05 |
| `DELETE /api/v1/games/{code}/tickets/{id}` | Remove a ticket made by mistake | Staff | 204 | 403, 404 | FR-12 |
| `POST /api/v1/games/{code}/courts/{id}/call-next` | Call the oldest waiting group on a court | Staff | 200 | 403, 404, 409 | FR-05, NFR-07 |
| `GET /api/v1/games/{code}/reports/daily` | Daily summary of the last 7 days | Staff | 200 | 403, 404 | FR-15 |

Notes on the design:

- My setting's own resource is the **court**, so it has list, create, rename or switch on and off, and delete endpoints.
- A new ticket needs a visitor. If the body has no `visitor_token`, the server makes a visitor and returns its token, and the app keeps it. A visitor can hold only one active ticket per court, so a second join returns 409.
- Allowed status changes follow the web app: waiting to called, called to served, waiting or called to no show, and waiting or called to left.
- Creating a game and joining as staff stay web only for now.
