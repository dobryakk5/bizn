"""FastAPI-приложение: API + минимальный интерфейс.

Полноценный UI — этап 5. Сейчас здесь ровно столько, сколько нужно, чтобы
глазами проверить результат скана.
"""
import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.api import companies, reviews, scans
from app.config import SCANNER_VERSION, settings
from app.db import get_session
from app.logging_config import setup_logging
from app.company_filters import CompanyFilters, apply_company_filters
from app.models import Company, LeadReview, ScanConsoleLog, ScanForm, ScanIssue, ScanNetworkLog, ScanPage, ScanRun
from app.api.scans import SEVERITY_ORDER
from app.models.base import LeadStatus, ScanStatus

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.log_level)
    settings.storage_path.mkdir(parents=True, exist_ok=True)
    logger.info("api starting", extra={"operation": "startup", "status": SCANNER_VERSION})
    yield


app = FastAPI(title="B2B Lead Scanner", version=SCANNER_VERSION, lifespan=lifespan)
app.include_router(companies.router)
app.include_router(scans.router)
app.include_router(reviews.router)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "scanner_version": SCANNER_VERSION}


@app.get("/", response_class=HTMLResponse)
async def leads(
    request: Request,
    session: AsyncSession = Depends(get_session),
    industry: str | None = None,
    cohort: str | None = None,
    lead_status: LeadStatus | None = None,
    scan_status: ScanStatus | None = None,
    min_lead_score: float | None = Query(None, ge=0, le=100),
    min_problem_score: float | None = Query(None, ge=0, le=100),
    min_digital_score: float | None = Query(None, ge=0, le=100),
    cms_name: str | None = None,
    has_metrika: bool | None = None,
    has_forms: bool | None = None,
    has_catalog: bool | None = None,
    has_high_issue: bool | None = None,
    has_critical_issue: bool | None = None,
) -> HTMLResponse:
    """Список лидов, сортировка по Lead Score DESC (ТЗ §36)."""
    filters = CompanyFilters(
        industry=industry, cohort=cohort, lead_status=lead_status, scan_status=scan_status,
        min_lead_score=min_lead_score, min_problem_score=min_problem_score,
        min_digital_score=min_digital_score, cms_name=cms_name, has_metrika=has_metrika,
        has_forms=has_forms, has_catalog=has_catalog, has_high_issue=has_high_issue,
        has_critical_issue=has_critical_issue,
    )
    stmt = apply_company_filters(select(Company), filters).order_by(
        Company.lead_score.desc().nullslast(), Company.id
    ).limit(200)
    rows = list((await session.execute(stmt)).scalars())
    industries = list((await session.execute(select(Company.industry).distinct().order_by(Company.industry))).scalars())
    cohorts = list((await session.execute(select(Company.cohort).distinct().order_by(Company.cohort))).scalars())
    cms_names = list((await session.execute(select(Company.cms_name).distinct().order_by(Company.cms_name))).scalars())
    return templates.TemplateResponse(
        request, "leads.html",
        {"companies": rows, "filters": filters, "industries": [item for item in industries if item],
         "cohorts": [item for item in cohorts if item], "cms_names": [item for item in cms_names if item],
         "lead_statuses": list(LeadStatus), "scan_statuses": list(ScanStatus)},
    )


@app.get("/screenshots/{relative_path:path}")
async def screenshot(relative_path: str) -> FileResponse:
    """Отдаёт PNG из STORAGE_PATH (ТЗ §41)."""
    target = storage.resolve(relative_path).resolve()
    root = settings.storage_path.resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "скриншот не найден")
    return FileResponse(target, media_type="image/png")


@app.get("/companies/{company_id}", response_class=HTMLResponse)
async def company_card(
    company_id: int, request: Request, session: AsyncSession = Depends(get_session)
) -> HTMLResponse:
    """Карточка компании: скоры, страницы, найденные проблемы (ТЗ §38-40)."""
    company = await session.get(Company, company_id)
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "компания не найдена")

    run = (
        await session.execute(
            select(ScanRun).where(ScanRun.company_id == company_id).order_by(ScanRun.id.desc()).limit(1)
        )
    ).scalar_one_or_none()

    pages: list[ScanPage] = []
    issues: list[ScanIssue] = []
    forms: list[ScanForm] = []
    console: list[ScanConsoleLog] = []
    network: list[ScanNetworkLog] = []
    reviews_by_issue: dict[int, LeadReview] = {}
    if run is not None:
        pages = list(
            (await session.execute(select(ScanPage).where(ScanPage.scan_run_id == run.id).order_by(ScanPage.id))).scalars()
        )
        issues = sorted(
            (await session.execute(select(ScanIssue).where(ScanIssue.scan_run_id == run.id))).scalars(),
            key=lambda i: (SEVERITY_ORDER[i.severity], -i.confidence),
        )
        forms = list((await session.execute(select(ScanForm).where(ScanForm.scan_run_id == run.id).order_by(ScanForm.id))).scalars())
        console = list((await session.execute(select(ScanConsoleLog).where(ScanConsoleLog.scan_run_id == run.id).order_by(ScanConsoleLog.id))).scalars())
        network = list((await session.execute(select(ScanNetworkLog).where(ScanNetworkLog.scan_run_id == run.id).order_by(ScanNetworkLog.id))).scalars())
        if issues:
            reviews = list((await session.execute(select(LeadReview).where(LeadReview.scan_issue_id.in_([issue.id for issue in issues])))).scalars())
            reviews_by_issue = {review.scan_issue_id: review for review in reviews}

    return templates.TemplateResponse(
        request,
        "company.html",
        {
            "company": company, "run": run, "pages": pages, "issues": issues, "forms": forms,
            "console": console, "network": network, "reviews_by_issue": reviews_by_issue,
            "lead_statuses": list(LeadStatus), "why_interesting": _why_interesting(company, run, issues),
        },
    )


def _why_interesting(company: Company, run: ScanRun | None, issues: list[ScanIssue]) -> list[str]:
    """Короткое объяснение рейтинга без новых эвристик сканера."""
    notes: list[str] = []
    if company.company_value_score is not None and company.company_value_score >= 75:
        notes.append("Высокий business value в выбранном ICP-пуле.")
    if run and run.catalog_detected:
        notes.append("На сайте есть каталог — цифровой канал важен для продаж.")
    if company.has_metrika:
        notes.append("Установлена Яндекс.Метрика: компания уже измеряет цифровой спрос.")
    if company.has_forms:
        notes.append("Есть формы заявки, для которых особенно важна техническая исправность.")
    for issue in issues[:3]:
        if issue.score_points > 0:
            notes.append(f"{issue.severity.value}: {issue.title}")
    return notes[:5]
