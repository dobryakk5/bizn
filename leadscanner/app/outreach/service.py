"""Операции конвейера над БД: очередь резолвера, утверждение сайтов, черновики."""
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import (
    Company,
    CompanyCandidate,
    LeadReview,
    LeadStatus,
    OutreachMessage,
    OutreachStatus,
    ResolveStatus,
    ReviewVerdict,
    ScanIssue,
    ScanRun,
    ScanStatus,
)
from app.outreach.activation import ActivationError, activate_candidate
from app.outreach.pitch import build_draft
from app.outreach.resolver import ResolveOutcome
from app.outreach.sender import day_start, is_opted_out, is_workday

logger = logging.getLogger(__name__)

# через столько RUNNING считается зависшим (worker упал посреди поиска)
STALE_RESOLVE = timedelta(minutes=15)


async def enqueue_resolution(session: AsyncSession, limit: int) -> int:
    """Ставит в очередь поиска сайта следующих по Company Score кандидатов."""
    ids = list(
        (
            await session.execute(
                select(CompanyCandidate.id)
                .where(CompanyCandidate.company_id.is_(None), CompanyCandidate.resolve_status.is_(None))
                .order_by(CompanyCandidate.company_value_score.desc().nullslast(), CompanyCandidate.id)
                .limit(limit)
            )
        ).scalars()
    )
    if ids:
        await session.execute(
            update(CompanyCandidate).where(CompanyCandidate.id.in_(ids)).values(resolve_status=ResolveStatus.PENDING)
        )
    await session.commit()
    return len(ids)


