"""Allow website-less inbound leads and link FaktOps requests to companies."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d9f4b7c21a60"
down_revision = "a71e3d28b6c4"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("companies", "url", existing_type=sa.Text(), nullable=True)
    op.alter_column("companies", "domain", existing_type=sa.String(255), nullable=True)
    op.create_check_constraint(
        "ck_companies_site_pair", "companies",
        "(url IS NULL AND domain IS NULL) OR (url IS NOT NULL AND domain IS NOT NULL)"
    )
    op.create_table(
        "faktops_leads",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("company_id", sa.Integer(), sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("sent", sa.DateTime(timezone=True)),
        sa.CheckConstraint("attempts >= 0", name="ck_faktops_leads_attempts"),
    )
    op.create_index("ix_faktops_leads_pending", "faktops_leads", ["next_attempt", "id"],
                    postgresql_where=sa.text("sent IS NULL"))


def downgrade():
    # Fail safely rather than delete inbound leads.
    if op.get_bind().execute(sa.text(
        "SELECT EXISTS(SELECT 1 FROM faktops_leads) OR EXISTS(SELECT 1 FROM companies WHERE url IS NULL)"
    )).scalar():
        raise RuntimeError("Export and reconcile inbound leads before downgrade")
    op.drop_table("faktops_leads")
    op.drop_constraint("ck_companies_site_pair", "companies", type_="check")
    op.alter_column("companies", "domain", existing_type=sa.String(255), nullable=False)
    op.alter_column("companies", "url", existing_type=sa.Text(), nullable=False)
