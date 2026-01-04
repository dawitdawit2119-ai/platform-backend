"""Add ShipDocument fields

Revision ID: add_ship_document_fields_2025
Revises: 7b7aef7320c1
Create Date: 2025-01-04 19:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'add_ship_document_fields_2025'
down_revision: Union[str, Sequence[str], None] = '7b7aef7320c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Add new columns to ship_document table
    op.add_column('ship_document', sa.Column('document_type', sa.String(length=50), nullable=False))
    op.add_column('ship_document', sa.Column('status', sa.String(length=50), nullable=False, server_default='pending'))
    op.add_column('ship_document', sa.Column('file_path', sa.String(length=500), nullable=False))
    op.add_column('ship_document', sa.Column('file_ext', sa.String(length=10), nullable=False))
    op.add_column('ship_document', sa.Column('expired_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('ship_document', sa.Column('rejection_reason', sa.String(length=500), nullable=True))
    
    # Create an index on ship_id for better query performance
    op.create_index(op.f('ix_ship_document_ship_id'), 'ship_document', ['ship_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    # Drop the index first
    op.drop_index(op.f('ix_ship_document_ship_id'), table_name='ship_document')
    
    # Drop the columns
    op.drop_column('ship_document', 'rejection_reason')
    op.drop_column('ship_document', 'expired_at')
    op.drop_column('ship_document', 'file_ext')
    op.drop_column('ship_document', 'file_path')
    op.drop_column('ship_document', 'status')
    op.drop_column('ship_document', 'document_type')
