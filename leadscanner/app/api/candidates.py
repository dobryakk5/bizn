"""Активация компании из исходного пула после подтверждения сайта."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import Company, CompanyCandidate
from app.schemas import CandidateActivate, ScanRunOut
from app.scanner.urls import extract_domain, normalize_url
from app.workers import queue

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

    company = await session.get(Company, candidate.company_id) if candidate.company_id else None
    if company is None:
        company = (
            await session.execute(select(Company).where(Company.inn == candidate.inn).limit(1))
        ).scalar_one_or_none()

    if company is None:
        try:
            url = normalize_url(payload.url)
            domain = extract_domain(url)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
        occupied = (
            await session.execute(select(Company.id).where(Company.domain == domain))
        ).scalar_one_or_none()
        if occupied is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "этот домен уже привязан к другой компании")
        company = Company(
            inn=candidate.inn,
            company_name=candidate.company_name,
            industry=candidate.industry,
            url=url,
            domain=domain,
            company_value_score=candidate.company_value_score,
            cohort="candidate-pool",
        )
        session.add(company)
        await session.flush()

    candidate.company_id = company.id
    runs = await queue.enqueue(session, [company.id])
    if not runs:
        raise HTTPException(status.HTTP_409_CONFLICT, "скоринг этой компании уже в очереди")
    await session.commit()
    await session.refresh(runs[0])
    return runs[0]
