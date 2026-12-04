"""Worker конвейера: поиск сайтов, черновики писем, отправка, разбор ответов.

Отдельный процесс от scanner_worker: здесь нет Chromium, только HTTP и почта.
"""
import asyncio
import contextlib
import logging
import signal
from collections.abc import Awaitable, Callable

from app.config import settings
from app.db import SessionLocal, engine
from app.logging_config import setup_logging
from app.outreach import service
from app.outreach.resolver import CandidateInfo, ResolveOutcome, SiteResolver, build_client
from app.outreach.search import build_provider
from app.outreach.sender import check_replies, send_digest, send_due

logger = logging.getLogger(__name__)


class OutreachWorker:
    def __init__(self) -> None:
        self._stopping = asyncio.Event()

    def stop(self) -> None:
        self._stopping.set()

    async def _wait(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stopping.wait(), timeout=seconds)

    async def run(self) -> None:
        setup_logging(settings.log_level)
        # httpx пишет каждый запрос в INFO — сотни строк на батч кандидатов
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logger.info("outreach worker starting", extra={"operation": "startup"})
        async with SessionLocal() as session:
            await service.requeue_stale_resolutions(session)
        try:
            await asyncio.gather(
                self._resolve_loop(),
                # черновики и подача — в одном цикле: два параллельных
                # generate_drafts гоняются за одними и теми же компаниями
                self._periodic("feed", settings.outreach_draft_interval, self._feed_once),
                self._periodic("digest", 300.0, self._digest_once),
                self._periodic("send", 30.0, self._send_once),
                self._periodic("replies", settings.outreach_reply_check_interval, self._replies_once),
            )
        finally:
            await engine.dispose()
            logger.info("outreach worker stopped", extra={"operation": "shutdown"})

    async def _resolve_loop(self) -> None:
        async with build_client() as client:
            resolver = SiteResolver(client, build_provider(client))
            while not self._stopping.is_set():
                try:
                    async with SessionLocal() as session:
                        batch = await service.claim_resolution(session, settings.resolver_concurrency)
                        items = [(c.id, CandidateInfo(c.inn, c.company_name, c.region)) for c in batch]
                    if not items:
                        await self._wait(settings.worker_poll_interval * 5)
                        continue
                    await asyncio.gather(*(self._resolve_one(resolver, cid, info) for cid, info in items))
                except Exception:  # noqa: BLE001 — цикл не должен умирать из-за одной ошибки БД
                    logger.exception("resolve loop error")
                    await self._wait(30)

    async def _resolve_one(self, resolver: SiteResolver, candidate_id: int, info: CandidateInfo) -> None:
        try:
            outcome = await asyncio.wait_for(resolver.resolve(info), timeout=180)
        except Exception as exc:  # noqa: BLE001 — один кандидат не роняет батч
            logger.warning("resolve failed", extra={"candidate_id": candidate_id, "error": str(exc)[:200]})
            outcome = ResolveOutcome(None, 0.0, {"error": f"{exc.__class__.__name__}: {str(exc)[:300]}"})
        async with SessionLocal() as session:
            status = await service.save_resolution(session, candidate_id, outcome)
        logger.info(
            "candidate resolved",
            extra={"candidate_id": candidate_id, "status": status.value, "url": outcome.url, "confidence": outcome.confidence},
        )

    async def _periodic(self, name: str, interval: float, action: Callable[[], Awaitable[None]]) -> None:
        while not self._stopping.is_set():
            try:
                await action()
            except Exception:  # noqa: BLE001
                logger.exception("outreach loop error", extra={"operation": name})
            await self._wait(interval)

    async def _feed_once(self) -> None:
        async with SessionLocal() as session:
            # сначала черновики по уже готовым сканам — иначе цель дня
            # недосчитается и в очередь уйдёт лишняя порция
            created = await service.generate_drafts(session) if settings.outreach_auto_drafts else 0
            status = await service.daily_feed(session)
        if created:
            logger.info("outreach drafts created", extra={"count": created})
        if status.enqueued:
            logger.info(
                "daily feed enqueued candidates",
                extra={"count": status.enqueued, "drafts_today": status.drafts_today, "candidates_today": status.candidates_today},
            )

    async def _digest_once(self) -> None:
        async with SessionLocal() as session:
            if await send_digest(session):
                logger.info("outreach digest sent", extra={"to": settings.outreach_digest_to})

    async def _send_once(self) -> None:
        async with SessionLocal() as session:
            await send_due(session)

    async def _replies_once(self) -> None:
        async with SessionLocal() as session:
            handled = await check_replies(session)
        if handled:
            logger.info("outreach replies processed", extra={"count": handled})


def main() -> None:
    worker = OutreachWorker()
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
