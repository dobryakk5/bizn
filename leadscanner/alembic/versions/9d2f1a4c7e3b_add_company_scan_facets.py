"""add company scan facets and cohort

Revision ID: 9d2f1a4c7e3b
Revises: 1b13f67268c2
Create Date: 2026-09-06
"""
from alembic import op
import sqlalchemy as sa


revision = "9d2f1a4c7e3b"
down_revision = "1b13f67268c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("cms_name", sa.String(length=50), nullable=True))
    op.add_column("companies", sa.Column("has_metrika", sa.Boolean(), nullable=True))
    op.add_column("companies", sa.Column("has_forms", sa.Boolean(), nullable=True))
    op.add_column("companies", sa.Column("has_catalog", sa.Boolean(), nullable=True))
    op.add_column("companies", sa.Column("has_high_issue", sa.Boolean(), nullable=True))
    op.add_column("companies", sa.Column("has_critical_issue", sa.Boolean(), nullable=True))
    op.add_column("companies", sa.Column("cohort", sa.String(length=80), nullable=True))
    op.create_index("ix_companies_cms_name", "companies", ["cms_name"])
    op.create_index("ix_companies_cohort", "companies", ["cohort"])

    # Заполняем витрину последним успешным запуском, не историческим FAILED.
    op.execute("""
        WITH latest AS (
            SELECT DISTINCT ON (company_id)
                id, company_id, cms_name, analytics, catalog_detected
            FROM scan_runs
            WHERE status IN ('COMPLETED', 'PARTIAL')
            ORDER BY company_id, id DESC
        )
        UPDATE companies c
        SET cms_name = latest.cms_name,
            has_metrika = COALESCE(latest.analytics->'systems' ? 'Yandex.Metrika', false),
            has_forms = EXISTS (SELECT 1 FROM scan_forms f WHERE f.scan_run_id = latest.id),
            has_catalog = COALESCE(latest.catalog_detected, false),
            has_high_issue = EXISTS (
                SELECT 1 FROM scan_issues i
                WHERE i.scan_run_id = latest.id AND i.severity::text IN ('HIGH', 'CRITICAL')
            ),
            has_critical_issue = EXISTS (
                SELECT 1 FROM scan_issues i
                WHERE i.scan_run_id = latest.id AND i.severity::text = 'CRITICAL'
            )
        FROM latest
        WHERE c.id = latest.company_id
    """)


def downgrade() -> None:
    op.drop_index("ix_companies_cohort", table_name="companies")
    op.drop_index("ix_companies_cms_name", table_name="companies")
    op.drop_column("companies", "cohort")
    op.drop_column("companies", "has_critical_issue")
    op.drop_column("companies", "has_high_issue")
    op.drop_column("companies", "has_catalog")
    op.drop_column("companies", "has_forms")
    op.drop_column("companies", "has_metrika")
    op.drop_column("companies", "cms_name")
