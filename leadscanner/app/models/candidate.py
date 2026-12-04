"""Исходный пул компаний до подтверждения официального сайта."""
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import ENUM as PgEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, ResolveStatus, TimestampMixin


class CompanyCandidate(Base, TimestampMixin):
    __tablename__ = "company_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    inn: Mapped[str] = mapped_column(String(12), nullable=False, unique=True, index=True)
    company_name: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    industry: Mapped[str | None] = mapped_column(String(100), index=True)
    activity: Mapped[str | None] = mapped_column(Text)
    region: Mapped[str | None] = mapped_column(String(200), index=True)
    revenue_mln: Mapped[float | None] = mapped_column(Numeric(16, 2))
    profit_mln: Mapped[float | None] = mapped_column(Numeric(16, 2))
    margin_pct: Mapped[float | None] = mapped_column(Numeric(8, 2))
    employees: Mapped[int | None] = mapped_column(Integer)
    category: Mapped[str | None] = mapped_column(String(100))
    company_value_score: Mapped[float | None] = mapped_column(Numeric(5, 2), index=True)
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"), unique=True, index=True
    )

    # автоматический поиск официального сайта (app/outreach/resolver.py)
    resolve_status: Mapped[ResolveStatus | None] = mapped_column(
        PgEnum(ResolveStatus, name="resolve_status", create_type=False), index=True
    )
    resolved_url: Mapped[str | None] = mapped_column(Text)
    resolve_confidence: Mapped[float | None] = mapped_column(Float)
    # сигналы проверки и все опробованные адреса — оператор видит, на чём сошлось
    resolve_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resolve_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
