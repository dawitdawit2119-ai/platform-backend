from typing import List, Optional, Tuple
from sqlalchemy import UUID, func, select
from sqlalchemy.orm import joinedload
from src.api.schemas.payment import ManualPaymenConfirmationtDetails
from src.domain.enums.payment import ConfirmationMethodEnum, PaymentMethodEnum
from src.models.models import Payment, PaymentShip, ShipItem, Ship
from src.repositories.base_repository import BaseRepository
import uuid

class PaymentRepository(BaseRepository[Payment]):
    model = Payment


    def get_payment_by_id(self, payment_id: UUID) -> Payment | None:
        """
        Search Payment by payment_id.
        Returns None if not found.
        """
        query = select(Payment).where(Payment.payment_id == payment_id)
        result = self.db.execute(query)
        payment = result.scalar_one_or_none()
        return payment

    def get_with_relationships(self, payment_id: int) -> Payment | None:
        """
        Get payment by ID with all necessary relationships eager loaded for receipt generation.
        """
        query = select(Payment).options(
            joinedload(Payment.ship_items).joinedload(ShipItem.ship)
        ).where(Payment.id == payment_id)
        result = self.db.execute(query)
        payment = result.unique().scalar_one_or_none()
        return payment


    def request_manual_confirmation(
        self,
        id: int,
        details: Optional[ManualPaymenConfirmationtDetails] = None,
    ) -> Optional[Payment]:
        """
        Specialized update for confirming a payment:
        - Sets confirmation_method (MANUAL / SYSTEM)
        - Sets manual_payment_details (only meaningful when MANUAL)
        - Optionally marks as paid=True
        """
        payment: Payment = self.get(id=id)
        if payment.paid:
            return
        
        payment.confirmation_method = ConfirmationMethodEnum.MANUAL
        if details is not None:
            payment.manual_payment_details = details


        self.db.add(payment)
        self.db.commit()
        self.db.refresh(payment)

        return payment
    
    def mark_as_paid(
        self,
        id: int,
    ) -> Optional[Payment]:
        """
        Specialized update for confirming a payment:
        - Sets confirmation_method (MANUAL / SYSTEM)
        - Sets manual_payment_details (only meaningful when MANUAL)
        - Optionally marks as paid=True
        """
        payment: Payment = self.get(id=id)
        if payment.paid:
            return

        payment.paid = True

        self.db.add(payment)
        self.db.commit()
        self.db.refresh(payment)

        return payment
    

    def list_payments(
            self,
            page: int = 1,
            per_page: int = 20,
            payment_id: uuid.UUID = None,
            ship_id: Optional[int] = None,
            transporter_id: Optional[int] = None,
            payment_method: Optional[PaymentMethodEnum] = None,
            confirmation_method: Optional[ConfirmationMethodEnum] = None,
            paid: Optional[bool] = None,
        ) -> Tuple[List[Payment], int, int, int, int]:
            """
            Fetch paginated payments with optional filters.

            Returns:
                If include_pagination_info=False: (list_of_payments, total_count)
                If include_pagination_info=True:  (list_of_payments, total_count, page, per_page, total_pages)
            """
            # Base query – we select distinct Payments
            stmt = select(Payment).distinct()

            # Simple column filters (no join needed)
            if payment_id is not None:
                stmt = stmt.where(Payment.payment_id == payment_id)

            if payment_method is not None:
                stmt = stmt.where(Payment.payment_method == payment_method)

            if confirmation_method is not None:
                stmt = stmt.where(Payment.confirmation_method == confirmation_method)

            if paid is not None:
                stmt = stmt.where(Payment.paid == paid)

            # Filters that require joining PaymentShip
            join_needed = ship_id is not None or transporter_id is not None

            if join_needed:
                stmt = stmt.join(Payment.payment_ships)

            if ship_id is not None:
                stmt = stmt.where(PaymentShip.ship_id == ship_id)

            if transporter_id is not None:
                stmt = stmt.where(PaymentShip.transporter_id == transporter_id)

            # ── Count total matching rows (before pagination) ────────────────────────
            # We wrap the filtered query and count distinct payment ids
            count_stmt = select(func.count(func.distinct(Payment.payment_id)))
            count_stmt = count_stmt.select_from(stmt.subquery())
            total = self.db.scalar(count_stmt) or 0

            # ── Paginated results ────────────────────────────────────────────────────
            offset = (page - 1) * per_page

            stmt = (
                stmt
                .order_by(Payment.created_at.desc())  # most recent first – change if needed
                .offset(offset)
                .limit(per_page)
            )

            payments = self.db.scalars(stmt).all()

            # ── Return logic ─────────────────────────────────────────────────────────
            total_pages = (total + per_page - 1) // per_page if total > 0 else 0
            return payments, total, page, per_page, total_pages
            