"""courts can be deleted without losing their tickets

Revision ID: b7d2e4f19a63
Revises: a3f1c9d27b40
Create Date: 2026-12-01 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7d2e4f19a63'
down_revision = 'a3f1c9d27b40'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('courts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.drop_constraint('uq_courts_game_name', type_='unique')
    op.create_index('uq_courts_game_name', 'courts', ['game_id', 'name'], unique=True,
                    postgresql_where=sa.text('deleted_at IS NULL'))


def downgrade():
    # Deleted courts come back, so two courts in one game may share a name. Rename them first if so.
    op.drop_index('uq_courts_game_name', table_name='courts',
                  postgresql_where=sa.text('deleted_at IS NULL'))
    with op.batch_alter_table('courts', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_courts_game_name', ['game_id', 'name'])
        batch_op.drop_column('deleted_at')
