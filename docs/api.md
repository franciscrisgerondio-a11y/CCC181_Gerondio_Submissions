# PivotPB API

The API lets other apps, such as the Flutter app, use a game's courts and tickets. It follows the same rules as the web pages.

## Basics

| Item | Value |
| --- | --- |
| Base URL | `http://127.0.0.1:5000/api/v1/games/<code>` |
| `<code>` | The 8 character **player code** of the game. An unknown code returns 404 |
| Format | JSON in and out. Keys are `snake_case`. Dates are ISO 8601 strings with a time zone |

**Access.** Anyone with the player code can use the public endpoints. Staff endpoints need the header `X-Staff-Code` with the game's current staff code. The owner makes a new staff code from the staff dashboard, and the old one stops working. A player who made a ticket receives a `visitor_token` and sends it back in the header `X-Visitor-Token`. That token lets a player see their own group name and leave their own ticket.

**Errors.** Every error, including a wrong URL, a wrong method and a server error, has the same shape:

```json
{ "title": "Short message", "status": 422, "errors": { "field": "What is wrong" } }
```

`errors` appears only when fields are wrong. A 500 never shows a stack trace or SQL.

| Code | Meaning in this API |
| --- | --- |
| 200 | OK |
| 201 | Created. A `Location` header points to a new ticket |
| 204 | OK with no body |
| 400 | The body is not a JSON object, or a query value is not allowed |
| 403 | A needed `X-Staff-Code` or `X-Visitor-Token` is missing or wrong |
| 404 | The game, court or ticket does not exist in this game, or the URL is wrong |
| 405 | Wrong method for this URL. An `Allow` header lists the right ones |
| 409 | The request is valid but conflicts with the current state |
| 422 | The body is valid JSON but the values are wrong. `errors` names each field |
| 500 | Something went wrong on the server |

## Endpoints

| Method and path | Purpose | Access | Success | Errors | Requirement |
| --- | --- | --- | --- | --- | --- |
| `GET /courts` | List courts with how many groups wait on each | Public | 200 | 404 | FR-01, FR-06 |
| `POST /courts` | Add a court | Staff | 201 | 400, 403, 404, 409, 422 | FR-11 |
| `PATCH /courts/{id}` | Rename a court or switch it on or off | Staff | 200 | 400, 403, 404, 409, 422 | FR-11 |
| `DELETE /courts/{id}` | Delete a court | Staff | 204 | 403, 404 | FR-11 |
| `GET /tickets` | List tickets, filtered and paged | Staff | 200 | 400, 403, 404 | FR-04 |
| `POST /tickets` | Join a court's line | Public | 201 | 400, 404, 409, 422 | FR-01, FR-07, FR-09 |
| `GET /tickets/{id}` | One ticket with its position | Public | 200 | 404 | FR-02, FR-10 |
| `PATCH /tickets/{id}` | Change status | Staff, or owner for `left` | 200 | 400, 403, 404, 409, 422 | FR-03, FR-05 |
| `DELETE /tickets/{id}` | Remove a ticket made by mistake | Staff | 204 | 403, 404 | FR-12 |
| `POST /courts/{id}/call-next` | Call the oldest waiting group on a court | Staff | 200 | 403, 404, 409 | FR-05, NFR-07 |
| `GET /reports/daily` | Daily summary of the last 7 days | Staff | 200 | 403 | FR-15 |

Every path above starts with `/api/v1/games/<code>`.

### GET /courts

List the courts of the game with how many groups are waiting on each. Players see only courts that are switched on. Staff also see courts that are off.

**Parameters:** none. Staff may send `X-Staff-Code`.

**200 OK**

```json
[
    {
        "active": true,
        "id": 232,
        "name": "Court 1",
        "number": 1,
        "waiting": 0
    },
    {
        "active": true,
        "id": 233,
        "name": "Court 2",
        "number": 2,
        "waiting": 0
    },
    {
        "active": true,
        "id": 234,
        "name": "Court 3",
        "number": 3,
        "waiting": 0
    }
]
```

**404 Not Found (unknown game code)**

```json
{
    "status": 404,
    "title": "Not Found"
}
```

### POST /courts

Add a court. Names are unique inside a game.

**Header:** `X-Staff-Code`.

**Body**

```json
{ "name": "Show Court" }
```

**201 Created**

```json
{
    "active": true,
    "id": 238,
    "name": "Show Court",
    "number": 7,
    "waiting": 0
}
```

A name that is already used returns 409.

**422 Unprocessable**

```json
{
    "errors": {
        "name": "Required, 1 to 40 characters."
    },
    "status": 422,
    "title": "Invalid court."
}
```

### PATCH /courts/{id}

Rename a court, switch it on or off, or both. Send at least one of `name` and `active`.

**Path:** `id` of the court. **Header:** `X-Staff-Code`.

**Body**

```json
{ "name": "Show Court B", "active": false }
```

**200 OK**

```json
{
    "active": false,
    "id": 238,
    "name": "Show Court B",
    "number": 7,
    "waiting": 0
}
```

**422 Unprocessable**

```json
{
    "errors": {
        "active": "Must be true or false."
    },
    "status": 422,
    "title": "Invalid change."
}
```

### DELETE /courts/{id}

Delete a court. Groups still in line are marked `left`, and every ticket row stays for reports.

**Path:** `id` of the court. **Header:** `X-Staff-Code`.

**204 No Content**

**404 Not Found (also when the court was already deleted)**

```json
{
    "status": 404,
    "title": "Not Found"
}
```

### GET /tickets

List tickets of the game, filtered and paged, in a stable order (court, then ticket number). The group name is included.

