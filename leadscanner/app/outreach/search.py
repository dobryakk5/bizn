"""Поисковики для резолвера. Возвращают только список URL — проверка сайта не здесь.

Поисковик может ограничить частые запросы. Обходить это нельзя и не нужно:
провайдер уходит в паузу, а резолвер продолжает работать на угадывании домена.
"""
import asyncio
import base64
import html
import logging
import re
import time
from typing import Protocol
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; LeadScannerResolver/0.1)"
# после блокировки поисковик не трогаем столько секунд
BLOCK_COOLDOWN = 1800.0


class SearchBlocked(Exception):
    """Поисковик отказал (лимит, капча). Повторять сразу бессмысленно."""


class SearchProvider(Protocol):
    name: str

    async def search(self, query: str) -> list[str]: ...


class _Throttle:
    """Пауза между запросами и пауза после блокировки — общие на процесс."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval
        self._lock = asyncio.Lock()
        self._last = 0.0
        self.blocked_until = 0.0

    @property
    def blocked(self) -> bool:
        return time.monotonic() < self.blocked_until

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self.min_interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()

    def block(self) -> None:
        self.blocked_until = time.monotonic() + BLOCK_COOLDOWN


class DuckDuckGoSearch:
    """HTML-версия DuckDuckGo: без ключа.

    С IP hetz отвечает 202 (антибот) — там не работает; оставлен для запуска
    с машин, которые DuckDuckGo не ограничивает.
    """

    name = "duckduckgo"
    endpoint = "https://html.duckduckgo.com/html/"

    def __init__(self, client: httpx.AsyncClient, throttle: _Throttle) -> None:
        self.client = client
        self.throttle = throttle

    async def search(self, query: str) -> list[str]:
        if self.throttle.blocked:
            raise SearchBlocked("duckduckgo на паузе после блокировки")
        await self.throttle.wait()
        response = await self.client.post(
            self.endpoint, data={"q": query, "kl": "ru-ru"}, headers={"User-Agent": USER_AGENT}
        )
        if response.status_code in (202, 403, 429) or "anomaly" in response.text[:5000].lower():
            self.throttle.block()
            raise SearchBlocked(f"duckduckgo ответил {response.status_code}")
        response.raise_for_status()
        return parse_duckduckgo(response.text)


def parse_duckduckgo(page: str) -> list[str]:
    urls: list[str] = []
    for tag in re.findall(r"<a[^>]+class=\"[^\"]*result__a[^\"]*\"[^>]*>", page):
        match = re.search(r'href="([^"]+)"', tag)
        if not match:
            continue
        href = html.unescape(match.group(1))
        if "duckduckgo.com/l/" in href:
            target = parse_qs(urlparse(href if "://" in href else f"https:{href}").query).get("uddg")
            if not target:
                continue
            href = unquote(target[0])
        if href.startswith("http") and href not in urls:
            urls.append(href)
    return urls


class YandexSearch:
    """Yandex Cloud Search API v2 (v1 по адресу yandex.ru/search/xml закрыт).

    Нужны API-ключ сервисного аккаунта с ролью search-api.webSearch.user и
    folder id каталога.
    """

    name = "yandex"
    endpoint = "https://searchapi.api.cloud.yandex.net/v2/web/search"

    def __init__(self, client: httpx.AsyncClient, throttle: _Throttle) -> None:
        self.client = client
        self.throttle = throttle

    async def search(self, query: str) -> list[str]:
        if self.throttle.blocked:
            raise SearchBlocked("yandex на паузе после ошибки лимита")
        await self.throttle.wait()
        response = await self.client.post(
            self.endpoint,
            headers={"Authorization": f"Api-Key {settings.yandex_search_api_key}"},
            json={
                "query": {"searchType": "SEARCH_TYPE_RU", "queryText": query},
                "folderId": settings.yandex_search_folder_id,
                "responseFormat": "FORMAT_XML",
                "groupSpec": {"groupMode": "GROUP_MODE_FLAT", "groupsOnPage": "10", "docsInGroup": "1"},
            },
        )
        if response.status_code in (401, 403, 429):
            self.throttle.block()
            raise SearchBlocked(f"yandex ответил {response.status_code}: {response.text[:200]}")
        response.raise_for_status()
        xml = base64.b64decode(response.json().get("rawData") or b"").decode("utf-8", "replace")
        error = re.search(r"<error[^>]*>(.*?)</error>", xml, re.S)
        if error:
            raise SearchBlocked(f"yandex: {error.group(1).strip()[:200]}")
        return parse_yandex(xml)


def parse_yandex(xml: str) -> list[str]:
    urls: list[str] = []
    for raw in re.findall(r"<url>(.*?)</url>", xml, re.S):
        url = html.unescape(raw.strip())
        if url.startswith("http") and url not in urls:
            urls.append(url)
    return urls


_throttles: dict[str, _Throttle] = {}


def build_provider(client: httpx.AsyncClient) -> SearchProvider | None:
    """Провайдер по SEARCH_PROVIDER; None — поиск выключен или не настроен."""
    name = (settings.search_provider or "none").lower()
    if name in ("", "none"):
        return None
    throttle = _throttles.setdefault(name, _Throttle(settings.search_min_interval))
    if name == "duckduckgo":
        return DuckDuckGoSearch(client, throttle)
    if name == "yandex":
        if not (settings.yandex_search_api_key and settings.yandex_search_folder_id):
            logger.warning("yandex search is not configured, falling back to domain guessing")
            return None
        return YandexSearch(client, throttle)
    return None
