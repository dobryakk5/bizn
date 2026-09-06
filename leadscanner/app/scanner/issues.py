"""Превращение собранных фактов в проблемы с severity и confidence (ТЗ §29-30, §34).

Правило разделения: детекторы собирают факты, этот модуль решает, что из
этого — проблема, насколько мы в ней уверены и чем её доказать. Гипотеза
никогда не подаётся как доказанный факт.
"""
import logging
from collections import Counter

from app.models.base import AttributionRisk, Severity, TrackingStatus
from app.scanner import forms
from app.scanner.console import is_noise as console_is_noise
from app.scanner.network import is_conversion_path, is_noise as network_is_noise
from app.scanner.types import Issue, PageResult, ScanResult

logger = logging.getLogger(__name__)

# Сколько JS-ошибок на сайте считаем «шумной вёрсткой», а не поломкой.
JS_NOISE_THRESHOLD = 3


def collect(result: ScanResult) -> list[Issue]:
    """Все проблемы одного скана."""
    issues: list[Issue] = []
    for page in result.pages:
        issues.extend(_network_issues(page))
        issues.extend(_console_issues(page))
        issues.extend(_conversion_tracking_issues(page))
    issues.extend(_site_issues(result))
    issues.extend(_attribution_issues(result))
    issues.extend(_mobile_issues(result))
    return dedupe(issues)


# Формы, для которых отсутствие фиксации конверсии действительно важно —
# декоративные UNKNOWN/CONTACT-формы шумят чаще, чем говорят о реальной
# проблеме (ТЗ §55).
_IMPORTANT_FORM_TYPES = frozenset(
    {"REQUEST_QUOTE", "ORDER", "CALLBACK", "CONSULTATION", "CALCULATOR"}
)


def _conversion_tracking_issues(page: PageResult) -> list[Issue]:
    """Conversion Tracking Risk по важным формам (ТЗ §22-23)."""
    issues: list[Issue] = []
    for form in page.forms:
        if form.form_type not in _IMPORTANT_FORM_TYPES:
            continue
        if forms.tracking_status(form) is not TrackingStatus.NOT_DETECTED:
            continue
        issues.append(
            Issue(
                issue_type="CONVERSION_TRACKING_RISK",
                severity=Severity.MEDIUM,
                title=f"Для формы «{form.submit_button_text or form.form_type}» не обнаружена фиксация конверсии",
                description=(
                    "Не найден явный вызов цели аналитики или обработчик, связанный "
                    "с этой формой. Это не доказывает отсутствие фиксации — событие "
                    "может отправляться способом, который сканер не распознал."
                ),
                evidence={
                    "page_url": page.url,
                    "form_type": form.form_type,
                    "selector": form.selector,
                    "source": "forms",
                },
                # намеренно невысокая уверенность — отсутствие признака не
                # доказывает отсутствие факта (ТЗ §30)
                confidence=0.5,
                page_url=page.url,
            )
        )
    return issues


def _attribution_issues(result: ScanResult) -> list[Issue]:
    """UTM Risk (ТЗ §19-21). LOW_RISK и OK — хороший результат, issue не создаём."""
    if not result.attribution_risk:
        return []

    detail = result.attribution_detail or {}
    evidence = {"steps": detail.get("steps", []), "source": "attribution_test"}

    if result.attribution_risk == AttributionRisk.HIGH_RISK.value:
        return [
            Issue(
                issue_type="ATTRIBUTION_HIGH_RISK",
                severity=Severity.HIGH,
                title="Не обнаружен механизм сохранения рекламной атрибуции",
                description=detail.get("note", ""),
                evidence=evidence,
                confidence=0.6,
            )
        ]
    if result.attribution_risk == AttributionRisk.MEDIUM_RISK.value:
        return [
            Issue(
                issue_type="ATTRIBUTION_MEDIUM_RISK",
                severity=Severity.MEDIUM,
                title="Механизм сохранения рекламной атрибуции не подтверждён",
                description=detail.get("note", ""),
                evidence=evidence,
                confidence=0.45,
            )
        ]
    return []


def _mobile_issues(result: ScanResult) -> list[Issue]:
    """В Problem Score идут лишь мобильные дефекты важного CTA/поля."""
    critical = [item for item in (result.mobile_issues or []) if item.get("critical")]
    if not critical:
        return []
    first = critical[0]
    label = first.get("element") or "конверсионный элемент"
    return [
        Issue(
            issue_type="MOBILE_CRITICAL",
            severity=Severity.HIGH,
            title="Важный элемент обрезан или перекрыт на мобильном",
            description=(
                f"На мобильном viewport элемент «{label}» недоступен целиком. "
                "Это наблюдение DOM; стоит проверить экран вручную."
            ),
            evidence={"findings": critical[:10], "source": "mobile_audit"},
            confidence=0.85,
            page_url=first.get("url"),
        )
    ]


