from typing import List, Dict
from sqlalchemy import select
from src.models.models import Truck, GPSDevice
from src.repositories.base_repository import BaseRepository


class TruckRepository(BaseRepository[Truck]):
    model = Truck

    def get_truck_external_device_ids(self) -> List[Dict[str, str]]:
        """
        Returns all trucks with their GPS external device IDs.
        Only returns:
            - truck_id
            - external_device_id
        """

        stmt = (
            select(
                Truck.id.label("truck_id"),
                GPSDevice.external_device_id.label("external_device_id"),
            )
            .join(GPSDevice, Truck.gps_device_id == GPSDevice.id)
            .where(
                Truck.deleted.is_(False),
                GPSDevice.deleted.is_(False),
                GPSDevice.status.is_(True),          # only active devices
                Truck.gps_device_id.is_not(None),
            )
        )

        def action():
            rows = self.db.execute(stmt).all()
            return [
                {
                    "truck_id": row.truck_id,
                    "external_device_id": row.external_device_id,
                }
                for row in rows
            ]

        return self._execute(action)
