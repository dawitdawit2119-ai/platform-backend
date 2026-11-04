from datetime import datetime, date
from decimal import Decimal
import uuid
from typing import Any, Optional
from sqlalchemy import DOUBLE_PRECISION, JSON, UUID, Numeric, String
from src.api.schemas.payment import ManualPaymenConfirmationtDetails
from src.core.db.session import Base
from sqlalchemy import Column, Integer, Boolean, Date, DateTime, ForeignKey, func, UniqueConstraint, BigInteger, Identity, Index
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.ext.declarative import declared_attr
from sqlalchemy.dialects.postgresql import JSONB

from sqlalchemy import Enum as SAEnum
from geoalchemy2 import Geometry
from geoalchemy2.elements import WKTElement
from geoalchemy2.shape import to_shape
from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum, ShipDocumentTypeEnum
from src.domain.enums.driver import DriverStatusEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.truck import TruckStatusEnum, TruckTypeEnum,TruckAxleTypeEnum
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.domain.enums.container import ContainerSizeEnum,ContainerTypeEnum,ContainerWeightUnitEnum,ContainerStatusEnum
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.location import  LocationEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum,ShipItemStatusEnum
from src.domain.enums.payment import ConfirmationMethodEnum, PaymentTypeEnum,PaymentMethodEnum
from src.api.schemas.location_log import LatLng
from src.models.types import PydanticJSONB

class AuditMixin:
    __abstract__ = True

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False
    )


# Mixin for models that belong to an Organization (multi-tenant scope)
class TenantMixin:
    @declared_attr
    def organization_id(cls) -> Mapped[int]:
        return mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)

    @declared_attr
    def organization(cls) -> Mapped["Organization"]:
        # Explicitly specify the foreign key to avoid ambiguity when multiple FKs to Organization exist
        return relationship("Organization", foreign_keys=[cls.organization_id])


class Organization(Base, AuditMixin):
    __tablename__ = "organization"

    type: Mapped[OrganizationTypeEnum] = mapped_column(
        SAEnum(OrganizationTypeEnum, native_enum=False, length=50),
        nullable=False
    )
    name: Mapped[Optional[str]] = mapped_column(String(255))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    phone: Mapped[Optional[str]] = mapped_column(String(50))

    documents: Mapped[list["Document"]] = relationship("Document", back_populates="organization")

class User(Base, AuditMixin):
    __tablename__ = "user"

    user_type: Mapped[UserTypeEnum] = mapped_column(
        SAEnum(UserTypeEnum, native_enum=False, length=50),
        nullable=False
    )
    username: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(20))
    first_name: Mapped[Optional[str]] = mapped_column(String(100))
    last_name: Mapped[Optional[str]] = mapped_column(String(100))
    status: Mapped[UserStatusEnum] = mapped_column(
        SAEnum(UserStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=UserStatusEnum.ACTIVE,
    )

    organization_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("organization.id"),
        nullable=True,
    )

    organization: Mapped[Optional["Organization"]] = relationship("Organization")

    # Relationships
    backoffice: Mapped[Optional["BackOffice"]] = relationship("BackOffice", back_populates="user", uselist=False)
    transporter_user: Mapped[Optional["TransporterUser"]] = relationship("TransporterUser", back_populates="user", uselist=False)
    shipper_user: Mapped[Optional["ShipperUser"]] = relationship("ShipperUser", back_populates="user", uselist=False)

class BackOffice(Base):
    __tablename__ = "backoffice_user"
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), primary_key=True)
    user: Mapped["User"] = relationship("User", back_populates="backoffice")

class TransporterUser(Base):
    __tablename__ = "transporter_user"
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), primary_key=True)
    user: Mapped["User"] = relationship("User", back_populates="transporter_user")

class ShipperUser(Base):
    __tablename__ = "shipper_user"
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), primary_key=True)
    user: Mapped["User"] = relationship("User", back_populates="shipper_user")

