import os
import uuid
from datetime import timedelta, timezone
from functools import wraps

from dotenv import load_dotenv
from flask import (Flask, abort, flash, g, has_request_context, redirect,
                   render_template, request, session, url_for)
from flask_migrate import Migrate
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from codes import looks_like_code, new_code
from models import Court, Game, GameStaff, Ticket, Visitor, db

load_dotenv()

app = Flask(__name__)
app.secret_key = "dev-only-change-me"  # Week 11 moves this into an environment variable
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
app.config["SQLALCHEMY_ECHO"] = os.environ.get("SQLALCHEMY_ECHO") == "1"

db.init_app(app)
migrate = Migrate(app, db)

STATUS_LABELS = {"waiting": "Waiting", "called": "Called", "served": "Served",
                 "no-show": "No show", "left": "Left"}
ACTIVE = ("waiting", "called")

# action -> (statuses it is allowed from, new status)
ACTIONS = {
    "call": ({"waiting"}, "called"),
    "serve": ({"called"}, "served"),
    "no-show": ({"waiting", "called"}, "no-show"),
}

PH_TIME = timezone(timedelta(hours=8))  # Philippine time has no daylight saving


# ---------- helpers ----------

def ticket_code(t):
    return f"C{t.court.number}-{t.number:03d}"


@app.template_filter("ticket_code")
def ticket_code_filter(t):
    return ticket_code(t)


@app.template_filter("status_label")
def status_label(status):
    return STATUS_LABELS.get(status, status)


@app.template_filter("local")
def local_time(value):
    """Show a database time in Philippine time, e.g. Oct 26, 08:01 AM."""
    return value.astimezone(PH_TIME).strftime("%b %d, %I:%M %p") if value else ""


def all_courts():
    """Every court of the current game."""
    stmt = (db.select(Court).filter_by(game_id=g.game.id, deleted_at=None)
            .order_by(Court.number))
    return db.session.scalars(stmt).all()


def active_courts():
    stmt = (db.select(Court).filter_by(game_id=g.game.id, active=True, deleted_at=None)
            .order_by(Court.number))
    return db.session.scalars(stmt).all()


def courts_with_counts():
    """Each active court with how many groups are waiting, counted by the database."""
    stmt = (db.select(Ticket.court_id, func.count())
            .join(Court, Court.id == Ticket.court_id)
            .where(Court.game_id == g.game.id, Ticket.status == "waiting")
            .group_by(Ticket.court_id))
    counts = dict(db.session.execute(stmt).all())
    return [{"id": c.id, "number": c.number, "name": c.name,
             "waiting": counts.get(c.id, 0)} for c in active_courts()]


def waiting_total():
    stmt = (db.select(func.count()).select_from(Ticket)
            .join(Court, Court.id == Ticket.court_id)
            .where(Court.game_id == g.game.id, Ticket.status == "waiting"))
    return db.session.scalar(stmt)


def game_court_or_404(court_id):
    court = db.session.get(Court, court_id) if court_id else None
    if court is None or court.game_id != g.game.id or court.deleted_at is not None:
        abort(404)
    return court


def game_ticket_or_404(ticket_id):
    t = db.session.get(Ticket, ticket_id)
    if t is None or t.court.game_id != g.game.id:
        abort(404)
    return t


def people_ahead(t):
    """Count groups still waiting on the same court that joined before t.
    The position is computed, never stored."""
    stmt = (db.select(func.count()).select_from(Ticket)
            .where(Ticket.court_id == t.court_id,
                   Ticket.status == "waiting",
                   Ticket.number < t.number))
    return db.session.scalar(stmt)


def current_visitor():
    """The visitor for this browser, found through the token in its cookie."""
    if "visitor" in g:
        return g.visitor
    visitor = None
    try:
        token = uuid.UUID(session.get("visitor_token", ""))
        visitor = db.session.scalar(db.select(Visitor).filter_by(token=token))
    except (ValueError, TypeError, AttributeError):
        pass
    g.visitor = visitor
    return visitor


