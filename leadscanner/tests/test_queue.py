"""Очередь сканирования на PostgreSQL (ТЗ §48, §51)."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import Company, ScanRun, ScanStatus
from app.workers import queue


async def _company(session, domain: str = "a.ru") -> Company:
    company = Company(company_name="ООО Тест", url=f"https://{domain}", domain=domain)
    session.add(company)
    await session.commit()
    return company


async def test_enqueue_and_claim(session) -> None:
    company = await _company(session)
    await queue.enqueue(session, [company.id])
    await session.commit()

    run = await queue.claim_next(session)

    assert run is not None
    assert run.status is ScanStatus.RUNNING
    assert run.started_at is not None
    assert await queue.claim_next(session) is None, "задача выдана дважды"


async def test_enqueue_skips_company_with_active_scan(session) -> None:
    company = await _company(session)
    first = await queue.enqueue(session, [company.id])
    await session.commit()

    repeated = await queue.enqueue(session, [company.id, company.id])

    assert len(first) == 1
    assert repeated == []


async def test_repeat_scan_keeps_history(session) -> None:
    """AC-14: повторный скан не уничтожает предыдущий (ТЗ §7)."""
    company = await _company(session)
    await queue.enqueue(session, [company.id])
    await session.commit()
    first = await queue.claim_next(session)
    first.status = ScanStatus.COMPLETED
    await session.commit()

    await queue.enqueue(session, [company.id])
    await session.commit()
    second = await queue.claim_next(session)

    runs = list(
        (await session.execute(select(ScanRun).where(ScanRun.company_id == company.id))).scalars()
    )
    assert len(runs) == 2
    assert first.id != second.id
    assert first.status is ScanStatus.COMPLETED


async def test_enqueue_pending_takes_only_unscanned(session) -> None:
    fresh = await _company(session, "fresh.ru")
    done = await _company(session, "done.ru")
    done.scan_status = ScanStatus.COMPLETED
    await session.commit()

    runs = await queue.enqueue_pending(session)
    await session.commit()

    assert [run.company_id for run in runs] == [fresh.id]


async def test_requeue_stale_runs(session) -> None:
    """Падение worker'а не должно оставлять задачи навсегда в RUNNING."""
    company = await _company(session)
    await queue.enqueue(session, [company.id])
    await session.commit()
    run = await queue.claim_next(session)
    run.started_at = datetime.now(UTC) - timedelta(hours=2)
    await session.commit()

    assert await queue.requeue_stale(session) == 1
    await session.refresh(run)
    assert run.status is ScanStatus.PENDING


async def test_domain_lock_is_exclusive(session) -> None:
    """Один scan на домен одновременно (ТЗ §51)."""
    from app.db import SessionLocal

    assert await queue.try_lock_domain(session, "a.ru")
    async with SessionLocal() as other:
        assert not await queue.try_lock_domain(other, "a.ru")
        assert await queue.try_lock_domain(other, "b.ru")
        await queue.unlock_domain(other, "b.ru")
    await queue.unlock_domain(session, "a.ru")
