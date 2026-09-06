"""Поиск и разбор конверсионных форм (ТЗ §13-15).

Самый ценный модуль сканера: почти все находки, ради которых имеет смысл
обращаться в компанию, крутятся вокруг формы заявки.

Сканер НИКОГДА не нажимает submit. Всё, что здесь есть, — чтение DOM,
атрибутов и обработчиков событий.
"""
import logging
from typing import Any

from playwright.async_api import Error as PlaywrightError

from app.models.base import TrackingStatus
from app.scanner.patterns import (
    ATTRIBUTION_FIELD_RE,
    CTA_TEXTS,
    EMAIL_FIELD_RE,
    FORM_FIELD_HINTS,
    FORM_TYPE_RULES,
    NAME_FIELD_RE,
    NON_CONVERSION_FORM_RE,
    PHONE_FIELD_RE,
    normalized_text,
)
from app.scanner.types import FormResult

logger = logging.getLogger(__name__)

MAX_FORMS_PER_PAGE = 25


async def detect(page: Any, page_url: str) -> list[FormResult]:
    """Возвращает формы страницы: и настоящие <form>, и JS-виджеты."""
    try:
        raw_forms = await page.evaluate(_FORMS_JS, {"ctaTexts": list(CTA_TEXTS)})
    except PlaywrightError as exc:
        logger.info("form detection failed", extra={"url": page_url, "error": str(exc)[:200]})
        return []

    forms: list[FormResult] = []
    for raw in raw_forms[:MAX_FORMS_PER_PAGE]:
        form = _build(raw, page_url)
        if not is_conversion_form(form, raw):
            continue
        form.event_listeners = await _event_listeners(page, raw.get("selector"))
        forms.append(form)
    return forms


def is_conversion_form(form: FormResult, raw: dict[str, Any]) -> bool:
    """Отсекает поиск, логин и подписку (ТЗ §55).

    Считать их наравне с «Получить КП» значит завысить оценку digital-зрелости
    и утопить настоящие формы заявок в шуме.
    """
    blob = " ".join(
        str(part)
        for part in (
            raw.get("action"),
            raw.get("submitText"),
            raw.get("heading"),
            " ".join(f.get("name", "") for f in raw.get("fields") or []),
            " ".join(f.get("placeholder", "") for f in raw.get("fields") or []),
        )
        if part
    )
    if NON_CONVERSION_FORM_RE.search(blob):
        return False
    if any((f.get("type") or "") in ("search", "password") for f in raw.get("fields") or []):
        return False

    # форма заявки либо собирает контакт, либо явно названа конверсионной
    return form.has_phone or form.has_email or form.form_type != "UNKNOWN"


def _build(raw: dict[str, Any], page_url: str) -> FormResult:
    fields = raw.get("fields") or []
    field_blob = " ".join(
        f"{f.get('name', '')} {f.get('placeholder', '')} {f.get('label', '')} {f.get('type', '')}"
        for f in fields
    )

    return FormResult(
        page_url=page_url,
        form_type=classify(
            raw.get("submitText"), raw.get("heading"), field_blob, raw.get("triggerText")
        ),
        selector=raw.get("selector"),
        action=raw.get("action") or None,
        method=(raw.get("method") or "").upper() or None,
        is_native_form=bool(raw.get("isNativeForm")),
        fields=fields,
        required_fields=[f["name"] for f in fields if f.get("required") and f.get("name")],
        submit_button_text=(raw.get("submitText") or "").strip()[:200] or None,
        has_phone=_has(fields, PHONE_FIELD_RE, "tel"),
        has_email=_has(fields, EMAIL_FIELD_RE, "email"),
        has_name=_has(fields, NAME_FIELD_RE, None),
        inline_handlers=raw.get("inlineHandlers") or [],
        hidden_attribution_fields=[
            f["name"]
            for f in fields
            if f.get("type") == "hidden" and f.get("name") and ATTRIBUTION_FIELD_RE.search(f["name"])
        ],
    )


def classify(
    submit_text: str | None,
    heading: str | None,
    field_blob: str,
    trigger_text: str | None = None,
) -> str:
    """Тип формы по намерению, а не по кнопке внутри неё (ТЗ §13).

    Порядок источников важен. Кнопка, открывающая модальное окно, и заголовок
    окна говорят о намерении прямо («Получить КП»), а кнопка внутри формы почти
    всегда безликое «Отправить». Если и там пусто — остаются имена и подсказки
    полей: «Удобное Вам время звонка» — это callback, `PROPS[PRODUCT]` — запрос
    цены на товар.
    """
    intent = " ".join(normalized_text(part) for part in (trigger_text, heading) if part)
    for form_type, markers in FORM_TYPE_RULES:
        if any(marker in intent for marker in markers):
            return form_type

    with_submit = f"{intent} {normalized_text(submit_text)}".strip()
    for form_type, markers in FORM_TYPE_RULES:
        if any(marker in with_submit for marker in markers):
            return form_type

    fields = normalized_text(field_blob)
    for form_type, markers in FORM_FIELD_HINTS:
        if any(marker in fields for marker in markers):
            return form_type
    return "UNKNOWN"


