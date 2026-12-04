"""Черновик письма по найденным проблемам.

Только шаблоны и факты из evidence — никакой свободной генерации: в письме не
должно быть ни одной цифры или утверждения, которого нет в скане. Первое письмо
— техническое уведомление без цен и оффера: коммерческое предложение уходит
после ответа.
"""
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from app.config import settings
from app.models import Company, ScanIssue, Severity

# порядок = приоритет: самое доказуемое и самое дорогое для клиента — первым
TEMPLATE_PRIORITY = (
    "FORM_LIKELY_BROKEN",
    "FORM_API_5XX",
    "CRITICAL_JS_FORM",
    "ATTRIBUTION_HIGH_RISK",
    "FORM_API_4XX",
    "MOBILE_CRITICAL",
    "NETWORK_5XX",
    "CRITICAL_JS",
)
_ELIGIBLE_SEVERITY = {Severity.HIGH, Severity.CRITICAL}

# общие ящики, которые читает человек, передающий письмо дальше
_PREFERRED_MAILBOXES = (
    "info", "office", "mail", "sales", "zakaz", "order", "marketing", "market", "reklama",
    "secretary", "priem", "general", "contact", "contacts", "hello",
)
_EXCLUDED_MAILBOXES = (
    "hr", "job", "jobs", "rabota", "resume", "cv", "kadry", "personal", "buh", "buhgalteria",
    "accountant", "noreply", "no-reply", "donotreply", "abuse", "postmaster", "webmaster",
    "support", "tender", "tenders", "zakupki", "snab", "supply", "security", "sb",
)


# Ошибки, которые останавливают выполнение скрипта целиком, — их и показываем.
_BLOCKING_JS = (
    "has already been declared", "unexpected token", "is not defined", "is not a function",
    "cannot read propert", "cannot set propert", "undefined is not", "null is not", "syntaxerror",
)
# Шум фреймворков: рассинхрон гидрации и т.п. формы обычно не ломает,
# а в письме выглядит как придирка.
_WEAK_JS = ("minified react error", "hydrat", "resizeobserver", "script error.", "non-error promise rejection")


def js_message_rank(message: str) -> int:
    """0 — останавливает скрипт, 1 — прочее, 2 — шум, в письмо не идёт."""
    text = (message or "").lower()
    if any(marker in text for marker in _WEAK_JS):
        return 2
    if any(marker in text for marker in _BLOCKING_JS):
        return 0
    return 1


def _is_weak(issue: ScanIssue) -> bool:
    if issue.issue_type not in ("CRITICAL_JS_FORM", "CRITICAL_JS"):
        return False
    return js_message_rank(str((issue.evidence or {}).get("message") or "")) == 2


@dataclass(slots=True)
class Draft:
    to_email: str
    subject: str
    body: str
    template: str
    issue_ids: list[int] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


def choose_recipient(emails: list[str] | None, company_domain: str) -> str | None:
    """Общий корпоративный ящик на домене компании; личные и служебные — нет."""
    candidates = []
    for email in emails or []:
        email = email.strip().lower()
        if "@" not in email:
            continue
        local, _, domain = email.partition("@")
        base = local.split("+")[0]
        if base in _EXCLUDED_MAILBOXES or any(base.startswith(f"{x}_") or base.startswith(f"{x}.") for x in ("hr", "sb", "buh")):
            continue
        same_domain = domain == company_domain or domain.endswith(f".{company_domain}")
        preferred = _PREFERRED_MAILBOXES.index(base) if base in _PREFERRED_MAILBOXES else len(_PREFERRED_MAILBOXES)
        candidates.append((not same_domain, preferred, email))
    if not candidates:
        return None
    return sorted(candidates)[0][2]


def eligible_issues(issues: list[ScanIssue], false_positive_ids: set[int]) -> list[ScanIssue]:
    return [
        issue
        for issue in issues
        if issue.issue_type in TEMPLATE_PRIORITY
        and issue.severity in _ELIGIBLE_SEVERITY
        and issue.score_points > 0
        and issue.confidence >= settings.outreach_min_issue_confidence
        and issue.id not in false_positive_ids
        and not _is_weak(issue)
    ]


