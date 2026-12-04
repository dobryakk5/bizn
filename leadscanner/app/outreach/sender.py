"""SMTP-отправка утверждённых писем и разбор ответов из IMAP.

Ничего не уходит, пока OUTREACH_SEND_ENABLED не включён явно. Отправка — только
в будни в рабочее окно, с паузой между письмами и дневным лимитом.
"""
import asyncio
import email
import email.policy
import imaplib
import logging
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import AppState, Company, LeadStatus, OutreachMessage, OutreachOptOut, OutreachStatus

logger = logging.getLogger(__name__)

_OPTOUT_RE = re.compile(
    r"^\s*нет\b|отпис|не пишите|не присылайте|не беспокойте|unsubscribe|удалите нас|не интересно|неинтересно",
    re.I,
)
_BOUNCE_SENDERS = ("mailer-daemon", "postmaster")


def sending_configured() -> bool:
    return bool(settings.smtp_host and settings.outreach_from_email)


def in_send_window(now: datetime | None = None) -> bool:
    local = (now or datetime.now(UTC)).astimezone(ZoneInfo(settings.outreach_timezone))
    return local.weekday() < 5 and settings.outreach_send_hour_start <= local.hour < settings.outreach_send_hour_end


def is_workday(now: datetime) -> bool:
    return now.astimezone(ZoneInfo(settings.outreach_timezone)).weekday() < 5


def day_start(now: datetime) -> datetime:
    local = now.astimezone(ZoneInfo(settings.outreach_timezone))
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


async def is_opted_out(session: AsyncSession, address: str) -> bool:
    address = address.lower()
    domain = address.partition("@")[2]
    stmt = select(OutreachOptOut.id).where(OutreachOptOut.value.in_([address, domain])).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def add_optout(session: AsyncSession, value: str, reason: str) -> None:
    value = value.lower()
    exists = (await session.execute(select(OutreachOptOut.id).where(OutreachOptOut.value == value))).scalar_one_or_none()
    if exists is None:
        session.add(OutreachOptOut(value=value, reason=reason[:500]))


def build_email(message: OutreachMessage, message_id: str) -> EmailMessage:
    mail = EmailMessage()
    mail["From"] = formataddr((settings.outreach_from_name, settings.outreach_from_email))
    mail["To"] = message.to_email
    mail["Subject"] = message.subject
    mail["Message-ID"] = message_id
    mail["Date"] = email.utils.formatdate(localtime=False)
    if settings.outreach_reply_to:
        mail["Reply-To"] = settings.outreach_reply_to
    reply_box = settings.outreach_reply_to or settings.outreach_from_email
    mail["List-Unsubscribe"] = f"<mailto:{reply_box}?subject=unsubscribe>"
    mail.set_content(message.body)
    return mail


def smtp_send(mail: EmailMessage) -> None:
    """Синхронная отправка; вызывается через asyncio.to_thread."""
    context = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        client: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=context, timeout=30)
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
    with client:
        if settings.smtp_security == "starttls":
            client.starttls(context=context)
        if settings.smtp_user:
            client.login(settings.smtp_user, settings.smtp_password or "")
        client.send_message(mail)


@dataclass(slots=True)
class SendReport:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    reason: str | None = None