def _has(fields: list[dict[str, Any]], pattern: Any, input_type: str | None) -> bool:
    for field in fields:
        if input_type and field.get("type") == input_type:
            return True
        blob = f"{field.get('name', '')} {field.get('placeholder', '')} {field.get('label', '')}"
        if pattern.search(blob):
            return True
    return False


async def _event_listeners(page: Any, selector: str | None) -> list[dict[str, Any]]:
    """Читает обработчики через CDP — так видно, висит ли что-то на кнопке.

    Это честный способ ответить «форма вообще к чему-нибудь подключена?»,
    не нажимая submit (ТЗ §15).
    """
    if not selector:
        return []
    try:
        cdp = await page.context.new_cdp_session(page)
    except PlaywrightError:
        return []

    try:
        handle = await page.query_selector(selector)
        if handle is None:
            return []
        remote = await cdp.send(
            "Runtime.evaluate",
            {"expression": f"document.querySelector({selector!r})", "objectGroup": "leadscanner"},
        )
        object_id = remote.get("result", {}).get("objectId")
        if not object_id:
            return []
        listeners = await cdp.send(
            "DOMDebugger.getEventListeners", {"objectId": object_id, "depth": 2, "pierce": True}
        )
        return [
            {
                "type": item.get("type"),
                "script": item.get("scriptId"),
                "line": item.get("lineNumber"),
                "once": item.get("once", False),
            }
            for item in listeners.get("listeners", [])
            if item.get("type") in ("submit", "click", "touchend")
        ]
    except PlaywrightError:
        return []
    finally:
        with_suppress = getattr(cdp, "detach", None)
        if with_suppress is not None:
            try:
                await cdp.detach()
            except PlaywrightError:
                pass


