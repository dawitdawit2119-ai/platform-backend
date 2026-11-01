from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile,status
import httpx
from src.api.schemas.payment import ManualPaymenConfirmationtDetails, ManualPaymentConfirmationRequest
from src.core.file_utils import validate_extension_from_filename
from src.core.settings.settings import settings
from src.core.app_logging import logger
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import get_current_user, require_roles,transporter_only
from src.core.security.roles import Roles
from src.domain.enums.payment import ConfirmationMethodEnum
from src.models.models import Payment, PaymentShip
from src.pdf.context_builder import build_transporter_invoice_context
from src.pdf.renderer import render_pdf
from src.repositories.dependencies import get_user_aware_repository
from src.repositories.payment_repository import PaymentRepository
from src.repositories.payment_ship_repository import PaymentShipRepository
from src.repositories.ship_repository import ShipRepository
from src.repositories.organization_repository import OrganizationRepository
from src.api.schemas.transporter import TelebirrOrderCreate,ShipperInfoResponse
from src.api.schemas.generic import GenericCUDResponse
from src.services.document import DocumentService
from src.validation.payment import validate_request_manual_confirmation
from src.services.verification import service as verification_service

get_user_aware_ship_repo = get_user_aware_repository(ShipRepository)
get_payment_ship_repo = get_user_aware_repository(PaymentShipRepository)
get_organization_repo = get_user_aware_repository(OrganizationRepository)
get_payment_repo = get_user_aware_repository(PaymentRepository)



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
    user=Depends(require_roles(Roles.TRANSPORTER)), #FIXME USE USERTYPEENUM FOR CONSISTENCY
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


@router.patch("/manual-confirmation-request")
async def manual_confirmation_request(
    payment_id: int = Form(...),
    ship_id: int = Form(...),
    reference_id: Optional[str] = Form(None),
    reference_url: Optional[str] = Form(None),
    date: Optional[datetime] = Form(None),
    note: Optional[str] = Form(None),
    reference_doc_file: Optional[UploadFile] = File(None),  # the actual file
    # Document verification (commission receipt). All optional so old clients keep working.
    amount: Optional[float] = Form(None, description="Amount paid in ETB"),
    bank: Optional[str] = Form(None, description="cbe | telebirr | cbe_birr | awash | dashen | abyssinia | other"),
    account_suffix: Optional[str] = Form(None, description="Last 8 digits of the paying account (CBE lookup)"),
    declared_fields: Optional[str] = Form(
        None, description="Optional JSON object: reference_id, amount, bank, account_suffix, paid_on (YYYY-MM-DD)"
    ),
    payment_ship_repo: PaymentShipRepository = Depends(get_payment_ship_repo),
    payment_repo: PaymentRepository=Depends(get_payment_repo),
    user: dict = Depends(transporter_only)
    ):
    declared = verification_service.parse_declared_fields_form(declared_fields)
    
    payment_ship: PaymentShip = payment_ship_repo.get_by_payment_ship_transporter_with_payment_flag(
        payment_id=payment_id,
        ship_id=ship_id,
        transporter_id=user.get("organization_id"),
        is_paid=False
    )

    if not payment_ship:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No unpaid payment found for this ship and transporter",
            code="NO_UNPAID_PAYMENT",
        )
    
    payment: Payment  = payment_ship.payment

    validate_request_manual_confirmation(payment=payment)

    reference_doc = None
    file_sha256 = None
    if reference_doc_file:
        file_sha256 = await verification_service.compute_upload_sha256(reference_doc_file)
        reference_doc: str = await DocumentService.save_on_aws_for_payment_reference_doc(file=reference_doc_file, public=False)

    manual_payment_details = ManualPaymenConfirmationtDetails(
        reference_id=reference_id,
        reference_doc=reference_doc,
        reference_doc_ext=validate_extension_from_filename(reference_doc_file.filename) if reference_doc_file else None,
        reference_url=reference_url,
        date=date,
        note=note,
        amount=amount,
        bank=bank.strip().lower() if bank else None,
        account_suffix=account_suffix.strip() if account_suffix else None,
    )
    payment_repo.request_manual_confirmation(
        id=payment.id,
        details=manual_payment_details.model_dump(mode="json", exclude={"presigned_url"})
    )

    # Declared fields: the JSON object wins; plain form fields fill the gaps. Only the legacy
    # reference_id / date (no amount, bank, JSON) counts as "nothing declared" (checks skipped).
    if declared is not None or amount is not None or bank or account_suffix:
        declared = dict(declared or {})
        for key, value in (("reference_id", reference_id), ("amount", amount), ("bank", bank),
                           ("account_suffix", account_suffix), ("paid_on", date.date().isoformat() if date else None)):
            if value not in (None, "") and declared.get(key) in (None, ""):
                declared[key] = value
    summary = await verification_service.record_upload(
        payment_repo.db,
        subject_type=verification_service.ST.MANUAL_PAYMENT,
        subject_id=payment.id,
        doc_type=verification_service.COMMISSION_RECEIPT,
        organization_id=int(user.get("organization_id")),
        declared_fields=declared,
        file_sha256=file_sha256,
        uploaded_by_user_id=int(user["sub"]),
    )
    return {"status": True, "payment_id": payment.id, "verification": summary}





