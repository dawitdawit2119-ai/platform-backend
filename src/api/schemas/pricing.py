from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.pricing import (
    ContractPriceUnitEnum,
    ContractRateStatusEnum,
    EstimateConfidenceEnum,
    LoadOfferPriceSourceEnum,
    LoadOfferStatusEnum,
)
from src.domain.enums.ship import ShipStatusEnum


# ---------------------------------------------------------------------------
# Instant estimate
# ---------------------------------------------------------------------------

class EstimateLoad(BaseModel):
    load_number: int
    container_size: ContainerSizeEnum
    container_count: int
    container_ids: List[int] = []
    weight_kg: Optional[float] = None
    is_returning: bool
    price_source: Optional[str] = None          # contract | quotes | history | quotes+history
    quote_data_points: int = 0
    history_data_points: int = 0
    market_median: Optional[Decimal] = None
    history_median: Optional[Decimal] = None
    low: Optional[Decimal] = None
    high: Optional[Decimal] = None
    suggested: Optional[Decimal] = None
    returning_fee: Optional[Decimal] = None
    contract_rate_id: Optional[int] = None


class EstimateResponse(BaseModel):
    origin: LocationEnum
    destination: LocationEnum
    currency: str
    truck_loads: int
    container_count: int
    price_low: Optional[Decimal] = None
    price_high: Optional[Decimal] = None
    suggested_price: Optional[Decimal] = None
    returning_fee_total: Decimal
    fuel_surcharge_pct: Decimal
    confidence: EstimateConfidenceEnum
    data_points: Optional[int] = None           # fewest data points of any load
    contract_rate_id: Optional[int] = None
    history_days: int
    loads: List[EstimateLoad] = []
    note: Optional[str] = None


# ---------------------------------------------------------------------------
# Contract rates
# ---------------------------------------------------------------------------

class ContractRateCreate(BaseModel):
    shipper_id: int
    transporter_id: Optional[int] = None
    origin: LocationEnum
    destination: LocationEnum
    container_size: ContainerSizeEnum
    price: Decimal = Field(..., gt=0)
    price_unit: ContractPriceUnitEnum = ContractPriceUnitEnum.PER_LOAD
    currency: Optional[str] = Field(None, max_length=3)
    valid_from: datetime
    valid_to: Optional[datetime] = None
    monthly_volume_commitment: Optional[int] = Field(None, ge=1)
    status: ContractRateStatusEnum = ContractRateStatusEnum.ACTIVE
    notes: Optional[str] = Field(None, max_length=1000)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: Optional[str]) -> Optional[str]:
        return v.strip().upper() if v else v

    @model_validator(mode="after")
    def validate_rules(self):
        if self.origin == self.destination:
            raise ValueError("origin and destination cannot be the same")
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError("valid_to must be after valid_from")
        return self


class ContractRateUpdate(BaseModel):
    transporter_id: Optional[int] = None
    price: Optional[Decimal] = Field(None, gt=0)
    price_unit: Optional[ContractPriceUnitEnum] = None
    currency: Optional[str] = Field(None, max_length=3)
    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None
    monthly_volume_commitment: Optional[int] = Field(None, ge=1)
    status: Optional[ContractRateStatusEnum] = None
    notes: Optional[str] = Field(None, max_length=1000)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: Optional[str]) -> Optional[str]:
        return v.strip().upper() if v else v


class ContractRateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    shipper_id: int
    transporter_id: Optional[int] = None
    origin: LocationEnum
    destination: LocationEnum
    container_size: ContainerSizeEnum
    price: Decimal
    price_unit: ContractPriceUnitEnum
    currency: str
    valid_from: datetime
    valid_to: Optional[datetime] = None
    monthly_volume_commitment: Optional[int] = None
    status: ContractRateStatusEnum
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ContractRatePaginatedResponse(PaginatedResponse):
    items: List[ContractRateResponse]


# ---------------------------------------------------------------------------
# Load offers
# ---------------------------------------------------------------------------

