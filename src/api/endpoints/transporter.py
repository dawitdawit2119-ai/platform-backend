from fastapi import APIRouter, Depends, Response,status

from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import require_roles,transporter_only
from src.core.security.roles import Roles
from src.pdf.context_builder import build_transporter_invoice_context
from src.pdf.renderer import render_pdf
from src.repositories.dependencies import get_user_aware_repository
from src.repositories.payment_ship_repository import PaymentShipRepository
from src.repositories.ship_repository import ShipRepository
from src.repositories.organization_repository import OrganizationRepository

get_user_aware_ship_repo = get_user_aware_repository(ShipRepository)
get_payment_ship_repo = get_user_aware_repository(PaymentShipRepository)
get_organization_repo = get_user_aware_repository(OrganizationRepository)



router = APIRouter(
    prefix="/transporter",
    tags=["Transporter"],
)


@router.get(
    "/assignments",
    summary="View transporter assignments",
    description="Access assigned shipments for the transporter",
)
def get_assignments(
    user=Depends(require_roles(Roles.TRANSPORTER)),
):
    return {
        "message": "Access granted to transporter assignments",
        "role": user["role"],
        "user_id": user["sub"],
    }



@router.get(
    "/ship/{ship_id}/invoice",
    response_class=Response,
)
def generate_transporter_invoice(
    ship_id: int,
    ship_repo=Depends(get_user_aware_ship_repo),
    payment_ship_repo=Depends(get_payment_ship_repo),
    user: dict = Depends(transporter_only),
    org_repo=Depends(get_organization_repo),
):
    transporter_id = user.get("organization_id")

    # 1. Fetch ship (fail fast if not found / not accessible)
    ship = ship_repo.get(ship_id)

    # 2. Check unpaid payment exists
    has_unpaid = payment_ship_repo.unpaid_exists_by_ship_and_transporter(
        ship_id=ship_id,
        transporter_id=transporter_id,
    )

    if not has_unpaid:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No unpaid payment found for this ship and transporter",
            code="NO_UNPAID_PAYMENT",
        )

    # 3. Fetch transporter org
    org = org_repo.get(transporter_id)

    # 4. Build invoice context
    context = build_transporter_invoice_context(
        ship=ship,
        transporter_id=transporter_id,
    )

    if not context.get("invoice_number"):
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Invoice cannot be generated without a payment",
            code="INVOICE_NO_PAYMENT",
        )

    # 5. Render PDF
    pdf = render_pdf(
        "invoice/transporter_invoice.html",
        {
            "transporter": {
                "name": org.name,
                "email": org.email,
                "phone": org.phone,
            },
            "content": {
                "type": "INVOICE",
            },
            **context,
        },
    )

    # 6. Return PDF response
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"inline; filename=transporter_invoice_"
                f"{context['invoice_number']}.pdf"
            )
        },
    )
