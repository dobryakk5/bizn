"""Конфигурация сервиса. Все значения читаются из .env (ТЗ §61)."""
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict

# Версии алгоритмов пишутся в каждый scan_run (ТЗ §66),
# чтобы после правок было понятно, почему изменился рейтинг.
SCANNER_VERSION = "0.3.0"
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

    # --- Поиск официального сайта (app/outreach/resolver.py) ---------------
    # none — только угадывание домена по названию (бесплатно, без внешних
    # сервисов); yandex — Yandex Cloud Search API v2 (ключ и folder id);
    # duckduckgo — без ключа, но с IP hetz блокируется антиботом.
    search_provider: str = "none"
    yandex_search_api_key: str | None = None
    yandex_search_folder_id: str | None = None
    # пауза между поисковыми запросами, секунды — общая на весь процесс
    search_min_interval: float = 4.0
    # сколько сайтов-кандидатов проверять параллельно
    resolver_concurrency: int = 4
    resolver_http_timeout: float = 15.0
    # ниже порога найденный сайт не показывается оператору как кандидат
    resolver_review_min_confidence: float = 0.4
    # ИНН в реквизитах сайта = то же доказательство, которое проверяет человек
    # (pilot/README.md). Чтобы отправлять всё на ручную проверку — поставить 1.01.
    resolver_auto_approve_confidence: float = 0.95
    resolver_cohort: str = "auto-resolver"

    # --- Ежедневная подача ----------------------------------------------------
    # Сколько готовых черновиков нужно в день. Worker в будни сам добирает
    # кандидатов порциями, пока черновиков не станет столько. 0 — выключено.
    outreach_daily_target: int = 5
    # потолок кандидатов в день, если сайты плохо находятся
    resolver_daily_max: int = 100
    resolver_chunk: int = 10

    # --- Письма (app/outreach/pitch.py, sender.py) --------------------------
    # Ничего не уходит наружу, пока это явно не включено в .env.
    outreach_send_enabled: bool = False
    outreach_auto_drafts: bool = True
    outreach_min_lead_score: float = 60.0
    outreach_min_issue_confidence: float = 0.8
    outreach_daily_limit: int = 30
    # пауза между письмами, секунды: пачка из 30 писем за минуту — путь в спам
    outreach_send_interval: float = 120.0
    # окно отправки по Москве, будни: [start, end)
    outreach_send_hour_start: int = 9
    outreach_send_hour_end: int = 18
    outreach_timezone: str = "Europe/Moscow"
    outreach_from_name: str = ""
    outreach_from_email: str = ""
    outreach_reply_to: str | None = None
    # подпись письма; переносы строк — через \n
    outreach_signature: str = ""
    # как часто собирать черновики и проверять дневную подачу, секунды
    outreach_draft_interval: float = 120.0
    outreach_reply_check_interval: float = 600.0
    # утренняя сводка «готовы N писем» себе на почту; пусто — не слать
    outreach_digest_to: str | None = None
    outreach_digest_hour: int = 8
    # адрес интерфейса для ссылки в сводке
    public_url: str = "http://178.104.150.180:8010"

    smtp_host: str | None = None
    smtp_port: int = 465
    # ssl — порт 465, starttls — порт 587
    smtp_security: str = "ssl"
    smtp_user: str | None = None
    smtp_password: str | None = None

    imap_host: str | None = None
    imap_port: int = 993
    # по умолчанию те же учётные данные, что и у SMTP
    imap_user: str | None = None
    imap_password: str | None = None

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
    def signature_text(self) -> str:
        return self.outreach_signature.replace("\\n", "\n").strip()

    @property
    def sync_database_url(self) -> str:
        """Синхронный URL для Alembic."""
        return self.database_url.replace("+asyncpg", "+psycopg")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
