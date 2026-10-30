"""Marketplace features: pricing/matching, finance, tracking, customs/compliance,
notifications/ratings, auth hardening

Revision ID: 3c1f0a7e9b42
Revises: 2b2fa491498f
Create Date: 2026-10-30 12:00:00

Generated from the models (no database was available to autogenerate against).
Review before running; apply to a *_test database first.
"""
from typing import Sequence, Union

from alembic import op
import geoalchemy2
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '3c1f0a7e9b42'
down_revision: Union[str, Sequence[str], None] = '2b2fa491498f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('auth_attempt',
    sa.Column('action', sa.String(length=50), nullable=False),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('identifier', sa.String(length=255), nullable=True),
    sa.Column('success', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_auth_attempt_action_identifier_created', 'auth_attempt', ['action', 'identifier', 'created_at'], unique=False)
    op.create_index('ix_auth_attempt_action_ip_created', 'auth_attempt', ['action', 'ip', 'created_at'], unique=False)
    op.create_table('auth_login_throttle',
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('failed_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_failed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_auth_login_throttle_email'), 'auth_login_throttle', ['email'], unique=True)
    op.create_table('insurance_product',
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('insurer_name', sa.String(length=255), nullable=False),
    sa.Column('rate_percent', sa.Numeric(precision=7, scale=4), nullable=False),
    sa.Column('min_premium', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('max_declared_value', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('description', sa.String(length=1000), nullable=True),
    sa.Column('terms_url', sa.String(length=500), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('notification_log',
    sa.Column('event', sa.String(length=64), nullable=False),
    sa.Column('idempotency_key', sa.String(length=64), nullable=False),
    sa.Column('channel', sa.Enum('SMS', 'TELEGRAM', 'EMAIL', name='notificationchannelenum', native_enum=False, length=20), nullable=False),
    sa.Column('recipient_type', sa.String(length=20), nullable=False),
    sa.Column('recipient_id', sa.BigInteger(), nullable=True),
    sa.Column('recipient_masked', sa.String(length=100), nullable=True),
    sa.Column('language', sa.String(length=5), nullable=True),
    sa.Column('status', sa.Enum('PENDING', 'SENT', 'FAILED', 'SKIPPED', name='notificationstatusenum', native_enum=False, length=20), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=True),
    sa.Column('provider_message_id', sa.String(length=128), nullable=True),
    sa.Column('error', sa.String(length=500), nullable=True),
    sa.Column('attempt_count', sa.Integer(), nullable=False),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('idempotency_key', 'channel', name='uq_notification_log_key_channel')
    )
    op.create_index(op.f('ix_notification_log_event'), 'notification_log', ['event'], unique=False)
    op.create_index(op.f('ix_notification_log_idempotency_key'), 'notification_log', ['idempotency_key'], unique=False)
    op.create_index('ix_notification_log_recipient', 'notification_log', ['recipient_type', 'recipient_id'], unique=False)
    op.create_table('contract_rate',
    sa.Column('shipper_id', sa.BigInteger(), nullable=False),
    sa.Column('transporter_id', sa.BigInteger(), nullable=True),
    sa.Column('origin', sa.Enum('ADDIS_ABABA', 'ADAMA', 'DUKEM', 'BISHOFTU', 'HAWASSA', 'SHASHEMENE', 'DJIBOUTI', 'DEBRE_ZEIT', 'DJIBOUTI_PORT', name='locationenum', native_enum=False, length=100), nullable=False),
    sa.Column('destination', sa.Enum('ADDIS_ABABA', 'ADAMA', 'DUKEM', 'BISHOFTU', 'HAWASSA', 'SHASHEMENE', 'DJIBOUTI', 'DEBRE_ZEIT', 'DJIBOUTI_PORT', name='locationenum', native_enum=False, length=100), nullable=False),
    sa.Column('container_size', sa.Enum('TWENTY_FEET', 'FORTY_FEET', name='containersizeenum', native_enum=False, length=50), nullable=False),
    sa.Column('price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('price_unit', sa.Enum('PER_LOAD', 'PER_CONTAINER', name='contractpriceunitenum', native_enum=False, length=50), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('valid_from', sa.DateTime(timezone=True), nullable=False),
    sa.Column('valid_to', sa.DateTime(timezone=True), nullable=True),
    sa.Column('monthly_volume_commitment', sa.Integer(), nullable=True),
    sa.Column('status', sa.Enum('DRAFT', 'ACTIVE', 'INACTIVE', 'EXPIRED', name='contractratestatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('notes', sa.String(length=1000), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['shipper_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['transporter_id'], ['organization.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_contract_rate_lookup', 'contract_rate', ['shipper_id', 'origin', 'destination', 'container_size', 'status'], unique=False)
    op.create_index(op.f('ix_contract_rate_shipper_id'), 'contract_rate', ['shipper_id'], unique=False)
    op.create_index(op.f('ix_contract_rate_transporter_id'), 'contract_rate', ['transporter_id'], unique=False)
    op.create_table('geofence',
    sa.Column('code', sa.String(length=64), nullable=True),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('type', sa.Enum('PORT', 'BORDER', 'DRY_PORT', 'WAREHOUSE', 'CHECKPOINT', 'CUSTOM', name='geofencetypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('area', geoalchemy2.types.Geometry(geometry_type='POLYGON', srid=4326, dimension=2, from_text='ST_GeomFromEWKT', name='geometry'), nullable=True),
    sa.Column('center', geoalchemy2.types.Geometry(geometry_type='POINT', srid=4326, dimension=2, from_text='ST_GeomFromEWKT', name='geometry', nullable=False), nullable=False),
    sa.Column('latitude', sa.DOUBLE_PRECISION(), nullable=False),
    sa.Column('longitude', sa.DOUBLE_PRECISION(), nullable=False),
    sa.Column('radius_m', sa.Integer(), nullable=True),
    sa.Column('organization_id', sa.BigInteger(), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('is_approximate', sa.Boolean(), nullable=False),
    sa.Column('notes', sa.String(length=500), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code')
    )
    op.create_index(op.f('ix_geofence_organization_id'), 'geofence', ['organization_id'], unique=False)
    op.create_table('shipper_credit_terms',
    sa.Column('credit_days', sa.Integer(), nullable=False),
    sa.Column('credit_limit', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('billing_cycle', sa.Enum('PER_SHIP', 'MONTHLY', name='billingcycleenum', native_enum=False, length=50), nullable=False),
    sa.Column('notes', sa.String(length=500), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('organization_id', name='uq_shipper_credit_terms_org')
    )
    op.create_table('auth_refresh_token',
    sa.Column('jti', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('family_id', sa.String(length=64), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_reason', sa.String(length=50), nullable=True),
    sa.Column('replaced_by', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_auth_refresh_token_family_id'), 'auth_refresh_token', ['family_id'], unique=False)
    op.create_index(op.f('ix_auth_refresh_token_jti'), 'auth_refresh_token', ['jti'], unique=True)
    op.create_index(op.f('ix_auth_refresh_token_user_id'), 'auth_refresh_token', ['user_id'], unique=False)
    op.create_table('contact_preference',
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('driver_id', sa.BigInteger(), nullable=True),
    sa.Column('organization_id', sa.BigInteger(), nullable=True),
    sa.Column('phone', sa.String(length=20), nullable=True),
    sa.Column('telegram_chat_id', sa.String(length=64), nullable=True),
    sa.Column('language', sa.Enum('AMHARIC', 'ENGLISH', name='notificationlanguageenum', native_enum=False, length=20), nullable=False),
    sa.Column('sms_enabled', sa.Boolean(), nullable=False),
    sa.Column('telegram_enabled', sa.Boolean(), nullable=False),
    sa.Column('email_enabled', sa.Boolean(), nullable=False),
    sa.Column('quiet_hours_start', sa.SmallInteger(), nullable=True),
    sa.Column('quiet_hours_end', sa.SmallInteger(), nullable=True),
    sa.Column('updated_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('num_nonnulls(user_id, driver_id, organization_id) = 1', name='ck_contact_preference_single_owner'),
    sa.CheckConstraint('quiet_hours_end IS NULL OR (quiet_hours_end BETWEEN 0 AND 23)', name='ck_contact_preference_quiet_end'),
    sa.CheckConstraint('quiet_hours_start IS NULL OR (quiet_hours_start BETWEEN 0 AND 23)', name='ck_contact_preference_quiet_start'),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['updated_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('driver_id'),
    sa.UniqueConstraint('organization_id'),
    sa.UniqueConstraint('user_id')
    )
    op.create_index(op.f('ix_contact_preference_telegram_chat_id'), 'contact_preference', ['telegram_chat_id'], unique=False)
    op.create_table('customs_declaration',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('clearing_agent_id', sa.BigInteger(), nullable=True),
    sa.Column('declaration_number', sa.String(length=100), nullable=True),
    sa.Column('customs_office', sa.Enum('MODJO', 'KALITY', 'DIRE_DAWA', 'SEMERA', 'GALAFI', 'BOLE', 'OTHER', name='customsofficeenum', native_enum=False, length=50), nullable=False),
    sa.Column('status', sa.Enum('NOT_STARTED', 'DOCUMENTS_SUBMITTED', 'UNDER_ASSESSMENT', 'DUTY_ASSESSED', 'DUTY_PAID', 'INSPECTION', 'RELEASED', 'HELD', name='customsstatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('duty_amount', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('duty_currency', sa.String(length=3), nullable=False),
    sa.Column('status_changed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('released_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['clearing_agent_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_customs_declaration_clearing_agent_id'), 'customs_declaration', ['clearing_agent_id'], unique=False)
    op.create_index(op.f('ix_customs_declaration_declaration_number'), 'customs_declaration', ['declaration_number'], unique=False)
    op.create_index(op.f('ix_customs_declaration_ship_id'), 'customs_declaration', ['ship_id'], unique=False)
    op.create_table('payout',
    sa.Column('reference', sa.String(length=40), nullable=True),
    sa.Column('batch_reference', sa.String(length=40), nullable=True),
    sa.Column('purpose', sa.Enum('SETTLEMENT', 'FUEL_ADVANCE', name='payoutpurposeenum', native_enum=False, length=50), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('method', sa.Enum('BANK_TRANSFER', 'TELEBIRR', 'CBE_BIRR', 'CASH', 'MOCK', name='payoutmethodenum', native_enum=False, length=50), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('provider_reference', sa.String(length=255), nullable=True),
    sa.Column('destination', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('status', sa.Enum('PENDING', 'SENT', 'FAILED', name='payoutstatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('failure_reason', sa.String(length=500), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('confirmed_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('covered_payable_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('fuel_advance_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['confirmed_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('reference')
    )
    op.create_index(op.f('ix_payout_batch_reference'), 'payout', ['batch_reference'], unique=False)
    op.create_index(op.f('ix_payout_status'), 'payout', ['status'], unique=False)
    op.create_table('quote_acceptance',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('quote_reference', sa.String(length=40), nullable=False),
    sa.Column('accepted_by_user_id', sa.BigInteger(), nullable=False),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ip_address', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.String(length=512), nullable=True),
    sa.Column('document_hash', sa.String(length=64), nullable=False),
    sa.Column('terms_version', sa.String(length=40), nullable=False),
    sa.Column('accepted_ship_item_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('quoted_total', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('accepted_total', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('quote_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['accepted_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_quote_acceptance_ship_id'), 'quote_acceptance', ['ship_id'], unique=False)
    op.create_table('ship_clearing_agent',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('clearing_agent_id', sa.BigInteger(), nullable=False),
    sa.Column('assigned_by', sa.BigInteger(), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('unassigned_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('unassigned_by', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['assigned_by'], ['user.id'], ),
    sa.ForeignKeyConstraint(['clearing_agent_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['unassigned_by'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ship_clearing_agent_clearing_agent_id'), 'ship_clearing_agent', ['clearing_agent_id'], unique=False)
    op.create_index(op.f('ix_ship_clearing_agent_ship_id'), 'ship_clearing_agent', ['ship_id'], unique=False)
    op.create_index('uq_ship_clearing_agent_active', 'ship_clearing_agent', ['ship_id'], unique=True, postgresql_where=sa.text('active AND NOT deleted'))
    op.create_table('ship_insurance',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('product_id', sa.BigInteger(), nullable=False),
    sa.Column('declared_value', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('rate_percent', sa.Numeric(precision=7, scale=4), nullable=False),
    sa.Column('premium', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('status', sa.Enum('QUOTED', 'ACTIVE', 'CLAIMED', 'CANCELLED', name='shipinsurancestatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('policy_number', sa.String(length=100), nullable=True),
    sa.Column('activated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['product_id'], ['insurance_product.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_ship_insurance_ship_id'), 'ship_insurance', ['ship_id'], unique=False)
    op.create_index(op.f('ix_ship_insurance_status'), 'ship_insurance', ['status'], unique=False)
    op.create_table('shipper_invoice',
    sa.Column('invoice_number', sa.String(length=40), nullable=True),
    sa.Column('billing_cycle', sa.Enum('PER_SHIP', 'MONTHLY', name='billingcycleenum', native_enum=False, length=50), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=True),
    sa.Column('period_start', sa.Date(), nullable=True),
    sa.Column('period_end', sa.Date(), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('subtotal', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('vat', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('status', sa.Enum('DRAFT', 'ISSUED', 'PAID', 'OVERDUE', name='shipperinvoicestatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('credit_days', sa.Integer(), nullable=False),
    sa.Column('issued_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('due_date', sa.Date(), nullable=True),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('overdue_notified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reference', sa.String(length=255), nullable=True),
    sa.Column('notes', sa.String(length=500), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('invoice_number')
    )
    op.create_index(op.f('ix_shipper_invoice_due_date'), 'shipper_invoice', ['due_date'], unique=False)
    op.create_index(op.f('ix_shipper_invoice_ship_id'), 'shipper_invoice', ['ship_id'], unique=False)
    op.create_index(op.f('ix_shipper_invoice_status'), 'shipper_invoice', ['status'], unique=False)
    op.create_table('telegram_link_code',
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('driver_id', sa.BigInteger(), nullable=True),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('used_chat_id', sa.String(length=64), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('num_nonnulls(user_id, driver_id) = 1', name='ck_telegram_link_code_single_target'),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code_hash')
    )
    op.create_table('tracking_share',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('shared_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('automatic', sa.Boolean(), nullable=False),
    sa.Column('extra_phone_count', sa.Integer(), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['shared_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_tracking_share_ship_created', 'tracking_share', ['ship_id', 'created_at'], unique=False)
    op.create_table('container_free_time',
    sa.Column('container_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=True),
    sa.Column('shipping_line', sa.String(length=100), nullable=True),
    sa.Column('discharge_date', sa.DateTime(timezone=True), nullable=False),
    sa.Column('port_free_days', sa.Integer(), nullable=False),
    sa.Column('detention_free_days', sa.Integer(), nullable=False),
    sa.Column('port_rate_tiers', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('detention_rate_tiers', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('gate_out_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('empty_returned_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_warning_on', sa.Date(), nullable=True),
    sa.Column('last_warning_kind', sa.String(length=50), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['container_id'], ['container.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('container_id')
    )
    op.create_index(op.f('ix_container_free_time_ship_id'), 'container_free_time', ['ship_id'], unique=False)
    op.create_table('customs_document',
    sa.Column('declaration_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('document_type', sa.Enum('DECLARATION', 'RELEASE_ORDER', 'DUTY_ASSESSMENT', 'DUTY_RECEIPT', 'INSPECTION_REPORT', 'OTHER', name='customsdocumenttypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('file_path', sa.String(length=500), nullable=False),
    sa.Column('file_ext', sa.String(length=10), nullable=False),
    sa.Column('original_filename', sa.String(length=255), nullable=True),
    sa.Column('uploaded_by', sa.BigInteger(), nullable=True),
    sa.Column('uploaded_by_organization_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['declaration_id'], ['customs_declaration.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['uploaded_by'], ['user.id'], ),
    sa.ForeignKeyConstraint(['uploaded_by_organization_id'], ['organization.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_customs_document_declaration_id'), 'customs_document', ['declaration_id'], unique=False)
    op.create_index(op.f('ix_customs_document_ship_id'), 'customs_document', ['ship_id'], unique=False)
    op.create_table('customs_status_event',
    sa.Column('declaration_id', sa.BigInteger(), nullable=False),
    sa.Column('from_status', sa.Enum('NOT_STARTED', 'DOCUMENTS_SUBMITTED', 'UNDER_ASSESSMENT', 'DUTY_ASSESSED', 'DUTY_PAID', 'INSPECTION', 'RELEASED', 'HELD', name='customsstatusenum', native_enum=False, length=50), nullable=True),
    sa.Column('to_status', sa.Enum('NOT_STARTED', 'DOCUMENTS_SUBMITTED', 'UNDER_ASSESSMENT', 'DUTY_ASSESSED', 'DUTY_PAID', 'INSPECTION', 'RELEASED', 'HELD', name='customsstatusenum', native_enum=False, length=50), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('actor_user_id', sa.BigInteger(), nullable=True),
    sa.Column('actor_organization_id', sa.BigInteger(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['actor_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['actor_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['declaration_id'], ['customs_declaration.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_customs_status_event_declaration_id'), 'customs_status_event', ['declaration_id'], unique=False)
    op.create_table('compliance_item',
    sa.Column('entity_type', sa.Enum('TRUCK', 'DRIVER', 'ORGANIZATION', 'GPS_DEVICE', name='complianceentitytypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('entity_id', sa.BigInteger(), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.Column('item_type', sa.Enum('LIBRE', 'INSURANCE', 'ANNUAL_INSPECTION', 'DRIVER_LICENSE', 'TRADE_LICENCE', 'GPS_SUBSCRIPTION', 'OTHER', name='complianceitemtypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=True),
    sa.Column('reference_number', sa.String(length=100), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('document_id', sa.BigInteger(), nullable=True),
    sa.Column('source', sa.Enum('MANUAL', 'DOCUMENT', 'GPS_DEVICE', name='complianceitemsourceenum', native_enum=False, length=50), nullable=False),
    sa.Column('source_ref', sa.String(length=100), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('last_reminded_at', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['document_id'], ['document.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('source_ref')
    )
    op.create_index('ix_compliance_item_entity', 'compliance_item', ['entity_type', 'entity_id'], unique=False)
    op.create_index('ix_compliance_item_org_expires', 'compliance_item', ['organization_id', 'expires_at'], unique=False)
    op.create_table('driver_trip_score',
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('driver_id', sa.BigInteger(), nullable=False),
    sa.Column('truck_id', sa.BigInteger(), nullable=True),
    sa.Column('transporter_id', sa.BigInteger(), nullable=False),
    sa.Column('trip_started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('trip_ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('total_km', sa.Float(), nullable=False),
    sa.Column('on_time', sa.Boolean(), nullable=True),
    sa.Column('metrics', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('score', sa.Float(), nullable=False),
    sa.Column('computed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['transporter_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['truck_id'], ['truck.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ship_item_id')
    )
    op.create_index('ix_driver_trip_score_driver_computed', 'driver_trip_score', ['driver_id', 'computed_at'], unique=False)
    op.create_index('ix_driver_trip_score_transporter', 'driver_trip_score', ['transporter_id'], unique=False)
    op.create_table('load_offer',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('transporter_id', sa.BigInteger(), nullable=False),
    sa.Column('group_key', sa.String(length=36), nullable=False),
    sa.Column('round', sa.Integer(), nullable=False),
    sa.Column('rank', sa.Integer(), nullable=False),
    sa.Column('score', sa.Numeric(precision=8, scale=4), nullable=True),
    sa.Column('offered_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('returning_price', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('price_source', sa.Enum('QUOTE', 'CONTRACT', name='loadofferpricesourceenum', native_enum=False, length=50), nullable=False),
    sa.Column('contract_rate_id', sa.BigInteger(), nullable=True),
    sa.Column('status', sa.Enum('OFFERED', 'ACCEPTED', 'DECLINED', 'EXPIRED', 'CANCELLED', name='loadofferstatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decline_reason', sa.String(length=500), nullable=True),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=True),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('ranking_details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['contract_rate_id'], ['contract_rate.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['transporter_id'], ['organization.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_load_offer_group_key'), 'load_offer', ['group_key'], unique=False)
    op.create_index(op.f('ix_load_offer_ship_id'), 'load_offer', ['ship_id'], unique=False)
    op.create_index('ix_load_offer_status_expires', 'load_offer', ['status', 'expires_at'], unique=False)
    op.create_index('ix_load_offer_transporter_status', 'load_offer', ['transporter_id', 'status'], unique=False)
    op.create_table('rating',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('rater_organization_id', sa.BigInteger(), nullable=False),
    sa.Column('ratee_organization_id', sa.BigInteger(), nullable=False),
    sa.Column('rater_user_id', sa.BigInteger(), nullable=True),
    sa.Column('rater_role', sa.Enum('SHIPPER', 'TRANSPORTER', name='raterroleenum', native_enum=False, length=20), nullable=False),
    sa.Column('stars', sa.SmallInteger(), nullable=False),
    sa.Column('tags', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('comment', sa.String(length=1000), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('stars BETWEEN 1 AND 5', name='ck_rating_stars_range'),
    sa.ForeignKeyConstraint(['ratee_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['rater_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['rater_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ship_item_id', 'rater_organization_id', name='uq_rating_item_rater_org')
    )
    op.create_index('ix_rating_ratee', 'rating', ['ratee_organization_id'], unique=False)
    op.create_table('ship_item_eta',
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('eta', sa.DateTime(timezone=True), nullable=False),
    sa.Column('computed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('method', sa.Enum('HISTORICAL', 'RECENT_SPEED', 'DEFAULT_SPEED', name='etamethodenum', native_enum=False, length=50), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('remaining_km', sa.Float(), nullable=True),
    sa.Column('speed_kmh', sa.Float(), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ship_item_id')
    )
    op.create_index(op.f('ix_ship_item_eta_ship_id'), 'ship_item_eta', ['ship_id'], unique=False)
    op.create_table('shipment_milestone',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('truck_id', sa.BigInteger(), nullable=True),
    sa.Column('geofence_id', sa.BigInteger(), nullable=True),
    sa.Column('type', sa.Enum('ENTERED', 'EXITED', 'PICKED_UP', 'DELIVERED', 'CUSTOMS_CLEARED', 'CUSTOMS_HOLD', 'GATE_OUT', 'MANUAL', name='milestonetypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('source', sa.Enum('GPS', 'MANUAL', 'SYSTEM', name='milestonesourceenum', native_enum=False, length=20), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('latitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('longitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('location_log_id', sa.BigInteger(), nullable=True),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['user.id'], ),
    sa.ForeignKeyConstraint(['geofence_id'], ['geofence.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['truck_id'], ['truck.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ship_item_id', 'type', 'geofence_id', 'occurred_at', name='uq_shipment_milestone_event')
    )
    op.create_index('ix_shipment_milestone_item_occurred', 'shipment_milestone', ['ship_item_id', 'occurred_at'], unique=False)
    op.create_index('ix_shipment_milestone_ship_occurred', 'shipment_milestone', ['ship_id', 'occurred_at'], unique=False)
    op.create_table('shipper_invoice_line',
    sa.Column('invoice_id', sa.BigInteger(), nullable=False),
    sa.Column('line_type', sa.Enum('FREIGHT', 'RETURNING_FEE', 'INSURANCE', name='invoicelinetypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=True),
    sa.Column('ship_insurance_id', sa.BigInteger(), nullable=True),
    sa.Column('description', sa.String(length=255), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('vat', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['invoice_id'], ['shipper_invoice.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_insurance_id'], ['ship_insurance.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('line_type', 'ship_insurance_id', name='uq_invoice_line_type_insurance'),
    sa.UniqueConstraint('line_type', 'ship_item_id', name='uq_invoice_line_type_ship_item')
    )
    op.create_index(op.f('ix_shipper_invoice_line_invoice_id'), 'shipper_invoice_line', ['invoice_id'], unique=False)
    op.create_table('telegram_upload',
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('telegram_file_id', sa.String(length=255), nullable=False),
    sa.Column('telegram_file_unique_id', sa.String(length=128), nullable=True),
    sa.Column('file_kind', sa.String(length=20), nullable=False),
    sa.Column('mime_type', sa.String(length=100), nullable=True),
    sa.Column('caption', sa.String(length=1024), nullable=True),
    sa.Column('chat_id', sa.String(length=64), nullable=False),
    sa.Column('telegram_message_id', sa.BigInteger(), nullable=True),
    sa.Column('from_user_id', sa.BigInteger(), nullable=True),
    sa.Column('from_driver_id', sa.BigInteger(), nullable=True),
    sa.Column('status', sa.Enum('PENDING', 'CONFIRMED', 'REJECTED', name='telegramuploadstatusenum', native_enum=False, length=20), nullable=False),
    sa.Column('reviewed_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('review_note', sa.String(length=500), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['from_driver_id'], ['driver.id'], ),
    sa.ForeignKeyConstraint(['from_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['reviewed_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_telegram_upload_ship_item_id'), 'telegram_upload', ['ship_item_id'], unique=False)
    op.create_table('transporter_payable',
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('gross_freight', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('returning_fee', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('gross_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('commission_rate', sa.Numeric(precision=6, scale=4), nullable=False),
    sa.Column('commission_vat_rate', sa.Numeric(precision=6, scale=4), nullable=False),
    sa.Column('commission_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('commission_vat', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('commission_prepaid', sa.Boolean(), nullable=False),
    sa.Column('commission_payment_id', sa.BigInteger(), nullable=True),
    sa.Column('commission_deducted', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('fuel_advance_deducted', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('net_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'APPROVED', 'PAID', 'ON_HOLD', name='payablestatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('approved_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('hold_reason', sa.String(length=500), nullable=True),
    sa.Column('sla_breached_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('payout_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['approved_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['commission_payment_id'], ['payment.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['payout_id'], ['payout.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ship_item_id')
    )
    op.create_index(op.f('ix_transporter_payable_due_at'), 'transporter_payable', ['due_at'], unique=False)
    op.create_index(op.f('ix_transporter_payable_payout_id'), 'transporter_payable', ['payout_id'], unique=False)
    op.create_index(op.f('ix_transporter_payable_ship_id'), 'transporter_payable', ['ship_id'], unique=False)
    op.create_index(op.f('ix_transporter_payable_status'), 'transporter_payable', ['status'], unique=False)
    op.create_table('truck_alert',
    sa.Column('truck_id', sa.BigInteger(), nullable=True),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=True),
    sa.Column('ship_id', sa.BigInteger(), nullable=True),
    sa.Column('transporter_id', sa.BigInteger(), nullable=True),
    sa.Column('driver_id', sa.BigInteger(), nullable=True),
    sa.Column('type', sa.Enum('ROUTE_DEVIATION', 'UNUSUAL_STOP', 'NIGHT_STOP', 'LATE', name='truckalerttypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('severity', sa.Enum('LOW', 'MEDIUM', 'HIGH', 'CRITICAL', name='alertseverityenum', native_enum=False, length=20), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('latitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('longitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('acknowledged_by', sa.BigInteger(), nullable=True),
    sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('acknowledgement_note', sa.String(length=500), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['acknowledged_by'], ['user.id'], ),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['transporter_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['truck_id'], ['truck.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_truck_alert_item_type_started', 'truck_alert', ['ship_item_id', 'type', 'started_at'], unique=False)
    op.create_index('ix_truck_alert_open', 'truck_alert', ['resolved_at'], unique=False, postgresql_where=sa.text('resolved_at IS NULL'))
    op.create_index('ix_truck_alert_transporter_started', 'truck_alert', ['transporter_id', 'started_at'], unique=False)
    op.create_index(op.f('ix_truck_alert_truck_id'), 'truck_alert', ['truck_id'], unique=False)
    op.create_table('truck_tracking_state',
    sa.Column('truck_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=True),
    sa.Column('last_location_log_id', sa.BigInteger(), nullable=False),
    sa.Column('last_gps_time', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_latitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('last_longitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('current_geofence_id', sa.BigInteger(), nullable=True),
    sa.Column('geofence_entered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('outside_count', sa.Integer(), nullable=False),
    sa.Column('outside_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('outside_latitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('outside_longitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('stationary_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('stationary_latitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('stationary_longitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('stationary_in_geofence', sa.Boolean(), nullable=False),
    sa.Column('off_corridor_count', sa.Integer(), nullable=False),
    sa.Column('off_corridor_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['current_geofence_id'], ['geofence.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['truck_id'], ['truck.id'], ),
    sa.PrimaryKeyConstraint('truck_id')
    )
    op.create_table('fuel_advance',
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('requested_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('approved_amount', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('max_allowed', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('status', sa.Enum('REQUESTED', 'APPROVED', 'REJECTED', 'DISBURSED', 'SETTLED', name='fueladvancestatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('requested_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('reviewed_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('rejection_reason', sa.String(length=500), nullable=True),
    sa.Column('disbursement_method', sa.Enum('BANK_TRANSFER', 'TELEBIRR', 'CBE_BIRR', 'CASH', 'MOCK', name='payoutmethodenum', native_enum=False, length=50), nullable=True),
    sa.Column('payout_id', sa.BigInteger(), nullable=True),
    sa.Column('disbursed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('payable_id', sa.BigInteger(), nullable=True),
    sa.Column('settled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['payable_id'], ['transporter_payable.id'], ),
    sa.ForeignKeyConstraint(['requested_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['reviewed_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_fuel_advance_payable_id'), 'fuel_advance', ['payable_id'], unique=False)
    op.create_index(op.f('ix_fuel_advance_ship_item_id'), 'fuel_advance', ['ship_item_id'], unique=False)
    op.create_index(op.f('ix_fuel_advance_status'), 'fuel_advance', ['status'], unique=False)
    op.create_table('load_offer_container',
    sa.Column('load_offer_id', sa.BigInteger(), nullable=False),
    sa.Column('container_id', sa.BigInteger(), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['container_id'], ['container.id'], ),
    sa.ForeignKeyConstraint(['load_offer_id'], ['load_offer.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('load_offer_id', 'container_id', name='uq_load_offer_container')
    )
    op.create_index(op.f('ix_load_offer_container_container_id'), 'load_offer_container', ['container_id'], unique=False)
    op.create_index(op.f('ix_load_offer_container_load_offer_id'), 'load_offer_container', ['load_offer_id'], unique=False)

    # --- payout <-> fuel_advance (circular, added after both tables exist) ---
    op.create_foreign_key('fk_payout_fuel_advance', 'payout', 'fuel_advance', ['fuel_advance_id'], ['id'])
    op.create_foreign_key('fk_fuel_advance_payout', 'fuel_advance', 'payout', ['payout_id'], ['id'])

    # --- PostGIS indexes for geofence ---
    op.execute("CREATE INDEX IF NOT EXISTS idx_geofence_center ON geofence USING gist (center)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_geofence_area ON geofence USING gist (area)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_geofence_center_geog ON geofence USING gist ((center::geography))")

    # --- Existing tables ---
    # otp: attempt limit + used timestamp (codes are now stored as HMACs)
    op.add_column('otp', sa.Column('attempts', sa.Integer(), server_default='0', nullable=False))
    op.add_column('otp', sa.Column('used_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_otp_user_id', 'otp', ['user_id'], unique=False)
    # Old plaintext reset codes can never match the new HMAC check; retire them
    op.execute("UPDATE otp SET used = true WHERE used = false")

    # location_log: the GPS pipeline, ETA and scorecards scan by truck
    op.create_index('ix_location_log_truck_id_id', 'location_log', ['truck_id', 'id'], unique=False)
    op.create_index('ix_location_log_truck_id_gps_time', 'location_log', ['truck_id', 'gps_time'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_location_log_truck_id_gps_time', table_name='location_log')
    op.drop_index('ix_location_log_truck_id_id', table_name='location_log')
    op.drop_index('ix_otp_user_id', table_name='otp')
    op.drop_column('otp', 'used_at')
    op.drop_column('otp', 'attempts')

    op.drop_constraint('fk_fuel_advance_payout', 'fuel_advance', type_='foreignkey')
    op.drop_constraint('fk_payout_fuel_advance', 'payout', type_='foreignkey')

    # Dropping a table also drops its indexes
    op.drop_table('load_offer_container')
    op.drop_table('fuel_advance')
    op.drop_table('truck_tracking_state')
    op.drop_table('truck_alert')
    op.drop_table('transporter_payable')
    op.drop_table('telegram_upload')
    op.drop_table('shipper_invoice_line')
    op.drop_table('shipment_milestone')
    op.drop_table('ship_item_eta')
    op.drop_table('rating')
    op.drop_table('load_offer')
    op.drop_table('driver_trip_score')
    op.drop_table('compliance_item')
    op.drop_table('customs_status_event')
    op.drop_table('customs_document')
    op.drop_table('container_free_time')
    op.drop_table('tracking_share')
    op.drop_table('telegram_link_code')
    op.drop_table('shipper_invoice')
    op.drop_table('ship_insurance')
    op.drop_table('ship_clearing_agent')
    op.drop_table('quote_acceptance')
    op.drop_table('payout')
    op.drop_table('customs_declaration')
    op.drop_table('contact_preference')
    op.drop_table('auth_refresh_token')
    op.drop_table('shipper_credit_terms')
    op.drop_table('geofence')
    op.drop_table('contract_rate')
    op.drop_table('notification_log')
    op.drop_table('insurance_product')
    op.drop_table('auth_login_throttle')
    op.drop_table('auth_attempt')
