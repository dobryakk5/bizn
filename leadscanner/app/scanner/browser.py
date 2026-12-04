"""Управление Chromium: пул, контексты, таймауты и запрет на отправку данных."""
import asyncio
import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from playwright.async_api import (
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Playwright,
    Response,
    async_playwright,
)

from app.config import settings
from app.scanner.urls import same_site

logger = logging.getLogger(__name__)

# Обычный Chromium UA. Bot не маскируем, anti-bot не обходим (ТЗ §52).
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DESKTOP_VIEWPORT = {"width": 1440, "height": 900}
MOBILE_VIEWPORT = {"width": 390, "height": 844}  # ТЗ §53

# Методы, которыми браузер может отправить данные на сайт компании.
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class SubmissionBlocked(Exception):
    """Сканер попытался отправить данные на сайт компании. Так быть не должно."""


@dataclass(slots=True)
class BlockedRequest:
    url: str
    method: str
    resource_type: str | None = None


# без slots: Playwright вешает служебный атрибут на объект-обработчик route
@dataclass
class ContextGuard:
    """Запрет реальной отправки заявок (ТЗ §7, §15, AC-7).

    Абортит любой изменяющий запрос к домену компании ещё до того, как он
    уйдёт в сеть. Это страховка на уровне сети: даже если детектор
    когда-нибудь ошибётся и кликнет по submit, обращение не создастся.
    """

    domain: str
    blocked: list[BlockedRequest] = field(default_factory=list)
    # (url, method) заблокированных запросов — по ним NetworkCollector
    # отличает свою страховку от настоящего сбоя сайта
    blocked_urls: set[tuple[str, str]] = field(default_factory=set)

    async def handle(self, route: Any, request: Any) -> None:
        if request.method.upper() in _WRITE_METHODS and same_site(request.url, self.domain):
            self.blocked.append(
                BlockedRequest(
                    url=request.url,
                    method=request.method.upper(),
                    resource_type=request.resource_type,
                )
            )
            self.blocked_urls.add((request.url, request.method.upper()))
            logger.warning(
                "blocked outbound write", extra={"url": request.url, "method": request.method}
            )
            await route.abort("blockedbyclient")
            return
        await route.continue_()


@dataclass(slots=True)
class NavigationResult:
    response: Response | None
    final_url: str
    duration_ms: int
    dom_content_loaded_ms: int | None
    load_event_ms: int | None
    error: str | None = None


class BrowserPool:
    """Один процесс Chromium на worker; контекст — на компанию."""

    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._launch_lock = asyncio.Lock()

    async def start(self) -> None:
        async with self._launch_lock:
            if self._browser is not None and self._browser.is_connected():
                return
            if self._playwright is None:
                self._playwright = await async_playwright().start()
            proxy = settings.proxy_config
            self._browser = await self._playwright.chromium.launch(
                headless=True,
                args=["--disable-dev-shm-usage", "--no-sandbox"],
                proxy=proxy,
            )
            logger.info(
                "chromium started",
                extra={"operation": "browser", "status": proxy["server"] if proxy else "direct"},
            )

    async def stop(self) -> None:
        try:
            if self._browser is not None:
                await close_browser_resource(self._browser)
        finally:
            self._browser = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
        logger.info("chromium stopped")

    @asynccontextmanager
    async def context(
        self,
        domain: str,
        *,
        mobile: bool = False,
        ignore_https_errors: bool = False,
    ) -> AsyncIterator[tuple[BrowserContext, ContextGuard]]:
        """Изолированный контекст под один домен.

        Отдельный контекст на компанию обязателен: иначе cookies и storage
        от предыдущего сайта испортят тест атрибуции (ТЗ §20).
        """
        if self._browser is None:
            raise RuntimeError("BrowserPool не запущен")

        if not self._browser.is_connected():
            await self.start()
        browser = self._browser
        assert browser is not None
        context = await browser.new_context(
            user_agent=USER_AGENT,
            viewport=MOBILE_VIEWPORT if mobile else DESKTOP_VIEWPORT,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            ignore_https_errors=ignore_https_errors,
            java_script_enabled=True,
        )
        context.set_default_timeout(settings.element_timeout)
        context.set_default_navigation_timeout(settings.navigation_timeout)

        guard = ContextGuard(domain=domain)
        try:
            await context.route("**/*", guard.handle)
            yield context, guard
        finally:
            await close_browser_resource(context)


