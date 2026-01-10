from typing import Optional
from sqlalchemy import select
from src.models.models import Ship
from src.repositories.base_repository import BaseRepository


class ShipRepository(BaseRepository[Ship]):
    model = Ship
    def get_organization_id_by_ship_id(self, id: int) -> Optional[int]:
        stmt = select(Ship).where(Ship.id == id)
        stmt = self._apply_deleted_filter(stmt, [False])

        def action():
            ship = self.db.scalars(stmt).first()
            return ship.organization_id if ship else None

        return self._execute(action)