# Ищем и <form>, и блоки, которые ведут себя как форма: поле контакта плюс
# кнопка с конверсионным текстом. Без этого формы на Tilda и современных
# шаблонах Битрикса не находятся вовсе.
_FORMS_JS = """(cfg) => {
    const cssPath = (el) => {
        if (el.id) return '#' + CSS.escape(el.id);
        const parts = [];
        let node = el;
        while (node && node.nodeType === 1 && parts.length < 5) {
            let part = node.tagName.toLowerCase();
            if (node.classList.length) {
                const cls = Array.from(node.classList).slice(0, 2).map((c) => '.' + CSS.escape(c));
                part += cls.join('');
            }
            const parent = node.parentElement;
            if (parent) {
                const siblings = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
                if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
            }
            parts.unshift(part);
            node = node.parentElement;
            if (node && (node.tagName === 'BODY' || node.tagName === 'HTML')) break;
        }
        return parts.join(' > ');
    };

    const labelFor = (input) => {
        if (input.id) {
            const lbl = document.querySelector('label[for="' + CSS.escape(input.id) + '"]');
            if (lbl) return (lbl.innerText || '').trim();
        }
        const wrap = input.closest('label');
        return wrap ? (wrap.innerText || '').trim() : '';
    };

    const readFields = (root) => Array.from(
        root.querySelectorAll('input, textarea, select')
    ).slice(0, 40).map((el) => ({
        name: el.getAttribute('name') || el.getAttribute('id') || '',
        type: (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase(),
        required: el.hasAttribute('required') || el.getAttribute('aria-required') === 'true',
        placeholder: el.getAttribute('placeholder') || '',
        label: labelFor(el).slice(0, 120),
    }));

    const inlineHandlers = (root) => {
        const found = [];
        for (const attr of ['onsubmit', 'onclick']) {
            if (root.hasAttribute && root.hasAttribute(attr)) {
                found.push(attr + '=' + root.getAttribute(attr).slice(0, 200));
            }
        }
        root.querySelectorAll('[onclick], [onsubmit]').forEach((el) => {
            if (found.length >= 5) return;
            const attr = el.hasAttribute('onsubmit') ? 'onsubmit' : 'onclick';
            found.push(attr + '=' + (el.getAttribute(attr) || '').slice(0, 200));
        });
        return found;
    };

    const headingOf = (root) => {
        const inner = root.querySelector('h1, h2, h3, h4, legend, [class*="title"], [class*="header"]');
        if (inner) {
            const t = (inner.innerText || '').trim();
            if (t) return t.slice(0, 200);
        }
        // на реальных сайтах заголовок живёт в обёртке модального окна,
        // а не рядом с <form> — поэтому поднимаемся вверх по дереву
        let node = root;
        for (let up = 0; node && up < 6; up++) {
            let sib = node.previousElementSibling;
            for (let i = 0; sib && i < 3; i++, sib = sib.previousElementSibling) {
                if (/^H[1-6]$/.test(sib.tagName) || /title|header|caption/i.test(sib.className || '')) {
                    const t = (sib.innerText || '').trim();
                    if (t) return t.slice(0, 200);
                }
            }
            node = node.parentElement;
            if (!node || node.tagName === 'BODY') break;
            const h = node.querySelector('h1, h2, h3, h4, h5, [class*="title"], [class*="header"]');
            if (h && !h.contains(root)) {
                const t = (h.innerText || '').trim();
                if (t) return t.slice(0, 200);
            }
        }
        return '';
    };

    // Кнопка, открывающая модальное окно с формой, несёт настоящее намерение:
    // внутри формы кнопка почти всегда безликое «Отправить».
    const triggerTextOf = (root) => {
        let node = root;
        for (let up = 0; node && up < 6; up++) {
            const id = node.id;
            const isModal = /modal|popup|fancybox|overlay|dialog|window/i.test(
                (node.className || '') + ' ' + (node.getAttribute('role') || '')
            );
            if (id) {
                const sel = [
                    '[data-target="#' + CSS.escape(id) + '"]',
                    '[data-bs-target="#' + CSS.escape(id) + '"]',
                    '[href="#' + CSS.escape(id) + '"]',
                    '[data-fancybox][data-src="#' + CSS.escape(id) + '"]',
                    '[data-popup="' + CSS.escape(id) + '"]',
                ].join(',');
                let trigger = null;
                try { trigger = document.querySelector(sel); } catch (e) { trigger = null; }
                if (trigger) {
                    const t = (trigger.innerText || trigger.getAttribute('aria-label') || '').trim();
                    if (t) return t.slice(0, 200);
                }
                // часть шаблонов открывает окно из inline-обработчика по id
                const byHandler = Array.from(document.querySelectorAll('[onclick]'))
                    .find((el) => (el.getAttribute('onclick') || '').includes(id));
                if (byHandler) {
                    const t = (byHandler.innerText || '').trim();
                    if (t) return t.slice(0, 200);
                }
            }
            if (isModal && node !== root) {
                const label = (node.getAttribute('aria-label') || node.getAttribute('data-title') || '').trim();
                if (label) return label.slice(0, 200);
            }
            node = node.parentElement;
            if (!node || node.tagName === 'BODY') break;
        }
        return '';
    };

    const submitOf = (root) => {
        const btn = root.querySelector(
            'button[type="submit"], input[type="submit"], button:not([type="button"]), [class*="submit"], [class*="btn"]'
        );
        if (!btn) return '';
        return (btn.value || btn.innerText || btn.getAttribute('aria-label') || '').trim().slice(0, 200);
    };

    const results = [];
    const seen = new Set();

    for (const form of document.querySelectorAll('form')) {
        if (seen.has(form)) continue;
        seen.add(form);
        results.push({
            selector: cssPath(form),
            isNativeForm: true,
            action: form.getAttribute('action') || '',
            method: form.getAttribute('method') || 'get',
            fields: readFields(form),
            submitText: submitOf(form),
            heading: headingOf(form),
            triggerText: triggerTextOf(form),
            inlineHandlers: inlineHandlers(form),
        });
    }

    // JS-виджеты: контейнер с полем контакта и кнопкой с конверсионным текстом
    const contactInputs = Array.from(document.querySelectorAll(
        'input[type="tel"], input[name*="phone" i], input[name*="tel" i], input[placeholder*="телефон" i]'
    ));
    for (const input of contactInputs) {
        if (input.closest('form')) continue;
        let container = input.parentElement;
        for (let i = 0; container && i < 4; i++) {
            const btn = Array.from(container.querySelectorAll('button, a, [role="button"], [class*="btn"]'))
                .find((b) => cfg.ctaTexts.some((t) => (b.innerText || '').toLowerCase().includes(t)));
            if (btn) {
                if (seen.has(container)) break;
                seen.add(container);
                results.push({
                    selector: cssPath(container),
                    isNativeForm: false,
                    action: '',
                    method: '',
                    fields: readFields(container),
                    submitText: (btn.innerText || '').trim().slice(0, 200),
                    heading: headingOf(container),
                    triggerText: triggerTextOf(container),
                    inlineHandlers: inlineHandlers(container),
                });
                break;
            }
            container = container.parentElement;
        }
    }

    return results;
}"""


def tracking_status(form: FormResult) -> TrackingStatus:
    """Есть ли очевидная клиентская фиксация конверсии по форме (ТЗ §23).

    DETECTED — на той же странице найден вызов цели аналитики (reachGoal/
    gtag), связь с конкретной формой не проверяется на уровне DOM (out of
    scope для MVP), поэтому это совпадение по странице, а не по клику.
    UNCERTAIN — на кнопку что-то повешено (обработчик виден через CDP), но
    это не обязательно аналитика.
    NOT_DETECTED НЕ означает доказанную ошибку — только отсутствие
    очевидных признаков (ТЗ §23, §30).
    """
    if form.analytics_events:
        return TrackingStatus.DETECTED
    if form.event_listeners:
        return TrackingStatus.UNCERTAIN
    return TrackingStatus.NOT_DETECTED
