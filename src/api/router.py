from fastapi import APIRouter, Depends

from src.api.endpoints import (
    container,
    health,
    auth,
    # document,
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
    ship_document,
    audit_log,
    payment,
    pricing,
    matching,
    finance,
    tracking,
    notifications,
    telegram,
    tracking_share,
    ratings,
    customs,
    demurrage,
    compliance,
    document_vault,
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
# api_router.include_router(document.router, prefix="/document", tags=["Document"])
api_router.include_router(gps_devices.router, prefix="/gps-devices", tags=["GPS Devices"])
api_router.include_router(container.router, prefix="/container", tags=["Container"])
api_router.include_router(ship.router, prefix="/ship", tags=["Ship"])
api_router.include_router(ship.cs_router, prefix="/cs", tags=["CustomerSupport"])
api_router.include_router(ship_document.cs_router, prefix="/cs", tags=["CustomerSupport"])
api_router.include_router(ship.transporter_router, prefix="/ship/transporter", tags=["Ship"])
api_router.include_router(ship.public_router, prefix="/track", tags=["Tracking"])

api_router.include_router(ship_item.router, prefix="/ship-item", tags=["ShipItem"])
api_router.include_router(payment.router, prefix="/payment", tags=["Payment"])

# Pricing & matching
api_router.include_router(pricing.router, prefix="/pricing", tags=["Pricing"])
api_router.include_router(pricing.cs_router, prefix="/cs/pricing", tags=["CustomerSupport"])
api_router.include_router(matching.transporter_router, prefix="/matching", tags=["Matching"])
api_router.include_router(matching.cs_router, prefix="/cs", tags=["CustomerSupport"])

# Finance
api_router.include_router(finance.cs_router, prefix="/finance/cs", tags=["Finance CS"])
api_router.include_router(finance.transporter_router, prefix="/finance/transporter", tags=["Finance Transporter"])
api_router.include_router(finance.shipper_router, prefix="/finance/shipper", tags=["Finance Shipper"])

# Tracking
api_router.include_router(tracking.cs_router, prefix="/cs/tracking", tags=["Tracking"])
api_router.include_router(tracking.shipper_router, prefix="/tracking/shipper", tags=["Tracking"])
api_router.include_router(tracking.transporter_router, prefix="/tracking/transporter", tags=["Tracking"])
api_router.include_router(tracking.public_router, prefix="/track", tags=["Tracking"])

# Notifications, Telegram, ratings
api_router.include_router(notifications.router, prefix="/notifications", tags=["Notifications"])
api_router.include_router(telegram.router, prefix="/webhooks", tags=["Webhooks"])
api_router.include_router(tracking_share.router, prefix="/ship", tags=["Ship"])
api_router.include_router(ratings.router, prefix="/ratings", tags=["Ratings"])

# Customs, demurrage, compliance, document vault
api_router.include_router(customs.router, prefix="/customs", tags=["Customs"])
api_router.include_router(demurrage.router, prefix="/demurrage", tags=["Demurrage"])
api_router.include_router(compliance.router, prefix="/compliance", tags=["Compliance"])
api_router.include_router(document_vault.router, prefix="/document-vault", tags=["Document Vault"])

if settings.env == Environment.LOCAL or settings.env == Environment.DEV:
    api_router.include_router(telebirr_mock.router, prefix="/telebirr", tags=["TeleBirr-Mock"])

# Protected routes
protected_router = APIRouter(dependencies=[Depends(get_current_user)])

protected_router.include_router(shipper.router, tags=["Shipper"])
protected_router.include_router(transporter.router, tags=["Transporter"])
# Add more if you have other protected modules

api_router.include_router(protected_router)
api_router.include_router(audit_log.router, prefix="/audit-logs", tags=["AuditLog"])