**Header:** `X-Staff-Code`. **Query:** `status` (`waiting`, `called`, `served`, `no-show` or `left`, default `waiting`), `court_id`, `limit` (1 to 100, default 20), `offset` (default 0).

**200 OK**

```json
{
    "items": [
        {
            "called_at": null,
            "closed_at": null,
            "code": "C7-001",
            "court": "Show Court",
            "court_id": 238,
            "created_at": "2026-12-01T20:24:32.122218+00:00",
            "group_name": "Ana",
            "id": 200218,
            "in_line": 1,
            "number": 1,
            "players": 2,
            "position": 1,
            "status": "waiting"
        }
    ],
    "limit": 10,
    "offset": 0,
    "total": 1
}
```

**403 Forbidden (no staff code)**

```json
{
    "status": 403,
    "title": "A valid X-Staff-Code header is required."
}
```

### POST /tickets

Join a court's line. Leave out `visitor_token` to get a new one in the response, and keep it. Send it again to join another court as the same visitor. A visitor can hold one active ticket per court, so a second join returns 409.

**Body fields:** `group_name` (1 to 50 characters), `court_id` (a court that is on), `players` (2 or 4), `visitor_token` (optional).

**Body**

```json
{ "group_name": "Ana", "court_id": 238, "players": 2 }
```

**201 Created · `Location: /api/v1/games/<code>/tickets/<id>`**

```json
{
    "called_at": null,
    "closed_at": null,
    "code": "C7-001",
    "court": "Show Court",
    "court_id": 238,
    "created_at": "2026-12-01T20:24:32.122218+00:00",
    "group_name": "Ana",
    "id": 200218,
    "in_line": 1,
    "number": 1,
    "players": 2,
    "position": 1,
    "status": "waiting",
    "visitor_token": "9bc3db37-119e-4db9-8f3e-0c19b1ee6509"
}
```

**422 Unprocessable**

```json
{
    "errors": {
        "court_id": "Required integer.",
        "group_name": "Required.",
        "players": "Must be 2 or 4."
    },
    "status": 422,
    "title": "Invalid ticket."
}
```

### GET /tickets/{id}

One ticket with its place in line. Anyone with the game code can read it, but the group name is left out unless the caller is staff or the ticket's owner.

**Path:** `id` of the ticket. **Optional header:** `X-Visitor-Token` or `X-Staff-Code`.

**200 OK (public)**

```json
{
    "called_at": null,
    "closed_at": null,
    "code": "C7-001",
    "court": "Show Court",
    "court_id": 238,
    "created_at": "2026-12-01T20:24:32.122218+00:00",
    "id": 200218,
    "in_line": 1,
    "number": 1,
    "players": 2,
    "position": 1,
    "status": "waiting"
}
```

With the owner's `X-Visitor-Token` the response also has `"group_name": "Ana"`.

**404 Not Found**

```json
{
    "status": 404,
    "title": "Not Found"
}
```

### PATCH /tickets/{id}

Change a ticket's status. Allowed changes: `waiting` to `called`, `called` to `served`, `waiting` or `called` to `no-show`, and `waiting` or `called` to `left`. Only the ticket's owner can set `left`. Staff set the others.

**Path:** `id` of the ticket. **Header:** `X-Staff-Code`, or `X-Visitor-Token` for `left`.

**Body**

```json
{ "status": "called" }
```

**200 OK**

```json
{
    "called_at": "2026-12-01T20:24:32.464551+00:00",
    "closed_at": null,
    "code": "C7-001",
    "court": "Show Court",
    "court_id": 238,
    "created_at": "2026-12-01T20:24:32.122218+00:00",
    "group_name": "Ana",
    "id": 200218,
    "in_line": null,
    "number": 1,
    "players": 2,
    "position": null,
    "status": "called"
}
```

A missing or unknown `status` returns 422.

**409 Conflict (the ticket is already called)**

```json
{
    "status": 409,
    "title": "Cannot go from called to called."
}
```

### DELETE /tickets/{id}

Delete a ticket for good. Use it for tickets made by mistake. Normal endings use `PATCH`.

**Path:** `id` of the ticket. **Header:** `X-Staff-Code`.

**204 No Content**

**404 Not Found (also when it was already deleted)**

```json
{
    "status": 404,
    "title": "Not Found"
}
```

### POST /courts/{id}/call-next

Call the oldest waiting group on a court. It uses a row lock, so two staff who press it at the same moment get two different groups.

**Path:** `id` of the court. **Header:** `X-Staff-Code`. No body.

**200 OK**

```json
{
    "called_at": "2026-12-01T20:24:32.811432+00:00",
    "closed_at": null,
    "code": "C7-002",
    "court": "Show Court",
    "court_id": 238,
    "created_at": "2026-12-01T20:24:32.589809+00:00",
    "group_name": "Ben",
    "id": 200219,
    "in_line": null,
    "number": 2,
    "players": 4,
    "position": null,
    "status": "called"
}
```

**409 Conflict (nobody is waiting)**

```json
{
    "status": 409,
    "title": "No one is waiting on Show Court."
}
```

### GET /reports/daily

The last 7 days: groups that joined, were served, did not show or left, and the served percentage. Days follow Philippine time.

**Header:** `X-Staff-Code`.

**200 OK**

```json
[
    {
        "day": "2026-12-02",
        "joined": 6,
        "left": 2,
        "no_show": 0,
        "served": 3,
        "served_pct": 50.0
    }
]
```

**403 Forbidden (no staff code)**

```json
{
    "status": 403,
    "title": "A valid X-Staff-Code header is required."
}
```
