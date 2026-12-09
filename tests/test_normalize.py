"""Unit tests for every response-shape quirk in the spec."""

import pytest

from harmony_mcp import normalize
from harmony_mcp.normalize import UnexpectedResponse

PLAN = {
    "code": "SJ-PHONE-B3-D",
    "invoicePeriodAmount": 10.99,
    "insuredComponents": {"theft": False},
}


def test_templates_from_envelope_and_from_bare_array():
    from_envelope = normalize.templates({"templates": [PLAN]})
    from_array = normalize.templates([PLAN])
    assert from_envelope == from_array
    assert from_array[0].code == "SJ-PHONE-B3-D"


def test_templates_keep_extra_fields():
    plan = normalize.templates([{**PLAN, "somethingNew": 1}])[0]
    assert plan.model_extra == {"somethingNew": 1}


def test_templates_unknown_shape_raises():
    with pytest.raises(UnexpectedResponse):
        normalize.templates({"plans": [PLAN]})


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (True, True),
        (False, False),
        ({"success": True}, True),
        ({"success": False}, False),
        ({"isValid": True}, True),
        ({"isValid": False}, False),
    ],
)
def test_validation_shapes(body, expected):
    assert normalize.is_valid(body) is expected


@pytest.mark.parametrize("body", [None, "true", 1, {"valid": True}, {"success": "yes"}, []])
def test_unknown_validation_shape_is_never_read_as_valid(body):
    with pytest.raises(UnexpectedResponse):
        normalize.is_valid(body)


def test_error_detail_parses_json_or_keeps_text():
    assert normalize.error_detail('{"message": "x"}') == {"message": "x"}
    assert normalize.error_detail('["a", "b"]') == ["a", "b"]
    assert normalize.error_detail("Unauthorized: token expired") == "Unauthorized: token expired"


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("Unauthorized", "Unauthorized"),
        (["Invalid username or password"], "Invalid username or password"),
        (
            [{"property": "customer.countryCode", "error": "Only NL and BE"}],
            "customer.countryCode: Only NL and BE",
        ),
        ({"message": "Contract X not found"}, "Contract X not found"),
        (
            {"title": "Bad", "errors": {"device.retailPrice": ["must be a string"]}},
            "device.retailPrice: must be a string",
        ),
        ({"weird": 1}, '{"weird": 1}'),
        ("", "(empty error body)"),
    ],
)
def test_error_message_from_any_shape(detail, expected):
    assert normalize.error_message(detail) == expected


def test_contract_result_needs_contract_no():
    assert (
        normalize.contract_result({"contractNo": "TEST-000101", "status": "created"}).contractNo
        == "TEST-000101"
    )
    with pytest.raises(UnexpectedResponse):
        normalize.contract_result({"status": "created"})
    with pytest.raises(UnexpectedResponse):
        normalize.contract_result("ok")


def test_as_list_with_envelope_key():
    assert normalize.as_list([1], "items") == [1]
    assert normalize.as_list({"items": [1]}, "items") == [1]
    with pytest.raises(UnexpectedResponse):
        normalize.as_list({"other": [1]}, "items")
