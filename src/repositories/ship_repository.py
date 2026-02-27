from typing import Optional, List, Tuple
from sqlalchemy import exists, select
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.models import Container, Ship, ShipItem, ShipItemContainer
from src.repositories.base_repository import BaseRepository
from sqlalchemy.orm import selectinload, with_loader_criteria
from math import ceil
from sqlalchemy import select, func

class ShipRepository(BaseRepository[Ship]):
    model = Ship

    def get_by_tracking_number(self, tracking_number: str) -> Optional[Ship]:
        stmt = select(Ship).where(Ship.tracking_number == tracking_number)
        stmt = self._apply_deleted_filter(stmt, [False])

        def action():
            return self.db.scalars(stmt).one()

        return self._execute(action)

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
        """Get a Ship by ID, but only if it has at least one ShipItem for this transporter.
        Loads ONLY the matching ShipItems (no duplication even if the ship has 100+ items)."""
        stmt = select(Ship).where(
            # Filter the Ship itself
            Ship.id == ship_id,
            # EXISTS = "does this ship have any item for this transporter?"
            # → No JOIN → no duplicate Ship rows
            exists().where(
                (ShipItem.ship_id == Ship.id)
                & (ShipItem.transporter_id == transporter_id)
            ),
        )

        stmt = self._apply_deleted_filter(stmt, [False])

        # Load the relationship + filter what gets loaded into ship.ship_items
        # This is the version-compatible way (works in SQLAlchemy < 1.4 and 2.0+)
        stmt = stmt.options(
            selectinload(Ship.ship_items),
            with_loader_criteria(
                ShipItem,
                ShipItem.transporter_id == transporter_id,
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
    

    
    def get_containers_for_ship(
        self,
        ship_id: int,
        page: int,
        per_page: int,
        assigned: Optional[bool] = None,
    ) -> Tuple[List[Ship], int, int, int, int]:
        """
        Get containers for a ship filtered by assignment to ShipItemContainer with pagination.

        Args:
            ship_id (int): ID of the ship
            assigned (Optional[bool]): 
                - True: only containers assigned to a ShipItem
                - False: only containers NOT assigned
                - None: all containers
            page (int): page number, default 1
            per_page (int): items per page, default 20, max 100

        Returns:
            Dict[str, any]: {
                "items": List[Container],
                "total": int,
                "page": int,
                "per_page": int,
                "pages": int
            }
        """
        query = self.db.query(Container).filter(Container.ship_id == ship_id)

        if assigned is True:
            query = query.join(
                ShipItemContainer, Container.id == ShipItemContainer.container_id
            )
        elif assigned is False:
            subquery = self.db.query(ShipItemContainer.container_id).subquery()
            query = query.filter(~Container.id.in_(subquery))

        # total count before pagination
        total = query.count()

        # apply pagination
        items = query.offset((page - 1) * per_page).limit(per_page).all()
        pages = ceil(total / per_page) if total > 0 else 1

        return items, total, page, per_page, pages