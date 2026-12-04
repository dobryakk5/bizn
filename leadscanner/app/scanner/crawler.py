"""Обход сайта: выбор релевантных страниц и классификация их типа (ТЗ §8, §10).

Сканер не обходит сайт целиком. Из главной он собирает ссылки, оценивает их
по пути и тексту, и тратит бюджет страниц на то, что связано с заявками:
каталог -> категория -> карточка товара -> контакты.
"""
import asyncio
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

from playwright.async_api import BrowserContext, Error as PlaywrightError

from app.config import settings
from app.models.base import PageType
from app.scanner import patterns
from app.scanner import site_audit
from app.scanner.browser import close_browser_resource, navigate
from app.scanner.urls import canonical_key, is_crawlable, normalize_url
from app.scanner.types import PageResult

logger = logging.getLogger(__name__)

# Сколько ссылок собираем со страницы. Больше не нужно: бюджет страниц мал.
MAX_LINKS_PER_PAGE = 400

# Страницы, существующие ради заявки.
FORM_PATH_RE = re.compile(r"/(zayavka|zapros|request|kp|feedback|obratnaya-svyaz|contact-us|order)", re.I)


@dataclass(slots=True)
class Candidate:
    """Кандидат на посещение."""

    url: str
    score: int
    depth: int
    anchor: str = ""
    # ожидаемый тип, выведенный из ссылки — уточняется после загрузки
    expected_type: PageType = PageType.OTHER


@dataclass(slots=True)
class CrawlOutcome:
    pages: list[PageResult] = field(default_factory=list)
    discovered: int = 0
    blocked: bool = False
    # страницы не помещаются в бюджет времени — статус будет PARTIAL (ТЗ §50)
    budget_exhausted: bool = False


def score_link(url: str, anchor: str) -> int:
    """Балл ссылки = вес пути + вес текста (ТЗ §8).

    Ссылки на скачивание получают ноль независимо от текста: «Скачать
    каталог» — это файл, а не страница, и обходить его нечем.
    """
    if patterns.DOWNLOAD_ANCHOR_RE.search(anchor or ""):
        return 0
    path = _path_of(url)
    score = 0
    for prefix, weight in patterns.PATH_PRIORITY.items():
        if path.startswith(prefix):
            score = max(score, weight)
    text = patterns.normalized_text(anchor)
    for marker, weight in patterns.ANCHOR_PRIORITY:
        if marker in text:
            score = max(score, weight)
    # короткие пути ближе к разделам верхнего уровня, длинные — к карточкам
    if score and path.count("/") <= 2:
        score += 5
    return score


def guess_type(url: str, anchor: str = "") -> PageType:
    """Предварительный тип по URL — уточняется после загрузки страницы."""
    path = _path_of(url)
    if path in ("", "/"):
        return PageType.HOME
    if patterns.CONTACTS_PATH_RE.search(path):
        return PageType.CONTACTS
    if patterns.PRODUCT_PATH_RE.search(path):
        return PageType.PRODUCT
    if patterns.CATALOG_PATH_RE.search(path):
        # /catalog/ — раздел, /catalog/nasosy/ — категория, глубже — карточка
        depth = len([p for p in path.split("/") if p])
        if depth <= 1:
            return PageType.CATALOG
        return PageType.CATEGORY if depth == 2 else PageType.PRODUCT
    if patterns.SERVICE_PATH_RE.search(path):
        return PageType.SERVICE
    return PageType.OTHER


async def classify_page(page: Any, url: str, fallback: PageType) -> PageType:
    """Уточняет тип по DOM-признакам (ТЗ §10).

    URL врёт часто: у половины сайтов карточка живёт по /catalog/x/y/, а
    каталог — по /produkciya/. Поэтому решаем по содержимому.
    """
    try:
        signals = await page.evaluate(_PAGE_SIGNALS_JS, {
            "productCards": list(patterns.PRODUCT_CARD_SELECTORS),
            "pagination": list(patterns.PAGINATION_SELECTORS),
            "filters": list(patterns.FILTER_SELECTORS),
            "productMarkers": list(patterns.PRODUCT_TEXT_MARKERS),
        })
    except PlaywrightError:
        return fallback

    if _path_of(url) in ("", "/"):
        return PageType.HOME

    cards = max(signals.get("productCardCount", 0), signals.get("repeatedCardBlocks", 0))
    has_listing = cards >= 3 or signals.get("hasPagination") or signals.get("hasFilters")
    has_price = bool(patterns.PRICE_RE.search(signals.get("bodyText", "")))
    marker_hits = signals.get("productMarkerHits", 0)

    # карточка: цена/артикул/характеристики и мало (или нет) карточек-соседей
    if marker_hits >= 2 and cards <= 2:
        return PageType.PRODUCT
    if has_price and marker_hits >= 1 and cards <= 2:
        return PageType.PRODUCT

    if has_listing:
        # раздел верхнего уровня против конкретной категории
        return PageType.CATALOG if _path_depth(url) <= 1 else PageType.CATEGORY

    if patterns.CONTACTS_PATH_RE.search(_path_of(url)):
        return PageType.CONTACTS
    # FORM_PAGE — это страница ради заявки, а не любая страница с формой
    # обратного звонка в подвале: такие формы есть почти везде.
    if fallback is PageType.OTHER and signals.get("formCount", 0) >= 1 and FORM_PATH_RE.search(_path_of(url)):
        return PageType.FORM_PAGE
    return fallback


