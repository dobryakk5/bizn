#!/usr/bin/env python3
"""Проверяет вручную найденные сайты с той машины, где работает scanner.

Входной CSV должен содержать url. Скрипт не ищет сайт и не подтверждает
юридическую принадлежность — evidence заполняется человеком по реквизитам.
"""
import csv
import sys
import urllib.error
import urllib.request
from pathlib import Path


def check(url: str) -> tuple[str, str]:
    if not url:
        return "MISSING", ""
    target = url if "://" in url else f"https://{url}"
    request = urllib.request.Request(target, method="GET", headers={"User-Agent": "LeadScanner preflight/0.2"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return str(response.status), response.url
    except urllib.error.HTTPError as exc:
        return str(exc.code), exc.geturl() or target
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return f"ERROR:{exc.__class__.__name__}", target


def main(source: Path, destination: Path) -> None:
    with source.open(encoding="utf-8-sig", newline="") as read_file:
        rows = list(csv.DictReader(read_file))
        fields = list(rows[0].keys()) if rows else []
    for field in ("preflight_status", "final_url"):
        if field not in fields:
            fields.append(field)
    for row in rows:
        row["preflight_status"], row["final_url"] = check(row.get("url", "").strip())
    with destination.open("w", encoding="utf-8", newline="") as write_file:
        writer = csv.DictWriter(write_file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: check_websites.py input.csv output.csv")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
