"""add company candidate pool

Revision ID: 85e4b6c92d13
Revises: 4ea803d79f11
Create Date: 2026-09-07
"""
from alembic import op
import sqlalchemy as sa


revision = "85e4b6c92d13"
down_revision = "4ea803d79f11"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "company_candidates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("inn", sa.String(length=12), nullable=False),
        sa.Column("company_name", sa.Text(), nullable=False),
        sa.Column("industry", sa.String(length=100)),
        sa.Column("activity", sa.Text()),
        sa.Column("region", sa.String(length=200)),
        sa.Column("revenue_mln", sa.Numeric(16, 2)),
        sa.Column("profit_mln", sa.Numeric(16, 2)),
        sa.Column("margin_pct", sa.Numeric(8, 2)),
        sa.Column("employees", sa.Integer()),
        sa.Column("category", sa.String(length=100)),
        sa.Column("company_value_score", sa.Numeric(5, 2)),
        sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="SET NULL"), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_company_candidates_inn", "company_candidates", ["inn"], unique=True)
    op.create_index("ix_company_candidates_company_name", "company_candidates", ["company_name"])
    op.create_index("ix_company_candidates_industry", "company_candidates", ["industry"])
    op.create_index("ix_company_candidates_region", "company_candidates", ["region"])
    op.create_index("ix_company_candidates_company_value_score", "company_candidates", ["company_value_score"])
    op.create_index("ix_company_candidates_company_id", "company_candidates", ["company_id"], unique=True)


def downgrade() -> None:
    op.drop_table("company_candidates")
