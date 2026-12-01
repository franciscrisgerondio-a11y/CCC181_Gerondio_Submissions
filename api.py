"""The JSON API. Every path starts with /api/v1/games/<code>, so one game never sees another."""
import hmac
import uuid
from functools import wraps

from flask import Blueprint, current_app, g, request, url_for
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.exceptions import HTTPException

from models import Court, Ticket, Visitor, db
from queries import call_next, daily_summary, queue_position

api = Blueprint("api", __name__, url_prefix="/api/v1")

STATUSES = {"waiting", "called", "served", "no-show", "left"}


def problem(status, title, errors=None, headers=None):
    """Every API error has the same shape: {"title": ..., "status": ..., "errors": {...}}."""
    body = {"title": title, "status": status}
    if errors:
        body["errors"] = errors
    return body, status, headers or {}


@api.errorhandler(HTTPException)
def http_error(e):
    return problem(e.code, e.name)


@api.app_errorhandler(404)
@api.app_errorhandler(405)
def routing_error(e):
    # A wrong URL or method never reaches the blueprint, so catch it app wide
    # and answer in JSON only for API paths. Other pages keep Flask's HTML page.
    if request.path.startswith(api.url_prefix):
        headers = {}
        if e.code == 405 and e.valid_methods:
            headers["Allow"] = ", ".join(sorted(e.valid_methods))
        return problem(e.code, e.name, headers=headers)
    return e


@api.errorhandler(Exception)
def server_error(e):
    db.session.rollback()
    current_app.logger.exception(e)
    return problem(500, "Something went wrong.")


# ---------- who is calling ----------

def is_api_staff():
    """Staff send the game's current staff code in the X-Staff-Code header."""
    sent = request.headers.get("X-Staff-Code", "")
    code = g.game.staff_code
    return bool(code) and hmac.compare_digest(sent.encode(), code.encode())


def api_visitor():
    """Players send the token they were given in the X-Visitor-Token header."""
    try:
        token = uuid.UUID(request.headers.get("X-Visitor-Token", ""))
    except ValueError:
        return None
    return db.session.scalar(db.select(Visitor).filter_by(token=token))


def staff_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_api_staff():
            return problem(403, "A valid X-Staff-Code header is required.")
        return view(*args, **kwargs)
    return wrapped


# ---------- serializers ----------

def court_json(c, waiting):
    return {"id": c.id, "number": c.number, "name": c.name, "active": c.active,
            "waiting": waiting}


def ticket_json(t, full=False):
    """Decide exactly which fields leave the server. The group name is for staff and the owner."""
    position, in_line = queue_position(t.id)
    body = {
        "id": t.id,
        "code": f"C{t.court.number}-{t.number:03d}",
        "status": t.status,
        "court_id": t.court_id,
        "court": t.court.name,
        "number": t.number,
        "players": t.players,
        "position": position,
        "in_line": in_line,
        "created_at": t.created_at.isoformat(),
        "called_at": t.called_at.isoformat() if t.called_at else None,
        "closed_at": t.closed_at.isoformat() if t.closed_at else None,
    }
    if full:
        body["group_name"] = t.group_name
    return body


def can_see_full(t):
    if is_api_staff():
        return True
    visitor = api_visitor()
    return visitor is not None and visitor.id == t.visitor_id


def game_ticket_or_404(ticket_id):
    t = db.session.get(Ticket, ticket_id)
    if t is None or t.court.game_id != g.game.id:
        return None
    return t


# ---------- read endpoints ----------

@api.get("/games/<code>/courts")
def list_courts():
    counts = dict(db.session.execute(
        db.select(Ticket.court_id, func.count())
        .join(Court, Court.id == Ticket.court_id)
        .where(Court.game_id == g.game.id, Ticket.status == "waiting")
        .group_by(Ticket.court_id)).all())
    stmt = (db.select(Court)
            .where(Court.game_id == g.game.id, Court.deleted_at.is_(None))
            .order_by(Court.number))
    if not is_api_staff():  # players only see courts they can join
        stmt = stmt.where(Court.active)
    return [court_json(c, counts.get(c.id, 0)) for c in db.session.scalars(stmt)]


