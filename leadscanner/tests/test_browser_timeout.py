"""Защита воркера от зависшей навигации Playwright."""
import asyncio

import pytest

from app.scanner.browser import navigate


class HangingPage:
    url = "https://example.test/"

    async def goto(self, *args, **kwargs):
        await asyncio.sleep(10)

    async def evaluate(self, script):
        return {}


@pytest.mark.asyncio
async def test_navigate_has_outer_timeout(monkeypatch) -> None:
    """Даже если Playwright игнорирует собственный timeout, слот освобождается."""
    from app.scanner import browser

    monkeypatch.setattr(browser.settings, "page_timeout", 10)
    result = await navigate(HangingPage(), "https://example.test/")

    assert result.response is None
    assert result.error == "Page.goto: outer timeout 10ms exceeded."


class CancellationIgnoringPage(HangingPage):
    async def goto(self, *args, **kwargs):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            # Модель зависшего вызова: отмена принята, но протокол продолжает
            # ждать сеть ещё долго.
            await asyncio.sleep(10)


@pytest.mark.asyncio
async def test_navigate_does_not_wait_for_ignored_cancellation(monkeypatch) -> None:
    from app.scanner import browser

    monkeypatch.setattr(browser.settings, "page_timeout", 10)
    result = await navigate(CancellationIgnoringPage(), "https://example.test/")

    assert result.error == "Page.goto: outer timeout 10ms exceeded."


async def test_context_relaunches_disconnected_browser() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from app.scanner.browser import BrowserPool

    context = Mock(route=AsyncMock(), close=AsyncMock())
    relaunched = Mock(is_connected=Mock(return_value=True), new_context=AsyncMock(return_value=context))
    launch = AsyncMock(return_value=relaunched)
    pool = BrowserPool()
    pool._browser = Mock(is_connected=Mock(return_value=False))
    pool._playwright = SimpleNamespace(chromium=SimpleNamespace(launch=launch), stop=AsyncMock())

    async with pool.context("example.test") as (opened, _):
        assert opened is context
    async with pool.context("example.test"):
        pass

    launch.assert_awaited_once()
    assert context.close.await_count == 2
