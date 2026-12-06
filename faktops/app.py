"""FaktOps website and same-origin lead endpoint. Run with Uvicorn."""
import asyncio
import json
import logging
import os
import re
import ipaddress
from urllib.parse import urlsplit
import time
from collections import defaultdict, deque
from pathlib import Path
from contextlib import asynccontextmanager, suppress
from lead_outbox import save_lead, process_one, telegram_config

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
log = logging.getLogger("faktops")
MAX_BYTES = 16000
attempts = defaultdict(deque)
global_attempts = deque()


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


def normalize_requested_site(value):
    """Only store a public-looking website origin; no DNS lookup or fetch."""
    message = "Укажите адрес публичного сайта компании, например example.ru."
    if not value or any(c.isspace() for c in value) or "\\" in value:
        raise ValueError(message)
    try:
        parsed = urlsplit(value if "://" in value else "https://" + value)
        if parsed.scheme not in ("http", "https") or parsed.username or parsed.password or parsed.port is not None:
            raise ValueError(message)
        host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        labels = host.split(".")
        if len(host) > 253 or len(labels) < 2 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in labels
        ) or not re.fullmatch(r"(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})", labels[-1]):
            raise ValueError(message)
        if labels[-1] in {"localhost", "local", "internal", "lan", "home", "test", "invalid", "onion"}:
            raise ValueError(message)
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError(message)
    except (ValueError, UnicodeError):
        raise ValueError(message) from None
    return parsed.scheme + "://" + host


EMAIL_RE = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{1,59})",
    re.ASCII | re.IGNORECASE,
)


def split_requested_address(value):
    """Classify a submitted address; an email never becomes a scan target."""
    if len(value) <= 254 and EMAIL_RE.fullmatch(value):
        local, domain = value.rsplit("@", 1)
        if len(local) <= 64 and len(domain) <= 253:
            return "", local + "@" + domain.lower()
    try:
        return normalize_requested_site(value), ""
    except ValueError:
        raise ValueError("Укажите адрес сайта или корректный email, например example.ru или info@example.ru.") from None


def validated(data):
    if not isinstance(data, dict) or data.get("website") or data.get("consent") != "yes":
        raise ValueError("Проверьте форму и согласие на обратную связь.")
    values = {}
    for key, limit, required in [
        ("company", 120, False), ("contact", 160, True),
        ("site_url", 300, True),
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
    values["site_url"], values["email"] = split_requested_address(values["site_url"])
    contact = values["contact"]
    is_telegram = bool(re.fullmatch(r"@[A-Za-z0-9_]{5,32}", contact))
    is_phone = bool(re.fullmatch(r"\+?[0-9() .-]+", contact)) and 7 <= len(re.sub(r"[^0-9]", "", contact)) <= 15
    if not (is_telegram or is_phone):
        raise ValueError("Укажите Telegram в формате @username или телефон.")
    return values


async def deliver_outbox():
    while True:
        try:
            sent = await asyncio.to_thread(process_one)
        except Exception as exc:
            log.warning("Lead outbox error: %s", type(exc).__name__)
            sent = False
        await asyncio.sleep(1 if sent else 5)


@asynccontextmanager
async def lifespan(app):
    if telegram_config() is None:
        log.warning("Telegram not configured; leads will be queued locally")
    task = asyncio.create_task(deliver_outbox())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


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
        lead_id = await asyncio.to_thread(save_lead, values)
    except Exception as exc:
        log.warning("Lead storage failed: %s", type(exc).__name__)
        return error(503, "Не удалось сохранить заявку. Попробуйте позже или напишите в Telegram.")
    return JSONResponse({"ok": True, "lead_id": lead_id}, headers={"Cache-Control": "no-store"})


@app.get("/metrika.js")
def metrika():
    counter = os.environ.get("METRIKA_COUNTER_ID", "").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,11}", counter):
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    script = (ROOT / "metrika.js").read_text().replace("__COUNTER_ID__", counter)
    return Response(script, media_type="application/javascript",
                    headers={"Cache-Control": "no-store"})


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
