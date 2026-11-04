"""Pure tests for the deterministic document checks and the auto-approval rules (no database)."""
from datetime import date

import pytest

from src.services.verification import checks as c
from src.services.verification import rules as r


# ----------------------------------------------------------------------------- ISO 6346

@pytest.mark.parametrize("number", ["MSCU1234566", "CSQU3054383"])
def test_valid_container_numbers(number):
    assert c.is_valid_container_number(number)


def test_container_check_digit_values():
    # Textbook example from ISO 6346: CSQU305438 -> 3
    assert c.iso6346_check_digit("CSQU305438") == 3
    # Remainder 10 maps to 0
    assert all(0 <= c.iso6346_check_digit(f"ABCU{n:06d}") <= 9 for n in range(0, 200))


@pytest.mark.parametrize("number, problem", [
    ("MSCU1234565", "check_digit"),
    ("CSQU3054384", "check_digit"),
    ("MSC1234566", "format"),
    ("MSCX1234566", "format"),   # category must be U, J or Z
    ("", "format"),
    (None, "format"),
])
def test_invalid_container_numbers(number, problem):
    assert c.container_number_problem(number) == problem
    assert not c.is_valid_container_number(number)


def test_container_number_is_normalized():
    assert c.normalize_container_number(" cs qu-305438 3 ") == "CSQU3054383"
    assert c.is_valid_container_number("csqu 305438-3")


def test_check_digit_needs_ten_characters():
    with pytest.raises(ValueError):
        c.iso6346_check_digit("CSQU30543")


# ----------------------------------------------------------------------------- declared fields

def test_required_fields_pass_fail_skip():
    ok = c.check_required_fields("trade_licence", {
        "licence_number": "AA/14/1234", "tin": "0012345678", "registered_name": "Abc Trading PLC",
        "expiry_date": "2027-07-07",
    })
    assert ok["status"] == c.PASS

    bad = c.check_required_fields("trade_licence", {"licence_number": "X", "expiry_date": "07/07/2027"})
    assert bad["status"] == c.FAIL
    assert set(bad["details"]["missing"]) == {"tin", "registered_name"}
    assert "expiry_date" in bad["details"]["invalid"]

    assert c.check_required_fields("trade_licence", {})["status"] == c.SKIPPED
    assert c.check_required_fields("other", {"x": 1})["status"] == c.SKIPPED


def test_parse_fields_types():
    values, missing, invalid = c.parse_fields("commission_receipt", {
        "reference_id": " FT123 ", "amount": "1,725.50", "bank": "CBE", "paid_on": "2026-11-01",
    })
    assert not missing and not invalid
    assert values["reference_id"] == "FT123"
    assert str(values["amount"]) == "1725.50"
    assert values["bank"] == "cbe"
    assert values["paid_on"] == date(2026, 11, 1)
    assert "account_suffix" not in values  # optional and absent

    _, _, invalid = c.parse_fields("commission_receipt", {"bank": "mybank", "amount": "abc"})
    assert set(invalid) == {"bank", "amount"}

    values, _, invalid = c.parse_fields("bill_of_lading", {"container_numbers": "MSCU1234566, CSQU3054383"})
    assert values["container_numbers"] == ["MSCU1234566", "CSQU3054383"]


# ----------------------------------------------------------------------------- expiry / TIN / names

def test_expiry_check():
    today = date(2026, 11, 1)
    assert c.check_expiry(date(2026, 10, 31), today)["status"] == c.FAIL
    assert c.check_expiry(date(2026, 11, 20), today)["status"] == c.WARN
    assert c.check_expiry(date(2027, 11, 1), today)["status"] == c.PASS
    assert c.check_expiry(None, today)["status"] == c.SKIPPED


def test_tin_checks():
    assert c.check_tin_format("001-234 5678")["status"] == c.PASS
    assert c.check_tin_format("12345")["status"] == c.FAIL
    assert c.check_tin_format(None)["status"] == c.SKIPPED
    assert c.check_tin_matches_org("0012345678", "001-234-5678")["status"] == c.PASS
    assert c.check_tin_matches_org("0012345678", "9999999999")["status"] == c.FAIL
    assert c.check_tin_matches_org("0012345678", None)["status"] == c.SKIPPED


