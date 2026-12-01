"""The JSON API. Every path starts with /api/v1/games/<code>, so one game never sees another."""
import hmac
import uuid
from functools import wraps

from flask import Blueprint, current_app, g, request
from sqlalchemy import func
from sqlalchemy.orm import joinedload
from werkzeug.exceptions import HTTPException

from models import Court, Ticket, Visitor, db
from queries import queue_position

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
    return {"id": c.id, "number": c.number, "name": c.name, "waiting": waiting}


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
            .where(Court.game_id == g.game.id, Court.active, Court.deleted_at.is_(None))
            .order_by(Court.number))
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