def ensure_visitor():
    """Find this browser's visitor row, or create it and remember its token."""
    visitor = current_visitor()
    if visitor is None:
        visitor = Visitor()
        db.session.add(visitor)
        db.session.commit()
        session["visitor_token"] = str(visitor.token)
        g.visitor = visitor
    return visitor


def my_tickets():
    """Every ticket this browser has created in the current game, oldest first."""
    visitor = current_visitor()
    if visitor is None or g.get("game") is None:
        return []
    stmt = (db.select(Ticket).join(Court, Court.id == Ticket.court_id)
            .where(Ticket.visitor_id == visitor.id, Court.game_id == g.game.id)
            .options(joinedload(Ticket.court))
            .order_by(Ticket.created_at, Ticket.id))
    return db.session.scalars(stmt).all()


# ---------- games and access ----------

def is_owner(game, visitor):
    return visitor is not None and game.owner_id == visitor.id


def is_staff(game, visitor):
    """The owner and every browser that joined with the staff code."""
    if visitor is None:
        return False
    if is_owner(game, visitor):
        return True
    return db.session.get(GameStaff, (game.id, visitor.id)) is not None


def my_games(visitor):
    """Games this browser created, helps run or has a ticket in, newest first."""
    if visitor is None:
        return []
    staff_ids = db.select(GameStaff.game_id).where(GameStaff.visitor_id == visitor.id)
    ticket_game_ids = (db.select(Court.game_id)
                       .join(Ticket, Ticket.court_id == Court.id)
                       .where(Ticket.visitor_id == visitor.id))
    stmt = (db.select(Game)
            .where(or_(Game.owner_id == visitor.id, Game.id.in_(staff_ids),
                       Game.id.in_(ticket_game_ids)))
            .order_by(Game.created_at.desc(), Game.id.desc()))
    games = db.session.scalars(stmt).all()
    staff_set = set(db.session.scalars(staff_ids).all())
    return [{"game": gm,
             "owner": gm.owner_id == visitor.id,
             "staff": gm.owner_id == visitor.id or gm.id in staff_set}
            for gm in games]


@app.url_value_preprocessor
def load_game(endpoint, values):
    """Every /g/<code>/... page belongs to one game. An unknown code is a 404.
    The code is taken out of the arguments, so views read the game from g.game."""
    g.game = None
    code = values.pop("code", None) if values else None
    if code is not None:
        g.game = db.session.scalar(db.select(Game).filter_by(code=code))
        if g.game is None:
            abort(404)


@app.url_defaults
def keep_game_code(endpoint, values):
    """Inside a game, url_for fills in the game code so templates stay short."""
    if "code" in values or not has_request_context():
        return
    game = g.get("game")
    if game is not None and app.url_map.is_endpoint_expecting(endpoint, "code"):
        values["code"] = game.code


