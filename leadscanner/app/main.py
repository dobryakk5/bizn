"""FastAPI-приложение: API и рабочий интерфейс оператора."""
import logging
from enum import Enum
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.api import candidates, companies, reviews, scans
from app.config import SCANNER_VERSION, settings
from app.db import get_session
from app.logging_config import setup_logging
from app.company_filters import CompanyFilters, apply_company_filters
from app.models import Company, CompanyCandidate, LeadReview, ScanConsoleLog, ScanForm, ScanIssue, ScanNetworkLog, ScanPage, ScanRun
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
app.include_router(candidates.router)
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
    lead_status: str | None = None,
    scan_status: str | None = None,
    min_lead_score: str | None = None,
    min_problem_score: str | None = None,
    min_digital_score: str | None = None,
    cms_name: str | None = None,
    has_metrika: str | None = None,
    has_forms: str | None = None,
    has_catalog: str | None = None,
    has_high_issue: str | None = None,
    has_critical_issue: str | None = None,
) -> HTMLResponse:
    """Список лидов, сортировка по Lead Score DESC (ТЗ §36)."""
    filters = CompanyFilters(
        industry=industry or None, cohort=cohort or None,
        lead_status=_enum_filter(lead_status, LeadStatus),
        scan_status=_enum_filter(scan_status, ScanStatus),
        min_lead_score=_score_filter(min_lead_score),
        min_problem_score=_score_filter(min_problem_score),
        min_digital_score=_score_filter(min_digital_score),
        cms_name=cms_name or None, has_metrika=_bool_filter(has_metrika),
        has_forms=_bool_filter(has_forms), has_catalog=_bool_filter(has_catalog),
        has_high_issue=_bool_filter(has_high_issue),
        has_critical_issue=_bool_filter(has_critical_issue),
    )
    stmt = apply_company_filters(select(Company), filters).order_by(
        Company.lead_score.desc().nullslast(), Company.id
    ).limit(200)
    rows = list((await session.execute(stmt)).scalars())
    latest_runs: dict[int, ScanRun] = {}
    if rows:
        latest_ids = select(func.max(ScanRun.id)).where(
            ScanRun.company_id.in_([row.id for row in rows])
        ).group_by(ScanRun.company_id)
        latest_runs = {
            run.company_id: run
            for run in (await session.execute(select(ScanRun).where(ScanRun.id.in_(latest_ids)))).scalars()
        }
    industries = list((await session.execute(select(Company.industry).distinct().order_by(Company.industry))).scalars())
    cohorts = list((await session.execute(select(Company.cohort).distinct().order_by(Company.cohort))).scalars())
    cms_names = list((await session.execute(select(Company.cms_name).distinct().order_by(Company.cms_name))).scalars())
    candidate_count = (await session.execute(select(func.count()).select_from(CompanyCandidate))).scalar_one()
    return templates.TemplateResponse(
        request, "leads.html",
        {"companies": rows, "filters": filters, "industries": [item for item in industries if item],
         "cohorts": [item for item in cohorts if item], "cms_names": [item for item in cms_names if item],
         "lead_statuses": list(LeadStatus), "scan_statuses": list(ScanStatus),
         "latest_runs": latest_runs, "candidate_count": candidate_count},
    )


