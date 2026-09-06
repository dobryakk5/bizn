"""Оценка находок человеком (ТЗ §57)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import LeadReview, ScanIssue, ScanRun
from app.schemas import ReviewIn, ReviewOut

router = APIRouter(prefix="/api/issues", tags=["reviews"])


@router.post("/{issue_id}/review", response_model=ReviewOut)
async def review_issue(
    issue_id: int, payload: ReviewIn, session: AsyncSession = Depends(get_session)
) -> LeadReview:
    issue = await session.get(ScanIssue, issue_id)
    if issue is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "проблема не найдена")
    run = await session.get(ScanRun, issue.scan_run_id)

    existing = (
        await session.execute(select(LeadReview).where(LeadReview.scan_issue_id == issue_id))
    ).scalar_one_or_none()

    if existing is not None:
        existing.verdict = payload.verdict
        existing.comment = payload.comment
        review = existing
    else:
        review = LeadReview(
            company_id=run.company_id,
            scan_issue_id=issue_id,
            verdict=payload.verdict,
            comment=payload.comment,
        )
        session.add(review)

    await session.commit()
    await session.refresh(review)
    return review
