"""Результаты сканирования: run, страницы, формы, issues, сырые логи (ТЗ §7, §9, §14, §29, §35)."""
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM as PgEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    AttributionRisk,
    Base,
    CatalogSize,
    FormType,
    PageType,
    ScanStatus,
    Severity,
    TrackingStatus,
)


ACTIVE_SCAN_PREDICATE = text("status IN ('PENDING', 'RUNNING')")


class ScanRun(Base):
    """Один запуск сканирования. Никогда не перезаписывается (ТЗ §7, AC-14)."""

    __tablename__ = "scan_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[ScanStatus] = mapped_column(
        PgEnum(ScanStatus, name="scan_status", create_type=False),
        nullable=False,
        default=ScanStatus.PENDING,
    )

    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    pages_discovered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    digital_score: Mapped[float | None] = mapped_column(Numeric(5, 2))
    problem_score: Mapped[float | None] = mapped_column(Numeric(5, 2))
    lead_score: Mapped[float | None] = mapped_column(Numeric(5, 2))

    # сводка по сайту в целом — заполняется этапами 2-3
    cms_name: Mapped[str | None] = mapped_column(String(50))
    cms_confidence: Mapped[float | None] = mapped_column(Float)
    analytics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    catalog_detected: Mapped[bool | None] = mapped_column(Boolean)
    catalog_size: Mapped[CatalogSize | None] = mapped_column(
        PgEnum(CatalogSize, name="catalog_size", create_type=False)
    )
    estimated_products_count: Mapped[int | None] = mapped_column(Integer)
    phone_count: Mapped[int | None] = mapped_column(Integer)
    unique_phone_count: Mapped[int | None] = mapped_column(Integer)
    email_addresses: Mapped[list[str] | None] = mapped_column(JSONB)
    messengers: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    https_info: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    attribution_risk: Mapped[AttributionRisk | None] = mapped_column(
        PgEnum(AttributionRisk, name="attribution_risk", create_type=False)
    )
    attribution_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mobile_issues: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)

    error_message: Mapped[str | None] = mapped_column(Text)
    scanner_version: Mapped[str] = mapped_column(String(20), nullable=False)
    scoring_version: Mapped[int | None] = mapped_column(Integer)

    company: Mapped["Company"] = relationship(back_populates="scan_runs")  # noqa: F821
    pages: Mapped[list["ScanPage"]] = relationship(
        back_populates="scan_run", cascade="all, delete-orphan"
    )
    issues: Mapped[list["ScanIssue"]] = relationship(
        back_populates="scan_run", cascade="all, delete-orphan"
    )

    __table_args__ = (
        # очередь worker'а выбирает PENDING по возрастанию id
        Index("ix_scan_runs_status_id", "status", "id"),
        Index(
            "uq_scan_runs_active_company",
            "company_id",
            unique=True,
            postgresql_where=ACTIVE_SCAN_PREDICATE,
        ),
    )


class ScanPage(Base):
    """Одна просканированная страница (ТЗ §9)."""

    __tablename__ = "scan_pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_run_id: Mapped[int] = mapped_column(
        ForeignKey("scan_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )

    url: Mapped[str] = mapped_column(Text, nullable=False)
    final_url: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(Text)
    page_type: Mapped[PageType] = mapped_column(
        PgEnum(PageType, name="page_type", create_type=False),
        nullable=False,
        default=PageType.OTHER,
    )
    # порядок обхода: 0 — главная
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    load_time_ms: Mapped[int | None] = mapped_column(Integer)
    dom_content_loaded_ms: Mapped[int | None] = mapped_column(Integer)
    load_event_ms: Mapped[int | None] = mapped_column(Integer)
    html_size: Mapped[int | None] = mapped_column(Integer)

    forms_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    phone_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    messenger_links: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    detected_analytics: Mapped[list[str] | None] = mapped_column(JSONB)
    detected_cms: Mapped[str | None] = mapped_column(String(50))

    console_error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    screenshot_path: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)

    scan_run: Mapped["ScanRun"] = relationship(back_populates="pages")
    forms: Mapped[list["ScanForm"]] = relationship(
        back_populates="page", cascade="all, delete-orphan"
    )


