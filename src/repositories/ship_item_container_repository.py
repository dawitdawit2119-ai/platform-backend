from typing import Optional
from sqlalchemy import select
from src.models.models import ShipItemContainer
from src.repositories.base_repository import BaseRepository


class ShipItemContainerRepository(BaseRepository[ShipItemContainer]):
    model = ShipItemContainer

    def get_id(self, ship_item_id: int, container_id: int) -> Optional[int]:
        stmt = select(ShipItemContainer.id).where(
            ShipItemContainer.ship_item_id == ship_item_id,
            ShipItemContainer.container_id == container_id,
            ShipItemContainer.deleted.is_(False),
        )

        stmt = self._apply_tenant_scope(stmt)

        def action():
            return self.db.scalar(stmt)

        return self._execute(action)
