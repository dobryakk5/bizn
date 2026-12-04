"""Раскладка результата сканера по таблицам.

Сканер про базу не знает — весь SQL живёт здесь.
"""
import logging
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import SCANNER_VERSION, SCORING_VERSION
from app.models import (
    Company,
    ScanConsoleLog,
    ScanForm,
    ScanIssue,
    ScanNetworkLog,
    ScanPage,
    ScanRun,
    ScanStatus,
)
from app.models.base import AttributionRisk, CatalogSize, FormType, Severity
from app.scanner import forms
from app.scanner.types import PageResult, ScanResult

logger = logging.getLogger(__name__)


async def save_scan_result(session: AsyncSession, run: ScanRun, result: ScanResult) -> None:
    """Записывает итог скана. Предыдущие run'ы не трогаются (ТЗ §7, AC-14)."""
    run.status = result.status
    run.finished_at = datetime.now(UTC)
    run.pages_discovered = result.pages_discovered
    run.pages_scanned = result.pages_scanned
    run.error_message = result.error_message
    run.scanner_version = SCANNER_VERSION
    run.scoring_version = SCORING_VERSION

    run.https_info = result.https_info
    run.cms_name = result.cms_name
    run.cms_confidence = result.cms_confidence
    run.analytics = result.analytics
    run.catalog_detected = result.catalog_detected
    run.catalog_size = CatalogSize(result.catalog_size) if result.catalog_size else None
    run.estimated_products_count = result.estimated_products_count
    run.phone_count = result.phone_count
    run.unique_phone_count = result.unique_phone_count
    run.email_addresses = result.email_addresses
    run.messengers = result.messengers
    run.attribution_risk = (
        AttributionRisk(result.attribution_risk) if result.attribution_risk else None
    )
    run.attribution_detail = result.attribution_detail
    run.mobile_issues = result.mobile_issues
    run.digital_score = result.digital_score
    run.problem_score = result.problem_score
    run.lead_score = result.lead_score

    page_ids = await _save_pages(session, run, result.pages)
    await _save_issues(session, run, result, page_ids)
    await _update_company(session, run, result)
    await session.commit()


async def _save_pages(
    session: AsyncSession, run: ScanRun, pages: list[PageResult]
) -> dict[str, int]:
    """Сохраняет страницы и всё, что к ним привязано. Возвращает url -> page_id."""
    page_ids: dict[str, int] = {}
    for page in pages:
        row = ScanPage(
            scan_run_id=run.id,
            url=page.url,
            final_url=page.final_url,
            http_status=page.http_status,
            title=page.title,
            page_type=page.page_type,
            depth=page.depth,
            load_time_ms=page.load_time_ms,
            dom_content_loaded_ms=page.dom_content_loaded_ms,
            load_event_ms=page.load_event_ms,
            html_size=page.html_size,
            forms_count=len(page.forms),
            phone_count=page.phone_count,
            messenger_links=page.messenger_links or None,
            detected_analytics=page.detected_analytics or None,
            detected_cms=page.detected_cms,
            console_error_count=len(page.console),
            failed_request_count=sum(1 for entry in page.network if entry.failed),
            screenshot_path=page.screenshot_path,
            error_message=page.error_message,
        )
        session.add(row)
        await session.flush()
        page_ids[page.url] = row.id
        if page.final_url:
            page_ids.setdefault(page.final_url, row.id)

        for form in page.forms:
            session.add(
                ScanForm(
                    scan_run_id=run.id,
                    page_id=row.id,
                    page_url=form.page_url,
                    form_type=FormType(form.form_type),
                    selector=form.selector,
                    action=form.action,
                    method=form.method,
                    is_native_form=form.is_native_form,
                    fields=form.fields or None,
                    required_fields=form.required_fields or None,
                    submit_button_text=form.submit_button_text,
                    has_phone=form.has_phone,
                    has_email=form.has_email,
                    has_name=form.has_name,
                    inline_handlers=form.inline_handlers or None,
                    event_listeners=form.event_listeners or None,
                    analytics_events=form.analytics_events or None,
                    analytics_tracking_status=forms.tracking_status(form),
                    hidden_attribution_fields=form.hidden_attribution_fields or None,
                )
            )

        for entry in page.console:
            session.add(
                ScanConsoleLog(
                    scan_run_id=run.id,
                    page_id=row.id,
                    page_url=entry.page_url,
                    message=entry.message[:4000],
                    log_type=entry.log_type,
                    severity=entry.severity,
                    location=entry.location,
                )
            )

        for entry in page.network:
            session.add(
                ScanNetworkLog(
                    scan_run_id=run.id,
                    page_id=row.id,
                    page_url=entry.page_url,
                    url=entry.url[:2000],
                    method=entry.method,
                    resource_type=entry.resource_type,
                    status=entry.status,
                    failed=entry.failed,
                    failure_reason=entry.failure_reason,
                    is_third_party=entry.is_third_party,
                    severity=entry.severity,
                )
            )

    return page_ids


async def _save_issues(
    session: AsyncSession, run: ScanRun, result: ScanResult, page_ids: dict[str, int]
) -> None:
    for issue in result.issues:
        session.add(
            ScanIssue(
                scan_run_id=run.id,
                page_id=page_ids.get(issue.page_url or ""),
                issue_type=issue.issue_type,
                severity=issue.severity,
                title=issue.title,
                description=issue.description,
                evidence=issue.evidence,
                confidence=issue.confidence,
                score_points=issue.score_points,
            )
        )


async def _update_company(session: AsyncSession, run: ScanRun, result: ScanResult) -> None:
    """Витрина последнего скана в companies — только для сортировки списка лидов."""
    values: dict[str, object] = {
        "scan_status": result.status,
        "last_scan_at": run.finished_at,
    }
    # скоры перезаписываем только успешным сканом, чтобы неудача не обнуляла рейтинг
    if result.status in (ScanStatus.COMPLETED, ScanStatus.PARTIAL):
        has_forms = any(page.forms for page in result.pages)
        systems = set((result.analytics or {}).get("systems") or [])
        severities = {issue.severity for issue in result.issues}
        stored_emails, stored_phones = (
            await session.execute(
                select(Company.email_addresses, Company.phone_numbers)
                .where(Company.id == run.company_id)
                .with_for_update()
            )
        ).one()
        values |= {
            "digital_score": result.digital_score,
            "problem_score": result.problem_score,
            "lead_score": result.lead_score,
            "cms_name": result.cms_name,
            "has_metrika": "Yandex.Metrika" in systems,
            "has_forms": has_forms,
            "has_catalog": bool(result.catalog_detected),
            "has_high_issue": Severity.HIGH in severities or Severity.CRITICAL in severities,
            "has_critical_issue": Severity.CRITICAL in severities,
            "email_addresses": sorted(set(stored_emails or []) | set(result.email_addresses or [])),
        }
        phones = set(result.unique_phones or []) | set(result.text_only_phones or [])
        if phones:
            if result.status == ScanStatus.PARTIAL:
                phones.update(stored_phones or [])
            values["phone_numbers"] = sorted(phones)
    await session.execute(
        update(Company).where(Company.id == run.company_id).values(**values)
    )


async def latest_run(session: AsyncSession, company_id: int) -> ScanRun | None:
    stmt = (
        select(ScanRun)
        .where(ScanRun.company_id == company_id)
        .order_by(ScanRun.id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()
