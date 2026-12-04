"""FaktOps website and same-origin lead endpoint. Run with Uvicorn."""
import asyncio
import json
import logging
import os
import re
import smtplib
import ssl
import time
from collections import defaultdict, deque
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
log = logging.getLogger("faktops")
RECIPIENT = "Pavel@FaktOps.ru"
MAX_BYTES = 16000
attempts = defaultdict(deque)
global_attempts = deque()
smtp_slots = asyncio.Semaphore(3)


def error(status, message):
    return JSONResponse({"ok": False, "error": message}, status_code=status,
                        headers={"Cache-Control": "no-store"})


def limited(ip):
    # Per-worker, in-memory limit. Use a single worker, add nginx limit_req for production.
    now = time.monotonic()
    for key in list(attempts):
        q = attempts[key]
        while q and q[0] <= now - 600:
            q.popleft()
        if not q:
            del attempts[key]
    while global_attempts and global_attempts[0] <= now - 600:
        global_attempts.popleft()
    q = attempts.get(ip)
    if len(global_attempts) >= 60 or (q is not None and len(q) >= 5):
        return True
    global_attempts.append(now)
    attempts[ip].append(now)
    return False


def validated(data):
    if not isinstance(data, dict) or data.get("website") or data.get("consent") != "yes":
        raise ValueError("Проверьте форму и согласие на обратную связь.")
    values = {}
    for key, limit, required in [
        ("company", 120, False), ("contact", 160, True),
        ("scenario", 180, False), ("systems", 200, False), ("note", 600, False),
    ]:
        value = data.get(key, "")
        if not isinstance(value, str):
            raise ValueError("Проверьте поля формы.")
        value = value.strip()
        if (required and not value) or len(value) > limit or any(
            ord(c) < 32 and c not in "\n\r\t" or ord(c) == 127 for c in value
        ):
            raise ValueError("Проверьте длину и содержание полей.")
        values[key] = value
    contact = values["contact"]
    is_email = bool(re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", contact))
    is_telegram = bool(re.fullmatch(r"@[A-Za-z0-9_]{5,32}", contact))
    is_phone = bool(re.fullmatch(r"\+?[0-9() .-]+", contact)) and 7 <= len(re.sub(r"[^0-9]", "", contact)) <= 15
    if not (is_email or is_telegram or is_phone):
        raise ValueError("Укажите рабочий email, Telegram в формате @username или телефон.")
    return values


def send_lead(values):
    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("SMTP_FROM", "").strip() or user
    mode = os.environ.get("SMTP_SECURITY", "ssl").lower()
    if not host or not sender or mode not in {"ssl", "starttls"} or bool(user) != bool(password):
        raise RuntimeError("SMTP is not configured")
    port = int(os.environ.get("SMTP_PORT", "465" if mode == "ssl" else "587"))
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = RECIPIENT
    msg["Subject"] = "FaktOps — новая заявка на пилот"
    if re.fullmatch(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+", values["contact"]):
        msg["Reply-To"] = values["contact"]
    msg.set_content("\n".join([
        "Новая заявка с сайта FaktOps", "",
        "Компания: " + (values["company"] or "Не указана"),
        "Контакт: " + values["contact"],
        "Сценарий: " + (values["scenario"] or "Не указан"),
        "Системы: " + (values["systems"] or "Не указаны"),
        "Описание: " + (values["note"] or "Не указано"),
        "", "Согласие на обратную связь: да",
    ]))
    context = ssl.create_default_context()
    if mode == "ssl":
        client = smtplib.SMTP_SSL(host, port, timeout=8, context=context)
    else:
        client = smtplib.SMTP(host, port, timeout=8)
    with client:
        if mode == "starttls":
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
        if user:
            client.login(user, password)
        refused = client.send_message(msg)
        if refused:
            raise RuntimeError("Recipient refused")


@app.post("/api/lead")
async def lead(request: Request):
    if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
        return error(403, "Запрос отклонён.")
    origin = request.headers.get("origin")
    allowed = {x.strip() for x in os.environ.get(
        "ALLOWED_ORIGINS", "https://faktops.ru,https://www.faktops.ru"
    ).split(",") if x.strip()}
    if origin and origin not in allowed:
        return error(403, "Запрос отклонён.")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return error(415, "Используйте форму на сайте.")
    ip = request.client.host if request.client else "unknown"
    if limited(ip):
        return error(429, "Слишком много попыток. Попробуйте позже.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            return error(413, "Слишком большой запрос.")
        raw.extend(chunk)
    try:
        values = validated(json.loads(raw))
    except (ValueError, UnicodeError) as exc:
        return error(422, str(exc) if isinstance(exc, ValueError) and not isinstance(exc, (json.JSONDecodeError, UnicodeError)) else "Проверьте поля формы.")
    try:
        async with smtp_slots:
            await asyncio.to_thread(send_lead, values)
    except Exception as exc:
        # Do not log request content, credentials, or SMTP response details.
        log.warning("Lead delivery failed: %s", type(exc).__name__)
        return error(503, "Почтовый сервис временно недоступен.")
    return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def home():
    return FileResponse(ROOT / "index.html")


@app.get("/index.html")
@app.get("/faktops.html")
def old_home():
    return RedirectResponse("/", status_code=301)


@app.get("/faktops-use-cases.html")
def old_cases():
    return RedirectResponse("/use-cases.html", status_code=301)


PUBLIC = {"pilot.html", "use-cases.html", "local-ai.html", "privacy.html", "site.js", "robots.txt", "sitemap.xml"}


@app.get("/{filename}")
def public_file(filename: str):
    if filename not in PUBLIC:
        return error(404, "Страница не найдена.")
    return FileResponse(ROOT / filename)
