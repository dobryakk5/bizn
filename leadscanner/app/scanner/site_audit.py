"""Ограниченная проверка SEO и скорости по результатам браузерного обхода."""

import asyncio
import re
from collections import defaultdict
from fnmatch import fnmatchcase
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from playwright.async_api import APIRequestContext, Error as PlaywrightError, Page, Response

from app.models.base import Severity
from app.scanner.browser import navigation_timings
from app.scanner.types import Issue, PageResult
from app.scanner.urls import has_action_query

MAX_LINKS_PER_PAGE = 400
MAX_LINK_PROBES = 30
MAX_CANONICAL_PROBES = 12
MAX_ROBOTS_ORIGINS = 3
AUDIT_TIMEOUT_SECONDS = 12
REQUEST_TIMEOUT_MS = 2_000

BOTS = ("googlebot", "yandex")
BROKEN_STATUSES = {404, 410}
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
SPEED_LIMITS_MS = {"ttfb_ms": 800, "dom_content_loaded_ms": 3_000, "load_event_ms": 5_000}

_ACTION_PATH = re.compile(
    r"(?:^|[/._-])(?:cart|basket|korzina|checkout|order|buy|add|remove|delete|submit|"
    r"logout|unsubscribe|ajax|api)(?:$|[/._-])",
    re.I,
)
_CANONICAL_HEADER = re.compile(
    r'<([^>]*)>((?:\s*;\s*[\w-]+(?:\s*=\s*(?:"(?:\\.|[^"\\])*"|[^\s;,]+))?)*)'
)
_CANONICAL_REL = re.compile(r'(?:^|;)\s*rel\s*=\s*(?:"([^"]*)"|([^\s;]+))', re.I)

_DOM_SIGNALS = """limit => ({
    links: Array.from(document.querySelectorAll('a[href]:not([download])'))
        .filter(a => a.getAttribute('href').trim() && !a.getAttribute('href').trim().startsWith('#'))
        .slice(0, limit).map(a => a.href),
    canonicals: Array.from(document.querySelectorAll('head link[rel]'))
        .filter(link => link.rel.toLowerCase().split(/\\s+/).includes('canonical'))
        .map(link => link.getAttribute('href')?.trim() ? link.href : ''),
    robots: Array.from(document.querySelectorAll('meta[name][content]'))
        .map(meta => [meta.name.toLowerCase().trim(), meta.content])
        .filter(([name]) => ['robots', 'googlebot', 'yandex'].includes(name)),
})"""


async def capture(page: Page, response: Response, result: PageResult) -> None:
    try:
        # После обычной диагностики loadEventEnd чаще доступен, чем сразу после goto.
        timings = await asyncio.wait_for(navigation_timings(page), timeout=2)
        result.ttfb_ms = timings.get("ttfb")
        result.load_event_ms = timings.get("load") or result.load_event_ms
        content_type = await response.header_value("content-type")
        result.robots_headers = await response.header_values("x-robots-tag")
        if content_type and not content_type.lower().startswith(("text/html", "application/xhtml+xml")):
            return

        signals = await asyncio.wait_for(page.evaluate(_DOM_SIGNALS, MAX_LINKS_PER_PAGE), timeout=2)
        result.audit_links = [url for raw in signals["links"] if (url := _url(raw))]
        canonical_headers = await response.header_values("link")
        result.canonical_urls = signals["canonicals"] + [
            _resolve(response.url, target) or ""
            for header in canonical_headers
            for target, params in _CANONICAL_HEADER.findall(header)
            if (rel := _CANONICAL_REL.search(params))
            and "canonical" in (rel[1] or rel[2]).lower().split()
        ]
        result.robots_meta = signals["robots"]
        result.audit_html = True
    except (PlaywrightError, TimeoutError):
        return


def _url(raw: str) -> str | None:
    try:
        parsed = urlsplit(raw)
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
            return None
        port = parsed.port
    except ValueError:
        return None
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    if port and (parsed.scheme, port) not in (("https", 443), ("http", 80)):
        host = f"{host}:{port}"
    return urlunsplit((parsed.scheme, host, parsed.path or "/", parsed.query, ""))


def _resolve(base: str, target: str) -> str | None:
    if not target.strip():
        return None
    try:
        return _url(urljoin(base, target))
    except ValueError:
        return None


def _origin(url: str) -> str:
    parsed = urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _probeable(url: str, origin: str) -> bool:
    parsed = urlsplit(url)
    return (
        _origin(url) == origin
        and not _ACTION_PATH.search(unquote(parsed.path))
        and not has_action_query(parsed.query)
    )


def _issue(kind: str, page: PageResult, title: str, description: str, **evidence) -> Issue:
    return Issue(
        issue_type=kind,
        severity={
            "BROKEN_LINK": Severity.MEDIUM,
            "CANONICAL_MISSING": Severity.INFO,
        }.get(kind, Severity.LOW),
        title=title,
        description=description,
        confidence=1.0,
        evidence={"page": page.final_url or page.url, **evidence},
        page_url=page.url,
    )


