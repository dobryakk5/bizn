"""Связывает детекторы этапа 2 с обходом сайта.

Держит коллекторы console/network, прогоняет постраничные детекторы и
собирает сводку по сайту.
"""
import logging
from typing import Any

from playwright.async_api import Error as PlaywrightError

from app.scanner import analytics, catalog, cms, contacts, forms
from app.scanner.console import ConsoleCollector
from app.scanner.network import NetworkCollector
from app.scanner.types import PageResult

logger = logging.getLogger(__name__)

# Со скольких страниц собираем тела скриптов для поиска целей Метрики.
SCRIPT_HARVEST_PAGES = 3


class Diagnostics:
    """Собирает всё, что нужно знать о сайте, по ходу обхода."""

    def __init__(self, domain: str, blocked_urls: set[tuple[str, str]] | None = None) -> None:
        self.domain = domain
        self.console = ConsoleCollector()
        self.network = NetworkCollector(domain, blocked_urls=blocked_urls)
        self.catalog_signals: dict[str, dict[str, Any]] = {}
        self.analytics_by_page: list[analytics.AnalyticsResult] = []
        self.cms_by_page: list[cms.CmsResult] = []
        self.contacts_by_page: list[contacts.ContactsResult] = []
        self._script_bodies: dict[str, str] = {}
        self._pages_seen = 0

    async def on_page_created(self, page: Any) -> None:
        self.console.attach(page)
        self.network.attach(page)

    async def on_page(self, page: Any, result: PageResult) -> None:
        """Вызывается после загрузки страницы, когда DOM доступен."""
        self._pages_seen += 1
        url = result.final_url or result.url
        self.console.current_url = url
        self.network.current_url = url

        try:
            html = await page.content()
        except PlaywrightError:
            html = ""

        if self._pages_seen <= SCRIPT_HARVEST_PAGES:
            await self._harvest_scripts(page)

        resource_urls = self.network.resource_urls()

        cms_result = await cms.detect(page, html, resource_urls)
        if cms_result.name != "unknown":
            self.cms_by_page.append(cms_result)
            result.detected_cms = cms_result.name

        analytics_result = await analytics.detect(page, html, resource_urls, self._script_bodies)
        self.analytics_by_page.append(analytics_result)
        result.detected_analytics = analytics_result.systems

        result.forms = await forms.detect(page, url)
        if analytics_result.goals:
            # Грубая эвристика: цель, найденная где-то на этой же странице,
            # привязывается ко всем формам страницы — точную DOM-корреляцию
            # "какая кнопка вызывает какую цель" MVP не делает (ТЗ §22
            # допускает "по возможности"). Поэтому DETECTED здесь означает
            # "на странице есть конверсионная цель", а не "именно эта форма
            # её отправляет".
            goal_dicts = [
                {"name": g.name, "source": g.source, "confidence": g.confidence}
                for g in analytics_result.goals
            ]
            for form in result.forms:
                form.analytics_events = goal_dicts

        contacts_result = await contacts.detect(page, url)
        self.contacts_by_page.append(contacts_result)
        result.phone_count = contacts_result.phone_link_count
        result.messenger_links = contacts_result.messengers

        self.catalog_signals[url] = await catalog.page_signals(page)

        # события забираем в конце: к этому моменту страница отработала
        result.console = self.console.drain()
        result.network = self.network.drain()

    async def _harvest_scripts(self, page: Any) -> None:
        """Скачивает тела своих JS — в них ищутся вызовы reachGoal (ТЗ §22)."""
        for url in list(self.network.script_bodies):
            if self._script_bodies.get(url):
                continue
            try:
                body = await page.evaluate(
                    """async (url) => {
                        try {
                            const r = await fetch(url, {credentials: 'omit'});
                            if (!r.ok) return '';
                            const text = await r.text();
                            return text.slice(0, 400000);
                        } catch (e) { return ''; }
                    }""",
                    url,
                )
            except PlaywrightError:
                body = ""
            if body:
                self._script_bodies[url] = body

    def apply_to(self, result: Any) -> None:
        """Переносит сводку по сайту в ScanResult."""
        if self.cms_by_page:
            best = max(self.cms_by_page, key=lambda c: c.confidence)
            result.cms_name = best.name
            result.cms_confidence = best.confidence
        else:
            result.cms_name = "unknown"
            result.cms_confidence = 0.0

        merged = _merge_analytics(self.analytics_by_page)
        result.analytics = merged.as_dict()

        catalog_result = catalog.summarize(result.pages, self.catalog_signals)
        result.catalog_detected = catalog_result.detected
        result.catalog_size = catalog_result.size
        result.estimated_products_count = catalog_result.estimated_products_count
        result.catalog_has_filters = any(s.startswith("фильтры:") for s in catalog_result.signals)

        phones: set[str] = set()
        emails: set[str] = set()
        text_only: set[str] = set()
        messengers: list[dict[str, Any]] = []
        seen_messengers: set[tuple[str, str]] = set()
        phone_links = 0
        for item in self.contacts_by_page:
            phones.update(item.phones)
            emails.update(item.emails)
            text_only.update(item.text_only_phones)
            phone_links += item.phone_link_count
            for messenger in item.messengers:
                key = (messenger["messenger"], messenger["url"])
                if key not in seen_messengers:
                    seen_messengers.add(key)
                    messengers.append(messenger)

        result.phone_count = phone_links
        result.unique_phone_count = len(phones)
        result.email_addresses = sorted(emails)
        result.unique_phones = sorted(phones)
        result.messengers = messengers
        result.text_only_phones = sorted(text_only - phones)
        result.unique_forms = _unique_forms(result.pages)


def _merge_analytics(items: list[analytics.AnalyticsResult]) -> analytics.AnalyticsResult:
    """Сводит постраничные находки в одну картину по сайту."""
    merged = analytics.AnalyticsResult()
    goals: dict[str, analytics.Goal] = {}
    for item in items:
        for system in item.systems:
            if system not in merged.systems:
                merged.systems.append(system)
        merged.ads_detected = merged.ads_detected or item.ads_detected
        merged.metrika_counter_id = merged.metrika_counter_id or item.metrika_counter_id
        for goal in item.goals:
            existing = goals.get(goal.name)
            if existing is None or goal.confidence > existing.confidence:
                goals[goal.name] = goal
    merged.goals = list(goals.values())
    return merged


def _unique_forms(pages: list[PageResult]) -> list[dict[str, Any]]:
    """Схлопывает сквозные формы сайта.

    Форма обратного звонка в шапке присутствует на каждой странице: без
    схлопывания «46 форм» означает три формы, повторённые двенадцать раз.
    """
    unique: dict[tuple[str, str, str], dict[str, Any]] = {}
    for page in pages:
        for form in page.forms:
            key = (form.form_type, form.submit_button_text or "", form.action or "")
            entry = unique.setdefault(
                key,
                {
                    "form_type": form.form_type,
                    "submit_button_text": form.submit_button_text,
                    "action": form.action,
                    "has_phone": form.has_phone,
                    "has_email": form.has_email,
                    "pages": [],
                },
            )
            if page.url not in entry["pages"]:
                entry["pages"].append(page.url)
    return list(unique.values())
