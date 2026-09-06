"""Очередь сканирования на PostgreSQL. Redis в MVP не нужен (ТЗ §48)."""
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import SCANNER_VERSION, settings
from app.models import Company, ScanRun, ScanStatus

logger = logging.getLogger(__name__)


async def enqueue(session: AsyncSession, company_ids: list[int]) -> list[ScanRun]:
    """Ставит компании в очередь. Новый run, старые не трогаются (ТЗ §7)."""
    requested_ids = list(dict.fromkeys(company_ids))
    if not requested_ids:
        return []
    existing_ids = set(
        (
            await session.execute(
                select(Company.id).where(Company.id.in_(requested_ids))
            )
        ).scalars()
    )
    active_ids = set(
        (
            await session.execute(
                select(ScanRun.company_id).where(
                    ScanRun.company_id.in_(requested_ids),
                    ScanRun.status.in_((ScanStatus.PENDING, ScanStatus.RUNNING)),
                )
            )
        ).scalars()
    )
    runs: list[ScanRun] = []
    queued_ids: list[int] = []
    for company_id in requested_ids:
        if company_id not in existing_ids or company_id in active_ids:
            continue
        run = ScanRun(
            company_id=company_id,
            status=ScanStatus.PENDING,
            scanner_version=SCANNER_VERSION,
        )
        session.add(run)
        runs.append(run)
        queued_ids.append(company_id)

    if runs:
        await session.flush()
        await session.execute(
            update(Company)
            .where(Company.id.in_(queued_ids))
            .values(scan_status=ScanStatus.PENDING)
        )
    return runs


async def enqueue_pending(session: AsyncSession) -> list[ScanRun]:
    """Все компании, которые ещё ни разу не сканировались (ТЗ §47)."""
    stmt = select(Company.id).where(Company.scan_status.is_(None))
    company_ids = list((await session.execute(stmt)).scalars())
    return await enqueue(session, company_ids)


async def enqueue_pending_cohort(session: AsyncSession, cohort: str) -> list[ScanRun]:
    """Все ещё не сканированные компании одного cohort."""
    stmt = select(Company.id).where(Company.scan_status.is_(None), Company.cohort == cohort)
    company_ids = list((await session.execute(stmt)).scalars())
    return await enqueue(session, company_ids)


async def claim_next(session: AsyncSession) -> ScanRun | None:
    """Забирает следующую задачу.

    SKIP LOCKED позволяет запускать несколько worker'ов, не мешая друг другу.
    """
    stmt = (
        select(ScanRun)
        .where(ScanRun.status == ScanStatus.PENDING)
        .order_by(ScanRun.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    run = (await session.execute(stmt)).scalar_one_or_none()
    if run is None:
        return None

    run.status = ScanStatus.RUNNING
    run.started_at = datetime.now(UTC)
    await session.execute(
        update(Company).where(Company.id == run.company_id).values(scan_status=ScanStatus.RUNNING)
    )
    await session.commit()
    return run


async def try_lock_domain(session: AsyncSession, domain: str) -> bool:
    """Один scan на домен одновременно (ТЗ §51).

    Advisory lock живёт до конца сессии, поэтому лок берётся в отдельной
    сессии на всё время скана.
    """
    stmt = text("SELECT pg_try_advisory_lock(hashtext(:key))")
    return bool((await session.execute(stmt, {"key": f"leadscanner:{domain}"})).scalar())


async def unlock_domain(session: AsyncSession, domain: str) -> None:
    stmt = text("SELECT pg_advisory_unlock(hashtext(:key))")
    await session.execute(stmt, {"key": f"leadscanner:{domain}"})


async def requeue_stale(session: AsyncSession) -> int:
    """Возвращает в очередь run'ы, зависшие после падения worker'а.

    Порог — тройной таймаут домена: столько один сайт не может сканироваться
    ни при каких обстоятельствах.
    """
    threshold = datetime.now(UTC) - timedelta(milliseconds=settings.domain_timeout * 3)
    stmt = (
        update(ScanRun)
        .where(ScanRun.status == ScanStatus.RUNNING, ScanRun.started_at < threshold)
        .values(status=ScanStatus.PENDING, started_at=None)
        .returning(ScanRun.id)
    )
    stale = list((await session.execute(stmt)).scalars())
    await session.commit()
    if stale:
        logger.warning("requeued stale runs", extra={"count": len(stale), "ids": stale})
    return len(stale)


async def queue_depth(session: AsyncSession) -> dict[str, int]:
    stmt = select(ScanRun.status, func.count()).group_by(ScanRun.status)
    return {status.value: count for status, count in (await session.execute(stmt)).all()}