class ScanForm(Base):
    """Найденная конверсионная форма (ТЗ §14)."""

    __tablename__ = "scan_forms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_run_id: Mapped[int] = mapped_column(
        ForeignKey("scan_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_id: Mapped[int] = mapped_column(
        ForeignKey("scan_pages.id", ondelete="CASCADE"), nullable=False, index=True
    )

    page_url: Mapped[str] = mapped_column(Text, nullable=False)
    form_type: Mapped[FormType] = mapped_column(
        PgEnum(FormType, name="form_type", create_type=False),
        nullable=False,
        default=FormType.UNKNOWN,
    )
    selector: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str | None] = mapped_column(Text)
    method: Mapped[str | None] = mapped_column(String(10))
    # найдена как <form> или как JS-виджет, семантически похожий на форму (ТЗ §13)
    is_native_form: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    fields: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    required_fields: Mapped[list[str] | None] = mapped_column(JSONB)
    submit_button_text: Mapped[str | None] = mapped_column(Text)

    has_phone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    has_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    has_name: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    inline_handlers: Mapped[list[str] | None] = mapped_column(JSONB)
    event_listeners: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    analytics_events: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    analytics_tracking_status: Mapped[TrackingStatus | None] = mapped_column(
        PgEnum(TrackingStatus, name="tracking_status", create_type=False)
    )
    hidden_attribution_fields: Mapped[list[str] | None] = mapped_column(JSONB)

    page: Mapped["ScanPage"] = relationship(back_populates="forms")


class ScanIssue(Base):
    """Найденная проблема (ТЗ §29-30, §34)."""

    __tablename__ = "scan_issues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_run_id: Mapped[int] = mapped_column(
        ForeignKey("scan_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_id: Mapped[int | None] = mapped_column(
        ForeignKey("scan_pages.id", ondelete="CASCADE"), index=True
    )

    issue_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    severity: Mapped[Severity] = mapped_column(
        PgEnum(Severity, name="severity", create_type=False), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # доказательство: network-лог, текст JS-ошибки, срез атрибуции (ТЗ §34)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # 0.00-1.00 — чтобы гипотеза не выдавалась за доказанный факт (ТЗ §30)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    score_points: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    scan_run: Mapped["ScanRun"] = relationship(back_populates="issues")

    __table_args__ = (Index("ix_scan_issues_run_severity", "scan_run_id", "severity"),)


class ScanConsoleLog(Base):
    """Сообщения console и pageerror (ТЗ §16)."""

    __tablename__ = "scan_console_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_run_id: Mapped[int] = mapped_column(
        ForeignKey("scan_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_id: Mapped[int | None] = mapped_column(ForeignKey("scan_pages.id", ondelete="CASCADE"))

    page_url: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # console-тип: error / warning / log, либо pageerror
    log_type: Mapped[str] = mapped_column(String(30), nullable=False)
    severity: Mapped[Severity] = mapped_column(
        PgEnum(Severity, name="severity", create_type=False),
        nullable=False,
        default=Severity.LOW,
    )
    location: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ScanNetworkLog(Base):
    """Релевантная часть network: document/script/xhr/fetch + всё failed и 4xx/5xx (ТЗ §35)."""

    __tablename__ = "scan_network_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_run_id: Mapped[int] = mapped_column(
        ForeignKey("scan_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_id: Mapped[int | None] = mapped_column(ForeignKey("scan_pages.id", ondelete="CASCADE"))

    page_url: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    resource_type: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[int | None] = mapped_column(Integer)
    failed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    is_third_party: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    severity: Mapped[Severity] = mapped_column(
        PgEnum(Severity, name="severity", create_type=False),
        nullable=False,
        default=Severity.INFO,
    )
