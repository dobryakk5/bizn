"""Скоринг ссылок и классификация страниц по URL (без браузера)."""
import pytest

from app.models.base import PageType
from app.scanner.crawler import guess_type, score_link


def test_priority_pages_outrank_noise() -> None:
    """Каталог должен обходиться раньше новостей — бюджет страниц мал."""
    assert score_link("https://a.ru/catalog/", "Каталог") > 0
    assert score_link("https://a.ru/news/", "Новости") == 0


def test_anchor_text_lifts_unknown_path() -> None:
    """Раздел может лежать по нестандартному пути — спасает текст ссылки."""
    assert score_link("https://a.ru/p/", "Получить КП") >= 90


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://a.ru/", PageType.HOME),
        ("https://a.ru/catalog/", PageType.CATALOG),
        ("https://a.ru/catalog/nasosy/", PageType.CATEGORY),
        ("https://a.ru/catalog/nasosy/model-x/", PageType.PRODUCT),
        ("https://a.ru/contacts/", PageType.CONTACTS),
        ("https://a.ru/uslugi/", PageType.SERVICE),
        ("https://a.ru/about/", PageType.OTHER),
    ],
)
def test_guess_type(url: str, expected: PageType) -> None:
    assert guess_type(url) is expected