class Ship(Base, AuditMixin, TenantMixin):
    __tablename__ = "ship"
    tracking_number: Mapped[str] = mapped_column(String(32),nullable=False,unique=True)
    shipper_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    origin: Mapped[LocationEnum] = mapped_column(
        SAEnum(LocationEnum, native_enum=False, length=100),
        nullable=False,
    )
    destination: Mapped[LocationEnum] = mapped_column(
        SAEnum(LocationEnum, native_enum=False, length=100),
        nullable=False,
    )
    pickup_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    delivery_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # JSONB fields
    pickup_facility: Mapped[dict] = mapped_column(JSONB, nullable=False)
    delivery_facility: Mapped[dict] = mapped_column(JSONB, nullable=False)
    shipment_details: Mapped[dict] = mapped_column(JSONB, nullable=False)

    status: Mapped[ShipStatusEnum] = mapped_column(
        SAEnum(ShipStatusEnum, native_enum=False, length=100),
        nullable=False,
        default=ShipStatusEnum.CREATED,
    )
    shipper: Mapped["Organization"] = relationship("Organization", foreign_keys=[shipper_id])
    ship_items: Mapped[list["ShipItem"]] = relationship("ShipItem", back_populates="ship")
    ship_documents: Mapped[list["ShipDocument"]] = relationship("ShipDocument", back_populates="ship")
    containers: Mapped[list["Container"]] = relationship("Container", back_populates="ship")
    ship_item_documents: Mapped[list["ShipItemDocument"]] = relationship("ShipItemDocument",back_populates="ship")
    payment_ships: Mapped[list["PaymentShip"]] = relationship("PaymentShip", back_populates="ship")



class ShipItem(Base, AuditMixin, TenantMixin):
    __tablename__ = "ship_item"
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    truck_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("truck.id"))
    driver_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("driver.id"))
    transporter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    
    computed_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    returning_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    status: Mapped[ShipItemStatusEnum] = mapped_column(
        SAEnum(ShipItemStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=ShipItemStatusEnum.CREATED
    )

    ship: Mapped["Ship"] = relationship("Ship", back_populates="ship_items")
    truck: Mapped[Optional["Truck"]] = relationship("Truck")
    driver: Mapped[Optional["Driver"]] = relationship("Driver")
    transporter: Mapped["Organization"] = relationship("Organization", foreign_keys=[transporter_id])
    ship_item_documents: Mapped[list["ShipItemDocument"]] = relationship("ShipItemDocument", back_populates="ship_item")
    payment_id: Mapped[Optional[int]] = mapped_column(BigInteger,ForeignKey("payment.id"),nullable=True)
    payment: Mapped[Optional["Payment"]] = relationship("Payment", back_populates="ship_items")
    containers: Mapped[list["Container"]] = relationship("Container",secondary="ship_item_container")
    

class ShipItemContainer(Base,AuditMixin):
    __tablename__ = "ship_item_container"

    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"))
    container_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("container.id"), unique=True)


class ShipDocument(Base, AuditMixin):
    __tablename__ = "ship_document"
    ship_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ship.id"),
        nullable=False
    )
    document_type: Mapped[ShipDocumentTypeEnum] = mapped_column(
        SAEnum(ShipDocumentTypeEnum, native_enum=False, length=50),
        nullable=False
    )
    status: Mapped[DocumentStatusEnum] = mapped_column(
        SAEnum(DocumentStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=DocumentStatusEnum.PENDING
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_ext: Mapped[str] = mapped_column(String(10), nullable=False)
    expired_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )
    rejection_reason: Mapped[Optional[str]] = mapped_column(
        String(500),
        nullable=True
    )
    ship: Mapped["Ship"] = relationship("Ship", back_populates="ship_documents")


class ShipItemDocument(Base, AuditMixin, TenantMixin):
    __tablename__ = "ship_item_document"
    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    container_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("container.id"), nullable=True)
    document_type: Mapped[ShipItemDocumentTypeEnum] = mapped_column(
        SAEnum(ShipItemDocumentTypeEnum, native_enum=False, length=50),
        nullable=False
    )
    status: Mapped[DocumentStatusEnum] = mapped_column(
        SAEnum(DocumentStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=DocumentStatusEnum.PENDING
    )
    file_path: Mapped[str] = mapped_column(nullable=False)
    file_ext: Mapped[str] = mapped_column(nullable=False)
    expired_at: Mapped[Optional[datetime]]=mapped_column(DateTime(timezone=True),nullable=True)
    rejection_reason:Mapped[Optional[str]]=mapped_column(String(500),nullable=True)
    # Original file name as uploaded (proof of payment and newer uploads; older rows: NULL)
    file_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Who uploaded / reviewed (proof of payment: shipper user uploads, transporter user reviews)
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_ship_item_document_ship_item_id", "ship_item_id"),
        Index("ix_ship_item_document_type_status", "document_type", "status"),
    )

    ship_item: Mapped["ShipItem"] = relationship("ShipItem", back_populates="ship_item_documents")
    ship: Mapped["Ship"] = relationship("Ship", back_populates="ship_item_documents")
    container: Mapped[Optional["Container"]] = relationship("Container", foreign_keys=[container_id], back_populates="ship_item_documents")


