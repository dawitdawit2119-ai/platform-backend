from typing import Optional, List
from sqlalchemy import select
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.models import Ship, ShipItem
from src.repositories.base_repository import BaseRepository
from sqlalchemy.orm import selectinload, with_loader_criteria
from math import ceil
from sqlalchemy import select, func

class ShipRepository(BaseRepository[Ship]):
    model = Ship
    def get_organization_id_by_ship_id(self, id: int) -> Optional[int]:
        stmt = select(Ship).where(Ship.id == id)
        stmt = self._apply_deleted_filter(stmt, [False])

        def action():
            ship = self.db.scalars(stmt).first()
            return ship.organization_id if ship else None

        return self._execute(action)

    def get_by_ids(self, ids: List[int]) -> List[Ship]:
        if not ids:
            return []

        stmt = select(Ship).where(Ship.id.in_(ids))
        stmt = self._apply_deleted_filter(stmt, [False])

        def action():
            return list(self.db.scalars(stmt).all())

        return self._execute(action)

    def list_ships_by_transporter(
        self,
        transporter_id: int,
        page: int = 1,
        per_page: int = 10,
    ):
        offset_value = (page - 1) * per_page

        # Base query (ships that have at least one ship item for transporter)
        base_stmt = (
            select(Ship)
            .join(Ship.ship_items)
            .where(ShipItem.transporter_id == transporter_id)
        )

        base_stmt = self._apply_deleted_filter(base_stmt, [False])

        # ---- total count (distinct ships) ----
        count_stmt = (
            select(func.count(func.distinct(Ship.id)))
            .select_from(Ship)
            .join(Ship.ship_items)
            .where(ShipItem.transporter_id == transporter_id)
        )

        count_stmt = self._apply_deleted_filter(count_stmt, [False])

        total = self.db.execute(count_stmt).scalar() or 0
        pages = ceil(total / per_page) if per_page else 1

        # ---- paginated query ----
        stmt = (
            base_stmt
            .options(
                selectinload(Ship.ship_items),
                with_loader_criteria(
                    ShipItem,
                    ShipItem.transporter_id == transporter_id,
                    include_aliases=True,
                ),
            )
            .distinct()
            .offset(offset_value)
            .limit(per_page)
        )

        result = self.db.execute(stmt).scalars().all()

        return result, total, page, per_page, pages
    
    def get_ship_by_transporter(
        self,
        transporter_id: int,
        ship_id: int,
    ):
        stmt = (
            select(Ship)
            .join(Ship.ship_items)
            .where(
                ShipItem.transporter_id == transporter_id,
                ShipItem.ship_id == ship_id,
            )
        )

        stmt = self._apply_deleted_filter(stmt, [False])

        stmt = stmt.options(
            selectinload(Ship.ship_items),
            with_loader_criteria(
                ShipItem,
                lambda cls: (
                    (cls.transporter_id == transporter_id)
                    & (cls.ship_id == ship_id)
                ),
                include_aliases=True,
            ),
        )

        def action():
            return self.db.execute(stmt).scalars().one()
        return self._execute(action)



    def are_all_ship_items_in_status(
        self,
        ship_id: int,
        expected_status: ShipItemStatusEnum,
    ) -> bool:
        """
        Generic helper to check if all ship items have the given status.
        """
        mismatch_exists = (
            self.db.query(ShipItem.id)
            .filter(
                ShipItem.ship_id == ship_id,
                ShipItem.status != expected_status
            )
            .first()
        )

        return mismatch_exists is None