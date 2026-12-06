"""PostgreSQL lead outbox with durable Telegram delivery."""
import json
import os
import re
from contextlib import contextmanager
from urllib.request import Request, urlopen

import psycopg
from psycopg.types.json import Jsonb


@contextmanager
def connection():
    dsn = os.environ.get("FAKTOPS_DATABASE_URL", "").strip()
    if not dsn:
        raise RuntimeError("FAKTOPS_DATABASE_URL is not configured")
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        yield conn


def save_lead(values):
    with connection() as conn:
        company_id = conn.execute(
            "INSERT INTO companies(company_name,cohort,lead_status) "
            "VALUES (%s,'faktops-inbound','NEW') RETURNING id",
            (values.get("company") or "Входящая заявка FaktOps",)
        ).fetchone()[0]
        return conn.execute(
            "INSERT INTO faktops_leads(company_id,payload) VALUES (%s,%s) RETURNING id",
            (company_id, Jsonb(values))
        ).fetchone()[0]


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
        *(["Компания: " + values["company"]] if values.get("company") else []),
        "Сайт для бесплатного анализа: " + (values.get("site_url") or "Не указан"),
        "Email: " + (values.get("email") or "Не указан"),
        "Контакт для результатов: " + values["contact"],
        *(["Сценарий: " + values["scenario"]] if values.get("scenario") else []),
        *(["Системы: " + values["systems"]] if values.get("systems") else []),
        "Описание: " + (values.get("note") or "Не указано"),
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
    failed = False
    with connection() as conn:
        config = telegram_config()
        if config is None:
            return False
        row = conn.execute(
            "SELECT id,payload,attempts FROM faktops_leads "
            "WHERE sent IS NULL AND next_attempt <= now() "
            "ORDER BY next_attempt,id LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if row is None:
            return False
        lead_id, payload, attempts = row
        try:
            notify(lead_id, payload, config)
        except Exception:
            # Commit the retry state before reporting the failure.
            # Do not log token, request URL or contents of applications.
            delay = min(3600, 30 * 2 ** min(attempts, 7))
            conn.execute(
                "UPDATE faktops_leads SET attempts=attempts+1, "
                "next_attempt=now() + %s * interval '1 second' WHERE id=%s",
                (delay, lead_id)
            )
            failed = True
        else:
            conn.execute(
                "UPDATE faktops_leads SET sent=now(),attempts=attempts+1 WHERE id=%s",
                (lead_id,)
            )
    if failed:
        raise RuntimeError("Telegram delivery failed")
    return True