async def inspect(request: APIRequestContext, pages: list[PageResult]) -> list[Issue]:
    findings: list[Issue] = []
    observed: dict[str, tuple[int, str]] = {}
    links: dict[str, list[PageResult]] = defaultdict(list)
    canonicals: list[tuple[PageResult, str, str]] = []
    index_pages: dict[str, list[tuple[PageResult, str]]] = defaultdict(list)
    for page in pages:
        final = _url(page.final_url or page.url)
        if final is None or page.http_status is None:
            continue
        observed[final] = (page.http_status, final)
        if requested := _url(page.url):
            observed[requested] = (page.http_status, final)
        if not page.ok:
            continue
        _inspect_speed(page, findings)
        origin = _origin(final)
        for link in dict.fromkeys(page.audit_links):
            if _probeable(link, origin):
                links[link].append(page)
        if target := _inspect_canonical(page, findings):
            if target != final and _probeable(target, origin):
                canonicals.append((page, target, origin))
        _inspect_noindex(page, findings)
        index_pages[origin].append((page, final))

    # Переиспользуем результаты браузерной навигации и ограничиваем число
    # дополнительных запросов. Превышение бюджета не превращается в ошибку сайта.
    cache: dict[str, tuple[int, str] | None] = dict(observed)

    async def status(url: str, origin: str) -> tuple[int, str] | None:
        if url not in cache:
            cache[url] = await _head(request, url, origin)
        return cache[url]

    def record_broken(link: str, sources: list[PageResult], result: tuple[int, str] | None) -> None:
        if result and result[0] in BROKEN_STATUSES:
            findings.append(_issue(
                "BROKEN_LINK", sources[0], f"Битая внутренняя ссылка (HTTP {result[0]})",
                "Адрес по ссылке или её конечный адрес возвращает HTTP 404 или 410.",
                target=link, final_url=result[1], status=result[0],
                method="GET" if link in observed else "HEAD",
                source_pages=[page.final_url or page.url for page in sources],
            ))

    for link, sources in links.items():
        record_broken(link, sources, observed.get(link))

    try:
        async with asyncio.timeout(AUDIT_TIMEOUT_SECONDS):
            for origin, origin_pages in list(index_pages.items())[:MAX_ROBOTS_ORIGINS]:
                rules = await _robots_rules(request, origin)
                for page, final in origin_pages:
                    if blocked := _blocked_bots(rules, final):
                        findings.append(_issue(
                            "ROBOTS_DISALLOW", page, "Обход страницы ограничен в robots.txt",
                            "Указанные роботы не могут обходить эту страницу по правилам robots.txt.",
                            bots=blocked, robots_url=f"{origin}/robots.txt",
                        ))

            checked_canonicals: set[str] = set()
            for page, target, origin in canonicals:
                if target not in cache:
                    if len(checked_canonicals) >= MAX_CANONICAL_PROBES:
                        continue
                    checked_canonicals.add(target)
                result = await status(target, origin)
                if not result:
                    continue
                code, destination = result
                if code in BROKEN_STATUSES or 500 <= code < 600 or destination != target or code in REDIRECT_STATUSES:
                    findings.append(_issue(
                        "CANONICAL_TARGET", page, f"Canonical ведёт на ошибку или редирект (HTTP {code})",
                        "Canonical указывает на адрес с HTTP 404/410, ошибкой сервера или перенаправлением.",
                        target=target, final_url=destination, status=code,
                        method="GET" if target in observed else "HEAD",
                    ))

            unchecked = ((url, sources) for url, sources in links.items() if url not in observed)
            for index, (link, sources) in enumerate(unchecked):
                if index == MAX_LINK_PROBES:
                    break
                record_broken(link, sources, await status(link, _origin(link)))
    except TimeoutError:
        pass
    return findings


async def _head(request: APIRequestContext, url: str, origin: str) -> tuple[int, str] | None:
    for _ in range(4):
        try:
            response = await request.head(url, timeout=REQUEST_TIMEOUT_MS, max_redirects=0)
        except PlaywrightError:
            return None
        code, location = response.status, response.headers.get("location")
        await response.dispose()
        if code not in REDIRECT_STATUSES or not location:
            return code, url
        target = _resolve(url, location)
        if target is None or not _probeable(target, origin) or target == url:
            return code, url
        url = target
    return code, url


def _inspect_canonical(page: PageResult, findings: list[Issue]) -> str | None:
    if not page.canonical_urls:
        if page.audit_html:
            findings.append(_issue(
                "CANONICAL_MISSING", page, "Canonical не указан",
                "HTML и HTTP-заголовок Link не указывают предпочтительный URL.",
            ))
        return None
    targets = {_url(value) for value in page.canonical_urls}
    if None in targets or len(targets) > 1:
        findings.append(_issue(
            "CANONICAL_CONFLICT", page, "Некорректный или противоречивый canonical",
            "В HTML или HTTP-заголовке Link найден пустой, некорректный или конфликтующий canonical.",
            declared=page.canonical_urls,
        ))
        return None
    return targets.pop()