class LocationLog(Base, AuditMixin):
    __tablename__ = "location_log"

    truck_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("truck.id"), nullable=False)
    device_id: Mapped[str] = mapped_column(String(255), nullable=False)  # GPS51 device unique id
    # ──────────────────────────────
    # Geographic location
    # ──────────────────────────────
    latitude: Mapped[float] = mapped_column(DOUBLE_PRECISION, nullable=False)
    longitude: Mapped[float] = mapped_column(DOUBLE_PRECISION, nullable=False)
    _coords_raw: Mapped[Any] = mapped_column("coords", Geometry("POINT", srid=4326), nullable=False)  # PostGIS point

    # ──────────────────────────────
    # Movement information
    # ──────────────────────────────
    speed: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION)  # m/s reported by device
    direction: Mapped[Optional[int]] = mapped_column(BigInteger)         # 0–360 heading
    is_moving: Mapped[bool] = mapped_column(Boolean, nullable=False)  # moving vs stationary
    accuracy_radius: Mapped[Optional[int]] = mapped_column(BigInteger)   # meters accuracy
    parking: Mapped[Optional[bool]] = mapped_column(Boolean)          # parking state
    park_duration: Mapped[Optional[int]] = mapped_column(BigInteger)     # seconds parked
    total_distance: Mapped[Optional[int]] = mapped_column(BigInteger)    # meters (device total)

    # ──────────────────────────────
    # Time fields
    # ──────────────────────────────
    gps_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # device timestamp
    server_arrived_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # server receive time
    update_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # provider update time
    valid_position_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # GPS fix time
    # ──────────────────────────────
    # Raw provider payload
    # ──────────────────────────────
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)  # raw GPS51 payload

    truck: Mapped["Truck"] = relationship("Truck", back_populates="location_logs")

    @property
    def coords(self) -> LatLng:
        geom = to_shape(self._coords_raw)
        return LatLng(latitude=geom.y, longitude=geom.x)

    @coords.setter
    def coords(self, value: LatLng | dict[str, float]) -> None:
        lat = value.latitude if isinstance(value, LatLng) else value["latitude"]
        lon = value.longitude if isinstance(value, LatLng) else value["longitude"]
        self._coords_raw = WKTElement(f"POINT({lon} {lat})", srid=4326)

class Payment(Base, AuditMixin, TenantMixin):
    __tablename__ = "payment"
    payment_id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        default=uuid.uuid4,
        unique=True,
        nullable=False
    )
    payment_type: Mapped[PaymentTypeEnum] = mapped_column(
        SAEnum(PaymentTypeEnum, native_enum=False, length=50),
        nullable=False,
        default=PaymentTypeEnum.COMMISSION,
    )
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    vat: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    payment_method: Mapped[PaymentMethodEnum] = mapped_column(
        SAEnum(PaymentMethodEnum, native_enum=False, length=50),
        nullable=False,
        default=PaymentMethodEnum.TELE_BIRR,
    )
    confirmation_method: Mapped[ConfirmationMethodEnum] = mapped_column(
        SAEnum(ConfirmationMethodEnum, native_enum=False, length=50),
        nullable=False,
        default=ConfirmationMethodEnum.SYSTEM,
    )
    manual_payment_details: Mapped[dict] = mapped_column(JSONB, nullable=False)

    # manual_payment_details: Mapped[Optional[ManualPaymenConfirmationtDetails]] = mapped_column(
    #     PydanticJSONB(ManualPaymenConfirmationtDetails),
    #     nullable=True,
    # )
    transaction_receipt: Mapped[Optional[str]] = mapped_column(String(2000))
    paid: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    
    ship_items: Mapped[list["ShipItem"]] = relationship("ShipItem", back_populates="payment")
    payment_ships: Mapped[list["PaymentShip"]] = relationship("PaymentShip", back_populates="payment")



