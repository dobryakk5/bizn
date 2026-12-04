"""Private SQLite lead outbox; run exactly one application worker."""
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request, urlopen


def db_path():
    return Path(os.environ.get("LEADS_DB", str(Path(__file__).resolve().parent / ".data" / "leads.sqlite3")))


@contextmanager
def connection():
    path = db_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    try:
        path.chmod(0o600)
        with conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created REAL NOT NULL, payload TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0,
                sent REAL
            )""")
            yield conn
    finally:
        conn.close()


def save_lead(values):
    with connection() as conn:
        return conn.execute(
            "INSERT INTO leads(created,payload) VALUES (?,?)",
            (time.time(), json.dumps(values, ensure_ascii=False))
        ).lastrowid


def telegram_config():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not re.fullmatch(r"-?[0-9]+", chat):
        return None
    return token, chat


def notify(lead_id, values, config):
    token, chat = config
    text = "\n".join([
        f"FaktOps — новая заявка №{lead_id}",
        "Компания: " + (values["company"] or "Не указана"),
        "Контакт: " + values["contact"],
        "Сценарий: " + (values["scenario"] or "Не указан"),
        "Системы: " + (values["systems"] or "Не указаны"),
        "Описание: " + (values["note"] or "Не указано"),
        "Согласие на обработку и обратную связь: да",
    ])
    req = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps({"chat_id": chat, "text": text,
                         "link_preview_options": {"is_disabled": True}}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=10) as response:
        result = json.load(response)
    if result.get("ok") is not True:
        raise RuntimeError("Telegram rejected notification")


def process_one():
    now = time.time()
    with connection() as conn:
        conn.execute("DELETE FROM leads WHERE sent IS NOT NULL AND sent < ?", (now - 30 * 86400,))
        config = telegram_config()
        if config is None:
            return False
        row = conn.execute(
            "SELECT id,payload,attempts FROM leads WHERE sent IS NULL AND next_attempt <= ? ORDER BY id LIMIT 1",
            (now,)
        ).fetchone()
    if row is None:
        return False
    lead_id, payload, attempts = row
    try:
        notify(lead_id, json.loads(payload), config)
    except Exception:
        # Never log bot token, request URL or contents of applications.
        delay = min(3600, 30 * 2 ** min(attempts, 7))
        with connection() as conn:
            conn.execute("UPDATE leads SET attempts=attempts+1,next_attempt=? WHERE id=?",
                         (time.time() + delay, lead_id))
        raise RuntimeError("Telegram delivery failed") from None
    with connection() as conn:
        conn.execute("UPDATE leads SET sent=?,attempts=attempts+1 WHERE id=?", (time.time(), lead_id))
    return True
