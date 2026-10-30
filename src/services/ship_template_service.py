"""
Shipment templates for regular routes (repeat bookings).

A shipper saves origin / destination / facilities / shipment details / container specs (+ default
clearing agent and insurance product) once, then creates a ship from it with just the dates.

create_ship_from_template does exactly what POST /ship/ does (approved TRADE_LICENCE +
AUTHORISED_CONTACT_PERSON_COMPANY_ID required, generate_tracking_number, status CREATED), plus the
containers (validated with the same ContainerCreate schema and duplicate-number rules as
/container and /ship/{id}/containers), the clearing agent link and optional insurance opt-in,
all in ONE transaction owned by the endpoint. The shipment-created email is published by the
endpoint after commit. The price is NOT requested (BL / packing list must still be uploaded).
"""
from __future__ import annotations

import json
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.schemas.container import ContainerCreate
from src.api.schemas.ship import ShipmentDetails
from src.api.schemas.ship_templates import TemplateContainerSpec
from src.core.exceptions import CustomHTTPException
from src.core.settings.claims_settings import claims_settings
from src.core.tracking_utils import generate_tracking_number
from src.domain.enums.container import ContainerStatusEnum
from src.domain.enums.document import DocumentStatusEnum, DocumentTypeEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.user import UserTypeEnum
from src.models.claims import ShipTemplate
from src.models.compliance import ShipClearingAgent
from src.models.models import Container, Ship
from src.services.ship_access import ACCESS_SHIPPER, Caller, authorize_ship, get_active_clearing_agent

