"""Результаты работы сканера.

Сканер-модули не знают про базу: они возвращают эти структуры, а слой
persistence раскладывает их по таблицам. Так детекторы тестируются на
локальных фикстурах без БД и без сети.
"""
from dataclasses import dataclass, field
from typing import Any

from app.models.base import PageType, ScanStatus, Severity


@dataclass(slots=True)
class Issue:
    """Найденная проблема (ТЗ §29-30, §34)."""

    issue_type: str
    severity: Severity
    title: str
    description: str | None = None
    evidence: dict[str, Any] | None = None
    confidence: float = 0.5
    # к какой странице относится; None — проблема уровня сайта
    page_url: str | None = None
    # вес(issue_type) * confidence — считает scoring.apply_score_points (ТЗ §65)
    score_points: float = 0.0


@dataclass(slots=True)
class ConsoleEntry:
    """Сообщение console или pageerror (ТЗ §16)."""

    page_url: str
    message: str
    log_type: str
    severity: Severity = Severity.LOW
    location: str | None = None


@dataclass(slots=True)
class NetworkEntry:
    """Релевантный сетевой запрос (ТЗ §35)."""

    page_url: str
    url: str
    method: str
    resource_type: str | None = None
    status: int | None = None
    failed: bool = False
    failure_reason: str | None = None
    is_third_party: bool = False
    severity: Severity = Severity.INFO


@dataclass(slots=True)
class FormResult:
    """Найденная конверсионная форма (ТЗ §14). Заполняется на этапе 2."""

    page_url: str
    form_type: str = "UNKNOWN"
    selector: str | None = None
    action: str | None = None
    method: str | None = None
    is_native_form: bool = True
    fields: list[dict[str, Any]] = field(default_factory=list)
    required_fields: list[str] = field(default_factory=list)
    submit_button_text: str | None = None
    has_phone: bool = False
    has_email: bool = False
    has_name: bool = False
    inline_handlers: list[str] = field(default_factory=list)
    event_listeners: list[dict[str, Any]] = field(default_factory=list)
    analytics_events: list[dict[str, Any]] = field(default_factory=list)
    hidden_attribution_fields: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PageResult:
    """Одна просканированная страница (ТЗ §9)."""

    url: str
    final_url: str | None = None
    http_status: int | None = None
    title: str | None = None
    page_type: PageType = PageType.OTHER
    depth: int = 0

    load_time_ms: int | None = None
    dom_content_loaded_ms: int | None = None
    load_event_ms: int | None = None
    html_size: int | None = None

    forms_count: int = 0
    phone_count: int = 0
    messenger_links: list[dict[str, Any]] = field(default_factory=list)
    detected_analytics: list[str] = field(default_factory=list)
    detected_cms: str | None = None

    screenshot_path: str | None = None
    error_message: str | None = None

    forms: list[FormResult] = field(default_factory=list)
    console: list[ConsoleEntry] = field(default_factory=list)
    network: list[NetworkEntry] = field(default_factory=list)
    audit_links: list[str] = field(default_factory=list)
    audit_html: bool = False
    canonical_urls: list[str] = field(default_factory=list)
    robots_meta: list[tuple[str, str]] = field(default_factory=list)
    robots_headers: list[str] = field(default_factory=list)
    ttfb_ms: int | None = None

    @property
    def ok(self) -> bool:
        return self.error_message is None and (self.http_status or 0) < 400


@dataclass(slots=True)
class ScanResult:
    """Итог одного scan run по одному домену."""

    company_id: int
    domain: str
    entry_url: str
    # заполняется, когда сайт навсегда переехал на другой домен (ТЗ §55)
    resolved_domain: str | None = None
    # приходит из CSV/companies (ТЗ §6) — нужен для Lead Score (ТЗ §31)
    company_value_score: float | None = None
    status: ScanStatus = ScanStatus.PENDING

    pages: list[PageResult] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    pages_discovered: int = 0
    https_info: dict[str, Any] | None = None
    error_message: str | None = None

    # сводка по сайту — заполняется этапами 2-4
    cms_name: str | None = None
    cms_confidence: float | None = None
    analytics: dict[str, Any] | None = None
    catalog_detected: bool | None = None
    catalog_size: str | None = None
    estimated_products_count: int | None = None
    # признак сложных online-механик каталога — фильтры подбора (ТЗ §27)
    catalog_has_filters: bool = False
    phone_count: int | None = None
    unique_phone_count: int | None = None
    email_addresses: list[str] | None = None
    # нормализованные номера сайта — по ним считается сигнал "несколько
    # филиалов" в Digital Score (ТЗ §27), см. scoring._phone_area_codes
    unique_phones: list[str] | None = None
    messengers: list[dict[str, Any]] | None = None
    # номера, напечатанные текстом без tel: — по ним нельзя позвонить с мобильного
    text_only_phones: list[str] | None = None
    # сквозные формы сайта, схлопнутые по типу и действию
    unique_forms: list[dict[str, Any]] | None = None
    attribution_risk: str | None = None
    attribution_detail: dict[str, Any] | None = None
    mobile_issues: list[dict[str, Any]] | None = None

    digital_score: float | None = None
    problem_score: float | None = None
    lead_score: float | None = None

    @property
    def pages_scanned(self) -> int:
        return sum(1 for page in self.pages if page.ok)
