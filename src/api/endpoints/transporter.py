from fastapi import APIRouter, Depends, Response,status

from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import require_roles,transporter_only
from src.core.security.roles import Roles
from src.pdf.context_builder import build_transporter_invoice_context
from src.pdf.renderer import render_pdf
from src.repositories.dependencies import get_user_aware_repository
from src.repositories.payment_ship_repository import PaymentShipRepository
from src.repositories.ship_repository import ShipRepository

get_user_aware_ship_repo = get_user_aware_repository(ShipRepository)
get_payment_ship_repo = get_user_aware_repository(PaymentShipRepository)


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
    "/{transporter_id}/ship/{ship_id}/invoice",
    dependencies=[Depends(transporter_only)],
    response_class=Response,
)
def generate_transporter_invoice(
    ship_id: int,
    transporter_id: int,
    ship_repo=Depends(get_user_aware_ship_repo),
    payment_ship_repo=Depends(get_payment_ship_repo),
):
    # 1. Check if unpaid payment exists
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

    # 2. Fetch ship
    ship = ship_repo.get(ship_id)

    # 3. Build invoice context
    context = build_transporter_invoice_context(
        ship=ship,
        transporter_id=transporter_id,
    )

    # 4. Render PDF
    pdf = render_pdf(
        "invoice/transporter_invoice.html",
        {
            **context,
        },
    )

    # 5. Return PDF response with deterministic filename
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"inline; filename=transporter_invoice_"
                f"ship_{ship_id}_transporter_{transporter_id}.pdf"
            )
        },
    )



