from fastapi import APIRouter, Depends

from src.api.endpoints import (
    container,
    health,
    auth,
    admin,
    document,
    shipper,
    transporter,
    truck,
    organization,
    user,
    driver,
    gps_devices,
    price_quote,
    ship,
    ship_item,
    audit_log,
    payment,
)
from mock import telebirr_mock
from src.core.settings.env import Environment
from src.core.settings.settings import settings

# auth dependency
from src.core.security.dependencies import get_current_user

api_router = APIRouter(prefix="/api/v1")

# Public routes
api_router.include_router(health.router, prefix="/health", tags=["Health"])
api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(truck.router, prefix="/truck", tags=["Truck"])
api_router.include_router(driver.router, prefix="/driver", tags=["Driver"])
api_router.include_router(price_quote.router, prefix="/price-quote", tags=["PriceQuote"])
api_router.include_router(organization.router, prefix="/organization", tags=["Organization"])
api_router.include_router(user.router, prefix="/user", tags=["User"])
api_router.include_router(document.router, prefix="/document", tags=["Document"])
api_router.include_router(gps_devices.router, prefix="/gps-devices", tags=["GPS Devices"])
api_router.include_router(container.router, prefix="/container", tags=["Container"])
api_router.include_router(ship.router, prefix="/ship", tags=["Ship"])
api_router.include_router(ship.cs_router, prefix="/cs", tags=["CustomerSupport"])
api_router.include_router(ship.transporter_router, prefix="/ship/transporter", tags=["Ship"])
api_router.include_router(ship.public_router, prefix="/track", tags=["Tracking"])

api_router.include_router(ship_item.router, prefix="/ship-item", tags=["ShipItem"])
api_router.include_router(payment.router, prefix="/payment", tags=["Payment"])

if settings.env == Environment.LOCAL:
    api_router.include_router(telebirr_mock.router, prefix="/telebirr", tags=["TeleBirr-Mock"])

# Protected routes
protected_router = APIRouter(dependencies=[Depends(get_current_user)])

# protected_router.include_router(admin.router, tags=["Admin"])
protected_router.include_router(shipper.router, tags=["Shipper"])
protected_router.include_router(transporter.router, tags=["Transporter"])
# Add more if you have other protected modules

api_router.include_router(protected_router)
api_router.include_router(audit_log.router, prefix="/audit-logs", tags=["AuditLog"])