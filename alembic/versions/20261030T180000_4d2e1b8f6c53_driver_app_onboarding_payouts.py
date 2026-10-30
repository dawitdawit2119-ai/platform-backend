"""Driver app, onboarding/KYC, payout rails, claims & templates, outbox, phone verification

Revision ID: 4d2e1b8f6c53
Revises: 3c1f0a7e9b42
Create Date: 2026-10-30 18:00:00

Generated from the models (no database was available to autogenerate against).
Review before running; apply to a *_test database first.
"""
from typing import Sequence, Union

from alembic import op
import geoalchemy2
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '4d2e1b8f6c53'
down_revision: Union[str, Sequence[str], None] = '3c1f0a7e9b42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('outbox_message',
    sa.Column('body', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('job_type', sa.String(length=100), nullable=True),
    sa.Column('status', sa.Enum('PENDING', 'SENT', 'FAILED', name='outboxstatusenum', native_enum=False, length=20), server_default='pending', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('available_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_error', sa.String(length=500), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_outbox_message_pending', 'outbox_message', ['available_at'], unique=False, postgresql_where=sa.text("status = 'pending'"))
    op.create_table('deferred_notification',
    sa.Column('notification_log_id', sa.BigInteger(), nullable=False),
    sa.Column('event', sa.String(length=64), nullable=False),
    sa.Column('context', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('channel', sa.Enum('SMS', 'TELEGRAM', 'EMAIL', name='notificationchannelenum', native_enum=False, length=20), nullable=False),
    sa.Column('address', sa.String(length=255), nullable=True),
    sa.Column('language', sa.String(length=5), nullable=False),
    sa.Column('recipient_type', sa.String(length=20), nullable=False),
    sa.Column('recipient_id', sa.BigInteger(), nullable=True),
    sa.Column('quiet_hours_start', sa.SmallInteger(), nullable=True),
    sa.Column('quiet_hours_end', sa.SmallInteger(), nullable=True),
    sa.Column('send_after', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'SENDING', 'SENT', 'FAILED', 'DROPPED', name='deferrednotificationstatusenum', native_enum=False, length=20), server_default='pending', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('claimed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.String(length=500), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['notification_log_id'], ['notification_log.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('notification_log_id')
    )
    op.create_index('ix_deferred_notification_due', 'deferred_notification', ['send_after'], unique=False, postgresql_where=sa.text("status IN ('pending', 'sending')"))
    op.add_column('contact_preference', sa.Column('phone_verified', sa.Boolean(), server_default=sa.text('true'), nullable=False))
    op.add_column('contact_preference', sa.Column('phone_verified_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table('driver_app_account',
    sa.Column('driver_id', sa.BigInteger(), nullable=False),
    sa.Column('tokens_valid_after', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('invited_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('invited_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['invited_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('driver_id')
    )
    op.create_table('driver_login_challenge',
    sa.Column('driver_id', sa.BigInteger(), nullable=False),
    sa.Column('phone_hash', sa.String(length=64), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('invalidated_reason', sa.String(length=50), nullable=True),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_driver_login_challenge_driver_id'), 'driver_login_challenge', ['driver_id'], unique=False)
    op.create_index('ix_driver_login_challenge_phone_created', 'driver_login_challenge', ['phone_hash', 'created_at'], unique=False)
    op.create_table('driver_refresh_token',
    sa.Column('jti', sa.String(length=64), nullable=False),
    sa.Column('driver_id', sa.BigInteger(), nullable=False),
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
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_driver_refresh_token_driver_id'), 'driver_refresh_token', ['driver_id'], unique=False)
    op.create_index(op.f('ix_driver_refresh_token_family_id'), 'driver_refresh_token', ['family_id'], unique=False)
    op.create_index(op.f('ix_driver_refresh_token_jti'), 'driver_refresh_token', ['jti'], unique=True)
    op.create_table('onboarding_token',
    sa.Column('purpose', sa.Enum('EMAIL_VERIFICATION', 'TEAM_INVITE', name='onboardingtokenpurposeenum', native_enum=False, length=30), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=True),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('invited_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('first_name', sa.String(length=100), nullable=True),
    sa.Column('last_name', sa.String(length=100), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['invited_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['user.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code_hash')
    )
    op.create_index('ix_onboarding_token_org_purpose_email', 'onboarding_token', ['organization_id', 'purpose', 'email'], unique=False)
    op.create_index(op.f('ix_onboarding_token_organization_id'), 'onboarding_token', ['organization_id'], unique=False)
    op.create_index(op.f('ix_onboarding_token_user_id'), 'onboarding_token', ['user_id'], unique=False)
    op.create_table('organization_onboarding',
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.Column('owner_user_id', sa.BigInteger(), nullable=True),
    sa.Column('status', sa.Enum('EMAIL_UNVERIFIED', 'DOCUMENTS_REQUIRED', 'SUBMITTED', 'CHANGES_REQUESTED', 'REJECTED', 'APPROVED', name='onboardingstatusenum', native_enum=False, length=30), nullable=False),
    sa.Column('tin', sa.String(length=10), nullable=True),
    sa.Column('trade_licence_number', sa.String(length=64), nullable=True),
    sa.Column('signup_ip', sa.String(length=64), nullable=True),
    sa.Column('email_verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('submission_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reviewed_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('review_reason', sa.String(length=1000), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('approved_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['approved_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['reviewed_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('organization_id')
    )
    op.create_index(op.f('ix_organization_onboarding_owner_user_id'), 'organization_onboarding', ['owner_user_id'], unique=False)
    op.create_index('ix_organization_onboarding_status_submitted_at', 'organization_onboarding', ['status', 'submitted_at'], unique=False)
    op.create_index(op.f('ix_organization_onboarding_tin'), 'organization_onboarding', ['tin'], unique=False)
    op.create_index(op.f('ix_organization_onboarding_trade_licence_number'), 'organization_onboarding', ['trade_licence_number'], unique=False)
    op.create_table('payout_account',
    sa.Column('method', sa.Enum('BANK_TRANSFER', 'TELEBIRR', 'CBE_BIRR', 'CASH', 'MOCK', name='payoutmethodenum', native_enum=False, length=50), nullable=False),
    sa.Column('bank_code', sa.Enum('CBE', 'AWASH', 'DASHEN', 'ABYSSINIA', 'WEGAGEN', 'NIB', 'HIBRET', 'ZEMEN', 'BUNNA', 'OROMIA', 'COOP_OROMIA', 'ABAY', 'ENAT', 'BERHAN', 'GLOBAL', 'LION', 'ADDIS_INTERNATIONAL', 'DEBUB_GLOBAL', 'AMHARA', 'TSEHAY', 'SIINQEE', 'GADAA', 'AHADU', 'HIJRA', 'GOH_BETOCH', 'ZAMZAM', name='ethiopianbankenum', native_enum=False, length=50), nullable=True),
    sa.Column('bank_name', sa.String(length=120), nullable=True),
    sa.Column('account_number', sa.String(length=64), nullable=True),
    sa.Column('account_last4', sa.String(length=4), nullable=True),
    sa.Column('account_holder_name', sa.String(length=255), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=True),
    sa.Column('is_default', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('status', sa.Enum('PENDING_VERIFICATION', 'VERIFIED', 'DISABLED', name='payoutaccountstatusenum', native_enum=False, length=50), nullable=False),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('created_by_role', sa.String(length=30), nullable=True),
    sa.Column('verified_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('verification_note', sa.String(length=500), nullable=True),
    sa.Column('disabled_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('disabled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('disabled_reason', sa.String(length=500), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['disabled_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['verified_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_payout_account_org_status', 'payout_account', ['organization_id', 'status'], unique=False)
    op.create_index(op.f('ix_payout_account_status'), 'payout_account', ['status'], unique=False)
    op.create_index('uq_payout_account_default_per_org', 'payout_account', ['organization_id'], unique=True, postgresql_where=sa.text('is_default AND NOT deleted'))
    op.create_table('payout_bank_batch',
    sa.Column('batch_reference', sa.String(length=40), nullable=False),
    sa.Column('file_format', sa.Enum('CSV', 'FIXED_WIDTH', name='bankbatchformatenum', native_enum=False, length=50), nullable=False),
    sa.Column('debit_bank', sa.String(length=50), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('payout_count', sa.Integer(), nullable=False),
    sa.Column('total_amount', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('payout_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('generated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('generated_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('file_sha256', sa.String(length=64), nullable=False),
    sa.Column('download_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_downloaded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_downloaded_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['generated_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['last_downloaded_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('batch_reference')
    )
    op.create_table('ship_template',
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('origin', sa.Enum('ADDIS_ABABA', 'ADAMA', 'DUKEM', 'BISHOFTU', 'HAWASSA', 'SHASHEMENE', 'DJIBOUTI', 'DEBRE_ZEIT', 'DJIBOUTI_PORT', name='locationenum', native_enum=False, length=100), nullable=False),
    sa.Column('destination', sa.Enum('ADDIS_ABABA', 'ADAMA', 'DUKEM', 'BISHOFTU', 'HAWASSA', 'SHASHEMENE', 'DJIBOUTI', 'DEBRE_ZEIT', 'DJIBOUTI_PORT', name='locationenum', native_enum=False, length=100), nullable=False),
    sa.Column('pickup_facility', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('delivery_facility', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('shipment_details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('container_specs', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('default_clearing_agent_id', sa.BigInteger(), nullable=True),
    sa.Column('default_insurance_product_id', sa.BigInteger(), nullable=True),
    sa.Column('notes', sa.String(length=1000), nullable=True),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('use_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('source_ship_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['default_clearing_agent_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['default_insurance_product_id'], ['insurance_product.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['source_ship_id'], ['ship.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_ship_template_org_name', 'ship_template', ['organization_id', 'name'], unique=True, postgresql_where=sa.text('NOT deleted'))
    op.add_column('payout', sa.Column('payout_account_id', sa.BigInteger(), nullable=True))
    op.add_column('payout', sa.Column('destination_override_note', sa.String(length=500), nullable=True))
    op.add_column('payout', sa.Column('processing_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('payout', sa.Column('submit_attempts', sa.Integer(), server_default='0', nullable=False))
    op.add_column('payout', sa.Column('provider_status', sa.String(length=100), nullable=True))
    op.add_column('payout', sa.Column('last_status_check_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('payout', sa.Column('status_check_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('payout', sa.Column('stuck_alerted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('payout', sa.Column('bank_batch_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_payout_bank_batch_id', 'payout', 'payout_bank_batch', ['bank_batch_id'], ['id'])
    op.create_foreign_key('fk_payout_payout_account_id', 'payout', 'payout_account', ['payout_account_id'], ['id'])
    op.create_index(op.f('ix_payout_payout_account_id'), 'payout', ['payout_account_id'], unique=False)
    op.create_index(op.f('ix_payout_bank_batch_id'), 'payout', ['bank_batch_id'], unique=False)
    op.create_table('phone_verification',
    sa.Column('contact_preference_id', sa.BigInteger(), nullable=False),
    sa.Column('phone', sa.String(length=20), nullable=False),
    sa.Column('code_hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'VERIFIED', 'EXPIRED', 'LOCKED', name='phoneverificationstatusenum', native_enum=False, length=20), nullable=False),
    sa.Column('attempts', sa.SmallInteger(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('requested_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['contact_preference_id'], ['contact_preference.id'], ),
    sa.ForeignKeyConstraint(['requested_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_phone_verification_pref_created', 'phone_verification', ['contact_preference_id', 'created_at'], unique=False)
    op.create_table('driver_location_ping',
    sa.Column('driver_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=True),
    sa.Column('truck_id', sa.BigInteger(), nullable=True),
    sa.Column('latitude', sa.DOUBLE_PRECISION(), nullable=False),
    sa.Column('longitude', sa.DOUBLE_PRECISION(), nullable=False),
    sa.Column('speed_kmh', sa.Float(), nullable=True),
    sa.Column('accuracy_m', sa.Float(), nullable=True),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['truck_id'], ['truck.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_driver_location_ping_driver_created', 'driver_location_ping', ['driver_id', 'created_at'], unique=False)
    op.create_index('ix_driver_location_ping_driver_recorded', 'driver_location_ping', ['driver_id', 'recorded_at'], unique=False)
    op.create_index('ix_driver_location_ping_item_recorded', 'driver_location_ping', ['ship_item_id', 'recorded_at'], unique=False)
    op.create_table('payout_provider_event',
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('nonce', sa.String(length=128), nullable=False),
    sa.Column('event_timestamp', sa.DateTime(timezone=True), nullable=True),
    sa.Column('payout_reference', sa.String(length=64), nullable=True),
    sa.Column('payout_id', sa.BigInteger(), nullable=True),
    sa.Column('provider_reference', sa.String(length=255), nullable=True),
    sa.Column('reported_status', sa.String(length=50), nullable=False),
    sa.Column('result', sa.Enum('APPLIED', 'NO_CHANGE', 'CONFLICT', 'UNKNOWN_PAYOUT', name='providereventresultenum', native_enum=False, length=50), nullable=False),
    sa.Column('body_sha256', sa.String(length=64), nullable=False),
    sa.Column('detail', sa.String(length=500), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['payout_id'], ['payout.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('provider', 'nonce', name='uq_payout_provider_event_nonce')
    )
    op.create_index(op.f('ix_payout_provider_event_payout_id'), 'payout_provider_event', ['payout_id'], unique=False)
    op.create_index(op.f('ix_payout_provider_event_payout_reference'), 'payout_provider_event', ['payout_reference'], unique=False)
    op.add_column('transporter_payable', sa.Column('claim_deducted', sa.Numeric(precision=12, scale=2), server_default=sa.text('0'), nullable=False))
    op.add_column('truck_tracking_state', sa.Column('trip_started_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table('driver_action_log',
    sa.Column('driver_id', sa.BigInteger(), nullable=False),
    sa.Column('organization_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=False),
    sa.Column('action', sa.String(length=50), nullable=False),
    sa.Column('milestone_id', sa.BigInteger(), nullable=True),
    sa.Column('ship_item_document_id', sa.BigInteger(), nullable=True),
    sa.Column('latitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('longitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('note', sa.String(length=500), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['milestone_id'], ['shipment_milestone.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['ship_item_document_id'], ['ship_item_document.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_driver_action_log_driver_id'), 'driver_action_log', ['driver_id'], unique=False)
    op.create_index('ix_driver_action_log_item_created', 'driver_action_log', ['ship_item_id', 'created_at'], unique=False)
    op.create_table('incident',
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=True),
    sa.Column('container_id', sa.BigInteger(), nullable=True),
    sa.Column('truck_id', sa.BigInteger(), nullable=True),
    sa.Column('driver_id', sa.BigInteger(), nullable=True),
    sa.Column('shipper_organization_id', sa.BigInteger(), nullable=False),
    sa.Column('transporter_organization_id', sa.BigInteger(), nullable=True),
    sa.Column('truck_alert_id', sa.BigInteger(), nullable=True),
    sa.Column('type', sa.Enum('BREAKDOWN', 'ACCIDENT', 'THEFT', 'DAMAGE', 'DELAY', 'CUSTOMS', 'OTHER', name='incidenttypeenum', native_enum=False, length=50), nullable=False),
    sa.Column('severity', sa.Enum('LOW', 'MEDIUM', 'HIGH', 'CRITICAL', name='incidentseverityenum', native_enum=False, length=20), nullable=False),
    sa.Column('status', sa.Enum('OPEN', 'INVESTIGATING', 'RESOLVED', 'CLOSED', name='incidentstatusenum', native_enum=False, length=20), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=True),
    sa.Column('description', sa.String(length=2000), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('latitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('longitude', sa.DOUBLE_PRECISION(), nullable=True),
    sa.Column('location_description', sa.String(length=500), nullable=True),
    sa.Column('reported_by_user_id', sa.BigInteger(), nullable=False),
    sa.Column('reported_by_organization_id', sa.BigInteger(), nullable=True),
    sa.Column('reported_by_role', sa.String(length=50), nullable=False),
    sa.Column('resolution_note', sa.String(length=2000), nullable=True),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resolved_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('milestone_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['container_id'], ['container.id'], ),
    sa.ForeignKeyConstraint(['driver_id'], ['driver.id'], ),
    sa.ForeignKeyConstraint(['reported_by_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['reported_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['resolved_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['shipper_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['transporter_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['truck_alert_id'], ['truck_alert.id'], ),
    sa.ForeignKeyConstraint(['truck_id'], ['truck.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('truck_alert_id')
    )
    op.create_index(op.f('ix_incident_ship_item_id'), 'incident', ['ship_item_id'], unique=False)
    op.create_index('ix_incident_ship_occurred', 'incident', ['ship_id', 'occurred_at'], unique=False)
    op.create_index('ix_incident_shipper_status', 'incident', ['shipper_organization_id', 'status'], unique=False)
    op.create_index(op.f('ix_incident_status'), 'incident', ['status'], unique=False)
    op.create_index('ix_incident_transporter_status', 'incident', ['transporter_organization_id', 'status'], unique=False)
    op.add_column('telegram_upload', sa.Column('document_type', sa.Enum('PROOF_OF_DELIVERY', 'CONTAINER_INTERCHANGE_DOCUMENT', 'PROOF_OF_DELIVERY_OF_DOCUMENT', name='shipitemdocumenttypeenum', native_enum=False, length=50), nullable=True))
    op.add_column('telegram_upload', sa.Column('container_id', sa.BigInteger(), nullable=True))
    op.add_column('telegram_upload', sa.Column('ship_item_document_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_telegram_upload_ship_item_document_id', 'telegram_upload', 'ship_item_document', ['ship_item_document_id'], ['id'])
    op.create_foreign_key('fk_telegram_upload_container_id', 'telegram_upload', 'container', ['container_id'], ['id'])
    op.create_table('claim',
    sa.Column('claim_number', sa.String(length=40), nullable=False),
    sa.Column('incident_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_id', sa.BigInteger(), nullable=False),
    sa.Column('ship_item_id', sa.BigInteger(), nullable=True),
    sa.Column('claimant_organization_id', sa.BigInteger(), nullable=False),
    sa.Column('against_party', sa.Enum('TRANSPORTER', 'INSURER', 'PLATFORM', name='claimagainstpartyenum', native_enum=False, length=20), nullable=False),
    sa.Column('against_organization_id', sa.BigInteger(), nullable=True),
    sa.Column('ship_insurance_id', sa.BigInteger(), nullable=True),
    sa.Column('claim_type', sa.Enum('CARGO_DAMAGE', 'CARGO_LOSS', 'DELAY', 'OTHER', name='claimtypeenum', native_enum=False, length=30), nullable=False),
    sa.Column('description', sa.String(length=2000), nullable=True),
    sa.Column('claimed_amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('approved_amount', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('status', sa.Enum('DRAFT', 'SUBMITTED', 'UNDER_REVIEW', 'APPROVED', 'REJECTED', 'SETTLED', name='claimstatusenum', native_enum=False, length=20), nullable=False),
    sa.Column('created_by_user_id', sa.BigInteger(), nullable=False),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('submitted_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('review_started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('decision_note', sa.String(length=2000), nullable=True),
    sa.Column('decided_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('settled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('settled_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('settlement_reference', sa.String(length=255), nullable=True),
    sa.Column('payable_id', sa.BigInteger(), nullable=True),
    sa.Column('payable_hold_applied', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('deduction_amount', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('deduction_applied_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['against_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['claimant_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['created_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['decided_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['incident_id'], ['incident.id'], ),
    sa.ForeignKeyConstraint(['payable_id'], ['transporter_payable.id'], ),
    sa.ForeignKeyConstraint(['settled_by_user_id'], ['user.id'], ),
    sa.ForeignKeyConstraint(['ship_id'], ['ship.id'], ),
    sa.ForeignKeyConstraint(['ship_insurance_id'], ['ship_insurance.id'], ),
    sa.ForeignKeyConstraint(['ship_item_id'], ['ship_item.id'], ),
    sa.ForeignKeyConstraint(['submitted_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('claim_number')
    )
    op.create_index('ix_claim_against_status', 'claim', ['against_organization_id', 'status'], unique=False)
    op.create_index('ix_claim_claimant_status', 'claim', ['claimant_organization_id', 'status'], unique=False)
    op.create_index(op.f('ix_claim_incident_id'), 'claim', ['incident_id'], unique=False)
    op.create_index(op.f('ix_claim_payable_id'), 'claim', ['payable_id'], unique=False)
    op.create_index(op.f('ix_claim_ship_id'), 'claim', ['ship_id'], unique=False)
    op.create_index(op.f('ix_claim_ship_insurance_id'), 'claim', ['ship_insurance_id'], unique=False)
    op.create_index('ix_claim_ship_item_status', 'claim', ['ship_item_id', 'status'], unique=False)
    op.create_index(op.f('ix_claim_status'), 'claim', ['status'], unique=False)
    op.create_table('incident_attachment',
    sa.Column('incident_id', sa.BigInteger(), nullable=False),
    sa.Column('file_path', sa.String(length=500), nullable=False),
    sa.Column('file_ext', sa.String(length=10), nullable=False),
    sa.Column('file_name', sa.String(length=255), nullable=True),
    sa.Column('content_type', sa.String(length=100), nullable=True),
    sa.Column('description', sa.String(length=500), nullable=True),
    sa.Column('uploaded_by_user_id', sa.BigInteger(), nullable=False),
    sa.Column('uploaded_by_organization_id', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('deleted', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['incident_id'], ['incident.id'], ),
    sa.ForeignKeyConstraint(['uploaded_by_organization_id'], ['organization.id'], ),
    sa.ForeignKeyConstraint(['uploaded_by_user_id'], ['user.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_incident_attachment_incident_id'), 'incident_attachment', ['incident_id'], unique=False)

    # One Telegram upload becomes at most one document
    op.create_unique_constraint('uq_telegram_upload_ship_item_document_id', 'telegram_upload', ['ship_item_document_id'])


def downgrade() -> None:
    op.drop_constraint('uq_telegram_upload_ship_item_document_id', 'telegram_upload', type_='unique')
    op.drop_constraint('fk_telegram_upload_container_id', 'telegram_upload', type_='foreignkey')
    op.drop_constraint('fk_telegram_upload_ship_item_document_id', 'telegram_upload', type_='foreignkey')
    op.drop_constraint('fk_payout_payout_account_id', 'payout', type_='foreignkey')
    op.drop_constraint('fk_payout_bank_batch_id', 'payout', type_='foreignkey')
    op.drop_column('contact_preference', 'phone_verified_at')
    op.drop_column('contact_preference', 'phone_verified')
    op.drop_column('payout', 'bank_batch_id')
    op.drop_column('payout', 'stuck_alerted_at')
    op.drop_column('payout', 'status_check_count')
    op.drop_column('payout', 'last_status_check_at')
    op.drop_column('payout', 'provider_status')
    op.drop_column('payout', 'submit_attempts')
    op.drop_column('payout', 'processing_started_at')
    op.drop_column('payout', 'destination_override_note')
    op.drop_column('payout', 'payout_account_id')
    op.drop_column('transporter_payable', 'claim_deducted')
    op.drop_column('truck_tracking_state', 'trip_started_at')
    op.drop_column('telegram_upload', 'ship_item_document_id')
    op.drop_column('telegram_upload', 'container_id')
    op.drop_column('telegram_upload', 'document_type')

    op.drop_table('incident_attachment')
    op.drop_table('claim')
    op.drop_table('incident')
    op.drop_table('driver_action_log')
    op.drop_table('payout_provider_event')
    op.drop_table('driver_location_ping')
    op.drop_table('phone_verification')
    op.drop_table('ship_template')
    op.drop_table('payout_bank_batch')
    op.drop_table('payout_account')
    op.drop_table('organization_onboarding')
    op.drop_table('onboarding_token')
    op.drop_table('driver_refresh_token')
    op.drop_table('driver_login_challenge')
    op.drop_table('driver_app_account')
    op.drop_table('deferred_notification')
    op.drop_table('outbox_message')
