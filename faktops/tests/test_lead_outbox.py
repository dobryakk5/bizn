import os
import tempfile
import unittest
from unittest.mock import patch
from lead_outbox import connection, process_one, save_lead

class OutboxTests(unittest.TestCase):
    def test_persistence_retry_and_success(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
            "LEADS_DB": d + "/leads.sqlite3", "TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "123"
        }):
            lead_id = save_lead({"contact": "@example_user"})
            with patch("lead_outbox.notify", side_effect=RuntimeError("test")):
                with self.assertRaises(RuntimeError):
                    process_one()
            with connection() as conn:
                row = conn.execute("SELECT attempts,sent FROM leads WHERE id=?", (lead_id,)).fetchone()
                self.assertEqual(row, (1, None))
                conn.execute("UPDATE leads SET next_attempt=0")
            with patch("lead_outbox.notify") as notify:
                self.assertTrue(process_one())
                notify.assert_called_once()
            with connection() as conn:
                self.assertIsNotNone(conn.execute("SELECT sent FROM leads WHERE id=?", (lead_id,)).fetchone()[0])
            self.assertFalse(process_one())

if __name__ == "__main__":
    unittest.main()
