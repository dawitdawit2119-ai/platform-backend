from __future__ import annotations
from typing import Any, Dict, List
from datetime import datetime, timezone
import asyncio

from src.core.app_logging import logger
from src.core.settings.settings import settings
from src.jobs.base import Job
from src.services.gps_client import GPS51Client
from src.repositories.truck_repository import TruckRepository
from src.repositories.location_log_repository import LocationLogRepository
from src.repositories.gps_client_state_repository import GpsClientStateRepository
from src.models.models import LocationLog
from src.api.schemas.location_log import LatLng

def ms_to_datetime(ms: int) -> datetime:
    """Convert GPS51 milliseconds timestamp to timezone-aware datetime (UTC)."""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


class ShipmentGpsTracker(Job):
    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Starting Shipment GPS Tracker job -> {payload}")

        # All synchronous DB + GPS logic will run in a separate thread
        def sync_job():
            from src.core.db.session import SessionLocal
            # Use a fresh session for this job
            with SessionLocal() as db:
                # Repositories with this session
                truck_repo = TruckRepository(db=db, tenant_enabled=False)
                location_repo = LocationLogRepository(db=db, tenant_enabled=False)
                gps_state_repo = GpsClientStateRepository(db=db, tenant_enabled=False)

                # ----------------------------------
                # Get trucks + external device IDs
                # ----------------------------------
                truck_devices = truck_repo.get_truck_external_device_ids()
                if not truck_devices:
                    logger.info("No trucks with active GPS devices found.")
                    return

                device_to_truck = {
                    item["external_device_id"]: item["truck_id"]
                    for item in truck_devices
                }
                device_ids: List[str] = list(device_to_truck.keys())

                logger.info(f"Fetching GPS data for {len(device_ids)} devices")

                # ----------------------------------
                # Initialize GPS client with injected repository
                # ----------------------------------
                gps_client = GPS51Client(
                    username=settings.gps51_username,
                    password=settings.gps51_password,
                    gps_repo=gps_state_repo,  # inject repo
                )

                # ----------------------------------
                # Fetch latest positions
                # ----------------------------------
                result = gps_client.get_last_positions(device_ids=device_ids)
                records = result.get("records", [])
                if not records:
                    logger.info("No GPS records returned.")
                    return

                # ----------------------------------
                # Convert to ORM objects
                # ----------------------------------
                locations: List[LocationLog] = []
                for record in records:
                    device_id = record["deviceid"]
                    truck_id = device_to_truck.get(device_id)
                    if not truck_id:
                        continue  # safety

                    location = LocationLog(
                        truck_id=truck_id,
                        device_id=device_id,
                        latitude=record["callat"],
                        longitude=record["callon"],
                        coords=LatLng(latitude=record["callat"], longitude=record["callon"]),
                        speed=record.get("speed"),
                        direction=record.get("course"),
                        is_moving=bool(record.get("moving", 0)),
                        accuracy_radius=record.get("radius"),
                        parking=not bool(record.get("moving", 0)),
                        park_duration=record.get("parkduration"),
                        total_distance=int(record.get("totaldistance", 0)),
                        gps_time=ms_to_datetime(record["devicetime"]),
                        server_arrived_time=ms_to_datetime(record["arrivedtime"]),
                        update_time=ms_to_datetime(record["updatetime"]),
                        valid_position_time=ms_to_datetime(record["validpoistiontime"]),
                        raw_payload=record,
                    )
                    locations.append(location)

                # ----------------------------------
                # Bulk insert using ORM
                # ----------------------------------
                if locations:
                    location_repo.bulk_insert(locations)
                    logger.info(f"Inserted {len(locations)} location logs")

        def tracking_job() -> List[dict]:
            # Geofence milestones, alerts and ETAs for the new points. Runs even when this poll
            # returned nothing (stops / late checks advance with time). Separate session and
            # transaction: a failure here never loses the inserted locations.
            from src.core.db.session import SessionLocal
            from src.services.tracking.pipeline import process_new_locations
            with SessionLocal() as db:
                try:
                    return process_new_locations(db)
                except Exception as exc:
                    db.rollback()
                    logger.exception(f"Tracking pipeline failed: {exc}")
                    return []

        # Run synchronous DB/GPS logic in a worker thread
        try:
            await asyncio.to_thread(sync_job)
        finally:
            messages = await asyncio.to_thread(tracking_job)

        if messages:
            from src.aws_sqs_client.sqs_client import SQSClient
            try:
                async with SQSClient() as sqs_client:
                    for message in messages:
                        await sqs_client.publish_message(message_body=message)
            except Exception as exc:
                logger.error(f"Failed to publish {len(messages)} tracking notifications: {exc}")

