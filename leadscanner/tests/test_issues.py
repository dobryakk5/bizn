"""Сборка проблем: severity, confidence, схлопывание повторов."""
from app.models.base import PageType, Severity
from app.scanner.issues import collect, dedupe
from app.scanner.types import ConsoleEntry, FormResult, Issue, NetworkEntry, PageResult, ScanResult


def _page(url: str, **kwargs) -> PageResult:
    return PageResult(url=url, final_url=url, http_status=200, page_type=PageType.OTHER, **kwargs)


def test_api_5xx_is_critical_with_full_confidence() -> None:
    """HTTP 500 — факт, а не гипотеза (ТЗ §30)."""
    page = _page("https://a.ru/catalog/x/")
    page.network = [
        NetworkEntry(
            page_url=page.url, url="https://a.ru/ajax/order.php", method="POST",
            resource_type="xhr", status=500, severity=Severity.CRITICAL,
        )
    ]
    result = ScanResult(company_id=1, domain="a.ru", entry_url="https://a.ru/", pages=[page])

    issues = [i for i in collect(result) if i.issue_type == "FORM_API_5XX"]

    assert len(issues) == 1
    assert issues[0].severity is Severity.CRITICAL
    assert issues[0].confidence == 1.0
    assert issues[0].evidence["status"] == 500
    assert issues[0].evidence["source"] == "network_log"


def test_5xx_on_forms_own_action_becomes_form_likely_broken() -> None:
    """Самая ценная находка (ТЗ §28): сеть падает ровно на action формы —
    не общая ошибка API, а конкретно эта форма, скорее всего, не работает."""
    page = _page("https://a.ru/catalog/x/")
    page.forms = [
        FormResult(page_url=page.url, form_type="REQUEST_QUOTE",
                   submit_button_text="Получить КП", action="/ajax/order.php")
    ]
    page.network = [
        NetworkEntry(
            page_url=page.url, url="https://a.ru/ajax/order.php", method="POST",
            resource_type="xhr", status=500, severity=Severity.CRITICAL,
        )
    ]
    result = ScanResult(company_id=1, domain="a.ru", entry_url="https://a.ru/", pages=[page])

    issues = collect(result)

    assert not any(i.issue_type == "FORM_API_5XX" for i in issues)
    broken = next(i for i in issues if i.issue_type == "FORM_LIKELY_BROKEN")
    assert broken.severity is Severity.CRITICAL
    assert broken.confidence < 1.0, "сканер не нажимал кнопку — это вывод, не факт клика"
    assert broken.evidence["form_type"] == "REQUEST_QUOTE"


def test_5xx_on_unrelated_endpoint_stays_generic() -> None:
    """500 на постороннем /api/, не совпадающем ни с одной формой — обычный FORM_API_5XX."""
    page = _page("https://a.ru/catalog/x/")
    page.forms = [
        FormResult(page_url=page.url, form_type="REQUEST_QUOTE", action="/ajax/order.php")
    ]
    page.network = [
        NetworkEntry(
            page_url=page.url, url="https://a.ru/api/prices", method="GET",
            resource_type="fetch", status=500, severity=Severity.CRITICAL,
        )
    ]
    result = ScanResult(company_id=1, domain="a.ru", entry_url="https://a.ru/", pages=[page])

    issues = collect(result)

    assert any(i.issue_type == "FORM_API_5XX" for i in issues)
    assert not any(i.issue_type == "FORM_LIKELY_BROKEN" for i in issues)


def test_js_error_near_form_is_flagged_separately() -> None:
    """Ошибка на странице с формой заявки важнее ошибки на странице «О нас»."""
    from app.scanner.types import FormResult

    page = _page("https://a.ru/catalog/x/")
    page.forms = [FormResult(page_url=page.url, form_type="REQUEST_QUOTE")]
    page.console = [
        ConsoleEntry(page.url, "Uncaught TypeError: f is not a function", "pageerror", Severity.HIGH)
    ]
    result = ScanResult(company_id=1, domain="a.ru", entry_url="https://a.ru/", pages=[page])

    types = {i.issue_type for i in collect(result)}

    assert "CRITICAL_JS_FORM" in types
    # влияние ошибки на форму — гипотеза, а не доказанный факт
    issue = next(i for i in collect(result) if i.issue_type == "CRITICAL_JS_FORM")
    assert issue.confidence < 1.0


def test_same_error_on_many_pages_collapses_to_one_issue() -> None:
    """Сквозной скрипт не должен раздувать Problem Score во столько раз,
    сколько страниц мы обошли."""
    issues = [
        Issue(
            issue_type="CRITICAL_JS",
            severity=Severity.HIGH,
            title="JS-ошибка",
            evidence={"message": "Uncaught TypeError: x"},
            confidence=0.9,
            page_url=f"https://a.ru/p{n}/",
        )
        for n in range(5)
    ]

    merged = dedupe(issues)

    assert len(merged) == 1
    assert len(merged[0].evidence["affected_pages"]) == 5
    # повторяемость повышает уверенность, но не выше 1.0
    assert 0.9 < merged[0].confidence <= 1.0


def test_no_forms_found_is_low_confidence() -> None:
    """Формы в модальных окнах сканер не видит — утверждать нельзя (ТЗ §30)."""
    result = ScanResult(
        company_id=1, domain="a.ru", entry_url="https://a.ru/", pages=[_page("https://a.ru/")]
    )

    issue = next(i for i in collect(result) if i.issue_type == "NO_FORMS_FOUND")

    assert issue.severity is Severity.INFO
    assert issue.confidence <= 0.5


def test_third_party_failures_do_not_become_issues() -> None:
    """Упавший чужой виджет — не проблема компании (ТЗ §56)."""
    page = _page("https://a.ru/")
    page.network = [
        NetworkEntry(page_url=page.url, url="https://mc.yandex.ru/watch/1", method="GET",
                     resource_type="script", failed=True, is_third_party=True,
                     failure_reason="net::ERR_BLOCKED_BY_CLIENT", severity=Severity.INFO),
        NetworkEntry(page_url=page.url, url="https://a.ru/favicon.ico", method="GET",
                     resource_type="document", status=404, severity=Severity.INFO),
    ]
    result = ScanResult(company_id=1, domain="a.ru", entry_url="https://a.ru/", pages=[page])

    network_issues = [i for i in collect(result) if i.issue_type.startswith(("NETWORK", "REQUEST"))]

    assert network_issues == []