@app.get("/candidates", response_class=HTMLResponse)
async def candidate_pool(
    request: Request,
    session: AsyncSession = Depends(get_session),
    q: str | None = None,
    page: int = Query(1, ge=1),
) -> HTMLResponse:
    """Весь исходный пул; сайт вводится перед первым запуском скоринга."""
    per_page = 100
    filters = []
    clean_q = (q or "").strip()
    if clean_q:
        pattern = f"%{clean_q}%"
        filters.append(
            CompanyCandidate.company_name.ilike(pattern) | CompanyCandidate.inn.ilike(pattern)
        )
    count_stmt = select(func.count()).select_from(CompanyCandidate).where(*filters)
    total = (await session.execute(count_stmt)).scalar_one()
    max_page = max(1, (total + per_page - 1) // per_page)
    page = min(page, max_page)
    stmt = (
        select(CompanyCandidate, Company)
        .outerjoin(Company, Company.id == CompanyCandidate.company_id)
        .where(*filters)
        .order_by(CompanyCandidate.company_value_score.desc().nullslast(), CompanyCandidate.id)
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    rows = [{"candidate": row[0], "company": row[1]} for row in (await session.execute(stmt)).all()]
    return templates.TemplateResponse(
        request,
        "candidates.html",
        {"rows": rows, "total": total, "page": page, "max_page": max_page, "q": clean_q},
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
            "report_checks": _report_checks(company, run, pages, forms, console, network),
        },
    )


def _enum_filter(value: str | None, enum_type: type[Enum]) -> Enum | None:
    if not value:
        return None
    try:
        return enum_type(value)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"неверный фильтр: {value}") from exc


def _score_filter(value: str | None) -> float | None:
    if not value:
        return None
    try:
        score = float(value)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"неверная оценка: {value}") from exc
    if not 0 <= score <= 100:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "оценка должна быть от 0 до 100")
    return score


def _bool_filter(value: str | None) -> bool | None:
    if not value:
        return None
    if value.lower() in ("true", "1", "yes"):
        return True
    if value.lower() in ("false", "0", "no"):
        return False
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"неверный boolean-фильтр: {value}")


def _report_checks(
    company: Company,
    run: ScanRun | None,
    pages: list[ScanPage],
    forms: list[ScanForm],
    console: list[ScanConsoleLog],
    network: list[ScanNetworkLog],
) -> list[dict[str, str]]:
    """Понятная оператору расшифровка диагностических этапов последнего run."""
    if run is None:
        return []
    https = run.https_info or {}
    systems = (run.analytics or {}).get("systems") or []
    failed_requests = [item for item in network if item.failed or (item.status or 0) >= 400]
    js_errors = [item for item in console if item.severity.value in ("HIGH", "CRITICAL")]
    mobile = run.mobile_issues or []
    checks = [
        {"name": "Открытие сайта", "status": "PASS" if run.pages_scanned else "FAIL", "detail": f"Просканировано страниц: {run.pages_scanned}/{run.pages_discovered}" if run.pages_scanned else (run.error_message or "Сайт не открылся")},
        {"name": "HTTPS", "status": "PASS" if https.get("https_available") else "WARN", "detail": "HTTPS доступен" if https.get("https_available") else (https.get("https_error") or "HTTPS не подтверждён")},
        {"name": "CMS", "status": "PASS" if run.cms_name and run.cms_name != "unknown" else "INFO", "detail": run.cms_name or "Не определена"},
        {"name": "Email", "status": "PASS" if company.email_addresses else "INFO", "detail": ", ".join(company.email_addresses or []) or "На просмотренных страницах не найден"},
        {"name": "Формы заявки", "status": "PASS" if forms else "INFO", "detail": f"Найдено форм: {len(forms)}" if forms else "Не найдены"},
        {"name": "Аналитика", "status": "PASS" if systems else "INFO", "detail": ", ".join(systems) if systems else "Системы аналитики не найдены"},
        {"name": "Ошибки JavaScript", "status": "WARN" if js_errors else "PASS", "detail": f"Значимых ошибок: {len(js_errors)}"},
        {"name": "Сетевые ошибки", "status": "WARN" if failed_requests else "PASS", "detail": f"Неуспешных запросов: {len(failed_requests)}"},
        {"name": "Атрибуция", "status": "WARN" if run.attribution_risk and "HIGH" in run.attribution_risk.value else "INFO", "detail": run.attribution_risk.value if run.attribution_risk else "Не проверена"},
        {"name": "Мобильная версия", "status": "WARN" if mobile else "PASS", "detail": f"Проблем: {len(mobile)}" if mobile else "Критичных проблем не найдено"},
    ]
    return checks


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
