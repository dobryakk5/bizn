"""API-контракт из ТЗ §46-47."""
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db import get_session
from app.main import app
from app.models import Company, CompanyCandidate, ScanConsoleLog, ScanForm, ScanNetworkLog, ScanRun
from app.models.base import FormType, ScanStatus, Severity

HEADER = "company_name,inn,url,industry,company_value_score\n"


@pytest_asyncio.fixture
async def client(session):
    """HTTP-клиент, работающий в той же транзакционной сессии, что и тест."""
    app.dependency_overrides[get_session] = lambda: session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


async def test_health(client) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_scan_queue_shows_latest_run_with_real_queue_position(client, session) -> None:
    running = Company(company_name="Running site", url="https://running.ru", domain="running.ru")
    pending_first = Company(company_name="Queue first", url="https://first.ru", domain="first.ru")
    pending_second = Company(company_name="Queue second", url="https://second.ru", domain="second.ru")
    finished = Company(company_name="Checked site", url="https://checked.ru", domain="checked.ru")
    blocked = Company(company_name="Blocked site", url="https://blocked.ru", domain="blocked.ru")
    session.add_all((running, pending_first, pending_second, finished, blocked))
    await session.flush()
    session.add_all([
        ScanRun(company_id=pending_second.id, status=ScanStatus.COMPLETED, scanner_version="0.2.0"),
        ScanRun(company_id=running.id, status=ScanStatus.RUNNING, scanner_version="0.3.0"),
        ScanRun(company_id=pending_first.id, status=ScanStatus.PENDING, scanner_version="0.3.0"),
        ScanRun(company_id=pending_second.id, status=ScanStatus.PENDING, scanner_version="0.3.0"),
        ScanRun(
            company_id=finished.id, status=ScanStatus.PARTIAL, scanner_version="0.3.0",
            pages_scanned=3, pages_discovered=4,
        ),
        ScanRun(
            company_id=blocked.id, status=ScanStatus.BLOCKED, scanner_version="0.3.0",
            error_message="Сайт отклонил запрос",
        ),
    ])
    await session.commit()

    overview = await client.get("/scan-queue")
    assert overview.status_code == 200
    assert overview.headers["cache-control"] == "no-store"
    assert overview.text.index("Running site") < overview.text.index("Queue first")
    assert overview.text.index("Queue first") < overview.text.index("Queue second")
    assert "0.2.0" not in overview.text

    filtered = await client.get("/scan-queue", params={"q": "SECOND.RU", "view": "pending"})
    assert "Queue second" in filtered.text
    assert "Место 2" in filtered.text
    assert "Queue first" not in filtered.text

    results = await client.get("/scan-queue", params={"view": "finished", "page": 999})
    assert f'href="/companies/{finished.id}"' in results.text
    assert "Частичный результат" in results.text
    assert "3 / 4" in results.text
    assert "Queue second" not in results.text

    failures = await client.get("/scan-queue", params={"view": "failed"})
    assert "Сайт отклонил запрос" in failures.text
    assert "Checked site" not in failures.text


async def test_import_endpoint(client) -> None:
    content = (HEADER + "ООО ПромНасос,7700000001,https://promnasos.ru,pumps,91\n").encode()

    response = await client.post(
        "/api/companies/import", files={"file": ("companies.csv", content, "text/csv")}
    )

    assert response.status_code == 200
    assert response.json()["created"] == 1


async def test_list_sorts_by_lead_score_desc(client, session) -> None:
    """Сортировка по умолчанию — Lead Score DESC (ТЗ §36)."""
    session.add_all(
        [
            Company(company_name="Слабый", url="https://low.ru", domain="low.ru", lead_score=44),
            Company(company_name="Сильный", url="https://top.ru", domain="top.ru", lead_score=88),
            Company(company_name="Без скана", url="https://new.ru", domain="new.ru"),
        ]
    )
    await session.commit()

    rows = (await client.get("/api/companies")).json()

    assert [r["company_name"] for r in rows] == ["Сильный", "Слабый", "Без скана"]