@api.get("/games/<code>/tickets")
@staff_required
def list_tickets():
    status = request.args.get("status", "waiting")
    if status not in STATUSES:
        return problem(400, f"Unknown status '{status}'.")
    limit = min(max(request.args.get("limit", 20, type=int), 1), 100)
    offset = max(request.args.get("offset", 0, type=int), 0)
    base = (db.select(Ticket).join(Court, Court.id == Ticket.court_id)
            .where(Court.game_id == g.game.id, Ticket.status == status))
    court_id = request.args.get("court_id", type=int)
    if court_id:
        base = base.where(Ticket.court_id == court_id)
    total = db.session.scalar(db.select(func.count()).select_from(base.subquery()))
    items = db.session.scalars(
        base.options(joinedload(Ticket.court))
        .order_by(Ticket.court_id, Ticket.number).limit(limit).offset(offset)).all()
    return {"items": [ticket_json(t, full=True) for t in items],
            "total": total, "limit": limit, "offset": offset}


@api.get("/games/<code>/tickets/<int:ticket_id>")
def get_ticket(ticket_id):
    t = game_ticket_or_404(ticket_id)
    if t is None:
        return problem(404, "Not Found")
    return ticket_json(t, full=can_see_full(t))


# ---------- create, change, delete tickets ----------

# status -> statuses it can move to. The same rules as the web pages.
NEXT = {"waiting": {"called", "no-show", "left"},
        "called": {"served", "no-show", "left"}}
ACTIVE = ("waiting", "called")


def json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)  # True is an int in Python


def get_court(court_id):
    """A court of this game that has not been deleted, or None."""
    c = db.session.get(Court, court_id)
    if c is None or c.game_id != g.game.id or c.deleted_at is not None:
        return None
    return c


def validate_ticket(data):
    """Return (errors, court, visitor). Every problem is collected, keyed by field name."""
    errors, court, visitor = {}, None, None
    name = data.get("group_name")
    if not isinstance(name, str) or not name.strip():
        errors["group_name"] = "Required."
    elif len(name.strip()) > 50:
        errors["group_name"] = "Use 50 characters or fewer."
    court_id = data.get("court_id")
    if not is_int(court_id):
        errors["court_id"] = "Required integer."
    else:
        court = get_court(court_id)
        if court is None or not court.active:
            errors["court_id"] = "No such court."
            court = None
    if not is_int(data.get("players")) or data["players"] not in (2, 4):
        errors["players"] = "Must be 2 or 4."
    token = data.get("visitor_token")
    if token is not None:
        try:
            visitor = db.session.scalar(db.select(Visitor).filter_by(token=uuid.UUID(str(token))))
        except ValueError:
            visitor = None
        if visitor is None:
            errors["visitor_token"] = "Unknown token. Leave it out to get a new one."
    return errors, court, visitor


@api.post("/games/<code>/tickets")
def create_ticket():
    data = json_body()
    if data is None:
        return problem(400, "Body must be a JSON object.")
    errors, court, visitor = validate_ticket(data)
    if errors:
        return problem(422, "Invalid ticket.", errors)
    for _ in range(3):
        v = visitor or Visitor()  # a new browser or app gets a new token
        if visitor is not None:
            existing = db.session.scalar(db.select(Ticket).where(
                Ticket.visitor_id == visitor.id, Ticket.court_id == court.id,
                Ticket.status.in_(ACTIVE)))
            if existing:
                return problem(409, f"This visitor already has ticket {existing.id} on {court.name}.")
        last = db.session.scalar(db.select(func.max(Ticket.number)).where(Ticket.court_id == court.id))
        t = Ticket(court=court, visitor=v, number=(last or 0) + 1,
                   group_name=data["group_name"].strip(), players=data["players"])
        db.session.add(t)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()  # another request took this number, so try again
            if visitor is not None:
                court = db.session.get(Court, court.id)
                visitor = db.session.get(Visitor, visitor.id)
            continue
        body = ticket_json(t, full=True)
        body["visitor_token"] = str(t.visitor.token)
        return body, 201, {"Location": url_for("api.get_ticket", ticket_id=t.id)}
    return problem(409, "Could not save the ticket. Please try again.")


