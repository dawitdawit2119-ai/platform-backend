"""
Ship item lifecycle after the commission is paid: picked up -> documents -> delivered
(+ manual driver checkpoints).

Single home for the business rules and hooks (demurrage clocks, finance payable, tracking
milestones, ship status sync, notifications). Used by the transporter endpoints in
src/api/endpoints/ship_item.py and the driver app endpoints in src/api/endpoints/driver_app.py.

Every action is two steps:

    outcome = mark_picked_up(db, ship_item, actor)          # validates + commits
    await run_post_commit(db, outcome, sqs_client)          # hooks / SQS after the commit

The caller loads the ship item and checks ownership first (each surface keeps its own 404),
then passes the loaded item in.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.db.unit_of_work import unit_of_work
from src.core.exceptions import CustomHTTPException
from src.core.file_utils import validate_extension_from_filename
from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum
from src.domain.enums.tracking import MilestoneSourceEnum, MilestoneTypeEnum
from src.domain.ship_status import ACTIVE_SHIP_STATUSES, sync_ship_status
from src.models.models import Container, ShipItem, ShipItemDocument
from src.repositories.container_repository import ContainerRepository
from src.repositories.ship_item_container_repository import ShipItemContainerRepository
from src.repositories.ship_item_document_repository import ShipItemDocumentRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.repositories.ship_repository import ShipRepository
from src.services import demurrage_service, finance_hooks
from src.services.document import DocumentService
from src.services.tracking import hooks as tracking_hooks

ACTION_PICKED_UP = "picked_up"
ACTION_DOCUMENT_UPLOADED = "document_uploaded"
ACTION_DELIVERED = "delivered"
ACTION_CHECKPOINT = "checkpoint"

# Item statuses in which documents may be uploaded / the item may be delivered.
# STARTED kept for backward compatibility (items started before the picked_up step existed).
IN_PROGRESS_ITEM_STATUSES = (ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP)
CHECKPOINT_ALLOWED_STATUSES = IN_PROGRESS_ITEM_STATUSES


# --------------------------------------------------------------------------- actor / outcome

@dataclass(frozen=True)
class LifecycleActor:
    """Who performs a lifecycle action. Exactly one of user_id / driver_id is normally set."""
    organization_id: int                      # transporter organization
    user_id: Optional[int] = None             # transporter user (web)
    driver_id: Optional[int] = None           # driver (mobile app)
    display_name: Optional[str] = None        # e.g. driver name, for milestone notes

    @classmethod
    def transporter_user(cls, organization_id: int, user_id: Optional[int]) -> "LifecycleActor":
        return cls(organization_id=organization_id, user_id=user_id)

    @classmethod
    def driver(cls, organization_id: int, driver_id: int, display_name: Optional[str] = None) -> "LifecycleActor":
        return cls(organization_id=organization_id, driver_id=driver_id, display_name=display_name)

    @property
    def is_driver(self) -> bool:
        return self.driver_id is not None

    def note(self) -> str:
        if self.is_driver:
            name = f" ({self.display_name})" if self.display_name else ""
            return f"By driver #{self.driver_id}{name} via driver app"
        return f"By transporter user #{self.user_id}" if self.user_id else "By transporter"


@dataclass
class LifecycleOutcome:
    action: str
    actor: LifecycleActor
    ship_item: ShipItem
    ship_item_id: int
    ship_id: int
    old_ship_status: Optional[ShipStatusEnum] = None
    new_ship_status: Optional[ShipStatusEnum] = None
    document: Optional[ShipItemDocument] = None
    milestone_id: Optional[int] = None
    pending_messages: List[Dict[str, Any]] = field(default_factory=list)  # SQS bodies to publish after commit
    action_details: Dict[str, Any] = field(default_factory=dict)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    note: Optional[str] = None

    @property
    def ship_status_changed(self) -> bool:
        return self.old_ship_status != self.new_ship_status


def _repos(db: Session, actor: LifecycleActor):
    kw = dict(db=db, organization_id=None, tenant_enabled=False, current_user_id=actor.user_id)
    return ShipItemRepository(**kw), ShipRepository(**kw)


# --------------------------------------------------------------------------- delivery documents

@dataclass
class DocumentRequirement:
    document_type: ShipItemDocumentTypeEnum
    container_id: Optional[int] = None        # None = ship item level document
    container_number: Optional[str] = None
    fulfilled: bool = False
    document_id: Optional[int] = None

    def missing_message(self) -> str:
        if self.container_id is not None:
            return (f"Document type {self.document_type.value} not fulfilled "
                    f"for returning container {self.container_id}")
        return f"Document type {self.document_type.value} not fulfilled"


def delivery_requirements(db: Session, ship_item_id: int) -> List[DocumentRequirement]:
    """
    Documents required before an item can be marked delivered, in the order they are checked:
    container interchange document for every returning container, then proof of delivery and
    proof of delivery of documents (ship item level, i.e. container_id NULL). Only non-deleted
    APPROVED documents count (uploads by the transporter / driver are approved on upload).
    """
    containers: List[Container] = ContainerRepository(
        db=db, organization_id=None, tenant_enabled=False
    ).get_containers_for_ship_item(ship_item_id=ship_item_id)
    docs = db.scalars(
        select(ShipItemDocument).where(
            ShipItemDocument.ship_item_id == ship_item_id,
            ShipItemDocument.deleted.is_(False),
            ShipItemDocument.status == DocumentStatusEnum.APPROVED,
        ).order_by(ShipItemDocument.id.desc())
    ).all()

    def find(doc_type, container_id):
        return next((d for d in docs if d.document_type == doc_type and d.container_id == container_id), None)

    reqs: List[DocumentRequirement] = []
    for container in containers:
        if container.is_returning:
            reqs.append(DocumentRequirement(
                ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT, container.id, container.container_number))
    reqs.append(DocumentRequirement(ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY))
    reqs.append(DocumentRequirement(ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT))
    for r in reqs:
        doc = find(r.document_type, r.container_id)
        r.fulfilled = doc is not None
        r.document_id = doc.id if doc else None
    return reqs


# --------------------------------------------------------------------------- picked up

def mark_picked_up(db: Session, ship_item: ShipItem, actor: LifecycleActor) -> LifecycleOutcome:
    """STARTED -> PICKED_UP. Stops the port demurrage clock and syncs the ship status. Commits."""
    repo, ship_repo = _repos(db, actor)

    if ship_item.status != ShipItemStatusEnum.STARTED:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot mark ship item as picked up with status {ship_item.status.value}. Required status: started",
            code="SHIP_ITEM_RESTRICTED_STATUS",
        )

    if not ship_item.truck_id or not ship_item.driver_id:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Truck and driver must be assigned before marking ship item as picked up",
            code="SHIP_ITEM_TRUCK_DRIVER_REQUIRED",
        )

    ship_item_id = ship_item.id
    with unit_of_work(repo, ship_repo):
        ship_item = repo.update(id=ship_item_id, obj_in={"status": ShipItemStatusEnum.PICKED_UP})
        # Loaded at the port: stop the port demurrage clock (no-op without free-time setup)
        picked_up_at = ship_item.updated_at
        for container in ship_item.containers:
            demurrage_service.on_container_gate_out(db, container.id, picked_up_at)
        old_status, new_status = sync_ship_status(ship_item.ship_id, ship_repo, repo)

    return LifecycleOutcome(
        action=ACTION_PICKED_UP, actor=actor, ship_item=ship_item, ship_item_id=ship_item_id,
        ship_id=ship_item.ship_id, old_ship_status=old_status, new_ship_status=new_status,
    )


# --------------------------------------------------------------------------- documents

async def upload_document(
    db: Session,
    ship_item: ShipItem,
    actor: LifecycleActor,
    *,
    document_type: ShipItemDocumentTypeEnum,
    file: UploadFile,
    container_id: Optional[int] = None,
) -> LifecycleOutcome:
    """
    Upload a delivery document (approved on upload). Replaces earlier documents of the same type
    (container level: same container; item level: every document of that type). An interchange
    document stops the detention clock of the returning container(s). Commits.
    """
    repo_ship_item, repo_ship = _repos(db, actor)
    kw = dict(db=db, organization_id=None, tenant_enabled=False, current_user_id=actor.user_id)
    repo_document = ShipItemDocumentRepository(**kw)
    repo_container = ContainerRepository(**kw)
    repo_ship_item_container = ShipItemContainerRepository(**kw)
    ship_item_id = ship_item.id

    # Validate ship item status before allowing document upload
    if ship_item.status not in IN_PROGRESS_ITEM_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Document upload is only allowed after ship item has started. "
                f"Current ship item status: {ship_item.status.value}. "
                "Required status: started or picked_up"
            ),
        )

    # Validate ship status before allowing document upload
    ship = repo_ship.get(ship_item.ship_id)
    if ship.status not in ACTIVE_SHIP_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Document upload is only allowed while the shipment is active. "
                f"Current ship status: {ship.status.value}. "
                f"Allowed statuses: {', '.join(s.value for s in ACTIVE_SHIP_STATUSES)}"
            ),
        )

    # Validate file extension
    file_ext = validate_extension_from_filename(file.filename)

    # Validate container rules if container_id is provided
    if container_id:
        container = repo_container.get(container_id)

        # Verify container belongs to this ship item
        container_link_id = repo_ship_item_container.get_id(
            ship_item_id=ship_item_id,
            container_id=container_id,
        )

        if not container_link_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Container {container_id} does not belong to ship item {ship_item_id}",
            )

        # Extra rule for container interchange documents
        if (
            document_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT
            and not container.is_returning
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Container is not returning",
            )

    # Upload first, so a failed upload never removes the previous document
    file_path = str(await DocumentService.save_on_aws(file=file))

    with unit_of_work(repo_document, repo_ship_item):
        if container_id:
            # Container level upload - replace documents of this type for this specific container
            existing_docs = [
                doc for doc in ship_item.ship_item_documents
                if doc.container_id == container_id and doc.document_type == document_type and not doc.deleted
            ]
        else:
            # Ship level upload - replace ALL documents of this type (both ship level and container level)
            existing_docs = [
                doc for doc in ship_item.ship_item_documents
                if doc.document_type == document_type and not doc.deleted
            ]
        replaced_ids = [d.id for d in existing_docs]
        for existing_doc in existing_docs:
            repo_document.soft_delete(existing_doc.id)

        doc = repo_document.create({
            "document_type": document_type,
            "file_path": file_path,
            "ship_id": ship_item.ship_id,
            "ship_item_id": ship_item_id,
            "file_ext": file_ext,
            "status": DocumentStatusEnum.APPROVED,
            "container_id": container_id,
            # stamped with the transporter's organization (also for driver uploads)
            "organization_id": actor.organization_id,
        })

        # Interchange document = empty container returned: stop the detention clock
        if document_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT:
            targets = [container_id] if container_id else [c.id for c in ship_item.containers if c.is_returning]
            for cid in targets:
                demurrage_service.on_empty_container_returned(db, cid, doc.created_at)

    return LifecycleOutcome(
        action=ACTION_DOCUMENT_UPLOADED, actor=actor, ship_item=ship_item, ship_item_id=ship_item_id,
        ship_id=ship_item.ship_id, old_ship_status=ship.status, new_ship_status=ship.status, document=doc,
        action_details={"document_type": document_type.value, "container_id": container_id,
                        "replaced_document_ids": replaced_ids},
    )


# --------------------------------------------------------------------------- delivered

def mark_delivered(db: Session, ship_item: ShipItem, actor: LifecycleActor) -> LifecycleOutcome:
    """
    STARTED / PICKED_UP -> DELIVERED once every required document is uploaded. Releases the truck
    and driver; creates the transporter payable / shipper invoice line; syncs the ship status. Commits.
    """
    repo_ship_item, repo_ship = _repos(db, actor)
    ship_item_id = ship_item.id

    if ship_item.status == ShipItemStatusEnum.DELIVERED:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ship item is already delivered")
    if ship_item.status not in IN_PROGRESS_ITEM_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ship item is not in STARTED or PICKED_UP status")

    for requirement in delivery_requirements(db, ship_item_id):
        if not requirement.fulfilled:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=requirement.missing_message())

    # Release truck and driver so they can be assigned to other ship items
    if ship_item.truck is not None:
        ship_item.truck.assigend = False
    if ship_item.driver is not None:
        ship_item.driver.assigend = False

    # Status change, transporter payable and shipper invoice line commit together
    with unit_of_work(repo_ship_item, repo_ship):
        repo_ship_item.update(id=ship_item_id, obj_in={"status": ShipItemStatusEnum.DELIVERED})
        payable = finance_hooks.on_ship_item_delivered(db, ship_item_id)
        old_ship_status, new_ship_status = sync_ship_status(ship_item.ship_id, repo_ship, repo_ship_item)

    return LifecycleOutcome(
        action=ACTION_DELIVERED, actor=actor, ship_item=ship_item, ship_item_id=ship_item_id,
        ship_id=ship_item.ship_id, old_ship_status=old_ship_status, new_ship_status=new_ship_status,
        pending_messages=list(getattr(payable, "_pending_messages", None) or []),
    )


# --------------------------------------------------------------------------- checkpoint

def record_checkpoint(
    db: Session,
    ship_item: ShipItem,
    actor: LifecycleActor,
    *,
    note: str,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    occurred_at: Optional[datetime] = None,
) -> LifecycleOutcome:
    """Manual milestone on the shipment timeline (e.g. "At Galafi, waiting"). Commits."""
    if ship_item.status not in CHECKPOINT_ALLOWED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Checkpoints can only be recorded while the trip is in progress. Current status: {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS",
        )
    full_note = f"{note.strip()} — {actor.note()}"[:500]
    try:
        milestone_id = tracking_hooks.record_item_milestone(
            db, ship_item, MilestoneTypeEnum.MANUAL, MilestoneSourceEnum.MANUAL,
            occurred_at=occurred_at, latitude=latitude, longitude=longitude, note=full_note,
            created_by=actor.user_id, use_truck_position=latitude is None,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return LifecycleOutcome(
        action=ACTION_CHECKPOINT, actor=actor, ship_item=ship_item, ship_item_id=ship_item.id,
        ship_id=ship_item.ship_id, milestone_id=milestone_id, latitude=latitude, longitude=longitude,
        note=note.strip()[:500],
    )


# --------------------------------------------------------------------------- after commit

def _latest_milestone_id(db: Session, ship_item_id: int, mtype: MilestoneTypeEnum) -> Optional[int]:
    from src.models.tracking import ShipmentMilestone

    return db.scalar(
        select(ShipmentMilestone.id)
        .where(ShipmentMilestone.ship_item_id == ship_item_id, ShipmentMilestone.type == mtype,
               ShipmentMilestone.deleted.is_(False))
        .order_by(ShipmentMilestone.occurred_at.desc(), ShipmentMilestone.id.desc())
        .limit(1)
    )


def _note_system_milestone(db: Session, outcome: LifecycleOutcome, mtype: MilestoneTypeEnum) -> None:
    """Stamp who did it on the milestone the tracking hook just recorded (best-effort)."""
    from src.models.tracking import ShipmentMilestone

    try:
        mid = _latest_milestone_id(db, outcome.ship_item_id, mtype)
        if mid is None:
            return
        outcome.milestone_id = mid
        db.execute(
            update(ShipmentMilestone)
            .where(ShipmentMilestone.id == mid, ShipmentMilestone.note.is_(None))
            .values(note=outcome.actor.note()[:500])
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error(f"ship_item_lifecycle: milestone note for item {outcome.ship_item_id} failed: {exc}")


def _record_driver_action(db: Session, outcome: LifecycleOutcome) -> None:
    from src.models.driver_app import DriverActionLog

    try:
        db.add(DriverActionLog(
            driver_id=outcome.actor.driver_id,
            organization_id=outcome.actor.organization_id,
            ship_item_id=outcome.ship_item_id,
            action=outcome.action,
            milestone_id=outcome.milestone_id,
            ship_item_document_id=outcome.document.id if outcome.document is not None else None,
            latitude=outcome.latitude,
            longitude=outcome.longitude,
            note=outcome.note,
            details=outcome.action_details or None,
        ))
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error(f"ship_item_lifecycle: driver action log for item {outcome.ship_item_id} failed: {exc}")


def _ship_completed_email(db: Session, ship_id: int) -> Dict[str, Any]:
    ship = ShipRepository(db=db, organization_id=None, tenant_enabled=False).get(id=ship_id)
    return {
        "job_type": "send_ship_completed_email",
        "payload": {
            "to_email": ship.shipper.email,
            "shipper_name": ship.shipper.name,
            "ship_tracking_number": ship.tracking_number,
            "ship_item_count": len(ship.ship_items),
            "origin": ship.origin.value,
            "destination": ship.destination.value,
            "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
        },
    }


async def run_post_commit(db: Session, outcome: LifecycleOutcome, sqs_client) -> None:
    """
    Side effects after the action committed: SQS messages, tracking hooks, ship status
    notifications, the completion email and (for drivers) the driver action log.
    """
    from src.notifications.hooks import on_ship_status_changed

    for message in outcome.pending_messages:
        await sqs_client.publish_message(message_body=message)

    if outcome.action == ACTION_PICKED_UP:
        tracking_hooks.on_ship_item_picked_up(db, outcome.ship_item_id, user_id=outcome.actor.user_id)
        _note_system_milestone(db, outcome, MilestoneTypeEnum.PICKED_UP)
    elif outcome.action == ACTION_DELIVERED:
        tracking_hooks.on_ship_item_delivered(db, outcome.ship_item_id, user_id=outcome.actor.user_id)
        _note_system_milestone(db, outcome, MilestoneTypeEnum.DELIVERED)

    if outcome.actor.is_driver:
        _record_driver_action(db, outcome)

    if outcome.ship_status_changed:
        await on_ship_status_changed(outcome.ship_id, outcome.old_ship_status, outcome.new_ship_status,
                                     sqs_client=sqs_client)
        if outcome.new_ship_status == ShipStatusEnum.COMPLETED:
            # Push SQS job for shipper notification
            await sqs_client.publish_message(message_body=_ship_completed_email(db, outcome.ship_id))
