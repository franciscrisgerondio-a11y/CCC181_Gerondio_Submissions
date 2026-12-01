"""Keep the last issued ticket number on each court.

Revision ID: e021f5bbfd76
Revises: c4f6f1c2a17a
"""
import sqlalchemy as sa
from alembic import op


revision = "e021f5bbfd76"
down_revision = "c4f6f1c2a17a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("courts", sa.Column("last_ticket_number", sa.Integer(),
                                      server_default=sa.text("0"), nullable=False))
    op.execute("""
        UPDATE courts
        SET last_ticket_number = issued.last_number
        FROM (
            SELECT court_id, MAX(number) AS last_number
            FROM tickets
            GROUP BY court_id
        ) AS issued
        WHERE courts.id = issued.court_id
    """)


def downgrade():
    op.drop_column("courts", "last_ticket_number")