async def test_filters(client, session) -> None:
    session.add_all(
        [
            Company(company_name="A", url="https://a.ru", domain="a.ru",
                    industry="pumps", lead_score=90, problem_score=80, cohort="pilot-2026-09",
                    cms_name="Bitrix", has_metrika=True, has_forms=True, has_catalog=True,
                    has_high_issue=True, has_critical_issue=False),
            Company(company_name="B", url="https://b.ru", domain="b.ru",
                    industry="hvac", lead_score=50, problem_score=20, cms_name="WordPress",
                    has_metrika=False, has_forms=False, has_catalog=False,
                    has_high_issue=False, has_critical_issue=False),
        ]
    )
    await session.commit()

    assert len((await client.get("/api/companies?industry=pumps")).json()) == 1
    assert len((await client.get("/api/companies?min_lead_score=60")).json()) == 1
    assert len((await client.get("/api/companies?min_problem_score=90")).json()) == 0
    assert len((await client.get("/api/companies?cohort=pilot-2026-09")).json()) == 1
    assert len((await client.get("/api/companies?cms_name=Bitrix&has_metrika=true")).json()) == 1
    assert len((await client.get("/api/companies?has_forms=false&has_catalog=false")).json()) == 1
    assert len((await client.get("/api/companies?has_high_issue=true")).json()) == 1


async def test_scan_enqueues_without_scanning(client, session) -> None:
    """Скан не выполняется внутри HTTP-запроса (ТЗ §48)."""
    company = Company(company_name="A", url="https://a.ru", domain="a.ru")
    session.add(company)
    await session.commit()

    response = await client.post(f"/api/companies/{company.id}/scan")

    assert response.status_code == 202
    assert response.json()["status"] == "PENDING"


async def test_repeat_single_scan_returns_existing_run(client, session) -> None:
    company = Company(company_name="A", url="https://a.ru", domain="a.ru")
    session.add(company)
    await session.commit()

    endpoint = f"/api/companies/{company.id}/scan"
    first = await client.post(endpoint)
    second = await client.post(endpoint)
    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]


async def test_batch_scan_all_pending(client, session) -> None:
    session.add_all(
        [
            Company(company_name="A", url="https://a.ru", domain="a.ru"),
            Company(company_name="B", url="https://b.ru", domain="b.ru"),
        ]
    )
    await session.commit()

    response = await client.post("/api/scans/batch", json={"all_pending": True})

    assert response.status_code == 202
    assert response.json()["queued"] == 2


async def test_batch_scan_requires_target(client) -> None:
    assert (await client.post("/api/scans/batch", json={})).status_code == 400


async def test_batch_scan_cohort_isolated(client, session) -> None:
    session.add_all(
        [
            Company(company_name="Pilot", url="https://pilot.ru", domain="pilot.ru", cohort="pilot-2026-09"),
            Company(company_name="Other", url="https://other.ru", domain="other.ru", cohort="other"),
        ]
    )
    await session.commit()
    response = await client.post("/api/scans/batch", json={"cohort": "pilot-2026-09"})
    assert response.status_code == 202
    assert response.json()["queued"] == 1


async def test_patch_lead_status_and_notes(client, session) -> None:
    """AC-13: пометить компанию GOOD_LEAD и оставить заметку (ТЗ §43-44)."""
    company = Company(company_name="A", url="https://a.ru", domain="a.ru")
    session.add(company)
    await session.commit()

    response = await client.patch(
        f"/api/companies/{company.id}",
        json={"lead_status": "GOOD_LEAD", "internal_notes": "Написать коммерческому директору"},
    )

    assert response.status_code == 200
    assert response.json()["lead_status"] == "GOOD_LEAD"
    await session.refresh(company)
    assert company.internal_notes == "Написать коммерческому директору"


@pytest.mark.parametrize("path", ["/api/companies/999", "/api/scans/999"])
async def test_missing_objects_return_404(client, path: str) -> None:
    assert (await client.get(path)).status_code == 404


async def test_leads_page_renders(client) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    assert "Leads" in response.text


async def test_leads_page_has_contacts_scores_and_scan_controls(client, session) -> None:
    session.add(
        Company(
            company_name="Проверяемая компания",
            url="https://checked.ru",
            domain="checked.ru",
            email_addresses=["sales@checked.ru"],
            lead_score=87,
        )
    )
    await session.commit()

    response = await client.get("/")

    assert "sales@checked.ru" in response.text
    assert "https://checked.ru" in response.text
    assert "scan-selected" in response.text
    assert "data-company-id" in response.text


