"""Конфигурация сервиса. Все значения читаются из .env (ТЗ §61)."""
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict

# Версии алгоритмов пишутся в каждый scan_run (ТЗ §66),
# чтобы после правок было понятно, почему изменился рейтинг.
SCANNER_VERSION = "0.2.0"
SCORING_VERSION = 2


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://leadscanner:leadscanner@localhost:5432/leadscanner"

    scanner_concurrency: int = 3
    scanner_max_pages: int = 12
    mobile_max_pages: int = 3

    # все таймауты в миллисекундах (ТЗ §50)
    page_timeout: int = 20_000
    navigation_timeout: int = 15_000
    element_timeout: int = 5_000
    domain_timeout: int = 120_000

    # Прокси для доступа к сайтам-целям. Часть российских сайтов не пускает
    # зарубежные IP, поэтому выходить надёжнее через российский адрес.
    # Формат: http://user:pass@host:port
    sources_proxy_url: str | None = None

    screenshot_enabled: bool = True
    storage_path: Path = Path("/var/lib/leadscanner")

    # вежливая пауза между переходами внутри одного домена (ТЗ §51), секунды
    crawl_delay_min: float = 0.5
    crawl_delay_max: float = 1.5

    # как часто worker опрашивает очередь, секунды
    worker_poll_interval: float = 2.0

    log_level: str = "INFO"

    @property
    def proxy_config(self) -> dict[str, str] | None:
        """Настройки прокси в том виде, в каком их ждёт Playwright."""
        if not self.sources_proxy_url:
            return None
        parsed = urlparse(self.sources_proxy_url)
        if not parsed.hostname:
            raise ValueError(f"не удалось разобрать SOURCES_PROXY_URL: {self.sources_proxy_url!r}")

        port = f":{parsed.port}" if parsed.port else ""
        config = {
            "server": f"{parsed.scheme or 'http'}://{parsed.hostname}{port}",
            # локальные адреса мимо прокси, иначе не работают тесты на фикстуре
            "bypass": "localhost,127.0.0.1,::1,0.0.0.0",
        }
        if parsed.username:
            config["username"] = unquote(parsed.username)
        if parsed.password:
            config["password"] = unquote(parsed.password)
        return config

    @property
    def sync_database_url(self) -> str:
        """Синхронный URL для Alembic."""
        return self.database_url.replace("+asyncpg", "+psycopg")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