_PAGE_SIGNALS_JS = """(sel) => {
    const count = (list) => list.reduce((acc, s) => {
        try { return acc + document.querySelectorAll(s).length; } catch (e) { return acc; }
    }, 0);
    const exists = (list) => list.some((s) => {
        try { return document.querySelector(s) !== null; } catch (e) { return false; }
    });

    // Листинг узнаётся по структуре, а не по именам классов: половина сайтов
    // верстает каталог без узнаваемых class="product-item".
    const repeatedCardBlocks = () => {
        const byParent = new Map();
        for (const a of document.querySelectorAll('a[href]')) {
            const parent = a.parentElement && a.parentElement.parentElement;
            if (!parent) continue;
            const hasMedia = a.querySelector('img, picture, svg') !== null
                || (a.parentElement.querySelector('img, picture') !== null);
            if (!hasMedia) continue;
            const key = parent;
            byParent.set(key, (byParent.get(key) || 0) + 1);
        }
        let best = 0;
        for (const n of byParent.values()) best = Math.max(best, n);
        return best;
    };

    const bodyText = (document.body ? document.body.innerText : '').slice(0, 20000);
    const lowered = bodyText.toLowerCase();
    return {
        productCardCount: count(sel.productCards),
        repeatedCardBlocks: repeatedCardBlocks(),
        hasPagination: exists(sel.pagination),
        hasFilters: exists(sel.filters),
        productMarkerHits: sel.productMarkers.filter((m) => lowered.includes(m)).length,
        formCount: document.querySelectorAll('form').length,
        bodyText: bodyText.slice(0, 5000),
    };
}"""


async def collect_links(page: Any, base_url: str, domain: str) -> list[tuple[str, str]]:
    """Внутренние ссылки страницы: (абсолютный url, текст)."""
    try:
        raw = await page.evaluate(
            """(limit) => Array.from(document.querySelectorAll('a[href]'))
                .filter((a) => !a.hasAttribute('download'))
                .slice(0, limit)
                .map((a) => [a.getAttribute('href') || '', (a.innerText || a.title || '').trim()])""",
            MAX_LINKS_PER_PAGE,
        )
    except PlaywrightError:
        return []

    out: list[tuple[str, str]] = []
    for href, text in raw:
        if not href or href.startswith("#"):
            continue
        try:
            absolute = normalize_url(urljoin(base_url, href))
        except ValueError:
            continue
        if is_crawlable(absolute, domain):
            out.append((absolute, text))
    return out


