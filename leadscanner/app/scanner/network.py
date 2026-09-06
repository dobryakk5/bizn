"""Сбор релевантной части network и оценка серьёзности сбоев (ТЗ §17, §35)."""
import logging
from typing import Any
from urllib.parse import urlparse

from app.models.base import Severity
from app.scanner.patterns import (
    CONVERSION_PATH_MARKERS,
    NETWORK_IGNORE_PATTERNS,
    THIRD_PARTY_IGNORE_HOSTS,
)
from app.scanner.types import NetworkEntry
from app.scanner.urls import same_site

logger = logging.getLogger(__name__)

# Типы ресурсов, которые вообще имеет смысл хранить (ТЗ §35).
KEPT_RESOURCE_TYPES = frozenset({"document", "script", "xhr", "fetch"})

MAX_ENTRIES_PER_PAGE = 150
# Тела скриптов нужны детектору целей Метрики; больше 512 КБ не берём
MAX_SCRIPT_BODY = 512 * 1024


class NetworkCollector:
    """Копит запросы текущей страницы и попутно тела своих JS-файлов.

    Тела нужны, чтобы найти вызовы reachGoal в подключённых скриптах, а не
    только в inline-разметке (ТЗ §22).
    """

    def __init__(
        self,
        domain: str,
        capture_scripts: bool = True,
        blocked_urls: set[tuple[str, str]] | None = None,
    ) -> None:
        self.domain = domain
        self.capture_scripts = capture_scripts
        # (url, method) из ContextGuard — обновляется в реальном времени,
        # поэтому держим ссылку на тот же set, а не копию.
        self.blocked_urls = blocked_urls if blocked_urls is not None else set()
        self.current_url: str = ""
        self._entries: list[NetworkEntry] = []
        self._script_bodies: dict[str, str] = {}

    def attach(self, page: Any) -> None:
        page.on("requestfailed", self._on_request_failed)
        page.on("response", self._on_response)

    def drain(self) -> list[NetworkEntry]:
        entries, self._entries = self._entries, []
        return entries

    @property
    def script_bodies(self) -> dict[str, str]:
        return self._script_bodies

    def resource_urls(self) -> list[str]:
        """Все URL, которые страница запрашивала — по ним определяются CMS и аналитика."""
        return [entry.url for entry in self._entries]

    def _on_request_failed(self, request: Any) -> None:
        # Запрос, который мы сами заблокировали ради безопасности (ТЗ §7, §15),
        # — не сбой сайта. Сверяем по самому URL, а не по тексту причины:
        # Chromium на один и тот же abort() шлёт requestfailed ДВАЖДЫ с
        # разными формулировками (наблюдалось и "ERR_BLOCKED_BY_CLIENT.Inspector",
        # и "ERR_CONNECTION_REFUSED" для одного и того же запроса) — гоняться
        # за очередной строкой ошибки менее надёжно, чем спросить источник
        # правды напрямую.
        if (request.url, request.method.upper()) in self.blocked_urls:
            return
        failure = request.failure or ""
        if "blocked_by_client" in failure.lower():
            return
        self._add(
            url=request.url,
            method=request.method,
            resource_type=request.resource_type,
            status=None,
            failed=True,
            failure_reason=failure,
        )

    def _on_response(self, response: Any) -> None:
        request = response.request
        self._add(
            url=response.url,
            method=request.method,
            resource_type=request.resource_type,
            status=response.status,
            failed=False,
            failure_reason=None,
        )
        if (
            self.capture_scripts
            and request.resource_type == "script"
            and response.status == 200
            and same_site(response.url, self.domain)
            and len(self._script_bodies) < 40
        ):
            # тело забираем лениво: обращение к body() здесь заблокировало бы обработчик
            self._script_bodies.setdefault(response.url, "")

    def _add(
        self,
        url: str,
        method: str,
        resource_type: str | None,
        status: int | None,
        failed: bool,
        failure_reason: str | None,
    ) -> None:
        if len(self._entries) >= MAX_ENTRIES_PER_PAGE:
            return
        third_party = not same_site(url, self.domain)
        keep = (
            resource_type in KEPT_RESOURCE_TYPES
            or failed
            or (status is not None and status >= 400)
        )
        if not keep:
            return

        self._entries.append(
            NetworkEntry(
                page_url=self.current_url,
                url=url,
                method=method,
                resource_type=resource_type,
                status=status,
                failed=failed,
                failure_reason=failure_reason,
                is_third_party=third_party,
                severity=classify(url, status, failed, third_party),
            )
        )


def is_noise(url: str, third_party: bool) -> bool:
    """Отсекает то, что не говорит о работоспособности сайта (ТЗ §56)."""
    lowered = url.lower()
    if any(pattern in lowered for pattern in NETWORK_IGNORE_PATTERNS):
        return True
    if third_party:
        host = urlparse(lowered).netloc
        return any(ignored in host for ignored in THIRD_PARTY_IGNORE_HOSTS)
    return False


def is_conversion_path(url: str) -> bool:
    """Запрос обслуживает заявку — сбой здесь бьёт по деньгам (ТЗ §17)."""
    path = urlparse(url.lower()).path
    return any(marker in path for marker in CONVERSION_PATH_MARKERS)


def classify(url: str, status: int | None, failed: bool, third_party: bool) -> Severity:
    if is_noise(url, third_party):
        return Severity.INFO
    if third_party:
        # чужой сервис упал — это не проблема компании
        return Severity.LOW if (failed or (status or 0) >= 400) else Severity.INFO

    if status is not None and status >= 500:
        return Severity.CRITICAL if is_conversion_path(url) else Severity.HIGH
    if status is not None and status >= 400:
        return Severity.HIGH if is_conversion_path(url) else Severity.MEDIUM
    if failed:
        return Severity.HIGH if is_conversion_path(url) else Severity.MEDIUM
    return Severity.INFO
