"""Импорт компаний из CSV (ТЗ §45).

Ожидаемые колонки: company_name, inn, url, email, industry, company_value_score, cohort.
Порядок колонок значения не имеет, лишние игнорируются.
"""
import csv
import io
import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Company
from app.scanner.urls import extract_domain, normalize_url
from app.scanner.contacts import normalize_email

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = {"company_name", "url"}


@dataclass(slots=True)
class RowError:
    line: int
    company_name: str
    reason: str


@dataclass(slots=True)
class ImportReport:
    created: int = 0
    skipped_duplicates: int = 0
    errors: list[RowError] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.created + self.skipped_duplicates + len(self.errors)


async def import_csv(session: AsyncSession, content: bytes) -> ImportReport:
    report = ImportReport()
    reader = csv.DictReader(io.StringIO(_decode(content)))

    if reader.fieldnames is None:
        report.errors.append(RowError(0, "", "файл пуст"))
        return report

    headers = {(name or "").strip().lower() for name in reader.fieldnames}
    missing = REQUIRED_COLUMNS - headers
    if missing:
        report.errors.append(RowError(0, "", f"нет обязательных колонок: {', '.join(sorted(missing))}"))
        return report

    # домены, уже занятые в этом же файле — чтобы не ловить IntegrityError
    seen_domains: set[str] = set()

    for line, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        name = row.get("company_name", "")
        if not name:
            report.errors.append(RowError(line, "", "пустое company_name"))
            continue

        try:
            url = normalize_url(row.get("url", ""))
            domain = extract_domain(url)
        except ValueError as exc:
            report.errors.append(RowError(line, name, f"некорректный URL: {exc}"))
            continue

        score, score_error = _parse_score(row.get("company_value_score", ""))
        if score_error:
            report.errors.append(RowError(line, name, score_error))
            continue

        if domain in seen_domains:
            report.skipped_duplicates += 1
            continue
        exists = await session.execute(select(Company.id).where(Company.domain == domain))
        if exists.scalar_one_or_none() is not None:
            report.skipped_duplicates += 1
            seen_domains.add(domain)
            continue

        session.add(
            Company(
                company_name=name,
                inn=row.get("inn") or None,
                url=url,
                domain=domain,
                email_addresses=_parse_emails(row.get("email", "") or row.get("emails", "")) or None,
                industry=row.get("industry") or None,
                company_value_score=score,
                cohort=row.get("cohort") or None,
            )
        )
        seen_domains.add(domain)
        report.created += 1

    await session.commit()
    logger.info(
        "csv import finished",
        extra={
            "operation": "import",
            "count": report.created,
            "status": f"dup={report.skipped_duplicates} err={len(report.errors)}",
        },
    )
    return report


def _parse_score(value: str) -> tuple[float | None, str | None]:
    """company_value_score — 0-100 или пусто (ТЗ §45)."""
    if not value:
        return None, None
    try:
        score = float(value.replace(",", "."))
    except ValueError:
        return None, f"company_value_score не число: {value!r}"
    if not 0 <= score <= 100:
        return None, f"company_value_score вне диапазона 0-100: {score}"
    return score, None


def _parse_emails(value: str) -> list[str]:
    emails = {normalize_email(item.strip()) for item in value.replace(",", ";").split(";")}
    emails.discard("")
    return sorted(emails)


def _decode(content: bytes) -> str:
    """CSV из Excel часто приходит в cp1251, а не в UTF-8."""
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")
