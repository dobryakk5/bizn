"""Worker: сквозной прогон очередь -> скан -> запись в БД."""
import asyncio

import pytest
from sqlalchemy import select

from app.models import Company, ScanForm, ScanIssue, ScanPage, ScanRun, ScanStatus
from app.models.base import AttributionRisk, TrackingStatus
from app.workers import queue
from app.workers.scanner_worker import ScannerWorker


async def _drain(worker: ScannerWorker, timeout: float = 90.0) -> None:
    """Гоняет worker, пока очередь не опустеет."""
    from app.db import SessionLocal

    task = asyncio.create_task(worker.run())
    try:
        for _ in range(int(timeout / 0.25)):
            await asyncio.sleep(0.25)
            async with SessionLocal() as db:
                depth = await queue.queue_depth(db)
            if not depth.get("PENDING") and not depth.get("RUNNING"):
                return
        raise AssertionError("worker не разобрал очередь за отведённое время")
    finally:
        worker.stop()
        await asyncio.wait_for(task, timeout=30)


async def test_worker_scans_and_persists(session, fixture_site) -> None:
    company = Company(
        company_name="ООО ПромНасос",
        url=f"{fixture_site.base_url}/",
        domain="127.0.0.1",
        company_value_score=91,
    )
    session.add(company)
    await session.commit()
    await queue.enqueue(session, [company.id])
    await session.commit()

    await _drain(ScannerWorker(concurrency=1))

    run = (await session.execute(select(ScanRun))).scalar_one()
    assert run.status in (ScanStatus.COMPLETED, ScanStatus.PARTIAL)
    assert run.scanner_version and run.scoring_version, "версии алгоритма не записаны (ТЗ §66)"
    assert run.finished_at is not None

    pages = list(
        (await session.execute(select(ScanPage).where(ScanPage.scan_run_id == run.id))).scalars()
    )
    assert len(pages) >= 4
    assert run.pages_scanned == len(pages)

    await session.refresh(company)
    assert company.scan_status is run.status
    assert company.last_scan_at is not None
    assert fixture_site.received_posts == [], "worker отправил заявку на сайт"

    # атрибуция и conversion tracking (этап 3) реально доезжают до БД
    assert run.attribution_risk is AttributionRisk.MEDIUM_RISK
    assert run.attribution_detail and run.attribution_detail["steps"]
    assert run.email_addresses == ["sales@promnasos.test"]

    forms = list((await session.execute(select(ScanForm))).scalars())
    statuses = {f.form_type.value: f.analytics_tracking_status for f in forms}
    assert statuses["CALLBACK"] is TrackingStatus.NOT_DETECTED
    assert statuses["REQUEST_QUOTE"] is TrackingStatus.UNCERTAIN

    # скоринг (этап 4) реально доезжает до БД и до витрины companies
    assert run.digital_score is not None and 0 <= run.digital_score <= 100
    assert run.problem_score is not None and 0 < run.problem_score <= 100
    assert float(run.lead_score) == pytest.approx(
        91 * 0.35 + float(run.digital_score) * 0.20 + float(run.problem_score) * 0.45, abs=0.01
    )
    assert float(company.lead_score) == float(run.lead_score)
    assert company.email_addresses == ["sales@promnasos.test"]
    assert company.phone_numbers == ["74951234567", "78121234567", "79161234567"]

    issues = list((await session.execute(select(ScanIssue))).scalars())
    assert any(i.score_points > 0 for i in issues), "ни одна проблема не получила баллов"


async def test_failed_scan_keeps_previous_scores(session) -> None:
    """Неудачный скан не должен обнулять рейтинг из прошлого успешного."""
    company = Company(
        company_name="ООО Мёртвый",
        url="https://leadscanner-nonexistent.invalid/",
        domain="leadscanner-nonexistent.invalid",
        lead_score=77,
        digital_score=60,
        problem_score=80,
        phone_numbers=["74951234567"],
    )
    session.add(company)
    await session.commit()
    await queue.enqueue(session, [company.id])
    await session.commit()

    await _drain(ScannerWorker(concurrency=1))

    run = (await session.execute(select(ScanRun))).scalar_one()
    assert run.status is ScanStatus.FAILED
    # скоры FAILED-скана — None, а не 0: иначе problem_score=0 читался бы
    # как «проблем не найдено», хотя сайт вообще не открылся (ТЗ §28, §30)
    assert run.digital_score is None
    assert run.problem_score is None
    assert run.lead_score is None
    await session.refresh(company)
    assert company.scan_status is ScanStatus.FAILED
    assert float(company.lead_score) == 77.0
    assert company.phone_numbers == ["74951234567"]
