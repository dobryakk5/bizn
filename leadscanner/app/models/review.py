"""Оценка находок человеком (ТЗ §57, §63, §69)."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ENUM as PgEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, ReviewVerdict


class LeadReview(Base):
    """Вердикт по конкретному issue: TRUE / FALSE_POSITIVE / UNCERTAIN.

    Нужен, чтобы после пилота скорректировать веса скоринга по реальной
    точности детекторов.
    """

    __tablename__ = "lead_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scan_issue_id: Mapped[int] = mapped_column(
        ForeignKey("scan_issues.id", ondelete="CASCADE"), nullable=False
    )

    verdict: Mapped[ReviewVerdict] = mapped_column(
        PgEnum(ReviewVerdict, name="review_verdict", create_type=False), nullable=False
    )
    comment: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("scan_issue_id", name="uq_lead_reviews_issue"),)
