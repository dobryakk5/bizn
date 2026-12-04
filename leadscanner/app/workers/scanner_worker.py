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
from app.models import Company
from app.persistence import save_scan_result
from app.scanner.browser import BrowserPool
from app.scanner.runner import scan_company
from app.scanner.urls import extract_domain
from app.workers import queue

logger = logging.getLogger(__name__)
REQUEUE_INTERVAL_SECONDS = 5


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
        next_requeue = 0.0
        try:
            await self.pool.start()
            while not self._stopping.is_set():
                if time.monotonic() >= next_requeue:
                    async with SessionLocal() as session:
                        await queue.requeue_stale(session)
                    next_requeue = time.monotonic() + REQUEUE_INTERVAL_SECONDS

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
                    self._process(run.id, run.attempt, company.id, company.url, value_score)
                )
                self._in_flight.add(task)
                task.add_done_callback(self._in_flight.discard)
        finally:
            if self._in_flight:
                logger.info("waiting for in-flight scans", extra={"count": len(self._in_flight)})
                await asyncio.gather(*self._in_flight, return_exceptions=True)
            try:
                await self.pool.stop()
            finally:
                await engine.dispose()
            logger.info("worker stopped", extra={"operation": "shutdown"})

    def stop(self) -> None:
        self._stopping.set()

    async def _wait(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stopping.wait(), timeout=seconds)

    async def _process(
        self, run_id: int, attempt: int, company_id: int, url: str, company_value_score: float | None
    ) -> None:
        started = time.monotonic()
        domain = None

        try:
            domain = extract_domain(url)
            async with self._semaphore, SessionLocal() as lock_session:
                if not await queue.try_lock_domain(lock_session, domain):
                    logger.info("domain busy, requeued", extra={"domain": domain, "scan_id": run_id})
                    async with SessionLocal() as session:
                        await queue.release_attempt(session, run_id, attempt)
                    return

                try:
                    result = await scan_company(
                        self.pool,
                        company_id=company_id,
                        scan_id=run_id,
                        attempt=attempt,
                        url=url,
                        company_value_score=company_value_score,
                    )
                    async with SessionLocal() as session:
                        run = await queue.lock_attempt(session, run_id, attempt)
                        if run is None:
                            logger.info("ignoring obsolete scan attempt", extra={"scan_id": run_id})
                            return
                        await save_scan_result(session, run, result)
                finally:
                    try:
                        await queue.unlock_domain(lock_session, domain)
                    except (Exception, asyncio.CancelledError):
                        await lock_session.invalidate()
                        raise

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
            async with SessionLocal() as session:
                await queue.release_attempt(session, run_id, attempt, f"{type(exc).__name__}: {exc}"[:500])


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