class PaymentShip(Base, AuditMixin):
    __tablename__ = "payment_ship"
    payment_id: Mapped[int] = mapped_column(BigInteger,ForeignKey("payment.id"),nullable=False)
    ship_id: Mapped[int] = mapped_column(BigInteger,ForeignKey("ship.id"),nullable=False)
    transporter_id: Mapped[int] = mapped_column(BigInteger,ForeignKey("organization.id"),nullable=False)
    
    payment: Mapped["Payment"] = relationship("Payment", back_populates="payment_ships")
    ship: Mapped["Ship"] = relationship("Ship", back_populates="payment_ships")
    transporter: Mapped["Organization"] = relationship("Organization")

class Truck(Base, AuditMixin, TenantMixin):
    __tablename__ = "truck"

    # Enums (assuming you use StrEnum for string values)
    status: Mapped[TruckStatusEnum] = mapped_column(
        SAEnum(TruckStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=TruckStatusEnum.INACTIVE,
    )

    truck_type: Mapped[TruckTypeEnum] = mapped_column(
        SAEnum(TruckTypeEnum, native_enum=False, length=50),
        nullable=False,
    )

    # Unique identifiers – make them explicit strings with appropriate lengths/indexes
    vin: Mapped[str] = mapped_column(
        String(17),  # VIN is always exactly 17 characters
        unique=True,
        nullable=False,  # VIN should never be null for a real truck
        index=True,
    )

    plate_number: Mapped[str] = mapped_column(
        String(20),  # Accommodates formats like "ABC-123" or international plates
        unique=True,
        nullable=False,  # Plate is required for registered trucks
        index=True,
    )

    registration_date: Mapped[date] = mapped_column(Date, nullable=False)

    gov_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    make: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    year: Mapped[Optional[int]] = mapped_column(nullable=True)
    color: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    capacity_quintal: Mapped[int] = mapped_column(nullable=False)
    libre_key: Mapped[Optional[str]] = mapped_column(nullable=True)
    assigend: Mapped[Optional[str]] = mapped_column(Boolean, default=False, nullable=False)
    gps_device_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("gps_device.id"))
    
    gps_device: Mapped[Optional["GPSDevice"]] = relationship("GPSDevice", foreign_keys=[gps_device_id], uselist=False)
    documents: Mapped[list["Document"]] = relationship("Document", back_populates="truck")
    location_logs: Mapped[list["LocationLog"]] = relationship("LocationLog", back_populates="truck")