def staff_only(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_staff(g.game, current_visitor()):
            flash("That page is for staff. Join this game as staff with a staff code.", "warning")
            return redirect(url_for("join_game_code", role="staff"))
        return view(*args, **kwargs)
    return wrapped


def owner_only(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_owner(g.game, current_visitor()):
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def card(t):
    return {"id": t.id, "code": ticket_code(t), "court": t.court.name,
            "status": t.status, "label": STATUS_LABELS[t.status],
            "url": url_for("ticket", ticket_id=t.id)}


def describe(t):
    """The words My place shows for a ticket in each status."""
    court = t.court.name
    ahead = people_ahead(t) if t.status == "waiting" else 0
    status = t.status
    banner = ""

    if status == "waiting":
        headline = "You're in."
        subline = f"Stay nearby. We'll clearly let you know when {court} is ready."
        if ahead == 0:
            position = "You're next!"
        else:
            position = f"{ahead} {'group' if ahead == 1 else 'groups'} ahead of you"
    elif status == "called":
        headline = "You're up."
        subline = f"{court} is now available."
        position = "It's your turn"
        banner = f"Go to {court} now"
    elif status == "served":
        headline = "Game on."
        subline = "Your turn has started. Thanks for waiting."
        position = "Enjoy your game"
    elif status == "no-show":
        headline = "Missed your turn."
        subline = "You weren't at the court when called. Join again to get back in line."
        position = "Marked as no show"
    else:  # left
        headline = "See you next time."
        subline = "Join again whenever you're ready."
        position = "You left the queue"

    return {"status": status, "status_label": STATUS_LABELS[status],
            "ahead": ahead, "position": position, "headline": headline,
            "subline": subline, "banner": banner,
            "can_leave": status in ACTIVE}


def staff_data():
    courts = all_courts()
    selected = request.args.get("service_id", type=int)
    if selected not in [c.id for c in courts]:
        selected = None

    # One query for every active ticket of this game, in the order groups joined.
    stmt = (db.select(Ticket)
            .where(Ticket.court_id.in_([c.id for c in courts]),
                   Ticket.status.in_(ACTIVE))
            .options(selectinload(Ticket.court))
            .order_by(Ticket.court_id, Ticket.number))
    active = db.session.scalars(stmt).all()

    # How many tickets each court has ever had, so the delete warning can be exact.
    stmt = (db.select(Ticket.court_id, func.count())
            .where(Ticket.court_id.in_([c.id for c in courts]))
            .group_by(Ticket.court_id))
    history = dict(db.session.execute(stmt).all())

    all_data = []
    for c in courts:
        queue = [t for t in active if t.court_id == c.id]
        all_data.append({"service": c, "tickets": queue,
                         "waiting": sum(1 for t in queue if t.status == "waiting"),
                         "total": history.get(c.id, 0)})
    shown = [c for c in all_data if selected in (None, c["service"].id)]
    return {"all_courts": all_data, "shown": shown, "selected": selected}


def back_to_dashboard():
    return redirect(url_for("staff_dashboard",
                            service_id=request.form.get("filter", type=int)))


@app.context_processor
def inject_nav():
    mine = my_tickets()
    active = [t for t in mine if t.status in ACTIVE]

    current = None
    if request.endpoint == "ticket":
        current = (request.view_args or {}).get("ticket_id")
    elif request.endpoint == "my_tickets_partial":
        current = request.args.get("current", type=int)

    # My place opens the ticket that needs attention most: called, else newest active.
    target = (next((t for t in active if t.status == "called"), None)
              or (active[-1] if active else None)
              or (mine[-1] if mine else None))

    visitor = current_visitor()
    game = g.get("game")
    return {"game": game,
            "is_staff": game is not None and is_staff(game, visitor),
            "is_owner": game is not None and is_owner(game, visitor),
            "my_active": [card(t) for t in active],
            "current_ticket_id": current,
            "my_place_id": target.id if target else None,
            "has_tickets": bool(mine)}


# ---------- start: create a game or join one ----------

ROLES = ("player", "staff")


@app.route("/")
def index():
    return render_template("index.html", games=my_games(current_visitor()))


@app.post("/games")
def create_game():
    """Create a game. The browser that presses Create game becomes its owner."""
    visitor = ensure_visitor()
    for _ in range(5):
        game = Game(code=new_code(), owner=visitor)
        game.courts = [Court(number=n, name=f"Court {n}") for n in (1, 2, 3)]
        db.session.add(game)
        try:
            db.session.commit()
        except IntegrityError:  # the random code was already taken, try another
            db.session.rollback()
            continue
        flash(f"Game created. Players join with the code {game.code}.", "success")
        return redirect(url_for("staff_dashboard", code=game.code))
    flash("Could not create a game. Please try again.", "danger")
    return redirect(url_for("index"))


@app.get("/join-game")
def join_game_role():
    return render_template("join_role.html")


@app.route("/join-game/<role>", methods=["GET", "POST"])
def join_game_code(role):
    if role not in ROLES:
        abort(404)
    error, value = None, ""
    if request.method == "POST":
        value = request.form.get("code", "").strip()
        if not looks_like_code(value):
            error = "A code has 8 letters and numbers."
        else:
            column = Game.code if role == "player" else Game.staff_code
            game = db.session.scalar(db.select(Game).where(column == value))
            if game is None:
                error = "No game matches that code. Check it and try again."
            elif role == "player":
                return redirect(url_for("join_form", code=game.code))
            else:
                visitor = ensure_visitor()
                if not is_staff(game, visitor):
                    db.session.add(GameStaff(game_id=game.id, visitor_id=visitor.id))
                    db.session.commit()
                flash("You can now help run this game.", "success")
                return redirect(url_for("staff_dashboard", code=game.code))
    return render_template("join_code.html", role=role, error=error,
                           value=value), (400 if error else 200)


# ---------- player routes ----------

@app.get("/g/<code>/join")
def join_form():
    return render_template("join.html", services=courts_with_counts(),
                           waiting_total=waiting_total(), form={}, errors={})


@app.post("/g/<code>/join")
def join():
    form = request.form
    name = form.get("name", "").strip()
    service_id = form.get("service_id", type=int)
    players = form.get("players", type=int)
    court = db.session.get(Court, service_id) if service_id else None
    if court is not None and (court.game_id != g.game.id or court.deleted_at is not None):
        court = None  # a court from another game, or a deleted one, is the same as no court

    errors = {}
    if not name:
        errors["name"] = "Enter your name."
    elif len(name) > 50:
        errors["name"] = "Use 50 characters or fewer."
    if court is None or not court.active:
        errors["service_id"] = "Choose a court."
    if players not in (2, 4):
        errors["players"] = "Choose 2 or 4 players."

    if errors:
        flash("Please fix the highlighted fields.", "danger")
        return render_template("join.html", services=courts_with_counts(),
                               waiting_total=waiting_total(),
                               form=form, errors=errors), 400

    visitor = ensure_visitor()

    for _ in range(3):
        # One active ticket per court for each browser. This also stops double taps.
        existing = db.session.scalar(
            db.select(Ticket).where(Ticket.visitor_id == visitor.id,
                                    Ticket.court_id == court.id,
                                    Ticket.status.in_(ACTIVE)))
        if existing:
            flash(f"You already have {ticket_code(existing)} on {court.name}. "
                  f"Here is your place.", "warning")
            return redirect(url_for("ticket", ticket_id=existing.id))

        # Numbers count up inside one court and are never reused.
        last = db.session.scalar(
            db.select(func.max(Ticket.number)).where(Ticket.court_id == court.id))
        ticket = Ticket(court=court, visitor=visitor, number=(last or 0) + 1,
                        group_name=name, players=players)
        db.session.add(ticket)
        try:
            db.session.commit()
        except IntegrityError:
            # Another request took this number, or a double tap made a second ticket.
            # The session must be rolled back before it can be used again.
            db.session.rollback()
            continue

        flash(f"You joined the queue. Your ticket is {ticket_code(ticket)}.", "success")
        return redirect(url_for("ticket", ticket_id=ticket.id))

    flash("Something went wrong saving your ticket. Please try again.", "danger")
    return render_template("join.html", services=courts_with_counts(),
                           waiting_total=waiting_total(), form=form, errors={}), 409


@app.get("/g/<code>/queue/<int:ticket_id>")
def ticket(ticket_id):
    t = game_ticket_or_404(ticket_id)
    visitor = current_visitor()
    return render_template("ticket.html", ticket=t, service=t.court,
                           view=describe(t),
                           is_owner=visitor is not None and t.visitor_id == visitor.id)


@app.get("/g/<code>/queue/<int:ticket_id>/status.json")
def ticket_status(ticket_id):
    """Small JSON route that My place polls. Week 6 turns this into a REST API."""
    return describe(game_ticket_or_404(ticket_id))


@app.get("/g/<code>/api/courts")
def courts_json():
    return {"courts": courts_with_counts(), "waiting_total": waiting_total()}


@app.get("/g/<code>/partials/my-tickets")
def my_tickets_partial():
    return render_template("_my_tickets.html")


@app.post("/g/<code>/queue/<int:ticket_id>/leave")
def leave(ticket_id):
    t = game_ticket_or_404(ticket_id)
    visitor = current_visitor()
    if visitor is None or t.visitor_id != visitor.id:
        abort(403)
    if t.status not in ACTIVE:
        return redirect(url_for("ticket", ticket_id=ticket_id))
    t.status = "left"  # soft delete: the row stays for reports (FR-13)
    t.closed_at = func.now()
    db.session.commit()
    flash(f"You left the queue. {ticket_code(t)} is released.", "info")

    others = [x for x in my_tickets() if x.status in ACTIVE]
    if others:
        return redirect(url_for("ticket", ticket_id=others[-1].id))
    return redirect(url_for("join_form"))


# ---------- staff routes (only the owner and invited staff) ----------

@app.get("/g/<code>/staff")
@staff_only
def staff_dashboard():
    return render_template("staff.html", services=all_courts(), **staff_data())


@app.get("/g/<code>/staff/live")
@staff_only
def staff_live():
    return render_template("_staff_live.html", **staff_data())


@app.post("/g/<code>/staff/invite")
@owner_only
def staff_invite():
    """Make a new staff code. Only the owner can, and the old code stops working."""
    for _ in range(5):
        g.game.staff_code = new_code()
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            continue
        flash("New staff code ready. Share it only with people who should run this game.",
              "success")
        return redirect(url_for("staff_dashboard"))
    flash("Could not make a staff code. Please try again.", "danger")
    return redirect(url_for("staff_dashboard"))


@app.post("/g/<code>/staff/tickets/<int:ticket_id>/delete")
@staff_only
def delete_ticket(ticket_id):
    t = game_ticket_or_404(ticket_id)
    code = ticket_code(t)
    db.session.delete(t)  # hard delete: the row is gone for good
    db.session.commit()
    flash(f"Ticket {code} was deleted.", "warning")
    return back_to_dashboard()


@app.post("/g/<code>/staff/tickets/<int:ticket_id>/<action>")
@staff_only
def staff_action(ticket_id, action):
    if action not in ACTIONS:
        abort(404)
    t = game_ticket_or_404(ticket_id)
    allowed_from, new_status = ACTIONS[action]
    if t.status not in allowed_from:
        flash(f"{ticket_code(t)} is {STATUS_LABELS[t.status].lower()}, "
              f"so that action is not available.", "warning")
        return back_to_dashboard()
    t.status = new_status
    if new_status == "called":
        t.called_at = func.now()  # the database fills in the time
    else:
        t.closed_at = func.now()
    db.session.commit()
    flash(f"{ticket_code(t)} ({t.group_name}) marked {STATUS_LABELS[new_status].lower()}.", "info")
    return back_to_dashboard()


@app.post("/g/<code>/staff/courts/<int:service_id>/call-next")
@staff_only
def staff_call_next(service_id):
    court = game_court_or_404(service_id)
    stmt = (db.select(Ticket)
            .where(Ticket.court_id == court.id, Ticket.status == "waiting")
            .order_by(Ticket.number).limit(1))
    t = db.session.scalar(stmt)
    if t is None:
        flash(f"No one is waiting on {court.name}.", "warning")
    else:
        t.status = "called"
        t.called_at = func.now()
        db.session.commit()
        flash(f"Called {ticket_code(t)} ({t.group_name}) on {court.name}.", "success")
    return back_to_dashboard()


# ---------- manage courts (staff) ----------

def clean_court_name(raw):
    """Return (name, error). The limit matches the varchar(40) column."""
    name = (raw or "").strip()
    if not name or len(name) > 40:
        return None, "Enter a court name of 1 to 40 characters."
    return name, None


def court_name_taken(name, except_id=None):
    stmt = db.select(Court.id).filter_by(game_id=g.game.id, name=name, deleted_at=None)
    found = db.session.scalar(stmt)
    return found is not None and found != except_id


@app.get("/g/<code>/staff/services")
@staff_only
def services_list():
    courts = all_courts()
    stmt = (db.select(Ticket.court_id, func.count())
            .where(Ticket.court_id.in_([c.id for c in courts]), Ticket.status.in_(ACTIVE))
            .group_by(Ticket.court_id))
    return render_template("services.html", courts=courts,
                           queued=dict(db.session.execute(stmt).all()))


@app.post("/g/<code>/staff/services")
@staff_only
def service_create():
    name, error = clean_court_name(request.form.get("name"))
    if error:
        flash(error, "danger")
        return redirect(url_for("services_list"))
    for _ in range(3):
        last = db.session.scalar(
            db.select(func.max(Court.number)).where(Court.game_id == g.game.id))
        db.session.add(Court(game_id=g.game.id, number=(last or 0) + 1, name=name))
        try:
            db.session.commit()
            flash(f"Court \u201c{name}\u201d added.", "success")
            break
        except IntegrityError:
            db.session.rollback()
            if court_name_taken(name):
                flash(f"A court named \u201c{name}\u201d already exists.", "danger")
                break
    else:
        flash("Could not add the court. Please try again.", "danger")
    return redirect(url_for("services_list"))


@app.post("/g/<code>/staff/services/<int:service_id>")
@staff_only
def service_edit(service_id):
    court = game_court_or_404(service_id)
    name, error = clean_court_name(request.form.get("name"))
    if error:
        flash(error, "danger")
        return redirect(url_for("services_list"))
    court.name = name
    # A checkbox that is not ticked is not sent at all.
    court.active = request.form.get("active") == "on"
    try:
        db.session.commit()
        flash(f"Court \u201c{name}\u201d updated.", "success")
    except IntegrityError:
        db.session.rollback()
        flash(f"A court named \u201c{name}\u201d already exists.", "danger")
    return redirect(url_for("services_list"))


@app.post("/g/<code>/staff/services/<int:service_id>/delete")
@staff_only
def service_delete(service_id):
    """Delete a court. It disappears for staff and players, groups still in line are
    closed out, and every ticket row stays in the database for reports."""
    court = game_court_or_404(service_id)
    name = court.name
    closed = db.session.execute(
        db.update(Ticket)
        .where(Ticket.court_id == court.id, Ticket.status.in_(ACTIVE))
        .values(status="left", closed_at=func.now())).rowcount
    court.deleted_at = func.now()
    court.active = False
    db.session.commit()
    extra = (f" {closed} {'group' if closed == 1 else 'groups'} still in line "
             f"{'was' if closed == 1 else 'were'} removed.") if closed else ""
    flash(f"Court \u201c{name}\u201d deleted.{extra}", "warning")

    if request.form.get("from") == "dashboard":
        shown = request.form.get("filter", type=int)
        return redirect(url_for("staff_dashboard",
                                service_id=None if shown == service_id else shown))
    return redirect(url_for("services_list"))


@app.cli.command("seed")
def seed():
    """Create a demo game with three courts and print its codes."""
    game = Game(code=new_code(), staff_code=new_code())
    game.courts = [Court(number=n, name=f"Court {n}") for n in (1, 2, 3)]
    db.session.add(game)
    db.session.commit()
    print(f"Demo game ready. Player code: {game.code}  Staff code: {game.staff_code}")


if __name__ == "__main__":
    app.run(debug=True)
