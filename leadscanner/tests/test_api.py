"""API-контракт из ТЗ §46-47."""
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db import get_session
from app.main import app
from app.models import Company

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
                    industry="pumps", lead_score=90, problem_score=80),
            Company(company_name="B", url="https://b.ru", domain="b.ru",
                    industry="hvac", lead_score=50, problem_score=20),
        ]
    )
    await session.commit()

    assert len((await client.get("/api/companies?industry=pumps")).json()) == 1
    assert len((await client.get("/api/companies?min_lead_score=60")).json()) == 1
    assert len((await client.get("/api/companies?min_problem_score=90")).json()) == 0


async def test_scan_enqueues_without_scanning(client, session) -> None:
    """Скан не выполняется внутри HTTP-запроса (ТЗ §48)."""
    company = Company(company_name="A", url="https://a.ru", domain="a.ru")
    session.add(company)
    await session.commit()

    response = await client.post(f"/api/companies/{company.id}/scan")

    assert response.status_code == 202
    assert response.json()["status"] == "PENDING"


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
