"""
Response schemas for the read-only dashboards (src/api/endpoints/dashboards.py).

Every block is Optional: a block (or a whole section) is null when its data could not be
computed, e.g. a table whose migration has not run yet; the reason is listed in `errors`.
Money is Decimal (serialised like the finance schemas), ETB unless a currency is given.
"""
from __future__ import annotations

import datetime as _dt
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel

Money = Decimal


# ---------------------------------------------------------------- shared
class Period(BaseModel):
    date_from: date
    date_to: date
    timezone: str
    generated_at: datetime


class KeyCount(BaseModel):
    key: Optional[str]
    count: int


class AlertTypeCount(KeyCount):
    trucks: int = 0


class CurrencyAmount(BaseModel):
    currency: str
    amount: Money


class OnTime(BaseModel):
    delivered_items: int
    on_time_items: int
    on_time_rate: Optional[float]
    avg_hours_late_when_late: Optional[float]


class RouteTransit(BaseModel):
    origin: Optional[str]
    destination: Optional[str]
    route: str
    delivered_items: int
    measured_items: int  # items that also have a picked_up milestone
    avg_transit_hours: Optional[float]
    median_transit_hours: Optional[float]
    on_time_rate: Optional[float]


class LateItems(BaseModel):
    open_items: int
    past_delivery_date: int
    past_delivery_date_ships: int


class EtaLate(BaseModel):
    items_with_eta: int
    eta_after_delivery_date: int


class OpenAlerts(BaseModel):
    total: int
    by_type: List[AlertTypeCount]


class InvoicesSummary(BaseModel):
    outstanding_count: int
    outstanding_amount: Money
    overdue_count: int
    overdue_amount: Money
    due_next_7_days_count: int
    due_next_7_days_amount: Money
    next_due_date: Optional[date]
    issued_in_period_count: int
    issued_in_period_amount: Money
    paid_in_period_count: int
    paid_in_period_amount: Money


class FuelAdvancesSummary(BaseModel):
    requested_count: int
    requested_amount: Money
    approved_not_disbursed_count: int
    approved_not_disbursed_amount: Money
    outstanding_count: int
    outstanding_amount: Money
    disbursed_in_period_count: int
    disbursed_in_period_amount: Money


class PayablesSummary(BaseModel):
    pending_count: int
    pending_amount: Money
    approved_count: int
    approved_amount: Money
    on_hold_count: int
    on_hold_amount: Money
    due_count: int
    due_amount: Money
    overdue_count: int
    overdue_amount: Money
    paid_in_period_count: int
    paid_in_period_amount: Money
    paid_in_period_gross: Money


class DemurrageSummary(BaseModel):
    open_containers: int
    accruing_containers: int
    warning_containers: int
    projection_date: date
    charges_to_date: List[CurrencyAmount]
    projected_charges: List[CurrencyAmount]
    truncated: bool


class CustomsSummary(BaseModel):
    total: int
    held: int
    released: int
    in_progress: int
    by_status: List[KeyCount]


# ---------------------------------------------------------------- CS
class PriceRequests(BaseModel):
    price_requested: int
    stale: int
    stale_after_hours: int
    oldest_waiting_hours: Optional[float]


class DocumentsPending(BaseModel):
    ship_documents: int
    ships: int
    kyc_documents: int


class ManualPaymentsPending(BaseModel):
    count: int
    amount: Money
    oldest_waiting_hours: Optional[float]


class OffersExhausted(BaseModel):
    load_groups: int
    ships: int
    reached_max_rounds: int


class CsPipeline(BaseModel):
    ships_by_status: Optional[List[KeyCount]] = None
    items_by_status: Optional[List[KeyCount]] = None
    price_requests: Optional[PriceRequests] = None
    documents_pending_review: Optional[DocumentsPending] = None
    manual_payments_pending: Optional[ManualPaymentsPending] = None
    offers_exhausted: Optional[OffersExhausted] = None


class InFlightItems(BaseModel):
    awaiting_pickup: int
    in_transit: int
    ships_in_transit: int


