"""Add PRICED status to ShipItemStatusEnum

Revision ID: aa43f441f661
Revises: b52cd107e261 
Create Date: 2026-01-14 11:31:44.608530

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'aa43f441f661'
down_revision: Union[str, Sequence[str], None] = 'b52cd107e261'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("ALTER TYPE shipitemstatusenum ADD VALUE 'priced'")


def downgrade() -> None:
    """Downgrade schema."""

    pass
