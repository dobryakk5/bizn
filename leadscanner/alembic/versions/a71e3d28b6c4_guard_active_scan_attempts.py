"""Одна активная задача на компанию и номер попытки сканирования."""
import sqlalchemy as sa
from alembic import op

revision = "a71e3d28b6c4"
down_revision = "f0a4bc2d91e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scan_runs", sa.Column("attempt", sa.Integer(), nullable=False, server_default="0")
    )
    op.execute("""
        WITH active AS (
            SELECT id, row_number() OVER (PARTITION BY company_id ORDER BY id DESC) AS position
            FROM scan_runs
            WHERE status IN ('PENDING', 'RUNNING')
        )
        UPDATE scan_runs AS run
        SET status = 'FAILED', finished_at = now(),
            error_message = 'Дублирующая активная задача закрыта при миграции'
        FROM active
        WHERE run.id = active.id AND active.position > 1
    """)
    op.execute("""
        UPDATE scan_runs SET status = 'PENDING', started_at = NULL
        WHERE status = 'RUNNING'
    """)
    op.execute("""
        WITH latest AS (
            SELECT DISTINCT ON (company_id) company_id, status, finished_at
            FROM scan_runs
            ORDER BY company_id, (status IN ('PENDING', 'RUNNING')) DESC, id DESC
        )
        UPDATE companies AS company
        SET scan_status = latest.status,
            last_scan_at = COALESCE(latest.finished_at, company.last_scan_at)
        FROM latest
        WHERE latest.company_id = company.id
          AND (company.scan_status IN ('PENDING', 'RUNNING') OR latest.status = 'PENDING')
    """)
    op.create_index(
        "uq_scan_runs_active_company", "scan_runs", ["company_id"], unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'RUNNING')"),
    )


def downgrade() -> None:
    op.drop_index("uq_scan_runs_active_company", table_name="scan_runs")
    op.drop_column("scan_runs", "attempt")
