"""PostgreSQL integration tests; use a disposable test DB, never production."""
import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql

from lead_outbox import process_one, save_lead


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "TEST_DATABASE_URL required")
class OutboxTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ["TEST_DATABASE_URL"]
        schema = "test_faktops_" + uuid4().hex
        with psycopg.connect(dsn) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def cleanup():
            with psycopg.connect(dsn) as conn:
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

        self.addCleanup(cleanup)

        @contextmanager
        def isolated_connection():
            with psycopg.connect(dsn) as conn:
                conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
                yield conn

        self.connection = isolated_connection
        with self.connection() as conn:
            conn.execute((Path(__file__).resolve().parents[1] / "migrations" / "001_leads.sql").read_text())
        self.enterContext(patch("lead_outbox.connection", isolated_connection))
        self.enterContext(patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "123"
        }))

    def test_persistence_retry_and_success(self):
        values = {"contact": "@example_user", "company": "", "scenario": "", "systems": "", "note": ""}
        lead_id = save_lead(values)
        with patch("lead_outbox.notify", side_effect=RuntimeError("test")):
            with self.assertRaises(RuntimeError):
                process_one()
        with self.connection() as conn:
            row = conn.execute("SELECT attempts,sent,payload FROM faktops_leads WHERE id=%s", (lead_id,)).fetchone()
            self.assertEqual(row, (1, None, values))
            conn.execute("UPDATE faktops_leads SET next_attempt=now() WHERE id=%s", (lead_id,))
        with patch("lead_outbox.notify") as notify:
            self.assertTrue(process_one())
            notify.assert_called_once_with(lead_id, values, ("123:abc", "123"))
        with self.connection() as conn:
            row = conn.execute("SELECT sent,attempts FROM faktops_leads WHERE id=%s", (lead_id,)).fetchone()
            self.assertIsNotNone(row[0])
            self.assertEqual(row[1], 2)
        self.assertFalse(process_one())

    def test_no_bot_preserves_pending(self):
        lead_id = save_lead({"contact": "@example_user"})
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": ""}):
            self.assertFalse(process_one())
        with self.connection() as conn:
            self.assertIsNone(conn.execute("SELECT sent FROM faktops_leads WHERE id=%s", (lead_id,)).fetchone()[0])


if __name__ == "__main__":
    unittest.main()
