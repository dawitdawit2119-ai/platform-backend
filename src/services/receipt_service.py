from fastapi import HTTPException, status
from src.repositories.payment_repository import PaymentRepository
from src.repositories.dependencies import get_instance
from src.pdf.receipt_context_builder import build_payment_receipt_context
from src.pdf.renderer import render_pdf


payment_repo: PaymentRepository = get_instance(PaymentRepository)


class ReceiptService:
    
    @staticmethod
    def generate_payment_receipt(payment_id: int) -> bytes:
        """
        Generate PDF receipt for a completed payment.
        
        Args:
            payment_id: The ID of the payment to generate receipt for
            
        Returns:
            PDF bytes of the receipt
            
        Raises:
            HTTPException: If payment not found or not paid
        """
        # Get payment by ID (using the integer primary key with relationships)
        payment = payment_repo.get_with_relationships(payment_id)
        
        if not payment:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Payment not found"
            )
        
        # Check if payment is completed
        if not payment.paid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Receipt can only be generated for completed payments"
            )
        
        # Build receipt context
        context = build_payment_receipt_context(payment)
        
        # Generate PDF using WeasyPrint
        try:
            pdf_bytes = render_pdf("receipt/payment_receipt.html", context)
            return pdf_bytes
        except RuntimeError as e:
            # WeasyPrint not available - provide helpful error message
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="PDF generation service unavailable. WeasyPrint requires GTK+ runtime libraries. "
                      "Please install GTK+ from: https://github.com/tschoonj/GTK-for-Windows-Runtime-Environment-Installer/releases"
            ) from e
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to generate receipt PDF: {str(e)}"
            )
