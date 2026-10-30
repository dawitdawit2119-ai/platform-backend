"""
Read-only dashboards / KPIs.

Routers (mount in src/api/router.py):
    router -> prefix "/dashboards"
        GET /dashboards/cs              CS only        management dashboard
        GET /dashboards/cs/export       CS only        CSV of the money / operations section
        GET /dashboards/shipper         shipper only   own organization
        GET /dashboards/transporter     transporter    own organization

Query: date_from / date_to (local Africa/Addis_Ababa dates, inclusive; default the last 30 days).
Sections that cannot be computed (e.g. a pending migration) are null and listed in `errors`.
"""
from __future__ import annotations

from datetime import date
from typing import Optional, Tuple

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from src.api.schemas.dashboards import (
    CsDashboardResponse,
    ShipperDashboardResponse,
    TransporterDashboardResponse,
)
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import cs_only, get_current_user_tenant, shipper_only, transporter_only
from src.services import dashboard_service

router = APIRouter()


def _period(
    date_from: Optional[date] = Query(None, description="First day (local date, inclusive). Default: 30 days ago"),
    date_to: Optional[date] = Query(None, description="Last day (local date, inclusive). Default: today"),
) -> Tuple[date, date]:
    try:
        return dashboard_service.resolve_period(date_from, date_to)
    except ValueError as exc:
        raise CustomHTTPException(status_code=status.HTTP_400_BAD_REQUEST, message=str(exc), code="INVALID_PERIOD")


@router.get("/cs", response_model=CsDashboardResponse)
def cs_dashboard(
    period: Tuple[date, date] = Depends(_period),
    _user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    """Pipeline, in-flight, money, operations, daily time series and top lists (platform-wide)."""
    return dashboard_service.cs_dashboard(db, *period)


@router.get("/cs/export")
def cs_dashboard_export(
    section: str = Query(..., pattern="^(money|operations)$"),
    period: Tuple[date, date] = Depends(_period),
    _user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    """CSV (section, metric, value, date_from, date_to) of the CS money or operations section."""
    body = dashboard_service.cs_export_csv(db, section, *period)
    filename = f"dashboard_{section}_{period[0].isoformat()}_{period[1].isoformat()}.csv"
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/shipper", response_model=ShipperDashboardResponse)
def shipper_dashboard(
    period: Tuple[date, date] = Depends(_period),
    _user: dict = Depends(shipper_only),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    """My shipments, in transit (with ETA), late, delivered, spend, invoices, demurrage, customs, transit times."""
    return dashboard_service.shipper_dashboard(db, organization_id, *period)


@router.get("/transporter", response_model=TransporterDashboardResponse)
def transporter_dashboard(
    period: Tuple[date, date] = Depends(_period),
    _user: dict = Depends(transporter_only),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    """Trips, trucks, offers, earnings, next payout, fuel advances, alerts, compliance, driver scores, ratings."""
    return dashboard_service.transporter_dashboard(db, organization_id, *period)
