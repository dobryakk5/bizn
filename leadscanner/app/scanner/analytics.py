"""Определение систем аналитики и конверсионных целей (ТЗ §12, §22)."""
import logging
from dataclasses import dataclass, field
from typing import Any

from playwright.async_api import Error as PlaywrightError

from app.scanner.patterns import (
    ADS_SIGNATURES,
    ANALYTICS_SIGNATURES,
    GA_SEND_EVENT_RE,
    GTAG_EVENT_RE,
    METRIKA_COUNTER_RE,
    METRIKA_INIT_RE,
    REACH_GOAL_RE,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class Goal:
    """Обнаруженный вызов конверсионной цели (ТЗ §22)."""

    name: str
    source: str
    # найдено в inline-разметке — вернее, чем во внешнем файле общего назначения
    confidence: float = 0.6


@dataclass(slots=True)
class AnalyticsResult:
    systems: list[str] = field(default_factory=list)
    metrika_counter_id: str | None = None
    goals: list[Goal] = field(default_factory=list)
    ads_detected: bool = False

    @property
    def has_metrika(self) -> bool:
        return "Yandex.Metrika" in self.systems

    def as_dict(self) -> dict[str, Any]:
        return {
            "systems": self.systems,
            "metrika_counter_id": self.metrika_counter_id,
            "ads_detected": self.ads_detected,
            "goals": [
                {"name": g.name, "source": g.source, "confidence": g.confidence}
                for g in self.goals
            ],
        }


async def detect(
    page: Any, html: str, resource_urls: list[str], script_bodies: dict[str, str]
) -> AnalyticsResult:
    result = AnalyticsResult()
    haystack = " ".join(resource_urls).lower()

    for system, markers in ANALYTICS_SIGNATURES.items():
        if any(marker in haystack for marker in markers):
            result.systems.append(system)
    # счётчик может стоять inline без внешнего запроса на момент снимка
    if "Yandex.Metrika" not in result.systems and METRIKA_COUNTER_RE.search(html):
        result.systems.append("Yandex.Metrika")

    result.ads_detected = any(marker in haystack for marker in ADS_SIGNATURES)

    if result.has_metrika:
        result.metrika_counter_id = await _metrika_counter(page, html)

    result.goals = _find_goals(html, script_bodies)
    return result


async def _metrika_counter(page: Any, html: str) -> str | None:
    """ID счётчика: сперва из живого объекта, потом регуляркой по разметке."""
    try:
        counters = await page.evaluate(
            """() => {
                const ya = window.Ya;
                if (ya && ya._metrika && ya._metrika.counters) {
                    return Object.keys(ya._metrika.counters).map(String);
                }
                if (ya && ya.Metrika2 && ya.Metrika2.counters) {
                    return ya.Metrika2.counters().map((c) => String(c.id));
                }
                return [];
            }"""
        )
        if counters:
            # id приходит как "12345678:0" — числовая часть и есть счётчик
            return str(counters[0]).split(":")[0]
    except PlaywrightError:
        pass

    for pattern in (METRIKA_INIT_RE, METRIKA_COUNTER_RE):
        match = pattern.search(html)
        if match:
            return match.group(1)
    return None


def _find_goals(html: str, script_bodies: dict[str, str]) -> list[Goal]:
    """Ищет reachGoal и gtag-события в разметке и в своих JS-файлах (ТЗ §22)."""
    goals: dict[str, Goal] = {}

    def collect(text: str, source: str, confidence: float) -> None:
        for pattern in (REACH_GOAL_RE, GTAG_EVENT_RE, GA_SEND_EVENT_RE):
            for name in pattern.findall(text):
                existing = goals.get(name)
                if existing is None or confidence > existing.confidence:
                    goals[name] = Goal(name=name, source=source, confidence=confidence)

    collect(html, "inline", 0.8)
    for url, body in script_bodies.items():
        if body:
            collect(body, url, 0.6)

    return list(goals.values())
