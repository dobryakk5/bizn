"""FastAPI-приложение: API + минимальный интерфейс.

Полноценный UI — этап 5. Сейчас здесь ровно столько, сколько нужно, чтобы
глазами проверить результат скана.
"""
import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, status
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
from app.models import Company, ScanIssue, ScanPage, ScanRun
from app.api.scans import SEVERITY_ORDER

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
async def leads(request: Request, session: AsyncSession = Depends(get_session)) -> HTMLResponse:
    """Список лидов, сортировка по Lead Score DESC (ТЗ §36)."""
    stmt = select(Company).order_by(Company.lead_score.desc().nullslast(), Company.id).limit(200)
    rows = list((await session.execute(stmt)).scalars())
    return templates.TemplateResponse(request, "leads.html", {"companies": rows})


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
    if run is not None:
        pages = list(
            (await session.execute(select(ScanPage).where(ScanPage.scan_run_id == run.id).order_by(ScanPage.id))).scalars()
        )
        issues = sorted(
            (await session.execute(select(ScanIssue).where(ScanIssue.scan_run_id == run.id))).scalars(),
            key=lambda i: (SEVERITY_ORDER[i.severity], -i.confidence),
        )

    return templates.TemplateResponse(
        request,
        "company.html",
        {"company": company, "run": run, "pages": pages, "issues": issues},
    )
