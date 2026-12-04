"""Общие фикстуры. Переменные окружения ставятся до импорта приложения."""
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://leadscanner:leadscanner@localhost:5432/leadscanner_test",
)

os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["STORAGE_PATH"] = str(PROJECT_ROOT / "storage" / "test")
os.environ["SCREENSHOT_ENABLED"] = "false"
os.environ["WORKER_POLL_INTERVAL"] = "0.2"
os.environ["CRAWL_DELAY_MIN"] = "0"
os.environ["CRAWL_DELAY_MAX"] = "0.02"

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402

from tests.fixture_server import FixtureServer  # noqa: E402

TABLES = (
    "faktops_leads",
    "app_state",
    "outreach_optouts",
    "outreach_messages",
    "company_candidates",
    "lead_reviews",
    "scan_network_logs",
    "scan_console_logs",
    "scan_issues",
    "scan_forms",
    "scan_pages",
    "scan_runs",
    "companies",
)


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    """Один раз накатывает миграции на тестовую БД."""
    env = os.environ | {"DATABASE_URL": TEST_DB_URL}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade провалился:\n{result.stderr}")


@pytest_asyncio.fixture
async def session(migrated_database):
    """Чистая БД на каждый тест."""
    from sqlalchemy import text

    from app.db import SessionLocal

    async with SessionLocal() as db:
        await db.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
        await db.commit()
        yield db


@pytest.fixture(scope="session")
def fixture_site():
    """Локальный «битый» сайт — мишень для детекторов."""
    with FixtureServer() as server:
        yield server


@pytest_asyncio.fixture(scope="session")
async def browser_pool():
    from app.scanner.browser import BrowserPool

    pool = BrowserPool()
    await pool.start()
    try:
        yield pool
    finally:
        await pool.stop()