REQUIRED_SHIPPER_DOCUMENTS = [
    DocumentTypeEnum.TRADE_LICENCE,
    DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _bad(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_400_BAD_REQUEST, message, code=code)


def _not_found(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, message, code=code)


def _conflict(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_409_CONFLICT, message, code=code)


def _shipper_org(caller: Caller) -> int:
    if caller.role != UserTypeEnum.SHIPPER.value:
        raise CustomHTTPException(status.HTTP_403_FORBIDDEN, "Only shippers can use shipment templates",
                                  code="FORBIDDEN")
    if caller.organization_id is None:
        raise _bad("Organization ID not found in token.", "INVALID_TENANT")
    return caller.organization_id


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------
def get_template_for(db: Session, caller: Caller, template_id: int, lock: bool = False) -> ShipTemplate:
    org = _shipper_org(caller)
    stmt = select(ShipTemplate).where(
        ShipTemplate.id == template_id,
        ShipTemplate.organization_id == org,
        ShipTemplate.deleted.is_(False),
    )
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    template = db.scalars(stmt).first()
    if template is None:
        raise _not_found("Shipment template not found", "SHIP_TEMPLATE_NOT_FOUND")
    return template


def _check_name_free(db: Session, org: int, name: str, exclude_id: Optional[int] = None) -> None:
    stmt = select(func.count(ShipTemplate.id)).where(
        ShipTemplate.organization_id == org,
        ShipTemplate.deleted.is_(False),
        func.lower(ShipTemplate.name) == name.lower(),
    )
    if exclude_id is not None:
        stmt = stmt.where(ShipTemplate.id != exclude_id)
    if db.scalar(stmt):
        raise _conflict(f"A template named '{name}' already exists", "SHIP_TEMPLATE_NAME_EXISTS")


def _check_refs(db: Session, clearing_agent_id: Optional[int], insurance_product_id: Optional[int]) -> None:
    if clearing_agent_id is not None:
        from src.services.customs_service import get_clearing_agent_org
        get_clearing_agent_org(db, clearing_agent_id)
    if insurance_product_id is not None:
        from src.services.quote_service import get_active_product
        get_active_product(db, insurance_product_id)


def _dump_specs(specs) -> List[Dict[str, Any]]:
    return [s.model_dump(mode="json") for s in (specs or [])]


def _dump(model) -> Optional[Dict[str, Any]]:
    return model.model_dump(mode="json") if model is not None else None


def create_template(db: Session, caller: Caller, payload) -> ShipTemplate:
    """payload: ShipTemplateCreate."""
    org = _shipper_org(caller)
    count = db.scalar(select(func.count(ShipTemplate.id)).where(
        ShipTemplate.organization_id == org, ShipTemplate.deleted.is_(False)
    )) or 0
    if count >= claims_settings.max_templates_per_organization:
        raise _bad(f"At most {claims_settings.max_templates_per_organization} templates per organization",
                   "SHIP_TEMPLATE_LIMIT")
    _check_name_free(db, org, payload.name)
    _check_refs(db, payload.default_clearing_agent_id, payload.default_insurance_product_id)
    template = ShipTemplate(
        organization_id=org,
        name=payload.name,
        origin=payload.origin,
        destination=payload.destination,
        pickup_facility=_dump(payload.pickup_facility),
        delivery_facility=_dump(payload.delivery_facility),
        shipment_details=_dump(payload.shipment_details),
        container_specs=_dump_specs(payload.container_specs),
        default_clearing_agent_id=payload.default_clearing_agent_id,
        default_insurance_product_id=payload.default_insurance_product_id,
        notes=payload.notes,
        use_count=0,
        created_by_user_id=caller.user_id,
    )
    db.add(template)
    db.flush()
    return template


_JSON_FIELDS = ("pickup_facility", "delivery_facility", "shipment_details")
_PLAIN_FIELDS = ("origin", "destination", "default_clearing_agent_id", "default_insurance_product_id", "notes")


def update_template(db: Session, caller: Caller, template_id: int, payload) -> ShipTemplate:
    """payload: ShipTemplateUpdate. Fields sent as null are cleared (except name / origin / destination)."""
    template = get_template_for(db, caller, template_id, lock=True)
    fields = payload.model_fields_set
    if "name" in fields:
        if not payload.name:
            raise _bad("name cannot be empty", "INVALID_TEMPLATE_NAME")
        _check_name_free(db, template.organization_id, payload.name, exclude_id=template.id)
        template.name = payload.name
    for key in ("origin", "destination"):
        if key in fields and getattr(payload, key) is None:
            raise _bad(f"{key} cannot be empty", "INVALID_TEMPLATE_FIELD")
    _check_refs(
        db,
        payload.default_clearing_agent_id if "default_clearing_agent_id" in fields else None,
        payload.default_insurance_product_id if "default_insurance_product_id" in fields else None,
    )
    for key in _PLAIN_FIELDS:
        if key in fields:
            setattr(template, key, getattr(payload, key))
    for key in _JSON_FIELDS:
        if key in fields:
            setattr(template, key, _dump(getattr(payload, key)))
    if "container_specs" in fields:
        template.container_specs = _dump_specs(payload.container_specs)
    db.flush()
    return template


def delete_template(db: Session, caller: Caller, template_id: int) -> None:
    template = get_template_for(db, caller, template_id, lock=True)
    template.deleted = True
    db.flush()


def list_templates(
    db: Session, caller: Caller, page: int, per_page: int,
    name: Optional[str] = None, origin=None, destination=None,
) -> Tuple[List[ShipTemplate], int, int]:
    org = _shipper_org(caller)
    stmt = select(ShipTemplate).where(ShipTemplate.organization_id == org, ShipTemplate.deleted.is_(False))
    if name:
        stmt = stmt.where(ShipTemplate.name.ilike(f"%{name}%"))
    if origin is not None:
        stmt = stmt.where(ShipTemplate.origin == origin)
    if destination is not None:
        stmt = stmt.where(ShipTemplate.destination == destination)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = list(db.scalars(
        stmt.order_by(ShipTemplate.last_used_at.desc().nulls_last(), ShipTemplate.id.desc())
        .offset((page - 1) * per_page).limit(per_page)
    ).all())
    pages = (total + per_page - 1) // per_page if total else 0
    return items, total, pages


# ---------------------------------------------------------------------------
# Save an existing ship as a template
# ---------------------------------------------------------------------------
def _spec_key(c: Container) -> str:
    return json.dumps({
        "container_size": c.container_size.value,
        "container_type": c.container_type.value,
        "gross_weight": float(c.gross_weight),
        "gross_weight_unit": c.gross_weight_unit.value,
        "tare_weight": float(c.tare_weight) if c.tare_weight is not None else None,
        "is_returning": bool(c.is_returning),
        "recommended_truck_type": c.recommended_truck_type.value if c.recommended_truck_type else None,
        "container_details": c.container_details,
        "return_location_info": c.return_location_info,
        "sequencing_priority": c.sequencing_priority,
    }, sort_keys=True, default=str)


def _specs_from_containers(containers: List[Container]) -> List[Dict[str, Any]]:
    groups: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for c in sorted(containers, key=lambda x: x.id):
        key = _spec_key(c)
        if key in groups:
            groups[key]["quantity"] += 1
        else:
            groups[key] = {**json.loads(key), "quantity": 1}
    specs = []
    for raw in groups.values():
        try:
            specs.append(TemplateContainerSpec.model_validate(raw).model_dump(mode="json"))
        except ValidationError:
            # Legacy rows that no longer pass validation (e.g. bad container_details): keep the basics
            raw = {**raw, "container_details": None, "return_location_info": None}
            specs.append(TemplateContainerSpec.model_validate(raw).model_dump(mode="json"))
    return specs


def template_from_ship(db: Session, caller: Caller, ship_id: int, payload) -> ShipTemplate:
    """payload: ShipTemplateFromShipRequest. Own ships only."""
    org = _shipper_org(caller)
    access = authorize_ship(db, caller, ship_id, allow=(ACCESS_SHIPPER,))
    ship = access.ship
    _check_name_free(db, org, payload.name)

    specs: List[Dict[str, Any]] = []
    if payload.include_containers:
        containers = list(db.scalars(
            select(Container).where(Container.ship_id == ship.id, Container.deleted.is_(False))
        ).all())
        specs = _specs_from_containers(containers)

    shipment_details = None
    if payload.include_shipment_details and ship.shipment_details:
        details = {k: v for k, v in dict(ship.shipment_details).items()
                   if k in ("pickup_number", "delivery_number") and v}
        shipment_details = details or None

    link = get_active_clearing_agent(db, ship.id)
    insurance_product_id = None
    try:
        from src.services.quote_service import get_open_ship_insurance
        ins = get_open_ship_insurance(db, ship.id)
        insurance_product_id = ins.product_id if ins else None
    except Exception:  # noqa: BLE001
        insurance_product_id = None

    template = ShipTemplate(
        organization_id=org,
        name=payload.name,
        origin=ship.origin,
        destination=ship.destination,
        pickup_facility=dict(ship.pickup_facility) if ship.pickup_facility else None,
        delivery_facility=dict(ship.delivery_facility) if ship.delivery_facility else None,
        shipment_details=shipment_details,
        container_specs=specs,
        default_clearing_agent_id=link.clearing_agent_id if link else None,
        default_insurance_product_id=insurance_product_id,
        notes=payload.notes,
        use_count=0,
        created_by_user_id=caller.user_id,
        source_ship_id=ship.id,
    )
    db.add(template)
    db.flush()
    return template


# ---------------------------------------------------------------------------
# Create a ship from a template
# ---------------------------------------------------------------------------
def _has_required_documents(db: Session, caller: Caller, org: int) -> bool:
    from src.repositories.document_repository import DocumentRepository

    repo = DocumentRepository(db=db, organization_id=org, current_user_id=caller.user_id)
    return repo.has_required_documents(
        organization_id=org,
        document_types=REQUIRED_SHIPPER_DOCUMENTS,
        allowed_statuses=[DocumentStatusEnum.APPROVED],
    )


def _merged_shipment_details(template: ShipTemplate, override) -> Optional[Dict[str, Any]]:
    merged: Dict[str, Any] = {k: v for k, v in dict(template.shipment_details or {}).items() if v not in (None, "")}
    if override is not None:
        merged.update({k: v for k, v in override.model_dump().items() if v not in (None, "")})
    if not merged:
        return None
    try:
        return ShipmentDetails.model_validate(merged).model_dump()
    except ValidationError as exc:
        raise _bad(
            "Shipment details are incomplete: give shipment_details.bill_of_lading_number "
            f"for this shipment ({exc.errors()[0].get('msg')})",
            "INVALID_SHIPMENT_DETAILS",
        )


def _placeholder_number(tracking_number: str, n: int) -> str:
    try:
        return claims_settings.placeholder_container_number.format(tn=tracking_number[:8], n=n)[:100]
    except (KeyError, IndexError, ValueError):
        return f"TBD-{tracking_number[:8]}-{n:03d}"


def _build_containers(
    template: ShipTemplate, numbers: Optional[List[List[str]]], tracking_number: str
) -> Tuple[List[ContainerCreate], List[int]]:
    """Validated ContainerCreate payloads (+ indexes of those with a placeholder number)."""
    raw_specs = list(template.container_specs or [])
    numbers = numbers or []
    if len(numbers) > len(raw_specs):
        raise _bad(f"container_numbers has {len(numbers)} groups but the template has {len(raw_specs)} specs",
                   "CONTAINER_NUMBERS_MISMATCH")
    payloads: List[ContainerCreate] = []
    placeholders: List[int] = []
    seq = 0
    for i, raw in enumerate(raw_specs):
        try:
            spec = TemplateContainerSpec.model_validate(raw)
        except ValidationError as exc:
            raise _bad(f"Template container spec {i + 1} is invalid: {exc.errors()[0].get('msg')}",
                       "INVALID_TEMPLATE_CONTAINER_SPEC")
        group = numbers[i] if i < len(numbers) else []
        if len(group) > spec.quantity:
            raise _bad(f"Spec {i + 1} has quantity {spec.quantity} but {len(group)} container numbers were given",
                       "CONTAINER_NUMBERS_MISMATCH")
        base = spec.model_dump(exclude={"quantity"})
        for j in range(spec.quantity):
            seq += 1
            if j < len(group):
                number = group[j]
            else:
                number = _placeholder_number(tracking_number, seq)
                placeholders.append(len(payloads))
            try:
                payloads.append(ContainerCreate.model_validate({**base, "container_number": number}))
            except ValidationError as exc:
                raise _bad(f"Container {seq} ({number}) is invalid: {exc.errors()[0].get('msg')}",
                           "INVALID_CONTAINER")
    if len(payloads) > claims_settings.max_containers_per_template_ship:
        raise _bad(f"At most {claims_settings.max_containers_per_template_ship} containers per ship",
                   "TOO_MANY_CONTAINERS")
    # Same rule as POST /ship/{id}/containers: no duplicate numbers in the request / in the ship
    seen, dupes = set(), set()
    for p in payloads:
        key = p.container_number
        if key in seen:
            dupes.add(key)
        seen.add(key)
    if dupes:
        raise _bad(f"Duplicate container numbers in request: {', '.join(sorted(dupes))}",
                   "DUPLICATE_CONTAINER_NUMBER_IN_REQUEST")
    return payloads, placeholders


def create_ship_from_template(db: Session, caller: Caller, template_id: int, payload) -> Dict[str, Any]:
    """
    payload: CreateShipFromTemplateRequest. Only flushes; the endpoint commits and then publishes
    the shipment-created email. Returns {ship, containers, placeholder_container_ids, clearing_agent_id,
    ship_insurance_id}.
    """
    org = _shipper_org(caller)
    template = get_template_for(db, caller, template_id, lock=True)

    if not _has_required_documents(db, caller, org):
        raise _bad(
            "One or more required documents (Trade License, Authorized Contact Person Company ID) "
            "are missing or not approved.",
            "MISSING_DOCUMENTS",
        )
    shipment_details = _merged_shipment_details(template, payload.shipment_details)
    if payload.insurance_declared_value is not None and template.default_insurance_product_id is None:
        raise _bad("The template has no default insurance product", "TEMPLATE_HAS_NO_INSURANCE_PRODUCT")

    tracking_number = generate_tracking_number()
    container_payloads: List[ContainerCreate] = []
    placeholder_idx: List[int] = []
    if payload.include_containers:
        container_payloads, placeholder_idx = _build_containers(template, payload.container_numbers, tracking_number)
    elif payload.container_numbers:
        raise _bad("container_numbers given but include_containers is false", "CONTAINER_NUMBERS_MISMATCH")

    ship = Ship(
        organization_id=org,
        shipper_id=org,
        tracking_number=tracking_number,
        origin=template.origin,
        destination=template.destination,
        pickup_date=payload.pickup_date,
        delivery_date=payload.delivery_date,
        pickup_facility=dict(template.pickup_facility) if template.pickup_facility else None,
        delivery_facility=dict(template.delivery_facility) if template.delivery_facility else None,
        shipment_details=shipment_details,
        status=ShipStatusEnum.CREATED,
    )
    db.add(ship)
    db.flush()

    containers: List[Container] = []
    for p in container_payloads:
        data = p.model_dump()
        data["ship_id"] = ship.id
        container = Container(organization_id=org, status=ContainerStatusEnum.CREATED, **data)
        db.add(container)
        containers.append(container)
    db.flush()

    clearing_agent_id = None
    if payload.assign_clearing_agent and template.default_clearing_agent_id:
        from src.services.customs_service import get_clearing_agent_org
        get_clearing_agent_org(db, template.default_clearing_agent_id)  # still a clearing agent org
        db.add(ShipClearingAgent(
            ship_id=ship.id, clearing_agent_id=template.default_clearing_agent_id,
            assigned_by=caller.user_id, active=True,
        ))
        clearing_agent_id = template.default_clearing_agent_id

    ship_insurance_id = None
    if payload.insurance_declared_value is not None:
        from src.services.quote_service import opt_in_insurance
        ins = opt_in_insurance(db, ship.id, org, template.default_insurance_product_id,
                               payload.insurance_declared_value, caller.user_id)
        ship_insurance_id = ins.id

    template.use_count = (template.use_count or 0) + 1
    template.last_used_at = utcnow()
    db.flush()
    return {
        "ship": ship,
        "containers": containers,
        "placeholder_container_ids": [containers[i].id for i in placeholder_idx],
        "clearing_agent_id": clearing_agent_id,
        "ship_insurance_id": ship_insurance_id,
    }


def shipment_created_email(ship: Ship) -> Dict[str, Any]:
    """Same SQS body as POST /ship/ publishes after creating a ship."""
    return {
        "job_type": "send_shipment_created_email",
        "payload": {
            "to_email": ship.shipper.email,
            "shipper_name": ship.shipper.name,
            "tracking_number": ship.tracking_number,
            "origin": ship.origin.value,
            "destination": ship.destination.value,
            "pickup_date": ship.pickup_date.strftime("%Y-%m-%d"),
            "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
            "status": ship.status.value,
        },
    }
