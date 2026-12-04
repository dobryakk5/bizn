"""Поиск официального сайта кандидата по ИНН и названию.

Порядок: сначала проверяем домены, угаданные по названию (бесплатно), затем —
если подключён поисковик и уверенности не хватило — результаты поиска.
Каждый адрес проверяется одинаково: открываем главную и до четырёх страниц
контактов/реквизитов и ищем ИНН, название и регион.

ИНН в тексте сайта — то же доказательство, которое человек ищет руками
(pilot/README.md): по нему сайт утверждается автоматически.
"""
import asyncio
import logging
import re
import socket
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from app.config import settings
from app.outreach.names import (
    guess_hosts,
    name_tokens,
    normalize_text,
    region_stems,
    search_name,
    translit_variants,
)
from app.outreach.search import SearchBlocked, SearchProvider
from app.scanner.urls import extract_domain

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; LeadScannerResolver/0.1)"
MAX_EXTRA_PAGES = 4
MAX_SEARCH_RESULTS = 6
MAX_HTML_BYTES = 1_500_000

# Справочники, агрегаторы, соцсети и площадки: ИНН компании там есть, но это
# не её сайт.
BLOCKED_DOMAINS = frozenset({
    "rusprofile.ru", "list-org.com", "checko.ru", "zachestnyibiznes.ru", "sbis.ru", "audit-it.ru",
    "kontur.ru", "focus.kontur.ru", "spark-interfax.ru", "e-ecolog.ru", "orgpage.ru", "egrul.nalog.ru",
    "nalog.ru", "nalog.gov.ru", "rbc.ru", "companies.rbc.ru", "vk.com", "ok.ru", "t.me", "telegram.me",
    "youtube.com", "hh.ru", "avito.ru", "2gis.ru", "yandex.ru", "ya.ru", "google.com", "google.ru",
    "wikipedia.org", "zoon.ru", "yell.ru", "flamp.ru", "pulscen.ru", "tiu.ru", "satu.kz", "prom.ua",
    "b2b-center.ru", "zakupki.gov.ru", "bo.nalog.ru", "vbankcenter.ru", "synapsenet.ru", "rusprofile.com",
    "excheck.pro", "ogrn.online", "spravker.ru", "cataloxy.ru", "kartoteka.ru", "fek.ru", "bizly.ru",
    "companium.ru", "datanewton.ru", "saby.ru", "tenderguru.ru", "russiaexport.ru", "mail.ru",
    "dzen.ru", "pikabu.ru", "otzovik.com", "irecommend.ru", "rosstat.gov.ru", "gosuslugi.ru",
})
_BLOCKED_SUFFIXES = (".gov.ru", ".edu.ru")

_CONTACT_LINK_RE = re.compile(
    r"contact|kontakt|rekviz|requisit|about|o-kompan|o_kompan|company|контакт|реквизит|о компании|о нас",
    re.I,
)
_FALLBACK_PATHS = ("/contacts/", "/kontakty/", "/rekvizity/", "/about/")
_INN_LABELED_RE = re.compile(r"инн\D{0,15}?(\d{10}|\d{12})(?!\d)", re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>", re.I | re.S)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_LINK_RE = re.compile(r"<a\s[^>]*href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
_META_CHARSET_RE = re.compile(rb"<meta[^>]+charset=[\"']?([a-zA-Z0-9_-]+)", re.I)


@dataclass(slots=True)
class CandidateInfo:
    inn: str
    company_name: str
    region: str | None = None


@dataclass(slots=True)
class SiteCheck:
    url: str
    final_url: str | None = None
    domain: str | None = None
    confidence: float = 0.0
    signals: list[str] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)
    error: str | None = None
    source: str = "guess"

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "final_url": self.final_url,
            "domain": self.domain,
            "confidence": self.confidence,
            "signals": self.signals,
            "pages": self.pages,
            "error": self.error,
            "source": self.source,
        }


@dataclass(slots=True)
class ResolveOutcome:
    url: str | None
    confidence: float
    evidence: dict[str, Any]


def is_blocked_domain(domain: str) -> bool:
    return domain in BLOCKED_DOMAINS or any(
        domain.endswith(f".{blocked}") for blocked in BLOCKED_DOMAINS
    ) or domain.endswith(_BLOCKED_SUFFIXES)


def decode_html(content: bytes, header_charset: str | None) -> str:
    """Кодировка из заголовка → из <meta> → utf-8, а при мусоре — cp1251.

    Старые российские сайты отдают windows-1251 без charset в заголовке.
    """
    charset = header_charset
    if not charset:
        match = _META_CHARSET_RE.search(content[:4096])
        charset = match.group(1).decode() if match else None
    if charset:
        try:
            return content.decode(charset, errors="replace")
        except LookupError:
            pass
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        # байты cp1251 почти никогда не складываются в валидный UTF-8
        return content.decode("cp1251", errors="replace")


