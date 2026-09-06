"""Digital / Problem / Lead Score — чистая логика без браузера (ТЗ §27-28, §31)."""
import pytest

from app.models.base import PageType, Severity
from app.scanner.scoring import apply_score_points, digital_score, lead_score, problem_score
from app.scanner.scoring_config import DIGITAL_WEIGHTS, LEAD_WEIGHTS, PROBLEM_WEIGHTS
from app.scanner.types import Issue, PageResult, ScanResult


def _page(**kwargs) -> PageResult:
    base = dict(url="https://a.ru/", http_status=200, page_type=PageType.OTHER)
    base.update(kwargs)
    return PageResult(**base)


def _result(**kwargs) -> ScanResult:
    base = dict(company_id=1, domain="a.ru", entry_url="https://a.ru/")
    base.update(kwargs)
    return ScanResult(**base)


def test_lead_score_matches_tz_example() -> None:
    """Ровно пример из ТЗ §31: 92×0.35 + 82×0.20 + 88×0.45 = 88.2."""
    assert lead_score(92, 82, 88) == 88.2


def test_lead_score_without_company_value_does_not_crash() -> None:
    """Редкий крайний случай (битый CSV) — честный ноль, а не выдумка (ТЗ §31)."""
    assert lead_score(None, 50, 50) == 50 * LEAD_WEIGHTS["digital"] + 50 * LEAD_WEIGHTS["problem"]


def test_lead_weights_sum_to_one() -> None:
    assert sum(LEAD_WEIGHTS.values()) == pytest.approx(1.0)


def test_digital_weights_sum_to_hundred() -> None:
    """ТЗ §27: сумма весов = 100, нормализация не нужна."""
    assert sum(DIGITAL_WEIGHTS.values()) == 100


def test_digital_score_empty_site_is_zero() -> None:
    assert digital_score(_result(pages=[_page()])) == 0.0


def test_digital_score_accumulates_signals() -> None:
    result = _result(
        pages=[_page(), _page(url="https://a.ru/catalog/")],
        catalog_detected=True,
        catalog_size="LARGE",
        analytics={"systems": ["Yandex.Metrika", "Google Analytics"], "ads_detected": True},
        unique_forms=[
            {"form_type": "CALLBACK"},
            {"form_type": "REQUEST_QUOTE"},
        ],
        messengers=[{"messenger": "Telegram"}],
    )

    score = digital_score(result)

    expected = (
        DIGITAL_WEIGHTS["full_site"]
        + DIGITAL_WEIGHTS["catalog"]
        + DIGITAL_WEIGHTS["many_product_pages"]
        + DIGITAL_WEIGHTS["yandex_metrika"]
        + DIGITAL_WEIGHTS["other_analytics"]
        + DIGITAL_WEIGHTS["has_forms"]
        + DIGITAL_WEIGHTS["has_callback"]
        + DIGITAL_WEIGHTS["has_quote_forms"]
        + DIGITAL_WEIGHTS["has_messengers"]
        + DIGITAL_WEIGHTS["has_ads"]
    )
    assert score == expected


def test_digital_score_never_exceeds_hundred() -> None:
    """Веса конфигурируемы (ТЗ §65) — если их когда-нибудь раздуют, потолок спасает."""
    result = _result(
        pages=[_page(), _page()],
        catalog_detected=True,
        catalog_size="LARGE",
        catalog_has_filters=True,
        analytics={"systems": ["Yandex.Metrika", "Google Analytics", "VK Pixel"], "ads_detected": True},
        unique_forms=[{"form_type": "CALLBACK"}, {"form_type": "REQUEST_QUOTE"}, {"form_type": "CALCULATOR"}],
        messengers=[{"messenger": "Telegram"}],
        unique_phones=["74951234567", "78121234567"],
    )
    assert digital_score(result) <= 100.0


def test_multiple_branches_heuristic_uses_area_codes() -> None:
    """Разные коды городов — сигнал филиалов; один код — нет (ТЗ §27, эвристика)."""
    one_branch = _result(pages=[_page()], unique_phones=["74951234567", "74951234568"])
    two_branches = _result(pages=[_page()], unique_phones=["74951234567", "78121234567"])

    assert digital_score(one_branch) < digital_score(two_branches)


def test_apply_score_points_scales_by_confidence() -> None:
    """Находка с confidence=1.0 не должна стоить столько же, сколько 0.5 (ТЗ §30)."""
    issues = [
        Issue(issue_type="FORM_API_5XX", severity=Severity.CRITICAL, title="x", confidence=1.0),
        Issue(issue_type="FORM_API_5XX", severity=Severity.CRITICAL, title="x", confidence=0.5),
    ]

    apply_score_points(issues)

    assert issues[0].score_points == PROBLEM_WEIGHTS["FORM_API_5XX"]
    assert issues[1].score_points == PROBLEM_WEIGHTS["FORM_API_5XX"] * 0.5


def test_unknown_issue_type_gets_zero_weight_not_a_crash() -> None:
    issue = Issue(issue_type="SOME_NEW_TYPE_NOT_IN_CONFIG", severity=Severity.LOW, title="x", confidence=0.9)
    apply_score_points([issue])
    assert issue.score_points == 0.0


def test_problem_score_is_capped_at_hundred() -> None:
    """ТЗ §28: min(score, 100) после суммирования."""
    issues = [
        Issue(issue_type="FORM_LIKELY_BROKEN", severity=Severity.CRITICAL, title="x",
              confidence=1.0, score_points=PROBLEM_WEIGHTS["FORM_LIKELY_BROKEN"])
        for _ in range(5)
    ]
    assert problem_score(issues) == 100.0


def test_problem_score_zero_when_no_issues() -> None:
    assert problem_score([]) == 0.0


def test_informational_issue_types_do_not_score() -> None:
    """DOMAIN_REDIRECT и NO_FORMS_FOUND — факты, не проблемы (ТЗ §55)."""
    issues = [
        Issue(issue_type="DOMAIN_REDIRECT", severity=Severity.INFO, title="x", confidence=1.0),
        Issue(issue_type="NO_FORMS_FOUND", severity=Severity.INFO, title="x", confidence=0.4),
    ]
    apply_score_points(issues)
    assert problem_score(issues) == 0.0