class AutoOfferRequest(BaseModel):
    top_n: Optional[int] = Field(None, ge=1, le=20)
    ttl_minutes: Optional[int] = Field(None, ge=1, le=24 * 60)


class AutoOfferOffer(BaseModel):
    offer_id: int
    transporter_id: int
    transporter_name: Optional[str] = None
    rank: int
    score: Optional[Decimal] = None
    offered_price: Decimal
    returning_price: Optional[Decimal] = None
    price_source: LoadOfferPriceSourceEnum
    expires_at: datetime


class AutoOfferGroup(BaseModel):
    group_key: str
    container_ids: List[int]
    offers: List[AutoOfferOffer]


class UnmatchedLoad(BaseModel):
    container_ids: List[int]
    reason: str


class AutoOfferResult(BaseModel):
    ship_id: int
    offers_created: int
    offer_groups: List[AutoOfferGroup] = []
    unmatched_loads: List[UnmatchedLoad] = []


class OfferContainer(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    container_number: str
    container_size: ContainerSizeEnum
    gross_weight: float
    is_returning: bool


class LoadOfferResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ship_id: int
    transporter_id: int
    group_key: str
    round: int
    rank: int
    offered_price: Decimal
    returning_price: Optional[Decimal] = None
    total_price: Optional[Decimal] = None
    currency: str
    price_source: LoadOfferPriceSourceEnum
    status: LoadOfferStatusEnum
    expires_at: datetime
    responded_at: Optional[datetime] = None
    ship_item_id: Optional[int] = None
    containers: List[OfferContainer] = []
    # ship summary (no shipper identity)
    origin: Optional[LocationEnum] = None
    destination: Optional[LocationEnum] = None
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None
    created_at: datetime

    @classmethod
    def from_offer(cls, offer) -> "LoadOfferResponse":
        data = cls.model_validate(offer)
        data.total_price = Decimal(str(offer.offered_price)) + Decimal(str(offer.returning_price or 0))
        if offer.ship is not None:
            data.origin = offer.ship.origin
            data.destination = offer.ship.destination
            data.pickup_date = offer.ship.pickup_date
            data.delivery_date = offer.ship.delivery_date
        return data


class LoadOfferCSResponse(LoadOfferResponse):
    transporter_name: Optional[str] = None
    score: Optional[Decimal] = None
    decline_reason: Optional[str] = None
    ranking_details: Optional[Dict[str, Any]] = None

    @classmethod
    def from_offer(cls, offer) -> "LoadOfferCSResponse":
        data = super().from_offer(offer)
        data.transporter_name = offer.transporter.name if offer.transporter is not None else None
        return data


class LoadOfferPaginatedResponse(PaginatedResponse):
    items: List[LoadOfferResponse]


class ShipLoadOffersResponse(BaseModel):
    ship_id: int
    all_containers_covered: bool
    items: List[LoadOfferCSResponse]


class DeclineOfferRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class AcceptOfferResult(BaseModel):
    offer_id: int
    ship_id: int
    ship_item_id: int
    computed_price: Decimal
    returning_price: Optional[Decimal] = None
    all_containers_covered: bool


# ---------------------------------------------------------------------------
# Backhaul
# ---------------------------------------------------------------------------

class TruckPosition(BaseModel):
    location: LocationEnum
    trucks: int
    free_from: datetime


class BackhaulMatch(BaseModel):
    ship_id: int
    origin: LocationEnum
    destination: LocationEnum
    pickup_date: datetime
    delivery_date: datetime
    status: ShipStatusEnum
    container_count: int
    twenty_feet_count: int
    forty_feet_count: int
    total_weight_kg: float
    has_returning_containers: bool
    truck_position: LocationEnum
    trucks_available: int
    truck_free_from: datetime
    open_offer_id: Optional[int] = None
    score: float
    reasons: List[str]


class BackhaulResponse(BaseModel):
    positions: List[TruckPosition] = []
    matches: List[BackhaulMatch] = []
