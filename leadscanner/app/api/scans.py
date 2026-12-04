"""Endpoints по сканам (ТЗ §46-47)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import ScanConsoleLog, ScanForm, ScanIssue, ScanNetworkLog, ScanPage, ScanRun
from app.models.base import Severity
from app.schemas import (
    BatchScanRequest,
    BatchScanResponse,
    ScanConsoleLogOut,
    ScanFormOut,
    ScanIssueOut,
    ScanNetworkLogOut,
    ScanPageOut,
    ScanRunOut,
)
from app.workers import queue

router = APIRouter(prefix="/api/scans", tags=["scans"])

# порядок вывода проблем в карточке: сначала самое серьёзное (ТЗ §39)
SEVERITY_ORDER = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
    Severity.INFO: 4,
}


@router.post("/batch", response_model=BatchScanResponse, status_code=status.HTTP_202_ACCEPTED)
async def batch_scan(
    payload: BatchScanRequest, session: AsyncSession = Depends(get_session)
) -> BatchScanResponse:
    targets = sum(bool(value) for value in (payload.all_pending, payload.company_ids, payload.cohort))
    targets += payload.rescan_older_than_days is not None
    if targets != 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "укажите ровно один способ выбора компаний")
    if payload.rescan_older_than_days is not None:
        runs = await queue.enqueue_stale(session, payload.rescan_older_than_days)
    elif payload.all_pending:
        runs = await queue.enqueue_pending(session)
    elif payload.company_ids:
        runs = await queue.enqueue(session, payload.company_ids)
    elif payload.cohort:
        runs = await queue.enqueue_pending_cohort(session, payload.cohort)
    else:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "укажите company_ids или all_pending=true"
        )
    await session.commit()
    return BatchScanResponse(queued=len(runs), scan_run_ids=[run.id for run in runs])


@router.get("/queue", response_model=dict[str, int])
async def queue_status(session: AsyncSession = Depends(get_session)) -> dict[str, int]:
    return await queue.queue_depth(session)


@router.get("/{scan_id}", response_model=ScanRunOut)
async def get_scan(scan_id: int, session: AsyncSession = Depends(get_session)) -> ScanRun:
    run = await session.get(ScanRun, scan_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "скан не найден")
    return run


@router.get("/{scan_id}/pages", response_model=list[ScanPageOut])
async def get_scan_pages(
    scan_id: int, session: AsyncSession = Depends(get_session)
) -> list[ScanPage]:
    await _require_scan(scan_id, session)
    stmt = select(ScanPage).where(ScanPage.scan_run_id == scan_id).order_by(ScanPage.id)
    return list((await session.execute(stmt)).scalars())


async def _require_scan(scan_id: int, session: AsyncSession) -> None:
    if await session.get(ScanRun, scan_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "скан не найден")


@router.get("/{scan_id}/issues", response_model=list[ScanIssueOut])
async def get_scan_issues(
    scan_id: int, session: AsyncSession = Depends(get_session)
) -> list[ScanIssue]:
    await _require_scan(scan_id, session)
    stmt = select(ScanIssue).where(ScanIssue.scan_run_id == scan_id)
    issues = list((await session.execute(stmt)).scalars())
    return sorted(issues, key=lambda i: (SEVERITY_ORDER[i.severity], -i.confidence))


@router.get("/{scan_id}/console", response_model=list[ScanConsoleLogOut])
async def get_scan_console(scan_id: int, session: AsyncSession = Depends(get_session)) -> list[ScanConsoleLog]:
    await _require_scan(scan_id, session)
    stmt = select(ScanConsoleLog).where(ScanConsoleLog.scan_run_id == scan_id).order_by(ScanConsoleLog.id)
    return list((await session.execute(stmt)).scalars())


@router.get("/{scan_id}/network", response_model=list[ScanNetworkLogOut])
async def get_scan_network(scan_id: int, session: AsyncSession = Depends(get_session)) -> list[ScanNetworkLog]:
    await _require_scan(scan_id, session)
    stmt = select(ScanNetworkLog).where(ScanNetworkLog.scan_run_id == scan_id).order_by(ScanNetworkLog.id)
    return list((await session.execute(stmt)).scalars())


@router.get("/{scan_id}/forms", response_model=list[ScanFormOut])
async def get_scan_forms(scan_id: int, session: AsyncSession = Depends(get_session)) -> list[ScanForm]:
    await _require_scan(scan_id, session)
    stmt = select(ScanForm).where(ScanForm.scan_run_id == scan_id).order_by(ScanForm.id)
    return list((await session.execute(stmt)).scalars())