class GpsOffline(BaseModel):
    trucks_on_trip: int
    offline: int
    offline_after_minutes: int


class CsInFlight(BaseModel):
    items: Optional[InFlightItems] = None
    late: Optional[LateItems] = None
    eta_late: Optional[EtaLate] = None
    open_alerts: Optional[OpenAlerts] = None
    gps_offline: Optional[GpsOffline] = None


class Gmv(BaseModel):
    items: int
    ships: int
    gmv: Money
    returning_fees: Money
    currency: str


class Commission(BaseModel):
    billed_count: int
    billed_amount: Money
    billed_vat: Money
    collected_count: int
    collected_amount: Money
    uncollected_amount: Money
    collection_rate: Optional[float]
    outstanding_all_time: Money


class PayoutsSummary(BaseModel):
    sent_count: int
    sent_amount: Money
    sent_settlement_amount: Money
    sent_fuel_advance_amount: Money
    pending_count: int
    pending_amount: Money
    failed_in_period_count: int


class PayoutSla(BaseModel):
    sla_hours: int
    paid_count: int
    avg_delivered_to_paid_hours: Optional[float]
    median_delivered_to_paid_hours: Optional[float]
    sla_hit_count: int
    sla_hit_rate: Optional[float]
    unpaid_past_sla_count: int


class CsMoney(BaseModel):
    gmv: Optional[Gmv] = None
    commission: Optional[Commission] = None
    payables: Optional[PayablesSummary] = None
    payouts: Optional[PayoutsSummary] = None
    payout_sla: Optional[PayoutSla] = None
    shipper_invoices: Optional[InvoicesSummary] = None
    fuel_advances: Optional[FuelAdvancesSummary] = None


class PriceLeadTime(BaseModel):
    priced_ships: int
    avg_hours: Optional[float]
    median_hours: Optional[float]
    source: str


class AutoOffers(BaseModel):
    offers: int
    accepted: int
    declined: int
    expired: int
    open: int
    offer_acceptance_rate: Optional[float]
    load_groups: int
    load_groups_accepted: int
    load_acceptance_rate: Optional[float]
    median_minutes_to_accept: Optional[float]
    avg_minutes_to_accept: Optional[float]


class TruckUtilisation(BaseModel):
    total_trucks: int
    active_trucks: int
    assigned_trucks: int
    trucks_on_trip: int
    utilisation: Optional[float]


class CsOperations(BaseModel):
    on_time: Optional[OnTime] = None
    transit_by_route: Optional[List[RouteTransit]] = None
    price_lead_time: Optional[PriceLeadTime] = None
    auto_offers: Optional[AutoOffers] = None
    truck_utilisation: Optional[TruckUtilisation] = None
    demurrage: Optional[DemurrageSummary] = None
    customs: Optional[CustomsSummary] = None


class DailyPoint(BaseModel):
    date: _dt.date
    ships_created: Optional[int]
    items_delivered: Optional[int]
    gmv: Optional[Money]
    commission_billed: Optional[Money]
    commission_collected: Optional[Money]


class TopShipper(BaseModel):
    organization_id: int
    name: Optional[str]
    ships: int
    containers: int
    accepted_items: int
    gmv: Money


class TopTransporter(BaseModel):
    organization_id: int
    name: Optional[str]
    delivered_items: int
    on_time_rate: Optional[float]
    avg_rating: Optional[float]
    ratings: int


class CsTop(BaseModel):
    shippers: Optional[List[TopShipper]] = None
    transporters: Optional[List[TopTransporter]] = None


class CsDashboardResponse(BaseModel):
    period: Period
    pipeline: Optional[CsPipeline] = None
    in_flight: Optional[CsInFlight] = None
    money: Optional[CsMoney] = None
    operations: Optional[CsOperations] = None
    time_series: Optional[List[DailyPoint]] = None
    top: Optional[CsTop] = None
    errors: List[str] = []


