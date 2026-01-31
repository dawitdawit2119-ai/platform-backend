from typing import Optional
from sqlalchemy import delete, select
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


    # Alternative: simpler version without "already exists" check (let DB constraint handle it)
    def create_association(
        self,
        association: ShipItemContainer
    ) -> ShipItemContainer:
        """
        Simpler version  assumes caller already validated uniqueness.
        Will raise DatabaseException on duplicate / constraint violation.
        """
        def action():
            self.db.add(association)
            self.db.flush()
            self.db.refresh(association)  

            if not self._in_transaction:
                self.db.commit()

            return association

        return self._execute(action)
    

    def remove_association(
        self,
        ship_item_id: int,
        container_id: int,
    ) -> bool:
        """
        Remove a single association between a specific ShipItem and a Container.

        Returns:
            bool: True if an association was deleted, False if it didn't exist

        Raises:
            Exception: on unexpected database errors (handled by _execute)
        """
        stmt = (
            delete(self.model)
            .where(
                self.model.ship_item_id == ship_item_id,
                self.model.container_id == container_id
            )
        )

        # Optional: add tenant scoping if ShipItemContainer becomes tenant-aware later
        # stmt = self._apply_tenant_scope(stmt)

        def action():
            result = self.db.execute(stmt)
            deleted = result.rowcount > 0
            self.db.flush()
            if not self._in_transaction:
                self.db.commit()

            return deleted

        return self._execute(action)