"""Компания — вход сканера (ТЗ §6)."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import ENUM as PgEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, LeadStatus, ScanStatus, TimestampMixin


class Company(Base, TimestampMixin):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    inn: Mapped[str | None] = mapped_column(String(12), index=True)
    company_name: Mapped[str] = mapped_column(Text, nullable=False)
    industry: Mapped[str | None] = mapped_column(String(100), index=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # нормализованный registrable domain; по нему ловим дубли при импорте (ТЗ §45)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    # Email из входного CSV и адреса, найденные на сайте последним успешным сканом.
    email_addresses: Mapped[list[str] | None] = mapped_column(JSONB)
    phone_numbers: Mapped[list[str] | None] = mapped_column(JSONB)

    # приходит из внешнего модуля бизнес-фильтрации, 0-100 (ТЗ §6)
    company_value_score: Mapped[float | None] = mapped_column(Numeric(5, 2))

    # денормализованная копия скоров последнего успешного run —
    # только для быстрой сортировки списка лидов (ТЗ §36)
    digital_score: Mapped[float | None] = mapped_column(Numeric(5, 2))
    problem_score: Mapped[float | None] = mapped_column(Numeric(5, 2))
    lead_score: Mapped[float | None] = mapped_column(Numeric(5, 2))

    # Витрина последнего успешного скана для фильтров списка лидов.
    cms_name: Mapped[str | None] = mapped_column(String(50), index=True)
    has_metrika: Mapped[bool | None] = mapped_column(Boolean)
    has_forms: Mapped[bool | None] = mapped_column(Boolean)
    has_catalog: Mapped[bool | None] = mapped_column(Boolean)
    has_high_issue: Mapped[bool | None] = mapped_column(Boolean)
    has_critical_issue: Mapped[bool | None] = mapped_column(Boolean)
    # Нужен, чтобы пилоты и последующие загрузки не смешивались в TOP-N.
    cohort: Mapped[str | None] = mapped_column(String(80), index=True)

    scan_status: Mapped[ScanStatus | None] = mapped_column(
        PgEnum(ScanStatus, name="scan_status", create_type=False)
    )
    last_scan_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # ручная работа менеджера (ТЗ §43-44)
    lead_status: Mapped[LeadStatus] = mapped_column(
        PgEnum(LeadStatus, name="lead_status", create_type=False),
        nullable=False,
        default=LeadStatus.NEW,
        server_default=LeadStatus.NEW.value,
    )
    internal_notes: Mapped[str | None] = mapped_column(Text)

    scan_runs: Mapped[list["ScanRun"]] = relationship(  # noqa: F821
        back_populates="company", cascade="all, delete-orphan", order_by="ScanRun.id.desc()"
    )

    __table_args__ = (Index("ix_companies_lead_score", lead_score.desc()),)
