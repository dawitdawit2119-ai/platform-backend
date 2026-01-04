"""WP-54 add indexes for shipment suggestions

Revision ID: ca6914834ca6
Revises: 7b7aef7320c1
Create Date: 2026-01-03 21:37:45.918217

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ca6914834ca6'
down_revision: Union[str, Sequence[str], None] = '7b7aef7320c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
   # Container indexes
    op.create_index(
        "ix_container_ship_size_weight_truck",
        "container",
        ["ship_id", "container_size", "gross_weight", "recommended_truck_type"]
    )

    # PriceQuote indexes
    op.create_index(
        "ix_pricequote_route_status_valid",
        "price_quote",
        ["origin", "destination", "status", "valid_to"]
    )

    op.create_index(
        "ix_pricequote_size_truck",
        "price_quote",
        ["container_size", "truck_type"]
    )

    op.create_index(
        "ix_pricequote_weight_range",
        "price_quote",
        ["gross_weight_min", "gross_weight_max"]
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Drop Container index
    op.drop_index("ix_container_ship_size_weight_truck", table_name="container")

    # Drop PriceQuote indexes
    op.drop_index("ix_pricequote_route_status_valid", table_name="price_quote")
    op.drop_index("ix_pricequote_size_truck", table_name="price_quote")
    op.drop_index("ix_pricequote_weight_range", table_name="price_quote")
