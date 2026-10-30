"""
Provider-agnostic payout layer.

A provider receives a pending Payout and either:
  - completes it synchronously (status SENT + provider_reference), e.g. the mock provider,
  - leaves it PENDING (manual provider: CS transfers the money and confirms with
    `POST /finance/cs/payouts/{id}/mark-sent`), or
  - reports FAILED.

Real providers (Telebirr B2C, CBE Birr, bank file / API) implement `PayoutProvider.send`
and are registered in `_PROVIDERS`. An async callback from a provider should call
`settlement_service.mark_payout_sent / mark_payout_failed` (both idempotent, row-locked).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Dict, Optional, Type

from src.core.settings.finance_settings import finance_settings
from src.domain.enums.finance import PayoutMethodEnum, PayoutStatusEnum


@dataclass
class PayoutResult:
    status: PayoutStatusEnum
    provider_reference: Optional[str] = None
    failure_reason: Optional[str] = None


class PayoutProvider:
    name: str = "base"

    def send(self, payout) -> PayoutResult:  # pragma: no cover - interface
        raise NotImplementedError


class ManualPayoutProvider(PayoutProvider):
    """CS sends the money outside the system (bank transfer, Telebirr app, cash) and confirms it."""

    name = "manual"

    def send(self, payout) -> PayoutResult:
        return PayoutResult(status=PayoutStatusEnum.PENDING)


class MockPayoutProvider(PayoutProvider):
    """Instantly succeeds. For LOCAL/DEV and demos only."""

    name = "mock"

    def send(self, payout) -> PayoutResult:
        return PayoutResult(
            status=PayoutStatusEnum.SENT,
            provider_reference=f"MOCK-{uuid.uuid4().hex[:12].upper()}",
        )


_PROVIDERS: Dict[str, Type[PayoutProvider]] = {
    ManualPayoutProvider.name: ManualPayoutProvider,
    MockPayoutProvider.name: MockPayoutProvider,
}


def get_payout_provider(method: PayoutMethodEnum, provider_name: Optional[str] = None) -> PayoutProvider:
    """
    Method MOCK always uses the mock provider. Otherwise the explicit provider name, else
    FINANCE_PAYOUT_PROVIDER (default "manual"). Unknown names fall back to manual.
    """
    if method == PayoutMethodEnum.MOCK:
        return MockPayoutProvider()
    name = (provider_name or finance_settings.payout_provider or "manual").lower()
    return _PROVIDERS.get(name, ManualPayoutProvider)()
