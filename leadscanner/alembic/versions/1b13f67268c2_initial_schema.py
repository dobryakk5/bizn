"""initial schema

Revision ID: 1b13f67268c2
Revises: 
Create Date: 2026-09-05 23:48:08.223256
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
revision: str = '1b13f67268c2'
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


# Один и тот же enum используется несколькими таблицами, поэтому в моделях
# стоит create_type=False, а PG-типы создаются здесь явно и один раз.
ENUMS: dict[str, tuple[str, ...]] = {
    "scan_status": ("PENDING", "RUNNING", "COMPLETED", "PARTIAL", "FAILED", "BLOCKED"),
    "lead_status": (
        "NEW", "REVIEWED", "GOOD_LEAD", "BAD_LEAD", "CONTACTED",
        "RESPONDED", "MEETING", "CLIENT", "REJECTED",
    ),
    "page_type": (
        "HOME", "CATALOG", "CATEGORY", "PRODUCT", "SERVICE",
        "CONTACTS", "FORM_PAGE", "OTHER",
    ),
    "form_type": (
        "CALLBACK", "REQUEST_QUOTE", "ORDER", "CONSULTATION",
        "CONTACT", "CALCULATOR", "UNKNOWN",
    ),
    "severity": ("INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"),
    "tracking_status": ("DETECTED", "NOT_DETECTED", "UNCERTAIN"),
    "attribution_risk": ("OK", "LOW_RISK", "MEDIUM_RISK", "HIGH_RISK", "UNKNOWN"),
    "catalog_size": ("SMALL", "MEDIUM", "LARGE"),
    "review_verdict": ("TRUE", "FALSE_POSITIVE", "UNCERTAIN"),
}


def upgrade() -> None:
    bind = op.get_bind()
    for name, values in ENUMS.items():
        postgresql.ENUM(*values, name=name).create(bind, checkfirst=True)

    op.create_table('companies',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('inn', sa.String(length=12), nullable=True),
    sa.Column('company_name', sa.Text(), nullable=False),
    sa.Column('industry', sa.String(length=100), nullable=True),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('domain', sa.String(length=255), nullable=False),
    sa.Column('company_value_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('digital_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('problem_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('lead_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('scan_status', postgresql.ENUM('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED', 'BLOCKED', name='scan_status', create_type=False), nullable=True),
    sa.Column('last_scan_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lead_status', postgresql.ENUM('NEW', 'REVIEWED', 'GOOD_LEAD', 'BAD_LEAD', 'CONTACTED', 'RESPONDED', 'MEETING', 'CLIENT', 'REJECTED', name='lead_status', create_type=False), server_default='NEW', nullable=False),
    sa.Column('internal_notes', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('domain')
    )
    op.create_index(op.f('ix_companies_industry'), 'companies', ['industry'], unique=False)
    op.create_index(op.f('ix_companies_inn'), 'companies', ['inn'], unique=False)
    op.create_index('ix_companies_lead_score', 'companies', [sa.literal_column('lead_score DESC')], unique=False)
    op.create_table('scan_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('company_id', sa.Integer(), nullable=False),
    sa.Column('status', postgresql.ENUM('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL', 'FAILED', 'BLOCKED', name='scan_status', create_type=False), nullable=False),
    sa.Column('queued_at', sa.DateTime(timezone=True), server_default='now()', nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('pages_discovered', sa.Integer(), nullable=False),
    sa.Column('pages_scanned', sa.Integer(), nullable=False),
    sa.Column('digital_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('problem_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('lead_score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('cms_name', sa.String(length=50), nullable=True),
    sa.Column('cms_confidence', sa.Float(), nullable=True),
    sa.Column('analytics', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('catalog_detected', sa.Boolean(), nullable=True),
    sa.Column('catalog_size', postgresql.ENUM('SMALL', 'MEDIUM', 'LARGE', name='catalog_size', create_type=False), nullable=True),
    sa.Column('estimated_products_count', sa.Integer(), nullable=True),
    sa.Column('phone_count', sa.Integer(), nullable=True),
    sa.Column('unique_phone_count', sa.Integer(), nullable=True),
    sa.Column('messengers', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('https_info', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('attribution_risk', postgresql.ENUM('OK', 'LOW_RISK', 'MEDIUM_RISK', 'HIGH_RISK', 'UNKNOWN', name='attribution_risk', create_type=False), nullable=True),
    sa.Column('attribution_detail', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('mobile_issues', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('scanner_version', sa.String(length=20), nullable=False),
    sa.Column('scoring_version', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scan_runs_company_id'), 'scan_runs', ['company_id'], unique=False)
    op.create_index('ix_scan_runs_status_id', 'scan_runs', ['status', 'id'], unique=False)
    op.create_table('scan_pages',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('scan_run_id', sa.Integer(), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('final_url', sa.Text(), nullable=True),
    sa.Column('http_status', sa.Integer(), nullable=True),
    sa.Column('title', sa.Text(), nullable=True),
    sa.Column('page_type', postgresql.ENUM('HOME', 'CATALOG', 'CATEGORY', 'PRODUCT', 'SERVICE', 'CONTACTS', 'FORM_PAGE', 'OTHER', name='page_type', create_type=False), nullable=False),
    sa.Column('depth', sa.Integer(), nullable=False),
    sa.Column('load_time_ms', sa.Integer(), nullable=True),
    sa.Column('dom_content_loaded_ms', sa.Integer(), nullable=True),
    sa.Column('load_event_ms', sa.Integer(), nullable=True),
    sa.Column('html_size', sa.Integer(), nullable=True),
    sa.Column('forms_count', sa.Integer(), nullable=False),
    sa.Column('phone_count', sa.Integer(), nullable=False),
    sa.Column('messenger_links', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('detected_analytics', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('detected_cms', sa.String(length=50), nullable=True),
    sa.Column('console_error_count', sa.Integer(), nullable=False),
    sa.Column('failed_request_count', sa.Integer(), nullable=False),
    sa.Column('screenshot_path', sa.Text(), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['scan_run_id'], ['scan_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scan_pages_scan_run_id'), 'scan_pages', ['scan_run_id'], unique=False)
    op.create_table('scan_console_logs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('scan_run_id', sa.Integer(), nullable=False),
    sa.Column('page_id', sa.Integer(), nullable=True),
    sa.Column('page_url', sa.Text(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('log_type', sa.String(length=30), nullable=False),
    sa.Column('severity', postgresql.ENUM('INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL', name='severity', create_type=False), nullable=False),
    sa.Column('location', sa.Text(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default='now()', nullable=False),
    sa.ForeignKeyConstraint(['page_id'], ['scan_pages.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_run_id'], ['scan_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scan_console_logs_scan_run_id'), 'scan_console_logs', ['scan_run_id'], unique=False)
    op.create_table('scan_forms',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('scan_run_id', sa.Integer(), nullable=False),
    sa.Column('page_id', sa.Integer(), nullable=False),
    sa.Column('page_url', sa.Text(), nullable=False),
    sa.Column('form_type', postgresql.ENUM('CALLBACK', 'REQUEST_QUOTE', 'ORDER', 'CONSULTATION', 'CONTACT', 'CALCULATOR', 'UNKNOWN', name='form_type', create_type=False), nullable=False),
    sa.Column('selector', sa.Text(), nullable=True),
    sa.Column('action', sa.Text(), nullable=True),
    sa.Column('method', sa.String(length=10), nullable=True),
    sa.Column('is_native_form', sa.Boolean(), nullable=False),
    sa.Column('fields', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('required_fields', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('submit_button_text', sa.Text(), nullable=True),
    sa.Column('has_phone', sa.Boolean(), nullable=False),
    sa.Column('has_email', sa.Boolean(), nullable=False),
    sa.Column('has_name', sa.Boolean(), nullable=False),
    sa.Column('inline_handlers', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('event_listeners', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('analytics_events', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('analytics_tracking_status', postgresql.ENUM('DETECTED', 'NOT_DETECTED', 'UNCERTAIN', name='tracking_status', create_type=False), nullable=True),
    sa.Column('hidden_attribution_fields', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.ForeignKeyConstraint(['page_id'], ['scan_pages.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_run_id'], ['scan_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scan_forms_page_id'), 'scan_forms', ['page_id'], unique=False)
    op.create_index(op.f('ix_scan_forms_scan_run_id'), 'scan_forms', ['scan_run_id'], unique=False)
    op.create_table('scan_issues',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('scan_run_id', sa.Integer(), nullable=False),
    sa.Column('page_id', sa.Integer(), nullable=True),
    sa.Column('issue_type', sa.String(length=60), nullable=False),
    sa.Column('severity', postgresql.ENUM('INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL', name='severity', create_type=False), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('score_points', sa.Float(), nullable=False),
    sa.ForeignKeyConstraint(['page_id'], ['scan_pages.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_run_id'], ['scan_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scan_issues_issue_type'), 'scan_issues', ['issue_type'], unique=False)
    op.create_index(op.f('ix_scan_issues_page_id'), 'scan_issues', ['page_id'], unique=False)
    op.create_index('ix_scan_issues_run_severity', 'scan_issues', ['scan_run_id', 'severity'], unique=False)
    op.create_index(op.f('ix_scan_issues_scan_run_id'), 'scan_issues', ['scan_run_id'], unique=False)
    op.create_table('scan_network_logs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('scan_run_id', sa.Integer(), nullable=False),
    sa.Column('page_id', sa.Integer(), nullable=True),
    sa.Column('page_url', sa.Text(), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('method', sa.String(length=10), nullable=False),
    sa.Column('resource_type', sa.String(length=30), nullable=True),
    sa.Column('status', sa.Integer(), nullable=True),
    sa.Column('failed', sa.Boolean(), nullable=False),
    sa.Column('failure_reason', sa.Text(), nullable=True),
    sa.Column('is_third_party', sa.Boolean(), nullable=False),
    sa.Column('severity', postgresql.ENUM('INFO', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL', name='severity', create_type=False), nullable=False),
    sa.ForeignKeyConstraint(['page_id'], ['scan_pages.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_run_id'], ['scan_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_scan_network_logs_scan_run_id'), 'scan_network_logs', ['scan_run_id'], unique=False)
    op.create_table('lead_reviews',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('company_id', sa.Integer(), nullable=False),
    sa.Column('scan_issue_id', sa.Integer(), nullable=False),
    sa.Column('verdict', postgresql.ENUM('TRUE', 'FALSE_POSITIVE', 'UNCERTAIN', name='review_verdict', create_type=False), nullable=False),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), server_default='now()', nullable=False),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['scan_issue_id'], ['scan_issues.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('scan_issue_id', name='uq_lead_reviews_issue')
    )
    op.create_index(op.f('ix_lead_reviews_company_id'), 'lead_reviews', ['company_id'], unique=False)
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(op.f('ix_lead_reviews_company_id'), table_name='lead_reviews')
    op.drop_table('lead_reviews')
    op.drop_index(op.f('ix_scan_network_logs_scan_run_id'), table_name='scan_network_logs')
    op.drop_table('scan_network_logs')
    op.drop_index(op.f('ix_scan_issues_scan_run_id'), table_name='scan_issues')
    op.drop_index('ix_scan_issues_run_severity', table_name='scan_issues')
    op.drop_index(op.f('ix_scan_issues_page_id'), table_name='scan_issues')
    op.drop_index(op.f('ix_scan_issues_issue_type'), table_name='scan_issues')
    op.drop_table('scan_issues')
    op.drop_index(op.f('ix_scan_forms_scan_run_id'), table_name='scan_forms')
    op.drop_index(op.f('ix_scan_forms_page_id'), table_name='scan_forms')
    op.drop_table('scan_forms')
    op.drop_index(op.f('ix_scan_console_logs_scan_run_id'), table_name='scan_console_logs')
    op.drop_table('scan_console_logs')
    op.drop_index(op.f('ix_scan_pages_scan_run_id'), table_name='scan_pages')
    op.drop_table('scan_pages')
    op.drop_index('ix_scan_runs_status_id', table_name='scan_runs')
    op.drop_index(op.f('ix_scan_runs_company_id'), table_name='scan_runs')
    op.drop_table('scan_runs')
    op.drop_index('ix_companies_lead_score', table_name='companies')
    op.drop_index(op.f('ix_companies_inn'), table_name='companies')
    op.drop_index(op.f('ix_companies_industry'), table_name='companies')
    op.drop_table('companies')
    

    bind = op.get_bind()
    for name in ENUMS:
        postgresql.ENUM(name=name).drop(bind, checkfirst=True)
