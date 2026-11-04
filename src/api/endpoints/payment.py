from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from src.core.db.session import get_db
from src.core.security.dependencies import get_current_user, get_current_user_tenant
from src.services.receipt_service import ReceiptService
from src.core.security.dependencies import transporter_only


router = APIRouter()


@router.get("/receipt/{payment_id}", dependencies=[Depends(transporter_only)])
def generate_payment_receipt(
    payment_id: int,
    current_user: dict = Depends(get_current_user),
    transporter_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    """
    Generate and download PDF receipt for a completed payment.
    
    Args:
        payment_id: The ID of the payment to generate receipt for
        current_user: Authenticated user from JWT token
        
    Returns:
        PDF file as response with appropriate headers for download
        
    Raises:
        HTTPException: If payment not found, not paid, or user doesn't have access
    """
    try:
        # Generate PDF receipt
        pdf_bytes = ReceiptService.generate_payment_receipt(payment_id, db=db, transporter_id=transporter_id)
        
        # Return PDF as downloadable file
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename=receipt_{payment_id}.pdf"
            }
        )
        
    except HTTPException:
        # Re-raise HTTP exceptions from the service
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred: {str(e)}"
        )
