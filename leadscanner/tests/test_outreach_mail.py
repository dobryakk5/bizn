"""Черновики, отправка и разбор ответов."""
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.config import settings
from app.db import get_session
from app.main import app
from app.models import (
    Company,
    CompanyCandidate,
    LeadReview,
    LeadStatus,
    OutreachMessage,
    OutreachOptOut,
    OutreachStatus,
    ResolveStatus,
    ReviewVerdict,
    ScanIssue,
    ScanRun,
    ScanStatus,
    Severity,
)
from app.outreach import sender, service
from app.outreach.pitch import build_draft, choose_recipient
from app.outreach.sender import InboxMessage, in_send_window, process_replies, send_due

# вторник, 11:00 по Москве
WORK_TIME = datetime(2026, 10, 6, 8, 0, tzinfo=UTC)
JS_MESSAGE = "Identifier 'bigSlider' has already been declared"


async def _scanned_company(session, emails=None, lead_score=89.0, domain="melinvest.ru") -> tuple[Company, ScanRun, ScanIssue]:
    company = Company(
        company_name='АО "МЕЛЬИНВЕСТ"', url=f"https://{domain}", domain=domain,
        email_addresses=emails if emails is not None else ["info@melinvest.ru", "sb_kopalkin@melinvest.ru"],
        lead_score=lead_score, scan_status=ScanStatus.COMPLETED, has_high_issue=True,
    )
    session.add(company)
    await session.flush()
    run = ScanRun(company_id=company.id, status=ScanStatus.PARTIAL, scanner_version="0.2.0")
    session.add(run)
    await session.flush()
    issue = ScanIssue(
        scan_run_id=run.id, issue_type="CRITICAL_JS_FORM", severity=Severity.HIGH,
        title="JS-ошибка на странице с формой заявки", confidence=1.0, score_points=30.0,
        evidence={
            "page_url": f"https://{domain}/catalog/",
            "affected_pages": [f"https://{domain}/catalog/", f"https://{domain}/catalog/zernosushilka/"],
            "message": JS_MESSAGE,
        },
    )
    noise = ScanIssue(
        scan_run_id=run.id, issue_type="JS_WARNINGS", severity=Severity.LOW,
        title="6 предупреждений в консоли", confidence=1.0, score_points=5.0, evidence={},
    )
    session.add_all([issue, noise])
    await session.commit()
    return company, run, issue


def test_recipient_prefers_general_mailbox_on_company_domain() -> None:
    emails = ["sb_kopalkin@melinvest.ru", "hr@melinvest.ru", "melinvest@gmail.com", "office@melinvest.ru", "info@melinvest.ru"]
    assert choose_recipient(emails, "melinvest.ru") == "info@melinvest.ru"
    assert choose_recipient(["hr@melinvest.ru", "noreply@melinvest.ru"], "melinvest.ru") is None
    assert choose_recipient(["melinvest@gmail.com"], "melinvest.ru") == "melinvest@gmail.com"


async def test_draft_uses_only_facts_from_scan(session) -> None:
    company, run, issue = await _scanned_company(session)
    draft = build_draft(company, [issue])

    assert draft.to_email == "info@melinvest.ru"
    assert draft.subject == "melinvest.ru: JS-ошибка на страницах с формой заявки"
    assert JS_MESSAGE in draft.body
    assert "подключён на странице дважды" in draft.body
    assert "https://melinvest.ru/catalog/zernosushilka/" in draft.body
    assert "ответьте «нет»" in draft.body
    # первое письмо — уведомление, без цен
    assert "руб" not in draft.body and "₽" not in draft.body


async def test_no_draft_without_strong_finding(session) -> None:
    company, run, issue = await _scanned_company(session)
    issue.confidence = 0.5
    assert build_draft(company, [issue]) is None
    issue.confidence = 1.0
    assert build_draft(company, [issue], false_positive_ids={issue.id}) is None


async def test_blocking_js_error_beats_framework_noise(session) -> None:
    company, run, issue = await _scanned_company(session)
    react = ScanIssue(
        scan_run_id=run.id, issue_type="CRITICAL_JS_FORM", severity=Severity.HIGH, title="JS",
        confidence=1.0, score_points=40.0,
        evidence={"page_url": "https://melinvest.ru/", "message": "Minified React error #418; visit https://reactjs.org"},
    )
    session.add(react)
    await session.commit()

    draft = build_draft(company, [react, issue])
    assert JS_MESSAGE in draft.body
    assert "React" not in draft.body
    # одна только гидрация — не повод писать
    assert build_draft(company, [react]) is None


