"""one outreach message per company

Два цикла worker'а могли одновременно создать черновик одной компании.
Удаляем лишние черновики (оставляем отправленное или самый ранний) и закрепляем правило
«одно письмо на компанию» уникальным индексом.

Revision ID: e6f8a0b2c3d5
Revises: d5e7f9a1b2c4
Create Date: 2026-10-03
"""
from alembic import op


revision = "e6f8a0b2c3d5"
down_revision = "d5e7f9a1b2c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DELETE FROM outreach_messages dup
        USING outreach_messages keep
        WHERE dup.company_id = keep.company_id
          AND dup.id <> keep.id
          AND dup.status = 'DRAFT'
          -- черновик уступает отправленному письму и более раннему черновику
          AND (keep.status <> 'DRAFT' OR keep.id < dup.id)
    """)
    op.drop_index("ix_outreach_messages_company_id", table_name="outreach_messages")
    op.create_index("ix_outreach_messages_company_id", "outreach_messages", ["company_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_outreach_messages_company_id", table_name="outreach_messages")
    op.create_index("ix_outreach_messages_company_id", "outreach_messages", ["company_id"])
