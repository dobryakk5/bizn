from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.base import (
    AttributionRisk,
    FormType,
    LeadStatus,
    OutreachStatus,
    PageType,
    ReviewVerdict,
    ScanStatus,
    Severity,
    TrackingStatus,
)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CompanyOut(ORMModel):
    id: int
    inn: str | None
    company_name: str
    industry: str | None
    url: str | None
    domain: str | None
    email_addresses: list[str] | None
    phone_numbers: list[str] | None = None
    company_value_score: float | None
    digital_score: float | None
    problem_score: float | None
    lead_score: float | None
    cms_name: str | None
    has_metrika: bool | None
    has_forms: bool | None
    has_catalog: bool | None
    has_high_issue: bool | None
    has_critical_issue: bool | None
    cohort: str | None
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
    url: str | None = Field(None, max_length=2000)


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
    analytics: dict | None
    email_addresses: list[str] | None
    catalog_detected: bool | None
    attribution_risk: AttributionRisk | None
    attribution_detail: dict | None
    mobile_issues: list[dict] | None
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


class ScanConsoleLogOut(ORMModel):
    id: int
    page_id: int | None
    page_url: str
    message: str
    log_type: str
    severity: Severity
    location: str | None
    occurred_at: datetime


class ScanNetworkLogOut(ORMModel):
    id: int
    page_id: int | None
    page_url: str
    url: str
    method: str
    resource_type: str | None
    status: int | None
    failed: bool
    failure_reason: str | None
    is_third_party: bool
    severity: Severity


class ScanFormOut(ORMModel):
    id: int
    page_id: int
    page_url: str
    form_type: FormType
    selector: str | None
    action: str | None
    method: str | None
    is_native_form: bool
    fields: list[dict] | None
    required_fields: list[str] | None
    submit_button_text: str | None
    has_phone: bool
    has_email: bool
    has_name: bool
    inline_handlers: list[str] | None
    event_listeners: list[dict] | None
    analytics_events: list[dict] | None
    analytics_tracking_status: TrackingStatus | None
    hidden_attribution_fields: list[str] | None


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
    """Либо явный список компаний, либо все ещё не сканированные (ТЗ §47),
    либо перескан всех, чей последний скан старше N дней."""

    company_ids: list[int] | None = None
    all_pending: bool = False
    cohort: str | None = None
    rescan_older_than_days: int | None = Field(None, ge=0, le=3650)


class BatchScanResponse(BaseModel):
    queued: int
    scan_run_ids: list[int]


class CandidateActivate(BaseModel):
    url: str = Field(min_length=4, max_length=2000)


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


class ResolveEnqueueIn(BaseModel):
    limit: int = Field(100, ge=1, le=5000)


class DomainApproveItem(BaseModel):
    candidate_id: int
    url: str | None = Field(None, max_length=2000)


class DomainApproveIn(BaseModel):
    items: list[DomainApproveItem]


class IdsIn(BaseModel):
    ids: list[int]


class DraftsGenerateIn(BaseModel):
    limit: int = Field(50, ge=1, le=1000)


class MessageApproveItem(BaseModel):
    id: int
    to_email: str | None = Field(None, max_length=320)
    subject: str | None = Field(None, max_length=500)
    body: str | None = Field(None, max_length=20000)


class MessageApproveIn(BaseModel):
    items: list[MessageApproveItem]


class OutreachMessageOut(ORMModel):
    id: int
    company_id: int
    status: OutreachStatus
    to_email: str
    subject: str
    body: str
    template: str
    sent_at: datetime | None
    replied_at: datetime | None
    reply_snippet: str | None
    error_message: str | None


CompanyDetail.model_rebuild()
