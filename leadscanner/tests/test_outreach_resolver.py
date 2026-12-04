"""Поиск официального сайта: разбор названия, оценка сайта, сохранение результата."""
import httpx
import pytest
from sqlalchemy import select

from app.models import Company, CompanyCandidate, ResolveStatus, ScanRun, ScanStatus
from app.outreach import resolver as resolver_module
from app.outreach import service
from app.outreach.names import guess_hosts, name_tokens, region_stems
from app.outreach.resolver import CandidateInfo, ResolveOutcome, SiteResolver, decode_html, score_site
from app.outreach.search import SearchBlocked, parse_duckduckgo, parse_yandex

MELINVEST = CandidateInfo("5257003490", 'АО "МЕЛЬИНВЕСТ"', "Нижегородская обл.")


def test_name_tokens_drop_legal_form_and_quotes() -> None:
    assert name_tokens('АО "МЕЛЬИНВЕСТ"') == ["мельинвест"]
    assert name_tokens('ООО "НАУЧНО-ПРОИЗВОДСТВЕННОЕ ПРЕДПРИЯТИЕ "ЭЛЕМЕР"') == ["элемер"]
    assert name_tokens('ООО "КБ "ЦБС"') == ["кб", "цбс"]


def test_guess_hosts_start_with_brand_transliteration() -> None:
    hosts = guess_hosts('АО "МЕЛЬИНВЕСТ"')
    assert hosts[0] == "melinvest.ru"
    assert "мельинвест.рф" in hosts


def test_region_stems() -> None:
    assert region_stems("Тульская обл.") == ["туль"]
    assert region_stems("г. Москва") == ["моск"]


def test_inn_on_site_is_near_certain() -> None:
    confidence, signals = score_site(
        MELINVEST, "melinvest.ru", ["АО «Мельинвест», Нижний Новгород. ИНН 5257003490, КПП 525701001"]
    )
    assert confidence >= 0.95
    assert any("ИНН" in s for s in signals)


def test_inn_must_not_match_inside_longer_number() -> None:
    confidence, _ = score_site(MELINVEST, "other.ru", ["Счёт 405257003490123 в банке"])
    assert confidence < 0.4


def test_aggregator_page_scores_zero_even_with_inn() -> None:
    text = "ИНН 5257003490 ИНН 7700000001 ИНН 7700000002 ИНН 7700000003 Мельинвест"
    confidence, signals = score_site(MELINVEST, "melinvest.ru", [text])
    assert confidence == 0.0
    assert "aggregator" in signals[0]


def test_name_domain_and_region_without_inn_needs_review() -> None:
    confidence, _ = score_site(MELINVEST, "melinvest.ru", ["Мельинвест — оборудование, Нижегородская область"])
    assert 0.4 <= confidence < 0.95


def test_domain_alone_is_below_review_threshold() -> None:
    """cbs.ru при поиске «КБ ЦБС» — чужая компания: совпал только домен."""
    candidate = CandidateInfo("7100046812", 'ООО "КБ "ЦБС"', "Тульская обл.")
    confidence, _ = score_site(candidate, "cbs.ru", ["Центр бизнес-систем, Москва"])
    assert confidence < 0.4


def test_one_common_word_from_long_name_is_not_enough() -> None:
    candidate = CandidateInfo("7720097038", 'ООО КОМПАНИЯ "ОБЪЕДИНЕННАЯ ЭНЕРГИЯ"', "Москва г.")
    confidence, signals = score_site(candidate, "energiya.com", ["Энергия — электрооборудование для дома"])
    assert confidence < 0.4
    assert "часть названия" in signals[0]


def test_full_hyphenated_name_with_region_is_strong() -> None:
    candidate = CandidateInfo("6102069700", 'ООО "МИДЕЛЬ-СУДОСТРОИТЕЛЬ"', "Ростовская обл.")
    confidence, _ = score_site(candidate, "midel.ru", ["ООО «Мидель-Судостроитель», Ростовская область, Азов"])
    assert 0.8 <= confidence < 0.95


def test_cyrillic_domain_label_is_decoded() -> None:
    confidence, signals = score_site(MELINVEST, "xn--b1afbkoek8aj8g.xn--p1ai", ["Главная"])
    assert any("домен" in s for s in signals)


def test_decode_cp1251_without_declared_charset() -> None:
    raw = "<html><body>ИНН 5257003490 Мельинвест</body></html>".encode("cp1251")
    assert "Мельинвест" in decode_html(raw, None)


def test_parse_search_results() -> None:
    ddg = '<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fmelinvest.ru%2F&amp;rut=x">М</a>'
    assert parse_duckduckgo(ddg) == ["https://melinvest.ru/"]
    assert parse_yandex("<doc><url>https://melinvest.ru/</url></doc>") == ["https://melinvest.ru/"]


SITES = {
    "https://www.rusprofile.ru/": "<html>ИНН 5257003490 АО Мельинвест</html>",
    "https://dealer.ru/": "<html><title>Дилер</title>Продаём оборудование Мельинвест</html>",
    "https://melinvest.ru/": '<html><title>Мельинвест</title><a href="/contacts/">Контакты</a></html>',
    "https://melinvest.ru/contacts/": "<html>Реквизиты: ИНН 5257003490, г. Нижний Новгород</html>",
}


def _transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = SITES.get(str(request.url))
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, html=body)

    return httpx.MockTransport(handler)


