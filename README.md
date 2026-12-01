# PivotPB

PivotPB is a queue system for pickleball open play on campus courts. Players join the line for a court and see their ticket, status and place in the line on their phone, while game organizers call, serve or mark groups as no show from a dashboard. It replaces the paddle stack, where the player whose paddle sits deepest in the pile plays next and nobody can see the real order. Built for CCC181 with Flask, Jinja and Bootstrap 5. Since Week 4 the queue is saved in PostgreSQL, so it survives a restart.

## What it does

* **Create game / Join game** (`/`): the home page has two buttons. **Create game** makes a game with three courts and an 8 character game code (letters in upper and lower case plus numbers), and makes that browser the game's owner. **Join game** asks whether you are joining as a **Player** or as **Staff**, then asks for a code. Players use the game code. Staff use a staff code.
* **Staff access**: only the owner and browsers that joined with a staff code can open the staff pages. The owner presses **Invite staff** on the dashboard to make a staff code and can press **New staff code** to replace it. The old code stops working for new staff, and staff who already joined keep their access.
* **Join** (`/g/<code>/join`): a player enters a name, picks an active court that shows how many groups are waiting, and chooses a group of 2 or 4. The server checks every field and keeps what was typed when something is wrong.
* **My place** (`/g/<code>/queue/<id>`): shows the ticket code, court, status, the time joined and how many groups are ahead. It refreshes every 5 seconds and shows a message box when the ticket is called.
* **Your tickets**: every page lists all of a player's active tickets, and an alert appears on any page when one of them is called.
* **Staff dashboard** (`/g/<code>/staff`): shows the waiting count for each court, one queue per court in order, a Call next button for each court, and Call, Serve, No show and Delete buttons on each row. It refreshes every 5 seconds.
* **Manage courts** (`/g/<code>/staff/services`): staff can add, rename and switch off a court. A court that is off no longer appears on the join form. **Delete court** (on the dashboard and in Manage courts) removes a court from staff and player pages and closes out any groups still in line. The court row and all of its tickets stay in the database for reports, and its name can be used again. A confirm dialog first says how many groups will be removed, and its focus starts on Cancel so a stray key press cannot confirm it. Switching a court off is the lighter way to hide it, because that can be undone.

Every game has its own courts and queues, so one server can run many games at once. Tickets use the code `C<court>-<number>`, for example `C2-001`, where the court number counts inside its own game. Each court has its own numbering, and a number is never reused.

The requirements for this app are in [docs/requirements.md](docs/requirements.md).

The JSON API is documented in [docs/api.md](docs/api.md).

## Run it

You need Python 3.11 or newer and Docker.

```bash
cp .env.example .env            # Windows: copy .env.example .env
```

Open `.env` and set your own password in both `POSTGRES_PASSWORD` and `DATABASE_URL`. Generate a signing key and paste the output into `SECRET_KEY` in `.env`.

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Then:

```bash
docker compose up -d            # start PostgreSQL, wait until "healthy" in: docker compose ps
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS/Linux
pip install -r requirements.txt
flask --app app db upgrade      # create the tables from the migrations
flask --app app seed            # optional: make a demo game and print its codes
flask --app app run --debug
```

Open http://127.0.0.1:5000. To try it on a phone, run `flask --app app run --debug --host 0.0.0.0` and visit your laptop's IP address on the same Wi‑Fi.

Use `docker compose down` to stop the database and keep the data. `docker compose down -v` also deletes the data.

## Things to know

* **Staff access is by code, not by account.** The browser's cookie remembers who is the owner or staff, so clearing cookies or switching browsers loses that access (the owner can invite again with a new staff code). Real staff login comes in Week 11 (issue "Protect staff routes (Week 11)").
* **A game code is a shared secret.** Anyone with the game code can join as a player. There is no limit on wrong guesses yet. Codes are 8 characters from 62 letters and numbers, which is about 218 trillion combinations.
* **Existing data.** The migration moves courts and tickets from before games existed into one ownerless game with new codes. Run `flask --app app seed` or query the `games` table to see them.
* **Keep `SECRET_KEY` stable and private.** Flask uses it to sign browser cookies. Switching from the old development key or changing the key signs browsers out, so they lose their cookie-based game ownership and ticket access. API tokens and staff codes remain valid.
* **Ticket counters.** Run `flask --app app db upgrade` before starting this version. For existing courts, the migration starts the counter at the highest ticket number still in the database.
* **The database password is not in Git.** It lives in `.env`, which is ignored. `.env.example` shows the variables the app needs.
* **Each browser keeps its own tickets.** A browser gets a random token in its cookie, and a player can hold one active ticket per court. Only the browser that joined can leave that ticket.