@api.patch("/games/<code>/tickets/<int:ticket_id>")
def update_ticket(ticket_id):
    t = db.session.get(Ticket, ticket_id, with_for_update=True)  # two changes can not collide
    if t is None or t.court.game_id != g.game.id:
        db.session.rollback()
        return problem(404, "Not Found")
    data = json_body()
    if data is None:
        db.session.rollback()
        return problem(400, "Body must be a JSON object.")
    new = data.get("status")
    if new is None:
        db.session.rollback()
        return problem(422, "Invalid change.", {"status": "Required."})
    if new not in STATUSES:
        db.session.rollback()
        return problem(422, "Invalid change.", {"status": f"Must be one of {sorted(STATUSES)}."})
    # Leaving is for the group that owns the ticket. Everything else is for staff.
    visitor = api_visitor()
    owner = visitor is not None and visitor.id == t.visitor_id
    if not (owner if new == "left" else is_api_staff()):
        db.session.rollback()
        who = "the ticket owner (X-Visitor-Token)" if new == "left" else "staff (X-Staff-Code)"
        return problem(403, f"Only {who} can do this.")
    if new not in NEXT.get(t.status, set()):
        db.session.rollback()
        return problem(409, f"Cannot go from {t.status} to {new}.")
    t.status = new
    if new == "called":
        t.called_at = func.now()
    else:
        t.closed_at = func.now()
    db.session.commit()
    return ticket_json(t, full=True)


@api.delete("/games/<code>/tickets/<int:ticket_id>")
@staff_required
def delete_ticket(ticket_id):
    t = game_ticket_or_404(ticket_id)
    if t is None:
        return problem(404, "Not Found")
    db.session.delete(t)  # a hard delete, for tickets made by mistake
    db.session.commit()
    return "", 204


@api.post("/games/<code>/courts/<int:court_id>/call-next")
@staff_required
def api_call_next(court_id):
    court = get_court(court_id)
    if court is None:
        return problem(404, "Not Found")
    t = call_next(court.id)  # the same locking query as the web page
    if t is None:
        return problem(409, f"No one is waiting on {court.name}.")
    return ticket_json(t, full=True)


# ---------- courts ----------

def clean_name(raw):
    name = raw.strip() if isinstance(raw, str) else ""
    return name if 1 <= len(name) <= 40 else None


def name_taken(name, except_id=None):
    found = db.session.scalar(db.select(Court.id).filter_by(
        game_id=g.game.id, name=name, deleted_at=None))
    return found is not None and found != except_id


def waiting_on(court_id):
    return db.session.scalar(db.select(func.count()).where(
        Ticket.court_id == court_id, Ticket.status == "waiting"))


@api.post("/games/<code>/courts")
@staff_required
def create_court():
    data = json_body()
    if data is None:
        return problem(400, "Body must be a JSON object.")
    name = clean_name(data.get("name"))
    if name is None:
        return problem(422, "Invalid court.", {"name": "Required, 1 to 40 characters."})
    for _ in range(3):
        if name_taken(name):
            return problem(409, f"A court named '{name}' already exists.")
        last = db.session.scalar(db.select(func.max(Court.number)).where(Court.game_id == g.game.id))
        c = Court(game_id=g.game.id, number=(last or 0) + 1, name=name)
        db.session.add(c)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            continue
        return court_json(c, 0), 201
    return problem(409, "Could not add the court. Please try again.")


@api.patch("/games/<code>/courts/<int:court_id>")
@staff_required
def update_court(court_id):
    c = get_court(court_id)
    if c is None:
        return problem(404, "Not Found")
    data = json_body()
    if data is None:
        return problem(400, "Body must be a JSON object.")
    errors = {}
    if "name" in data:
        name = clean_name(data["name"])
        if name is None:
            errors["name"] = "1 to 40 characters."
    if "active" in data and not isinstance(data["active"], bool):
        errors["active"] = "Must be true or false."
    if not ({"name", "active"} & data.keys()):
        errors["body"] = "Send name, active or both."
    if errors:
        return problem(422, "Invalid change.", errors)
    if "name" in data:
        if name_taken(name, except_id=c.id):
            return problem(409, f"A court named '{name}' already exists.")
        c.name = name
    if "active" in data:
        c.active = data["active"]
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return problem(409, "That name is already used.")
    return court_json(c, waiting_on(c.id))


@api.delete("/games/<code>/courts/<int:court_id>")
@staff_required
def delete_court(court_id):
    c = get_court(court_id)
    if c is None:
        return problem(404, "Not Found")
    # Same as the web page: groups still in line are closed out, every row stays for reports.
    db.session.execute(db.update(Ticket)
                       .where(Ticket.court_id == c.id, Ticket.status.in_(ACTIVE))
                       .values(status="left", closed_at=func.now()))
    c.deleted_at = func.now()
    c.active = False
    db.session.commit()
    return "", 204


# ---------- reports ----------

@api.get("/games/<code>/reports/daily")
@staff_required
def daily_report():
    return [{"day": r["day"].isoformat(), "joined": r["joined"], "served": r["served"],
             "no_show": r["no_show"], "left": r["left_queue"],
             "served_pct": float(r["served_pct"])} for r in daily_summary(g.game.id)]