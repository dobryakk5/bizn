"""Очередь сканирования на PostgreSQL (ТЗ §48, §51)."""
import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db import SessionLocal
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
    assert run.started_at is None
    await session.refresh(company)
    assert company.scan_status is ScanStatus.PENDING


async def test_domain_lock_is_exclusive(session) -> None:
    """Один scan на домен одновременно (ТЗ §51)."""
    assert await queue.try_lock_domain(session, "a.ru")
    async with SessionLocal() as other:
        assert not await queue.try_lock_domain(other, "a.ru")
        assert await queue.try_lock_domain(other, "b.ru")
        await queue.unlock_domain(other, "b.ru")
    await queue.unlock_domain(session, "a.ru")


async def test_enqueue_stale_rescans_old_and_failed_only(session) -> None:
    fresh = await _company(session, "fresh.ru")
    old = await _company(session, "old.ru")
    failed = await _company(session, "failed.ru")
    now = datetime.now(UTC)
    fresh.last_scan_at, fresh.scan_status = now - timedelta(days=1), ScanStatus.COMPLETED
    old.last_scan_at, old.scan_status = now - timedelta(days=40), ScanStatus.COMPLETED
    failed.last_scan_at, failed.scan_status = now - timedelta(days=1), ScanStatus.FAILED
    await session.commit()

    runs = await queue.enqueue_stale(session, 30)
    await session.commit()

    assert sorted(run.company_id for run in runs) == sorted([old.id, failed.id])


async def test_queued_at_is_set_per_run(session) -> None:
    """DEFAULT now(), а не момент создания таблицы."""
    company = await _company(session)
    await queue.enqueue(session, [company.id])
    await session.commit()

    run = (await session.execute(select(ScanRun))).scalar_one()
    await session.refresh(run)
    assert abs((datetime.now(UTC) - run.queued_at).total_seconds()) < 60

async def test_concurrent_enqueue_creates_only_one_active_run(session) -> None:
    company = await _company(session)
    first = await queue.enqueue(session, [company.id])
    second_started = asyncio.Event()

    async def enqueue_again():
        async with SessionLocal() as other:
            second_started.set()
            result = await queue.enqueue(other, [company.id])
            await other.commit()
            return result

    concurrent = asyncio.create_task(enqueue_again())
    await second_started.wait()
    await session.commit()
    assert await asyncio.wait_for(concurrent, timeout=5) == []
    assert (await queue.existing_run(session, company.id)).id == first[0].id


async def test_stale_attempt_cannot_finish_the_reclaimed_run(session) -> None:
    company = await _company(session)
    await queue.enqueue(session, [company.id])
    await session.commit()
    first = await queue.claim_next(session)
    original_attempt = first.attempt
    first.started_at = datetime.now(UTC) - timedelta(hours=2)
    await session.commit()

    assert await queue.requeue_stale(session) == 1
    second = await queue.claim_next(session)
    assert second.id == first.id
    assert second.attempt == original_attempt + 1
    assert await queue.lock_attempt(session, second.id, original_attempt) is None
    await queue.release_attempt(session, second.id, original_attempt, "stale failure")
    await session.refresh(second)
    assert second.status is ScanStatus.RUNNING
    assert second.error_message is None

    await queue.release_attempt(session, second.id, second.attempt, "browser disconnected")
    await session.refresh(company)
    assert second.status is company.scan_status is ScanStatus.FAILED
    assert second.finished_at == company.last_scan_at
    assert second.error_message == "browser disconnected"
