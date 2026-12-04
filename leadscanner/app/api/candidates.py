"""Активация компании из исходного пула после подтверждения сайта."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import CompanyCandidate
from app.outreach.activation import ActivationError, activate_candidate as activate
from app.schemas import CandidateActivate, ScanRunOut

router = APIRouter(prefix="/api/candidates", tags=["candidates"])


@router.post(
    "/{candidate_id}/activate",
    response_model=ScanRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def activate_candidate(
    candidate_id: int,
    payload: CandidateActivate,
    session: AsyncSession = Depends(get_session),
) -> object:
    candidate = await session.get(CompanyCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "компания не найдена в исходном пуле")
    try:
        run = await activate(session, candidate, payload.url)
    except ActivationError as exc:
        await session.rollback()
        raise HTTPException(exc.status_code, exc.message) from exc
    await session.commit()
    await session.refresh(run)
    return run
