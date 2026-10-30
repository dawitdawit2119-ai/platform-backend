from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import selectinload

from src.domain.enums.pricing import LoadOfferStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.models import Container, Ship, ShipItem, ShipItemContainer
from src.models.pricing import LoadOffer, LoadOfferContainer
from src.repositories.base_repository import BaseRepository

OPEN_OR_WON = [LoadOfferStatusEnum.OFFERED, LoadOfferStatusEnum.ACCEPTED]


class LoadOfferRepository(BaseRepository[LoadOffer]):
    model = LoadOffer

    # ---------- locking ----------

    def get_for_update(self, offer_id: int) -> Optional[LoadOffer]:
        stmt = (
            select(LoadOffer)
            .where(LoadOffer.id == offer_id, LoadOffer.deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._execute(lambda: self.db.scalars(stmt).one_or_none())

    def lock_group(self, group_key: str) -> List[LoadOffer]:
        """Lock every offer of a group, always in id order so concurrent accepts can't deadlock."""
        stmt = (
            select(LoadOffer)
            .where(LoadOffer.group_key == group_key, LoadOffer.deleted.is_(False))
            .order_by(LoadOffer.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._execute(lambda: list(self.db.scalars(stmt).all()))

    def lock_ship(self, ship_id: int) -> Optional[Ship]:
        stmt = (
            select(Ship)
            .where(Ship.id == ship_id, Ship.deleted.is_(False))
            .with_for_update(of=Ship)
            .execution_options(populate_existing=True)
        )
        return self._execute(lambda: self.db.scalars(stmt).one_or_none())

    # ---------- reads ----------

    def get_with_containers(self, offer_id: int) -> LoadOffer:
        stmt = (
            select(LoadOffer)
            .where(LoadOffer.id == offer_id, LoadOffer.deleted.is_(False))
            .options(selectinload(LoadOffer.containers), selectinload(LoadOffer.ship))
        )
        return self._execute(lambda: self.db.scalars(stmt).one())

    def list_for_ship(self, ship_id: int) -> List[LoadOffer]:
        stmt = (
            select(LoadOffer)
            .where(LoadOffer.ship_id == ship_id, LoadOffer.deleted.is_(False))
            .options(selectinload(LoadOffer.containers), selectinload(LoadOffer.transporter))
            .order_by(LoadOffer.group_key, LoadOffer.round, LoadOffer.rank)
        )
        return self._execute(lambda: list(self.db.scalars(stmt).all()))

    def paginated_for_transporter(
        self,
        transporter_id: int,
        statuses: Optional[List[LoadOfferStatusEnum]] = None,
        page: int = 1,
        per_page: int = 20,
    ) -> Tuple[List[LoadOffer], int, int, int, int]:
        page = max(page, 1)
        per_page = min(max(per_page, 1), 100)
        conditions = [LoadOffer.transporter_id == transporter_id, LoadOffer.deleted.is_(False)]
        if statuses:
            conditions.append(LoadOffer.status.in_(statuses))

        stmt = (
            select(LoadOffer)
            .where(*conditions)
            .options(selectinload(LoadOffer.containers), selectinload(LoadOffer.ship))
            .order_by(LoadOffer.id.desc())
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        count_stmt = select(func.count(LoadOffer.id)).where(*conditions)

        def action():
            return list(self.db.scalars(stmt).all()), (self.db.scalar(count_stmt) or 0)

        items, total = self._execute(action)
        pages = (total + per_page - 1) // per_page if total else 0
        return items, total, page, per_page, pages

    def container_ids_in_open_offers(self, ship_id: int) -> Set[int]:
        """Containers already being offered (OFFERED) or won (ACCEPTED) on this ship."""
        stmt = (
            select(LoadOfferContainer.container_id)
            .join(LoadOffer, LoadOffer.id == LoadOfferContainer.load_offer_id)
            .where(
                LoadOffer.ship_id == ship_id,
                LoadOffer.deleted.is_(False),
                LoadOffer.status.in_(OPEN_OR_WON),
            )
        )
        return set(self._execute(lambda: self.db.scalars(stmt).all()))

    def container_ids_in_ship_items(self, ship_id: int) -> Set[int]:
        stmt = (
            select(ShipItemContainer.container_id)
            .join(ShipItem, ShipItem.id == ShipItemContainer.ship_item_id)
            .where(ShipItem.ship_id == ship_id, ShipItem.deleted.is_(False))
        )
        return set(self._execute(lambda: self.db.scalars(stmt).all()))

    def active_container_ids(self, ship_id: int) -> Set[int]:
        stmt = select(Container.id).where(Container.ship_id == ship_id, Container.deleted.is_(False))
        return set(self._execute(lambda: self.db.scalars(stmt).all()))

    def transporter_ids_in_group(self, group_key: str) -> Set[int]:
        stmt = select(LoadOffer.transporter_id).where(LoadOffer.group_key == group_key)
        return set(self._execute(lambda: self.db.scalars(stmt).all()))

    def open_offers_overlapping(self, ship_id: int, container_ids: Iterable[int], exclude_group: str) -> List[LoadOffer]:
        """OFFERED offers in other groups of the ship that contain any of these containers."""
        ids = list(container_ids)
        if not ids:
            return []
        sub = select(LoadOfferContainer.load_offer_id).where(LoadOfferContainer.container_id.in_(ids))
        stmt = (
            select(LoadOffer)
            .where(
                LoadOffer.ship_id == ship_id,
                LoadOffer.status == LoadOfferStatusEnum.OFFERED,
                LoadOffer.group_key != exclude_group,
                LoadOffer.id.in_(sub),
            )
            .order_by(LoadOffer.id)
            .with_for_update()
        )
        return self._execute(lambda: list(self.db.scalars(stmt).all()))

    # ---------- bulk writes ----------

    def expire_due(self, now: Optional[datetime] = None) -> List[Tuple[int, str, int]]:
        """Mark OFFERED offers past their deadline as EXPIRED. Returns (offer_id, group_key, ship_id)."""
        now = now or datetime.now(timezone.utc)
        stmt = (
            update(LoadOffer)
            .where(LoadOffer.status == LoadOfferStatusEnum.OFFERED, LoadOffer.expires_at < now)
            .values(status=LoadOfferStatusEnum.EXPIRED, responded_at=None)
            .returning(LoadOffer.id, LoadOffer.group_key, LoadOffer.ship_id)
            .execution_options(synchronize_session=False)
        )

        def action():
            rows = [(r[0], r[1], r[2]) for r in self.db.execute(stmt).all()]
            if not self._in_transaction:
                self.db.commit()
            return rows

        return self._execute(action)

    def cancel_open_for_ship(self, ship_id: int) -> List[int]:
        stmt = (
            update(LoadOffer)
            .where(LoadOffer.ship_id == ship_id, LoadOffer.status == LoadOfferStatusEnum.OFFERED)
            .values(status=LoadOfferStatusEnum.CANCELLED, responded_at=datetime.now(timezone.utc))
            .returning(LoadOffer.id)
            .execution_options(synchronize_session=False)
        )

        def action():
            ids = list(self.db.scalars(stmt).all())
            if not self._in_transaction:
                self.db.commit()
            return ids

        return self._execute(action)

    # ---------- history ----------

    def on_time_stats(self, organization_ids: List[int], since: datetime) -> Dict[int, Dict[str, int]]:
        """
        Delivered ship items per transporter and how many were delivered on/before ship.delivery_date.
        ShipItem has no delivered_at column, so updated_at of a DELIVERED item is used as the delivery time.
        """
        if not organization_ids:
            return {}
        on_time = func.sum(case((ShipItem.updated_at <= Ship.delivery_date, 1), else_=0))
        stmt = (
            select(ShipItem.transporter_id, func.count(ShipItem.id), on_time)
            .join(Ship, Ship.id == ShipItem.ship_id)
            .where(
                ShipItem.transporter_id.in_(organization_ids),
                ShipItem.status == ShipItemStatusEnum.DELIVERED,
                ShipItem.deleted.is_(False),
                ShipItem.updated_at >= since,
            )
            .group_by(ShipItem.transporter_id)
        )
        rows = self._execute(lambda: self.db.execute(stmt).all())
        return {r[0]: {"delivered": int(r[1] or 0), "on_time": int(r[2] or 0)} for r in rows}
