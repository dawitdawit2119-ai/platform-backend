"""Document verification: verification records and per-type rule settings

Revision ID: 6f4a3d0b8e75
Revises: 5e3f2c9a7d64
Create Date: 2026-11-02 12:00:00

Generated from the models (no database was available to autogenerate against).
After upgrading, run the `verification_backfill` job once.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '6f4a3d0b8e75'
down_revision: Union[str, Sequence[str], None] = '5e3f2c9a7d64'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('document_verification',
    sa.Column('subject_type', sa.Enum('org_document', 'ship_document', 'manual_payment', name='verificationsubjecttypeenum', native_enum=False, length=30), nullable=False),
    sa.Column('subject_id', sa.BigInteger(), nullable=False),
    sa.Column('doc_type', sa.String(length=50), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.Column('uploaded_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('status', sa.Enum('pending_review', 'auto_approved', 'approved', 'rejected', 'superseded', name='verificationstatusenum', native_enum=False, length=30), server_default='pending_review', nullable=False),
    sa.Column('declared_fields', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('confirmed_fields', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('extracted_fields', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('extraction_provider', sa.String(length=50), server_default='none', nullable=False),
    sa.Column('checks', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('risk_level', sa.Enum('low', 'medium', 'high', name='risklevelenum', native_enum=False, length=10), nullable=True),
    sa.Column('file_sha256', sa.String(length=64), nullable=True),
    sa.Column('proposed_decision', sa.Enum('auto_approve', 'review', name='proposeddecisionenum', native_enum=False, length=20), nullable=True),
    sa.Column('proposal_reasons', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('rule_mode_at_decision', sa.Enum('shadow', 'auto', 'off', name='rulemodeenum', native_enum=False, length=10), nullable=True),
    sa.Column('spot_check', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('assigned_to_user_id', sa.BigInteger(), nullable=True),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decided_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decision_source', sa.Enum('rule', 'human', name='decisionsourceenum', native_enum=False, length=10), nullable=True),
    sa.Column('rejection_reason_code', sa.String(length=50), nullable=True),
    sa.Column('decision_note', sa.String(length=1000), nullable=True),
    sa.Column('checks_ran_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['assigned_to_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['decided_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['uploaded_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_document_verification_assigned_to_user_id', 'document_verification', ['assigned_to_user_id'], unique=False)
    op.create_index('ix_document_verification_decided_at', 'document_verification', ['decided_at'], unique=False)
    op.create_index('ix_document_verification_doc_type_status', 'document_verification', ['doc_type', 'status'], unique=False)
    op.create_index('ix_document_verification_file_sha256', 'document_verification', ['file_sha256'], unique=False)
    op.create_index('ix_document_verification_organization_id', 'document_verification', ['organization_id'], unique=False)
    op.create_index('ix_document_verification_status_due_at', 'document_verification', ['status', 'due_at'], unique=False)
    op.create_index('ix_document_verification_subject', 'document_verification', ['subject_type', 'subject_id'], unique=False)
    op.create_index('uq_document_verification_active_subject', 'document_verification', ['subject_type', 'subject_id'], unique=True, postgresql_where=sa.text("status <> 'superseded' AND deleted = false"))
    op.create_table('verification_setting',
    sa.Column('doc_type', sa.String(length=50), nullable=False),
    sa.Column('mode', sa.Enum('shadow', 'auto', 'off', name='rulemodeenum', native_enum=False, length=10), server_default='shadow', nullable=False),
    sa.Column('spot_check_rate', sa.Numeric(precision=5, scale=4), server_default=sa.text('0.10'), nullable=False),
    sa.Column('min_completed_shipments', sa.Integer(), server_default=sa.text('3'), nullable=False),
    sa.Column('sla_hours', sa.Integer(), server_default=sa.text('24'), nullable=False),
    sa.Column('updated_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['updated_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('doc_type')
    )


def downgrade() -> None:
    # Dropping a table also drops its indexes
    op.drop_table('verification_setting')
    op.drop_table('document_verification')
