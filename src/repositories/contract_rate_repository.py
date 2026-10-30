from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import or_, select, update

from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.pricing import ContractRateStatusEnum
from src.models.pricing import ContractRate
from src.repositories.base_repository import BaseRepository


class ContractRateRepository(BaseRepository[ContractRate]):
    model = ContractRate

    def _active_conditions(self, as_of: datetime):
        return [
            ContractRate.deleted.is_(False),
            ContractRate.status == ContractRateStatusEnum.ACTIVE,
            ContractRate.valid_from <= as_of,
            or_(ContractRate.valid_to.is_(None), ContractRate.valid_to >= as_of),
        ]

    def find_active(
        self,
        shipper_id: int,
        origin: LocationEnum,
        destination: LocationEnum,
        container_size: ContainerSizeEnum,
        as_of: Optional[datetime] = None,
    ) -> List[ContractRate]:
        """Active contract rates for shipper + route + size. Transporter-specific ones first, then cheapest."""
        as_of = as_of or datetime.now(timezone.utc)
        stmt = (
            select(ContractRate)
            .where(
                ContractRate.shipper_id == shipper_id,
                ContractRate.origin == origin,
                ContractRate.destination == destination,
                ContractRate.container_size == container_size,
                *self._active_conditions(as_of),
            )
            .order_by(ContractRate.transporter_id.is_(None), ContractRate.price.asc(), ContractRate.id.desc())
        )
        return self._execute(lambda: list(self.db.scalars(stmt).all()))

    def overlapping_exists(
        self,
        shipper_id: int,
        transporter_id: Optional[int],
        origin: LocationEnum,
        destination: LocationEnum,
        container_size: ContainerSizeEnum,
        valid_from: datetime,
        valid_to: Optional[datetime],
        exclude_id: Optional[int] = None,
    ) -> bool:
        """Another ACTIVE contract for the same shipper/transporter/route/size with an overlapping period."""
        conditions = [
            ContractRate.deleted.is_(False),
            ContractRate.status == ContractRateStatusEnum.ACTIVE,
            ContractRate.shipper_id == shipper_id,
            ContractRate.origin == origin,
            ContractRate.destination == destination,
            ContractRate.container_size == container_size,
            (ContractRate.transporter_id.is_(None) if transporter_id is None
             else ContractRate.transporter_id == transporter_id),
            or_(ContractRate.valid_to.is_(None), ContractRate.valid_to >= valid_from),
        ]
        if valid_to is not None:
            conditions.append(ContractRate.valid_from <= valid_to)
        if exclude_id is not None:
            conditions.append(ContractRate.id != exclude_id)
        stmt = select(ContractRate.id).where(*conditions).limit(1)
        return self._execute(lambda: self.db.scalar(stmt)) is not None

    def expire_past_contracts(self) -> int:
        now = datetime.now(timezone.utc)
        stmt = (
            update(ContractRate)
            .where(
                ContractRate.status == ContractRateStatusEnum.ACTIVE,
                ContractRate.valid_to.is_not(None),
                ContractRate.valid_to < now,
            )
            .values(status=ContractRateStatusEnum.EXPIRED)
            .execution_options(synchronize_session=False)
        )

        def action():
            result = self.db.execute(stmt)
            if not self._in_transaction:
                self.db.commit()
            return result.rowcount or 0

        return self._execute(action)