async def test_generate_drafts_once_per_company(session) -> None:
    company, run, issue = await _scanned_company(session)
    await _scanned_company(session, emails=[], domain="no-email.ru")
    await _scanned_company(session, lead_score=30, domain="weak.ru")

    assert await service.generate_drafts(session) == 1
    assert await service.generate_drafts(session) == 0
    message = (await session.execute(select(OutreachMessage))).scalar_one()
    assert message.company_id == company.id
    assert message.scan_run_id == run.id
    assert message.issue_ids == [issue.id]


async def test_operator_false_positive_blocks_draft(session) -> None:
    company, run, issue = await _scanned_company(session)
    session.add(LeadReview(company_id=company.id, scan_issue_id=issue.id, verdict=ReviewVerdict.FALSE_POSITIVE))
    await session.commit()
    assert await service.generate_drafts(session) == 0


def test_send_window_is_moscow_weekdays() -> None:
    assert in_send_window(WORK_TIME)
    assert not in_send_window(WORK_TIME.replace(hour=17))  # 20:00 МСК
    assert not in_send_window(WORK_TIME + timedelta(days=4))  # суббота


@pytest.fixture
def smtp(monkeypatch):
    sent = []
    monkeypatch.setattr(sender, "smtp_send", lambda mail: sent.append(mail))
    monkeypatch.setattr(settings, "outreach_send_enabled", True)
    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(settings, "outreach_from_email", "audit@sender.test")
    monkeypatch.setattr(settings, "outreach_from_name", "Аудит сайтов")
    return sent


async def _approved(session) -> tuple[Company, OutreachMessage]:
    company, run, issue = await _scanned_company(session)
    await service.generate_drafts(session)
    message = (await session.execute(select(OutreachMessage))).scalar_one()
    await service.approve_messages(session, [{"id": message.id, "subject": "Правка темы"}])
    await session.refresh(message)
    return company, message


async def test_nothing_is_sent_until_enabled(session, monkeypatch) -> None:
    monkeypatch.setattr(settings, "outreach_send_enabled", False)
    sent = []
    monkeypatch.setattr(sender, "smtp_send", lambda mail: sent.append(mail))
    await _approved(session)

    report = await send_due(session, WORK_TIME)

    assert report.sent == 0 and sent == []
    assert "выключена" in report.reason


async def test_send_marks_company_contacted(session, smtp) -> None:
    company, message = await _approved(session)

    report = await send_due(session, WORK_TIME)

    assert report.sent == 1
    assert smtp[0]["To"] == "info@melinvest.ru"
    assert smtp[0]["Subject"] == "Правка темы"
    assert "List-Unsubscribe" in smtp[0]
    await session.refresh(message)
    await session.refresh(company)
    assert message.status is OutreachStatus.SENT
    assert message.message_id == smtp[0]["Message-ID"]
    assert company.lead_status is LeadStatus.CONTACTED


async def test_send_respects_window_interval_and_daily_limit(session, smtp, monkeypatch) -> None:
    await _approved(session)
    assert (await send_due(session, WORK_TIME.replace(hour=20))).reason == "вне окна отправки"

    await send_due(session, WORK_TIME)
    other, _, _ = await _scanned_company(session, domain="second.ru", emails=["info@second.ru"])
    await service.generate_drafts(session)
    draft = (await session.execute(select(OutreachMessage).where(OutreachMessage.company_id == other.id))).scalar_one()
    await service.approve_messages(session, [{"id": draft.id}])

    assert (await send_due(session, WORK_TIME + timedelta(seconds=10))).reason == "пауза между письмами"
    monkeypatch.setattr(settings, "outreach_daily_limit", 1)
    assert (await send_due(session, WORK_TIME + timedelta(hours=1))).reason == "дневной лимит исчерпан"
    assert len(smtp) == 1


async def test_opted_out_domain_is_never_sent(session, smtp) -> None:
    company, message = await _approved(session)
    session.add(OutreachOptOut(value="melinvest.ru", reason="test"))
    await session.commit()

    report = await send_due(session, WORK_TIME)

    assert report.skipped == 1 and smtp == []
    await session.refresh(message)
    assert message.status is OutreachStatus.DISCARDED


async def _sent(session, smtp) -> tuple[Company, OutreachMessage]:
    company, message = await _approved(session)
    await send_due(session, WORK_TIME)
    await session.refresh(message)
    return company, message


def _incoming(sender_address: str, text: str, raw_extra: str = "") -> InboxMessage:
    return InboxMessage(sender=sender_address, subject="Re: тема", text=text, raw=f"headers {raw_extra}", received_at=WORK_TIME + timedelta(hours=2))


async def test_reply_moves_lead_to_responded(session, smtp) -> None:
    company, message = await _sent(session, smtp)

    handled = await process_replies(session, [_incoming("director@melinvest.ru", "Спасибо, пришлите отчёт", message.message_id)])

    assert handled == 1
    await session.refresh(message)
    await session.refresh(company)
    assert message.status is OutreachStatus.REPLIED
    assert company.lead_status is LeadStatus.RESPONDED
    assert "пришлите отчёт" in message.reply_snippet


