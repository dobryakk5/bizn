"""Store detected phone numbers in company cards."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f0a4bc2d91e7"
down_revision = "e6f8a0b2c3d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("phone_numbers", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("companies", "phone_numbers")
