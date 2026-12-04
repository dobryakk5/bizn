"""Send pending lead notifications, independently of form submissions."""
import os

from app import db_connect, log, send_lead


def main():
    if not os.environ.get("SMTP_PASSWORD"):
        return
    for _ in range(10):
        with db_connect() as db:
            lead = db.execute(
                """
                SELECT id, payload FROM leads
                WHERE emailed_at IS NULL AND next_email_attempt_at <= now()
                ORDER BY next_email_attempt_at, id
                LIMIT 1 FOR UPDATE SKIP LOCKED
                """
            ).fetchone()
            if lead is None:
                return
            lead_id, payload = lead
            try:
                send_lead(payload)
            except Exception as exc:
                log.warning("Lead %d email failed: %s", lead_id, type(exc).__name__)
                db.execute(
                    "UPDATE leads SET next_email_attempt_at = now() + interval '15 minutes' WHERE id = %s",
                    (lead_id,),
                )
            else:
                db.execute("UPDATE leads SET emailed_at = now() WHERE id = %s", (lead_id,))


if __name__ == "__main__":
    main()