def test_name_matching_ignores_suffixes_and_order():
    assert c.normalize_name("ABC Trading P.L.C.") == c.normalize_name("abc trading")
    match = c.check_name_match(c.NAME_MATCHES_ORG, "Abc Trading PLC", [("organization", "ABC Trading plc")])
    assert match["status"] == c.PASS
    reordered = c.check_name_match(c.NAME_MATCHES_PERSON, "Kebede Abebe", [("person", "Abebe Kebede")])
    assert reordered["status"] == c.PASS
    other = c.check_name_match(c.NAME_MATCHES_ORG, "Totally Different Co", [("organization", "Abc Trading PLC")])
    assert other["status"] == c.FAIL
    assert c.check_name_match(c.NAME_MATCHES_ORG, "x", [("organization", None)])["status"] == c.SKIPPED


def test_licence_unique():
    assert c.check_licence_unique("L1", 0)["status"] == c.PASS
    assert c.check_licence_unique("L1", 1)["status"] == c.FAIL
    assert c.check_licence_unique("L1", 0, conflicts_other_driver=1)["status"] == c.FAIL
    assert c.check_licence_unique("L-1", 0, driver_record_number="L2")["status"] == c.WARN
    assert c.check_licence_unique(None, 0)["status"] == c.SKIPPED


def test_vin():
    assert c.is_valid_vin("1HGCM82633A004352")
    assert not c.is_valid_vin("1HGCM82633A00435O")  # O is not allowed
    assert not c.is_valid_vin("SHORT")


# ----------------------------------------------------------------------------- rules

TRUSTED = r.TrustFacts(organization_approved=True, completed_shipments=10, recent_rejections=0)
PASSING = [{"code": c.REQUIRED_FIELDS, "status": c.PASS}, {"code": c.EXPIRY_VALID, "status": c.PASS}]
REQUIRED = (c.REQUIRED_FIELDS, c.EXPIRY_VALID)


def test_rules_auto_approve_only_when_everything_holds():
    decision, reasons = r.propose_decision("driver_license", PASSING, REQUIRED, TRUSTED, 3)
    assert decision == r.AUTO_APPROVE and reasons == []


@pytest.mark.parametrize("doc_type, checks, trust, reason", [
    ("other", PASSING, TRUSTED, "always needs review"),
    ("driver_license", [{"code": c.REQUIRED_FIELDS, "status": c.PASS}, {"code": c.EXPIRY_VALID, "status": c.WARN}],
     TRUSTED, "Checks not passing"),
    ("driver_license", [{"code": c.REQUIRED_FIELDS, "status": c.PASS}], TRUSTED, "Required checks skipped"),
    ("driver_license", PASSING, r.TrustFacts(False, 10, 0), "not approved"),
    ("driver_license", PASSING, r.TrustFacts(True, 1, 0), "completed shipment"),
    ("driver_license", PASSING, r.TrustFacts(True, 10, 2), "rejected document"),
])
def test_rules_send_to_review(doc_type, checks, trust, reason):
    decision, reasons = r.propose_decision(doc_type, checks, REQUIRED, trust, 3)
    assert decision == r.REVIEW
    assert any(reason in x for x in reasons)


def test_rules_never_reject():
    failing = [{"code": c.REQUIRED_FIELDS, "status": c.FAIL}]
    decision, _ = r.propose_decision("driver_license", failing, REQUIRED, r.TrustFacts(False, 0, 5), 3)
    assert decision == r.REVIEW


def test_modes():
    shadow = r.evaluate(r.MODE_SHADOW, "driver_license", PASSING, REQUIRED, TRUSTED, 3, 1.0)
    assert shadow.proposed_decision == r.AUTO_APPROVE and shadow.auto_approve is False

    auto = r.evaluate(r.MODE_AUTO, "driver_license", PASSING, REQUIRED, TRUSTED, 3, 0.5, rng=lambda: 0.1)
    assert auto.auto_approve is True and auto.spot_check is True
    auto_no_spot = r.evaluate(r.MODE_AUTO, "driver_license", PASSING, REQUIRED, TRUSTED, 3, 0.5, rng=lambda: 0.9)
    assert auto_no_spot.auto_approve is True and auto_no_spot.spot_check is False

    off = r.evaluate(r.MODE_OFF, "driver_license", PASSING, REQUIRED, TRUSTED, 3, 1.0)
    assert off.proposed_decision is None and off.auto_approve is False


def test_spot_check_rate_bounds():
    assert r.should_spot_check(0) is False
    assert r.should_spot_check(1.5, rng=lambda: 0.99) is True
    assert r.should_spot_check(-1, rng=lambda: 0.0) is False
