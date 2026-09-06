from app.scanner.mobile import _choose_pages, _to_findings
from app.scanner.types import PageResult
from app.models.base import PageType
from app.scanner.mobile import inspect
from app.scanner.urls import extract_domain


def test_mobile_overflow_is_diagnostic_only() -> None:
    findings = _to_findings("https://a.ru", {"overflow_px": 44, "viewport_width": 390, "critical_elements": []})
    assert findings[0]["kind"] == "horizontal_overflow"
    assert findings[0]["critical"] is False


def test_mobile_clipped_cta_is_critical() -> None:
    findings = _to_findings("https://a.ru", {"overflow_px": 0, "critical_elements": [{"label": "Получить КП", "type": "button", "clipped": True, "obscured": False, "rect": {}}]})
    assert findings[0]["critical"] is True
    assert findings[0]["element"] == "Получить КП"


def test_mobile_prioritizes_home_and_conversion_pages() -> None:
    pages = [
        PageResult(url="https://a.ru/news", page_type=PageType.OTHER),
        PageResult(url="https://a.ru/contact", page_type=PageType.CONTACTS),
        PageResult(url="https://a.ru", page_type=PageType.HOME),
        PageResult(url="https://a.ru/product", page_type=PageType.PRODUCT),
    ]
    chosen = _choose_pages(pages)
    assert [item.page_type for item in chosen][:2] == [PageType.HOME, PageType.PRODUCT]


async def test_mobile_browser_pass_detects_clipped_cta(browser_pool, fixture_site) -> None:
    url = f"{fixture_site.base_url}/mobile/"
    async with browser_pool.context(extract_domain(url), mobile=True) as (context, _):
        findings = await inspect(context, [PageResult(url=url, page_type=PageType.HOME)])
    assert any(item["kind"] == "horizontal_overflow" for item in findings)
    assert any(item.get("critical") for item in findings)
