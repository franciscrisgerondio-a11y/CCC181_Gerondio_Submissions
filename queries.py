"""SQL queries for the queue, written with text() and named parameters."""
from sqlalchemy import text

from models import Ticket, db

WAITING_LIST = text("""
    SELECT t.id,
           t.court_id,
           t.number,
           'C' || CAST(c.number AS text) || '-' || lpad(CAST(t.number AS text), 3, '0') AS code,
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


POSITION = text("""
    WITH line AS (
        SELECT id,
               ROW_NUMBER() OVER (PARTITION BY court_id ORDER BY number) AS place,
               COUNT(*)     OVER (PARTITION BY court_id)                 AS in_line
        FROM tickets
        WHERE status = 'waiting'
    )
    SELECT place, in_line FROM line WHERE id = :ticket_id
""")


def queue_position(ticket_id):
    """Return (place, in_line) for a waiting ticket, or (None, None) if it is not waiting."""
    row = db.session.execute(POSITION, {"ticket_id": ticket_id}).first()
    return (row.place, row.in_line) if row else (None, None)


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
    GROUP BY 1, c.id, c.number, c.name
    HAVING COUNT(*) FILTER (WHERE t.status = 'left') > 0
    ORDER BY day DESC, c.number
    LIMIT 14
""")


def left_report(game_id):
    """FR-13: groups that left before being served, per court, per day."""
    return db.session.execute(LEFT_REPORT, {"game_id": game_id}).mappings().all()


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
    t.status = "called"
    t.called_at = db.func.now()
    db.session.commit()
    return t