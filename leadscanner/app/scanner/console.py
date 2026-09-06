"""Сбор и классификация сообщений console и pageerror (ТЗ §16)."""
import logging
from typing import Any

from app.models.base import Severity
from app.scanner.patterns import (
    CONSOLE_IGNORE_PATTERNS,
    CRITICAL_JS_MARKERS,
    normalized_text,
)
from app.scanner.types import ConsoleEntry

logger = logging.getLogger(__name__)

# Сколько сообщений храним на страницу: остальное — повторы одного и того же.
MAX_ENTRIES_PER_PAGE = 50


class ConsoleCollector:
    """Слушает страницу и копит сообщения по текущему URL.

    Краулер переиспользует одну вкладку, поэтому сообщения привязываются к
    URL, который стоял в `current_url` в момент события.
    """

    def __init__(self) -> None:
        self.current_url: str = ""
        self._entries: list[ConsoleEntry] = []

    def attach(self, page: Any) -> None:
        page.on("console", self._on_console)
        page.on("pageerror", self._on_page_error)

    def drain(self) -> list[ConsoleEntry]:
        entries, self._entries = self._entries, []
        return entries

    def _on_console(self, message: Any) -> None:
        if message.type not in ("error", "warning"):
            return
        self._add(
            text=message.text,
            log_type=message.type,
            location=_format_location(message.location),
        )

    def _on_page_error(self, error: Any) -> None:
        # pageerror — это необработанное исключение, самый ценный сигнал
        self._add(text=str(error), log_type="pageerror", location=None)

    def _add(self, text: str, log_type: str, location: str | None) -> None:
        if len(self._entries) >= MAX_ENTRIES_PER_PAGE or is_noise(text):
            return
        self._entries.append(
            ConsoleEntry(
                page_url=self.current_url,
                message=text[:2000],
                log_type=log_type,
                severity=classify(text, log_type),
                location=location,
            )
        )


def is_noise(message: str) -> bool:
    """Шум браузера и расширений не должен становиться проблемой (ТЗ §56)."""
    lowered = normalized_text(message)
    return any(pattern in lowered for pattern in CONSOLE_IGNORE_PATTERNS)


def classify(message: str, log_type: str) -> Severity:
    """HIGH — необработанные исключения, ломающие поведение страницы (ТЗ §16)."""
    lowered = normalized_text(message)
    if log_type == "pageerror" or any(marker in lowered for marker in CRITICAL_JS_MARKERS):
        return Severity.HIGH
    if log_type == "error":
        return Severity.MEDIUM
    return Severity.LOW


def _format_location(location: dict[str, Any] | None) -> str | None:
    if not location or not location.get("url"):
        return None
    line = location.get("lineNumber")
    return f"{location['url']}:{line}" if line is not None else str(location["url"])