async def test_no_reply_means_opt_out_for_whole_domain(session, smtp) -> None:
    company, message = await _sent(session, smtp)

    await process_replies(session, [_incoming("info@melinvest.ru", "Нет, спасибо")])

    await session.refresh(message)
    await session.refresh(company)
    assert message.status is OutreachStatus.OPTED_OUT
    assert company.lead_status is LeadStatus.REJECTED
    assert (await session.execute(select(OutreachOptOut.value))).scalar_one() == "melinvest.ru"


async def test_bounce_marks_message_failed(session, smtp) -> None:
    company, message = await _sent(session, smtp)

    await process_replies(session, [_incoming("mailer-daemon@sender.test", "Delivery failed", f"Message-ID: {message.message_id}")])

    await session.refresh(message)
    assert message.status is OutreachStatus.FAILED
    assert message.error_message.startswith("bounce")


async def test_unrelated_mail_is_ignored(session, smtp) -> None:
    await _sent(session, smtp)
    assert await process_replies(session, [_incoming("someone@other.ru", "Привет")]) == 0


@pytest_asyncio.fixture
async def client(session):
    app.dependency_overrides[get_session] = lambda: session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


async def test_outreach_api_flow(client, session) -> None:
    session.add(CompanyCandidate(inn="5257003490", company_name='АО "МЕЛЬИНВЕСТ"', company_value_score=99))
    await session.commit()

    assert (await client.post("/api/outreach/resolve", json={"limit": 10})).json() == {"queued": 1}
    candidate = (await session.execute(select(CompanyCandidate))).scalar_one()
    await session.refresh(candidate)
    assert candidate.resolve_status is ResolveStatus.PENDING

    candidate.resolve_status = ResolveStatus.FOUND
    candidate.resolved_url = "https://melinvest.ru/"
    candidate.resolve_confidence = 0.6
    candidate.resolve_evidence = {"best": {"signals": ["название «мельинвест» в тексте"]}}
    await session.commit()

    page = await client.get("/outreach")
    assert page.status_code == 200
    assert "мельинвест" in page.text

    approve = (await client.post("/api/outreach/domains/approve", json={"items": [{"candidate_id": candidate.id}]})).json()
    assert approve["approved"] == 1
    assert (await session.execute(select(func.count()).select_from(ScanRun))).scalar_one() == 1


async def test_outreach_page_with_drafts(client, session) -> None:
    await _scanned_company(session)
    assert (await client.post("/api/outreach/drafts/generate", json={})).json() == {"created": 1}
    message = (await session.execute(select(OutreachMessage))).scalar_one()

    page = await client.get("/outreach")
    assert page.status_code == 200
    assert "bigSlider" in page.text

    edited = await client.patch(f"/api/outreach/messages/{message.id}", json={"id": message.id, "subject": "Новая тема"})
    assert edited.json()["subject"] == "Новая тема"
    assert (await client.post("/api/outreach/messages/approve", json={"items": [{"id": message.id}]})).json() == {"approved": 1}
    listed = (await client.get("/api/outreach/messages", params={"status": "APPROVED"})).json()
    assert [m["id"] for m in listed] == [message.id]


def test_parse_real_reply_strips_quote() -> None:
    from email.message import EmailMessage

    from app.outreach.sender import parse_inbox_message

    mail = EmailMessage()
    mail["From"] = "Иван Петров <Director@Melinvest.ru>"
    mail["Subject"] = "Re: melinvest.ru: JS-ошибка"
    mail["In-Reply-To"] = "<abc@sender.test>"
    mail["Date"] = "Tue, 06 Oct 2026 12:00:00 +0300"
    mail.set_content("Нет, спасибо, не актуально.\n\n3 окт. 2026 г., Аудит пишет:\n> Добрый день!\n> Мы проверяли сайты")

    parsed = parse_inbox_message(mail.as_bytes())

    assert parsed.sender == "director@melinvest.ru"
    assert parsed.text == "Нет, спасибо, не актуально."
    assert "<abc@sender.test>" in parsed.raw
    assert parsed.received_at.isoformat() == "2026-10-06T12:00:00+03:00"


async def test_parallel_draft_generation_creates_one_message(session) -> None:
    """Регрессия: два цикла worker'а одновременно создавали дубль черновика."""
    import asyncio

    from app.db import SessionLocal

    await _scanned_company(session)

    async def generate() -> int:
        async with SessionLocal() as own:
            return await service.generate_drafts(own)

    results = await asyncio.gather(generate(), generate())

    assert sorted(results) == [0, 1]
    assert (await session.execute(select(func.count()).select_from(OutreachMessage))).scalar_one() == 1