async def navigate(page: Any, url: str, timeout: int | None = None) -> NavigationResult:
    """Переход с замером времени. Ошибка навигации не бросается наверх."""
    start = await _now_ms(page)
    response: Response | None = None
    error: str | None = None
    timeout_ms = timeout or settings.page_timeout
    navigation = asyncio.create_task(
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
    )
    try:
        # В норме Playwright сам прерывает page.goto по своему timeout. На
        # отдельных медленных/сломанных сайтах это ожидание может не
        # завершиться (например, после оборванного соединения). Внешний
        # asyncio-таймер не даёт такой вкладке навсегда занять слот воркера.
        done, _ = await asyncio.wait({navigation}, timeout=timeout_ms / 1000 + 2)
        if navigation not in done:
            # wait_for ждёт, пока отменяемая coroutine реально завершится.
            # Playwright иногда проглатывает отмену в сетевом слое, и тогда
            # этот wait_for сам зависает. Возвращаем управление сразу, а
            # результат отменённой задачи тихо забираем позднее.
            navigation.cancel()
            navigation.add_done_callback(_consume_task_result)
            error = f"Page.goto: outer timeout {timeout_ms}ms exceeded."
        else:
            response = navigation.result()
    except PlaywrightError as exc:
        error = _short_error(exc)
    except asyncio.CancelledError:
        navigation.cancel()
        navigation.add_done_callback(_consume_task_result)
        raise

    duration = max((await _now_ms(page)) - start, 0)
    try:
        timings = await asyncio.wait_for(navigation_timings(page), timeout=2)
    except TimeoutError:
        timings = {"domContentLoaded": None, "load": None}
    return NavigationResult(
        response=response,
        final_url=page.url,
        duration_ms=duration,
        dom_content_loaded_ms=timings.get("domContentLoaded"),
        load_event_ms=timings.get("load"),
        error=error,
    )


async def _now_ms(page: Any) -> int:
    import time

    return int(time.monotonic() * 1000)


async def navigation_timings(page: Any) -> dict[str, int | None]:
    """Замеры текущего документа из Navigation Timing."""
    script = """() => {
        const nav = performance.getEntriesByType('navigation')[0];
        if (!nav) return {domContentLoaded: null, load: null};
        return {
            domContentLoaded: Math.round(nav.domContentLoadedEventEnd) || null,
            load: Math.round(nav.loadEventEnd) || null,
            ttfb: Math.round(nav.responseStart) || null,
        };
    }"""
    try:
        return await page.evaluate(script)
    except PlaywrightError:
        return {"domContentLoaded": None, "load": None}


def _short_error(exc: BaseException) -> str:
    first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
    return first_line[:500]


async def close_browser_resource(resource: Any) -> None:
    """Ограничивает ожидание очистки после падения или таймаута браузера."""
    closing = asyncio.create_task(resource.close())
    try:
        done, _ = await asyncio.wait({closing}, timeout=2)
        if closing in done:
            closing.result()
        else:
            logger.warning("browser resource close timed out")
    except PlaywrightError as exc:
        logger.info("browser resource close failed", extra={"error": _short_error(exc)})
    finally:
        if not closing.done():
            closing.cancel()
        closing.add_done_callback(_consume_task_result)


def _consume_task_result(task: asyncio.Task[Any]) -> None:
    """Не даёт отменённой Playwright-задаче выдать warning после тайм-аута."""
    if task.cancelled():
        return
    try:
        task.exception()
    except (asyncio.CancelledError, Exception):
        return


def is_cert_error(message: str | None) -> bool:
    """Битый сертификат — это ERR_CERT_*, а не любая ошибка на https.

    ERR_SSL_PROTOCOL_ERROR и отказ в соединении означают, что сайт просто
    не отдаёт HTTPS: сертификат тут ни при чём.
    """
    if not message:
        return False
    lowered = message.lower()
    return "err_cert" in lowered or "err_bad_ssl" in lowered or "certificate" in lowered