## Project structure

```
app.py                  # routes, access rules, queue rules and validation
codes.py                # makes and checks the 8 character game and staff codes
models.py               # SQLAlchemy models: Game, GameStaff, Court, Visitor, Ticket
compose.yaml            # PostgreSQL 17 in Docker
.env.example            # variables the app needs (copy to .env)
requirements.txt        # packages to rebuild the environment
migrations/             # database migrations (committed)
templates/
    base.html           # shared layout, navigation and flash messages
    index.html          # home: Create game, Join game, Your games
    join_role.html      # Join game step 1: Player or Staff
    join_code.html      # Join game step 2: enter the code
    join.html           # player join form
    ticket.html         # My place
    staff.html          # staff dashboard page with the share codes
    services.html       # Manage courts
    _my_tickets.html    # Your tickets strip and called alert (refreshed live)
    _staff_live.html    # staff counts and queues (refreshed live)
static/
    css/style.css       # PivotPB design
    js/main.js          # court dropdown, double submit guard, live refresh, confirm dialog
docs/
    requirements.md     # living requirements list
    week3/              # personas, wireframes, self review, accessibility, usability test, report
    week4/              # schema, ERD, self review, validation, persistence, report
```

## Routes

| URL | Method | What it does |
| --- | --- | --- |
| `/` | GET | Home: Create game, Join game, Your games |
| `/games` | POST | Create a game and become its owner |
| `/join-game` | GET | Choose to join as Player or Staff |
| `/join-game/<role>` | GET, POST | Enter a game code (`player`) or staff code (`staff`) |
| `/g/<code>/join` | GET, POST | Show the join form, create a ticket |
| `/g/<code>/queue/<id>` | GET | My place for one ticket |
| `/g/<code>/queue/<id>/status.json` | GET | Status and position, polled by My place |
| `/g/<code>/queue/<id>/leave` | POST | Leave the queue (ticket owner only) |
| `/g/<code>/api/courts` | GET | Waiting count for each active court |
| `/g/<code>/partials/my-tickets` | GET | HTML for the Your tickets strip |
| `/g/<code>/staff` | GET | Staff dashboard (staff only) |
| `/g/<code>/staff/live` | GET | HTML for the dashboard, polled every 5 seconds |
| `/g/<code>/staff/invite` | POST | Make a new staff code (game owner only) |
| `/g/<code>/staff/tickets/<id>/<action>` | POST | Call, serve or no show for one ticket |
| `/g/<code>/staff/tickets/<id>/delete` | POST | Delete a mistaken ticket |
| `/g/<code>/staff/courts/<id>/call-next` | POST | Call the next waiting group on a court |
| `/g/<code>/staff/services` | GET, POST | List courts, add a court |
| `/g/<code>/staff/services/<id>` | POST | Rename a court or switch it on or off |
| `/g/<code>/staff/services/<id>/delete` | POST | Delete a court, keeping its ticket history (staff only, confirmed in the browser) |

In every `/g/<code>/...` URL, `<code>` is the game code. Routes marked staff only send other visitors to the staff code page. Routes marked owner only return 403 to everyone else.

## Documents

* Week 3: personas, wireframes, self review, accessibility results, the usability test and the report are in `docs/week3/`. The report is `docs/week3/report.md`.
* Week 4: the schema, ERD, self review, validation and persistence evidence are in `docs/week4/`. The report is `docs/week4/report.md`.
* Week 6: the plan, query checks, concurrency test, performance plans, Postman collection and report are in `docs/week6/`. The report is `docs/week6/report.md`.