async def claim_resolution(session: AsyncSession, limit: int) -> list[CompanyCandidate]:
    rows = list(
        (
            await session.execute(
                select(CompanyCandidate)
                .where(CompanyCandidate.resolve_status == ResolveStatus.PENDING)
                .order_by(CompanyCandidate.company_value_score.desc().nullslast(), CompanyCandidate.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).scalars()
    )
    now = datetime.now(UTC)
    for row in rows:
        row.resolve_status = ResolveStatus.RUNNING
        row.resolve_started_at = now
    await session.commit()
    return rows


async def requeue_stale_resolutions(session: AsyncSession) -> int:
    threshold = datetime.now(UTC) - STALE_RESOLVE
    result = await session.execute(
        update(CompanyCandidate)
        .where(CompanyCandidate.resolve_status == ResolveStatus.RUNNING, CompanyCandidate.resolve_started_at < threshold)
        .values(resolve_status=ResolveStatus.PENDING)
        .returning(CompanyCandidate.id)
    )
    stale = list(result.scalars())
    await session.commit()
    return len(stale)


async def save_resolution(session: AsyncSession, candidate_id: int, outcome: ResolveOutcome) -> ResolveStatus:
    """Пишет результат поиска; при достаточной уверенности сразу отправляет компанию в скан."""
    candidate = await session.get(CompanyCandidate, candidate_id)
    if candidate is None:
        return ResolveStatus.NOT_FOUND
    candidate.resolved_url = outcome.url
    candidate.resolve_confidence = outcome.confidence
    candidate.resolve_evidence = outcome.evidence
    candidate.resolved_at = datetime.now(UTC)

    if outcome.url is None or outcome.confidence < settings.resolver_review_min_confidence:
        candidate.resolve_status = ResolveStatus.NOT_FOUND
    elif outcome.confidence >= settings.resolver_auto_approve_confidence:
        try:
            async with session.begin_nested():
                await activate_candidate(session, candidate, outcome.url, cohort=settings.resolver_cohort)
            candidate.resolve_evidence = {**outcome.evidence, "approved_by": "auto"}
        except ActivationError as exc:
            # домен уже у другой компании и т.п. — решает человек
            candidate.resolve_status = ResolveStatus.FOUND
            candidate.resolve_evidence = {**outcome.evidence, "auto_approve_error": exc.message}
    else:
        candidate.resolve_status = ResolveStatus.FOUND
    await session.commit()
    return candidate.resolve_status


async def approve_domains(session: AsyncSession, items: list[tuple[int, str | None]]) -> list[dict[str, Any]]:
    """Утверждение оператором: (candidate_id, исправленный url или None)."""
    results = []
    for candidate_id, url in items:
        candidate = await session.get(CompanyCandidate, candidate_id)
        target = (url or "").strip() or (candidate.resolved_url if candidate else None)
        if candidate is None or not target:
            results.append({"candidate_id": candidate_id, "ok": False, "error": "нет адреса сайта"})
            continue
        try:
            async with session.begin_nested():
                await activate_candidate(session, candidate, target, cohort=settings.resolver_cohort)
                candidate.resolve_evidence = {**(candidate.resolve_evidence or {}), "approved_by": "operator", "approved_url": target}
            results.append({"candidate_id": candidate_id, "ok": True})
        except ActivationError as exc:
            results.append({"candidate_id": candidate_id, "ok": False, "error": exc.message})
    await session.commit()
    return results


async def reject_domains(session: AsyncSession, candidate_ids: list[int]) -> int:
    result = await session.execute(
        update(CompanyCandidate)
        .where(CompanyCandidate.id.in_(candidate_ids), CompanyCandidate.company_id.is_(None))
        .values(resolve_status=ResolveStatus.REJECTED)
        .returning(CompanyCandidate.id)
    )
    count = len(list(result.scalars()))
    await session.commit()
    return count


async def generate_drafts(session: AsyncSession, limit: int = 50) -> int:
    """Черновики для отсканированных компаний, которым ещё ничего не писали."""
    already = select(OutreachMessage.company_id)
    companies = list(
        (
            await session.execute(
                select(Company)
                .where(
                    Company.scan_status.in_((ScanStatus.COMPLETED, ScanStatus.PARTIAL)),
                    Company.lead_status.in_((LeadStatus.NEW, LeadStatus.REVIEWED, LeadStatus.GOOD_LEAD)),
                    Company.lead_score >= settings.outreach_min_lead_score,
                    Company.has_high_issue.is_(True) | Company.has_critical_issue.is_(True),
                    Company.id.not_in(already),
                )
                .order_by(Company.lead_score.desc())
                .limit(limit)
            )
        ).scalars()
    )
    created = 0
    for company in companies:
        run = (
            await session.execute(
                select(ScanRun)
                .where(ScanRun.company_id == company.id, ScanRun.status.in_((ScanStatus.COMPLETED, ScanStatus.PARTIAL)))
                .order_by(ScanRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if run is None:
            continue
        issues = list((await session.execute(select(ScanIssue).where(ScanIssue.scan_run_id == run.id))).scalars())
        false_positive = set(
            (
                await session.execute(
                    select(LeadReview.scan_issue_id).where(
                        LeadReview.company_id == company.id, LeadReview.verdict == ReviewVerdict.FALSE_POSITIVE
                    )
                )
            ).scalars()
        )
        draft = build_draft(company, issues, false_positive)
        if draft is None or await is_opted_out(session, draft.to_email):
            continue
        try:
            # уникальный индекс по company_id: если черновик успел создать
            # параллельный вызов (кнопка в интерфейсе), просто пропускаем
            async with session.begin_nested():
                session.add(
                    OutreachMessage(
                        company_id=company.id,
                        scan_run_id=run.id,
                        status=OutreachStatus.DRAFT,
                        to_email=draft.to_email,
                        subject=draft.subject,
                        body=draft.body,
                        template=draft.template,
                        issue_ids=draft.issue_ids,
                        meta=draft.meta,
                    )
                )
        except IntegrityError:
            continue
        created += 1
    await session.commit()
    return created


async def approve_messages(session: AsyncSession, items: list[dict[str, Any]]) -> int:
    """Оператор утвердил письма (с правками) — они уходят в очередь отправки."""
    approved = 0
    for item in items:
        message = await session.get(OutreachMessage, item["id"])
        if message is None or message.status not in (OutreachStatus.DRAFT, OutreachStatus.FAILED):
            continue
        for key in ("to_email", "subject", "body"):
            value = (item.get(key) or "").strip()
            if value:
                setattr(message, key, value)
        message.status = OutreachStatus.APPROVED
        message.error_message = None
        approved += 1
    await session.commit()
    return approved


async def discard_messages(session: AsyncSession, ids: list[int]) -> int:
    result = await session.execute(
        update(OutreachMessage)
        .where(
            OutreachMessage.id.in_(ids),
            OutreachMessage.status.in_((OutreachStatus.DRAFT, OutreachStatus.APPROVED, OutreachStatus.FAILED)),
        )
        .values(status=OutreachStatus.DISCARDED)
        .returning(OutreachMessage.id)
    )
    count = len(list(result.scalars()))
    await session.commit()
    return count


async def summary(session: AsyncSession) -> dict[str, Any]:
    resolve = {
        (status.value if status else "NONE"): count
        for status, count in (
            await session.execute(select(CompanyCandidate.resolve_status, func.count()).group_by(CompanyCandidate.resolve_status))
        ).all()
    }
    messages = {
        status.value: count
        for status, count in (
            await session.execute(select(OutreachMessage.status, func.count()).group_by(OutreachMessage.status))
        ).all()
    }
    return {"resolve": resolve, "messages": messages}


@dataclass(slots=True)
class FeedStatus:
    drafts_today: int
    candidates_today: int
    busy: bool
    enqueued: int = 0
    reason: str | None = None


async def feed_status(session: AsyncSession, now: datetime) -> FeedStatus:
    start = day_start(now)
    drafts_today = (
        await session.execute(select(func.count()).select_from(OutreachMessage).where(OutreachMessage.created_at >= start))
    ).scalar_one()
    in_queue = (
        await session.execute(
            select(func.count()).select_from(CompanyCandidate).where(
                CompanyCandidate.resolve_status.in_((ResolveStatus.PENDING, ResolveStatus.RUNNING))
            )
        )
    ).scalar_one()
    started_today = (
        await session.execute(
            select(func.count()).select_from(CompanyCandidate).where(
                CompanyCandidate.resolve_started_at >= start,
                CompanyCandidate.resolve_status.not_in((ResolveStatus.PENDING, ResolveStatus.RUNNING)),
            )
        )
    ).scalar_one()
    scans_in_queue = (
        await session.execute(
            select(func.count()).select_from(ScanRun).where(ScanRun.status.in_((ScanStatus.PENDING, ScanStatus.RUNNING)))
        )
    ).scalar_one()
    return FeedStatus(
        drafts_today=drafts_today,
        candidates_today=started_today + in_queue,
        busy=bool(in_queue or scans_in_queue),
    )


async def daily_feed(session: AsyncSession, now: datetime | None = None) -> FeedStatus:
    """Добирает кандидатов порциями, пока за день не готово OUTREACH_DAILY_TARGET писем.

    Новую порцию ставим, только когда прошлая прошла весь путь (поиск сайта и скан):
    иначе за ночь в очередь уйдёт весь дневной потолок ради пяти писем.
    Считается по БД, поэтому перезапуск worker'а ничего не дублирует.
    """
    now = now or datetime.now(UTC)
    status = await feed_status(session, now)
    if settings.outreach_daily_target <= 0:
        status.reason = "выключено (OUTREACH_DAILY_TARGET=0)"
    elif not is_workday(now):
        status.reason = "выходной"
    elif status.drafts_today >= settings.outreach_daily_target:
        status.reason = "цель на сегодня выполнена"
    elif status.busy:
        status.reason = "предыдущая порция ещё в работе"
    elif status.candidates_today >= settings.resolver_daily_max:
        status.reason = "дневной потолок кандидатов"
    else:
        chunk = min(settings.resolver_chunk, settings.resolver_daily_max - status.candidates_today)
        status.enqueued = await enqueue_resolution(session, chunk)
        if not status.enqueued:
            status.reason = "пул кандидатов исчерпан"
    return status
