"""add detected company emails

Revision ID: 4ea803d79f11
Revises: 9d2f1a4c7e3b
Create Date: 2026-09-06
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "4ea803d79f11"
down_revision = "9d2f1a4c7e3b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("email_addresses", postgresql.JSONB(), nullable=True))
    op.add_column("scan_runs", sa.Column("email_addresses", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("scan_runs", "email_addresses")
    op.drop_column("companies", "email_addresses")
