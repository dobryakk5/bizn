"""add site resolver and outreach

Revision ID: c8a2d4e6f1b3
Revises: b3f1c9d2e7a4
Create Date: 2026-10-03
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "c8a2d4e6f1b3"
down_revision = "b3f1c9d2e7a4"
branch_labels = None
depends_on = None

resolve_status = postgresql.ENUM(
    "PENDING", "RUNNING", "FOUND", "NOT_FOUND", "APPROVED", "REJECTED",
    name="resolve_status", create_type=False,
)
outreach_status = postgresql.ENUM(
    "DRAFT", "APPROVED", "SENT", "FAILED", "DISCARDED", "REPLIED", "OPTED_OUT",
    name="outreach_status", create_type=False,
)


def upgrade() -> None:
    resolve_status.create(op.get_bind(), checkfirst=True)
    outreach_status.create(op.get_bind(), checkfirst=True)

    op.add_column("company_candidates", sa.Column("resolve_status", resolve_status))
    op.add_column("company_candidates", sa.Column("resolved_url", sa.Text()))
    op.add_column("company_candidates", sa.Column("resolve_confidence", sa.Float()))
    op.add_column("company_candidates", sa.Column("resolve_evidence", postgresql.JSONB()))
    op.add_column("company_candidates", sa.Column("resolve_started_at", sa.DateTime(timezone=True)))
    op.add_column("company_candidates", sa.Column("resolved_at", sa.DateTime(timezone=True)))
    op.create_index("ix_company_candidates_resolve_status", "company_candidates", ["resolve_status"])
    # сайт уже введён вручную — искать его повторно не нужно
    op.execute("UPDATE company_candidates SET resolve_status = 'APPROVED' WHERE company_id IS NOT NULL")

    op.create_table(
        "outreach_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scan_run_id", sa.Integer(), sa.ForeignKey("scan_runs.id", ondelete="SET NULL")),
        sa.Column("status", outreach_status, nullable=False, server_default="DRAFT"),
        sa.Column("to_email", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("template", sa.String(length=60), nullable=False),
        sa.Column("issue_ids", postgresql.JSONB()),
        sa.Column("message_id", sa.String(length=255), unique=True),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("replied_at", sa.DateTime(timezone=True)),
        sa.Column("reply_snippet", sa.Text()),
        sa.Column("error_message", sa.Text()),
        sa.Column("meta", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_outreach_messages_company_id", "outreach_messages", ["company_id"])
    op.create_index("ix_outreach_messages_status", "outreach_messages", ["status"])
    op.create_index("ix_outreach_messages_sent_at", "outreach_messages", ["sent_at"])

    op.create_table(
        "outreach_optouts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("value", sa.String(length=320), nullable=False, unique=True),
        sa.Column("reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("outreach_optouts")
    op.drop_table("outreach_messages")
    op.drop_index("ix_company_candidates_resolve_status", table_name="company_candidates")
    for column in ("resolved_at", "resolve_started_at", "resolve_evidence", "resolve_confidence", "resolved_url", "resolve_status"):
        op.drop_column("company_candidates", column)
    outreach_status.drop(op.get_bind(), checkfirst=True)
    resolve_status.drop(op.get_bind(), checkfirst=True)
