"""Определение наличия и размера каталога (ТЗ §26)."""
import logging
from dataclasses import dataclass
from typing import Any

from playwright.async_api import Error as PlaywrightError

from app.models.base import PageType
from app.scanner.patterns import (
    CATALOG_SELECTORS,
    FILTER_SELECTORS,
    PAGINATION_SELECTORS,
    PRODUCT_CARD_SELECTORS,
)
from app.scanner.types import PageResult

logger = logging.getLogger(__name__)

# Точное число товаров в MVP не требуется — достаточно порядка величины.
SMALL_MAX = 50
MEDIUM_MAX = 500


@dataclass(slots=True)
class CatalogResult:
    detected: bool = False
    size: str | None = None
    estimated_products_count: int | None = None
    # что именно сработало — попадёт в evidence
    signals: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.signals is None:
            self.signals = []


async def page_signals(page: Any) -> dict[str, Any]:
    """Считает признаки листинга на одной странице."""
    try:
        return await page.evaluate(
            _CATALOG_JS,
            {
                "catalog": list(CATALOG_SELECTORS),
                "cards": list(PRODUCT_CARD_SELECTORS),
                "pagination": list(PAGINATION_SELECTORS),
                "filters": list(FILTER_SELECTORS),
            },
        )
    except PlaywrightError:
        return {}


def summarize(pages: list[PageResult], signals: dict[str, dict[str, Any]]) -> CatalogResult:
    """Сводит признаки со всех страниц в один вывод по сайту."""
    result = CatalogResult()

    has_catalog_page = any(
        page.page_type in (PageType.CATALOG, PageType.CATEGORY) for page in pages
    )
    has_product_page = any(page.page_type is PageType.PRODUCT for page in pages)

    max_cards = 0
    last_page_number = 0
    for url, data in signals.items():
        if not data:
            continue
        cards = max(data.get("cardCount", 0), data.get("repeatedCardBlocks", 0))
        max_cards = max(max_cards, cards)
        last_page_number = max(last_page_number, data.get("lastPageNumber", 0))
        if data.get("hasFilters"):
            result.signals.append(f"фильтры: {url}")
        if data.get("hasPagination"):
            result.signals.append(f"пагинация: {url}")
        if cards >= 3:
            result.signals.append(f"карточки ({cards}): {url}")

    if has_catalog_page:
        result.signals.append("страница каталога в обходе")
    if has_product_page:
        result.signals.append("карточка товара в обходе")

    result.detected = bool(has_catalog_page or has_product_page or max_cards >= 3)
    if not result.detected:
        return result

    # оценка объёма: карточек на странице × число страниц пагинации
    estimate = max_cards * max(last_page_number, 1) if max_cards else 0
    result.estimated_products_count = estimate or None
    result.size = _size_bucket(estimate, has_product_page)
    return result


def _size_bucket(estimate: int, has_product_page: bool) -> str:
    if estimate > MEDIUM_MAX:
        return "LARGE"
    if estimate > SMALL_MAX:
        return "MEDIUM"
    # каталог есть, но объём оценить не удалось — не завышаем
    return "SMALL" if estimate or not has_product_page else "SMALL"


_CATALOG_JS = """(sel) => {
    const count = (list) => list.reduce((acc, s) => {
        try { return acc + document.querySelectorAll(s).length; } catch (e) { return acc; }
    }, 0);
    const exists = (list) => list.some((s) => {
        try { return document.querySelector(s) !== null; } catch (e) { return false; }
    });

    // последний номер в пагинации — грубая, но рабочая оценка объёма каталога
    let lastPageNumber = 0;
    for (const s of sel.pagination) {
        let nodes = [];
        try { nodes = Array.from(document.querySelectorAll(s + ' a, ' + s + ' span')); } catch (e) { continue; }
        for (const n of nodes) {
            const num = parseInt((n.innerText || '').trim(), 10);
            if (!isNaN(num) && num < 1000) lastPageNumber = Math.max(lastPageNumber, num);
        }
    }

    const repeatedCardBlocks = () => {
        const byParent = new Map();
        for (const a of document.querySelectorAll('a[href]')) {
            const parent = a.parentElement && a.parentElement.parentElement;
            if (!parent) continue;
            const hasMedia = a.querySelector('img, picture, svg') !== null
                || (a.parentElement.querySelector('img, picture') !== null);
            if (!hasMedia) continue;
            byParent.set(parent, (byParent.get(parent) || 0) + 1);
        }
        let best = 0;
        for (const n of byParent.values()) best = Math.max(best, n);
        return best;
    };

    return {
        hasCatalogBlock: exists(sel.catalog),
        cardCount: count(sel.cards),
        repeatedCardBlocks: repeatedCardBlocks(),
        hasPagination: exists(sel.pagination),
        hasFilters: exists(sel.filters),
        lastPageNumber: lastPageNumber,
    };
}"""
