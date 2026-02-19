
from typing import Optional
from fastapi import HTTPException, status
from src.domain.enums.payment import ConfirmationMethodEnum
from src.models.models import Payment


#REQUEST
def validate_request_manual_confirmation(
    payment: Optional[Payment],
    error_message: str = "Already paid!"
) -> None:
    """
    Raises HTTPException if the payment is already paid.
    Returns nothing (None) if validation passes.
    """
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Payment not found"
        )
    
    if payment.paid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=error_message
        )
    
    if payment.confirmation_method == ConfirmationMethodEnum.MANUAL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already requested"
        )


#CONFIRM
def validate_manual_confirmation(
    payment: Payment
)-> None:
    if payment.confirmation_method != ConfirmationMethodEnum.MANUAL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Can't confirm"
        )
    
    if not payment.manual_payment_details:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Can't confirm"
        )