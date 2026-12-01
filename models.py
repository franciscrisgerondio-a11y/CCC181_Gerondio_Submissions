import uuid
from datetime import datetime

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import (CheckConstraint, DateTime, ForeignKey, Index, SmallInteger,
                        String, UniqueConstraint, func, text, true)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

db = SQLAlchemy()


class Game(db.Model):
    """One pickleball session. The player code lets people queue, the staff code lets people help run it."""
    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    staff_code: Mapped[str | None] = mapped_column(String(8), unique=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("visitors.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owner: Mapped["Visitor | None"] = relationship(foreign_keys=[owner_id])
    courts: Mapped[list["Court"]] = relationship(back_populates="game", order_by="Court.number")
    staff: Mapped[list["GameStaff"]] = relationship(back_populates="game", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("length(code) = 8", name="ck_games_code_length"),
        CheckConstraint("staff_code IS NULL OR length(staff_code) = 8", name="ck_games_staff_code_length"),
    )


class GameStaff(db.Model):
    """A browser that joined a game as staff with the staff code (the owner is stored on Game)."""
    __tablename__ = "game_staff"

    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), primary_key=True)
    visitor_id: Mapped[int] = mapped_column(ForeignKey("visitors.id", ondelete="CASCADE"), primary_key=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    game: Mapped["Game"] = relationship(back_populates="staff")


class Court(db.Model):
    __tablename__ = "courts"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"))
    number: Mapped[int]  # 1, 2, 3 inside its own game, used in ticket codes like C2-001
    last_ticket_number: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    name: Mapped[str] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(default=True, server_default=true())
    # Set when staff press Delete court. The row and its tickets stay for reports.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    game: Mapped["Game"] = relationship(back_populates="courts")
    tickets: Mapped[list["Ticket"]] = relationship(back_populates="court")

    __table_args__ = (
        # A name can be reused once the court that had it is deleted.
        Index("uq_courts_game_name", "game_id", "name", unique=True,
              postgresql_where=text("deleted_at IS NULL")),
        UniqueConstraint("game_id", "number", name="uq_courts_game_number"),
        CheckConstraint("length(trim(name)) > 0", name="ck_courts_name_not_blank"),
    )


class Visitor(db.Model):
    __tablename__ = "visitors"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), unique=True,
        default=uuid.uuid4, server_default=text("gen_random_uuid()"),
    )

    tickets: Mapped[list["Ticket"]] = relationship(back_populates="visitor")


class Ticket(db.Model):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    court_id: Mapped[int] = mapped_column(ForeignKey("courts.id", ondelete="RESTRICT"))
    visitor_id: Mapped[int] = mapped_column(ForeignKey("visitors.id", ondelete="RESTRICT"), index=True)
    number: Mapped[int]
    group_name: Mapped[str] = mapped_column(String(50))
    players: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(20), default="waiting", server_default="waiting")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    called_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    court: Mapped["Court"] = relationship(back_populates="tickets")
    visitor: Mapped["Visitor"] = relationship(back_populates="tickets")

    __table_args__ = (
        UniqueConstraint("court_id", "number", name="uq_tickets_court_number"),
        Index("uq_tickets_one_active_per_court", "visitor_id", "court_id",
              unique=True, postgresql_where=text("status IN ('waiting', 'called')")),
        # Reports filter by court and a date range: equality column first, range column second.
        Index("ix_tickets_court_created", "court_id", "created_at"),
        CheckConstraint("number > 0", name="ck_tickets_number_positive"),
        CheckConstraint("players IN (2, 4)", name="ck_tickets_players"),
        CheckConstraint("length(trim(group_name)) > 0", name="ck_tickets_group_name_not_blank"),
        CheckConstraint(
            "status IN ('waiting', 'called', 'served', 'no-show', 'left')",
            name="ck_tickets_status",
        ),
    )