def build_draft(company: Company, issues: list[ScanIssue], false_positive_ids: set[int] | None = None) -> Draft | None:
    """None — писать не о чем или некому."""
    to_email = choose_recipient(company.email_addresses, company.domain)
    if not to_email:
        return None
    usable = eligible_issues(issues, false_positive_ids or set())
    if not usable:
        return None
    usable.sort(key=lambda i: (
        TEMPLATE_PRIORITY.index(i.issue_type),
        js_message_rank(str((i.evidence or {}).get("message") or "")),
        -i.score_points,
    ))
    primary_type = usable[0].issue_type
    same_type = [i for i in usable if i.issue_type == primary_type]

    finding = _FINDINGS[primary_type](same_type, company)
    pages = _affected_pages(same_type)
    subject = f"{company.domain}: {finding.subject}"

    lines = [
        "Добрый день!",
        "",
        f"Мы проверяли сайты производителей и поставщиков оборудования и на {company.domain} "
        "нашли техническую проблему, которую стоит показать вашему разработчику или подрядчику по сайту.",
        "",
        finding.text,
    ]
    if finding.why:
        lines += ["", finding.why]
    if pages:
        lines += ["", "Где воспроизводится:"]
        lines += [f"— {page}" for page in pages[:5]]
        if len(pages) > 5:
            lines.append(f"— и ещё {len(pages) - 5} стр.")
    lines += [
        "",
        "Если полезно — пришлём подробный отчёт по сайту: какие страницы проверялись, "
        "текст ошибок и как их воспроизвести.",
        "",
        "Если тема неактуальна, ответьте «нет» — больше не напишем.",
    ]
    signature = settings.signature_text
    if signature:
        lines += ["", "--", signature]
    return Draft(
        to_email=to_email,
        subject=subject,
        body="\n".join(lines),
        template=primary_type,
        issue_ids=[i.id for i in same_type],
        meta={"pages": pages[:20]},
    )


@dataclass(slots=True)
class _Finding:
    subject: str
    text: str
    why: str | None = None


def _affected_pages(issues: list[ScanIssue]) -> list[str]:
    pages: list[str] = []
    for issue in issues:
        evidence = issue.evidence or {}
        for page in [evidence.get("page_url"), *(evidence.get("affected_pages") or [])]:
            if page and page not in pages:
                pages.append(page)
        for finding in evidence.get("findings") or []:
            if finding.get("url") and finding["url"] not in pages:
                pages.append(finding["url"])
    return pages


def _path(url: str | None) -> str:
    if not url:
        return "—"
    parsed = urlparse(url)
    return parsed.path or "/"


def _form_broken(issues: list[ScanIssue], company: Company) -> _Finding:
    e = issues[0].evidence or {}
    return _Finding(
        subject="форма заявки отправляет данные на адрес с ошибкой сервера",
        text=(
            f"Форма заявки настроена отправлять данные на адрес {_path(e.get('request'))}, "
            f"который сейчас отвечает ошибкой сервера HTTP {e.get('status')}. "
            "Мы не нажимали кнопку отправки — проверяли только ответ этого адреса, "
            "но с такой ошибкой заявка с высокой вероятностью до вас не доходит."
        ),
        why="Такие заявки не видны ни в почте, ни в CRM: посетитель уверен, что отправил запрос, а вы о нём не узнаёте.",
    )


def _form_api_5xx(issues: list[ScanIssue], company: Company) -> _Finding:
    e = issues[0].evidence or {}
    return _Finding(
        subject=f"запрос, обслуживающий заявки, отвечает HTTP {e.get('status')}",
        text=(
            f"Запрос {e.get('method') or ''} {_path(e.get('request'))}, который участвует в работе "
            f"формы заявки, отвечает ошибкой сервера HTTP {e.get('status')}."
        ).replace("  ", " "),
        why="Стоит проверить, доходят ли заявки с этих страниц: ошибка на стороне сервера обычно не видна посетителю.",
    )


