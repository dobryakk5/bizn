"""Классификаторы детекторов — без браузера."""
import pytest

from app.models.base import Severity
from app.scanner import console, network
from app.scanner.analytics import _find_goals
from app.scanner.contacts import classify_messenger, normalize_email, normalize_phone
from app.scanner.forms import classify as classify_form


@pytest.mark.parametrize(
    ("submit", "heading", "expected"),
    [
        ("Получить КП", "", "REQUEST_QUOTE"),
        ("Заказать звонок", "", "CALLBACK"),
        ("Отправить", "Получить консультацию", "CONSULTATION"),
        ("Рассчитать стоимость", "", "CALCULATOR"),
        ("Отправить", "", "UNKNOWN"),
    ],
)
def test_form_type_from_texts(submit: str, heading: str, expected: str) -> None:
    assert classify_form(submit, heading, "") == expected


@pytest.mark.parametrize(
    ("url", "status", "failed", "third_party", "expected"),
    [
        # сбой на пути заявки — самое ценное, что может найти сканер (ТЗ §17)
        ("https://a.ru/ajax/order.php", 500, False, False, Severity.CRITICAL),
        ("https://a.ru/style.css", 500, False, False, Severity.HIGH),
        ("https://a.ru/api/lead", 404, False, False, Severity.HIGH),
        ("https://a.ru/img.png", 404, False, False, Severity.MEDIUM),
        # шум, который обязан игнорироваться (ТЗ §56)
        ("https://a.ru/favicon.ico", 404, False, False, Severity.INFO),
        ("https://mc.yandex.ru/watch/1", None, True, True, Severity.INFO),
        ("https://cdn.other.com/w.js", 500, False, True, Severity.LOW),
    ],
)
def test_network_severity(url, status, failed, third_party, expected) -> None:
    assert network.classify(url, status, failed, third_party) is expected


@pytest.mark.parametrize(
    ("message", "log_type", "expected"),
    [
        ("Uncaught TypeError: x is not a function", "error", Severity.HIGH),
        ("ReferenceError: ym is not defined", "pageerror", Severity.HIGH),
        ("Не удалось загрузить баннер", "error", Severity.MEDIUM),
        ("Устаревший вызов", "warning", Severity.LOW),
    ],
)
def test_console_severity(message: str, log_type: str, expected: Severity) -> None:
    assert console.classify(message, log_type) is expected


@pytest.mark.parametrize(
    "message",
    [
        "Failed to load resource: favicon.ico",
        "chrome-extension://abc/inject.js error",
        "A cookie was rejected: third-party cookie",
    ],
)
def test_console_noise_is_ignored(message: str) -> None:
    assert console.is_noise(message)


def test_goals_prefer_inline_over_external_scripts() -> None:
    """Цель, найденная в разметке страницы, достовернее найденной в общем JS."""
    goals = _find_goals(
        "<script>ym(1,'reachGoal','zayavka')</script>",
        {"https://a.ru/app.js": "gtag('event','kp_sent')"},
    )
    by_name = {g.name: g for g in goals}
    assert by_name["zayavka"].confidence > by_name["kp_sent"].confidence


@pytest.mark.parametrize(
    ("href", "expected"),
    [("tel:+7 (495) 123-45-67", "74951234567"), ("tel:84951234567", "74951234567"), ("tel:123", "")],
)
def test_phone_normalization(href: str, expected: str) -> None:
    """+7 и 8 — один номер, иначе счётчик уникальных врёт."""
    assert normalize_phone(href) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("mailto:Sales@Example.ru?subject=КП", "sales@example.ru"),
        ("INFO@EXAMPLE.COM", "info@example.com"),
        ("not-an-email", ""),
    ],
)
def test_email_normalization(value: str, expected: str) -> None:
    assert normalize_email(value) == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [("https://t.me/x", "Telegram"), ("https://wa.me/7916", "WhatsApp"), ("https://ya.ru", None)],
)
def test_messenger_classification(url: str, expected: str | None) -> None:
    assert classify_messenger(url) == expected


def test_blocked_write_never_becomes_a_network_issue() -> None:
    """Регрессия: guard блокирует запрос до выхода в сеть (ТЗ §7, §15), и это
    не сбой сайта. Chromium репортит один и тот же заблокированный запрос
    ПО-РАЗНОМУ — на практике наблюдались и "ERR_BLOCKED_BY_CLIENT.Inspector",
    и "ERR_CONNECTION_REFUSED" для одного и того же request. Гоняться за
    очередной строкой ошибки ненадёжно: сверяем напрямую с (url, method) из
    ContextGuard — тем же source of truth, что решает, блокировать запрос
    или нет."""
    from types import SimpleNamespace

    blocked_urls = {("https://a.ru/ajax/order.php", "POST")}
    collector = network.NetworkCollector("a.ru", blocked_urls=blocked_urls)
    collector.current_url = "https://a.ru/catalog/"

    # тот самый заблокированный запрос, но с текстом ошибки, которого
    # предыдущий фильтр по строке не поймал бы
    collector._on_request_failed(
        SimpleNamespace(
            url="https://a.ru/ajax/order.php",
            method="POST",
            resource_type="xhr",
            failure="net::ERR_CONNECTION_REFUSED",
        )
    )
    # настоящий сбой стороннего скрипта — должен остаться
    collector._on_request_failed(
        SimpleNamespace(
            url="https://mc.yandex.ru/tag.js",
            method="GET",
            resource_type="script",
            failure="net::ERR_CONNECTION_REFUSED",
        )
    )

    entries = collector.drain()

    assert len(entries) == 1, "заблокированный запрос всё же попал в сетевой лог"
    assert entries[0].url == "https://mc.yandex.ru/tag.js"
