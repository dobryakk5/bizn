"""Оркестратор одного scan run: HTTPS-проверка, обход, скриншоты, статус."""
import asyncio
import logging
from collections import Counter
from typing import Any

from playwright.async_api import Error as PlaywrightError

from app import storage
from app.config import settings
from app.models.base import PageType, ScanStatus
from app.scanner.browser import BrowserPool, close_browser_resource, is_cert_error, navigate
from app.scanner import attribution as attribution_module
from app.scanner import mobile as mobile_module
from app.scanner import issues as issue_builder
from app.scanner import scoring
from app.scanner import site_audit
from app.scanner.crawler import Crawler, CrawlOutcome
from app.scanner.diagnostics import Diagnostics
from app.scanner.types import PageResult, ScanResult
from app.scanner.urls import extract_domain, host_port, normalize_url

logger = logging.getLogger(__name__)


async def scan_company(
    pool: BrowserPool,
    *,
    company_id: int,
    scan_id: int,
    url: str,
    attempt: int = 0,
    company_value_score: float | None = None,
    on_page: Any = None,
) -> ScanResult:
    """Полный проход по одному сайту. Исключения наружу не выпускает."""
    result = ScanResult(
        company_id=company_id,
        domain="",
        entry_url=url,
        company_value_score=company_value_score,
    )

    outcome = CrawlOutcome()
    diagnostics: Diagnostics | None = None
    budget = asyncio.timeout(settings.domain_timeout / 1000)
    try:
        async with budget:
            entry_url = result.entry_url = normalize_url(url)
            input_domain = result.domain = extract_domain(entry_url)
            https_info = await _check_https(pool, input_domain, host_port(entry_url))
            result.https_info = https_info

            # Сайт мог навсегда переехать на другой домен (ребрендинг, продажа
            # бизнеса) — редирект в HTTPS-пробе это уже показал. Дальше вся
            # диагностика и защита от отправки форм должны работать с реальным
            # доменом сайта, а не с тем, что был в CSV: иначе фильтр "внутренняя
            # ссылка ли это" отбрасывает вообще всё, а страховка от §15 остаётся
            # привязанной к домену, на котором сайта уже нет.
            domain = extract_domain(https_info.get("effective_url") or entry_url)
            if domain != input_domain:
                logger.info(
                    "site redirects to another domain",
                    extra={"domain": input_domain, "status": domain},
                )
                result.resolved_domain = domain

            # сайт с битым сертификатом всё равно нужно осмотреть — иначе мы
            # потеряем компанию целиком вместо того, чтобы записать одну проблему
            ignore_https = bool(https_info.get("certificate_error"))
            # обход всегда начинается с URL из CSV: он может вести не на корень,
            # а редирект на https краулер отследит сам
            start_url = entry_url

            async with pool.context(domain, ignore_https_errors=ignore_https) as (context, guard):
                diagnostics = Diagnostics(domain, blocked_urls=guard.blocked_urls)
                crawler = Crawler(context, domain, start_url)
                await crawler.run(
                    outcome=outcome,
                    on_page=_screenshot_hook(scan_id, attempt, _chain(diagnostics.on_page, on_page)),
                    on_page_created=diagnostics.on_page_created,
                )

                result.pages = outcome.pages
                result.pages_discovered = max(outcome.discovered, len(outcome.pages))

                # Отдельная проба HTTPS может отвалиться по таймауту на живом сайте.
                # Фактический обход — более надёжное свидетельство, чем одна проба.
                if outcome.pages and (outcome.pages[0].final_url or "").startswith("https://"):
                    https_info["https_available"] = True
                    https_info.setdefault("effective_url", outcome.pages[0].final_url)

                if guard.blocked:
                    # Это НЕ обязательно баг сканера: многие сайты сами шлют
                    # фоновые POST при обычной загрузке страницы (ecommerce-модуль
                    # Метрики в Bitrix, счётчики просмотров и т.п.) — guard
                    # блокирует их наравне с формами, и это ожидаемо (ТЗ §7, §15).
                    # ERROR здесь оправдан, только если среди заблокированного
                    # есть попытка отправить именно найденную нами форму заявки.
                    own_forms = {f.action for page in result.pages for f in page.forms if f.action}
                    suspicious = [b for b in guard.blocked if b.url.split("?")[0] in own_forms]
                    log = logger.error if suspicious else logger.info
                    log(
                        "scanner blocked outbound writes",
                        extra={
                            "scan_id": scan_id,
                            "count": len(guard.blocked),
                            "status": "own form targeted" if suspicious else "background site traffic",
                        },
                    )

                diagnostics.apply_to(result)

                entry_ok = bool(outcome.pages) and outcome.pages[0].ok and not outcome.blocked
                if entry_ok:
                    # Отдельный чистый контекст (ТЗ §20): cookies основного
                    # обхода не должны попасть в тест атрибуции. Берём уже
                    # найденные внутренние страницы — заново сайт не обходим.
                    internal_urls = [
                        page.final_url or page.url for page in outcome.pages[1:] if page.ok
                    ]
                    has_analytics = bool(result.analytics and result.analytics.get("systems"))
                    attr_entry = outcome.pages[0].final_url or start_url
                    async with pool.context(domain, ignore_https_errors=ignore_https) as (
                        attr_context,
                        attr_guard,
                    ):
                        attribution_result = await attribution_module.run(
                            attr_context, attr_entry, internal_urls, has_analytics
                        )
                        if attr_guard.blocked:
                            logger.info(
                                "attribution test blocked outbound writes",
                                extra={"scan_id": scan_id, "count": len(attr_guard.blocked)},
                            )
                    result.attribution_risk = attribution_result.risk.value
                    result.attribution_detail = attribution_result.as_dict()

                    async with pool.context(
                        domain, mobile=True, ignore_https_errors=ignore_https
                    ) as (mobile_context, mobile_guard):
                        result.mobile_issues = await mobile_module.inspect(mobile_context, result.pages)
                        if mobile_guard.blocked:
                            logger.info(
                                "mobile audit blocked outbound writes",
                                extra={"scan_id": scan_id, "count": len(mobile_guard.blocked)},
                            )

                result.issues = issue_builder.collect(result)
                if entry_ok:
                    result.issues.extend(await site_audit.inspect(context.request, result.pages))

                if outcome.blocked:
                    result.status = ScanStatus.BLOCKED
                    result.error_message = "сайт блокирует сканирование"
                elif not outcome.pages or not outcome.pages[0].ok:
                    result.status = ScanStatus.FAILED
                    result.error_message = _first_error(outcome.pages) or "главная страница не открылась"
                elif outcome.budget_exhausted or any(not p.ok for p in outcome.pages):
                    # часть страниц не загрузилась — это PARTIAL, а не провал (ТЗ §50)
                    result.status = ScanStatus.PARTIAL
                else:
                    result.status = ScanStatus.COMPLETED
    except Exception as exc:  # noqa: BLE001 — worker не должен падать из-за одного сайта
        if budget.expired():
            result.error_message = f"превышен лимит времени сканирования ({settings.domain_timeout} мс)"
        else:
            logger.exception(
                "scan crashed", extra={"scan_id": scan_id, "domain": result.resolved_domain or result.domain}
            )
            result.error_message = f"{exc.__class__.__name__}: {exc}"[:500]

        if outcome.blocked:
            result.status = ScanStatus.BLOCKED
        elif outcome.pages and outcome.pages[0].ok:
            result.status = ScanStatus.PARTIAL
            result.pages = outcome.pages
            result.pages_discovered = max(outcome.discovered, len(outcome.pages))
            if diagnostics is not None:
                diagnostics.apply_to(result)
            if not result.issues:
                result.issues = issue_builder.collect(result)
        else:
            result.status = ScanStatus.FAILED

    if result.status in (ScanStatus.COMPLETED, ScanStatus.PARTIAL):
        scoring.apply_score_points(result.issues)
        result.digital_score = scoring.digital_score(result)
        result.problem_score = scoring.problem_score(result.issues)
        result.lead_score = scoring.lead_score(
            result.company_value_score, result.digital_score, result.problem_score
        )
    return result


