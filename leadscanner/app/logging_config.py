"""Логирование по ТЗ §60: scan_id, company_id, domain, page, operation, status, duration, error."""
import logging
import sys

_CONTEXT_FIELDS = (
    "scan_id", "company_id", "domain", "page", "url", "operation",
    "status", "duration", "duration_ms", "error", "count", "ids", "method",
)


class ContextFormatter(logging.Formatter):
    """Дописывает в строку те контекстные поля, которые передали через extra."""

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = " ".join(
            f"{field}={getattr(record, field)!r}"
            for field in _CONTEXT_FIELDS
            if hasattr(record, field)
        )
        return f"{base} {extras}" if extras else base


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        ContextFormatter("%(asctime)s %(levelname)-7s %(name)s %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())
    # Playwright и SQLAlchemy слишком разговорчивы на DEBUG
    logging.getLogger("asyncio").setLevel(logging.WARNING)