def dedupe(issues: list[Issue]) -> list[Issue]:
    """Схлопывает одну и ту же проблему, повторённую на многих страницах.

    Сквозной скрипт в шапке даёт одинаковую ошибку на каждой странице сайта.
    Без схлопывания один баг раздувает Problem Score во столько раз, сколько
    страниц мы успели обойти.
    """
    merged: dict[tuple[str, str], Issue] = {}
    for issue in issues:
        key = (issue.issue_type, _fingerprint(issue))
        existing = merged.get(key)
        if existing is None:
            merged[key] = issue
            continue

        evidence = existing.evidence or {}
        affected = evidence.setdefault("affected_pages", [existing.page_url])
        if issue.page_url and issue.page_url not in affected:
            affected.append(issue.page_url)
        # проблема, воспроизводящаяся на нескольких страницах, достовернее
        existing.confidence = min(1.0, existing.confidence + 0.03)
        if _severity_rank(issue.severity) < _severity_rank(existing.severity):
            existing.severity = issue.severity

    return list(merged.values())


def _fingerprint(issue: Issue) -> str:
    """Что делает две проблемы одной и той же."""
    evidence = issue.evidence or {}
    if "message" in evidence:
        # текст исключения без номеров строк и адресов
        return str(evidence["message"])[:200]
    if "request" in evidence:
        from urllib.parse import urlparse

        return f"{urlparse(str(evidence['request'])).path}|{evidence.get('status')}"
    return issue.title


def _severity_rank(severity: Severity) -> int:
    order = [Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.LOW, Severity.INFO]
    return order.index(severity)


def _network_issues(page: PageResult) -> list[Issue]:
    """Сбои запросов. HTTP 500 — факт, confidence 1.0 (ТЗ §17, §30)."""
    issues: list[Issue] = []
    for entry in page.network:
        if entry.is_third_party or network_is_noise(entry.url, entry.is_third_party):
            continue
        if entry.severity in (Severity.INFO, Severity.LOW):
            continue

        conversion = is_conversion_path(entry.url)
        matching_form = _find_matching_form(page, entry.url)
        evidence = {
            "page_url": page.url,
            "request": entry.url,
            "method": entry.method,
            "status": entry.status,
            "resource_type": entry.resource_type,
            "failure_reason": entry.failure_reason,
            "source": "network_log",
        }

        if entry.status and entry.status >= 500:
            if matching_form is not None:
                # Самая ценная находка (ТЗ §28): не просто ошибка API, а именно
                # адрес, куда ведёт конкретная найденная форма. Сканер кнопку
                # не нажимал (ТЗ §15) — вывод сделан из ответа сервера на её
                # action, поэтому confidence чуть ниже прямого факта HTTP-кода.
                issues.append(
                    Issue(
                        issue_type="FORM_LIKELY_BROKEN",
                        severity=Severity.CRITICAL,
                        title=(
                            f"Форма «{matching_form.submit_button_text or matching_form.form_type}» "
                            f"отправляет на адрес, отвечающий HTTP {entry.status}"
                        ),
                        description=(
                            "Сканер не нажимал кнопку отправки, но URL, на который "
                            "настроена эта форма, при обращении возвращает ошибку "
                            "сервера — заявка с высокой вероятностью не дойдёт."
                        ),
                        evidence={
                            **evidence,
                            "form_type": matching_form.form_type,
                            "form_selector": matching_form.selector,
                        },
                        confidence=0.9,
                        page_url=page.url,
                    )
                )
            else:
                issues.append(
                    Issue(
                        issue_type="FORM_API_5XX" if conversion else "NETWORK_5XX",
                        severity=entry.severity,
                        title=(
                            f"{entry.method} {_short(entry.url)} отвечает HTTP {entry.status}"
                        ),
                        description=(
                            "Запрос, обслуживающий заявку, завершается ошибкой сервера."
                            if conversion
                            else "Запрос на сайте завершается ошибкой сервера."
                        ),
                        evidence=evidence,
                        confidence=1.0,
                        page_url=page.url,
                    )
                )
        elif entry.status and entry.status >= 400:
            issues.append(
                Issue(
                    issue_type="FORM_API_4XX" if conversion else "NETWORK_4XX",
                    severity=entry.severity,
                    title=f"{entry.method} {_short(entry.url)} отвечает HTTP {entry.status}",
                    description="Запрос возвращает ошибку клиента.",
                    evidence=evidence,
                    confidence=1.0,
                    page_url=page.url,
                )
            )
        elif entry.failed and _failure_is_meaningful(entry):
            issues.append(
                Issue(
                    issue_type="REQUEST_FAILED",
                    severity=entry.severity,
                    # запрос мог не уйти и по причинам на стороне сканера
                    title=f"Запрос {_short(entry.url)} не выполнился",
                    description=f"Причина по данным браузера: {entry.failure_reason or 'неизвестна'}.",
                    evidence=evidence,
                    confidence=0.6,
                    page_url=page.url,
                )
            )
    return issues


