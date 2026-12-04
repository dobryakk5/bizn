"""Невзаимодействующий mobile-аудит ключевых страниц (ТЗ §53)."""
import logging
from typing import Any

from playwright.async_api import Error as PlaywrightError

from app.config import settings
from app.models.base import PageType
from app.scanner.browser import close_browser_resource, navigate
from app.scanner.types import PageResult

logger = logging.getLogger(__name__)

_PRIORITY = {
    PageType.HOME: 0,
    PageType.FORM_PAGE: 1,
    PageType.PRODUCT: 2,
    PageType.SERVICE: 3,
    PageType.CONTACTS: 4,
}


async def inspect(context: Any, pages: list[PageResult]) -> list[dict[str, Any]]:
    """Осматривает до трёх приоритетных страниц в mobile viewport.

    Фиксируем только наблюдаемые DOM-факты: overflow и видимые CTA/поля,
    которые обрезаны или перекрыты. Никаких кликов и заполнения форм.
    """
    findings: list[dict[str, Any]] = []
    chosen = _choose_pages(pages)
    page = await context.new_page()
    try:
        for item in chosen:
            url = item.final_url or item.url
            nav = await navigate(page, url)
            if nav.error:
                findings.append({"url": url, "kind": "navigation_error", "detail": nav.error})
                continue
            try:
                snapshot = await page.evaluate(_MOBILE_SNAPSHOT)
            except PlaywrightError as exc:
                findings.append({"url": page.url, "kind": "inspection_error", "detail": str(exc)[:300]})
                continue
            findings.extend(_to_findings(page.url, snapshot))
    finally:
        await close_browser_resource(page)
    return findings


def _choose_pages(pages: list[PageResult]) -> list[PageResult]:
    unique: dict[str, PageResult] = {}
    for page in sorted(pages, key=lambda item: (_PRIORITY.get(item.page_type, 10), item.depth)):
        if not page.ok:
            continue
        unique.setdefault(page.final_url or page.url, page)
        if len(unique) >= settings.mobile_max_pages:
            break
    return list(unique.values())


def _to_findings(url: str, snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    overflow = int(snapshot.get("overflow_px") or 0)
    if overflow > 8:
        findings.append(
            {
                "url": url,
                "kind": "horizontal_overflow",
                "overflow_px": overflow,
                "viewport_width": snapshot.get("viewport_width"),
                "critical": False,
            }
        )
    for element in snapshot.get("critical_elements") or []:
        if element.get("clipped") or element.get("obscured"):
            findings.append(
                {
                    "url": url,
                    "kind": "important_element_clipped" if element.get("clipped") else "important_element_obscured",
                    "element": element.get("label"),
                    "element_type": element.get("type"),
                    "rect": element.get("rect"),
                    "critical": True,
                }
            )
    return findings


_MOBILE_SNAPSHOT = """() => {
  const width = window.innerWidth;
  const root = document.documentElement;
  const overflow = Math.max(0, Math.max(root.scrollWidth, document.body?.scrollWidth || 0) - width);
  const cta = /получить|заказать|заявк|консультац|рассчит|коммерческ|отправить|обратн.*звон/i;
  const isVisible = (el) => {
    const style = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) > 0 && r.width > 2 && r.height > 2;
  };
  const candidates = [...document.querySelectorAll('button, a, [role="button"], input[type="submit"], input[type="button"], input[type="tel"], input[type="email"]')]
    .filter((el) => {
      const label = (el.innerText || el.value || el.getAttribute('aria-label') || el.placeholder || '').trim();
      return el.matches('input[type="tel"], input[type="email"]') || cta.test(label);
    })
    .filter(isVisible)
    .slice(0, 40)
    .map((el) => {
      const r = el.getBoundingClientRect();
      const cx = Math.min(Math.max(r.left + r.width / 2, 1), width - 1);
      const cy = Math.min(Math.max(r.top + r.height / 2, 1), window.innerHeight - 1);
      const atPoint = document.elementFromPoint(cx, cy);
      return {
        type: el.tagName.toLowerCase(),
        label: (el.innerText || el.value || el.getAttribute('aria-label') || el.placeholder || '').trim().slice(0, 120),
        rect: {left: Math.round(r.left), right: Math.round(r.right), top: Math.round(r.top), bottom: Math.round(r.bottom)},
        clipped: r.left < -2 || r.right > width + 2,
        obscured: r.bottom > 0 && r.top < window.innerHeight && !!atPoint && !el.contains(atPoint),
      };
    });
  return {viewport_width: width, overflow_px: overflow, critical_elements: candidates};
}"""
