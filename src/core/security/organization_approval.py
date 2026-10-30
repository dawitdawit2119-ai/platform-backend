"""Gate business endpoints until a self-registered organization has passed KYC review.

    router = APIRouter(dependencies=[Depends(transporter_only), Depends(require_approved_organization)])

Passes for users without an organization (CS / admin), for organizations without an onboarding
row (created by CS) and for approved organizations. Everyone else gets
403 {"code": "ORGANIZATION_PENDING_APPROVAL"}.
"""
from __future__ import annotations

from fastapi import Depends, status
from sqlalchemy.orm import Session

from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import get_current_user
from src.domain.enums.onboarding import OnboardingStatusEnum
from src.services.onboarding_service import get_onboarding_status

ORGANIZATION_PENDING_APPROVAL = "ORGANIZATION_PENDING_APPROVAL"


def require_approved_organization(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    organization_id = current_user.get("organization_id")
    if organization_id is None:
        return current_user
    current = get_onboarding_status(db, int(organization_id))
    if current is None or current == OnboardingStatusEnum.APPROVED:
        return current_user
    raise CustomHTTPException(
        status.HTTP_403_FORBIDDEN,
        "Your organization is not approved yet. Complete onboarding (GET /onboarding/me) to use this feature.",
        code=ORGANIZATION_PENDING_APPROVAL,
    )
