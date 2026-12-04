"""Очередь сканирования на PostgreSQL. Redis в MVP не нужен (ТЗ §48)."""
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import cast, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import SCANNER_VERSION, settings
from app.models import Company, ScanRun, ScanStatus
from app.models.scan import ACTIVE_SCAN_PREDICATE

logger = logging.getLogger(__name__)


async def enqueue(session: AsyncSession, company_ids: list[int]) -> list[ScanRun]:
    """Ставит компании в очередь. Новый run, старые не трогаются (ТЗ §7)."""
    requested_ids = list(dict.fromkeys(company_ids))
    if not requested_ids:
        return []
    companies = (
        select(
            Company.id,
            cast(literal(ScanStatus.PENDING.name), ScanRun.status.type),
            literal(SCANNER_VERSION),
        )
        .where(Company.id.in_(requested_ids), Company.url.is_not(None), Company.domain.is_not(None))
        .order_by(Company.id)
    )
    stmt = (
        insert(ScanRun)
        .from_select(("company_id", "status", "scanner_version"), companies)
        .on_conflict_do_nothing(
            index_elements=[ScanRun.company_id], index_where=ACTIVE_SCAN_PREDICATE
        )
        .returning(ScanRun)
    )
    inserted = {run.company_id: run for run in (await session.scalars(stmt)).all()}
    if inserted:
        await session.execute(
            update(Company)
            .where(Company.id.in_(inserted))
            .values(scan_status=ScanStatus.PENDING)
        )
    return [inserted[company_id] for company_id in requested_ids if company_id in inserted]


async def existing_run(session: AsyncSession, company_id: int) -> ScanRun | None:
    # Между INSERT и SELECT активный скан мог успеть завершиться.
    stmt = (
        select(ScanRun)
        .where(ScanRun.company_id == company_id)
        .order_by(ScanRun.status.in_((ScanStatus.PENDING, ScanStatus.RUNNING)).desc(), ScanRun.id.desc())
        .limit(1)
    )
    return await session.scalar(stmt)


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


async def enqueue_stale(session: AsyncSession, days: int) -> list[ScanRun]:
    """Перескан: последний скан старше N дней, упал или не запускался вовсе."""
    threshold = datetime.now(UTC) - timedelta(days=days)
    stmt = select(Company.id).where(
        or_(
            Company.last_scan_at.is_(None),
            Company.last_scan_at < threshold,
            Company.scan_status.in_((ScanStatus.FAILED, ScanStatus.BLOCKED)),
        )
    )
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
    run.attempt += 1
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
    """Возвращает просроченные попытки и синхронизирует карточки компаний."""
    threshold = datetime.now(UTC) - timedelta(milliseconds=settings.domain_timeout * 3)
    stale_ids = (
        select(ScanRun.id)
        .where(ScanRun.status == ScanStatus.RUNNING, ScanRun.started_at < threshold)
        .with_for_update(skip_locked=True)
        .cte()
    )
    stmt = (
        update(ScanRun)
        .where(ScanRun.id.in_(select(stale_ids.c.id)))
        .values(status=ScanStatus.PENDING, started_at=None)
        .returning(ScanRun.id, ScanRun.company_id)
    )
    stale = (await session.execute(stmt)).all()
    if stale:
        await session.execute(
            update(Company)
            .where(Company.id.in_([row.company_id for row in stale]))
            .values(scan_status=ScanStatus.PENDING)
        )
    await session.commit()
    if stale:
        logger.warning("requeued stale runs", extra={"count": len(stale), "ids": [row.id for row in stale]})
    return len(stale)


async def lock_attempt(session: AsyncSession, run_id: int, attempt: int) -> ScanRun | None:
    """Блокирует запись, пока текущая попытка сохраняет результат."""
    stmt = (
        select(ScanRun)
        .where(ScanRun.id == run_id, ScanRun.status == ScanStatus.RUNNING, ScanRun.attempt == attempt)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return await session.scalar(stmt)


async def release_attempt(
    session: AsyncSession, run_id: int, attempt: int, error: str | None = None
) -> None:
    run = await lock_attempt(session, run_id, attempt)
    if run is None:
        return

    company_values = {}
    if error is None:
        run.status = ScanStatus.PENDING
        run.started_at = None
    else:
        run.status = ScanStatus.FAILED
        run.finished_at = datetime.now(UTC)
        run.error_message = error
        company_values["last_scan_at"] = run.finished_at
    await session.execute(
        update(Company).where(Company.id == run.company_id)
        .values(scan_status=run.status, **company_values)
    )
    await session.commit()


async def queue_depth(session: AsyncSession) -> dict[str, int]:
    stmt = select(ScanRun.status, func.count()).group_by(ScanRun.status)
    return {status.value: count for status, count in (await session.execute(stmt)).all()}
