"""Endpoints по компаниям (ТЗ §46)."""
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.scanner.urls import normalize_url, extract_domain
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db import get_session
from app.company_filters import CompanyFilters, apply_company_filters
from app.importer import import_csv
from app.models import Company
from app.models.base import LeadStatus, ScanStatus
from app.schemas import (
    CompanyDetail,
    CompanyOut,
    CompanyPatch,
    ImportReportOut,
    ScanRunOut,
)
from app.workers import queue

router = APIRouter(prefix="/api/companies", tags=["companies"])


@router.post("/import", response_model=ImportReportOut)
async def import_companies(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
) -> ImportReportOut:
    report = await import_csv(session, await file.read())
    return ImportReportOut(
        created=report.created,
        skipped_duplicates=report.skipped_duplicates,
        errors=[e.__dict__ for e in report.errors],  # type: ignore[arg-type]
        total=report.total,
    )


@router.get("", response_model=list[CompanyOut])
async def list_companies(
    session: AsyncSession = Depends(get_session),
    industry: str | None = None,
    lead_status: LeadStatus | None = None,
    scan_status: ScanStatus | None = None,
    min_lead_score: float | None = Query(None, ge=0, le=100),
    min_problem_score: float | None = Query(None, ge=0, le=100),
    min_digital_score: float | None = Query(None, ge=0, le=100),
    cohort: str | None = None,
    cms_name: str | None = None,
    has_metrika: bool | None = None,
    has_forms: bool | None = None,
    has_catalog: bool | None = None,
    has_high_issue: bool | None = None,
    has_critical_issue: bool | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> list[Company]:
    stmt = apply_company_filters(
        select(Company),
        CompanyFilters(
            industry=industry, cohort=cohort, lead_status=lead_status, scan_status=scan_status,
            min_lead_score=min_lead_score, min_problem_score=min_problem_score,
            min_digital_score=min_digital_score, cms_name=cms_name, has_metrika=has_metrika,
            has_forms=has_forms, has_catalog=has_catalog, has_high_issue=has_high_issue,
            has_critical_issue=has_critical_issue,
        ),
    )

    # сортировка по умолчанию — Lead Score DESC (ТЗ §36)
    stmt = stmt.order_by(Company.lead_score.desc().nullslast(), Company.id).limit(limit).offset(offset)
    return list((await session.execute(stmt)).scalars())


@router.get("/{company_id}", response_model=CompanyDetail)
async def get_company(
    company_id: int, session: AsyncSession = Depends(get_session)
) -> Company:
    stmt = (
        select(Company)
        .where(Company.id == company_id)
        .options(selectinload(Company.scan_runs))
    )
    company = (await session.execute(stmt)).scalar_one_or_none()
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "компания не найдена")
    return company


@router.patch("/{company_id}", response_model=CompanyOut)
async def patch_company(
    company_id: int,
    payload: CompanyPatch,
    session: AsyncSession = Depends(get_session),
) -> Company:
    """Ручной статус лида и внутренние заметки (ТЗ §43-44)."""
    company = await session.get(Company, company_id)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "компания не найдена")
    if payload.url is not None:
        if company.cohort != "faktops-inbound" or company.url is not None:
            raise HTTPException(409, "сайт можно добавить только входящему лиду без сайта")
        try:
            url = normalize_url(payload.url)
            domain = extract_domain(url)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if await session.scalar(select(Company.id).where(Company.domain == domain)) is not None:
            raise HTTPException(409, "домен уже есть в базе; сопоставьте лид вручную")
        company.url, company.domain = url, domain
    if payload.lead_status is not None:
        company.lead_status = payload.lead_status
    if payload.internal_notes is not None:
        company.internal_notes = payload.internal_notes
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(409, "не удалось сохранить: проверьте уникальность сайта") from exc
    await session.refresh(company)
    return company


@router.post("/{company_id}/scan", response_model=ScanRunOut, status_code=status.HTTP_202_ACCEPTED)
async def scan_company(
    company_id: int, session: AsyncSession = Depends(get_session)
) -> object:
    """Ставит компанию в очередь. Сам скан делает worker, не HTTP-запрос (ТЗ §48)."""
    company = await session.get(Company, company_id)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "компания не найдена")
    if not company.url or not company.domain:
        raise HTTPException(409, "сначала укажите подтверждённый сайт")
    runs = await queue.enqueue(session, [company_id])
    run = runs[0] if runs else await queue.existing_run(session, company_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "компания не найдена")
    await session.commit()
    return run