async def _check_https(pool: BrowserPool, domain: str, host: str) -> dict[str, Any]:
    """HTTPS, редирект с http, ошибка сертификата (ТЗ §18).

    Диагностический параметр с малым весом в скоринге.
    """
    info: dict[str, Any] = {
        "https_available": False,
        "http_redirects_to_https": None,
        "certificate_error": False,
        "certificate_error_message": None,
        "https_error": None,
        "effective_url": None,
    }

    async with pool.context(domain, ignore_https_errors=False) as (context, _):
        # Каждая проба — на своей странице: после неудачной навигации вкладка
        # остаётся на chrome-error://, и следующий переход срывается.
        page = await context.new_page()
        try:
            nav = await navigate(page, f"https://{host}/")
            if nav.error:
                # отличаем битый сертификат от полного отсутствия HTTPS
                if is_cert_error(nav.error):
                    info["certificate_error"] = True
                    info["certificate_error_message"] = nav.error
                else:
                    info["https_error"] = nav.error
            elif nav.final_url.startswith("https://"):
                info["https_available"] = True
                info["effective_url"] = nav.final_url

            await close_browser_resource(page)

            page = await context.new_page()
            nav_http = await navigate(page, f"http://{host}/")
            if not nav_http.error:
                info["http_redirects_to_https"] = nav_http.final_url.startswith("https://")
                if not info["effective_url"]:
                    info["effective_url"] = nav_http.final_url
        except PlaywrightError as exc:
            logger.info("https check failed", extra={"domain": domain, "error": str(exc)[:200]})
        finally:
            if not page.is_closed():
                await close_browser_resource(page)

    if info["certificate_error"] and not info["effective_url"]:
        info["effective_url"] = f"https://{host}/"
    return info


def _screenshot_hook(scan_id: int, attempt: int, downstream: Any) -> Any:
    """Снимает PNG для ключевых типов страниц и передаёт управление детекторам."""
    counter: Counter[str] = Counter()

    async def hook(page: Any, result: PageResult) -> None:
        if settings.screenshot_enabled and result.page_type.value in storage.SCREENSHOT_PAGE_TYPES:
            counter[result.page_type.value] += 1
            index = counter[result.page_type.value]
            suffix = "" if index == 1 else f"-{index}"
            name = f"{result.page_type.value}{suffix}"
            if attempt:
                name = f"attempt-{attempt}-{name}"
            target = storage.screenshot_path(scan_id, name)
            try:
                await page.screenshot(path=str(target), full_page=False)
                result.screenshot_path = storage.relative_path(target)
            except PlaywrightError as exc:
                logger.info("screenshot failed", extra={"url": result.url, "error": str(exc)[:200]})

        if downstream is not None:
            await downstream(page, result)

    return hook


def _chain(*hooks: Any) -> Any:
    """Склеивает несколько on_page-хуков в один."""
    active = [hook for hook in hooks if hook is not None]

    async def chained(page: Any, result: PageResult) -> None:
        for hook in active:
            await hook(page, result)

    return chained


def _first_error(pages: list[PageResult]) -> str | None:
    for page in pages:
        if page.error_message:
            return page.error_message
        if page.http_status and page.http_status >= 400:
            return f"HTTP {page.http_status}"
    return None