class FakeSearch:
    name = "fake"

    def __init__(self, results: list[str] | None = None, blocked: bool = False) -> None:
        self.results = results or []
        self.blocked = blocked
        self.queries: list[str] = []

    async def search(self, query: str) -> list[str]:
        self.queries.append(query)
        if self.blocked:
            raise SearchBlocked("лимит")
        return self.results


@pytest.fixture
def no_dns(monkeypatch):
    async def never(host: str) -> bool:
        return False

    monkeypatch.setattr(resolver_module, "_resolves", never)


async def test_resolver_skips_aggregators_and_finds_inn_on_contacts_page(no_dns) -> None:
    search = FakeSearch(["https://www.rusprofile.ru/id/1", "https://dealer.ru/x", "https://melinvest.ru/catalog/"])
    async with httpx.AsyncClient(transport=_transport()) as client:
        outcome = await SiteResolver(client, search).resolve(MELINVEST)

    assert outcome.url == "https://melinvest.ru/"
    assert outcome.confidence >= 0.95
    tried = {item["domain"] for item in outcome.evidence["tried"]}
    assert "rusprofile.ru" not in tried
    assert "https://melinvest.ru/contacts/" in outcome.evidence["best"]["pages"]


async def test_resolver_survives_blocked_search(no_dns) -> None:
    async with httpx.AsyncClient(transport=_transport()) as client:
        outcome = await SiteResolver(client, FakeSearch(blocked=True)).resolve(MELINVEST)

    assert outcome.url is None
    assert "лимит" in outcome.evidence["notes"][0]


async def test_guessed_domain_avoids_search_when_inn_found(monkeypatch) -> None:
    async def only_melinvest(host: str) -> bool:
        return host == "melinvest.ru"

    monkeypatch.setattr(resolver_module, "_resolves", only_melinvest)
    search = FakeSearch(["https://dealer.ru/"])
    async with httpx.AsyncClient(transport=_transport()) as client:
        outcome = await SiteResolver(client, search).resolve(MELINVEST)

    assert outcome.url == "https://melinvest.ru/"
    assert search.queries == []


async def _candidate(session, inn: str = "5257003490", score: float = 90, name: str = 'АО "МЕЛЬИНВЕСТ"') -> CompanyCandidate:
    candidate = CompanyCandidate(inn=inn, company_name=name, company_value_score=score, region="Нижегородская обл.")
    session.add(candidate)
    await session.commit()
    return candidate


async def test_enqueue_takes_best_unresolved_candidates(session) -> None:
    low = await _candidate(session, "7700000001", 10, "ООО Низ")
    high = await _candidate(session, "7700000002", 95, "ООО Верх")
    linked = await _candidate(session, "7700000003", 99, "ООО Уже есть")
    company = Company(company_name="ООО Уже есть", url="https://x.ru", domain="x.ru")
    session.add(company)
    await session.flush()
    linked.company_id = company.id
    await session.commit()

    assert await service.enqueue_resolution(session, 1) == 1
    claimed = await service.claim_resolution(session, 10)

    assert [c.id for c in claimed] == [high.id]
    await session.refresh(low)
    assert low.resolve_status is None


async def test_confident_result_goes_straight_to_scan(session) -> None:
    candidate = await _candidate(session)
    outcome = ResolveOutcome("https://melinvest.ru/", 0.99, {"best": {"signals": ["ИНН"]}})

    status = await service.save_resolution(session, candidate.id, outcome)

    assert status is ResolveStatus.APPROVED
    company = (await session.execute(select(Company).where(Company.inn == candidate.inn))).scalar_one()
    assert company.domain == "melinvest.ru"
    assert company.cohort == "auto-resolver"
    run = (await session.execute(select(ScanRun).where(ScanRun.company_id == company.id))).scalar_one()
    assert run.status is ScanStatus.PENDING


async def test_unsure_result_waits_for_operator(session) -> None:
    candidate = await _candidate(session)
    status = await service.save_resolution(session, candidate.id, ResolveOutcome("https://melinvest.ru/", 0.6, {}))

    assert status is ResolveStatus.FOUND
    assert (await session.execute(select(Company))).first() is None


async def test_weak_result_is_not_found(session) -> None:
    candidate = await _candidate(session)
    status = await service.save_resolution(session, candidate.id, ResolveOutcome("https://cbs.ru/", 0.2, {}))
    assert status is ResolveStatus.NOT_FOUND


async def test_auto_approve_conflict_falls_back_to_operator(session) -> None:
    session.add(Company(company_name="Другая", url="https://melinvest.ru", domain="melinvest.ru"))
    await session.commit()
    candidate = await _candidate(session)

    status = await service.save_resolution(session, candidate.id, ResolveOutcome("https://melinvest.ru/", 0.99, {}))

    assert status is ResolveStatus.FOUND
    await session.refresh(candidate)
    assert candidate.company_id is None
    assert "домен уже привязан" in candidate.resolve_evidence["auto_approve_error"]


async def test_operator_approves_corrected_url(session) -> None:
    candidate = await _candidate(session)
    await service.save_resolution(session, candidate.id, ResolveOutcome("https://dealer.ru/", 0.6, {}))

    results = await service.approve_domains(session, [(candidate.id, "https://melinvest.ru")])

    assert results == [{"candidate_id": candidate.id, "ok": True}]
    await session.refresh(candidate)
    assert candidate.resolve_status is ResolveStatus.APPROVED
    company = await session.get(Company, candidate.company_id)
    assert company.domain == "melinvest.ru"
