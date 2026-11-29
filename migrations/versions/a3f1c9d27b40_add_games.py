"""add games, game staff and scope courts to a game

Revision ID: a3f1c9d27b40
Revises: 0482b48aeecd
Create Date: 2026-12-01 10:00:00.000000

"""
import secrets
import string

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a3f1c9d27b40'
down_revision = '0482b48aeecd'
branch_labels = None
depends_on = None

ALPHABET = string.ascii_uppercase + string.ascii_lowercase + string.digits


def _code():
    while True:
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        if (any(c.isupper() for c in code) and any(c.islower() for c in code)
                and any(c.isdigit() for c in code)):
            return code


def upgrade():
    op.create_table('games',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=8), nullable=False),
    sa.Column('staff_code', sa.String(length=8), nullable=True),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('length(code) = 8', name='ck_games_code_length'),
    sa.CheckConstraint('staff_code IS NULL OR length(staff_code) = 8', name='ck_games_staff_code_length'),
    sa.ForeignKeyConstraint(['owner_id'], ['visitors.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code'),
    sa.UniqueConstraint('staff_code')
    )
    op.create_table('game_staff',
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('visitor_id', sa.Integer(), nullable=False),
    sa.Column('joined_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['game_id'], ['games.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['visitor_id'], ['visitors.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('game_id', 'visitor_id')
    )

    with op.batch_alter_table('courts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('game_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('number', sa.Integer(), nullable=True))

    # Courts that already exist move into one legacy game with no owner.
    conn = op.get_bind()
    if conn.execute(sa.text("SELECT count(*) FROM courts")).scalar():
        game_id = conn.execute(
            sa.text("INSERT INTO games (code, staff_code) VALUES (:c, :s) RETURNING id"),
            {"c": _code(), "s": _code()}).scalar()
        conn.execute(sa.text("UPDATE courts SET game_id = :g, number = id"), {"g": game_id})

    with op.batch_alter_table('courts', schema=None) as batch_op:
        batch_op.alter_column('game_id', existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column('number', existing_type=sa.Integer(), nullable=False)
        batch_op.drop_constraint('courts_name_key', type_='unique')
        batch_op.create_foreign_key('fk_courts_game_id', 'games', ['game_id'], ['id'], ondelete='CASCADE')
        batch_op.create_unique_constraint('uq_courts_game_name', ['game_id', 'name'])
        batch_op.create_unique_constraint('uq_courts_game_number', ['game_id', 'number'])


def downgrade():
    with op.batch_alter_table('courts', schema=None) as batch_op:
        batch_op.drop_constraint('uq_courts_game_number', type_='unique')
        batch_op.drop_constraint('uq_courts_game_name', type_='unique')
        batch_op.drop_constraint('fk_courts_game_id', type_='foreignkey')
        batch_op.create_unique_constraint('courts_name_key', ['name'])
        batch_op.drop_column('number')
        batch_op.drop_column('game_id')
    op.drop_table('game_staff')
    op.drop_table('games')
