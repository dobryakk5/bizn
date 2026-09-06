"""Определение CMS по URL ресурсов, разметке и JS-глобалам (ТЗ §11)."""
import logging
from dataclasses import dataclass
from typing import Any

from playwright.async_api import Error as PlaywrightError

from app.scanner.patterns import CMS_JS_GLOBALS, CMS_SIGNATURES

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CmsResult:
    name: str
    confidence: float


UNKNOWN = CmsResult(name="unknown", confidence=0.0)


async def detect(page: Any, html: str, resource_urls: list[str]) -> CmsResult:
    """Складывает веса совпавших признаков и нормализует их к 0-1.

    URL загруженных ресурсов — самый надёжный источник: `/bitrix/` и
    `/wp-content/` видно в сети даже там, где разметку переписали.
    """
    globals_present = await _js_globals(page)
    haystack_urls = " ".join(resource_urls).lower()
    haystack_html = html.lower()

    scores: dict[str, float] = {}
    for cms, groups in CMS_SIGNATURES.items():
        score = 0.0
        for marker, weight in groups.get("url", []):
            if marker.lower() in haystack_urls:
                score += weight
        for marker, weight in groups.get("html", []):
            if marker.lower() in haystack_html:
                score += weight
        for marker, weight in groups.get("js", []):
            if marker in globals_present:
                score += weight
        if score > 0:
            scores[cms] = score

    if not scores:
        return UNKNOWN

    name = max(scores, key=lambda key: scores[key])
    # 1.0 набирается совпадением нескольких независимых признаков
    return CmsResult(name=name, confidence=round(min(scores[name], 1.0), 2))


async def _js_globals(page: Any) -> set[str]:
    """Проверяет наличие характерных объектов в window."""
    names = sorted({name for values in CMS_JS_GLOBALS.values() for name in values})
    try:
        present = await page.evaluate(
            "(names) => names.filter((n) => typeof window[n] !== 'undefined')", names
        )
    except PlaywrightError:
        return set()
    return set(present)