def _inspect_noindex(page: PageResult, findings: list[Issue]) -> None:
    signals: dict[str, list[str]] = defaultdict(list)
    for name, value in page.robots_meta:
        if _has_noindex(value):
            signals[name].append("meta")
    for value in page.robots_headers:
        # Указание робота действует и на следующие директивы в той же строке.
        agent = "robots"
        for part in value.lower().split(","):
            if (match := re.fullmatch(r"\s*([\w-]+)\s*:\s*(.+)", part)) and match[1] not in (
                "max-snippet", "max-video-preview", "max-image-preview", "unavailable_after"
            ):
                agent, part = match.groups()
            if agent in ("robots", *BOTS) and _has_noindex(part):
                signals[agent].append("X-Robots-Tag")
    if signals:
        findings.append(_issue(
            "PAGE_NOINDEX", page, "Для страницы задан noindex",
            "Страница содержит директиву исключения из поиска. Настройка может быть намеренной.",
            directives={name: list(dict.fromkeys(sources)) for name, sources in signals.items()},
        ))


def _has_noindex(value: str) -> bool:
    return bool({"noindex", "none"} & set(re.split(r"[\s,]+", value.lower().strip())))


async def _robots_rules(
    request: APIRequestContext, origin: str
) -> dict[str, list[tuple[str, bool]]]:
    url = f"{origin}/robots.txt"
    for _ in range(4):
        try:
            response = await request.get(url, timeout=REQUEST_TIMEOUT_MS, max_redirects=0)
        except PlaywrightError:
            return {}
        try:
            if response.status == 200:
                return _parse_robots((await response.body())[:512_000].decode("utf-8-sig", "replace"))
            if response.status not in REDIRECT_STATUSES or not response.headers.get("location"):
                return {}
            target = _resolve(url, response.headers["location"])
            # Для GET разрешён только сам служебный файл, включая переход HTTP → HTTPS.
            if target == url or target not in (
                f"{origin}/robots.txt", f"{origin.replace('http:', 'https:', 1)}/robots.txt"
            ):
                return {}
            url = target
        except PlaywrightError:
            return {}
        finally:
            await response.dispose()
    return {}


def _parse_robots(text: str) -> dict[str, list[tuple[str, bool]]]:
    rules: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    agents: list[str] = []
    had_rule = False
    for line in text.splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent" and value:
            if had_rule:
                agents = []
            agents.append(value.lower())
            had_rule = False
        elif key in ("allow", "disallow") and agents:
            had_rule = True
            for agent in agents:
                rules[agent]
                if value.startswith("/"):
                    rules[agent].append((_robots_path(value), key == "allow"))
    return rules


def _robots_path(value: str) -> str:
    def normalize(match: re.Match[str]) -> str:
        char = chr(int(match[0][1:], 16))
        return char if char.isascii() and (char.isalnum() or char in "-._~") else match[0].upper()

    return re.sub(r"%[0-9a-fA-F]{2}", normalize, quote(value, safe="/%*?$&=:@+,;!~'()-._"))


def _blocked_bots(rules: dict[str, list[tuple[str, bool]]], url: str) -> dict[str, str]:
    parsed = urlsplit(url)
    path = _robots_path(parsed.path + (f"?{parsed.query}" if parsed.query else ""))
    blocked = {}
    for bot in BOTS:
        agents = ("yandexbot", "yandex", "*") if bot == "yandex" else ("googlebot", "*")
        bot_rules = next((rules[agent] for agent in agents if agent in rules), [])
        matching = []
        for rule, allow in bot_rules:
            pattern = rule.replace("[", "[[]").replace("?", "[?]")
            if fnmatchcase(path, pattern[:-1] if rule.endswith("$") else f"{pattern}*"):
                matching.append((len(rule.rstrip("$").replace("*", "")), allow, rule))
        if matching:
            _, allow, rule = max(matching)
            if not allow:
                blocked[bot] = rule
    return blocked


def _inspect_speed(page: PageResult, findings: list[Issue]) -> None:
    metrics = {name: getattr(page, name) for name in SPEED_LIMITS_MS}
    exceeded = {
        name: limit for name, limit in SPEED_LIMITS_MS.items()
        if metrics[name] is not None and metrics[name] > limit
    }
    if exceeded:
        findings.append(_issue(
            "SLOW_PAGE", page, "Медленная загрузка страницы",
            "Один или несколько браузерных замеров превысили порог диагностики.",
            timings_ms=metrics, thresholds_ms=exceeded,
        ))