# Неудача такого запроса ничего не говорит о работе заявок: картинка или
# шрифт не грузятся — это забота SEO-аудита, а не наша (ТЗ §55).
_STATIC_RESOURCE_TYPES = frozenset({"image", "font", "stylesheet", "media", "other"})
_STATIC_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp",
    ".css", ".woff", ".woff2", ".ttf", ".eot", ".mp4", ".webm",
)
# Причины, за которыми чаще стоит наш собственный канал (медленный прокси,
# оборванное соединение), а не поломка сайта.
_TRANSPORT_FAILURES = (
    "err_timed_out",
    "err_connection_closed",
    "err_connection_reset",
    "err_empty_response",
    "err_network_changed",
    "err_socket_not_connected",
    "err_aborted",
)


def _failure_is_meaningful(entry) -> bool:  # noqa: ANN001 — NetworkEntry
    """Отсеивает сбои, по которым нельзя судить о сайте.

    Через медленный прокси часть картинок и скриптов не доезжает, хотя с
    прямого канала грузится нормально. Считать это проблемой компании —
    значит надувать Problem Score характеристиками собственного соединения.
    """
    if entry.resource_type in _STATIC_RESOURCE_TYPES:
        return False
    if entry.url.lower().split("?")[0].endswith(_STATIC_EXTENSIONS):
        return False

    reason = (entry.failure_reason or "").lower()
    if any(marker in reason for marker in _TRANSPORT_FAILURES):
        # транспортный сбой считаем находкой только на пути заявки
        return is_conversion_path(entry.url)
    return True


def _console_issues(page: PageResult) -> list[Issue]:
    """JS-ошибки. Ошибка на странице с формой опаснее прочих (ТЗ §28)."""
    issues: list[Issue] = []
    high = [e for e in page.console if e.severity is Severity.HIGH and not console_is_noise(e.message)]
    if not high:
        return issues

    near_form = bool(page.forms)
    first = high[0]
    issues.append(
        Issue(
            issue_type="CRITICAL_JS_FORM" if near_form else "CRITICAL_JS",
            severity=Severity.HIGH,
            title=(
                "JS-ошибка на странице с формой заявки"
                if near_form
                else "Необработанная JS-ошибка на странице"
            ),
            description=(
                "На странице есть конверсионная форма, и при её загрузке скрипт "
                "завершается с ошибкой. Это не доказывает, что форма не работает, "
                "но объясняет, где искать."
                if near_form
                else "Скрипт страницы завершается необработанной ошибкой."
            ),
            evidence={
                "page_url": page.url,
                "message": first.message,
                "location": first.location,
                "log_type": first.log_type,
                "total_errors": len(high),
                "forms_on_page": len(page.forms),
                "source": "console_log",
            },
            # сам факт ошибки достоверен; её влияние на форму — гипотеза
            confidence=0.85 if near_form else 0.9,
            page_url=page.url,
        )
    )

    others = len(page.console) - len(high)
    if others >= JS_NOISE_THRESHOLD:
        issues.append(
            Issue(
                issue_type="JS_WARNINGS",
                severity=Severity.LOW,
                title=f"{others} предупреждений в консоли",
                description="Некритичные сообщения браузера — фоновый сигнал качества.",
                evidence={"page_url": page.url, "count": others, "source": "console_log"},
                confidence=0.9,
                page_url=page.url,
            )
        )
    return issues


