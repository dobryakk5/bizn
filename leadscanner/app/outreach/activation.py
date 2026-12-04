"""Кандидат из пула → компания в скоринге. Общая для ручного ввода сайта и резолвера."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Company, CompanyCandidate, ResolveStatus, ScanRun
from app.scanner.urls import extract_domain, normalize_url
from app.workers import queue


class ActivationError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


async def activate_candidate(
    session: AsyncSession, candidate: CompanyCandidate, url: str, cohort: str = "candidate-pool"
) -> ScanRun:
    """Создаёт компанию (если её ещё нет) и ставит её в очередь скана.

    Коммит — на вызывающей стороне.
    """
    company = await session.get(Company, candidate.company_id) if candidate.company_id else None
    if company is None:
        company = (
            await session.execute(select(Company).where(Company.inn == candidate.inn).limit(1))
        ).scalar_one_or_none()

    if company is None:
        try:
            clean_url = normalize_url(url)
            domain = extract_domain(clean_url)
        except ValueError as exc:
            raise ActivationError(422, str(exc)) from exc
        occupied = (
            await session.execute(select(Company.id).where(Company.domain == domain))
        ).scalar_one_or_none()
        if occupied is not None:
            raise ActivationError(409, "этот домен уже привязан к другой компании")
        company = Company(
            inn=candidate.inn,
            company_name=candidate.company_name,
            industry=candidate.industry,
            url=clean_url,
            domain=domain,
            company_value_score=candidate.company_value_score,
            cohort=cohort,
        )
        session.add(company)
        await session.flush()

    candidate.company_id = company.id
    candidate.resolve_status = ResolveStatus.APPROVED
    runs = await queue.enqueue(session, [company.id])
    if not runs:
        raise ActivationError(409, "скоринг этой компании уже в очереди")
    return runs[0]