class Crawler:
    """Обход одного домена в рамках бюджета страниц и времени."""

    def __init__(self, context: BrowserContext, domain: str, entry_url: str) -> None:
        self.context = context
        self.domain = domain
        self.entry_url = entry_url
        self.seen: set[str] = set()
        self.queue: list[Candidate] = []
        # URL, который обходится прямо сейчас — по нему коллекторы
        # раскладывают события console и network
        self.current_url: str = entry_url
        self.deadline = time.monotonic() + settings.domain_timeout / 1000

    async def run(
        self, on_page: Any = None, on_page_created: Any = None, *,
        outcome: CrawlOutcome | None = None,
    ) -> CrawlOutcome:
        """Хуки для диагностики.

        on_page_created(page) вызывается один раз — на неё вешаются слушатели
        console и network. on_page(page, PageResult) вызывается после загрузки
        каждой страницы, когда DOM доступен детекторам.
        """
        if outcome is None:
            outcome = CrawlOutcome()
        page = await self.context.new_page()
        if on_page_created is not None:
            await on_page_created(page)
        try:
            entry = Candidate(self.entry_url, 1000, 0, expected_type=PageType.HOME)
            first = await self._visit(page, entry, on_page)
            if _is_timeout(first.error_message):
                # Медленный сайт не должен стоить нам компании целиком: одна
                # повторная попытка с увеличенным таймаутом (ТЗ §70).
                logger.info("entry page timed out, retrying", extra={"url": self.entry_url})
                self.seen.discard(canonical_key(self.entry_url))
                first = await self._visit(page, entry, on_page, timeout=settings.page_timeout * 2)
            outcome.pages.append(first)
            if _looks_blocked(first):
                outcome.blocked = True
                return outcome
            if not first.ok:
                return outcome

            await self._enqueue_from(page, first.final_url or self.entry_url, depth=1)
            outcome.discovered = len(self.seen)

            while self.queue and len(outcome.pages) < settings.scanner_max_pages:
                if time.monotonic() >= self.deadline:
                    outcome.budget_exhausted = True
                    break
                self.queue.sort(key=lambda c: (-c.score, c.depth))
                candidate = self.queue.pop(0)

                await self._polite_delay()
                result = await self._visit(page, candidate, on_page)
                if _is_download(result.error_message):
                    # ссылка оказалась файлом: не страница сайта, не ошибка
                    # сайта и не повод тратить бюджет страниц
                    logger.info("skipped download link", extra={"url": candidate.url})
                    continue
                outcome.pages.append(result)
                outcome.discovered = len(self.seen)
                if _looks_blocked(result):
                    outcome.blocked = True
                    break

                # спускаемся по цепочке каталог -> категория -> карточка (ТЗ §8)
                if result.ok and result.page_type in (PageType.CATALOG, PageType.CATEGORY):
                    await self._enqueue_from(page, result.final_url or candidate.url, depth=candidate.depth + 1)

            outcome.discovered = max(outcome.discovered, len(self.seen))
            if self.queue and len(outcome.pages) >= settings.scanner_max_pages:
                outcome.budget_exhausted = False  # бюджет страниц — это норма, а не сбой
            return outcome
        finally:
            await close_browser_resource(page)

    async def _visit(
        self, page: Any, candidate: Candidate, on_page: Any, timeout: int | None = None
    ) -> PageResult:
        self.seen.add(canonical_key(candidate.url))
        self.current_url = candidate.url
        nav = await navigate(page, candidate.url, timeout=timeout)

        result = PageResult(
            url=candidate.url,
            final_url=nav.final_url,
            depth=candidate.depth,
            load_time_ms=nav.duration_ms,
            dom_content_loaded_ms=nav.dom_content_loaded_ms,
            load_event_ms=nav.load_event_ms,
            http_status=nav.response.status if nav.response else None,
            error_message=nav.error,
        )
        if nav.error:
            logger.info("page failed", extra={"url": candidate.url, "error": nav.error})
            return result

        try:
            result.title = (await page.title())[:500]
            html = await page.content()
            result.html_size = len(html.encode("utf-8", errors="ignore"))
        except PlaywrightError as exc:
            result.error_message = str(exc).splitlines()[0][:500]
            return result

        result.page_type = await classify_page(page, nav.final_url, candidate.expected_type)
        # финальный URL мог увести на другой канонический адрес
        self.seen.add(canonical_key(nav.final_url))

        if on_page is not None:
            await on_page(page, result)
        if result.ok and nav.response is not None:
            await site_audit.capture(page, nav.response, result)
        return result

    async def _enqueue_from(self, page: Any, base_url: str, depth: int) -> None:
        for url, anchor in await collect_links(page, base_url, self.domain):
            key = canonical_key(url)
            if key in self.seen or any(canonical_key(c.url) == key for c in self.queue):
                continue
            score = score_link(url, anchor)
            if score <= 0:
                continue
            self.queue.append(
                Candidate(
                    url=url,
                    # чем глубже, тем ниже приоритет — сначала верхние разделы
                    score=score - depth * 2,
                    depth=depth,
                    anchor=anchor,
                    expected_type=guess_type(url, anchor),
                )
            )

    async def _polite_delay(self) -> None:
        """Небольшая пауза между переходами, чтобы не нагружать сайт (ТЗ §51)."""
        await asyncio.sleep(random.uniform(settings.crawl_delay_min, settings.crawl_delay_max))


def _is_timeout(error: str | None) -> bool:
    return bool(error) and "timeout" in error.lower()


def _is_download(error: str | None) -> bool:
    """Playwright так сообщает, что по ссылке начал скачиваться файл."""
    return bool(error) and "download is starting" in error.lower()


def _looks_blocked(page: PageResult) -> bool:
    """Признаки того, что сайт блокирует сканер (ТЗ §52)."""
    if page.http_status in (403, 429):
        return True
    title = patterns.normalized_text(page.title)
    return any(
        marker in title
        for marker in ("just a moment", "attention required", "доступ ограничен", "access denied")
    )


def _path_of(url: str) -> str:
    match = re.match(r"^[a-z]+://[^/]+(/[^?#]*)?", url, re.I)
    return (match.group(1) or "/").lower() if match else url.lower()


def _path_depth(url: str) -> int:
    return len([part for part in _path_of(url).split("/") if part])
