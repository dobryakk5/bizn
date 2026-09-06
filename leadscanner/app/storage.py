"""Файловое хранилище артефактов скана — скриншоты (ТЗ §33)."""
import logging
import re
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

# Типы страниц, для которых скриншот обязателен (ТЗ §33).
SCREENSHOT_PAGE_TYPES = frozenset({"HOME", "CATALOG", "PRODUCT", "FORM_PAGE"})


def scan_dir(scan_id: int) -> Path:
    """/storage/scans/{scan_id}/"""
    path = settings.storage_path / "scans" / str(scan_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def screenshot_path(scan_id: int, name: str) -> Path:
    return scan_dir(scan_id) / f"{safe_name(name)}.png"


def safe_name(name: str) -> str:
    """Имя файла из типа страницы и порядкового номера."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", name).strip("-").lower()
    return cleaned or "page"


def relative_path(path: Path) -> str:
    """Путь для записи в БД — относительно STORAGE_PATH, чтобы БД пережила переезд."""
    try:
        return str(path.relative_to(settings.storage_path))
    except ValueError:
        return str(path)


def resolve(relative: str) -> Path:
    """Обратная операция: относительный путь из БД -> путь на диске."""
    return settings.storage_path / relative
