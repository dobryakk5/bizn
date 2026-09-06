"""Общие фильтры витрины компаний для HTML и API."""
from dataclasses import dataclass

from sqlalchemy import Select

from app.models import Company
from app.models.base import LeadStatus, ScanStatus


@dataclass(frozen=True, slots=True)
class CompanyFilters:
    industry: str | None = None
    cohort: str | None = None
    lead_status: LeadStatus | None = None
    scan_status: ScanStatus | None = None
    min_lead_score: float | None = None
    min_problem_score: float | None = None
    min_digital_score: float | None = None
    cms_name: str | None = None
    has_metrika: bool | None = None
    has_forms: bool | None = None
    has_catalog: bool | None = None
    has_high_issue: bool | None = None
    has_critical_issue: bool | None = None


def apply_company_filters(stmt: Select, filters: CompanyFilters) -> Select:
    for column, value in (
        (Company.industry, filters.industry),
        (Company.cohort, filters.cohort),
        (Company.lead_status, filters.lead_status),
        (Company.scan_status, filters.scan_status),
        (Company.cms_name, filters.cms_name),
        (Company.has_metrika, filters.has_metrika),
        (Company.has_forms, filters.has_forms),
        (Company.has_catalog, filters.has_catalog),
        (Company.has_high_issue, filters.has_high_issue),
        (Company.has_critical_issue, filters.has_critical_issue),
    ):
        if value is not None and value != "":
            stmt = stmt.where(column == value)
    if filters.min_lead_score is not None:
        stmt = stmt.where(Company.lead_score >= filters.min_lead_score)
    if filters.min_problem_score is not None:
        stmt = stmt.where(Company.problem_score >= filters.min_problem_score)
    if filters.min_digital_score is not None:
        stmt = stmt.where(Company.digital_score >= filters.min_digital_score)
    return stmt
