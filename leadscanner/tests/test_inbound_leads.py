import pytest
from sqlalchemy import select
from app.models import Company, ScanRun
from app.models.base import LeadStatus
from app.workers import queue


@pytest.mark.asyncio
async def test_inbound_without_site_not_enqueued(session):
    company = Company(company_name="Входящий лид", cohort="faktops-inbound", lead_status=LeadStatus.NEW)
    session.add(company)
    await session.flush()
    assert company.url is None and company.domain is None
    assert await queue.enqueue(session, [company.id]) == []
    assert await queue.enqueue_pending(session) == []
    assert await queue.enqueue_stale(session, 1) == []
    assert not list((await session.scalars(select(ScanRun))).all())
    company.url = "https://example.org"
    company.domain = "example.org"
    await session.flush()
    assert len(await queue.enqueue(session, [company.id])) == 1
