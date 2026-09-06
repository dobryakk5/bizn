"""Оценка риска атрибуции — чистая логика без браузера (ТЗ §19-21)."""
import pytest

from app.models.base import AttributionRisk
from app.scanner.attribution import MIN_STEPS, StepEvidence, _assess, _with_test_params


def _step(**overrides) -> StepEvidence:
    base = dict(
        url="https://a.ru/x",
        url_has_marker=False,
        cookie_has_marker=False,
        local_storage_has_marker=False,
        session_storage_has_marker=False,
        hidden_field_has_marker=False,
        hidden_fields_present=[],
    )
    base.update(overrides)
    return StepEvidence(**base)


def test_params_survive_in_url_is_ok() -> None:
    assert _assess([_step(url_has_marker=True), _step(url_has_marker=True)], False) is AttributionRisk.OK


@pytest.mark.parametrize(
    "overrides",
    [
        {"cookie_has_marker": True},
        {"local_storage_has_marker": True},
        {"session_storage_has_marker": True},
        {"hidden_field_has_marker": True},
    ],
)
def test_confirmed_mechanism_on_any_channel_is_low_risk(overrides: dict) -> None:
    """Любой из четырёх каналов с нашим маркером — подтверждённый механизм."""
    steps = [_step(**overrides), _step()]
    assert _assess(steps, False) is AttributionRisk.LOW_RISK


def test_analytics_present_without_confirmation_is_medium_risk() -> None:
    """Метка не подтверждена нигде, но на сайте есть аналитика — не HIGH (ТЗ §21)."""
    assert _assess([_step(), _step()], has_analytics=True) is AttributionRisk.MEDIUM_RISK


def test_named_hidden_field_without_confirmed_value_is_medium_risk() -> None:
    """Поле utm_source существует, но пустое — структурный след есть, но не подтверждён."""
    steps = [_step(hidden_fields_present=["utm_source"]), _step()]
    assert _assess(steps, has_analytics=False) is AttributionRisk.MEDIUM_RISK


def test_nothing_found_anywhere_is_high_risk() -> None:
    """Ровно пример из ТЗ §21: URL, cookie, localStorage и hidden-поля — пусто."""
    assert _assess([_step(), _step()], has_analytics=False) is AttributionRisk.HIGH_RISK


def test_high_risk_never_claims_utm_is_lost_as_fact() -> None:
    """ТЗ §21 прямо запрещает формулировку «компания теряет UTM»."""
    from app.scanner.attribution import _note_for

    note = _note_for(AttributionRisk.HIGH_RISK)
    assert "теряет" not in note.lower()
    assert "не обнаружен" in note.lower()


@pytest.mark.parametrize(
    "url",
    ["https://a.ru/", "https://a.ru/x?page=2", "https://a.ru/x?utm_source=old"],
)
def test_with_test_params_always_adds_all_five(url: str) -> None:
    from app.scanner.attribution import TEST_PARAMS
    from urllib.parse import parse_qs, urlparse

    result = _with_test_params(url)
    query = parse_qs(urlparse(result).query)
    for key, value in TEST_PARAMS.items():
        assert query[key] == [value]


def test_min_steps_constant_matches_tz() -> None:
    """ТЗ §19: тест проходит по 2-4 внутренним страницам."""
    assert MIN_STEPS == 2


async def test_run_returns_unknown_when_too_few_pages(browser_pool, fixture_site) -> None:
    """Меньше 2 внутренних страниц — тест не проводится, а не додумывается (ТЗ §30)."""
    from app.scanner.attribution import run
    from app.scanner.urls import extract_domain

    domain = extract_domain(fixture_site.base_url)
    async with browser_pool.context(domain) as (context, _):
        result = await run(context, f"{fixture_site.base_url}/", [], has_analytics=True)

    assert result.risk is AttributionRisk.UNKNOWN
    assert result.steps == []
