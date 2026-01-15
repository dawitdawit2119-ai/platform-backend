"""create payment_ship table

Revision ID: 855d93e03333
Revises: b52cd107e261
Create Date: 2026-01-15 14:00:57.816336

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '855d93e03333'
down_revision: Union[str, Sequence[str], None] = 'b52cd107e261'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    op.create_table(
        "payment_ship",
        sa.Column("id", sa.Integer(), primary_key=True),

        sa.Column("payment_id", sa.Integer(), nullable=False),
        sa.Column("ship_id", sa.Integer(), nullable=False),
        sa.Column("transporter_id", sa.Integer(), nullable=False),

        # AuditMixin fields
        sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),

        sa.ForeignKeyConstraint(
            ["payment_id"],
            ["payment.id"],
            ondelete="CASCADE",
        ),
    )

    op.create_index(
        "ix_payment_ship_ship_transporter",
        "payment_ship",
        ["ship_id", "transporter_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_payment_ship_ship_transporter", table_name="payment_ship")
    op.drop_table("payment_ship")
