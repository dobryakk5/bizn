"""Нормализация URL и отбор ссылок."""
import pytest

from app.scanner.urls import canonical_key, extract_domain, is_crawlable, normalize_url, same_site


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("promnasos.ru", "promnasos.ru"),
        ("https://www.promnasos.ru/catalog/", "promnasos.ru"),
        ("http://shop.stankomir.com.ru/x?a=1", "stankomir.com.ru"),
        ("промнасос.рф", "промнасос.рф"),
    ],
)
def test_extract_domain(raw: str, expected: str) -> None:
    assert extract_domain(raw) == expected


@pytest.mark.parametrize("raw", ["not a url", "промнасос", "a b.ru", "", "ftp://a.ru"])
def test_normalize_url_rejects_garbage(raw: str) -> None:
    """Кривые строки в CSV должны отваливаться на импорте, а не в сканере."""
    with pytest.raises(ValueError):
        normalize_url(raw)


def test_canonical_key_ignores_query_and_case() -> None:
    assert canonical_key("https://WWW.a.ru/catalog/?page=2#x") == canonical_key("http://a.ru/catalog")


def test_same_site_covers_subdomains() -> None:
    assert same_site("https://shop.a.ru/x", "a.ru")
    assert not same_site("https://a.ru.evil.com/x", "a.ru")


@pytest.mark.parametrize(
    ("url", "crawlable"),
    [
        ("https://a.ru/catalog/nasos", True),
        ("https://a.ru/bitrix/js/x.js", False),
        ("https://a.ru/news/2024/", False),
        ("https://a.ru/price.pdf", False),
        ("mailto:x@a.ru", False),
        ("https://vk.com/a", False),
    ],
)
def test_is_crawlable(url: str, crawlable: bool) -> None:
    assert is_crawlable(url, "a.ru") is crawlable
