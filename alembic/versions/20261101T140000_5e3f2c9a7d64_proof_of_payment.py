"""Proof of payment review fields on ship item documents

Revision ID: 5e3f2c9a7d64
Revises: 4d2e1b8f6c53
Create Date: 2026-11-01 14:00:00

New enum values need no DDL (enums are stored by name in VARCHAR(50) without a
CHECK constraint): ShipItemDocumentTypeEnum.PROOF_OF_PAYMENT, DocumentStatusEnum.REJECTED.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '5e3f2c9a7d64'
down_revision: Union[str, Sequence[str], None] = '4d2e1b8f6c53'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('ship_item_document', sa.Column('file_name', sa.String(length=255), nullable=True))
    op.add_column('ship_item_document', sa.Column('uploaded_by_user_id', sa.BigInteger(), nullable=True))
    op.add_column('ship_item_document', sa.Column('reviewed_by_user_id', sa.BigInteger(), nullable=True))
    op.add_column('ship_item_document', sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key('fk_ship_item_document_uploaded_by_user_id', 'ship_item_document', 'user',
                          ['uploaded_by_user_id'], ['id'])
    op.create_foreign_key('fk_ship_item_document_reviewed_by_user_id', 'ship_item_document', 'user',
                          ['reviewed_by_user_id'], ['id'])
    op.create_index('ix_ship_item_document_ship_item_id', 'ship_item_document', ['ship_item_id'], unique=False)
    op.create_index('ix_ship_item_document_type_status', 'ship_item_document', ['document_type', 'status'],
                    unique=False)


def downgrade() -> None:
    op.drop_index('ix_ship_item_document_type_status', table_name='ship_item_document')
    op.drop_index('ix_ship_item_document_ship_item_id', table_name='ship_item_document')
    op.drop_constraint('fk_ship_item_document_reviewed_by_user_id', 'ship_item_document', type_='foreignkey')
    op.drop_constraint('fk_ship_item_document_uploaded_by_user_id', 'ship_item_document', type_='foreignkey')
    op.drop_column('ship_item_document', 'reviewed_at')
    op.drop_column('ship_item_document', 'reviewed_by_user_id')
    op.drop_column('ship_item_document', 'uploaded_by_user_id')
    op.drop_column('ship_item_document', 'file_name')
