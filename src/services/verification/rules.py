"""
Auto-approval rules (pure functions; the service gathers the inputs).

proposed_decision = auto_approve only when ALL hold:
  - doc_type is not "other"
  - every non-skipped check is "pass" and no required check is skipped
  - the organization is approved and trusted: >= min_completed_shipments completed shipments
    and no rejected document in the lookback window (90 days)
Rules never reject: anything else -> "review".
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from src.services.verification.checks import FAIL, PASS, SKIPPED, WARN

AUTO_APPROVE = "auto_approve"
REVIEW = "review"

MODE_SHADOW = "shadow"
MODE_AUTO = "auto"
MODE_OFF = "off"
MODES = (MODE_SHADOW, MODE_AUTO, MODE_OFF)


@dataclass
class TrustFacts:
    organization_approved: bool
    completed_shipments: int
    recent_rejections: int


@dataclass
class RuleOutcome:
    proposed_decision: Optional[str]          # None when mode is "off"
    reasons: List[str] = field(default_factory=list)
    auto_approve: bool = False                # apply it now (mode "auto" and proposed)
    spot_check: bool = False


def propose_decision(
    doc_type: str,
    checks: Iterable[Dict[str, Any]],
    required_codes: Iterable[str],
    trust: TrustFacts,
    min_completed_shipments: int,
) -> Tuple[str, List[str]]:
    """-> (proposed_decision, reasons). Reasons explain every blocker (empty when auto_approve)."""
    reasons: List[str] = []
    checks = list(checks or [])
    by_code = {c.get("code"): c.get("status") for c in checks}

    if doc_type == "other":
        reasons.append("Document type 'other' always needs review")

    not_passing = [c.get("code") for c in checks if c.get("status") in (FAIL, WARN)]
    if not_passing:
        reasons.append("Checks not passing: " + ", ".join(not_passing))
    for c in checks:
        if c.get("status") not in (PASS, FAIL, WARN, SKIPPED):
            reasons.append(f"Unknown status for check {c.get('code')}")

    skipped_required = [code for code in required_codes if by_code.get(code, SKIPPED) == SKIPPED]
    if skipped_required:
        reasons.append("Required checks skipped: " + ", ".join(skipped_required))

    if not trust.organization_approved:
        reasons.append("Organization is not approved")
    if trust.completed_shipments < min_completed_shipments:
        reasons.append(
            f"Organization has {trust.completed_shipments} completed shipment(s), needs {min_completed_shipments}"
        )
    if trust.recent_rejections:
        reasons.append(f"Organization had {trust.recent_rejections} rejected document(s) recently")

    return (AUTO_APPROVE if not reasons else REVIEW), reasons


def evaluate(
    mode: str,
    doc_type: str,
    checks: Iterable[Dict[str, Any]],
    required_codes: Iterable[str],
    trust: TrustFacts,
    min_completed_shipments: int,
    spot_check_rate: float,
    rng: Optional[Callable[[], float]] = None,
) -> RuleOutcome:
    """Apply the mode on top of propose_decision."""
    if mode == MODE_OFF:
        return RuleOutcome(proposed_decision=None, reasons=["Rules are off for this document type"])
    decision, reasons = propose_decision(doc_type, checks, required_codes, trust, min_completed_shipments)
    outcome = RuleOutcome(proposed_decision=decision, reasons=reasons)
    if decision == AUTO_APPROVE and mode == MODE_AUTO:
        outcome.auto_approve = True
        outcome.spot_check = should_spot_check(spot_check_rate, rng)
    return outcome


def should_spot_check(rate: float, rng: Optional[Callable[[], float]] = None) -> bool:
    rate = max(0.0, min(1.0, float(rate or 0)))
    if rate <= 0:
        return False
    return (rng or random.random)() < rate
