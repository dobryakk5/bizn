"""Детекторы этапа 2 на фикстур-сайте с заранее известными дефектами."""
import pytest
import pytest_asyncio

from app.models.base import Severity
from app.scanner.runner import scan_company


@pytest_asyncio.fixture(scope="session")
async def scanned(browser_pool, fixture_site):
    """Один прогон на весь модуль: поднимать Chromium на каждый тест дорого."""
    return await scan_company(
        browser_pool, company_id=1, scan_id=990, url=f"{fixture_site.base_url}/"
    )


def _forms(result):
    return [form for page in result.pages for form in page.forms]


def test_finds_conversion_forms_with_types(scanned) -> None:
    """AC-4: формы найдены и типизированы (ТЗ §13)."""
    by_type = {form.form_type for form in _forms(scanned)}

    assert "REQUEST_QUOTE" in by_type, "не найдена форма «Получить КП»"
    assert "CALLBACK" in by_type, "не найдена форма обратного звонка"
    assert "CONSULTATION" in by_type


def test_form_details_are_captured(scanned) -> None:
    """По форме сохраняются поля, кнопка и hidden-поля атрибуции (ТЗ §14)."""
    quote = next(f for f in _forms(scanned) if f.form_type == "REQUEST_QUOTE")

    assert quote.submit_button_text == "Получить КП"
    assert quote.action.endswith("order.php")
    assert quote.has_phone and quote.has_email and quote.has_name
    assert "phone" in quote.required_fields
    # обработчик submit виден через CDP — форма к чему-то подключена
    assert quote.event_listeners, "не прочитаны обработчики события"

    callback = next(f for f in _forms(scanned) if f.form_type == "CALLBACK")
    assert callback.hidden_attribution_fields == ["utm_source"]


def test_search_form_is_not_counted_as_conversion(scanned) -> None:
    """Поиск и подписка не должны попадать в конверсионные формы (ТЗ §55)."""
    texts = {(f.submit_button_text or "").lower() for f in _forms(scanned)}
    assert "поиск" not in texts


def test_detects_analytics_and_counter(scanned) -> None:
    """AC-4: Метрика найдена, ID счётчика извлечён (ТЗ §12)."""
    assert "Yandex.Metrika" in scanned.analytics["systems"]
    assert scanned.analytics["metrika_counter_id"] == "12345678"


def test_detects_catalog(scanned) -> None:
    """AC-4: каталог обнаружен, объём оценён (ТЗ §26)."""
    assert scanned.catalog_detected is True
    assert scanned.catalog_size in ("SMALL", "MEDIUM", "LARGE")


def test_detects_phones_and_messengers(scanned) -> None:
    """AC-4: телефоны дедуплицированы, мессенджеры найдены (ТЗ §24-25)."""
    assert scanned.unique_phone_count == 2, "номера не схлопнуты по +7/8"
    messengers = {m["messenger"] for m in scanned.messengers}
    assert {"Telegram", "WhatsApp"} <= messengers


def test_detects_company_email(scanned) -> None:
    assert "sales@promnasos.test" in scanned.email_addresses


def test_finds_broken_ajax_endpoint(scanned) -> None:
    """AC-5: живой AJAX с HTTP 500 — главная находка сканера (ТЗ §17)."""
    issue = next(i for i in scanned.issues if i.issue_type == "FORM_API_5XX")

    assert issue.severity is Severity.CRITICAL
    assert issue.confidence == 1.0
    assert "/api/prices" in issue.evidence["request"]


def test_finds_js_error_near_form(scanned) -> None:
    """AC-5: необработанная JS-ошибка на странице с формой (ТЗ §16)."""
    issue = next(i for i in scanned.issues if i.issue_type in ("CRITICAL_JS_FORM", "CRITICAL_JS"))

    assert issue.severity is Severity.HIGH
    assert "undefinedAnalyticsBootstrap" in issue.evidence["message"]


@pytest.mark.parametrize("noise", ["favicon", "ads.example.invalid"])
def test_known_noise_never_becomes_an_issue(scanned, noise: str) -> None:
    """AC-8 без ложных срабатываний: шум отфильтрован (ТЗ §56)."""
    blob = " ".join(str(i.evidence) for i in scanned.issues if i.evidence)
    assert noise not in blob


def test_every_issue_has_required_fields(scanned) -> None:
    """AC-8: у каждой проблемы есть тип, severity, описание, confidence, evidence."""
    assert scanned.issues
    for issue in scanned.issues:
        assert issue.issue_type and issue.title
        assert issue.severity in Severity
        assert 0.0 <= issue.confidence <= 1.0
        assert issue.description, f"{issue.issue_type} без описания"
        assert issue.evidence, f"{issue.issue_type} без доказательства"


def test_attribution_test_runs_and_finds_no_confirmed_mechanism(scanned) -> None:
    """AC-6: тест атрибуции проведён (ТЗ §19-21).

    Фикстура не переносит UTM ни в URL, ни в cookie/storage, но Метрика на
    сайте есть — поэтому ожидаемый результат MEDIUM_RISK, а не HIGH_RISK:
    отсутствие подтверждения не равно доказанной потере (ТЗ §21).
    """
    assert scanned.attribution_risk == "MEDIUM_RISK"
    assert scanned.attribution_detail is not None
    assert len(scanned.attribution_detail["steps"]) >= 2
    assert not any(step["url_has_marker"] for step in scanned.attribution_detail["steps"])


def test_attribution_medium_risk_produces_an_issue(scanned) -> None:
    issue = next(i for i in scanned.issues if i.issue_type == "ATTRIBUTION_MEDIUM_RISK")
    assert issue.severity is Severity.MEDIUM
    assert issue.confidence < 0.5
    assert "теряет" not in (issue.description or "").lower()


def test_form_with_click_handler_but_no_goal_is_uncertain_not_broken(scanned) -> None:
    """Форма «Получить КП» имеет submit-обработчик (виден через CDP), но не
    зовёт reachGoal — статус UNCERTAIN, а не NOT_DETECTED (ТЗ §23)."""
    from app.models.base import TrackingStatus
    from app.scanner.forms import tracking_status

    quote = next(f for f in _forms(scanned) if f.form_type == "REQUEST_QUOTE")
    assert tracking_status(quote) is TrackingStatus.UNCERTAIN


def test_forms_without_any_handler_get_conversion_tracking_issue(scanned) -> None:
    """CALLBACK и CONSULTATION не имеют ни цели, ни обработчика — NOT_DETECTED,
    и по важным типам форм это становится issue (ТЗ §23)."""
    types_with_issue = {
        i.evidence["form_type"]
        for i in scanned.issues
        if i.issue_type == "CONVERSION_TRACKING_RISK"
    }
    assert {"CALLBACK", "CONSULTATION"} <= types_with_issue
    assert "REQUEST_QUOTE" not in types_with_issue
