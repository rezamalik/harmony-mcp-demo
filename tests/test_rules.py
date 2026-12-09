"""Unit tests for the local business-rule checks (rules.py) and price formatting."""

from datetime import timedelta

import pytest

from harmony_mcp import rules
from harmony_mcp.models import price_text
from tests.helpers import TODAY, contract_request


def problems(**changes) -> list[str]:
    return rules.contract_problems(contract_request(**changes), TODAY)


def test_valid_contract_has_no_problems():
    assert problems() == []


@pytest.mark.parametrize(
    ("changes", "expected_words"),
    [
        (
            {"customer__dateOfBirth": TODAY.replace(year=TODAY.year - 18) + timedelta(days=1)},
            "18 years",
        ),
        ({"customer__countryCode": "DE"}, "NL or BE"),
        ({"customer__initials": ""}, "initials"),
        ({"customer__gender": "M"}, "gender"),
        ({"customer__ibanCode": "NL70ABNA00000000"}, "IBAN"),  # the spec's example: too short
        ({"customer__lastName": " "}, "lastName"),
        ({"customer__emailAddress": ""}, "emailAddress"),
        ({"insurance__startDate": TODAY - timedelta(days=15)}, "14 days"),
        ({"insurance__startDate": TODAY + timedelta(days=1)}, "future"),
        ({"insurance__templateCode": ""}, "templateCode"),
        ({"insurance__acceptPrivacyPolicy": False}, "acceptPrivacyPolicy"),
        (
            {"insurance__acceptAutomaticPaymentCollection": False},
            "acceptAutomaticPaymentCollection",
        ),
        ({"device__purchaseDate": TODAY + timedelta(days=1)}, "purchaseDate"),
        ({"device__retailPrice": "1.299,00"}, "retailPrice"),
        ({"device__retailPrice": "0.50"}, "retailPrice"),
        ({"device__imeiNo": None}, "imeiNo is required"),
        ({"device__imeiNo": "353456789012345"}, "Luhn"),  # the spec's example IMEI
        ({"device__itemNo": "TABLET-APPLE"}, "itemNo"),
    ],
)
def test_each_rule(changes, expected_words):
    found = problems(**changes)
    assert any(expected_words in p for p in found), found


def test_edges_that_are_allowed():
    assert problems(customer__dateOfBirth=TODAY.replace(year=TODAY.year - 18)) == []
    assert problems(insurance__startDate=TODAY - timedelta(days=14)) == []
    assert (
        problems(
            customer__countryCode="BE", customer__initials="", customer__ibanCode="BE68539007547034"
        )
        == []
    )


def test_non_phone_needs_serial_of_at_least_10_characters():
    laptop = {
        "device__itemNo": "NOTEBOOK-LENOVO",
        "device__itemCategoryCode": "NOTEBOOK",
        "device__imeiNo": None,
    }
    assert any("serialNo" in p for p in problems(**laptop, device__serialNo="SHORT"))
    assert problems(**laptop, device__serialNo="PF4ABC1234") == []


def test_several_problems_are_reported_together():
    assert len(problems(customer__countryCode="DE", insurance__acceptPolicyTerms=False)) == 2


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("490154203237518", True),
        ("356938035643809", True),
        ("490154203237519", False),
        ("49015420323751", False),
    ],
)
def test_imei(value, ok):
    assert rules.imei_ok(value) is ok


def test_iban():
    assert rules.iban_ok("NL91ABNA0417164300")
    assert rules.iban_ok("nl91 abna 0417 1643 00")
    assert not rules.iban_ok("NL91ABNA0417164301")


def test_templates_model_is_shortened_to_20_characters():
    assert rules.templates_model("Apple Watch Series 11") == "Apple Watch Series 1"
    assert len(rules.templates_model("x" * 50)) == 20


@pytest.mark.parametrize(
    ("value", "text"),
    [(1299, "1299.00"), (1299.5, "1299.50"), ("999.999", "1000.00"), (0.1 + 0.2, "0.30")],
)
def test_price_text(value, text):
    assert price_text(value) == text
