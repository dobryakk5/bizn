"""Исходный пул компаний до подтверждения официального сайта."""
from sqlalchemy import ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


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
