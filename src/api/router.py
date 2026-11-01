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
    proof_of_payment,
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
    claims,
    ship_templates,
    driver_app,
    onboarding,
    payout_webhooks,
    dashboards,
    verification,
)
from mock import telebirr_mock
from src.core.settings.env import Environment
from src.core.settings.settings import settings

# auth dependency
from src.core.security.dependencies import get_current_user
from src.core.security.organization_approval import require_approved_organization

# Organizations still in onboarding (self sign-up) can log in and upload KYC documents,
# but can't do business until CS approves them. CS/admin users (no organization) pass.
APPROVED_ORG = [Depends(require_approved_organization)]

api_router = APIRouter(prefix="/api/v1")

# Public routes
api_router.include_router(health.router, prefix="/health", tags=["Health"])
api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(truck.router, prefix="/truck", tags=["Truck"], dependencies=APPROVED_ORG)
api_router.include_router(driver.router, prefix="/driver", tags=["Driver"], dependencies=APPROVED_ORG)
api_router.include_router(price_quote.router, prefix="/price-quote", tags=["PriceQuote"], dependencies=APPROVED_ORG)
api_router.include_router(organization.router, prefix="/organization", tags=["Organization"])
api_router.include_router(user.router, prefix="/user", tags=["User"])
# api_router.include_router(document.router, prefix="/document", tags=["Document"])
api_router.include_router(gps_devices.router, prefix="/gps-devices", tags=["GPS Devices"], dependencies=APPROVED_ORG)
api_router.include_router(container.router, prefix="/container", tags=["Container"], dependencies=APPROVED_ORG)
api_router.include_router(ship.router, prefix="/ship", tags=["Ship"], dependencies=APPROVED_ORG)
api_router.include_router(ship.cs_router, prefix="/cs", tags=["CustomerSupport"])
api_router.include_router(ship_document.cs_router, prefix="/cs", tags=["CustomerSupport"])
api_router.include_router(ship.transporter_router, prefix="/ship/transporter", tags=["Ship"], dependencies=APPROVED_ORG)
api_router.include_router(ship.public_router, prefix="/track", tags=["Tracking"])

# Proof of payment first: its static paths must win over /{ship_item_id}/documents/{document_id}
api_router.include_router(proof_of_payment.router, prefix="/ship-item", tags=["ShipItem", "Proof of Payment"], dependencies=APPROVED_ORG)
api_router.include_router(ship_item.router, prefix="/ship-item", tags=["ShipItem"], dependencies=APPROVED_ORG)
api_router.include_router(payment.router, prefix="/payment", tags=["Payment"])

# Pricing & matching
api_router.include_router(pricing.router, prefix="/pricing", tags=["Pricing"], dependencies=APPROVED_ORG)
api_router.include_router(pricing.cs_router, prefix="/cs/pricing", tags=["CustomerSupport"])
api_router.include_router(matching.transporter_router, prefix="/matching", tags=["Matching"], dependencies=APPROVED_ORG)
api_router.include_router(matching.cs_router, prefix="/cs", tags=["CustomerSupport"])

# Finance
api_router.include_router(finance.cs_router, prefix="/finance/cs", tags=["Finance CS"])
api_router.include_router(finance.transporter_router, prefix="/finance/transporter", tags=["Finance Transporter"], dependencies=APPROVED_ORG)
api_router.include_router(finance.shipper_router, prefix="/finance/shipper", tags=["Finance Shipper"], dependencies=APPROVED_ORG)

# Tracking
api_router.include_router(tracking.cs_router, prefix="/cs/tracking", tags=["Tracking"])
api_router.include_router(tracking.shipper_router, prefix="/tracking/shipper", tags=["Tracking"])
api_router.include_router(tracking.transporter_router, prefix="/tracking/transporter", tags=["Tracking"])
api_router.include_router(tracking.public_router, prefix="/track", tags=["Tracking"])

# Notifications, Telegram, ratings
api_router.include_router(notifications.router, prefix="/notifications", tags=["Notifications"])
api_router.include_router(telegram.router, prefix="/webhooks", tags=["Webhooks"])
api_router.include_router(payout_webhooks.router, prefix="/webhooks", tags=["Webhooks"])
api_router.include_router(tracking_share.router, prefix="/ship", tags=["Ship"])
api_router.include_router(ratings.router, prefix="/ratings", tags=["Ratings"])

# Customs, demurrage, compliance, document vault
api_router.include_router(customs.router, prefix="/customs", tags=["Customs"])
api_router.include_router(demurrage.router, prefix="/demurrage", tags=["Demurrage"])
api_router.include_router(compliance.router, prefix="/compliance", tags=["Compliance"])
api_router.include_router(document_vault.router, prefix="/document-vault", tags=["Document Vault"])

# Incidents & claims, shipment templates
api_router.include_router(claims.incident_router, prefix="/incidents", tags=["Incidents"])
api_router.include_router(claims.claim_router, prefix="/claims", tags=["Claims"])
api_router.include_router(ship_templates.router, prefix="/ship-templates", tags=["Ship Templates"], dependencies=APPROVED_ORG)

# Driver app (its own driver tokens; transporter routes inside are role-guarded)
api_router.include_router(driver_app.router, prefix="/driver-app", tags=["Driver App"])

# Dashboards (CS, shipper, transporter)
api_router.include_router(dashboards.router, prefix="/dashboards", tags=["Dashboards"], dependencies=APPROVED_ORG)

# Self sign-up and KYC review
api_router.include_router(onboarding.router, prefix="/onboarding", tags=["Onboarding"])
api_router.include_router(onboarding.cs_router, prefix="/cs/onboarding", tags=["CustomerSupport"])

# Document verification: CS review queue + uploader polling (no approval gate: onboarding orgs
# upload KYC documents and poll their verification too)
api_router.include_router(verification.cs_router, prefix="/cs", tags=["Document Verification"])
api_router.include_router(verification.router, prefix="/verifications", tags=["Document Verification"])

if settings.env == Environment.LOCAL or settings.env == Environment.DEV:
    api_router.include_router(telebirr_mock.router, prefix="/telebirr", tags=["TeleBirr-Mock"])

# Protected routes
protected_router = APIRouter(dependencies=[Depends(get_current_user), *APPROVED_ORG])

protected_router.include_router(shipper.router, tags=["Shipper"])
protected_router.include_router(transporter.router, tags=["Transporter"])
# Add more if you have other protected modules

api_router.include_router(protected_router)
api_router.include_router(audit_log.router, prefix="/audit-logs", tags=["AuditLog"])