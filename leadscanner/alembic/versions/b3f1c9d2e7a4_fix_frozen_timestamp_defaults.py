"""fix frozen timestamp defaults

DEFAULT 'now()' (строкой) PostgreSQL вычисляет один раз — при создании таблицы,
поэтому queued_at / occurred_at / reviewed_at у всех строк были равны моменту
первой миграции. Нужен DEFAULT now() как выражение.

Revision ID: b3f1c9d2e7a4
Revises: 85e4b6c92d13
Create Date: 2026-10-03
"""
from alembic import op


revision = "b3f1c9d2e7a4"
down_revision = "85e4b6c92d13"
branch_labels = None
depends_on = None

COLUMNS = (
    ("scan_runs", "queued_at"),
    ("scan_console_logs", "occurred_at"),
    ("lead_reviews", "reviewed_at"),
)


def upgrade() -> None:
    for table, column in COLUMNS:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT now()")


def downgrade() -> None:
    # прежнее значение было ошибкой; откат оставляет корректный default
    pass
