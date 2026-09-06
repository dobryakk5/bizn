"""Worker сканирования. Отдельный процесс: сканы нельзя делать в HTTP-запросе (ТЗ §48)."""
import asyncio
import contextlib
import logging
import signal
import time

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal, engine
from app.logging_config import setup_logging
from app.models import Company, ScanRun, ScanStatus
from app.persistence import save_scan_result
from app.scanner.browser import BrowserPool
from app.scanner.runner import scan_company
from app.scanner.urls import extract_domain
from app.workers import queue

logger = logging.getLogger(__name__)


class ScannerWorker:
    def __init__(self, concurrency: int | None = None) -> None:
        self.concurrency = concurrency or settings.scanner_concurrency
        self.pool = BrowserPool()
        self._semaphore = asyncio.Semaphore(self.concurrency)
        self._stopping = asyncio.Event()
        self._in_flight: set[asyncio.Task[None]] = set()

    async def run(self) -> None:
        setup_logging(settings.log_level)
        logger.info("worker starting", extra={"operation": "startup", "count": self.concurrency})
        await self.pool.start()
        async with SessionLocal() as session:
            await queue.requeue_stale(session)

        try:
            while not self._stopping.is_set():
                if len(self._in_flight) >= self.concurrency:
                    await asyncio.sleep(0.2)
                    continue

                async with SessionLocal() as session:
                    run = await queue.claim_next(session)
                    company = (
                        await session.execute(select(Company).where(Company.id == run.company_id))
                    ).scalar_one() if run else None

                if run is None or company is None:
                    await self._wait(settings.worker_poll_interval)
                    continue

                value_score = (
                    float(company.company_value_score)
                    if company.company_value_score is not None
                    else None
                )
                task = asyncio.create_task(
                    self._process(run.id, company.id, company.url, value_score)
                )
                self._in_flight.add(task)
                task.add_done_callback(self._in_flight.discard)
        finally:
            if self._in_flight:
                logger.info("waiting for in-flight scans", extra={"count": len(self._in_flight)})
                await asyncio.gather(*self._in_flight, return_exceptions=True)
            await self.pool.stop()
            await engine.dispose()
            logger.info("worker stopped", extra={"operation": "shutdown"})

    def stop(self) -> None:
        self._stopping.set()

    async def _wait(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stopping.wait(), timeout=seconds)

    async def _process(
        self, run_id: int, company_id: int, url: str, company_value_score: float | None
    ) -> None:
        domain = extract_domain(url)
        started = time.monotonic()

        async with self._semaphore, SessionLocal() as lock_session:
            # лок держим на отдельной сессии всё время скана (ТЗ §51)
            if not await queue.try_lock_domain(lock_session, domain):
                logger.info("domain busy, requeued", extra={"domain": domain, "scan_id": run_id})
                await self._release(run_id, ScanStatus.PENDING)
                return
            try:
                result = await scan_company(
                    self.pool,
                    company_id=company_id,
                    scan_id=run_id,
                    url=url,
                    company_value_score=company_value_score,
                )
                async with SessionLocal() as session:
                    run = (
                        await session.execute(select(ScanRun).where(ScanRun.id == run_id))
                    ).scalar_one()
                    await save_scan_result(session, run, result)

                logger.info(
                    "scan finished",
                    extra={
                        "scan_id": run_id,
                        "company_id": company_id,
                        "domain": domain,
                        "status": result.status.value,
                        "duration_ms": int((time.monotonic() - started) * 1000),
                        "count": result.pages_scanned,
                    },
                )
            except Exception as exc:  # noqa: BLE001 — один сайт не должен ронять worker
                logger.exception("scan failed", extra={"scan_id": run_id, "domain": domain})
                await self._release(run_id, ScanStatus.FAILED, str(exc)[:500])
            finally:
                await queue.unlock_domain(lock_session, domain)

    async def _release(self, run_id: int, status: ScanStatus, error: str | None = None) -> None:
        async with SessionLocal() as session:
            run = (await session.execute(select(ScanRun).where(ScanRun.id == run_id))).scalar_one()
            run.status = status
            if error:
                run.error_message = error
            await session.commit()


def main() -> None:
    worker = ScannerWorker()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop)
    try:
        loop.run_until_complete(worker.run())
    finally:
        loop.close()


if __name__ == "__main__":
    main()
