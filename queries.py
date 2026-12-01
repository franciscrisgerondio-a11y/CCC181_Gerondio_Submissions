"""Queries and shared transactions for the court queues."""
from sqlalchemy import func, text

from models import Court, Ticket, Visitor, db

ACTIVE = ("waiting", "called")
NEXT_STATUS = {
    "waiting": {"called", "no-show", "left"},
    "called": {"served", "no-show", "left"},
}

WAITING_LIST = text("""
    SELECT t.id,
           t.court_id,
           t.number,
           'C' || CAST(c.number AS text) || '-' ||
               lpad(CAST(t.number AS text), greatest(3, length(CAST(t.number AS text))), '0') AS code,
           c.name AS court,
           t.group_name,
           t.players,
           t.status,
           t.created_at,
           t.status = 'waiting'
             AND t.created_at < now() - (
                 SELECT AVG(t2.called_at - t2.created_at)
                 FROM tickets t2
                 JOIN courts c2 ON c2.id = t2.court_id
                 WHERE c2.game_id = :game_id AND t2.called_at IS NOT NULL
             ) AS waiting_long
    FROM tickets t
    JOIN courts c ON c.id = t.court_id
    JOIN games  g ON g.id = c.game_id
    WHERE g.id = :game_id
      AND c.deleted_at IS NULL
      AND t.status IN ('waiting', 'called')
      AND (CAST(:court_id AS integer) IS NULL OR t.court_id = :court_id)
    ORDER BY t.court_id, t.number
""")


def waiting_list(game_id, court_id=None):
    """Every waiting or called ticket of one game, with court name and ticket code, in one query."""
    return db.session.execute(
        WAITING_LIST, {"game_id": game_id, "court_id": court_id}).mappings().all()


def queue_positions(tickets):
    """Look up positions for the requested tickets within their full court queues."""
    waiting = [t for t in tickets if t.status == "waiting"]
    if not waiting:
        return {}
    line = (
        db.select(
            Ticket.id,
            func.row_number().over(partition_by=Ticket.court_id, order_by=Ticket.number).label("place"),
            func.count().over(partition_by=Ticket.court_id).label("in_line"),
        )
        .where(Ticket.status == "waiting", Ticket.court_id.in_({t.court_id for t in waiting}))
        .subquery()
    )
    rows = db.session.execute(db.select(line).where(line.c.id.in_([t.id for t in waiting])))
    return {row.id: (row.place, row.in_line) for row in rows}


def queue_position(ticket):
    return queue_positions([ticket]).get(ticket.id, (None, None))


DAILY_SUMMARY = text("""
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
""")


def daily_summary(game_id):
    return db.session.execute(DAILY_SUMMARY, {"game_id": game_id}).mappings().all()


COURTS_TODAY = text("""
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
""")


def courts_today(game_id):
    return db.session.execute(COURTS_TODAY, {"game_id": game_id}).mappings().all()


LEFT_REPORT = text("""
    SELECT (t.created_at AT TIME ZONE 'Asia/Manila')::date AS day,
           c.name                                          AS court,
           COUNT(*) FILTER (WHERE t.status = 'left')       AS left_queue,
           COUNT(*)                                        AS joined,
           ROUND(100.0 * COUNT(*) FILTER (WHERE t.status = 'left') / COUNT(*), 1) AS left_pct
    FROM tickets t
    JOIN courts c ON c.id = t.court_id
    WHERE c.game_id = :game_id
      AND t.created_at >= ((now() AT TIME ZONE 'Asia/Manila')::date - 13)::timestamp
                          AT TIME ZONE 'Asia/Manila'
      AND t.created_at < ((now() AT TIME ZONE 'Asia/Manila')::date + 1)::timestamp
                         AT TIME ZONE 'Asia/Manila'
    GROUP BY 1, c.id, c.number, c.name
    HAVING COUNT(*) FILTER (WHERE t.status = 'left') > 0
    ORDER BY day DESC, c.number
""")


def left_report(game_id):
    """FR-13: groups that left before being served, per court, per day."""
    return db.session.execute(LEFT_REPORT, {"game_id": game_id}).mappings().all()


def lock_court(game_id, court_id, *, shared=False):
    """Lock a live court before changing its availability or queue membership."""
    stmt = (db.select(Court)
            .where(Court.id == court_id, Court.game_id == game_id, Court.deleted_at.is_(None))
            .with_for_update(read=shared)
            .execution_options(populate_existing=True))
    return db.session.scalar(stmt)


def lock_ticket(game_id, ticket_id):
    stmt = (db.select(Ticket).join(Court)
            .where(Ticket.id == ticket_id, Court.game_id == game_id)
            .with_for_update(of=Ticket)
            .execution_options(populate_existing=True))
    return db.session.scalar(stmt)


def join_queue(court, visitor, group_name, players):
    """Issue a number while holding the court lock, or return the visitor's active ticket."""
    if visitor is not None:
        existing = db.session.scalar(db.select(Ticket).where(
            Ticket.visitor_id == visitor.id, Ticket.court_id == court.id,
            Ticket.status.in_(ACTIVE)))
        if existing is not None:
            return existing, False

    court.last_ticket_number += 1
    ticket = Ticket(court=court, visitor=visitor or Visitor(), number=court.last_ticket_number,
                    group_name=group_name, players=players)
    db.session.add(ticket)
    db.session.commit()
    return ticket, True


def change_ticket_status(ticket, status):
    """Apply the same transition rules to every action on a locked ticket."""
    if status not in NEXT_STATUS.get(ticket.status, ()):
        return False
    ticket.status = status
    if status == "called":
        ticket.called_at = func.now()
    else:
        ticket.closed_at = func.now()
    db.session.commit()
    return True


def close_court(court):
    """Close a locked court and its active tickets in one transaction."""
    closed = db.session.execute(db.update(Ticket)
                               .where(Ticket.court_id == court.id, Ticket.status.in_(ACTIVE))
                               .values(status="left", closed_at=func.now())).rowcount
    court.deleted_at = func.now()
    court.active = False
    db.session.commit()
    return closed


def call_next(court_id):
    """Call the oldest waiting ticket on a court. Two staff can never get the same one."""
    stmt = (db.select(Ticket)
            .filter_by(court_id=court_id, status="waiting")
            .order_by(Ticket.number)
            .limit(1)
            .with_for_update(skip_locked=True))
    t = db.session.scalars(stmt).first()
    if t is None:
        return None
    change_ticket_status(t, "called")
    return t