# ---------------------------------------------------------------- shipper
class ShipperShips(BaseModel):
    by_status: List[KeyCount]
    total: int
    created_in_period: int
    completed_in_period: int


class ShipperShipments(BaseModel):
    ships: Optional[ShipperShips] = None
    items_by_status: Optional[List[KeyCount]] = None


class InTransitItem(BaseModel):
    ship_item_id: int
    ship_id: int
    tracking_number: str
    origin: Optional[str]
    destination: Optional[str]
    status: Optional[str]
    delivery_date: Optional[datetime]
    eta: Optional[datetime]
    remaining_km: Optional[float]
    late: bool


class ShipperLate(BaseModel):
    past_delivery_date: Optional[LateItems] = None
    eta: Optional[EtaLate] = None


class ShipperSpend(BaseModel):
    accepted_items: int
    freight: Money
    returning_fees: Money
    total: Money
    currency: str


class ShipperDashboardResponse(BaseModel):
    period: Period
    shipments: Optional[ShipperShipments] = None
    in_transit: Optional[List[InTransitItem]] = None
    late: Optional[ShipperLate] = None
    delivered: Optional[OnTime] = None
    spend: Optional[ShipperSpend] = None
    invoices: Optional[InvoicesSummary] = None
    demurrage: Optional[DemurrageSummary] = None
    customs: Optional[CustomsSummary] = None
    transit_by_route: Optional[List[RouteTransit]] = None
    errors: List[str] = []


# ---------------------------------------------------------------- transporter
class TransporterTrips(BaseModel):
    awaiting_commission_payment: int
    awaiting_pickup: int
    in_transit: int
    active_trips: int
    without_truck: int


class TransporterTrucks(BaseModel):
    total: int
    active: int
    assigned: int
    free: int
    utilisation: Optional[float]
    by_status: List[KeyCount]


class TransporterOffers(BaseModel):
    open_count: int
    open_value: Money
    next_expires_at: Optional[datetime]
    received_in_period: int
    accepted_in_period: int
    declined_in_period: int
    expired_in_period: int
    acceptance_rate: Optional[float]


class NextPayout(BaseModel):
    approved_payables: int
    estimated_amount: Money
    awaiting_approval_amount: Money
    earliest_due_at: Optional[datetime]
    sla_hours: int


class ComplianceTypeCount(BaseModel):
    key: Optional[str]
    expired: int
    expiring: int


class ComplianceSoon(BaseModel):
    id: int
    entity_type: Optional[str]
    entity_id: int
    item_type: Optional[str]
    title: Optional[str]
    expires_at: datetime


class TransporterCompliance(BaseModel):
    window_days: int
    expired: int
    expiring: int
    by_type: List[ComplianceTypeCount]
    soonest: List[ComplianceSoon]


class DriverScoreRow(BaseModel):
    driver_id: int
    avg_score: Optional[float]
    trips: int


class DriverScores(BaseModel):
    trips_scored: int
    drivers: int
    avg_score: Optional[float]
    min_score: Optional[float]
    max_score: Optional[float]
    total_km: float
    on_time_rate: Optional[float]
    lowest_drivers: List[DriverScoreRow]


class StarCount(BaseModel):
    stars: int
    count: int


class RatingSummary(BaseModel):
    count: int
    avg_stars: Optional[float]
    distribution: List[StarCount]
    in_period_count: int
    in_period_avg_stars: Optional[float]


class TransporterDashboardResponse(BaseModel):
    period: Period
    trips: Optional[TransporterTrips] = None
    trucks: Optional[TransporterTrucks] = None
    offers: Optional[TransporterOffers] = None
    earnings: Optional[PayablesSummary] = None
    next_payout: Optional[NextPayout] = None
    fuel_advances: Optional[FuelAdvancesSummary] = None
    open_alerts: Optional[OpenAlerts] = None
    on_time: Optional[OnTime] = None
    compliance: Optional[TransporterCompliance] = None
    driver_scores: Optional[DriverScores] = None
    ratings: Optional[RatingSummary] = None
    errors: List[str] = []