@router.post("/createOrder",response_model=GenericCUDResponse)
def create_order(
    order_create: TelebirrOrderCreate,
    payment_ship_repo=Depends(get_payment_ship_repo),
    user: dict = Depends(transporter_only),
):
    payment_ship: PaymentShip = payment_ship_repo.get_by_payment_ship_transporter_with_payment_flag(
        payment_id=order_create.payment_id,
        ship_id=order_create.ship_id,
        transporter_id=user.get("organization_id"),
        is_paid=False
    )

    
    title = "Commission Payment"
    if not payment_ship:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No unpaid payment found for this ship and transporter",
            code="NO_UNPAID_PAYMENT",
        )

    payload = {
        "title": title,
        "amount": str(payment_ship.payment.total),
        "shipment_id": str(payment_ship.payment.payment_id),
    }

    # Determine integration URL (Real or Mock fallback)
    integration_url = settings.telebirr_integration_url
    if not integration_url:
        integration_url = f"{settings.base_url}/api/v1/telebirr/createOrder/"
        logger.info(f"Using Mock Telebirr Integration: {integration_url}")
    else:
        logger.info(f"Using Real Telebirr Integration: {integration_url}")

    try:
        response = httpx.post(
            integration_url,
            json=payload,
            timeout=httpx.Timeout(15.0),
        )
        response.raise_for_status()
    except httpx.HTTPError as ex:
        logger.exception(
            "Telebirr integration api request failed",
            extra={"payload": payload},
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Telebirr integration request failed",
        )

    try:
        response_json = response.json()
        # Always print the response to console for debugging real integration
        print("\n" + "="*50)
        print(f"TELEBIRR INTEGRATION RESPONSE: {response_json}")
        print("="*50 + "\n")
    except ValueError:
        logger.exception(
            "Telebirr integration returned non-JSON body",
            extra={"response_text": response.text},
         )

        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Telebirr integration response malformed",
        )

    # Resilient extraction of paymentUrl
    # Based on logs, the real integration returns 'paymentUrl' at the root level
    payment_url = response_json.get("paymentUrl") or response_json.get("data", {}).get("paymentUrl")

    if not payment_url:
        logger.error(
            "Telebirr integration response missing paymentUrl. Full response logged.",
            extra={"response": response_json},
        )
        # Also print to stdout for immediate visibility in logs
        print(f"DEBUG: Telebirr Integration Full Response: {response_json}")
        
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Telebirr integration response missing paymentUrl",
        )

    return GenericCUDResponse(
        status=True,
        success_message="Telebirr order created successfully",
        result={
            "payment_url": payment_url, # Now returns the RAW url, frontend will wrap it
        },
    )



@router.get("/shipper-info", response_model=GenericCUDResponse)
def get_paid_shipper_info(
    payment_id: int,
    ship_id: int,
    payment_ship_repo = Depends(get_payment_ship_repo),
    user: dict = Depends(transporter_only),
):
    payment_ship = payment_ship_repo.get_by_payment_ship_transporter_with_payment_flag(
        payment_id=payment_id,
        ship_id=ship_id,
        transporter_id=user.get("organization_id"),
        is_paid=True
    )

    if not payment_ship:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No paid payment found for this ship and transporter",
            code="NO_PAID_PAYMENT",
        )

    ship = payment_ship.ship
    if not ship.shipper:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Shipper info not found for this ship",
            code="NO_SHIPPER_FOUND"
        )

    return GenericCUDResponse(
        status=True,
        success_message="Shipper info retrieved successfully",
        result=ShipperInfoResponse.model_validate(ship.shipper)
    )