def page_text(html: str) -> str:
    title = _TITLE_RE.search(html)
    body = _TAG_RE.sub(" ", _SCRIPT_RE.sub(" ", html))
    text = f"{title.group(1) if title else ''} {body}"
    return re.sub(r"\s+", " ", text.replace("&nbsp;", " ").replace("&quot;", '"'))


def score_site(
    candidate: CandidateInfo, domain: str, texts: list[str]
) -> tuple[float, list[str]]:
    """Уверенность, что сайт принадлежит компании, и сигналы, на которых она основана."""
    joined = normalize_text(" ".join(texts))
    signals: list[str] = []

    labeled_inns = {m for m in _INN_LABELED_RE.findall(joined)}
    if len(labeled_inns - {candidate.inn}) >= 3:
        # на одной странице реквизиты многих компаний — справочник, а не их сайт
        return 0.0, ["aggregator: на сайте реквизиты нескольких компаний"]

    inn_found = re.search(rf"(?<!\d){re.escape(candidate.inn)}(?!\d)", joined) is not None
    if inn_found:
        signals.append(f"ИНН {candidate.inn} найден на сайте")

    tokens = name_tokens(candidate.company_name)
    # Название целиком, слова подряд через пробел/дефис/кавычки: «мидель-судостроитель».
    # Одно слово из многословного названия («энергия», «транс») — слабый сигнал:
    # такие слова есть в тысячах названий и доменов.
    phrase = r"[\s\-«»\"'.]*".join(re.escape(t) for t in tokens)
    phrase_found = bool(tokens) and re.search(rf"(?<![а-яa-z0-9]){phrase}(?![а-яa-z0-9])", joined) is not None
    word_found = False
    if phrase_found:
        signals.append(f"название «{' '.join(tokens)}» в тексте")
    else:
        for token in sorted((t for t in tokens if len(t) >= 4), key=len, reverse=True):
            if re.search(rf"(?<![а-яa-z0-9]){re.escape(token)}(?![а-яa-z0-9])", joined):
                word_found = True
                signals.append(f"в тексте только часть названия: «{token}»")
                break

    label = _domain_label(domain)
    domain_match = any(
        len(variant) >= 3 and variant in label
        for token in tokens
        for variant in (token, *translit_variants(token))
    )
    if domain_match:
        signals.append(f"домен {domain} совпадает с названием")

    region_found = any(stem in joined for stem in region_stems(candidate.region))
    if region_found:
        signals.append(f"регион «{candidate.region}» в тексте")

    if inn_found:
        confidence = 0.95 + (0.02 if phrase_found else 0) + (0.02 if domain_match else 0)
    elif phrase_found:
        confidence = 0.45 + (0.25 if region_found else 0) + (0.15 if domain_match else 0)
    elif word_found and region_found and domain_match:
        confidence = 0.45
    elif word_found and (region_found or domain_match):
        confidence = 0.3
    elif word_found or domain_match:
        confidence = 0.2
    else:
        confidence = 0.0
    return round(min(confidence, 0.99), 2), signals


def _domain_label(domain: str) -> str:
    """Первая метка домена; кириллический .рф приходит как xn--… и декодируется."""
    label = domain.split(".")[0]
    if label.startswith("xn--"):
        try:
            return label.encode().decode("idna")
        except UnicodeError:
            return label
    return label


