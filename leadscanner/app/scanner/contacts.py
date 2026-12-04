"""Телефоны и мессенджеры (ТЗ §24-25)."""
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from playwright.async_api import Error as PlaywrightError

from app.scanner.patterns import MESSENGER_SIGNATURES, TEXT_PHONE_RE

logger = logging.getLogger(__name__)

_DIGITS_RE = re.compile(r"[^0-9]+")
_EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,63}\b", re.I)


@dataclass(slots=True)
class ContactsResult:
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    phone_link_count: int = 0
    # телефон, набранный текстом без tel: — по нему нельзя позвонить с мобильного
    text_only_phones: list[str] = field(default_factory=list)
    messengers: list[dict[str, Any]] = field(default_factory=list)
    # у части телефонов есть обработчик клика — значит звонки считают
    phone_click_tracking: bool = False

    @property
    def unique_phone_count(self) -> int:
        return len(self.phones)


async def detect(page: Any, page_url: str) -> ContactsResult:
    try:
        raw = await page.evaluate(_CONTACTS_JS)
    except PlaywrightError as exc:
        logger.info("contacts detection failed", extra={"url": page_url, "error": str(exc)[:200]})
        return ContactsResult()

    phones = {normalize_phone(item["href"]) for item in raw.get("phones", [])}
    phones.discard("")

    emails = {normalize_email(item) for item in raw.get("emails", [])}
    emails.update(normalize_email(item) for item in _EMAIL_RE.findall(raw.get("text", "")))
    emails.discard("")

    # часть сайтов печатает номер текстом и не оборачивает его в tel:
    text_phones = {normalize_phone(match) for match in TEXT_PHONE_RE.findall(raw.get("text", ""))}
    text_phones.discard("")
    text_only = sorted(text_phones - phones)

    messengers: list[dict[str, Any]] = []
    for link in raw.get("links", []):
        messenger = classify_messenger(link["href"])
        if messenger:
            messengers.append(
                {
                    "messenger": messenger,
                    "url": link["href"][:500],
                    "page": page_url,
                    "tracking_detected": bool(link.get("hasHandler")),
                }
            )

    return ContactsResult(
        phones=sorted(phones),
        emails=sorted(emails),
        phone_link_count=len(raw.get("phones", [])),
        text_only_phones=text_only,
        messengers=messengers,
        phone_click_tracking=any(item.get("hasHandler") for item in raw.get("phones", [])),
    )


def normalize_phone(href: str) -> str:
    """tel:+7 (495) 123-45-67 -> 74951234567. Нужен для подсчёта уникальных."""
    number = unquote(href).strip().lower().removeprefix("tel:").split(";", 1)[0].split("?", 1)[0]
    digits = _DIGITS_RE.sub("", number)
    if not 10 <= len(digits) <= 15:
        return ""
    # 8 и +7 — один и тот же российский номер
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    return digits


def normalize_email(value: str) -> str:
    """mailto:Sales@Example.ru?subject=x -> sales@example.ru."""
    email = unquote(value).removeprefix("mailto:").split("?", 1)[0].strip().lower()
    match = _EMAIL_RE.fullmatch(email)
    return email if match and len(email) <= 254 else ""


def classify_messenger(url: str) -> str | None:
    lowered = url.lower()
    for messenger, markers in MESSENGER_SIGNATURES.items():
        if any(marker in lowered for marker in markers):
            return messenger
    return None


_CONTACTS_JS = """() => {
    const hasHandler = (el) => el.hasAttribute('onclick')
        || el.getAttribute('data-goal') !== null
        || el.className.toString().toLowerCase().includes('goal')
        || el.className.toString().toLowerCase().includes('metrika');

    const phones = Array.from(document.querySelectorAll('a[href^="tel:"]'))
        .slice(0, 60)
        .map((a) => ({href: a.getAttribute('href') || '', hasHandler: hasHandler(a)}));

    const emails = Array.from(document.querySelectorAll('a[href^="mailto:"]'))
        .slice(0, 60)
        .map((a) => a.getAttribute('href') || '');

    const links = Array.from(document.querySelectorAll('a[href]'))
        .slice(0, 400)
        .map((a) => ({href: a.getAttribute('href') || '', hasHandler: hasHandler(a)}))
        .filter((l) => /t\\.me|telegram|wa\\.me|whatsapp|vk\\.com|vk\\.me|max\\.ru|viber/i.test(l.href));

    const text = (document.body ? document.body.innerText : '').slice(0, 20000);
    return {phones, emails, links, text};
}"""
