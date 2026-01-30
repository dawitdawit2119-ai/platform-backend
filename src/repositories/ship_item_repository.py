from typing import Iterable, List
from sqlalchemy import select
from src.models.models import Container, ShipItem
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




    def validate_containers_not_assigned( self, container_ids: List[int]) -> bool:
        """
        if any container is already assigned to a ShipItem.
        """
        if not container_ids:
            return False

        exists = (
            self.db.query(ShipItem.id)
            .join(ShipItem.containers)
            .filter(Container.id.in_(container_ids))
            .first()
        )

        return exists is not None


    def create_ship_item(self, ship_item: ShipItem) -> ShipItem:
        # Persist ShipItem
        self.db.add(ship_item)
        self.db.commit()
        self.db.refresh(ship_item)

        return ship_item