class Driver(Base, AuditMixin, TenantMixin):
    __tablename__ = "driver"
    first_name: Mapped[Optional[str]] = mapped_column(String(100))
    last_name: Mapped[Optional[str]] = mapped_column(String(100))
    phone_number: Mapped[Optional[str]] = mapped_column(String(50),unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    driver_license_number: Mapped[Optional[str]] = mapped_column(String(100),unique=True, nullable=False)
    status: Mapped[DriverStatusEnum] = mapped_column(
        SAEnum(DriverStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=DriverStatusEnum.ACTIVE,
    )
    assigend: Mapped[Optional[str]] = mapped_column(Boolean, default=False, nullable=False)
    documents: Mapped[list["Document"]] = relationship("Document", back_populates="driver")


class Container(Base, AuditMixin, TenantMixin):
    __tablename__ = "container"
    # Basic info
    container_number: Mapped[str] = mapped_column(String(100), nullable=False)
    container_size: Mapped[ContainerSizeEnum] = mapped_column(
        SAEnum(ContainerSizeEnum, native_enum=False, length=50),
        nullable=False,
    )
    container_type: Mapped[ContainerTypeEnum] = mapped_column(
        SAEnum(ContainerTypeEnum, native_enum=False, length=50),
        nullable=False,
    )
        # Weight info
    gross_weight: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    gross_weight_unit: Mapped[ContainerWeightUnitEnum] = mapped_column(
        SAEnum(ContainerWeightUnitEnum, native_enum=False, length=50),
        nullable=False,
        default=ContainerWeightUnitEnum.KG,
    )
    tare_weight: Mapped[Optional[float]] = mapped_column(Numeric(12, 2), nullable=True)

    # JSONB fields
    container_details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    return_location_info: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # Grouping / allocation
    sequencing_priority: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    # Recommended truck
    recommended_truck_type: Mapped[TruckTypeEnum] = mapped_column(
        SAEnum(TruckTypeEnum, native_enum=False, length=50),
        nullable=True,
    )
    recommended_axle_type: Mapped[TruckAxleTypeEnum] = mapped_column(
        SAEnum(TruckAxleTypeEnum, native_enum=False, length=50),
        nullable=True,
    )
    # Return info
    is_returning: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Status
    status: Mapped[ContainerStatusEnum] = mapped_column(
        SAEnum(ContainerStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=ContainerStatusEnum.CREATED,
    )
    ship_id: Mapped[int] = mapped_column(BigInteger,ForeignKey("ship.id"), nullable=True)
    
    ship: Mapped[Optional["Ship"]] = relationship("Ship", back_populates="containers", foreign_keys=[ship_id])
    ship_item_documents: Mapped[list["ShipItemDocument"]] = relationship("ShipItemDocument", back_populates="container")

class GPSDevice(Base, AuditMixin, TenantMixin):
    __tablename__ = "gps_device"
    
    external_device_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    imei_number: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    device_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    device_model: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    expire_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[Optional[bool]] = mapped_column(Boolean, default=True, nullable=True)


class PriceQuote(Base, AuditMixin, TenantMixin):
    __tablename__ = "price_quote"
    origin: Mapped[LocationEnum] = mapped_column(
        SAEnum(LocationEnum, native_enum=False, length=100),
        nullable=False,
    )
    destination: Mapped[LocationEnum] = mapped_column(
        SAEnum(LocationEnum, native_enum=False, length=100),
        nullable=False,
    )
    gross_weight_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    gross_weight_max: Mapped[int] = mapped_column(BigInteger, nullable=False)
    gross_weight_unit: Mapped[ContainerWeightUnitEnum] = mapped_column(
        SAEnum(ContainerWeightUnitEnum, native_enum=False, length=100),
        nullable=False,
        default=ContainerWeightUnitEnum.KG,
    )
    truck_type: Mapped[TruckTypeEnum] = mapped_column(
        SAEnum(TruckTypeEnum, native_enum=False, length=100),
        nullable=False,
    )
    container_size: Mapped[ContainerSizeEnum] = mapped_column(
        SAEnum(ContainerSizeEnum, native_enum=False, length=100),
        nullable=False,
    )
    axle_type: Mapped[TruckAxleTypeEnum] = mapped_column(
        SAEnum(TruckAxleTypeEnum, native_enum=False, length=100),
        nullable=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[PriceQuoteStatusEnum] = mapped_column(
        SAEnum(PriceQuoteStatusEnum, native_enum=False, length=100),
        nullable=False,
        default=PriceQuoteStatusEnum.DRAFT,
    )
class Document(Base, AuditMixin, TenantMixin):
    __tablename__ = "document"
    # document_type: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # Fixed: now a proper column
    document_type: Mapped[DocumentTypeEnum] = mapped_column(
        SAEnum(DocumentTypeEnum, native_enum=False, length=50),
        nullable=False
    )
    entity_type: Mapped[DocumentEntityType] = mapped_column(
        SAEnum(DocumentEntityType, native_enum=False, length=50),
        nullable=False
    )
    status: Mapped[DocumentStatusEnum] = mapped_column(
        SAEnum(DocumentStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=DocumentStatusEnum.PENDING
    )
    file_path: Mapped[str] = mapped_column(nullable=False)
    file_ext: Mapped[str] = mapped_column(nullable=False)
    expired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True),nullable=True)
    rejection_reason:Mapped[Optional[str]] = mapped_column(String(500),nullable=True)
    # Polymorphic ownership (separate from tenant organization)
    truck_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("truck.id"), nullable=True)
    driver_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("driver.id"), nullable=True)
    # organization_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("driver.id"), nullable=True)

    truck: Mapped[Optional["Truck"]] = relationship("Truck", back_populates="documents")
    driver: Mapped[Optional["Driver"]] = relationship("Driver", back_populates="documents")
    organization: Mapped[Optional["Organization"]] = relationship("Organization", back_populates="documents")
    # tenant "organization" relationship + organization_id column come from TenantMixin (mandatory)



class Otp(Base, AuditMixin):
    __tablename__ = "otp"

    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    # HMAC-SHA256 hex digest of the code (see src/core/security/reset_codes.py), never the code itself
    code: Mapped[str] = mapped_column(String(250), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used: Mapped[Optional[bool]] = mapped_column(Boolean, default=False, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Captcha(Base, AuditMixin):
    __tablename__ = "captcha"

    captcha_id: Mapped[str] = mapped_column(
        String(250),
        default=lambda: str(uuid.uuid4()),
        unique=True,
        nullable=False,
    )

    solution: Mapped[str] = mapped_column(
        String(250),
        nullable=False,
    )

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    def to_dict(self, include_solution: bool = False):
        data = {
            "captcha_id": self.captcha_id,
            "expires_at": self.expires_at,
        }
        if include_solution:
            data["solution"] = self.solution
        return data


from sqlalchemy import Index  # noqa: E402  (local to the auth models below)


class RefreshToken(Base, AuditMixin):
    """Server-side record of every issued refresh token (rotation + reuse detection)."""
    __tablename__ = "auth_refresh_token"

    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    family_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    replaced_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class LoginThrottle(Base, AuditMixin):
    """Per-account failed login counter and temporary lockout, keyed by lower-cased email
    (also for emails that have no account, so lockouts don't reveal which accounts exist)."""
    __tablename__ = "auth_login_throttle"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthAttempt(Base, AuditMixin):
    """Append-only log of auth events used for sliding-window rate limits (per IP / per email)."""
    __tablename__ = "auth_attempt"
    __table_args__ = (
        Index("ix_auth_attempt_action_ip_created", "action", "ip", "created_at"),
        Index("ix_auth_attempt_action_identifier_created", "action", "identifier", "created_at"),
    )

    action: Mapped[str] = mapped_column(String(50), nullable=False)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    identifier: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)


class AuditLog(Base, AuditMixin):
    __tablename__ = "audit_log"

    user_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    table_name: Mapped[str] = mapped_column(String(250), index=True)
    record_id: Mapped[int] = mapped_column(BigInteger, index=True)
    action: Mapped[str] = mapped_column(String(250))
    old_data: Mapped[dict] = mapped_column(JSON, nullable=True)
    new_data: Mapped[dict] = mapped_column(JSON, nullable=True)
    changes: Mapped[dict] = mapped_column(JSON, nullable=True)
    organization_id: Mapped[int] = mapped_column(BigInteger, nullable=True)


class GPSClientState(Base, AuditMixin):
    __tablename__ = "gps_client_state"

    token: Mapped[str] = mapped_column(String(255), nullable=True)
    server_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
    token_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    last_query_time: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    

# Feature models (kept in their own modules)
from src.models import pricing, finance, tracking, compliance, engagement  # noqa: E402,F401
from src.models import driver_app, onboarding, claims, outbox  # noqa: E402,F401
from src.models import verification  # noqa: E402,F401
from src.models import job_queue  # noqa: E402,F401
