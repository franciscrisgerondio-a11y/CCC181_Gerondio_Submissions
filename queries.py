"""SQL queries for the queue, written with text() and named parameters."""
from sqlalchemy import text

from models import db

WAITING_LIST = text("""
    SELECT t.id,
           t.court_id,
           t.number,
           'C' || CAST(c.number AS text) || '-' || lpad(CAST(t.number AS text), 3, '0') AS code,
           c.name AS court,
           t.group_name,
           t.players,
           t.status,
           t.created_at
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