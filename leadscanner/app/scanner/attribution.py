"""Тест сохранения рекламной атрибуции: UTM/yclid при переходах по сайту (ТЗ §19-21).

Заходим с тестовыми параметрами, переходим по 2-4 уже найденным внутренним
страницам и на каждом шаге смотрим, остался ли от них след — в URL, cookies,
localStorage, sessionStorage или hidden-полях форм.

Работает в ОТДЕЛЬНОМ чистом BrowserContext: cookies основного обхода не
должны искажать результат (ТЗ §20).

Исчезновение UTM из URL — это не доказанная потеря (ТЗ §21). Поэтому HIGH_RISK
ставится только когда не нашлось вообще никакого следа ни в одном из каналов
и на сайте нет даже систем аналитики, которые могли бы зафиксировать переход
на своей стороне.
"""
import asyncio
import logging
import random
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from playwright.async_api import BrowserContext, Error as PlaywrightError

from app.config import settings
from app.scanner.browser import close_browser_resource
from app.models.base import AttributionRisk
from app.scanner.patterns import ATTRIBUTION_FIELD_RE

logger = logging.getLogger(__name__)

# Тестовые параметры из ТЗ §19.
TEST_PARAMS: dict[str, str] = {
    "utm_source": "leadscanner",
    "utm_medium": "audit",
    "utm_campaign": "test",
    "utm_content": "scanner",
    "yclid": "123456789",
}
# По этим подстрокам ищем СВОИ метки в cookie/storage/hidden-полях —
# случайное совпадение с чужим значением практически исключено.
MARKERS: tuple[str, ...] = ("leadscanner", "123456789")

MAX_STEPS = 4
MIN_STEPS = 2


@dataclass(slots=True)
class StepEvidence:
    """Снимок состояния атрибуции на одной внутренней странице."""

    url: str
    url_has_marker: bool
    cookie_has_marker: bool
    local_storage_has_marker: bool
    session_storage_has_marker: bool
    hidden_field_has_marker: bool
    # hidden-поля с именем вида utm_*/yclid/referer/source — само наличие,
    # даже без нашего маркера в значении (ТЗ §20)
    hidden_fields_present: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "url_has_marker": self.url_has_marker,
            "cookie_has_marker": self.cookie_has_marker,
            "local_storage_has_marker": self.local_storage_has_marker,
            "session_storage_has_marker": self.session_storage_has_marker,
            "hidden_field_has_marker": self.hidden_field_has_marker,
            "hidden_fields_present": self.hidden_fields_present,
        }


@dataclass(slots=True)
class AttributionResult:
    risk: AttributionRisk
    steps: list[StepEvidence] = field(default_factory=list)
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "risk": self.risk.value,
            "note": self.note,
            "steps": [s.as_dict() for s in self.steps],
        }


async def run(
    context: BrowserContext,
    entry_url: str,
    internal_urls: list[str],
    has_analytics: bool,
) -> AttributionResult:
    """Прогоняет тест атрибуции. Исключения наружу не выпускает."""
    candidates = internal_urls[:MAX_STEPS]
    if len(candidates) < MIN_STEPS:
        return AttributionResult(
            risk=AttributionRisk.UNKNOWN,
            note="недостаточно внутренних страниц для теста атрибуции",
        )

    entry_with_params = _with_test_params(entry_url)
    page = await context.new_page()
    steps: list[StepEvidence] = []
    try:
        try:
            await page.goto(
                entry_with_params, wait_until="domcontentloaded", timeout=settings.page_timeout
            )
        except PlaywrightError as exc:
            return AttributionResult(
                risk=AttributionRisk.UNKNOWN,
                note=f"вход с тестовыми параметрами не удался: {_short(exc)}",
            )

        for url in candidates:
            await asyncio.sleep(random.uniform(settings.crawl_delay_min, settings.crawl_delay_max))
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=settings.page_timeout)
            except PlaywrightError as exc:
                logger.info("attribution step failed", extra={"url": url, "error": _short(exc)})
                continue
            steps.append(await _snapshot(context, page))
    finally:
        await close_browser_resource(page)

    if not steps:
        return AttributionResult(
            risk=AttributionRisk.UNKNOWN, note="переходы по внутренним страницам не удались"
        )

    risk = _assess(steps, has_analytics)
    return AttributionResult(risk=risk, steps=steps, note=_note_for(risk))


