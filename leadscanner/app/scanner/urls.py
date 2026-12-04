"""Нормализация URL и доменов. Общая для импорта компаний и краулера."""
import re
from urllib.parse import unquote, urlparse, urlunparse

from app.scanner.patterns import SKIP_EXTENSIONS, SKIP_PATH_PATTERNS, SKIP_SCHEMES

# Домены второго уровня, у которых регистрируемая часть — третий уровень.
# Хост: домен с точкой (в том числе кириллический .рф), localhost или IP.
# Всё остальное — опечатка в CSV.
_HOST_RE = re.compile(r"^(localhost|\d{1,3}(\.\d{1,3}){3}|[^\s./:@]+(\.[^\s./:@]+)+)$")

_IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_ACTION_QUERY = re.compile(
    r"(?:^|[&;])(?:action|do|add|remove|delete|submit|order|buy|add.to.cart|add2basket)"
    r"(?:=|&|;|$)",
    re.I,
)

_MULTI_LEVEL_SUFFIXES = {
    "com.ru", "net.ru", "org.ru", "pp.ru", "msk.ru", "spb.ru",
    "co.uk", "org.uk", "com.ua", "co.il",
}


def normalize_url(raw: str) -> str:
    """Приводит пользовательский ввод к абсолютному URL со схемой."""
    value = (raw or "").strip()
    if not value:
        raise ValueError("пустой URL")
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"неподдерживаемая схема: {parsed.scheme}")
    host = parsed.netloc.split("@")[-1].split(":")[0]
    if not _HOST_RE.match(host):
        raise ValueError(f"не похоже на доменное имя: {parsed.netloc!r}")
    return urlunparse(parsed._replace(fragment=""))


def extract_domain(url: str) -> str:
    """Регистрируемый домен без www и порта."""
    host = urlparse(normalize_url(url)).netloc.lower()
    host = host.split("@")[-1].split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    if _IP_RE.match(host) or host == "localhost":
        # у IP нет регистрируемого домена — обрезать метки нельзя
        return host
    parts = host.split(".")
    if len(parts) > 2:
        tail_two = ".".join(parts[-2:])
        keep = 3 if tail_two in _MULTI_LEVEL_SUFFIXES else 2
        host = ".".join(parts[-keep:])
    return host


def same_site(url: str, domain: str) -> bool:
    """Ссылка ведёт на тот же сайт (сам домен или его поддомен)."""
    try:
        host = urlparse(url).netloc.lower().split(":")[0]
    except ValueError:
        return False
    if host.startswith("www."):
        host = host[4:]
    return host == domain or host.endswith(f".{domain}")


def canonical_key(url: str) -> str:
    """Ключ дедупликации: без схемы, www, query, fragment и хвостового слэша.

    Query отбрасываем сознательно: на большинстве сайтов `?page=2` и
    `?sort=price` — это тот же шаблон страницы, а бюджет страниц мал (ТЗ §5).
    """
    parsed = urlparse(url)
    host = parsed.netloc.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/") or "/"
    return f"{host}{path}"


def is_crawlable(url: str, domain: str) -> bool:
    """Отсекает то, что не является полезной для нас страницей сайта."""
    lowered = url.lower()
    if any(lowered.startswith(scheme) for scheme in SKIP_SCHEMES):
        return False
    if not lowered.startswith(("http://", "https://")):
        return False
    if not same_site(url, domain):
        return False

    parsed = urlparse(lowered)
    if has_action_query(parsed.query):
        return False
    path = parsed.path
    if path.endswith(SKIP_EXTENSIONS):
        return False
    return all(skip not in path for skip in SKIP_PATH_PATTERNS)


def has_action_query(query: str) -> bool:
    """По таким параметрам ссылка может запускать изменение состояния."""
    return bool(_ACTION_QUERY.search(unquote(query)))


def host_port(url: str) -> str:
    """netloc вместе с портом — для запросов к конкретному хосту, а не к домену."""
    return urlparse(normalize_url(url)).netloc