async def test_empty_filter_values_are_ignored(client) -> None:
    response = await client.get(
        "/?lead_status=&scan_status=&min_lead_score=&min_problem_score=&min_digital_score="
        "&has_metrika=&has_forms=&has_catalog=&has_high_issue=&has_critical_issue="
    )
    assert response.status_code == 200


async def test_candidate_pool_and_activation(client, session) -> None:
    candidate = CompanyCandidate(
        inn="7700123456",
        company_name="ООО Кандидат",
        industry="28.1",
        activity="Производство оборудования",
        region="Москва",
        company_value_score=92,
    )
    session.add(candidate)
    await session.commit()

    page = await client.get("/candidates?q=Кандидат")
    assert page.status_code == 200
    assert "ООО Кандидат" in page.text
    assert "Добавить и запустить" in page.text

    response = await client.post(
        f"/api/candidates/{candidate.id}/activate",
        json={"url": "https://candidate.ru"},
    )
    assert response.status_code == 202
    company = (await session.execute(select(Company).where(Company.inn == candidate.inn))).scalar_one()
    assert company.domain == "candidate.ru"
    assert float(company.company_value_score) == 92


async def test_diagnostics_endpoints(client, session) -> None:
    company = Company(company_name="A", url="https://a.ru", domain="a.ru")
    session.add(company)
    await session.flush()
    run = ScanRun(company_id=company.id, status=ScanStatus.COMPLETED, scanner_version="0.2.0")
    session.add(run)
    await session.flush()
    page_id = 1
    # Для diagnostics важен контракт полей, а не сам browser-проход.
    session.add(ScanConsoleLog(scan_run_id=run.id, page_url="https://a.ru", message="boom", log_type="error", severity=Severity.HIGH))
    session.add(ScanNetworkLog(scan_run_id=run.id, page_url="https://a.ru", url="https://a.ru/api", method="GET", status=500, severity=Severity.HIGH))
    from app.models import ScanPage
    from app.models.base import PageType
    page = ScanPage(scan_run_id=run.id, url="https://a.ru", page_type=PageType.HOME)
    session.add(page)
    await session.flush()
    session.add(ScanForm(scan_run_id=run.id, page_id=page.id, page_url="https://a.ru", form_type=FormType.REQUEST_QUOTE))
    await session.commit()

    assert len((await client.get(f"/api/scans/{run.id}/console")).json()) == 1
    assert len((await client.get(f"/api/scans/{run.id}/network")).json()) == 1
    assert len((await client.get(f"/api/scans/{run.id}/forms")).json()) == 1
    assert (await client.get("/api/scans/999/console")).status_code == 404


async def test_company_card_renders_diagnostics_and_review_controls(client, session) -> None:
    company = Company(
        company_name="Card", url="https://card.ru", domain="card.ru", has_forms=True,
        email_addresses=["info@card.ru"], phone_numbers=["74951234567"],
    )
    session.add(company)
    await session.flush()
    run = ScanRun(
        company_id=company.id,
        status=ScanStatus.COMPLETED,
        scanner_version="0.2.0",
        analytics={"systems": ["Yandex.Metrika"]},
        mobile_issues=[],
    )
    session.add(run)
    await session.commit()
    response = await client.get(f"/companies/{company.id}")
    assert response.status_code == 200
    assert "Diagnostics" in response.text
    assert "Результаты тестов" in response.text
    assert 'href="mailto:info@card.ru"' in response.text
    assert 'href="tel:+74951234567"' in response.text
    assert (await client.get(f"/api/companies/{company.id}")).json()["phone_numbers"] == ["74951234567"]
    assert "Good finding" in response.text or "Проблем не зафиксировано" in response.text


async def test_batch_rescan_older_than_days(client, session) -> None:
    from datetime import UTC, datetime, timedelta

    session.add(Company(company_name="Старый", url="https://old.ru", domain="old.ru",
                        scan_status=ScanStatus.COMPLETED, last_scan_at=datetime.now(UTC) - timedelta(days=10)))
    await session.commit()

    response = await client.post("/api/scans/batch", json={"rescan_older_than_days": 0})

    assert response.status_code == 202
    assert response.json()["queued"] == 1
    both = await client.post("/api/scans/batch", json={"rescan_older_than_days": 7, "all_pending": True})
    assert both.status_code == 400