def _with_test_params(url: str) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    for key, value in TEST_PARAMS.items():
        query[key] = [value]
    return parsed._replace(query=urlencode(query, doseq=True)).geturl()


async def _snapshot(context: BrowserContext, page: Any) -> StepEvidence:
    url_has_marker = any(marker in page.url for marker in MARKERS)

    cookies = await context.cookies()
    cookie_has_marker = any(
        any(marker in (c.get("name", "") + c.get("value", "")) for marker in MARKERS)
        for c in cookies
    )

    local_dump, session_dump = await _read_storage(page)
    local_has_marker = any(marker in local_dump for marker in MARKERS)
    session_has_marker = any(marker in session_dump for marker in MARKERS)

    hidden_names, hidden_marker = await _hidden_fields(page)

    return StepEvidence(
        url=page.url,
        url_has_marker=url_has_marker,
        cookie_has_marker=cookie_has_marker,
        local_storage_has_marker=local_has_marker,
        session_storage_has_marker=session_has_marker,
        hidden_field_has_marker=hidden_marker,
        hidden_fields_present=hidden_names,
    )


async def _read_storage(page: Any) -> tuple[str, str]:
    try:
        result = await page.evaluate(
            """() => {
                const dump = (store) => {
                    try {
                        return Object.entries(store).map(([k, v]) => k + '=' + v).join(';');
                    } catch (e) { return ''; }
                };
                return [dump(window.localStorage), dump(window.sessionStorage)];
            }"""
        )
        return result[0] or "", result[1] or ""
    except PlaywrightError:
        return "", ""


async def _hidden_fields(page: Any) -> tuple[list[str], bool]:
    try:
        fields = await page.evaluate(
            """() => Array.from(document.querySelectorAll('input[type="hidden"]'))
                .map((el) => [el.getAttribute('name') || '', el.value || ''])"""
        )
    except PlaywrightError:
        return [], False

    names = [name for name, _ in fields if name and ATTRIBUTION_FIELD_RE.search(name)]
    marker_hit = any(
        ATTRIBUTION_FIELD_RE.search(name) and any(marker in value for marker in MARKERS)
        for name, value in fields
    )
    return names, marker_hit


def _assess(steps: list[StepEvidence], has_analytics: bool) -> AttributionRisk:
    if all(step.url_has_marker for step in steps):
        return AttributionRisk.OK

    confirmed = any(
        step.cookie_has_marker
        or step.local_storage_has_marker
        or step.session_storage_has_marker
        or step.hidden_field_has_marker
        for step in steps
    )
    if confirmed:
        return AttributionRisk.LOW_RISK

    # структурно похожий механизм есть (аналитика на сайте или одноимённое
    # hidden-поле), но именно наш тестовый переход он не подтвердил
    plausible = has_analytics or any(step.hidden_fields_present for step in steps)
    if plausible:
        return AttributionRisk.MEDIUM_RISK

    return AttributionRisk.HIGH_RISK


def _note_for(risk: AttributionRisk) -> str:
    # формулировки — строго по ТЗ §21: гипотеза, а не утверждение
    return {
        AttributionRisk.OK: "Рекламные параметры сохраняются в URL при переходах по сайту.",
        AttributionRisk.LOW_RISK: (
            "Параметры пропадают из URL, но обнаружен механизм их сохранения "
            "(cookie, localStorage или hidden-поле формы)."
        ),
        AttributionRisk.MEDIUM_RISK: (
            "Параметры пропадают из URL, подтверждённого клиентского механизма их "
            "сохранения не обнаружено, но на сайте есть признаки, которые могут "
            "означать фиксацию перехода другим способом."
        ),
        AttributionRisk.HIGH_RISK: (
            "Не обнаружен очевидный механизм сохранения рекламной атрибуции "
            "после перехода на внутренние страницы."
        ),
        AttributionRisk.UNKNOWN: "Тест атрибуции не удалось провести.",
    }[risk]


def _short(exc: BaseException) -> str:
    return str(exc).strip().splitlines()[0][:200] if str(exc).strip() else exc.__class__.__name__
