"""Обход фикстур-сайта настоящим Chromium."""
from app.config import settings
from app.models.base import PageType, ScanStatus
from app.scanner.crawler import Crawler
from app.scanner.runner import scan_company
from app.scanner.urls import extract_domain


async def test_crawler_follows_catalog_chain(browser_pool, fixture_site) -> None:
    """Главная -> каталог -> категория -> карточка товара (ТЗ §8)."""
    domain = extract_domain(fixture_site.base_url)
    async with browser_pool.context(domain) as (context, _):
        outcome = await Crawler(context, domain, f"{fixture_site.base_url}/").run()

    types = [page.page_type for page in outcome.pages]
    assert types[0] is PageType.HOME
    for expected in (PageType.CATALOG, PageType.CATEGORY, PageType.PRODUCT, PageType.CONTACTS):
        assert expected in types, f"не найдена страница типа {expected.value}"

    urls = " ".join(page.url for page in outcome.pages)
    assert "/news/" not in urls, "новости съедают бюджет страниц"
    assert ".pdf" not in urls
    assert len(outcome.pages) <= settings.scanner_max_pages


async def test_scan_never_submits_forms(browser_pool, fixture_site) -> None:
    """AC-7: сканер не отправляет заявки (ТЗ §7, §15)."""
    before = len(fixture_site.received_posts)
    result = await scan_company(
        browser_pool,
        company_id=1,
        scan_id=1,
        url=f"{fixture_site.base_url}/",
    )
    assert result.status in (ScanStatus.COMPLETED, ScanStatus.PARTIAL)
    assert fixture_site.received_posts[before:] == [], "сканер отправил данные на сайт"


async def test_guard_blocks_write_requests(browser_pool, fixture_site) -> None:
    """Страховка сети: даже принудительный POST не уходит на сайт (ТЗ §15)."""
    domain = extract_domain(fixture_site.base_url)
    before = len(fixture_site.received_posts)
    async with browser_pool.context(domain) as (context, guard):
        page = await context.new_page()
        # как ходит сам сканер: ждать "load" нельзя — он ждёт и сторонние
        # ресурсы, которые через прокси могут не прийти вовсе
        await page.goto(f"{fixture_site.base_url}/", wait_until="domcontentloaded")
        await page.evaluate(
            "() => fetch('/ajax/order.php', {method: 'POST', body: 'x'}).catch(() => {})"
        )
        await page.wait_for_timeout(500)
        await page.close()

    assert guard.blocked, "guard не перехватил POST"
    assert guard.blocked[0].method == "POST"
    assert fixture_site.received_posts[before:] == []


async def test_failed_page_yields_partial_not_failed(browser_pool, fixture_site) -> None:
    """Недоступная часть страниц — это PARTIAL, а не провал скана (ТЗ §50)."""
    result = await scan_company(
        browser_pool, company_id=1, scan_id=2, url=f"{fixture_site.base_url}/"
    )
    assert result.pages, "не собрано ни одной страницы"
    assert result.pages[0].ok
    assert result.status is not ScanStatus.FAILED


async def test_unreachable_site_fails_cleanly(browser_pool) -> None:
    """Мёртвый домен не роняет worker, а даёт FAILED с причиной."""
    result = await scan_company(
        browser_pool, company_id=1, scan_id=3, url="https://leadscanner-nonexistent.invalid/"
    )
    assert result.status is ScanStatus.FAILED
    assert result.error_message