async def send_due(session: AsyncSession, now: datetime | None = None, max_messages: int = 1) -> SendReport:
    """Отправляет следующее утверждённое письмо, если позволяют окно, лимит и пауза.

    За вызов — не больше max_messages: паузу между письмами выдерживает цикл worker'а.
    """
    now = now or datetime.now(UTC)
    report = SendReport()
    if not settings.outreach_send_enabled:
        report.reason = "отправка выключена (OUTREACH_SEND_ENABLED=false)"
        return report
    if not sending_configured():
        report.reason = "не настроены SMTP_HOST / OUTREACH_FROM_EMAIL"
        return report
    if not in_send_window(now):
        report.reason = "вне окна отправки"
        return report

    sent_today = (
        await session.execute(
            select(func.count()).select_from(OutreachMessage).where(OutreachMessage.sent_at >= day_start(now))
        )
    ).scalar_one()
    last_sent = (await session.execute(select(func.max(OutreachMessage.sent_at)))).scalar_one()
    if last_sent and (now - last_sent).total_seconds() < settings.outreach_send_interval:
        report.reason = "пауза между письмами"
        return report

    budget = min(max_messages, settings.outreach_daily_limit - sent_today)
    if budget <= 0:
        report.reason = "дневной лимит исчерпан"
        return report

    queue = list(
        (
            await session.execute(
                select(OutreachMessage)
                .where(OutreachMessage.status == OutreachStatus.APPROVED)
                .order_by(OutreachMessage.updated_at, OutreachMessage.id)
                .limit(budget)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    for message in queue:
        company = await session.get(Company, message.company_id)
        if await is_opted_out(session, message.to_email) or (company and company.lead_status == LeadStatus.REJECTED):
            message.status = OutreachStatus.DISCARDED
            message.error_message = "адрес или компания в стоп-листе"
            report.skipped += 1
            continue
        domain = settings.outreach_from_email.partition("@")[2] or None
        message_id = make_msgid(domain=domain)
        try:
            await asyncio.to_thread(smtp_send, build_email(message, message_id))
        except (smtplib.SMTPException, OSError) as exc:
            message.status = OutreachStatus.FAILED
            message.error_message = f"{exc.__class__.__name__}: {str(exc)[:400]}"
            report.failed += 1
            logger.warning("outreach send failed", extra={"company_id": message.company_id, "error": str(exc)[:200]})
            continue
        message.status = OutreachStatus.SENT
        message.message_id = message_id
        message.sent_at = now
        message.error_message = None
        if company and company.lead_status in (LeadStatus.NEW, LeadStatus.REVIEWED, LeadStatus.GOOD_LEAD):
            company.lead_status = LeadStatus.CONTACTED
        report.sent += 1
        logger.info("outreach sent", extra={"company_id": message.company_id, "to": message.to_email})
    await session.commit()
    return report


# --- ответы ------------------------------------------------------------------


@dataclass(slots=True)
class InboxMessage:
    sender: str
    subject: str
    text: str
    raw: str
    received_at: datetime | None


def imap_fetch(since: datetime, limit: int = 300) -> list[InboxMessage]:
    """Читает INBOX без пометки «прочитано» (readonly + BODY.PEEK)."""
    host = settings.imap_host
    user = settings.imap_user or settings.smtp_user
    password = settings.imap_password or settings.smtp_password
    if not (host and user and password):
        return []
    client = imaplib.IMAP4_SSL(host, settings.imap_port, timeout=60)
    try:
        client.login(user, password)
        client.select("INBOX", readonly=True)
        status, data = client.search(None, "SINCE", since.strftime("%d-%b-%Y"))
        if status != "OK":
            return []
        ids = data[0].split()[-limit:]
        result = []
        for message_number in ids:
            status, parts = client.fetch(message_number, "(BODY.PEEK[])")
            if status != "OK" or not parts or not isinstance(parts[0], tuple):
                continue
            result.append(parse_inbox_message(parts[0][1]))
        return result
    finally:
        try:
            client.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


def parse_inbox_message(raw_bytes: bytes) -> InboxMessage:
    parsed = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    body = parsed.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        try:
            text = body.get_content()
        except (LookupError, ValueError):
            text = ""
    if body is not None and body.get_content_type() == "text/html":
        text = re.sub(r"<[^>]+>", " ", text)
    received = None
    if parsed["Date"]:
        try:
            received = email.utils.parsedate_to_datetime(str(parsed["Date"]))
        except (TypeError, ValueError):
            received = None
    return InboxMessage(
        sender=parseaddr(str(parsed["From"] or ""))[1].lower(),
        subject=str(parsed["Subject"] or ""),
        text=_strip_quoted(text),
        raw=raw_bytes.decode("utf-8", "replace"),
        received_at=received,
    )


def _strip_quoted(text: str) -> str:
    """Только новый текст ответа, без цитаты нашего письма."""
    lines = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^\s*(-----|On .+ wrote:|.+ пишет:|.+ написал\(а\):)", line):
            break
        lines.append(line)
    return "\n".join(lines).strip()


async def process_replies(session: AsyncSession, inbox: list[InboxMessage]) -> int:
    """Сопоставляет входящие с отправленными: по Message-ID в теле/заголовках,
    иначе — по домену отправителя. Возвращает число обработанных писем."""
    sent = list(
        (
            await session.execute(
                select(OutreachMessage).where(OutreachMessage.status == OutreachStatus.SENT)
            )
        ).scalars()
    )
    if not sent:
        return 0
    handled = 0
    for incoming in inbox:
        match = next((m for m in sent if m.message_id and m.message_id in incoming.raw), None)
        is_bounce = incoming.sender.split("@")[0] in _BOUNCE_SENDERS
        if match is None and not is_bounce:
            sender_domain = incoming.sender.partition("@")[2]
            match = next(
                (
                    m for m in sent
                    if sender_domain and m.to_email.partition("@")[2] == sender_domain
                    and (incoming.received_at is None or m.sent_at is None or incoming.received_at >= m.sent_at)
                ),
                None,
            )
        if match is None:
            continue
        company = await session.get(Company, match.company_id)
        match.replied_at = incoming.received_at or datetime.now(UTC)
        match.reply_snippet = (incoming.text or incoming.subject)[:2000]
        if is_bounce:
            match.status = OutreachStatus.FAILED
            match.error_message = f"bounce: {incoming.subject[:300]}"
        elif _OPTOUT_RE.search(incoming.text[:500] or ""):
            match.status = OutreachStatus.OPTED_OUT
            await add_optout(session, match.to_email.partition("@")[2], f"ответ на письмо #{match.id}")
            if company:
                company.lead_status = LeadStatus.REJECTED
        else:
            match.status = OutreachStatus.REPLIED
            if company and company.lead_status in (LeadStatus.NEW, LeadStatus.REVIEWED, LeadStatus.GOOD_LEAD, LeadStatus.CONTACTED):
                company.lead_status = LeadStatus.RESPONDED
        sent.remove(match)
        handled += 1
        logger.info("outreach reply", extra={"company_id": match.company_id, "status": match.status.value})
    await session.commit()
    return handled


async def check_replies(session: AsyncSession) -> int:
    first_sent = (
        await session.execute(
            select(func.min(OutreachMessage.sent_at)).where(OutreachMessage.status == OutreachStatus.SENT)
        )
    ).scalar_one()
    if first_sent is None:
        return 0
    inbox = await asyncio.to_thread(imap_fetch, first_sent - timedelta(days=1))
    return await process_replies(session, inbox)



# --- утренняя сводка оператору -----------------------------------------------

DIGEST_KEY = "digest_last_date"


async def send_digest(session: AsyncSession, now: datetime | None = None) -> bool:
    """Раз в будний день после OUTREACH_DIGEST_HOUR: «готовы N писем» со ссылкой.

    Дата последней сводки хранится в app_state — перезапуск не шлёт её повторно.
    """
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(settings.outreach_timezone))
    if not (settings.outreach_digest_to and sending_configured()):
        return False
    if not is_workday(now) or local.hour < settings.outreach_digest_hour:
        return False
    today = local.date().isoformat()
    state = await session.get(AppState, DIGEST_KEY)
    if state is not None and state.value == today:
        return False

    rows = (
        await session.execute(
            select(OutreachMessage, Company)
            .join(Company, Company.id == OutreachMessage.company_id)
            .where(OutreachMessage.status.in_((OutreachStatus.DRAFT, OutreachStatus.FAILED)))
            .order_by(Company.lead_score.desc().nullslast())
        )
    ).all()
    replies = (
        await session.execute(
            select(func.count()).select_from(OutreachMessage).where(
                OutreachMessage.status == OutreachStatus.REPLIED, OutreachMessage.replied_at >= now - timedelta(days=1)
            )
        )
    ).scalar_one()
    if state is None:
        state = AppState(key=DIGEST_KEY)
        session.add(state)
    state.value = today
    if not rows and not replies:
        # писать не о чем, но день отмечаем, чтобы не проверять до завтра
        await session.commit()
        return False

    link = f"{settings.public_url.rstrip('/')}/outreach"
    lines = [f"Готово писем на утверждение: {len(rows)}.", f"Утвердить: {link}", ""]
    for message, company in rows[:20]:
        score = f"{float(company.lead_score):.0f}" if company.lead_score is not None else "—"
        lines.append(f"— {company.company_name} ({company.domain}), Lead {score}: {message.subject}")
    if len(rows) > 20:
        lines.append(f"— и ещё {len(rows) - 20}")
    if replies:
        lines += ["", f"Новых ответов за сутки: {replies} — {link}"]

    mail = EmailMessage()
    mail["From"] = formataddr((settings.outreach_from_name or "Lead Scanner", settings.outreach_from_email))
    mail["To"] = settings.outreach_digest_to
    mail["Subject"] = f"Lead Scanner: {len(rows)} писем на утверждение"
    mail.set_content("\n".join(lines))
    try:
        await asyncio.to_thread(smtp_send, mail)
    except (smtplib.SMTPException, OSError) as exc:
        await session.rollback()
        logger.warning("digest send failed", extra={"error": str(exc)[:200]})
        return False
    await session.commit()
    return True