def _site_issues(result: ScanResult) -> list[Issue]:
    """Проблемы уровня сайта: HTTPS, отсутствие форм (ТЗ §18, §55)."""
    issues: list[Issue] = []
    info = result.https_info or {}

    if info.get("certificate_error"):
        issues.append(
            Issue(
                issue_type="CERT_ERROR",
                severity=Severity.MEDIUM,
                title="Ошибка сертификата HTTPS",
                description="Браузер не принимает сертификат сайта.",
                evidence={"detail": info.get("certificate_error_message"), "source": "https_check"},
                confidence=0.95,
            )
        )
    elif info.get("https_available") is False:
        issues.append(
            Issue(
                issue_type="NO_HTTPS",
                # диагностический параметр малого веса (ТЗ §18)
                severity=Severity.LOW,
                title="Сайт не открывается по HTTPS",
                description="Диагностический признак, слабо связанный с конверсией.",
                evidence={"detail": info.get("https_error"), "source": "https_check"},
                confidence=0.8,
            )
        )
    elif info.get("https_available") and info.get("http_redirects_to_https") is False:
        issues.append(
            Issue(
                issue_type="NO_HTTP_REDIRECT",
                severity=Severity.LOW,
                title="HTTP не перенаправляется на HTTPS",
                description="Часть трафика может идти по незащищённому протоколу.",
                evidence={"source": "https_check"},
                confidence=0.9,
            )
        )

    total_forms = sum(len(page.forms) for page in result.pages)
    if result.pages and not total_forms:
        issues.append(
            Issue(
                issue_type="NO_FORMS_FOUND",
                severity=Severity.INFO,
                title="Конверсионные формы не обнаружены",
                description=(
                    "На осмотренных страницах не найдено ни одной формы заявки. "
                    "Форма может открываться в модальном окне по клику — "
                    "сканер такие сценарии не воспроизводит."
                ),
                evidence={"pages_checked": len(result.pages), "source": "forms"},
                # низкая уверенность: модальные формы мы действительно не видим
                confidence=0.4,
            )
        )

    if result.resolved_domain and result.resolved_domain != result.domain:
        issues.append(
            Issue(
                issue_type="DOMAIN_REDIRECT",
                severity=Severity.INFO,
                title=f"Сайт постоянно переехал на {result.resolved_domain}",
                description=(
                    "Домен из исходного списка перенаправляет на другой домен. "
                    "Возможен ребрендинг или смена владельца — стоит проверить "
                    "перед обращением."
                ),
                evidence={
                    "input_domain": result.domain,
                    "resolved_domain": result.resolved_domain,
                    "source": "https_check",
                },
                confidence=1.0,
            )
        )

    if result.text_only_phones and not result.unique_phone_count:
        issues.append(
            Issue(
                issue_type="PHONE_NOT_CLICKABLE",
                severity=Severity.MEDIUM,
                title="Телефон на сайте не оформлен ссылкой tel:",
                description=(
                    "Номер напечатан текстом. С мобильного по нему нельзя позвонить "
                    "в один тап, и клик по телефону не попадает в аналитику."
                ),
                evidence={
                    "phones": result.text_only_phones[:5],
                    "tel_links_found": result.phone_count,
                    "source": "contacts",
                },
                confidence=0.85,
            )
        )

    mixed = _mixed_content(result)
    if mixed:
        issues.append(
            Issue(
                issue_type="MIXED_CONTENT",
                severity=Severity.LOW,
                title=f"Смешанный контент: {len(mixed)} запрос(ов) по HTTP",
                description="Страница по HTTPS подгружает ресурсы по HTTP.",
                evidence={"requests": mixed[:10], "source": "network_log"},
                confidence=0.9,
            )
        )
    return issues


def _mixed_content(result: ScanResult) -> list[str]:
    """HTTPS-страница, тянущая ресурсы по HTTP (ТЗ §18)."""
    mixed: list[str] = []
    for page in result.pages:
        if not (page.final_url or page.url).startswith("https://"):
            continue
        mixed.extend(
            entry.url for entry in page.network if entry.url.startswith("http://")
        )
    return mixed


def summarize(issues: list[Issue]) -> dict[str, int]:
    """Разрез по severity — для логов и списка лидов."""
    return dict(Counter(issue.severity.value for issue in issues))


def _short(url: str, limit: int = 80) -> str:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    path = parsed.path or "/"
    return path if len(path) <= limit else path[:limit] + "…"


def _find_matching_form(page: PageResult, url: str):
    """Сетевой запрос ведёт ровно на action одной из найденных форм страницы."""
    from urllib.parse import urlparse

    target_path = urlparse(url).path
    for form in page.forms:
        if form.action and urlparse(form.action).path == target_path:
            return form
    return None
