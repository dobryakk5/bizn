"""Письма компаниям и стоп-лист."""
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ENUM as PgEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, OutreachStatus, TimestampMixin


class OutreachMessage(Base, TimestampMixin):
    """Одно письмо одной компании. На компанию — не больше одного письма:
    повторный черновик не создаётся, даже если прошлый отклонён оператором."""

    __tablename__ = "outreach_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True, unique=True
    )
    scan_run_id: Mapped[int | None] = mapped_column(ForeignKey("scan_runs.id", ondelete="SET NULL"))
    status: Mapped[OutreachStatus] = mapped_column(
        PgEnum(OutreachStatus, name="outreach_status", create_type=False),
        nullable=False,
        default=OutreachStatus.DRAFT,
        index=True,
    )
    to_email: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # issue_type, по которому выбран шаблон
    template: Mapped[str] = mapped_column(String(60), nullable=False)
    issue_ids: Mapped[list[int] | None] = mapped_column(JSONB)
    # Message-ID отправленного письма — по нему находим ответы и bounce
    message_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reply_snippet: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class OutreachOptOut(Base):
    """Адрес или домен, которым больше не пишем."""

    __tablename__ = "outreach_optouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # email целиком либо домен (без @)
    value: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
