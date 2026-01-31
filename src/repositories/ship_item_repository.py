from typing import Iterable, List, Optional
from sqlalchemy import delete, select
from src.models.models import Container, ShipItem, ShipItemContainer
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




    def validate_containers_not_assignedBK( self, container_ids: List[int]) -> bool:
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
    
    def validate_containers_not_assigned(
        self,
        container_ids: List[int],
        ship_item_id: Optional[int] = None,
    ) -> bool:
        """
        Check if any container is already assigned to a different ShipItem.
        Containers assigned to the given ship_item_id are ignored.
        """
        if not container_ids:
            return False

        query = (
            self.db.query(ShipItem.id)
            .join(ShipItem.containers)
            .filter(Container.id.in_(container_ids))
        )

        if ship_item_id is not None:
            query = query.filter(ShipItem.id != ship_item_id)

        exists = query.first()

        return exists is not None

    
    def remove_all_containers_from_ship_items(self, ship_item_id: int | None = None) -> int:
        """
        Remove all container associations from ShipItems.
        
        Args:
            db (Session): SQLAlchemy session.
            ship_item_id (int, optional): If provided, only remove containers from this ShipItem.

        Returns:
            int: Number of container associations deleted.
        """
        stmt = delete(ShipItemContainer)
        
        if ship_item_id is not None:
            stmt = stmt.where(ShipItemContainer.ship_item_id == ship_item_id)

        def action():
            result = self.db.execute(stmt)
            deleted_count = result.rowcount
            if not self._in_transaction:
                self.db.commit()
            return deleted_count
        
        return self._execute(action)


    def create_ship_item(self, ship_item: ShipItem) -> ShipItem:
        # Persist ShipItem
        self.db.add(ship_item)
        self.db.flush()      
        self.db.refresh(ship_item)  

        # Commit only if not in a transactional context
        if not self._in_transaction:
            self.db.commit()
        return ship_item
    
    def update_ship_item(self, ship_item: ShipItem) -> ShipItem:
        """
        Updates an existing ShipItem.
        Assumes the ship_item instance is already attached to the session
        and contains the updated values.
        """
        # self.db.add(ship_item)
        # self.db.flush()
        # self.db.refresh(ship_item)
        if not self._in_transaction:
            self.db.commit()

        return ship_item
    