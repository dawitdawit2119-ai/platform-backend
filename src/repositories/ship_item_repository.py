from typing import Iterable, List
from sqlalchemy import select
from src.models.models import ShipItem
from src.repositories.base_repository import BaseRepository


class ShipItemRepository(BaseRepository[ShipItem]):
    model = ShipItem

    def get_by_ship_id(self, ship_id: int) -> List[ShipItem]:
        stmt = select(ShipItem).where(ShipItem.ship_id == ship_id)
        stmt = self._apply_deleted_filter(stmt, [False])

        def action():
            return list(self.db.scalars(stmt).all())

        return self._execute(action)
    
    def get_by_ids(self, ids: Iterable[int]) -> List[ShipItem]:
        if not ids:
            return []

        stmt = select(ShipItem).where(ShipItem.id.in_(ids))
        stmt = self._apply_deleted_filter(stmt, [False])

        def action():
            return list(self.db.scalars(stmt).all())

        return self._execute(action)

    def get_by_ship_and_transporter(
        self,
        ship_id: int,
        transporter_id: int,
    ) -> List[ShipItem]:
        stmt = (
            select(ShipItem)
            .where(
                ShipItem.ship_id == ship_id,
                ShipItem.transporter_id == transporter_id,
            )
        )
        stmt = self._apply_deleted_filter(stmt, [False])

        def action():
            return list(self.db.scalars(stmt).all())

        return self._execute(action)
