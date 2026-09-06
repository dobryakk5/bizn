#!/usr/bin/env python3
"""Собирает готовый для Lead Scanner CSV из проверенной pilot-выгрузки."""
import csv
import sys
from pathlib import Path
from urllib.parse import urlparse


FIELDS = ("company_name", "inn", "url", "industry", "company_value_score", "cohort")


def domain(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    return (parsed.hostname or "").lower().removeprefix("www.")


def main(source: Path, destination: Path, limit: int) -> None:
    with source.open(encoding="utf-8-sig", newline="") as read_file:
        rows = list(csv.DictReader(read_file))

    result: list[dict[str, str]] = []
    seen_domains: set[str] = set()
    for row in rows:
        status = row.get("preflight_status", "")
        url = row.get("url", "").strip()
        evidence = row.get("verification_evidence", "").strip()
        site_domain = domain(url)
        if not status.startswith(("2", "3")) or not evidence or not site_domain:
            continue
        if site_domain in seen_domains:
            continue
        result.append({field: row.get(field, "").strip() for field in FIELDS})
        seen_domains.add(site_domain)
        if len(result) == limit:
            break

    with destination.open("w", encoding="utf-8", newline="") as write_file:
        writer = csv.DictWriter(write_file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(result)
    print(f"prepared {len(result)} rows: {destination}")


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit("usage: build_import_csv.py preflight.csv import.csv [limit]")
    main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) == 4 else 100)
