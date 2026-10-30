"""
Repositories for finance models.

Shipper / transporter endpoints build these with `get_tenant_aware_repository`, so every
read is scoped to the caller's organization (organization_id = shipper or transporter).
CS endpoints use `get_user_aware_repository` (no tenant filter, audit user set).
"""
from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple

from sqlalchemy import func, select

from src.models.finance import (
    FuelAdvance,
    InsuranceProduct,
    Payout,
    PayoutAccount,
    PayoutBankBatch,
    QuoteAcceptance,
    ShipInsurance,
    ShipperCreditTerms,
    ShipperInvoice,
    TransporterPayable,
)
from src.repositories.base_repository import BaseRepository


class _FinanceRepoMixin:
    """Extra helpers shared by the finance repositories."""

    def get_or_none(self, id: int):
        stmt = select(self.model).where(self.model.id == id, self.model.deleted.is_(False))
        stmt = self._apply_tenant_scope(stmt)
        return self._execute(lambda: self.db.scalars(stmt).one_or_none())

    def get_for_update(self, id: int):
        """Lock the row (SELECT ... FOR UPDATE) and reload it. Respects tenant scope. None if missing."""
        stmt = (
            select(self.model)
            .where(self.model.id == id, self.model.deleted.is_(False))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        stmt = self._apply_tenant_scope(stmt)
        return self._execute(lambda: self.db.scalars(stmt).one_or_none())

    def paginated_where(
        self,
        page: int = 1,
        per_page: int = 20,
        conditions: Sequence[Any] = (),
        order_by: Optional[Any] = None,
    ) -> Tuple[List[Any], int, int, int, int]:
        page = max(page, 1)
        per_page = min(max(per_page, 1), 100)
        stmt = select(self.model)
        stmt = self._apply_tenant_scope(stmt)
        stmt = self._apply_deleted_filter(stmt, [False])
        for cond in conditions:
            stmt = stmt.where(cond)
        count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
        stmt = stmt.order_by(order_by if order_by is not None else self.model.id.desc())

        def action():
            items = list(self.db.scalars(stmt.offset((page - 1) * per_page).limit(per_page)).all())
            total = self.db.scalar(count_stmt) or 0
            return items, total

        items, total = self._execute(action)
        pages = (total + per_page - 1) // per_page if total else 0
        return items, total, page, per_page, pages

    def list_where(self, conditions: Sequence[Any] = (), order_by: Optional[Any] = None) -> List[Any]:
        stmt = select(self.model)
        stmt = self._apply_tenant_scope(stmt)
        stmt = self._apply_deleted_filter(stmt, [False])
        for cond in conditions:
            stmt = stmt.where(cond)
        stmt = stmt.order_by(order_by if order_by is not None else self.model.id)
        return self._execute(lambda: list(self.db.scalars(stmt).all()))


class ShipperCreditTermsRepository(_FinanceRepoMixin, BaseRepository[ShipperCreditTerms]):
    model = ShipperCreditTerms

    def get_by_shipper(self, shipper_id: int) -> Optional[ShipperCreditTerms]:
        stmt = select(ShipperCreditTerms).where(
            ShipperCreditTerms.organization_id == shipper_id,
            ShipperCreditTerms.deleted.is_(False),
        )
        stmt = self._apply_tenant_scope(stmt)
        return self._execute(lambda: self.db.scalars(stmt).one_or_none())


class ShipperInvoiceRepository(_FinanceRepoMixin, BaseRepository[ShipperInvoice]):
    model = ShipperInvoice


class TransporterPayableRepository(_FinanceRepoMixin, BaseRepository[TransporterPayable]):
    model = TransporterPayable


class PayoutRepository(_FinanceRepoMixin, BaseRepository[Payout]):
    model = Payout


class FuelAdvanceRepository(_FinanceRepoMixin, BaseRepository[FuelAdvance]):
    model = FuelAdvance


class InsuranceProductRepository(_FinanceRepoMixin, BaseRepository[InsuranceProduct]):
    model = InsuranceProduct


class ShipInsuranceRepository(_FinanceRepoMixin, BaseRepository[ShipInsurance]):
    model = ShipInsurance


class QuoteAcceptanceRepository(_FinanceRepoMixin, BaseRepository[QuoteAcceptance]):
    model = QuoteAcceptance


class PayoutAccountRepository(_FinanceRepoMixin, BaseRepository[PayoutAccount]):
    model = PayoutAccount


class PayoutBankBatchRepository(_FinanceRepoMixin, BaseRepository[PayoutBankBatch]):
    """Platform-wide (no organization_id): CS only."""

    model = PayoutBankBatch
