"""Базовый класс и общие enum'ы моделей."""
import enum
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ScanStatus(str, enum.Enum):
    """Статусы scan run (ТЗ §7). BLOCKED добавлен по §52."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


class PageType(str, enum.Enum):
    """Тип страницы (ТЗ §10)."""

    HOME = "HOME"
    CATALOG = "CATALOG"
    CATEGORY = "CATEGORY"
    PRODUCT = "PRODUCT"
    SERVICE = "SERVICE"
    CONTACTS = "CONTACTS"
    FORM_PAGE = "FORM_PAGE"
    OTHER = "OTHER"


class FormType(str, enum.Enum):
    """Тип конверсионной формы (ТЗ §13)."""

    CALLBACK = "CALLBACK"
    REQUEST_QUOTE = "REQUEST_QUOTE"
    ORDER = "ORDER"
    CONSULTATION = "CONSULTATION"
    CONTACT = "CONTACT"
    CALCULATOR = "CALCULATOR"
    UNKNOWN = "UNKNOWN"


class Severity(str, enum.Enum):
    """Severity проблемы (ТЗ §29)."""

    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class TrackingStatus(str, enum.Enum):
    """Обнаружена ли клиентская фиксация конверсии (ТЗ §23).

    NOT_DETECTED НЕ означает доказанную ошибку — только отсутствие
    очевидных признаков.
    """

    DETECTED = "DETECTED"
    NOT_DETECTED = "NOT_DETECTED"
    UNCERTAIN = "UNCERTAIN"


class AttributionRisk(str, enum.Enum):
    """Риск потери рекламной атрибуции (ТЗ §21)."""

    OK = "OK"
    LOW_RISK = "LOW_RISK"
    MEDIUM_RISK = "MEDIUM_RISK"
    HIGH_RISK = "HIGH_RISK"
    UNKNOWN = "UNKNOWN"


class LeadStatus(str, enum.Enum):
    """Ручной статус лида (ТЗ §43)."""

    NEW = "NEW"
    REVIEWED = "REVIEWED"
    GOOD_LEAD = "GOOD_LEAD"
    BAD_LEAD = "BAD_LEAD"
    CONTACTED = "CONTACTED"
    RESPONDED = "RESPONDED"
    MEETING = "MEETING"
    CLIENT = "CLIENT"
    REJECTED = "REJECTED"


class ReviewVerdict(str, enum.Enum):
    """Оценка находки человеком (ТЗ §57, §69)."""

    TRUE = "TRUE"
    FALSE_POSITIVE = "FALSE_POSITIVE"
    UNCERTAIN = "UNCERTAIN"


class CatalogSize(str, enum.Enum):
    """Приблизительный объём каталога (ТЗ §26)."""

    SMALL = "SMALL"
    MEDIUM = "MEDIUM"
    LARGE = "LARGE"


class ResolveStatus(str, enum.Enum):
    """Поиск официального сайта кандидата (app/outreach/resolver.py)."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    # сайт найден, но уверенности не хватило для автоматического утверждения
    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    # сайт утверждён (оператором или автоматически) — компания ушла в скан
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class OutreachStatus(str, enum.Enum):
    """Жизненный цикл письма компании."""

    DRAFT = "DRAFT"
    # утверждено оператором, ждёт окна отправки
    APPROVED = "APPROVED"
    SENT = "SENT"
    FAILED = "FAILED"
    DISCARDED = "DISCARDED"
    REPLIED = "REPLIED"
    OPTED_OUT = "OPTED_OUT"