class SiteResolver:
    def __init__(self, client: httpx.AsyncClient, search: SearchProvider | None = None) -> None:
        self.client = client
        self.search = search

    async def resolve(self, candidate: CandidateInfo) -> ResolveOutcome:
        checks: list[SiteCheck] = []
        notes: list[str] = []
        seen: set[str] = set()

        guesses = [host for host in guess_hosts(candidate.company_name) if await _resolves(host)]
        checks += await self._check_many([f"https://{host}/" for host in guesses], seen, "guess", candidate)

        best = _best(checks)
        if (best is None or best.confidence < settings.resolver_auto_approve_confidence) and self.search:
            for query in _queries(candidate):
                try:
                    results = await self.search.search(query)
                except SearchBlocked as exc:
                    notes.append(str(exc))
                    break
                except httpx.HTTPError as exc:
                    notes.append(f"поиск: {exc.__class__.__name__}")
                    break
                urls = _site_roots(results)
                checks += await self._check_many(urls, seen, self.search.name, candidate)
                best = _best(checks)
                if best and best.confidence >= settings.resolver_auto_approve_confidence:
                    break

        best = _best(checks)
        evidence = {
            "best": best.as_dict() if best else None,
            "tried": [c.as_dict() for c in sorted(checks, key=lambda c: -c.confidence)][:15],
            "guessed_hosts": guesses,
            "search_provider": self.search.name if self.search else None,
            "notes": notes,
        }
        if best is None or best.confidence <= 0:
            return ResolveOutcome(None, 0.0, evidence)
        return ResolveOutcome(best.final_url or best.url, best.confidence, evidence)

    async def _check_many(
        self, urls: list[str], seen: set[str], source: str, candidate: CandidateInfo
    ) -> list[SiteCheck]:
        fresh = []
        for url in urls:
            try:
                domain = extract_domain(url)
            except ValueError:
                continue
            if domain in seen or is_blocked_domain(domain):
                continue
            seen.add(domain)
            fresh.append(url)
        return list(await asyncio.gather(*(self._check(url, source, candidate) for url in fresh)))

    async def _check(self, url: str, source: str, candidate: CandidateInfo) -> SiteCheck:
        check = SiteCheck(url=url, source=source)
        home = await self._fetch(url)
        if isinstance(home, str):
            check.error = home
            return check
        final_url, html = home
        try:
            check.domain = extract_domain(final_url)
        except ValueError:
            check.error = f"некорректный адрес после редиректа: {final_url}"
            return check
        if is_blocked_domain(check.domain):
            check.error = f"редирект на справочник {check.domain}"
            return check
        check.final_url = final_url
        check.pages.append(final_url)
        texts = [page_text(html)]

        for extra in _extra_pages(final_url, html, check.domain):
            if len(check.pages) > MAX_EXTRA_PAGES:
                break
            page = await self._fetch(extra)
            if isinstance(page, str):
                continue
            check.pages.append(page[0])
            texts.append(page_text(page[1]))
            if candidate.inn in texts[-1]:
                break

        check.confidence, check.signals = score_site(candidate, check.domain, texts)
        return check

    async def _fetch(self, url: str) -> tuple[str, str] | str:
        try:
            response = await self.client.get(url, follow_redirects=True)
        except httpx.HTTPError as exc:
            return f"{exc.__class__.__name__}: {str(exc)[:120]}"
        if response.status_code >= 400:
            return f"HTTP {response.status_code}"
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type and content_type:
            return f"не HTML: {content_type[:60]}"
        return str(response.url), decode_html(response.content[:MAX_HTML_BYTES], response.charset_encoding)


def build_client() -> httpx.AsyncClient:
    proxy = settings.sources_proxy_url or None
    return httpx.AsyncClient(
        timeout=settings.resolver_http_timeout,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "ru,en;q=0.5"},
        proxy=proxy,
        verify=False,  # у малых сайтов часто просроченные сертификаты; сайт мы только читаем
        limits=httpx.Limits(max_connections=20),
    )


async def _resolves(host: str) -> bool:
    """DNS-проверка до HTTP: несуществующий домен отсекается за миллисекунды."""
    try:
        idna_host = host.encode("idna").decode()
        await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(idna_host, 443, type=socket.SOCK_STREAM), timeout=5
        )
        return True
    except (OSError, UnicodeError, TimeoutError):
        return False


def _best(checks: list[SiteCheck]) -> SiteCheck | None:
    scored = [c for c in checks if c.error is None]
    if not scored:
        return None
    # при равной уверенности — короче домен: бренд, а не дилер
    return max(scored, key=lambda c: (c.confidence, -len(c.domain or "")))


def _queries(candidate: CandidateInfo) -> list[str]:
    name = search_name(candidate.company_name)
    city = (candidate.region or "").replace("обл.", "").replace("г.", "").strip()
    return [f"{name} ИНН {candidate.inn}", f"{name} {city} официальный сайт".strip()]


def _site_roots(urls: list[str]) -> list[str]:
    roots: list[str] = []
    for url in urls[: MAX_SEARCH_RESULTS * 2]:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        root = f"{parsed.scheme}://{parsed.netloc}/"
        if root not in roots:
            roots.append(root)
        if len(roots) >= MAX_SEARCH_RESULTS:
            break
    return roots


def _extra_pages(base_url: str, html: str, domain: str) -> list[str]:
    links: list[str] = []
    for href, text in _LINK_RE.findall(html):
        if not (_CONTACT_LINK_RE.search(href) or _CONTACT_LINK_RE.search(_TAG_RE.sub(" ", text))):
            continue
        absolute = urljoin(base_url, href.strip())
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https"):
            continue
        try:
            if extract_domain(absolute) != domain:
                continue
        except ValueError:
            continue
        clean = absolute.split("#")[0]
        if clean not in links and clean.rstrip("/") != base_url.rstrip("/"):
            links.append(clean)
    if not links:
        links = [urljoin(base_url, path) for path in _FALLBACK_PATHS]
    return links[:MAX_EXTRA_PAGES]
