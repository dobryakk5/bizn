"""Ежедневная подача кандидатов и утренняя сводка."""
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.config import settings
from app.models import AppState, Company, CompanyCandidate, OutreachMessage, OutreachStatus, ResolveStatus, ScanRun, ScanStatus
from app.outreach import sender, service

# вторник 03:00 МСК
TUESDAY_NIGHT = datetime(2026, 10, 6, 0, 0, tzinfo=UTC)
TUESDAY_MORNING = datetime(2026, 10, 6, 6, 0, tzinfo=UTC)  # 09:00 МСК


@pytest.fixture(autouse=True)
def daily_settings(monkeypatch):
    monkeypatch.setattr(settings, "outreach_daily_target", 2)
    monkeypatch.setattr(settings, "resolver_daily_max", 25)
    monkeypatch.setattr(settings, "resolver_chunk", 10)


async def _pool(session, size: int) -> None:
    session.add_all(
        CompanyCandidate(inn=f"77000000{i:02d}", company_name=f"ООО Кандидат {i}", company_value_score=100 - i)
        for i in range(size)
    )
    await session.commit()


async def _finish_queue(session, at: datetime) -> None:
    """Имитация: worker прошёл всю порцию, сайтов не нашёл."""
    for candidate in (await session.execute(
        select(CompanyCandidate).where(CompanyCandidate.resolve_status == ResolveStatus.PENDING)
    )).scalars():
        candidate.resolve_status = ResolveStatus.NOT_FOUND
        candidate.resolve_started_at = at
    await session.commit()


async def _draft(session, created: datetime) -> None:
    company = Company(company_name="ООО Письмо", url=f"https://d{created.timestamp():.0f}.ru", domain=f"d{created.timestamp():.0f}.ru", lead_score=80)
    session.add(company)
    await session.flush()
    session.add(OutreachMessage(company_id=company.id, to_email="info@x.ru", subject="s", body="b", template="CRITICAL_JS_FORM", created_at=created))
    await session.commit()


async def test_feed_enqueues_chunk_and_waits_for_it(session) -> None:
    await _pool(session, 40)

    first = await service.daily_feed(session, TUESDAY_NIGHT)
    assert first.enqueued == 10
    second = await service.daily_feed(session, TUESDAY_NIGHT)
    assert second.enqueued == 0 and second.reason == "предыдущая порция ещё в работе"

    await _finish_queue(session, TUESDAY_NIGHT)
    assert (await service.daily_feed(session, TUESDAY_NIGHT)).enqueued == 10


async def test_feed_waits_for_scans_too(session) -> None:
    await _pool(session, 5)
    company = Company(company_name="Скан", url="https://scan.ru", domain="scan.ru")
    session.add(company)
    await session.flush()
    session.add(ScanRun(company_id=company.id, status=ScanStatus.RUNNING, scanner_version="t"))
    await session.commit()

    assert (await service.daily_feed(session, TUESDAY_NIGHT)).reason == "предыдущая порция ещё в работе"


async def test_feed_stops_at_daily_cap(session) -> None:
    await _pool(session, 40)
    for _ in range(3):
        await service.daily_feed(session, TUESDAY_NIGHT)
        await _finish_queue(session, TUESDAY_NIGHT)

    status = await service.daily_feed(session, TUESDAY_NIGHT)
    assert status.candidates_today == 25
    assert status.reason == "дневной потолок кандидатов"
    # последняя порция урезана до потолка: 10 + 10 + 5
    left = (await session.execute(select(CompanyCandidate).where(CompanyCandidate.resolve_status.is_(None)))).scalars().all()
    assert len(left) == 15


async def test_feed_stops_when_target_reached(session) -> None:
    await _pool(session, 10)
    await _draft(session, TUESDAY_NIGHT)
    await _draft(session, TUESDAY_NIGHT + timedelta(minutes=5))

    status = await service.daily_feed(session, TUESDAY_NIGHT + timedelta(hours=1))
    assert status.enqueued == 0 and status.reason == "цель на сегодня выполнена"
    # вчерашние черновики сегодняшнюю цель не закрывают
    tomorrow = await service.daily_feed(session, TUESDAY_NIGHT + timedelta(days=1))
    assert tomorrow.enqueued == 10


async def test_feed_rests_on_weekends(session) -> None:
    await _pool(session, 10)
    saturday = TUESDAY_NIGHT + timedelta(days=4)
    assert (await service.daily_feed(session, saturday)).reason == "выходной"


@pytest.fixture
def smtp(monkeypatch):
    sent = []
    monkeypatch.setattr(sender, "smtp_send", lambda mail: sent.append(mail))
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "outreach_from_email", "audit@sender.test")
    monkeypatch.setattr(settings, "outreach_digest_to", "me@owner.test")
    return sent


async def test_digest_once_per_workday_morning(session, smtp) -> None:
    await _draft(session, TUESDAY_NIGHT)

    assert not await sender.send_digest(session, TUESDAY_NIGHT)  # 03:00 — рано
    assert await sender.send_digest(session, TUESDAY_MORNING)
    assert not await sender.send_digest(session, TUESDAY_MORNING + timedelta(hours=1))

    assert len(smtp) == 1
    assert smtp[0]["To"] == "me@owner.test"
    assert "1 писем на утверждение" in smtp[0]["Subject"]
    assert "/outreach" in smtp[0].get_content()
    assert (await session.get(AppState, sender.DIGEST_KEY)).value == "2026-10-06"


async def test_no_digest_without_drafts(session, smtp) -> None:
    assert not await sender.send_digest(session, TUESDAY_MORNING)
    assert smtp == []
