from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.base import LeadStatus, PageType, ReviewVerdict, ScanStatus, Severity


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CompanyOut(ORMModel):
    id: int
    inn: str | None
    company_name: str
    industry: str | None
    url: str
    domain: str
    company_value_score: float | None
    digital_score: float | None
    problem_score: float | None
    lead_score: float | None
    scan_status: ScanStatus | None
    lead_status: LeadStatus
    last_scan_at: datetime | None


class CompanyDetail(CompanyOut):
    internal_notes: str | None
    scan_runs: list["ScanRunOut"] = Field(default_factory=list)


class CompanyPatch(BaseModel):
    """Ручная работа менеджера (ТЗ §43-44)."""

    lead_status: LeadStatus | None = None
    internal_notes: str | None = None


class ScanRunOut(ORMModel):
    id: int
    company_id: int
    status: ScanStatus
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    pages_discovered: int
    pages_scanned: int
    digital_score: float | None
    problem_score: float | None
    lead_score: float | None
    cms_name: str | None
    cms_confidence: float | None
    error_message: str | None
    scanner_version: str
    scoring_version: int | None


class ScanPageOut(ORMModel):
    id: int
    url: str
    final_url: str | None
    http_status: int | None
    title: str | None
    page_type: PageType
    depth: int
    load_time_ms: int | None
    html_size: int | None
    forms_count: int
    console_error_count: int
    failed_request_count: int
    screenshot_path: str | None
    error_message: str | None


class ScanIssueOut(ORMModel):
    id: int
    page_id: int | None
    issue_type: str
    severity: Severity
    title: str
    description: str | None
    evidence: dict | None
    confidence: float
    score_points: float


class ImportRowError(BaseModel):
    line: int
    company_name: str
    reason: str


class ImportReportOut(BaseModel):
    created: int
    skipped_duplicates: int
    errors: list[ImportRowError]
    total: int


class BatchScanRequest(BaseModel):
    """Либо явный список компаний, либо все ещё не сканированные (ТЗ §47)."""

    company_ids: list[int] | None = None
    all_pending: bool = False


class BatchScanResponse(BaseModel):
    queued: int
    scan_run_ids: list[int]


class ReviewIn(BaseModel):
    """Good finding / False positive по конкретной находке (ТЗ §57)."""

    verdict: ReviewVerdict
    comment: str | None = None


class ReviewOut(ORMModel):
    id: int
    company_id: int
    scan_issue_id: int
    verdict: ReviewVerdict
    comment: str | None
    reviewed_at: datetime


CompanyDetail.model_rebuild()