def _form_api_4xx(issues: list[ScanIssue], company: Company) -> _Finding:
    e = issues[0].evidence or {}
    return _Finding(
        subject=f"запрос, обслуживающий заявки, отвечает HTTP {e.get('status')}",
        text=(
            f"Запрос {e.get('method') or ''} {_path(e.get('request'))}, связанный с формой заявки, "
            f"отвечает ошибкой HTTP {e.get('status')} — адрес не найден или доступ к нему закрыт."
        ).replace("  ", " "),
        why="Обычно так бывает после обновления сайта или переноса обработчика форм.",
    )


def _js_form(issues: list[ScanIssue], company: Company) -> _Finding:
    e = issues[0].evidence or {}
    message = str(e.get("message") or "").strip()
    pages = len(_affected_pages(issues))
    where = f"на {pages} страницах с формой заявки" if pages > 1 else "на странице с формой заявки"
    text = f"{where.capitalize()} при загрузке падает скрипт с ошибкой:\n\n    {message[:300]}"
    if "has already been declared" in message:
        text += "\n\nПохоже, один и тот же скрипт подключён на странице дважды."
    return _Finding(
        subject="JS-ошибка на страницах с формой заявки" if pages > 1 else "JS-ошибка на странице с формой заявки",
        text=text,
        why=(
            "Необработанная ошибка останавливает выполнение скрипта, и код после неё не запускается — "
            "это может затрагивать валидацию и отправку формы. Мы не утверждаем, что формы не работают: "
            f"это стоит проверить, отправив тестовую заявку {'с этих страниц' if pages > 1 else 'с этой страницы'}."
        ),
    )


def _js(issues: list[ScanIssue], company: Company) -> _Finding:
    e = issues[0].evidence or {}
    message = str(e.get("message") or "").strip()
    return _Finding(
        subject="на сайте падает JavaScript",
        text=f"При загрузке страницы скрипт завершается необработанной ошибкой:\n\n    {message[:300]}",
        why="Код после такой ошибки не выполняется; стоит проверить, какие элементы страницы от него зависят.",
    )


def _attribution(issues: list[ScanIssue], company: Company) -> _Finding:
    return _Finding(
        subject="рекламные метки теряются при переходах по сайту",
        text=(
            "Мы зашли на сайт по ссылке с рекламными метками (utm_source, utm_campaign, yclid) "
            "и прошли по нескольким страницам. Метки не сохранились ни в адресе, ни в cookies, "
            "ни в скрытых полях форм, и системы веб-аналитики на сайте мы не обнаружили."
        ),
        why="Если вы ведёте рекламу, заявки с сайта сейчас нельзя связать с кампанией, которая их привела.",
    )


def _mobile(issues: list[ScanIssue], company: Company) -> _Finding:
    findings = (issues[0].evidence or {}).get("findings") or []
    label = next((f.get("element") for f in findings if f.get("element")), None)
    what = f"элемент «{label}»" if label else "кнопка или поле формы"
    return _Finding(
        subject="на мобильном экране недоступен элемент заявки",
        text=f"На экране смартфона (ширина 390 px) {what} обрезан или перекрыт другими элементами.",
        why="С мобильных сейчас приходит заметная доля B2B-трафика; стоит открыть эти страницы с телефона.",
    )


def _network_5xx(issues: list[ScanIssue], company: Company) -> _Finding:
    e = issues[0].evidence or {}
    return _Finding(
        subject=f"запрос на сайте отвечает HTTP {e.get('status')}",
        text=f"Запрос {_path(e.get('request'))} отвечает ошибкой сервера HTTP {e.get('status')}.",
        why=None,
    )


_FINDINGS = {
    "FORM_LIKELY_BROKEN": _form_broken,
    "FORM_API_5XX": _form_api_5xx,
    "FORM_API_4XX": _form_api_4xx,
    "CRITICAL_JS_FORM": _js_form,
    "CRITICAL_JS": _js,
    "ATTRIBUTION_HIGH_RISK": _attribution,
    "MOBILE_CRITICAL": _mobile,
    "NETWORK_5XX": _network_5xx,
}
