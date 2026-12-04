"""Общий бюджет и ошибки браузера на разных этапах скана."""
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

from playwright.async_api import Error as PlaywrightError

from app.models import ScanStatus
from app.scanner import runner
from app.scanner.types import PageResult


async def _scan(pool=None):
    return await runner.scan_company(pool, company_id=1, scan_id=1, url="https://example.test/")


async def test_early_browser_failure_reports_original_error(monkeypatch) -> None:
    probe = AsyncMock(side_effect=PlaywrightError("browser disconnected"))
    monkeypatch.setattr(runner, "_check_https", probe)

    result = await _scan()
    assert result.status is ScanStatus.FAILED
    assert result.domain == "example.test"
    assert result.error_message == "Error: browser disconnected"


async def test_domain_budget_includes_https_probe(monkeypatch) -> None:
    monkeypatch.setattr(runner.settings, "domain_timeout", 100)

    async def slow_probe(*args):
        await asyncio.sleep(10)

    monkeypatch.setattr(runner, "_check_https", slow_probe)
    result = await asyncio.wait_for(_scan(), timeout=1)
    assert result.status is ScanStatus.FAILED
    assert "лимит времени" in result.error_message


async def test_domain_budget_preserves_completed_pages(monkeypatch) -> None:
    monkeypatch.setattr(runner.settings, "domain_timeout", 100)
    monkeypatch.setattr(runner, "_check_https", AsyncMock(return_value={}))

    async def crawl_until_cancelled(self, *, outcome, **kwargs):
        outcome.pages.append(PageResult(url="https://example.test/", http_status=200))
        outcome.discovered = 2
        await asyncio.sleep(10)

    monkeypatch.setattr(runner.Crawler, "run", crawl_until_cancelled)

    @asynccontextmanager
    async def context(*args, **kwargs):
        yield None, SimpleNamespace(blocked_urls=set())

    result = await asyncio.wait_for(_scan(SimpleNamespace(context=context)), timeout=1)
    assert result.status is ScanStatus.PARTIAL
    assert result.pages_scanned == 1
    assert result.pages_discovered == 2
    assert result.problem_score is not None
    assert "лимит времени" in result.error_message


async def test_domain_budget_includes_attribution(monkeypatch) -> None:
    monkeypatch.setattr(runner.settings, "domain_timeout", 100)
    monkeypatch.setattr(runner, "_check_https", AsyncMock(return_value={}))

    async def completed_crawl(self, *, outcome, **kwargs):
        outcome.pages.append(PageResult(url="https://example.test/", http_status=200))

    async def stalled_attribution(*args):
        await asyncio.sleep(10)

    monkeypatch.setattr(runner.Crawler, "run", completed_crawl)
    monkeypatch.setattr(runner.attribution_module, "run", stalled_attribution)
    mobile = AsyncMock()
    monkeypatch.setattr(runner.mobile_module, "inspect", mobile)

    @asynccontextmanager
    async def context(*args, **kwargs):
        yield None, SimpleNamespace(blocked_urls=set(), blocked=[])

    result = await asyncio.wait_for(_scan(SimpleNamespace(context=context)), timeout=1)
    assert result.status is ScanStatus.PARTIAL
    assert result.pages_scanned == 1
    assert "лимит времени" in result.error_message
    mobile.assert_not_awaited()
